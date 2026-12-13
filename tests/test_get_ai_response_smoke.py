# -*- coding: utf-8 -*-
"""get_ai_response 全链路冒烟门禁 —— 批次排查 2026-09-21 的教训补课

事故: 批次 3/5/6/8 的触发块接线全部引用 os.environ / _is_local_model，
chat_manager 模块级没有 import os、方法名写错 —— 每条实质消息在触发块
NameError，**正常回复被 except 吞掉换成错误消息**。当时 470 测试全绿,
因为门禁只测编排函数(maybe_xxx)，接线层零覆盖。

本门禁: 真 ChatManager + mock API 跑通 get_ai_response 全链路, 并断言
四个后台接线点(fact/core_memory/life/semantic)全部被触发。任何未来接线
回归(import 遗漏/方法名错)都会在此红。
"""
import asyncio
import types
from datetime import datetime, timedelta

import pytest

from src.core.chat_manager import ChatManager
from src.models.config import ConfigManager
from src.models.persona import PersonaManager
from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_service import StorageService

USER_MSG = ("银狼，今天 code review 学到一手很妙的重构技巧：把状态机的转移表"
            "从 if-else 链改成查表函数，代码少了一百多行。你觉得这种手法用在"
            "我们项目哪里最合适？")


class MockAPI:
    """可记录的假客户端: 返回固定回复, 不打真 API"""

    def __init__(self):
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append(messages)
        return "哦？查表函数，确实比 if-else 链干净。说说你打算用在哪个模块。"


def _make_chat_manager(tmp_path, monkeypatch):
    """冒烟测试必须用临时库 —— 2026-10-27 发现它曾往生产 data/chats.db 写。

    只换 StorageService 的 db_path；PersonaManager/ConfigManager 仍读真实配置，
    但对话记录不会再落进用户的会话历史。
    """
    monkeypatch.setattr(
        "src.core.chat_manager.StorageService",
        lambda: StorageService(db_path=str(tmp_path / "chats.db")),
    )
    return ChatManager(MockAPI(), PersonaManager(), ConfigManager())


def test_fish_listens_without_offering_or_delivering_a_sticker(tmp_path, monkeypatch):
    from src.core import tool_reply
    from src.services import sticker_service
    cm = _make_chat_manager(tmp_path, monkeypatch)
    cm.switch_persona("大肥鱼")
    cm.add_user_message("我跑到的时候舞台都拆了。你让我说完就好。")
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    monkeypatch.setattr(sticker_service, "offer_sticker_for_prompt",
                        lambda **kw: {"offer": True, "tags": ["greet"]})

    async def reply(manager, persona, messages, **kwargs):
        assert "## 表情包使用指南" not in persona.system_prompt
        return "舞台都拆了啊，你说。[sticker:greet]"

    monkeypatch.setattr(tool_reply, "reply_with_tools", reply)
    result = asyncio.run(cm.get_ai_response())
    assert "舞台" in result.content and "[sticker:" not in result.content
    assert cm.storage.load_session(cm.current_session.id).messages[-1].content == result.content


def test_fish_qq_reply_sees_previous_owner_session(tmp_path, monkeypatch):
    from src.core import tool_reply

    cm = _make_chat_manager(tmp_path, monkeypatch)
    current = cm.switch_persona("大肥鱼", contact_id="owner:大肥鱼")
    for sid, contact, text in (("older", "owner:大肥鱼", "我想吃小鱼干。"),
                               ("other", "qq:100001", "另一位联系人的消息")):
        older = ChatSession(sid, sid, "大肥鱼", metadata={"contact_id": contact})
        older.add_message(ChatMessage("assistant", text))
        assert cm.storage.save_session(older)
    cm.add_user_message("我也想吃。", contact_id="owner:大肥鱼")
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    captured = []

    async def reply(manager, persona, messages, **kwargs):
        captured.extend(messages)
        return "给你留一半。"

    monkeypatch.setattr(tool_reply, "reply_with_tools", reply)
    result = asyncio.run(cm.get_ai_response())

    assert result.content == "给你留一半。"
    assert {"role": "assistant", "content": "我想吃小鱼干。"} in captured
    assert all("另一位联系人的消息" not in message["content"] for message in captured)
    assert all(m.content != "我想吃小鱼干。" for m in cm.storage.load_session(current.id).messages)


def test_fish_adapts_casual_replies_to_the_contact_across_sessions(tmp_path, monkeypatch):
    from src.core import tool_reply

    cm = _make_chat_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    captured = []

    async def reply(manager, persona, messages, **kwargs):
        captured.append(messages[-1]["content"])
        return "这我听见了。"

    monkeypatch.setattr(tool_reply, "reply_with_tools", reply)
    contact = "qq:100031"
    historical = ChatSession("old-banter", "旧闲聊", "大肥鱼", metadata={"contact_id": contact})
    # 查询只取时间严格早于本轮的消息。批量造数据时，系统时钟可能还没跳到下一刻。
    sent_at = datetime.now() - timedelta(minutes=10)
    for content in ("电梯提前关门，鉴定为赶着下班。", "好活，面包烤了一边。",
                    "《雨伞》今日开播，出门就天晴。", "加购鸡蛋应该颁个奖。"):
        historical.add_message(ChatMessage("user", content, timestamp=sent_at))
        historical.add_message(ChatMessage("assistant", "说得也对。", timestamp=sent_at + timedelta(seconds=1)))
        sent_at += timedelta(minutes=1)
    assert cm.storage.save_session(historical)

    async def fresh_reply(contact_id, text):
        cm.current_session = cm._build_session("大肥鱼", contact_id=contact_id)
        cm.add_user_message(text, contact_id=contact_id)
        prior_calls = len(captured)
        await cm.get_ai_response()
        assert len(captured) == prior_calls + 1
        return captured[-1]

    neutral = "电梯停了一层，门开了却没有人进来。"
    personalized = asyncio.run(fresh_reply(contact, neutral))
    assert "你们平常会互相接梗" in personalized
    assert "面包烤了一边" not in personalized
    assert "[此刻" not in personalized
    assert "你们平常会互相接梗" not in asyncio.run(fresh_reply("qq:100032", neutral))
    assert "你们平常会互相接梗" not in asyncio.run(fresh_reply("owner:大肥鱼", neutral))
    assert "你们平常会互相接梗" not in asyncio.run(fresh_reply(contact, "我很难过。你让我说完就好。"))
    assert "你们平常会互相接梗" not in asyncio.run(fresh_reply(contact, "帮我算一下 3 加 7。"))
    recall = "我平时吃甜点会配什么饮料？从你记得的内容回答。"
    assert "你们平常会互相接梗" not in asyncio.run(fresh_reply(contact, recall))

    assert "对方希望平时少接梗" in asyncio.run(fresh_reply(contact, "以后闲聊别接梗了。"))
    assert "对方希望平时少接梗" in asyncio.run(fresh_reply(contact, neutral))
    assert "你们平常会互相接梗" in asyncio.run(fresh_reply(contact, "以后闲聊就接梗吧。"))
    assert "你们平常会互相接梗" in asyncio.run(fresh_reply(contact, neutral))


def test_g1_full_pipeline_reaches_all_trigger_blocks(tmp_path, monkeypatch):
    """全链路: get_ai_response 无 is_error + 四个接线点全部触发"""
    calls = {"fact": 0, "core": 0, "life": 0, "semantic": 0}

    async def fake_fact(*a, **k):
        calls["fact"] += 1
        return []

    async def fake_core(*a, **k):
        calls["core"] += 1
        return []

    async def fake_life(*a, **k):
        calls["life"] += 1
        return ""

    async def fake_semantic(*a, **k):
        calls["semantic"] += 1
        return 0

    monkeypatch.setattr("src.services.fact_extractor.maybe_extract_and_save", fake_fact)
    monkeypatch.setattr("src.services.core_memory.maybe_apply_edits", fake_core)
    monkeypatch.setattr("src.services.life_simulator.maybe_simulate", fake_life)
    monkeypatch.setattr(
        "src.services.memory_consolidator.MemoryConsolidator.upgrade_semantic_evidence",
        fake_semantic)

    cm = _make_chat_manager(tmp_path, monkeypatch)
    assert str(cm.storage.db_path).startswith(str(tmp_path)), \
        "冒烟测试又写到生产库了"
    cm.new_session_for_current_persona()
    cm.current_session.add_message(ChatMessage(role="user", content=USER_MSG))
    cm._exchange_count = 49  # get_ai_response 内 +1 → 50, 命中 8B 的 % 50 触发
    result = asyncio.run(cm.get_ai_response())

    assert result is not None, "必须有回复"
    assert not (result.metadata or {}).get("is_error"), \
        f"正常消息不得返回错误消息(接线炸点会吞回复): {result.content[:50]}"
    assert len(result.content) > 0

    # create_task 在 loop 关闭前未必跑完 —— 让出控制权排空任务
    async def drain():
        pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    asyncio.run(drain())

    assert calls["fact"] == 1, "fact_extractor 接线未触发"
    assert calls["core"] == 1, "core_memory 接线未触发"
    assert calls["life"] == 1, "life_simulator 接线未触发"
    assert calls["semantic"] == 1, "语义证据累积接线未触发"


def test_g3_smoke_uses_temp_db(tmp_path, monkeypatch):
    """门禁：冒烟 ChatManager 的库必须在 tmp_path 下，不许碰 data/chats.db。"""
    cm = _make_chat_manager(tmp_path, monkeypatch)
    assert str(cm.storage.db_path).startswith(str(tmp_path))


# ── G4 · 风格检查只记录，不重写（2026-10-27 去脚本化）──────────────

def test_g4_style_checks_do_not_rewrite(tmp_path, monkeypatch):
    """漂移/重复检测可以记录，但不许再生成一版覆盖她的话。"""
    import src.services.persona_checker as pc
    import src.services.persona_drift_detector as pdd

    async def _noop(*a, **k):
        return []

    async def _noop_life(*a, **k):
        return ""

    async def _noop_sem(*a, **k):
        return 0

    monkeypatch.setattr("src.services.fact_extractor.maybe_extract_and_save", _noop)
    monkeypatch.setattr("src.services.core_memory.maybe_apply_edits", _noop)
    monkeypatch.setattr("src.services.life_simulator.maybe_simulate", _noop_life)
    monkeypatch.setattr(
        "src.services.memory_consolidator.MemoryConsolidator.upgrade_semantic_evidence",
        _noop_sem)
    # 提醒抽取也是后台一跳，会用同一个 api_client.chat —— 不 pat 掉，
    # 主生成的调用数会被它污染，门禁测不出"风格重试"。
    monkeypatch.setattr("src.services.reminders.maybe_record", _noop)

    class _Drift:
        should_retry = True
        drift_score = 0.9
        drift_details = ["句长偏离"]
        correction_hint = "换一种说法"

    monkeypatch.setattr(
        pc.PersonaChecker, "check",
        lambda self, text, name: {"pass": True, "score": 1.0,
                                  "issues": ["测试"], "should_retry": False})
    monkeypatch.setattr(
        pdd.PersonaDriftDetector, "check",
        classmethod(lambda cls, text, name: _Drift()))

    cm = _make_chat_manager(tmp_path, monkeypatch)
    cm.new_session_for_current_persona()
    cm.current_session.add_message(ChatMessage(role="user", content=USER_MSG))
    result = asyncio.run(cm.get_ai_response())
    assert result is not None and "查表函数" in result.content
    assert len(cm.api_client.calls) == 1, (
        f"风格检查触发了二次生成: api.calls={len(cm.api_client.calls)}")


def test_g5_style_checks_are_log_only():
    """源码门禁：漂移/PCL/反重复的自动重写块不许回来。"""
    import inspect
    from src.core import chat_manager as cm

    src = inspect.getsource(cm.ChatManager.get_ai_response)
    for bad in ("人设出戏", "pcl_result", "换一种完全不同的表达方式重新回答",
                "重新用{persona.name}的风格回答",
                "retry_response = await self.api_client.chat"):
        assert bad not in src, f"风格检查还在自动重写: {bad!r}"
    assert "只记录，不重写" in src


def test_g2_no_undefined_names_in_chat_manager(pyflakes_clean_chat_manager):
    """chat_manager(+拆片) 静态无 undefined name(exchange_count 历史案底除外 —— 需单独裁决)"""
    # pyflakes 检查在 fixture 里跑; 这里只断言结果
    assert pyflakes_clean_chat_manager == []


_PYFLAKES_TARGETS = ("src/core/chat_manager.py",
                     "src/core/chat_parts/service_getters.py")


def _run_pyflakes(targets, module="pyflakes"):
    """共享运行器: pyflakes 没真跑成一律断言失败 —— 不许真空通过。

    审查补漏(2026-10-03): 旧夹具只看 stdout 里"undefined name"标签, 而
    pyflakes 缺失(`No module named ...`)或路径漂移(`No such file or
    directory`)时 rc=1 且 stdout 0 字节 ⇒ 过滤结果恒空 ⇒ 门禁静默变绿。
    现在三关: 模块在 / 路径在 / 正常退出(诊断只走 stdout, stderr 须空)。
    """
    import importlib.util
    import subprocess
    import sys
    from pathlib import Path
    assert importlib.util.find_spec(module) is not None, \
        f"{module} 没装 —— 门禁测不了, 不许当通过"
    missing = [p for p in targets if not Path(p).exists()]
    assert not missing, f"pyflakes 目标不存在(路径漂移?): {missing}"
    r = subprocess.run([sys.executable, "-m", module, *targets],
                       capture_output=True, text=True, timeout=120,
                       cwd=".")
    assert r.stderr.strip() == "", f"pyflakes 没正常执行: {r.stderr[:300]}"
    return r.stdout


def test_pyflakes_runner_has_teeth():
    """区分度自检: 模块缺失 / 路径漂移都必须红(旧夹具在这两种下静默绿)"""
    with pytest.raises(AssertionError):
        _run_pyflakes(["src/core/chat_manager.py"],
                      module="pyflakes_missing_xyz")
    with pytest.raises(AssertionError):
        _run_pyflakes(["src/core/no_such_file_xyz.py"])


@pytest.fixture
def pyflakes_clean_chat_manager():
    """拆分批(2026-10-03)起目标逐批扩面: chat_manager + chat_parts/**"""
    out = _run_pyflakes(_PYFLAKES_TARGETS)
    return [l for l in out.splitlines() if "undefined name" in l]
