# -*- coding: utf-8 -*-
r"""dsh 工具的门禁（2026-11-02）

守三类东西，都不是"能跑就行"：

1. **可见性**。`dsh_run` 在群里必须**从 schema 里消失**，不是"调了会拒"。
   群里问一句"你能跑命令吗"，她连这个选项都不该看见。
2. **cwd 边界**。dsh 的 workspace 就是它的 cwd —— 边界一破，`/` 和整个盘
   没有区别。这条没有"确认"可以覆盖，只有拒。
3. **状态机**。running / done / failed / unknown 四种状态各自的措辞决定了她
   下一句怎么跟主人说。说错"跑完了"比说错"失败了"严重得多。

不测真调用 LLM：那要 key、要网络、要几十秒，跑在门禁里只会变成"偶尔红一次
没人管"。真链路的证据在 `D:\AI\tmp\probe_dsh_tool.py` 的实跑记录里。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from src.tools import builtin_dsh as B
from src.tools.spec import ToolContext, build_registry


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    """把 data 根钉到临时目录，别往用户真实的 data/dsh_runs 里拉屎。"""
    monkeypatch.setattr(B, "data_root", lambda: tmp_path)
    (tmp_path / "dsh_runs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dsh_workspace").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dsh_home").mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.fixture()
def ctx():
    return ToolContext(persona_name="银狼", contact_id="owner:银狼", is_owner=True)


@pytest.fixture(autouse=True)
def _computer_group(monkeypatch):
    """把 computer 组打开。

    默认配置里它是关的（那是有意的：能读写整台机器的工具该由主人亲手开）。
    但门禁要测的正是"打开之后长什么样"，所以这里显式开，而不是去改默认值。
    """
    monkeypatch.setenv("PURESIS_TOOLS", "qq,memory,web,computer")


def _spec(name: str):
    reg = build_registry()
    spec = reg.get(name)
    assert spec is not None, f"{name} 没注册进表 —— 组没开？还是 register_into 漏了？"
    return spec


# ------------------------------------------------------------------ 可见性
def test_dsh_tools_are_owner_only_and_reach_qq():
    """主人私聊里 QQ 侧能看见；群里看不见。"""
    reg = build_registry()
    owner = {s.name for s in reg.subset(entry="qq", owner_only_ok=True)}
    group = {s.name for s in reg.subset(entry="qq", owner_only_ok=False)}

    assert "dsh_run" in owner, "主人私聊里应该能派活"
    assert "dsh_result" in owner, "查结果也该能用"
    assert "dsh_run" not in group, (
        "群里必须看不见 dsh_run —— 群消息会直接飞到别人屏幕上，"
        "而 dsh 能改这台机器上的文件")
    assert "dsh_result" not in group


def test_dsh_tools_live_in_the_computer_group():
    """归 computer 组：`PURESIS_TOOLS` 没开这一组时它就不该出现。

    单开一组会让人以为"关掉 dsh 就等于关了手"，而 computer 组本来就是
    "能真的动这台机器"的那一组，混在一个开关下面才诚实。
    """
    for name in ("dsh_run", "dsh_result"):
        assert _spec(name).group == B.GROUP_COMPUTER


def test_dsh_run_is_confirm_not_destructive():
    """两档的区别在 QQ 侧才看得出来。

    confirm 在 QQ 里免确认直放（那边没有弹窗），destructive 要
    `PURESIS_TOOL_ALLOW`。这里钉的是"她能在 QQ 里干活"，同时靠
    owner_only 拦群 —— 两把锁是**独立**的，少一把都不行。
    """
    spec = _spec("dsh_run")
    assert spec.danger == B.DANGER_CONFIRM
    assert spec.owner_only is True
    assert ("chat" in spec.entries) and ("qq" in spec.entries)


# ------------------------------------------------------------------ cwd
def test_cwd_outside_workspace_is_refused(ws):
    path, why = B._resolve_cwd(r"D:\普瑞塞斯")
    assert path == B.workspace_root().resolve()
    assert "只能在" in why, "拒绝理由要能让模型原样转述给主人"


def test_cwd_parent_traversal_is_refused(ws):
    """`..` 穿出去也算越界 —— `resolve()` 之后再看前缀，不做字符串比较。"""
    _path, why = B._resolve_cwd("../../..")
    assert why, "用 ../ 爬出 workspace 必须被拒"


def test_cwd_inside_workspace_is_accepted(ws):
    sub = B.workspace_root() / "proj"
    sub.mkdir()
    path, why = B._resolve_cwd("proj")
    assert not why
    assert path == sub.resolve()


def test_cwd_missing_dir_is_refused(ws):
    _path, why = B._resolve_cwd("nope")
    assert "不存在" in why


# ------------------------------------------------------------------ 解析
def test_scan_reads_the_event_stream(ws, tmp_path):
    """`--json` 事件流 → 她要回述的三样东西：终答、命令、会话号。"""
    run_dir = B.runs_root() / "run-abc"
    run_dir.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "session", "sessionId": "session-1"},
        {"type": "status", "state": "running"},
        {"type": "text", "text": "我先看一下仓库"},
        {"type": "tool_call", "name": "pwsh", "args": {"command": "pytest -q"}},
        {"type": "final", "text": "跑完了，全绿"},
        {"type": "__exit__", "code": 0},
    ]
    (run_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in lines),
        encoding="utf-8")

    got = B._scan(run_dir / "events.jsonl")
    assert got["session"] == "session-1"
    assert got["final"] == "跑完了，全绿"
    assert got["exit_code"] == 0
    assert len(got["commands"]) == 1 and "pytest -q" in got["commands"][0]


def test_scan_tolerates_non_json_lines(ws, tmp_path):
    """CLI 在插件加载失败时往 stdout 写诊断，不是 JSON。

    那时候更该看到那句诊断；解析器一炸，用户拿到的就是"解析失败"三个字，
    而真正的死因躺在被吞掉的那行里。
    """
    run_dir = B.runs_root() / "run-bad"
    run_dir.mkdir(parents=True, exist_ok=True)
    p = run_dir / "events.jsonl"
    p.write_text(
        '{"type":"final","text":"ok"}\n'
        "Error: cannot find module cordis\n",
        encoding="utf-8")
    got = B._scan(p)
    assert got["final"] == "ok"
    assert got["bad_lines"] == 1


def test_scan_missing_file_is_empty_not_an_exception(ws):
    got = B._scan(B.runs_root() / "run-nope" / "events.jsonl")
    assert got["final"] == "" and got["commands"] == []


# ------------------------------------------------------------------ 状态
def test_brief_says_what_is_still_running(ws):
    """running 的措辞必须给出 run_id 和"过会儿再查"—— 她在 QQ 里只能靠这句话。"""
    text = B._brief({"status": "running", "commands": ["pwsh pytest -q"]},
                    "run-x", 120.0)
    assert "还没跑完" in text
    assert "run-x" in text
    assert "dsh_result" in text, "不给出下一步，她就会干等着"


def test_brief_reports_failure_with_stderr_tail(ws):
    text = B._brief(
        {"status": "failed", "exit_code": 1, "stderr_tail": "dsh: MISSING_CREDENTIAL"},
        "run-y", 12.0)
    assert "跑失败了" in text
    assert "MISSING_CREDENTIAL" in text, "死因要能原样转述"


def test_stale_running_becomes_unknown(ws):
    """跑了半小时还没退出码，只可能是程序中途被关过。

    这时候继续说"还在跑"就是骗人：主人会一直等一件永远不会回来的事。
    """
    run_id = "run-stale"
    d = B.runs_root() / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "state.json").write_text(json.dumps({
        "status": "running", "started_at": 0.0,
    }), encoding="utf-8")

    ctx = ToolContext(persona_name="银狼", contact_id="owner:银狼", is_owner=True)
    res = asyncio.run(_spec("dsh_result").handler({"run_id": run_id}, ctx))
    assert "unknown" in str(B._read_state(run_id).get("status"))
    assert res.ok is False


def test_unknown_run_id_is_reported_plainly(ws, ctx):
    res = asyncio.run(_spec("dsh_result").handler({"run_id": "run-there-is-no-such"}, ctx))
    assert res.ok is False
    assert "没有" in res.text


# ------------------------------------------------------------------ 闸门
def test_second_run_is_refused_while_one_is_active(ws, ctx, monkeypatch):
    """两个 run 抢同一个 workspace 会互相踩文件，而且没有任何日志能说清。"""
    monkeypatch.setattr(B, "_ACTIVE", "run-busy")
    res = asyncio.run(_spec("dsh_run").handler({"task": "随便"}, ctx))
    assert res.ok is False
    assert "run-busy" in res.text


def test_empty_task_is_refused(ws, ctx):
    res = asyncio.run(_spec("dsh_run").handler({"task": "   "}, ctx))
    assert res.ok is False


def test_too_long_task_is_refused(ws, ctx):
    res = asyncio.run(_spec("dsh_run").handler({"task": "x" * (B._MAX_TASK + 1)}, ctx))
    assert res.ok is False
    assert str(B._MAX_TASK) in res.text


def test_missing_node_is_explained(ws, ctx, monkeypatch):
    """找不到 node 时要说清楚"设哪个环境变量"，而不是抛 FileNotFoundError。

    这个报错会原样进主人的眼睛 —— 她只会照着念。
    """
    monkeypatch.setattr(B, "_find_node", lambda: None)
    res = asyncio.run(_spec("dsh_run").handler({"task": "随便"}, ctx))
    assert res.ok is False
    assert "PURESIS_NODE" in res.text


def test_missing_dsh_is_explained(ws, ctx, monkeypatch):
    monkeypatch.setattr(B, "_find_dsh", lambda: None)
    res = asyncio.run(_spec("dsh_run").handler({"task": "随便"}, ctx))
    assert res.ok is False
    assert "PURESIS_DSH_BIN" in res.text


def test_run_dir_layout_is_created(ws):
    """每个 run 一个目录：任务原文、事件流、stderr 都在，事后可复现。"""
    run_id = "run-layout"
    B._write_state(run_id, status="running", task="t")
    assert B._state_path(run_id).is_file()
    assert B._read_state(run_id)["task"] == "t"
    assert B._state_path(run_id).parent == B.runs_root() / run_id


def test_reap_releases_the_gate_when_the_process_lands(ws, monkeypatch):
    """超时返回时故意留着 `_ACTIVE`，靠的是进程落地这一刻解锁。

    漏掉这一步的后果不是"慢一点"，是**之后每一次 dsh_run 都被拒**，
    而拒的理由指向一个早就死掉的 run —— 这类状态泄漏最难查，因为
    日志里每条都在说"上一个还在跑"。
    """

    class _Proc:
        async def wait(self):
            return 0

    run_id = "run-reap"
    d = B.runs_root() / run_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "events.jsonl").write_text("", encoding="utf-8")
    (d / "stderr.txt").write_text("", encoding="utf-8")
    fout = (d / "o.txt").open("w", encoding="utf-8")
    ferr = (d / "e.txt").open("w", encoding="utf-8")

    monkeypatch.setattr(B, "_ACTIVE", run_id)
    asyncio.run(B._reap(run_id, _Proc(), fout, ferr))

    assert B._ACTIVE is None, "进程落地后必须解锁，否则下一个任务会被误拒"
    assert B._read_state(run_id)["status"] == "done"
