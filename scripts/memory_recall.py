#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""S9 召回日志查询：她这轮为什么想起 / 没想起某件事。

日志来源：`src/services/memory_recall_log.py`（每轮一行 JSON，
`logs/memory_recall.jsonl`）。日志里只有 id 和 reason，原句仍在库里：

    python scripts/memory_recall.py --tail 20          # 最近 20 轮的决策摘要
    python scripts/memory_recall.py --query 游戏        # 按当轮输入过滤
    python scripts/memory_recall.py --id 123           # 某条记忆的进出记录
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.memory_recall_log import recall_log_path  # noqa: E402


def load(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="查询记忆召回决策日志")
    ap.add_argument("--tail", type=int, default=20, help="最近 N 轮（默认 20）")
    ap.add_argument("--id", type=int, default=None, help="只看某条记忆")
    ap.add_argument("--query", default=None, help="按当轮用户输入子串过滤")
    ap.add_argument("--path", default=None, help="日志路径（默认 logs/memory_recall.jsonl）")
    args = ap.parse_args()

    recs = load(Path(args.path) if args.path else recall_log_path())
    if not recs:
        print("还没有召回日志：先聊一轮（日志在 logs/memory_recall.jsonl）")
        return
    if args.query:
        recs = [r for r in recs if args.query in (r.get("query") or "")]
        if not recs:
            print(f"没有当轮输入包含「{args.query}」的检索记录")
            return

    if args.id is not None:
        hits = []
        for r in recs:
            if args.id in (r.get("selected") or []):
                hits.append((r, "selected"))
            elif any(b.get("id") == args.id for b in r.get("blocked") or []):
                reason = next(b["reason"] for b in r["blocked"]
                              if b.get("id") == args.id)
                hits.append((r, f"blocked:{reason}"))
        print(f"记忆 #{args.id} 共出现在 {len(hits)} 轮：")
        for r, how in hits[-args.tail:]:
            print(f"  {r.get('ts')} [{how}] {r.get('query')}")
        return

    print(f"最近 {min(args.tail, len(recs))} 轮（日志共 {len(recs)} 轮）")
    for r in recs[-args.tail:]:
        p = r.get("paths") or {}
        b = Counter(x.get("reason") for x in (r.get("blocked") or []))
        print(f"- {r.get('ts')} 语义={'开' if r.get('semantic') else '关'} "
              f"候选={r.get('candidates')} 词法={p.get('lexical')} "
              f"语义路={p.get('semantic')} 实体={p.get('entity')} "
              f"选中={len(r.get('selected') or [])} "
              f"挡下={dict(b) if b else '无'}")
        print(f"    query: {r.get('query')}  kw={r.get('kw')}")


if __name__ == "__main__":
    main()
