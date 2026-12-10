# -*- coding: utf-8 -*-
"""工具描述冲突体检 —— 谁和谁在抢同一句话

模型选错工具，最常见的成因不是它笨，是**两个工具的 description 都在回答
同一个提问场景**。比如「运势」和「签文」都写了"抽个签"，主人说"抽个签"
她就随机挑一个，而且每次可能挑得不一样 —— 这类错误在日志里看起来像
模型抽风，其实是描述层的问题。

跑法：

    python scripts/tool_conflicts.py            # 只看结论
    python scripts/tool_conflicts.py -v         # 连每对的共享短语一起看
    python scripts/tool_conflicts.py --top 30

判据
----
1. **两字词组 Jaccard** —— 中文不分词也能比：把描述切成二字滑窗，
   交集/并集超过 0.22 基本就是同一个场景被写了两遍。
2. **场景短语** —— 从描述里抽出「……时用」「……的时候」这类触发句，
   两两比对是否在说同一件事。这一条比 Jaccard 准，因为它是原话。
3. **缺少"什么时候用"** —— 只写"这个函数干什么"的描述，模型没有
   判断依据。`spec.py` 的门禁只拦长度，拦不了这个。
"""

from __future__ import annotations

import argparse
import itertools
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.tools.spec import build_registry  # noqa: E402

#: 这些词在每条描述里都会出现，比相似度只会制造噪声。
_STOP = {"主人", "她", "时用", "时候", "可以", "需要", "如果", "以及", "这个",
         "一次", "什么", "不要", "不许", "必须", "已经", "还是", "或者", "不会"}

_SCENE_RE = re.compile(r"「([^」]{2,20})」")


def _bigrams(text: str) -> set:
    s = re.sub(r"[\s，。；：、！？（）()\[\]【】「」\"'`·—…\dA-Za-z_]+", "", text)
    out = set()
    for i in range(len(s) - 1):
        bg = s[i:i + 2]
        if bg in _STOP:
            continue
        out.add(bg)
    return out


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--threshold", type=float, default=0.22)
    args = ap.parse_args()

    reg = build_registry()
    specs = sorted(reg.subset(), key=lambda s: s.name)
    bags = {s.name: _bigrams(s.description) for s in specs}
    scenes = {s.name: set(_SCENE_RE.findall(s.description)) for s in specs}

    pairs = []
    for a, b in itertools.combinations(specs, 2):
        j = _jaccard(bags[a.name], bags[b.name])
        shared_scene = scenes[a.name] & scenes[b.name]
        if j >= args.threshold or shared_scene:
            pairs.append((j, a.name, b.name, sorted(shared_scene)))
    pairs.sort(key=lambda t: (-len(t[3]), -t[0]))

    print(f"工具总数 {len(specs)}；可疑冲突 {len(pairs)} 对\n")
    for j, a, b, sc in pairs[:args.top]:
        flag = "★" if sc else " "
        line = f"{flag} {j:0.3f}  {a:<22} {b}"
        if sc:
            line += "   共同触发：" + "、".join(f"「{x}」" for x in sc)
        print(line)
        if args.verbose:
            common = sorted(bags[a] & bags[b])
            print("        共享词：" + " ".join(common[:24]))

    # 缺"什么时候用"的工具：description 里没有触发语气
    missing = [s.name for s in specs
               if not re.search(r"(时用|时候|的时候|时，|场景|问|让|叫|说)", s.description)]
    if missing:
        print("\n描述里没有『什么时候用』的工具（模型只能靠猜）：")
        for n in missing:
            print(f"  - {n}  →  {reg.get(n).description[:48]}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
