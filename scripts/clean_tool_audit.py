#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清掉工具审计台账里的测试垃圾（默认 dry-run）。

    python scripts/clean_tool_audit.py            # 只看会保留/丢弃多少
    python scripts/clean_tool_audit.py --apply    # 真写，先备份

判据见 `src/tools/audit_clean.py`：工具名不在生产注册表 / 参数过不了该工具
schema / 文本是测试夹具固定串。**不按时间戳猜** —— 测试和真实调用可能同分钟。

写盘永远是"先备份 → 同目录临时文件 → os.replace"；备份不删。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _read(path: Path):
    rows = []
    bad = 0
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1
    return rows, bad


def _brief(row: dict) -> str:
    return (f"{row.get('at', '?')}  {row.get('tool', '?'):<18} "
            f"ok={row.get('ok')}  {str(row.get('text') or '')[:48]}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--path", default="", help="audit.jsonl 路径（默认 data/tools/audit.jsonl）")
    ap.add_argument("--apply", action="store_true", help="真写盘（默认只 dry-run）")
    args = ap.parse_args(argv)

    from src.tools.audit_clean import clean_rows, production_registry, rewrite_jsonl
    from src.utils.path_utils import data_root

    path = Path(args.path) if args.path else data_root() / "tools" / "audit.jsonl"
    if not path.exists():
        print(f"没有台账：{path}")
        return 1

    rows, malformed = _read(path)
    kept, dropped = clean_rows(rows, production_registry())

    print(f"文件：{path}")
    print(f"总行：{len(rows)}  可解析：{len(rows) - malformed}  坏行：{malformed}")
    print(f"保留：{len(kept)}  丢弃：{len(dropped)}")
    print("\n保留的行：")
    for row in kept:
        print("  " + _brief(row))
    if dropped:
        print("\n丢弃原因统计：")
        reasons = {}
        for _, why in dropped:
            key = why.split(":", 1)[0]
            reasons[key] = reasons.get(key, 0) + 1
        for key, n in sorted(reasons.items()):
            print(f"  {key}: {n}")

    if not args.apply:
        print("\n[dry-run] 没有写盘。确认后加 --apply。")
        return 0

    result = rewrite_jsonl(path, kept, apply=True)
    print(f"\n已写盘：{result['written']} 行")
    print(f"备份：{result['backup']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
