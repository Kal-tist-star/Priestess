#!/usr/bin/env python3
"""把 Claude Code 的会话记录汇总成 token 账单(**只读**, 不写任何文件)

用法:
    python scripts/token_ledger.py                        # 自动选最近活跃的项目目录
    python scripts/token_ledger.py --list                 # 列出所有项目目录(自动选错时看这个)
    python scripts/token_ledger.py --root ~/.claude/projects/D------ --since 2026-09-09
    python scripts/token_ledger.py --price 0.2,2,3 --currency ¥    # 命中/未命中/输出, 每百万

口径(改这个脚本之前先读 —— 换个口径, 数字就与历史不可比):
  · 来源 = `<root>/**/*.jsonl`, **含子代理**(`subagents/` 子目录)。子代理不是零头:
    本仓实测它占缓存读的 **49.8%**。
  · **按 `message.id` 去重**: 一条 assistant 消息会按 content block 拆成
    thinking / text / tool_use 多行落盘, 且 `usage` 逐行相同 ⇒ 不去重会把量翻两三倍。
  · 四类 token 分开数: 未命中输入 / **缓存命中读** / 缓存写入 / 输出。
    成本几乎全在第三项(本仓实测 99.1%) ⇒ **成本 ≈ 轮数 × 每轮上下文**, 与写了多少代码无关。
  · 日期归属取**记录自身的 UTC 时间戳**, 不用文件名。长会话跨天, 且本机 UTC+8 会让
    "今天"的账落进昨天那一格 —— 想看"这一天干了多少"时别被这个绕进去。
  · 没有 `usage` 的行、`<synthetic>` 条目照原样跳过或计入(后者 output=0 是真实的)。

实测基线(2026-09-13, 本仓 UI 重设计 P1→P5-A):
    92 个 transcript / 162MB ⇒ 命中读 1,654M · 未命中 12.1M · 输出 2.78M
    其中子代理 6,148 条消息 × 134K/条 = 823M;主会话 2,850 条 × 292K/条 = 831M
三个已知的省法(据此脚本量出来的, 不是泛泛而谈):
    ① 子代理少而准(占一半) ② 独立命令并成一条消息(每次工具调用都要重读整个上下文)
    ③ 及时切会话(上下文 29万 → 2万 ⇒ 每轮便宜一个数量级)
"""
from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
import time
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"

# 四类 token 的字段名。cache_creation 单列是因为有的供应商对它单独计费
# (本机实测全程为 0, 但别据此假设别人的账单也是 0)。
FIELDS = (
    "input_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
)
SHORT = {
    "input_tokens": "未命中",
    "cache_read_input_tokens": "命中读",
    "cache_creation_input_tokens": "缓存写",
    "output_tokens": "输出",
}


def human(n: float) -> str:
    """把 token 数压成 4 个字符宽的量级(K/M/B)"""
    for unit in ("", "K", "M", "B"):
        if abs(n) < 1000:
            return f"{n:.1f}{unit}"
        n /= 1000.0
    return f"{n:.1f}T"


def last_activity(d: Path) -> float:
    """这个项目目录的"最近活跃" = **里面最新那个 .jsonl 的 mtime**。

    ⚠️ **别用目录自己的 mtime**: 持续往同一个文件里追加不会改目录 mtime ——
    实测当前会话正在写的那个目录(D------, 162.6MB)目录 mtime 还停在 09-09,
    于是"最近活跃"被判给了一个只有 2.5MB 的旧目录。踩过一次, 别再改回去。
    """
    stamps = [p.stat().st_mtime for p in d.rglob("*.jsonl")]
    return max(stamps) if stamps else 0.0


def project_dirs() -> list[Path]:
    if not PROJECTS.is_dir():
        return []
    return sorted((p for p in PROJECTS.iterdir() if p.is_dir()), key=last_activity)


def pick_root(explicit: str | None) -> tuple[Path, str]:
    """定根目录。**选了什么、为什么, 要打出来** —— 静默选错等于给假账单。"""
    if explicit:
        return Path(os.path.expanduser(explicit)), "指定"
    # ① 先按 Claude Code 自己的规则拼: 非字母数字一律换成一个连字符
    guess = PROJECTS / "".join(c if c.isalnum() else "-" for c in os.getcwd())
    if guess.is_dir() and any(guess.rglob("*.jsonl")):
        return guess, "按当前目录推出"
    # ② 退而取最近活跃的那个(本仓的会话是从父目录 D:\\普瑞塞斯 起的, 名字对不上)
    dirs = [d for d in project_dirs() if any(d.rglob("*.jsonl"))]
    if not dirs:
        raise SystemExit(f"没找到任何会话记录: {PROJECTS}")
    return dirs[-1], "退而取最近活跃"


def collect(root: Path, since: str | None):
    """流式扫一遍, 返回 (逐日, 逐模型, 子代理, 合计)。一次读 160MB 也只回摘要。"""
    by_day = collections.defaultdict(collections.Counter)
    by_model = collections.defaultdict(collections.Counter)
    sub = collections.Counter()
    total = collections.Counter()
    seen: set[str] = set()
    files = sorted(glob.glob(str(root / "**" / "*.jsonl"), recursive=True))

    for path in files:
        is_sub = f"{os.sep}subagents{os.sep}" in path
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"usage"' not in line:          # 便宜的前置过滤: 绝大多数行没有 usage
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") or {}
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue
                mid = msg.get("id") or rec.get("requestId") or rec.get("uuid")
                if mid in seen:                    # 见口径②: 不去重会翻两三倍
                    continue
                seen.add(mid)
                row = collections.Counter({k: int(usage.get(k) or 0) for k in FIELDS})
                row["msgs"] = 1
                day = (rec.get("timestamp") or "")[:10]
                if since and day and day < since:
                    continue
                by_day[day or "?"] += row
                by_model[msg.get("model") or "?"] += row
                total += row
                if is_sub:
                    sub += row
    return by_day, by_model, sub, total, len(files)


def money(row: collections.Counter, price, symbol: str) -> str:
    if not price:
        return ""
    hit, miss, out = price
    v = (row["cache_read_input_tokens"] * hit
         + row["input_tokens"] * miss
         + row["output_tokens"] * out) / 1e6
    return f"  {symbol}{v:,.0f}"


def table(title: str, rows: dict, order, price, symbol: str, show_avg: bool) -> None:
    head = f"{'':<12}{'条数':>7}" + "".join(f"{SHORT[f]:>10}" for f in FIELDS)
    if show_avg:
        head += f"{'读/条':>9}"
    print(f"\n── {title} " + "─" * max(0, 62 - len(title)))
    print(head + ("  花费" if price else ""))
    for key in order:
        row = rows[key]
        line = f"{key:<12}{row['msgs']:>7,}" + "".join(f"{human(row[f]):>10}" for f in FIELDS)
        if show_avg:
            avg = row["cache_read_input_tokens"] / row["msgs"] if row["msgs"] else 0
            line += f"{human(avg):>9}"
        print(line + money(row, price, symbol))


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):     # Windows 控制台默认 GBK, 中文会炸
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="Claude Code 会话 token 账单(只读)")
    ap.add_argument("--root", help="会话记录目录; 默认自动选(选了什么会打出来)")
    ap.add_argument("--since", help="只算这一天(UTC)起的记录, 形如 2026-09-09")
    ap.add_argument("--price", help="命中,未命中,输出 三项单价(每百万 token), 如 0.2,2,3")
    ap.add_argument("--currency", default="", help="价格符号, 如 ¥ 或 $")
    ap.add_argument("--list", action="store_true", help="列出所有项目目录后退出")
    args = ap.parse_args(argv)

    if args.list:
        print(f"{'目录':<44}{'体积':>9}{'条数':>8}  最近活跃")
        for d in reversed(project_dirs()):
            files = list(d.rglob("*.jsonl"))
            size = sum(os.path.getsize(p) for p in files)
            stamp = time.strftime("%m-%d %H:%M", time.localtime(last_activity(d)))
            print(f"{d.name:<44}{size/1e6:>8.1f}M{len(files):>8}  {stamp}")
        return 0

    price = tuple(float(x) for x in args.price.split(",")) if args.price else None
    if price is not None and len(price) != 3:
        raise SystemExit("--price 要三个数: 命中,未命中,输出(每百万 token)")

    root, why = pick_root(args.root)
    by_day, by_model, sub, total, n_files = collect(root, args.since)
    if not total["msgs"]:
        raise SystemExit(f"这个目录里没有带 usage 的记录: {root}")

    print(f"root : {root}   ({why})")
    print(f"范围 : {n_files} 个 transcript" + (f" · 自 {args.since} 起(UTC)" if args.since else ""))
    table("逐日(UTC)", by_day, sorted(by_day), price, args.currency, True)
    table("逐模型", by_model, sorted(by_model, key=lambda k: -by_model[k]["cache_read_input_tokens"]),
          price, args.currency, True)

    msgs, cr = total["msgs"], total["cache_read_input_tokens"]
    share = 100.0 * sub["cache_read_input_tokens"] / cr if cr else 0
    print(f"\n合计: {msgs:,} 条 assistant 消息 · "
          + " · ".join(f"{SHORT[f]} {human(total[f])}" for f in FIELDS)
          + f"   (平均读 {human(cr / msgs)}/条)")
    print(f"子代理: {sub['msgs']:,} 条({100.0 * sub['msgs'] / msgs:.0f}%) "
          f"· 占命中读 {share:.1f}% · 平均 {human(sub['cache_read_input_tokens'] / max(1, sub['msgs']))}/条")
    print("提示: 命中读占大头 ⇒ **成本 ≈ 轮数 × 每轮上下文**; 省法见本文件 docstring 末三条。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
