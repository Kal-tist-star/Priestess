# -*- coding: utf-8 -*-
"""回归断言 + 沙箱屏蔽表（批次 2）

回归断言的失败方向很关键：**宁可红得过头，也不要放过**。一个永远绿的断言
等于没写；这里每条都验证"坏数据进来会红"。
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    path = _ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


rg = _load("sim_regress", "scripts/sim/regress.py")
sp = _load("sim_sandbox_policy", "scripts/sim/sandbox_policy.py")


def _scn(**assert_over) -> dict:
    merged = dict(rg.DEFAULT_ASSERT)
    merged.update(assert_over)
    return {"name": "t", "assert": merged}


def _sum(**over) -> dict:
    base = {"rounds": 10, "ok": 10, "failed": 0, "bridge_calls": 10,
            "tool_calls": 0, "tool_names": [], "tool_unknown": 0,
            "signals": [], "suspicious_zero_calls": False, "wall_s": 3.0}
    base.update(over)
    return base


# ── 断言 ──────────────────────────────────────────────────────────────────

def test_healthy_summary_passes():
    assert rg.check(_scn(), _sum()) == []


def test_failed_rounds_flagged():
    v = rg.check(_scn(), _sum(failed=1, ok=9))
    assert any("失败轮" in x for x in v)


def test_zero_bridge_calls_flagged():
    v = rg.check(_scn(), _sum(bridge_calls=0))
    assert any("bridge 调用" in x for x in v)


def test_success_ratio_flagged():
    v = rg.check(_scn(ok_min_ratio=1.0), _sum(ok=8, rounds=10))
    assert any("成功率" in x for x in v)


def test_error_signals_flagged():
    v = rg.check(_scn(error_signals_max=0),
                 _sum(signals=[{"level": "ERROR", "msg": "炸了"}]))
    assert any("ERROR 信号" in x for x in v)
    # WARNING 不算
    assert rg.check(_scn(), _sum(signals=[{"level": "WARNING", "msg": "w"}])) == []


def test_unknown_tool_flagged():
    v = rg.check(_scn(no_unknown_tool=True), _sum(tool_unknown=2))
    assert any("不存在的工具" in x for x in v)
    assert rg.check(_scn(no_unknown_tool=False), _sum(tool_unknown=2)) == []


def test_tool_calls_min_and_expected_tools():
    assert any("工具调用" in x for x in rg.check(_scn(tool_calls_min=3), _sum(tool_calls=1)))
    v = rg.check(_scn(tools_used_any=["remember_about_me"]),
                 _sum(tool_calls=1, tool_names=["search_memory"]))
    assert any("期望工具" in x for x in v)
    assert rg.check(_scn(tools_used_any=["remember_about_me"]),
                    _sum(tool_calls=1, tool_names=["remember_about_me"])) == []


def test_wall_cap_and_zero_call_suspicion():
    assert any("墙钟" in x for x in rg.check(_scn(max_wall_s=1), _sum(wall_s=9.0)))
    assert any("没走通" in x for x in rg.check(_scn(), _sum(suspicious_zero_calls=True)))


def test_load_scenario_fills_defaults(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"name": "x", "persona": "银狼",
                             "assert": {"failed_max": 2}}), encoding="utf-8")
    scn = rg.load_scenario(p)
    assert scn["rounds"] == 10 and scn["trust_tier"] == 3
    assert scn["assert"]["failed_max"] == 2
    assert scn["assert"]["bridge_calls_min"] == 1      # 缺的从默认补


def test_shipped_scenarios_are_valid():
    """仓库里的沉淀场景必须能被加载且断言键合法。"""
    files = sorted((_ROOT / "scripts/sim/scenarios").glob("*.json"))
    assert files, "场景库空了"
    for f in files:
        scn = rg.load_scenario(f)
        assert scn.get("persona"), f"{f.name} 缺 persona"
        extra = set(scn["assert"]) - set(rg.DEFAULT_ASSERT)
        assert not extra, f"{f.name} 有未知断言键 {extra}"


# ── 屏蔽表 ────────────────────────────────────────────────────────────────

def test_blocked_table_covers_the_dangerous_groups():
    for name in ("computer_fs", "computer_shell", "computer_python",
                 "web_search", "open_url", "post_qzone",
                 "change_my_avatar", "change_my_signature", "collect_stickers_to_qq"):
        assert sp.is_blocked(name), f"{name} 应当被屏蔽"
    for name in ("remember_about_me", "search_memory", "remind_me_at",
                 "list_my_reminders", "skill_load"):
        assert not sp.is_blocked(name), f"{name} 不该被屏蔽"


def test_visible_tools_keeps_everything_by_design():
    names = ["computer_fs", "remember_about_me"]
    assert sp.visible_tools(names) == names


def test_wrap_execute_blocks_and_records():
    from src.tools.spec import ToolResult

    sink: list = []
    calls: list = []

    async def original(spec, args, ctx):
        calls.append(spec.name)
        return ToolResult.done("原样执行")

    guarded = sp.wrap_execute(original, sink)
    spec = SimpleNamespace(name="computer_shell")
    res = asyncio.run(guarded(spec, {"cmd": "dir"}, None))
    assert res.ok is False and "屏蔽" in res.text
    assert calls == []                       # 原函数没被调
    assert sink and sink[0]["tool"] == "computer_shell"
    assert sink[0]["reason"]


def test_wrap_execute_passes_safe_tool_through():
    from src.tools.spec import ToolResult

    async def original(spec, args, ctx):
        return ToolResult.done(f"执行了 {spec.name}")

    guarded = sp.wrap_execute(original, [])
    res = asyncio.run(guarded(SimpleNamespace(name="remember_about_me"), {}, None))
    assert res.ok and "remember_about_me" in res.text


def test_block_message_tells_model_not_to_retry():
    msg = sp.block_message("computer_fs")
    assert "不要重复调用" in msg
