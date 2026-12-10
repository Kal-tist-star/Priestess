# -*- coding: utf-8 -*-
"""群资料工具门禁（2026-12-10）

只读工具最容易出的错是**装作查到了**：桥没连上返回一个空列表，她就会
说"群里一个人都没有"。所以这里每个失败分支都必须是一句人话 + `ok=False`。
"""

from __future__ import annotations

import asyncio

from src.tools import builtin_group as G
from src.tools.spec import ToolContext, build_registry

GROUP = ("group_info",)


def _run(coro):
    return asyncio.run(coro)


class FakeBridge:
    def __init__(self, info=None, members=None, boom: bool = False):
        self.info = info or {}
        self.members = members or []
        self.boom = boom
        self.calls = []

    async def call_action(self, action, params, timeout=None):
        self.calls.append((action, params))
        if self.boom:
            raise RuntimeError("风控拦截")
        return self.info if action == "get_group_info" else self.members


def _ctx(bridge=None, cid: str = "qq:group:456:789", group: bool = True) -> ToolContext:
    return ToolContext(contact_id=cid, is_group=group, persona_name="普瑞赛斯",
                       bridge=bridge)


def _call(ctx, **args):
    spec = build_registry().get("group_info")
    assert spec is not None
    return _run(spec.handler(args, ctx))


def test_registered():
    reg = build_registry()
    for name in GROUP:
        assert reg.get(name) is not None, name


def test_description_says_read_only():
    desc = build_registry().get("group_info").description
    assert "只读" in desc
    assert "踢人" in desc or "禁言" in desc      # 明说它做不到什么


def test_private_chat_refuses_instead_of_guessing_a_group():
    r = _call(_ctx(bridge=FakeBridge(), cid="qq:12345", group=False), action="summary")
    assert not r.ok
    assert "群" in r.text


def test_three_segment_non_group_id_is_not_a_group():
    """`qq:friend:123` 也有三段 —— 群号只在第二段字面是 group 时才算。"""
    r = _call(_ctx(bridge=FakeBridge(), cid="qq:friend:12345", group=False), action="summary")
    assert not r.ok
    assert "群" in r.text

def test_missing_bridge_says_so():
    r = _call(_ctx(bridge=None), action="summary")
    assert not r.ok
    assert "没连上" in r.text


def test_summary_reports_name_and_member_count():
    bridge = FakeBridge(info={"group_name": "测试群", "member_count": 42,
                              "max_member_count": 200})
    r = _call(_ctx(bridge=bridge), action="summary")
    assert r.ok
    assert "测试群" in r.text and "42" in r.text
    assert bridge.calls[0][0] == "get_group_info"
    assert bridge.calls[0][1]["group_id"] == 456


def test_members_sorted_owner_admin_member_and_capped():
    members = [{"user_id": i, "nickname": f"路人{i}", "role": "member"} for i in range(10)]
    members += [{"user_id": 900, "nickname": "群主", "role": "owner"},
                {"user_id": 901, "nickname": "管理", "role": "admin"}]
    r = _call(_ctx(bridge=FakeBridge(members=members)), action="members", limit=3)
    assert r.ok
    lines = r.text.splitlines()
    assert "群主" in lines[1]
    assert "管理" in lines[2]
    assert "还有 9 人" in r.text


def test_members_prefers_card_over_nickname():
    members = [{"user_id": 1, "nickname": "QQ昵称", "card": "群名片", "role": "member"}]
    r = _call(_ctx(bridge=FakeBridge(members=members)), action="members")
    assert "群名片" in r.text
    assert "QQ昵称" not in r.text


def test_admins_lists_only_owner_and_admin():
    members = [{"user_id": 1, "nickname": "路人", "role": "member"},
               {"user_id": 2, "nickname": "群主", "role": "owner"},
               {"user_id": 3, "nickname": "管理", "role": "admin"}]
    r = _call(_ctx(bridge=FakeBridge(members=members)), action="admins")
    assert r.ok
    assert "群主" in r.text and "管理" in r.text
    assert "路人" not in r.text


def test_admins_empty_is_not_an_error():
    r = _call(_ctx(bridge=FakeBridge(members=[])), action="admins")
    assert r.ok
    assert "没有" in r.text


def test_bridge_error_becomes_sentence_not_exception():
    r = _call(_ctx(bridge=FakeBridge(boom=True)), action="summary")
    assert not r.ok
    assert "权限" in r.text or "拿不到" in r.text


def test_empty_member_list_is_not_reported_as_empty_group():
    """空列表可能是桥的假象 —— 不许说成「群里没人」。"""
    r = _call(_ctx(bridge=FakeBridge(members=[])), action="members")
    assert not r.ok


def test_unknown_action_rejected():
    assert not _call(_ctx(bridge=FakeBridge()), action="kick").ok
