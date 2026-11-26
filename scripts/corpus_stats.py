"""大肥鱼语料统计：从 data/corpus/dafeiyu/*.jsonl 算出说话方式的硬指标。

为什么要脚本：风格描述最容易写成「短、不解释、有立场」这种谁都能套的空话。
这里把「短」变成中位数字，「有立场」变成「反问/判定句占比」，改配置时才有账可对。

用法：python scripts/corpus_stats.py [--json]
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

CORPUS = Path(__file__).resolve().parent.parent / "data" / "corpus" / "dafeiyu"


def _load(name: str) -> list[dict]:
    path = CORPUS / name
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def _lines_of(rows: list[dict]) -> list[str]:
    """把所有大肥鱼说出口的单条句子摊平。"""
    lines: list[str] = []
    for row in rows:
        for key in ("reply",):
            for item in row.get(key) or []:
                if item:
                    lines.append(item)
        if row.get("text"):
            lines.append(row["text"])
    return lines


def _turns_of(rows: list[dict]) -> list[list[str]]:
    return [r["reply"] for r in rows if r.get("reply")]


def _pct(num: int, den: int) -> float:
    return round(100.0 * num / den, 1) if den else 0.0


def analyse() -> dict:
    dialogs = _load("dialogues.jsonl")
    moments = _load("moments.jsonl")
    notes = _load("memory_notes.jsonl")

    lines = _lines_of(dialogs + moments)
    turns = _turns_of(dialogs)
    body = [x for x in lines if not x.startswith("[语音")]

    lens = sorted(len(x) for x in body)
    mid = lens[len(lens) // 2] if lens else 0

    caps = sum(1 for x in body if x.endswith("。"))
    qs = sum(1 for x in body if "？" in x or x.endswith("?"))
    ell = sum(1 for x in body if "……" in x or "..." in x)
    no_punct = sum(1 for x in body if not re.search(r"[。！？…，]", x))
    space_split = sum(1 for x in body if " " in x)

    # 两字词频：中文相邻二字，滤掉纯符号
    bigrams: Counter[str] = Counter()
    for x in body:
        for seg in re.findall(r"[\u4e00-\u9fff]{2,}", x):
            for i in range(len(seg) - 1):
                bigrams[seg[i:i + 2]] += 1

    return {
        "counts": {
            "dialog_rows": len(dialogs),
            "moment_rows": len(moments),
            "note_rows": len(notes),
            "spoken_lines": len(body),
            "turns": len(turns),
        },
        "length": {
            "median": mid,
            "mean": round(sum(lens) / len(lens), 1) if lens else 0,
            "min": lens[0] if lens else 0,
            "max": lens[-1] if lens else 0,
            "over_25": sum(1 for n in lens if n > 25),
        },
        "per_turn": {
            "mean": round(sum(len(t) for t in turns) / len(turns), 2) if turns else 0,
            "distribution": dict(Counter(len(t) for t in turns)),
        },
        "punctuation": {
            "ends_with_period": _pct(caps, len(body)),
            "has_question": _pct(qs, len(body)),
            "has_ellipsis": _pct(ell, len(body)),
            "no_punct_at_all": _pct(no_punct, len(body)),
            "uses_space_split": _pct(space_split, len(body)),
        },
        "top_bigrams": bigrams.most_common(24),
    }


def main() -> int:
    stats = analyse()
    if "--json" in sys.argv:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return 0

    c = stats["counts"]
    print(f"语料：对话 {c['dialog_rows']} 条 / 动态 {c['moment_rows']} 条 / 记忆 {c['note_rows']} 条")
    print(f"      摊平后她说了 {c['spoken_lines']} 句，分布在 {c['turns']} 轮里")
    ln = stats["length"]
    print(f"句长：中位 {ln['median']} 字 · 均值 {ln['mean']} · 区间 {ln['min']}~{ln['max']} "
          f"· 超 25 字的 {ln['over_25']} 句")
    pt = stats["per_turn"]
    print(f"每轮条数：均值 {pt['mean']} · 分布 {pt['distribution']}")
    p = stats["punctuation"]
    print(f"标点：句号收尾 {p['ends_with_period']}% · 带问号 {p['has_question']}% "
          f"· 带省略号 {p['has_ellipsis']}% · 完全不带标点 {p['no_punct_at_all']}% "
          f"· 用空格断句 {p['uses_space_split']}%")
    print("高频二字词：" + " ".join(f"{w}×{n}" for w, n in stats["top_bigrams"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
