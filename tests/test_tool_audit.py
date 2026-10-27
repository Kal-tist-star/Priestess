# -*- coding: utf-8 -*-
"""工具审计门禁（2026-10-27）

背景：`execute()` 每次调用都会往 `data/tools/audit.jsonl` 追加一行。此前
没有任何用例把落点钉到 tmp，跑一次全量就往用户真实台账写 17 行假记录
（实测 324 行里 321 行是测试垃圾）。`tests/conftest.py` 的
`_isolate_tool_runtime` 已经把目录钉住，这里再钉两件事：

  G-A1  审计行真的写进注入目录，字段完整；
  G-A2  审计写不进去时，工具结果不变（底账坏了不该让动作失败）。

G-A3 是区分度：换一个目录，记录必须跟着换 —— 否则"写进 tmp"可能只是
恰好读到了另一个文件。
"""

from __future__ import annotations

import asyncio
import json

from src.tools import spec as tools_spec
from src.tools.spec import ToolContext, ToolResult, ToolSpec


async def _ok(args, ctx):
    return ToolResult.done("做完了", echo=args.get("x", ""))


def _spec(name="audit_probe"):
    return ToolSpec(
        name=name,
        description="审计门禁用的探针工具（不对外注册）",
        parameters={
            "type": "object",
            "properties": {"x": {"type": "string", "description": "随便一个参数"}},
            "required": [],
        },
        handler=_ok,
    )


def _rows():
    path = tools_spec.audit_dir() / "audit.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _run(coro):
    return asyncio.run(coro)


def test_ga1_audit_lands_in_injected_dir(tmp_path):
    ctx = ToolContext(persona_name="银狼", contact_id="owner:银狼")
    result = _run(tools_spec.execute(_spec(), {"x": "hello"}, ctx))
    assert result.ok

    rows = _rows()
    assert len(rows) == 1
    row = rows[0]
    for key in ("at", "persona", "contact", "tool", "danger", "args", "ok", "ms", "text"):
        assert key in row, f"审计行缺字段 {key}: {row}"
    assert row["tool"] == "audit_probe"
    assert row["persona"] == "银狼"
    assert row["contact"] == "owner:银狼"
    assert row["args"] == {"x": "hello"}
    assert row["ok"] is True
    assert tools_spec.audit_dir().is_relative_to(tmp_path)


def test_ga2_audit_failure_does_not_change_result(tmp_path):
    """审计落点是个"父路径是文件"的坏目录 → mkdir 失败，但工具照常成功。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("not a dir", encoding="utf-8")
    tools_spec.set_audit_dir(blocker / "sub")
    try:
        result = _run(tools_spec.execute(_spec("audit_probe_bad"), {}, ToolContext()))
        assert result.ok and result.text == "做完了"
        assert not (blocker / "sub").exists()
    finally:
        tools_spec.set_audit_dir(tmp_path / "tools")


def test_ga3_env_override_wins(tmp_path, monkeypatch):
    """PURESIS_AUDIT_DIR 优先于 set_audit_dir —— 外部排障可临时换落点。"""
    injected = tmp_path / "other"
    monkeypatch.setenv("PURESIS_AUDIT_DIR", str(injected))
    tools_spec.set_audit_dir(tmp_path / "ignored")
    _run(tools_spec.execute(_spec("audit_probe_env"), {}, ToolContext()))
    assert (injected / "audit.jsonl").exists()
    assert not (tmp_path / "ignored" / "audit.jsonl").exists()
