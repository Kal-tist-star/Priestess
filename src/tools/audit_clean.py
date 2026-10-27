# -*- coding: utf-8 -*-
"""工具审计台账清洗（2026-10-27）

为什么不是"按时间删"
--------------------
台账里混着真实调用与测试垃圾，而**时间戳不可信**：测试可能在任何时刻跑，
真实调用也可能夹在同一分钟里。能证明一行是测试的，只有它的**内容形状**：

  · 工具名不在生产注册表里（`demo_tool`）；
  · 参数过不了该工具的 JSON Schema（测试用的 `{"what": ...}` 塞给
    `computer_shell`/`remind_me_at`，真实 schema 里根本没有 `what`）；
  · 文本是测试夹具的固定串（`做完了`、`example.com`）。

三条都是"这行不可能是生产产生的"的结构证据，不依赖人肉记忆。真实行
（`see_myself`、两次 `change_my_avatar` 的 TypeError）三条全过。

安全边界
--------
* 默认 dry-run；只有 `apply=True` 才写盘。
* 写盘前**先备份**（`audit.jsonl.bak-<timestamp>`），永不删除备份。
* 同目录临时文件 + `os.replace`，避免 GUI/core 正读时看到半截文件。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

#: 测试夹具的固定串。只放"生产里不可能出现"的，别把正常词放进来。
_TEST_TEXTS = ("做完了", "example.com", "demo_tool", "测试结果")
#: 测试夹具的参数键 —— 生产 schema 里没有 `what` 的工具，出现它就说明是假调用。
_TEST_ARG_MARKERS = ("nope",)


def _validate(spec, args: Dict[str, Any]) -> str:
    from .spec import validate_args
    return validate_args(spec, dict(args or {})) or ""


def is_test_pollution(record: Dict[str, Any], registry) -> Tuple[bool, str]:
    """返回 `(是不是测试垃圾, 原因)`。只读，不抛。"""
    if not isinstance(record, dict):
        return True, "not_a_dict"
    name = str(record.get("tool") or "")
    spec = registry.get(name)
    if spec is None:
        return True, f"unknown_tool:{name or '?'}"

    args = record.get("args")
    if not isinstance(args, dict):
        return True, "args_not_object"
    for marker in _TEST_ARG_MARKERS:
        if marker in args:
            return True, f"test_arg:{marker}"
    problem = _validate(spec, args)
    if problem:
        return True, f"bad_args:{problem}"

    text = str(record.get("text") or "")
    for marker in _TEST_TEXTS:
        if marker in text:
            return True, f"test_text:{marker}"
    return False, ""


def clean_rows(rows: Iterable[Dict[str, Any]], registry
               ) -> Tuple[List[Dict[str, Any]], List[Tuple[Dict[str, Any], str]]]:
    """把行分成 `(保留, [(丢弃, 原因)])`。纯函数，便于门禁。"""
    kept: List[Dict[str, Any]] = []
    dropped: List[Tuple[Dict[str, Any], str]] = []
    for row in rows:
        bad, why = is_test_pollution(row, registry)
        if bad:
            dropped.append((row if isinstance(row, dict) else {"raw": row}, why))
        else:
            kept.append(row)  # type: ignore[arg-type]
    return kept, dropped


def backup_path(path: Path, now: float = None) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return path.with_name(f"{path.name}.bak-{stamp}")


def rewrite_jsonl(path, kept: Iterable[Dict[str, Any]], *,
                  apply: bool = False, now: float = None) -> Dict[str, Any]:
    """按 `kept` 重写 JSONL。`apply=False` 只返回计划，不碰盘。

    返回 `{"applied", "backup", "written"}`；`backup` 是 None 表示没写。
    """
    path = Path(path)
    rows = list(kept)
    if not apply:
        return {"applied": False, "backup": None, "written": 0}

    bak = backup_path(path, now)
    if path.exists():
        shutil.copy2(path, bak)

    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return {"applied": True, "backup": bak, "written": len(rows)}


def production_registry():
    """按"全开"装配生产注册表 —— 清洗脚本要能认所有真工具名。"""
    from .spec import build_registry
    old = os.environ.get("PURESIS_TOOLS")
    os.environ["PURESIS_TOOLS"] = "all"
    try:
        return build_registry()
    finally:
        if old is None:
            os.environ.pop("PURESIS_TOOLS", None)
        else:
            os.environ["PURESIS_TOOLS"] = old
