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
import json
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


# ── 时限闸（2026-10-28）─────────────────────────────────────
#
# 此前 `execute()` 是裸 `await spec.handler(...)`：工具一卡住（网页不响应、
# 外部进程不退出、bridge 那头没人接），整个工具循环就停在那行 —— 主人那边
# 既没有回复也没有报错，只有"她不理我"。下面钉死"到点必须掐断，且这一轮
# 还能往前走"。
#
# 变异方式（应让对应条变红）:
#   G-TO1: 去掉 wait_for（回到裸 await）—— 卡住的工具把整轮拖死
#   G-TO2: 时限压到 0 或极小 —— 正常工具被误杀
#   G-TO3: resolve_timeout 永远返回同一个数 —— 抓网页和读本地库共用一个时限
#   G-TO4: 超时不打 timeout 标记 —— 台账里读成"工具 bug"，排查方向被带偏


async def _slow(args, ctx):
    """模拟卡死的工具：不抛异常，就是不返回。"""
    await asyncio.sleep(30)
    return ToolResult.done("不该走到这里")


def _spec_with(name, handler, group=ts.GROUP_MEMORY, timeout=0.0, danger=DANGER_SAFE):
    return ToolSpec(name=name, description="测试用工具，描述足够长到能通过校验",
                    danger=danger, group=group, timeout=timeout,
                    parameters={"type": "object", "properties": {
                        "what": {"type": "string", "description": "做什么"}},
                        "required": ["what"]},
                    handler=handler)


def test_timeout_kills_a_hung_tool():
    """G-TO1：卡住的工具必须被掐断，回来的是"失败"而不是异常或挂起。"""
    result = _run(ts.execute(_spec_with("hung_probe", _slow, timeout=0.05),
                             {"what": "随便"}, _CTX))
    assert result.ok is False
    assert result.data.get("timeout") is True, "超时没被标记，台账里会读成工具 bug"
    assert "掐断" in result.text, "没告诉模型发生了什么"
    assert "别原样再调" in result.text, "没告诉模型下一步该怎么办"


def test_fast_tool_is_not_killed():
    """G-TO2：闸不能误杀正常工具 —— 全掐也"绿"的用例没有意义。"""
    result = _run(ts.execute(_spec_with("quick_probe", _ok, timeout=0.05),
                             {"what": "随便"}, _CTX))
    assert result.ok is True
    assert not result.data.get("timeout")


def test_group_defaults_and_explicit_override():
    """G-TO3：时限按分组给值，工具可以自己声明覆盖。"""
    web = _spec_with("web_probe", _ok, group=ts.GROUP_WEB)
    mem = _spec_with("mem_probe", _ok, group=ts.GROUP_MEMORY)
    assert ts.resolve_timeout(web) == ts.GROUP_TIMEOUTS[ts.GROUP_WEB]
    assert ts.resolve_timeout(mem) == ts.GROUP_TIMEOUTS[ts.GROUP_MEMORY]
    assert ts.resolve_timeout(mem) < ts.resolve_timeout(web), \
        "抓网页和读本地库不该共用一个时限"
    own = _spec_with("own_probe", _ok, group=ts.GROUP_WEB, timeout=7.0)
    assert ts.resolve_timeout(own) == 7.0, "工具自己声明的时限没生效"
    odd = _spec_with("odd_probe", _ok, group="没登记过的组")
    assert ts.resolve_timeout(odd) == ts.DEFAULT_TIMEOUT


def test_timeout_is_audited(tmp_path, monkeypatch):
    """G-TO4：超时要进台账 —— 否则"她为什么没回"事后永远查不出来。"""
    monkeypatch.delenv("PURESIS_AUDIT_DIR", raising=False)
    ts.set_audit_dir(tmp_path)
    try:
        _run(ts.execute(_spec_with("audit_hung", _slow, timeout=0.05),
                        {"what": "随便"}, _CTX))
        ok_row = _run(ts.execute(_spec_with("audit_fine", _ok, timeout=5.0),
                                 {"what": "随便"}, _CTX))
    finally:
        ts.set_audit_dir(None)
    assert ok_row.ok is True
    rows = [json.loads(line) for line in
            (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    by_tool = {r["tool"]: r for r in rows}
    assert by_tool["audit_hung"]["timeout"] is True
    assert by_tool["audit_hung"]["ok"] is False
    assert by_tool["audit_fine"]["timeout"] is False


def test_computer_group_budget_covers_its_own_ceiling():
    """G-TO5：computer 组的兜底时限必须盖住工具自己声明的上限。

    `computer_shell` / `computer_python` 允许调用方传 `timeout_s`，最多
    `computer._MAX_TIMEOUT`。组兜底比它小的时候会出现这种事：子进程按 300 秒
    在跑，`wait_for` 在 180 秒就掐断 —— 日志写"工具超时被掐断"，可那个进程
    还在后台跑完。她以为没做成，其实做成了。静默跑完比失败更难查。
    """
    from src.tools import computer

    budget = ts.GROUP_TIMEOUTS[ts.GROUP_COMPUTER]
    assert budget > computer._MAX_TIMEOUT, (
        f"组时限 {budget}s 盖不住工具上限 {computer._MAX_TIMEOUT}s："
        f"子进程会被丢在后台继续跑")
