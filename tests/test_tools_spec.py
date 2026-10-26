# -*- coding: utf-8 -*-
"""工具规格与危险闸门禁（2026-10-27）

`danger` 一开始只是个标签 —— `execute()` 从没读过它。也就是说 `computer_shell`
登记成 destructive 之后**照样能裸跑任意命令**。本文件钉死"标签必须落到行为上"。

变异方式（应让对应条变红）:
  G-TS1: `_danger_gate` 永远返回空串 —— destructive 工具裸奔
  G-TS2: confirm 级也被拒 —— 主人自己要求的建提醒/改签名全部做不了
  G-TS3: 闸门排在参数校验之后 —— 参数对了一次危险动作就出去了
  G-TS4: 确认回调抛异常时放行 —— 闸门坏了反而开门
  G-TS5: 描述太短的规格能注册成功 —— 模型只能靠描述选工具
  G-TS6: 同名工具能注册两次 —— 后注册的悄悄覆盖前一个
"""

import asyncio
from types import SimpleNamespace

import pytest

from src.tools import spec as ts
from src.tools.spec import (
    DANGER_CONFIRM,
    DANGER_DESTRUCTIVE,
    DANGER_SAFE,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)


def _run(coro):
    return asyncio.run(coro)


async def _ok(args, ctx):
    return ToolResult.done("做完了")


def _spec(name="demo_tool", danger=DANGER_SAFE, desc="测试用工具，描述足够长到能通过校验",
          group=ts.GROUP_QQ):
    return ToolSpec(name=name, description=desc, danger=danger, group=group,
                    parameters={"type": "object", "properties": {
                        "what": {"type": "string", "description": "做什么"}},
                        "required": ["what"]},
                    handler=_ok)


_CTX = ToolContext(persona_name="大肥鱼", contact_id="owner:大肥鱼")


# ── 危险闸 ──────────────────────────────────────────────────


def test_safe_tool_always_runs(monkeypatch):
    monkeypatch.delenv("PURESIS_TOOL_ALLOW", raising=False)
    result = _run(ts.execute(_spec(danger=DANGER_SAFE), {"what": "看看"}, _CTX))
    assert result.ok is True


def test_confirm_tool_runs_by_default(monkeypatch):
    """G-TS2：建提醒 / 改签名是主人自己要求的，默认就该跑。"""
    monkeypatch.delenv("PURESIS_TOOL_ALLOW", raising=False)
    result = _run(ts.execute(_spec(danger=DANGER_CONFIRM), {"what": "六点"}, _CTX))
    assert result.ok is True, "confirm 级被拦了 —— 提醒和改签名全部做不了"


def test_destructive_tool_is_blocked_by_default(monkeypatch):
    """G-TS1：跑命令默认必须拦住。"""
    monkeypatch.delenv("PURESIS_TOOL_ALLOW", raising=False)
    result = _run(ts.execute(_spec(name="computer_shell", danger=DANGER_DESTRUCTIVE),
                            {"what": "dir"}, _CTX))
    assert result.ok is False
    assert "PURESIS_TOOL_ALLOW" in result.text, "没告诉模型/主人怎么打开"


def test_destructive_tool_runs_when_owner_allows(monkeypatch):
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "all")
    result = _run(ts.execute(_spec(name="computer_shell", danger=DANGER_DESTRUCTIVE),
                            {"what": "dir"}, _CTX))
    assert result.ok is True


def test_destructive_tool_can_be_allowed_per_group(monkeypatch):
    """细粒度：只放开 computer 组，不用全开。"""
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "computer")
    result = _run(ts.execute(_spec(name="computer_shell", danger=DANGER_DESTRUCTIVE,
                                   group=ts.GROUP_COMPUTER), {"what": "dir"}, _CTX))
    assert result.ok is True


def test_confirm_hook_can_deny(monkeypatch):
    """GUI 弹窗那条路：回调说不，就不执行。"""
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "all")
    ctx = ToolContext(persona_name="大肥鱼")
    ctx.extras["tool_confirm"] = lambda spec: False
    result = _run(ts.execute(_spec(danger=DANGER_CONFIRM), {"what": "x"}, ctx))
    assert result.ok is False
    assert "没同意" in result.text


def test_confirm_hook_exception_keeps_the_door_shut(monkeypatch):
    """G-TS4：闸门自己坏了，必须关门而不是开门。"""
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "all")
    ctx = ToolContext(persona_name="大肥鱼")

    def boom(spec):
        raise RuntimeError("弹窗炸了")

    ctx.extras["tool_confirm"] = boom
    result = _run(ts.execute(_spec(danger=DANGER_DESTRUCTIVE), {"what": "x"}, ctx))
    assert result.ok is False


def test_danger_gate_runs_before_arg_validation(monkeypatch):
    """G-TS3：参数不合法时也不能把危险动作放出去。"""
    monkeypatch.delenv("PURESIS_TOOL_ALLOW", raising=False)
    ran = []

    async def spy(args, ctx):
        ran.append(args)
        return ToolResult.done("跑了")

    spec = ToolSpec(name="computer_shell", description="跑一条系统命令，测试用",
                    danger=DANGER_DESTRUCTIVE,
                    parameters={"type": "object", "properties": {
                        "what": {"type": "string", "description": "命令"}},
                        "required": ["what"], "additionalProperties": False},
                    handler=spy)
    # 故意给一个 schema 之外的键 + 缺必填
    result = _run(ts.execute(spec, {"nope": 1}, _CTX))
    assert result.ok is False
    assert ran == []


# ── 规格自检 ────────────────────────────────────────────────


def _register(spec):
    """注册即校验 —— 规格写错的唯一出口就在 register()。"""
    ToolRegistry().register(spec)


def test_short_description_is_rejected():
    """G-TS5：描述写不清的工具，模型只能靠猜。"""
    with pytest.raises(ValueError):
        _register(_spec(desc="做事情"))


def test_duplicate_tool_name_is_rejected():
    """G-TS6：同名注册两次会让前一个悄悄失效。"""
    reg = ToolRegistry()
    reg.register(_spec(name="same_name"))
    with pytest.raises(ValueError):
        reg.register(_spec(name="same_name"))


def test_schema_must_be_object():
    with pytest.raises(ValueError):
        _register(ToolSpec(name="bad_tool", description="描述写得足够长足够清楚",
                           parameters={"type": "array"}, handler=_ok))


def test_param_without_description_is_rejected():
    with pytest.raises(ValueError):
        _register(ToolSpec(name="bad_tool", description="描述写得足够长足够清楚",
                           parameters={"type": "object", "properties": {
                               "x": {"type": "string"}}}, handler=_ok))


# ── 注册表 ──────────────────────────────────────────────────


def test_default_groups_exclude_computer(monkeypatch):
    """computer 组能读写整台机器 —— 它不该随升级自动出现。"""
    monkeypatch.delenv("PURESIS_TOOLS", raising=False)
    groups = ts.enabled_groups()
    assert ts.GROUP_COMPUTER not in groups


def test_all_group_opens_computer(monkeypatch):
    monkeypatch.setenv("PURESIS_TOOLS", "all")
    assert ts.GROUP_COMPUTER in ts.enabled_groups()
    reg = ts.build_registry()
    assert any(n.startswith("computer_") for n in reg.names())


def test_registry_subset_filters_by_entry():
    reg = ToolRegistry()
    reg.register(ToolSpec(name="chat_only", description="只在桌面主对话里用的工具",
                          parameters={"type": "object", "properties": {}},
                          handler=_ok, entries=("chat",)))
    reg.register(ToolSpec(name="qq_only", description="只在 QQ 回复链路里用的工具",
                          parameters={"type": "object", "properties": {}},
                          handler=_ok, entries=("qq",)))
    assert [s.name for s in reg.subset(entry="chat")] == ["chat_only"]
    assert [s.name for s in reg.subset(entry="qq")] == ["qq_only"]
