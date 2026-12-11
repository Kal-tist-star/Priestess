# -*- coding: utf-8 -*-
"""记忆检索质量评估回路（批次 1）—— 基线测量工具

用法:
    python scripts/eval_memory.py                # 全量跑一遍, 输出基线报告
    python scripts/eval_memory.py --limit 5      # 每场景检索条数(默认 5)

设计:
    · 场景集: scripts/memory_eval_scenarios.json (单跳/换说法/时序/矛盾更新/多跳/情绪)
    · **走生产检索路径**: HybridMemoryRetriever.retrieve() (prompt_builder 同款),
      写入走 extract_keywords → determine_category → save_memory (chat_manager 同款);
    · 隔离: 每次运行建临时 SQLite, **不碰真实 data/chats.db**;
    · 时序场景通过"先写入后回拨 timestamp"实现回溯日期(FTS 不索引时间列, 安全);
    · 指标: hit@1 / hit@3 / MRR, 按类型与总体分列; 报告落 deliverables。

基线意义: 本脚本在 **BGE-M3 混合检索合入之前/之后各跑一次**, 两次报告对比
即为改造的量化证据 —— 评估先行, 没有尺子不动刀。
"""

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from src.services.keyword_extractor import extract_keywords, determine_category
from src.services.memory_retriever import HybridMemoryRetriever
from src.services.storage_service import StorageService

PERSONA = "银狼"


def load_scenarios(path=None):
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "memory_eval_scenarios.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def seed_storage(storage: StorageService, data: dict):
    """按时间正序写入全部记忆(场景条目 + 干扰池), 然后回拨 timestamp 实现回溯日期。

    走生产写入路径: extract_keywords → determine_category → save_memory。
    回拨直接 UPDATE memories.timestamp —— FTS 只索引 keywords/user_msg/ai_msg/topics,
    不含时间列, 因此回拨安全。
    """
    now = datetime.now()
    rows = []  # (abs_dt, marker_list, user, ai, sig, emotion)

    def push(entry, marker_list):
        abs_dt = now - timedelta(days=entry.get("days_ago", 0))
        rows.append((abs_dt, entry, marker_list))

    for sc in data.get("scenarios", []):
        for e in sc.get("stores", []):
            push(e, sc["expect"]["markers"])
    for e in data.get("distractors", []):
        push(e, [])

    # 时间正序写入(模拟真实累积)
    rows.sort(key=lambda r: r[0])
    for abs_dt, entry, marker_list in rows:
        kw = extract_keywords(entry["user"])
        category = determine_category(kw.get("entities", {}),
                                      set(kw.get("topics", [])))
        storage.save_memory(
            persona_id=data.get("persona", PERSONA),
            user_msg=entry["user"],
            ai_msg=entry["ai"],
            keywords=kw["keywords"],
            topics=kw.get("topics", []),
            category=category,
            emotion=entry.get("emotion", ""),
            significance=entry.get("sig", 0.5),
            entities=kw.get("entities", {}),
        )

    # 回拨时间戳: 以 user_msg 前 40 字符定位(场景内容互异, 唯一命中)
    conn = sqlite3.connect(storage.db_path)
    try:
        for abs_dt, entry, _marker_list in rows:
            conn.execute(
                "UPDATE memories SET timestamp = ? WHERE user_msg = ?",
                (abs_dt.isoformat(), entry["user"][:200]),
            )
        conn.commit()
    finally:
        conn.close()


def evaluate(storage: StorageService, data: dict, limit: int = 5, retriever=None):
    """逐场景走生产检索路径, 返回 (results, aggregates)"""
    retriever = retriever or HybridMemoryRetriever()
    results = []
    for sc in data.get("scenarios", []):
        hits_by_rank = []
        got = retriever.retrieve(sc["query"], data.get("persona", PERSONA),
                                 storage, limit=limit)
        texts = [(r.get("user_msg", "") or "") + "\n" + (r.get("ai_msg", "") or "")
                 for r in got]
        markers = sc["expect"]["markers"]
        marker_ranks = []
        for mk in markers:
            rank = next((i + 1 for i, t in enumerate(texts) if mk in t), None)
            marker_ranks.append(rank)
        worst_rank = max((r for r in marker_ranks if r is not None), default=None)
        passed = (worst_rank is not None
                  and worst_rank <= sc["expect"].get("top_k", 3))
        hit1 = worst_rank == 1
        mrr = (1.0 / worst_rank) if worst_rank else 0.0
        results.append({
            "id": sc["id"], "type": sc["type"],
            "pass": passed, "rank": worst_rank, "hit1": hit1, "mrr": mrr,
            "marker_ranks": dict(zip(markers, marker_ranks)),
            "top1_user": (got[0].get("user_msg", "")[:80] if got else ""),
        })

    def agg(rs):
        n = len(rs)
        return {"n": n,
                "hit3": sum(1 for r in rs if r["rank"] and r["rank"] <= 3),
                "hit1": sum(1 for r in rs if r["hit1"]),
                "mrr": round(sum(r["mrr"] for r in rs) / n, 3) if n else 0.0}

    by_type = {}
    for r in results:
        by_type.setdefault(r["type"], []).append(r)
    aggregates = {"overall": agg(results),
                  "by_type": {t: agg(rs) for t, rs in sorted(by_type.items())}}
    return results, aggregates


def render_report(results, aggregates, meta) -> str:
    lines = [f"# 记忆检索基线报告 — {meta['stamp']}",
             "",
             f"- 场景数: {len(results)} | 类型数: {len(aggregates['by_type'])} | "
             f"检索路径: HybridMemoryRetriever(生产同款) | 语义: {'开' if meta.get('semantic') else '关'} | 隔离库: {meta['db']}",
             f"- **总体: hit@3 = {aggregates['overall']['hit3']}/{aggregates['overall']['n']}"
             f", hit@1 = {aggregates['overall']['hit1']}"
             f", MRR = {aggregates['overall']['mrr']}**",
             "",
             "| 类型 | n | hit@3 | hit@1 | MRR |",
             "|---|---|---|---|---|"]
    for t, a in aggregates["by_type"].items():
        lines.append(f"| {t} | {a['n']} | {a['hit3']}/{a['n']} | {a['hit1']} | {a['mrr']} |")
    lines += ["", "| 场景 | 类型 | 判定 | 首中排名 | Top1 是 |", "|---|---|---|---|---|"]
    for r in results:
        mark = "✅" if r["pass"] else "❌"
        rank = r["rank"] if r["rank"] else "-"
        lines.append(f"| {r['id']} | {r['type']} | {mark} | {rank} | {r['top1_user']} |")
    if meta.get("semantic"):
        lines += ["", "> 口径: **语义路已开**(BGE-M3 三路混合)。与词法档同题同种子,",
                  "> 两档差值 = 语义路的增益, 不是两份不同场景集。",
                  "> 语义档下 ❌ 仍集中的类型(如 temporal 的排序), 是排序问题而非召回问题。"]
    else:
        lines += ["", "> 口径: **词法档(语义关)**。生产默认开语义路(`main.py` 里 `setdefault`),",
                  "> 本档只是对照下限; 改造结论以 `--semantic` 报告为准。",
                  "> ❌ 集中的类型(预期: 换说法)就是词法检索的边界, 不是 bug。"]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="记忆检索质量评估(批次 1 基线)")
    ap.add_argument("--limit", type=int, default=5, help="每场景检索条数")
    ap.add_argument("--out-md", default=None, help="Markdown 报告输出路径")
    ap.add_argument("--out-json", default=None, help="JSON 结果输出路径")
    ap.add_argument("--semantic", action="store_true", help="开启 BGE-M3 语义路")
    args = ap.parse_args(argv)

    data = load_scenarios()
    tmp = tempfile.mkdtemp(prefix="memory_eval_")
    storage = StorageService(db_path=os.path.join(tmp, "chats.db"))
    seed_storage(storage, data)

    retriever = None
    if args.semantic:
        from src.services.semantic_memory import SemanticEmbedder, ensure_index
        embedder = SemanticEmbedder.instance()
        # 同步建索引：等待完成后再检索（否则异步回填导致查询时索引为空）
        ensure_index(storage, data.get("persona", PERSONA), embedder)
        retriever = HybridMemoryRetriever(use_semantic=True)

    results, aggregates = evaluate(storage, data, limit=args.limit,
                                   retriever=retriever)

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    meta = {"stamp": stamp, "db": tmp, "semantic": bool(args.semantic)}
    report = render_report(results, aggregates, meta)
    print(report)

    # 输出到项目内 deliverables/ 目录，文件名带真实时间戳
    if args.out_md is None:
        deliverables_dir = os.path.join(_ROOT, "deliverables")
        os.makedirs(deliverables_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        out_md = os.path.join(deliverables_dir, f"记忆检索基线-{timestamp}.md")
        out_json = os.path.join(deliverables_dir, f"记忆检索基线-{timestamp}.json")
    else:
        out_md = args.out_md
        out_json = args.out_json or os.path.join(
            tempfile.gettempdir(), f"memory_eval_baseline_{datetime.now().strftime('%Y%m%d%H%M')}.json")

    os.makedirs(os.path.dirname(os.path.abspath(out_md)), exist_ok=True)
    with open(out_md, "w", encoding="utf-8") as f:
        f.write(report + "\n")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "aggregates": aggregates, "results": results},
                  f, ensure_ascii=False, indent=1)
    print(f"\n报告已写: {os.path.abspath(out_md)}\nJSON 已写: {os.path.abspath(out_json)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
