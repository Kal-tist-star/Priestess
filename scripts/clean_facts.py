#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Q8 存量 facts 清洗（S5′ 第二步）。

规则事实路已关（2026-12-10），但 `data/memories/{persona}.json` 里的
json facts 是旧账：自问句、以及「袜子洗丢了」这类一天就说过去的琐事。
它们还在注入段里被逐句照念 —— 半年后才端出那碗"她记得的早饭面"。

只做三件事（**不删真事实**）：
  delete —— 自问句（「我说过我脚怎么了来着？」），误存，直接删
  tone   —— 琐事（吃/穿/天气/涨价…出现一次），标 `tone_only: true`：
            留在池里只让口吻自然，不再被复述
  其余   —— 不动

默认 dry-run，只打印会怎么变；`--apply` 才写，写前备份 `.bak.<时间戳>`。

    python scripts/clean_facts.py                 # 全人设 dry-run
    python scripts/clean_facts.py --persona 普瑞塞斯
    python scripts/clean_facts.py --apply         # 真写（带备份）
"""
import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.memory_service import _is_meta_question  # noqa: E402
from src.utils.path_utils import data_root  # noqa: E402

# 一天就说过去的琐事：命中且 count==1 → tone_only
TRIVIAL_WORDS = (
    "涨价", "降价", "忘带", "丢了", "煮", "吃了", "喝了", "睡了", "醒了",
    "加班", "迟到", "磨了个", "早饭", "午饭", "晚饭", "早餐", "午餐",
    "晚餐", "宵夜", "啃", "路上", "堵", "挤", "淋", "晒", "天气", "下雨",
)
# 持续事实：命中就保留原样（哪怕句子里也有琐事词）
DURABLE_WORDS = (
    "我喜欢", "我讨厌", "我恨", "我是", "我叫", "我住", "我在学",
    "我在做", "我在玩", "我计划", "我决定", "我擅长", "我习惯",
    "我梦想", "我愿意", "我的", "我养", "我妈", "我爸", "我朋友",
    "我同事", "我老板",
)


def classify(text: str, count: int) -> str:
    """→ 'delete' | 'tone' | 'keep'"""
    t = (text or "").strip()
    if not t:
        return "delete"
    if _is_meta_question(t):
        return "delete"
    if any(w in t for w in DURABLE_WORDS):
        return "keep"
    if count <= 1 and any(w in t for w in TRIVIAL_WORDS):
        return "tone"
    return "keep"


def main() -> None:
    ap = argparse.ArgumentParser(description="清洗 json facts 里的自问句/琐事")
    ap.add_argument("--persona", default=None, help="只处理某个人设")
    ap.add_argument("--apply", action="store_true", help="真写（默认 dry-run）")
    args = ap.parse_args()

    mem_dir = Path(data_root()) / "memories"
    files = sorted(mem_dir.glob("*.json"))
    if args.persona:
        files = [f for f in files if f.stem == args.persona]
    if not files:
        print(f"没有找到 facts 文件：{mem_dir}")
        return

    total = {"delete": 0, "tone": 0, "keep": 0}
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[跳过] {f.name}: {exc}")
            continue
        facts = data.get("facts") or []
        new_facts, changes = [], []
        for item in facts:
            text = item.get("text", "") if isinstance(item, dict) else str(item)
            cnt = item.get("count", 1) if isinstance(item, dict) else 1
            # 幂等：已经打过标记的别再数一遍，否则 dry-run 永远报「tone 8」，
            # 看上去像 --apply 没生效（Q8 第一次真写后实测踩到）。
            already_tone = isinstance(item, dict) and bool(item.get("tone_only"))
            action = "keep" if already_tone else classify(text, cnt)
            total[action] += 1
            if action == "delete":
                changes.append(("delete", text))
                continue
            if action == "tone" and isinstance(item, dict):
                item["tone_only"] = True
                changes.append(("tone", text))
            new_facts.append(item)
        print(f"{f.stem}: facts {len(facts)} 条 → "
              f"删 {sum(1 for c in changes if c[0]=='delete')} / "
              f"标 tone {sum(1 for c in changes if c[0]=='tone')} / "
              f"留池 {len(new_facts)}（tone 仍在池里，只是不再被复述）")
        for action, text in changes[:12]:
            print(f"    [{action}] {text}")
        if len(changes) > 12:
            print(f"    …还有 {len(changes) - 12} 条")
        if args.apply:
            backup = f.with_suffix(f".json.bak.{datetime.now():%Y%m%d-%H%M%S}")
            shutil.copy2(f, backup)
            data["facts"] = new_facts
            f.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                         encoding="utf-8")
            print(f"    已写（备份 {backup.name}）")

    print(f"\n合计：delete {total['delete']} / tone {total['tone']} / "
          f"keep {total['keep']}")
    if not args.apply:
        print("dry-run：确认无误后加 --apply 才写（会自动备份）。")


if __name__ == "__main__":
    main()
