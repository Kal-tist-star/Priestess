# -*- coding: utf-8 -*-
"""审计台账清洗门禁（2026-10-27）

真台账里 324 行有 321 行是测试垃圾。清洗不能按时间戳猜（测试可能和真实
调用同分钟），只能按**这行不可能是生产产生的**结构证据：

  G-AC1  工具名不在注册表 → 丢
  G-AC2  参数过不了该工具 schema → 丢
  G-AC3  测试夹具固定文本 → 丢
  G-AC4  真实形状的行 → 留
  G-AC5  dry-run 不写盘；apply 先备份再原子重写，备份内容 = 原文件
"""

from __future__ import annotations

import json

from src.tools.audit_clean import clean_rows, rewrite_jsonl
from src.tools.spec import ToolRegistry, ToolResult, ToolSpec


async def _ok(args, ctx):
    return ToolResult.done("好的")


def _registry():
    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="real_tool",
        description="清洗门禁用生产工具（描述足够长）",
        parameters={
            "type": "object",
            "properties": {"what": {"type": "string", "description": "做什么"}},
            "required": ["what"],
        },
        handler=_ok,
    ))
    return reg


def _row(tool, args, text="", ok=True):
    return {"at": "2026-10-27T10:00:00", "persona": "银狼",
            "contact": "owner:银狼", "tool": tool, "danger": "safe",
            "args": args, "ok": ok, "ms": 1, "text": text}


def test_gac_classifier_keeps_only_production_shaped_rows():
    reg = _registry()
    rows = [
        _row("real_tool", {"what": "真的"}, "记下了"),
        _row("demo_tool", {"what": "看看"}, "做完了"),
        _row("real_tool", {"nope": 1}, "做完了"),
        _row("real_tool", {}, "缺必填"),
        _row("real_tool", {"what": "假的"}, "example.com 搜索结果"),
        "not a dict",
    ]
    kept, dropped = clean_rows(rows, reg)
    assert len(kept) == 1 and kept[0]["text"] == "记下了"
    reasons = " ".join(why for _, why in dropped)
    assert "unknown_tool" in reasons
    assert "bad_args" in reasons
    assert "test_arg" in reasons
    assert "test_text" in reasons
    assert "not_a_dict" in reasons


def test_gac_dry_run_does_not_touch_file(tmp_path):
    path = tmp_path / "audit.jsonl"
    original = _row("demo_tool", {"what": "看看"}, "做完了")
    path.write_text(json.dumps(original, ensure_ascii=False) + "\n", encoding="utf-8")
    before = path.read_bytes()

    out = rewrite_jsonl(path, [], apply=False)
    assert out["applied"] is False and out["backup"] is None
    assert path.read_bytes() == before


def test_gac_apply_backs_up_then_rewrites(tmp_path):
    path = tmp_path / "audit.jsonl"
    original_rows = [
        _row("real_tool", {"what": "真的"}, "记下了"),
        _row("demo_tool", {"what": "看看"}, "做完了"),
    ]
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                            for r in original_rows), encoding="utf-8")
    original = path.read_bytes()

    out = rewrite_jsonl(path, [original_rows[0]], apply=True)
    assert out["applied"] is True and out["written"] == 1
    assert out["backup"] is not None and out["backup"].exists()
    assert out["backup"].read_bytes() == original, "备份不是原文件"
    left = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    assert len(left) == 1 and left[0]["tool"] == "real_tool"
    assert not path.with_name(path.name + ".tmp").exists()
