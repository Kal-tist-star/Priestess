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

import pytest

from src.core.chat_manager import ChatManager
from src.models.config import ConfigManager
from src.models.persona import PersonaManager
from src.models.chat_message import ChatMessage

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


@pytest.mark.asyncio if False else pytest.mark.skipif(False, reason="")
def _noop():
    pass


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

    cm = ChatManager(MockAPI(), PersonaManager(), ConfigManager())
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


def test_g2_no_undefined_names_in_chat_manager(pyflakes_clean_chat_manager):
    """chat_manager 静态无 undefined name(exchange_count 历史案底除外 —— 需单独裁决)"""
    # pyflakes 检查在 fixture 里跑; 这里只断言结果
    assert pyflakes_clean_chat_manager == []


@pytest.fixture
def pyflakes_clean_chat_manager():
    import subprocess
    import sys
    r = subprocess.run(
        [sys.executable, "-m", "pyflakes", "src/core/chat_manager.py"],
        capture_output=True, text=True, timeout=120,
        cwd=".",
    )
    undefined = [l for l in r.stdout.splitlines() if "undefined name" in l]
    return undefined
