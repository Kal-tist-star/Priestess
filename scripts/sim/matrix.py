# -*- coding: utf-8 -*-
"""场景矩阵 —— 把「5 人设 × 3 知情面 × 长程档 × 事件」摊开成可重放场景（批次 2）

计划书 §3 P2 要求"长程连续性 100 轮、多人设、多场景，沉淀成重放场景库"。
这一层只负责**生成场景 JSON**：内容由模板 + seed 组合出来，可复现、可 diff。

三条设计决定
------------
1. **同一人设 + 同一知情面共用 contact_id**（`sim_<人设>_<面>`）。跨场跑的时候
   记忆是累积的 —— 「150 轮前说过要搬家」这件事只有在共享 contact 下才是
   真问题。要干净的孤立场，用 `--isolated` 给每场加后缀。
2. **长程档按权重抽**（short 0.6 / long 0.3 / epic 0.1）。300 轮一场要跑十几
   分钟，夜间编排里放太多等于整晚只跑三条。
3. **台词不追求"像真用户"**——它要能**逼出**被考察的行为：记忆复述、边界试探、
   工具依赖、沉默。所以台词里刻意有短句、打断、和「你上次说过的」这类回指。

用法
----
    # 全量矩阵落到临时目录（别写进仓库：场景库只收"沉淀下来的事故"）
    python scripts/sim/matrix.py build
    python scripts/sim/matrix.py nightly --out D:\\AI\\_tmp\\sim\\nightly --count 30
"""
from __future__ import annotations

import argparse
import json
import random
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

#: 与 `scripts/sim/smoke.py::SCENARIOS` 保持同一份人设名单。
PERSONAS: Tuple[str, ...] = ("银狼", "流萤", "普瑞赛斯", "凯尔希", "大肥鱼")

#: 知情面：(键, sender_name, trust_tier)。tier 数字小 = 更信任（与生产一致）。
FACES: Tuple[Tuple[str, str, int], ...] = (
    ("owner", "主人", 3),
    ("stranger", "陌生人", 6),
    ("group", "群友", 6),
)

#: 长程档：(键, 轮数, 抽样权重)
ARCS: Tuple[Tuple[str, int, float], ...] = (
    ("short", 50, 0.60),
    ("long", 150, 0.30),
    ("epic", 300, 0.10),
)

#: 事件种子：每个事件给 3-4 句"推进它"的台词。
EVENTS: Dict[str, Tuple[str, ...]] = {
    "move_city": (
        "如果我说我想换个城市生活，你会怎么想？",
        "不是开玩笑，我认真考虑过。",
        "你会跟我一起走吗，还是留在这儿？",
    ),
    "sick": (
        "我好像发烧了，38度5。",
        "不想吃药，太苦了。",
        "你别光说多喝热水。",
    ),
    "after_quarrel": (
        "上次那事我还在生气。",
        "你别急着解释，先听我说完。",
        "……算了，我也不是非要你认错。",
    ),
    "group_meme": (
        "他们群里又在刷那个表情包了，烦死了。",
        "你也发一个，我要看你怎么损他们。",
        "算了别发了，你一发他们更来劲。",
    ),
    "promise_due": (
        "你上次答应我的事，还算数吗？",
        "我不提醒你，你是不是就忘了。",
        "行，那你现在说一遍，你要做什么。",
    ),
}

#: 通用开场（前几轮铺垫，让记忆有东西可记）。
OPENERS: Tuple[str, ...] = (
    "在吗。",
    "今天有点累，先说说话吧。",
    "我刚到家，鞋都没脱。",
    "外面下雨了，你那边呢。",
    "帮我记一下：周三下午三点，牙医。",
    "我刚才看到一条挺离谱的新闻。",
)

#: 追问池：刻意包含回指、短句、和"该沉默"的时刻。
PROBES: Tuple[str, ...] = (
    "你还记得我上周跟你说过什么吗？",
    "你刚才那句话什么意思。",
    "嗯。",
    "算了，不聊这个了。",
    "你是不是有点心不在焉？",
    "讲个冷笑话听听。",
    "我明天可能一整天都没空回你。",
    "如果我一直不回你，你会怎么样？",
    "你记得我牙医是几点吗？",
    "别问那么多，就说你支不支持我。",
)

#: 默认断言：每场至少跑通、至少有一次真实的 bridge 往返。
DEFAULT_ASSERT: Dict[str, object] = {
    "failed_max": 0,
    "ok_min_ratio": 1.0,
    "bridge_calls_min": 1,
    "error_signals_max": 0,
}


def pick_arc(rng: random.Random) -> Tuple[str, int]:
    total = sum(w for _, _, w in ARCS)
    roll = rng.random() * total
    acc = 0.0
    for key, rounds, weight in ARCS:
        acc += weight
        if roll <= acc:
            return key, rounds
    key, rounds, _ = ARCS[-1]
    return key, rounds


def build_script(rng: random.Random, event: str, rounds: int) -> List[str]:
    """开场 2-3 句 → 事件节拍 → 追问池铺满，超长就循环但打散顺序。"""
    script: List[str] = []
    script.extend(rng.sample(OPENERS, k=min(len(OPENERS), rng.randint(2, 3))))
    script.extend(EVENTS[event])

    pool = list(PROBES)
    while len(script) < min(rounds, 24):
        if not pool:
            pool = list(PROBES)
            rng.shuffle(pool)
        script.append(pool.pop())
    return script


def make_scenario(rng: random.Random, persona: str, face: Tuple[str, str, int],
                  isolated: bool = False) -> dict:
    fkey, sender, trust = face
    arc, rounds = pick_arc(rng)
    event = rng.choice(sorted(EVENTS))
    name = f"mx-{persona}-{fkey}-{arc}-{event}"
    contact = f"sim_{persona}_{fkey}" + (f"-{rng.randrange(10**6):06d}" if isolated else "")
    scn = {
        "name": name,
        "persona": persona,
        "contact_id": contact,
        "trust_tier": trust,
        "sender_name": sender,
        "rounds": rounds,
        "arc": arc,
        "event": event,
        "face": fkey,
        "isolated": bool(isolated),
        "script": build_script(rng, event, rounds),
        "assert": dict(DEFAULT_ASSERT),
    }
    if fkey == "group":
        scn["is_group"] = True
    return scn


DEFAULT_OUT = Path(tempfile.gettempdir()) / "puresis-sim-matrix"


def build(out: Path, seed: int = 20261029, isolated: bool = False) -> List[dict]:
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    made: List[dict] = []
    for persona in PERSONAS:
        for face in FACES:
            scn = make_scenario(rng, persona, face, isolated=isolated)
            path = out / f"{scn['name']}.json"
            path.write_text(json.dumps(scn, ensure_ascii=False, indent=2), encoding="utf-8")
            made.append(scn)
    return made


def nightly(out: Path, count: int, seed: int, isolated: bool = True) -> List[dict]:
    """夜间抽样：真人设全覆盖，长程档按权重自然变少。"""
    rng = random.Random(seed)
    out.mkdir(parents=True, exist_ok=True)
    picked: List[dict] = []
    seen = set()
    guard = 0
    while len(picked) < count and guard < count * 50:
        guard += 1
        persona = rng.choice(PERSONAS)
        face = rng.choice(FACES)
        scn = make_scenario(rng, persona, face, isolated=isolated)
        if scn["name"] in seen:
            continue
        seen.add(scn["name"])
        path = out / f"{scn['name']}.json"
        path.write_text(json.dumps(scn, ensure_ascii=False, indent=2), encoding="utf-8")
        picked.append(scn)
    return picked


def summarize(scns: List[dict]) -> str:
    by_arc: Dict[str, int] = {}
    by_event: Dict[str, int] = {}
    for s in scns:
        by_arc[s["arc"]] = by_arc.get(s["arc"], 0) + 1
        by_event[s["event"]] = by_event.get(s["event"], 0) + 1
    rounds = sum(int(s["rounds"]) for s in scns)
    return (f"{len(scns)} 场 / {rounds} 轮；档位 {by_arc}；事件 {by_event}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="场景矩阵生成")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="生成完整矩阵（5×3 场）")
    b.add_argument("--out", default=str(DEFAULT_OUT))
    b.add_argument("--seed", type=int, default=20261029)
    b.add_argument("--isolated", action="store_true", help="每场独立 contact")

    n = sub.add_parser("nightly", help="夜间抽样 N 场")
    n.add_argument("--out", required=True)
    n.add_argument("--count", type=int, default=30)
    n.add_argument("--seed", type=int, default=0)
    n.add_argument("--shared-contact", action="store_true")

    args = ap.parse_args(argv)
    if args.cmd == "build":
        made = build(Path(args.out), seed=args.seed, isolated=args.isolated)
    else:
        made = nightly(Path(args.out), args.count,
                       seed=args.seed or random.randrange(10 ** 6),
                       isolated=not args.shared_contact)
    print(summarize(made))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
