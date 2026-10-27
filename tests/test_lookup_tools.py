# -*- coding: utf-8 -*-
"""她主动查：search_memory / read_group_history 门禁（2026-10-28）

两个工具的共同纪律：**归属过滤必须进 SQL 层**（MS-2 / GH-3）——
注入侧的规矩（"突然什么都想不起来"病灶）工具侧一条不许破。

MS-1  主人路径查得到，格式带时间/谁说的
MS-2  非主人路径只看"关于谁"的记忆（owner_id 进 SQL，不是拿回来再筛）
MS-3  空结果说人话，不是空成功
MS-4  经正式 execute()（闸门 + 审计同一口径）
GH-1  桌面/私聊里物理无意义 → fail 说人话
GH-2  群会话读最近 N 条：别人的带名字、她的标"你"
GH-3  群与群不互看（ID-5）：当前群的工具翻不到别的群一个字
GH-4  count 截断 + 空会话人话
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from src.models.chat_message import ChatMessage, ChatSession
from src.services.keyword_extractor import extract_keywords
from src.services.storage_service import StorageService
from src.tools import builtin_qq as bq
from src.tools import builtin_memory as bm
from src.tools.spec import ToolContext, ToolResult, build_registry, execute

PERSONA = "大肥鱼"


def _run(coro):
    return asyncio.run(coro)


def _seed(st, owner_id, user, ai="好", keywords=None):
    """keywords 显式给时绕过抽取器——MS-2 钉的是归属过滤，不是抽取质量
    （抽取器会把"团子特别能吃"切成 n-gram 片段"团子特"，查询词就匹配不上了）。"""
    kw = extract_keywords(user) or {}
    st.save_memory(
        persona_id=PERSONA, user_msg=user, ai_msg=ai,
        keywords=list(keywords) if keywords is not None
        else list(kw.get("keywords") or []),
        topics=list(kw.get("topics") or []),
        entities=kw.get("entities") or None,
        owner_id=owner_id,
    )


class _CM:
    """够用的 ChatManager 假身：storage + 联系人上下文。"""

    def __init__(self, storage, cc=None, session=None):
        self.storage = storage
        self._cc = cc
        self.current_session = session

    def _current_contact_context(self, persona):
        return self._cc


def _search_ctx(st, cm):
    return ToolContext(persona_name=PERSONA, chat_manager=cm,
                       extras={"storage": st})


# ── MS: search_memory ────────────────────────────────────────

def test_ms1_owner_path_finds_and_formats(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    _seed(st, None, "我最近在玩崩铁，卡在模拟宇宙第六层")
    cm = _CM(st)   # 没有 cc → 主人路径，owner_id 不过滤
    res = _run(bm._search({"query": "崩铁 模拟宇宙"}, _search_ctx(st, cm)))
    assert res.ok and "翻到了" in res.text
    assert "崩铁" in res.text and "你回" in res.text
    assert res.data == {} or "memory_search" not in res.data


def test_ms2_non_owner_filtered_in_sql(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    _seed(st, "qq:10001", "团子是我的猫", keywords=["团子"])
    _seed(st, "qq:10002", "煤球是我的猫", keywords=["煤球"])
    # 群里发言人是 10002：只能翻到煤球，翻不到团子 —— 团子是 10001 的事
    cm = _CM(st, cc=SimpleNamespace(is_owner=False, owner_id="qq:10002"))
    res = _run(bm._search({"query": "团子 煤球"}, _search_ctx(st, cm)))
    assert res.ok and "煤球" in res.text and "团子" not in res.text


def test_ms3_empty_result_is_honest(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    cm = _CM(st)
    res = _run(bm._search({"query": "完全不存在的星座"}, _search_ctx(st, cm)))
    assert res.ok and "没翻到" in res.text


def test_ms4_through_registry(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    _seed(st, None, "他说他下周要去成都出差")
    cm = _CM(st)
    reg = build_registry()
    spec = reg.get("search_memory")
    assert spec is not None and spec.danger == "safe"
    res = _run(execute(spec, {"query": "成都 出差"}, _search_ctx(st, cm)))
    assert isinstance(res, ToolResult) and res.ok and "成都" in res.text


# ── GH: read_group_history ───────────────────────────────────

def _group_session(st, contact_id, rows):
    """rows: [(role, sender_name, content)] → 落一条真实会话。"""
    now = datetime.now()
    msgs = []
    for i, (role, name, text) in enumerate(rows):
        meta = {}
        if role == "user":
            meta = {"sender_name": name, "sender_id": name,
                    "contact_id": contact_id}
        msgs.append(ChatMessage(
            role=role, content=text,
            timestamp=now + timedelta(seconds=i),
            metadata=meta))
    session = ChatSession(
        id=f"s-{contact_id}", title=contact_id, persona_id=PERSONA,
        messages=msgs, metadata={"contact_id": contact_id})
    assert st.save_session(session)
    return session


def _gh_ctx(st, contact_id):
    cm = _CM(st, session=ChatSession(
        id="cur", title="cur", persona_id=PERSONA,
        metadata={"contact_id": contact_id}))
    return ToolContext(persona_name=PERSONA, chat_manager=cm,
                       extras={"storage": st})


def test_gh1_not_in_group_fails(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    res = _run(bq._group_history({}, _gh_ctx(st, "owner:大肥鱼")))
    assert not res.ok and "不在群里" in res.text


def test_gh2_group_history_with_names(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    _group_session(st, "qq:group:123", [
        ("user", "张三", "今晚有人打球吗"),
        ("assistant", "", "算我一个，七点老地方"),
        ("user", "李四", "我也来"),
    ])
    res = _run(bq._group_history({}, _gh_ctx(st, "qq:group:123")))
    assert res.ok and "张三" in res.text and "李四" in res.text
    assert "算我一个" in res.text and "你:" in res.text


def test_gh3_groups_do_not_leak_each_other(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    _group_session(st, "qq:group:123", [("user", "张三", "A 群的悄悄话")])
    _group_session(st, "qq:group:456", [("user", "王五", "B 群的秘密")])
    res = _run(bq._group_history({}, _gh_ctx(st, "qq:group:123")))
    assert res.ok and "A 群的悄悄话" in res.text
    assert "B 群的秘密" not in res.text and "王五" not in res.text


def test_gh4_count_truncates_and_empty_speaks(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    rows = [("user", f"群友{i}", f"消息{i}") for i in range(30)]
    _group_session(st, "qq:group:123", rows)
    res = _run(bq._group_history({"count": 5}, _gh_ctx(st, "qq:group:123")))
    assert res.ok and "5 条" in res.text and "消息0" not in res.text
    assert "消息29" in res.text

    res2 = _run(bq._group_history({}, _gh_ctx(st, "qq:group:789")))
    assert res2.ok and "还没有聊天记录" in res2.text


from types import SimpleNamespace  # noqa: E402  (MS-2 用)


def test_both_registered():
    """直调测试测不出"注册表里名字写错"——注册自检单独一条。"""
    reg = build_registry()
    assert reg.get("search_memory") is not None
    assert reg.get("read_group_history") is not None
