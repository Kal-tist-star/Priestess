"""3G · 在隔离副本只读汇总 chats.db、turn.jsonl 或单份 3A 回放，不输出正文。"""
import argparse
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from itertools import combinations, groupby
import json
import logging
import math
import os
from pathlib import Path
import re
from statistics import mean, median, pstdev
import sqlite3
import sys
import tempfile


def avg(values):
    return mean(values) if values else None


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1] if values else None


def timestamp(value):
    return datetime.fromisoformat(value).timestamp()


def report_metrics(groups, retries=(), latency=(), topics=(), proactive=(), silence=()):
    """每个联系范围只比较最近二十条，同一人设按有效对数汇总。"""
    from src.services.quality_scorer import QualityScorer
    from src.services.repetition_detector import RepetitionDetector
    from src.services.de_ai_processor import has_formal_opener

    detector = RepetitionDetector()
    scorer = QualityScorer("离线评分")
    pairs = []
    texts = []
    for replies in groups:
        texts.extend(replies)
        prints = [detector._extract_fingerprint(s) for s in replies[-20:]]
        pairs.extend(detector._jaccard_similarity(a, b) for a, b in combinations(prints, 2))
    lengths = list(map(len, texts))
    return {
        "重复相似度均值": (avg(pairs), len(pairs), "≤0.20"),
        "相似度 >0.8 的比例": (avg([v > .8 for v in pairs]), len(pairs), "≤1%"),
        "自然度": (avg([scorer._score_naturalness(s) for s in texts]), len(texts), "≥0.70"),
        "人设贴合代理分": (avg([scorer._score_persona_fit(s) for s in texts]), len(texts), "≥0.75"),
        "人工客服腔或总结腔": (None, 0, "≤3/30"),
        "平均字数": (avg(lengths), len(texts), "20–100"),
        "字数总体标准差": (pstdev(lengths) if lengths else None, len(texts), "≥15"),
        "字数 p95": (p95(lengths), len(texts), "≤180"),
        "主动消息十分钟回应率": (avg(proactive), len(proactive), "≥25%"),
        "同话题连续轮数估计": (avg(topics), len(topics), "≥4"),
        "静默后两轮内追问的会话比例": (avg(silence), len(silence), "≤2%"),
        "首响 p50 秒（桌面埋点）": (median(latency) if latency else None, len(latency), "<1.5"),
        "首响 p95 秒（桌面埋点）": (p95(latency), len(latency), "<3"),
        "重生成率": (avg(retries), len(retries), "≤10%"),
        "字数 p50": (median(lengths) if lengths else None, len(texts), "35–70"),
        "含括号比例": (avg([bool(re.search(r"（[^（）\n]+）|\([^()\n]+\)", s)) for s in texts]),
                  len(texts), "参考 25%"),
        "超过 120 字比例": (avg([v > 120 for v in lengths]), len(texts), "≤5%"),
        "你呢结尾比例": (avg([s.rstrip(" ？?。！!").endswith("你呢") for s in texts]), len(texts), "≤10%"),
        "模板开场数": (sum(map(has_formal_opener, texts)) if texts else None, len(texts), "仅提示"),
    }


def replay(path):
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    texts = [r["returned"] for r in rows if not r["silence"] and r["returned"].strip()]
    retries = [r["retry_count"] > 0 for r in rows if "retry_count" in r and not r["silence"]]
    return {"固定回放": report_metrics([texts], retries=retries)}


def snapshot(root, log_dir, days, now):
    from src.services.topic_chain import TopicChain
    from src.services.usage_ledger import formal_body
    from src.services.sticker_service import strip_sticker_tags

    cutoff = now - days * 86400
    replies = defaultdict(lambda: defaultdict(list))
    turns = defaultdict(list)
    sessions = defaultdict(dict)
    trace_retries = defaultdict(list)
    topics = defaultdict(list)
    observations = defaultdict(list)
    users = defaultdict(list)
    deliveries = {}
    classifier = TopicChain("离线话题")
    db = root / "chats.db"
    if db.is_file():
        with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.execute("PRAGMA query_only=ON")
            sql = """SELECT s.persona_id, s.id, s.metadata, m.role, m.content, m.timestamp, m.metadata
                     FROM messages m JOIN sessions s ON s.id=m.session_id
                     WHERE m.role IN ('user','assistant') AND m.timestamp >= ?
                     ORDER BY m.timestamp, m.id"""
            for persona, sid, sm, role, text, ts, raw in con.execute(
                    sql, (datetime.fromtimestamp(cutoff).date().isoformat(),)):
                when = timestamp(ts)
                if not cutoff <= when <= now:
                    continue
                meta = json.loads(raw or "{}") or {}
                scope = (json.loads(sm or "{}") or {}).get("contact_id") or f"owner:{persona}"
                sessions[persona].setdefault(sid, [])
                if role == "user":
                    users[sid].append((when, text))
                elif meta.get("proactive") and formal_body(text, meta):
                    # QQ 确认投递时在同一事务写入历史。气泡共享 delivery_id。
                    key = (persona, sid, meta.get("delivery_id") or ts)
                    deliveries.setdefault(key, when)
                elif formal_body(text, meta):
                    body = strip_sticker_tags(text)
                    if body:
                        replies[persona][scope].append(body)
                    trace = meta.get("postprocess_trace") or {}
                    if "retry_count" in trace:
                        trace_retries[persona].append(trace["retry_count"] > 0)

    for (persona, sid, _), sent in deliveries.items():
        if sent + 600 <= now:
            observations[persona].append(any(sent < t <= sent + 600 for t, _ in users[sid]))

    log = log_dir / "turn.jsonl"
    skipped = 0
    if log.is_file():
        with log.open(encoding="utf-8-sig") as lines:
            for line in lines:
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError
                    if row.get("kind") != "turn" or row.get("error"):
                        continue
                    at = timestamp(row["ts"])
                    if not cutoff <= at <= now:
                        continue
                    persona = row["persona"]
                    sid = row["session_id"]
                    if not persona or not sid:
                        raise ValueError
                except (TypeError, ValueError, KeyError, OverflowError):
                    skipped += 1
                    continue
                turns[persona].append(row)
                if sid in sessions[persona]:
                    sessions[persona][sid].append((at, row.get("silence")))

    result = {}
    for persona in sorted(set(sessions) | set(turns)):
        followups = []
        for sid, events in sessions[persona].items():
            times = [t for t, _ in users[sid]]
            for topic, run in groupby(classifier._extract_topic(s) for _, s in users[sid]):
                if topic:
                    topics[persona].append(sum(1 for _ in run))
            if events:
                flagged = False
                for at, silent in events:
                    if silent:
                        start = bisect_right(times, at)
                        flagged |= any(re.search("在吗|不理我|怎么不说话", s) is not None
                                       for _, s in users[sid][start:start + 2])
                followups.append(flagged)
        latency, retries = [], []
        for row in turns[persona]:
            if row.get("silence"):
                continue
            if isinstance(row.get("retry_count"), int) and row["retry_count"] >= 0:
                retries.append(row["retry_count"] > 0)
            try:
                duration = float(row["t_first_token"]) - float(row["t_submit"])
                if math.isfinite(duration) and duration >= 0:
                    latency.append(duration)
            except (KeyError, ValueError, TypeError):
                pass
        result[persona] = report_metrics(replies[persona].values(), retries or trace_retries[persona],
                                         latency, topics[persona], observations[persona], followups)
    return result, skipped


def render(data, mode, skipped):
    lines = ["# 聊天质量汇总", "", mode, "",
             "相似度按每个联系范围最近 20 条正式文本两两计算，分母是消息对。"
             "其余分母按对应的文本、话题段、投递、会话或轮次统计。缺少证据标未验。",
             "自然度与人设分使用当前评分器重算。括号、模板开场和你呢结尾仅作抽查线索。"]
    if not data:
        lines.append("没有可统计的数据，全部未验。")
    for persona, metrics in data.items():
        lines.extend(["", "## " + re.sub(r"[\r\n|]", " ", persona), "",
                      "| 指标 | 数值 | 分母 | 目标或参考 |", "|---|---:|---:|---|"])
        for name, (value, size, target) in metrics.items():
            val = "未验" if value is None else (f"{value:.2%}" if "%" in target else f"{value:.4f}".rstrip("0").rstrip("."))
            lines.append(f"| {name} | {val} | {size} | {target} |")
    if skipped:
        lines.extend(["", f"跳过 {skipped} 条格式异常的日志记录。"])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", default=7, type=int)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--data-root", type=Path, help="隔离副本内含 chats.db 的目录")
    source.add_argument("--replay", type=Path, help="单份 3A 普通或流式 JSON")
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.days <= 0 or args.out.suffix.lower() != ".md":
        parser.error("需要正整数天数和 .md 输出文件")
    configured = os.getenv("PURESIS_DATA_ROOT")
    if not (args.replay or args.data_root or configured):
        parser.error("请指定隔离数据目录 --data-root、PURESIS_DATA_ROOT 或离线 --replay")
    root = args.data_root or Path(configured or ".")
    logs = args.logs or (root / "logs" if args.data_root else Path(os.getenv("PURESIS_LOG_DIR") or root / "logs"))
    # 模块导入时会初始化日志，写入独立临时根，保持输入副本只读。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix="puresis-report-") as scratch:
        os.environ["PURESIS_DATA_ROOT"] = scratch
        os.environ["PURESIS_LOG_DIR"] = str(Path(scratch) / "logs")
        try:
            if args.replay:
                data, skipped = replay(args.replay), 0
                mode = "单份合成回放，按文件顺序汇总。含重复抽样，不代表实际会话或真人表现。"
            else:
                data, skipped = snapshot(root, logs, args.days, datetime.now().timestamp())
                mode = (f"最近 {args.days} 天。主动回应使用同会话已落库的主动消息，排除未满十分钟的观察窗。"
                        "话题按用户消息重新提取，未识别时中断。静默仅统计有桌面埋点的会话。"
                        "首响可能回退到首个气泡。重生成优先取有效桌面日志，缺失时使用正式回复元数据。")
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(render(data, mode, skipped), encoding="utf8")
        finally:
            logging.shutdown()


if __name__ == "__main__":
    main()
