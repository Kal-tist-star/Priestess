"""群聊决策压测：几百轮模拟对话，看开口率、各道闸的分布、状态增长。

## 这个脚本在回答什么

群聊判定是**一串顺序闸**（autonomy → at_self → at_others → 语义点名 → 连发 →
话题/概率 → 冷却）。单条用例只能证明"某一种消息走了对的路"，证明不了
**几百条混在一起**时她的开口率落在哪里、状态会不会失控、有没有哪类消息
被某道闸意外吃掉。

所以这里不调 LLM，只压 `QqResponder._group_allowed` —— 那是所有岔路的汇点，
而且能直接喂 `now`（`handle` 路径用的是真实时钟，压不出时间相关的行为）。

## 用法

    python scripts/group_soak.py            # 默认 500 轮
    python scripts/group_soak.py 2000       # 自定义轮数

退出码 0 = 全部断言通过；1 = 有断言失败（打印失败项）。
"""

from __future__ import annotations

import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.qq_bridge import QqBridgeSettings  # noqa: E402
from src.services.qq_responder import QqResponder  # noqa: E402

PERSONA = "银狼"
MEMBERS = ["小明", "小红", "阿强", "老王", "菜菜", "阿杰", "豆豆", "路人"]
GROUP = "qq:group:9001"

#: 每种消息的权重。刻意贴近真实群：陈述最大头，问句其次，@ 和点名是少数。
KINDS = (
    ("statement", 45),
    ("question", 18),
    ("at_her", 8),
    ("at_other", 7),
    ("named_other", 9),
    ("burst", 7),
    ("mention_her", 6),
)

STATEMENTS = [
    "今天天气真不错", "我刚吃了一碗面", "这游戏更新了", "明天还要上班", "困死了",
    "刚下班", "外面下雨了", "这周末出去玩", "老板又加班", "手机没电了",
]
QUESTIONS = [
    "有人知道这个怎么弄吗？", "谁在？", "这周末去哪玩", "怎么才能不加班？",
    "哪个牌子的好用", "有没有人试过这个", "你们几点下班？", "这个为什么这么贵",
]
NAMED = [
    "小明你说呢", "小红你觉得呢", "阿强你怎么看", "老王你说说",
    "菜菜你咋看", "阿杰你来说说", "豆豆你觉得呢？",
]


def build(rate: float = 0.15) -> QqResponder:
    return QqResponder(settings=QqBridgeSettings(
        enabled=True, token="soak", persona=PERSONA, self_uin="1", owner_uin="2",
        group_autonomy=True, group_min_interval_s=0, group_ambient_rate=rate,
    ))


def payload(text: str, sender: str, *, at_self: bool = False,
            at_others: bool = False) -> dict:
    return {
        "text": text,
        "sender_id": f"qq:{abs(hash(sender)) % 90000 + 10000}",
        "sender_name": sender,
        "is_group": True,
        "group_id": GROUP,
        "at_self": at_self,
        "at_others": at_others,
        "trust_tier": 2,
        "images": [],
        "message_id": 0,
    }


def soak(rounds: int, *, rate: float = 0.15, groups: int = 1,
         seed: int = 20261210) -> dict:
    """跑 `rounds` 轮，返回按类型统计的接/不接。"""
    rng = random.Random(seed)
    resp = build(rate)
    when = datetime(2026, 12, 10, 20, 0, 0)
    tally: dict[str, dict[str, int]] = {}
    names = [k for k, _ in KINDS]
    weights = [w for _, w in KINDS]
    gids = [f"qq:group:{9001 + i}" for i in range(groups)]
    burst: dict[str, list] = {}          # gid -> [sender, 还剩几句]（刷屏不跨群）

    # 预热：每个群先让所有成员各说一句，把「见过谁」的名单建起来。
    # 不预热的话，前几条点名必然落空 —— 那是名单冷启动，不是判定写错了。
    for gid in gids:
        for who in MEMBERS:
            resp._group_allowed(payload(f"{who}来了", who), gid, now=when)

    for i in range(rounds):
        gid = gids[i % groups]
        when += timedelta(seconds=rng.randint(3, 25))

        # 刷屏是"同一个人连说"，所以要跨轮维持状态
        if burst.get(gid) and burst[gid][1] > 0:
            sender = burst[gid][0]
            left = burst[gid][1]
            burst[gid][1] -= 1
            # 第 2 句时她只见过两条，连发闸还没到线 —— 归 burst_early，不强制挡
            kind = "burst_follow" if left <= 2 else "burst_early"
            text = f"补充第{4 - left}句"
        else:
            kind = rng.choices(names, weights)[0]
            sender = rng.choice(MEMBERS)
            if kind == "statement":
                text = rng.choice(STATEMENTS)
            elif kind == "question":
                text = rng.choice(QUESTIONS)
            elif kind == "at_her":
                text = rng.choice(["银狼在吗", "银狼出来一下", "叫一下银狼"])
            elif kind == "mention_her":
                text = "银狼你觉得呢？"
            elif kind == "at_other":
                text = rng.choice(["@小明 你看这个", "@老王 来一下"])
            elif kind == "named_other":
                text = rng.choice(NAMED)
            else:  # burst：这条是连发的第一句（正常消息，该不该接由别的闸决定）
                kind = "burst_start"
                text = "我说个事"
                burst[gid] = [sender, 3]

        p = payload(text, sender,
                    at_self=(kind in ("at_her", "mention_her")),
                    at_others=(kind == "at_other"))
        spoke = bool(resp._group_allowed(p, gid, now=when))

        row = tally.setdefault(kind, {"spoke": 0, "silent": 0})
        row["spoke" if spoke else "silent"] += 1

    return {
        "tally": tally,
        "resp": resp,
        "groups": groups,
        "rounds": rounds,
    }


def report(res: dict) -> list[str]:
    fails: list[str] = []
    print(f"\n=== {res['rounds']} 轮 / {res['groups']} 个群 ===")
    print(f"{'消息类型':<14}{'接':>6}{'不接':>8}{'开口率':>10}")
    for kind, _ in sorted(list(KINDS) + [("burst_start", 0), ("burst_early", 0), ("burst_follow", 0)]):
        row = res["tally"].get(kind)
        if not row:
            continue
        total = row["spoke"] + row["silent"]
        pct = row["spoke"] / total * 100 if total else 0
        print(f"{kind:<14}{row['spoke']:>6}{row['silent']:>8}{pct:>9.1f}%")

    resp = res["resp"]
    print(f"\n状态规模：群 {len(resp._group_last)} 个（_group_last）、"
          f"尾巴 {sum(len(v) for v in resp._group_tail.values())} 条、"
          f"名单 {sum(len(v) for v in resp._group_names.values())} 人")

    # ── 断言：这些是"确定该这样"的，不是喜好 ──
    t = res["tally"]
    def rate_of(kind: str) -> float:
        row = t.get(kind) or {"spoke": 0, "silent": 0}
        n = row["spoke"] + row["silent"]
        return row["spoke"] / n if n else 0.0

    for kind in ("at_other", "named_other"):
        if t.get(kind) and rate_of(kind) > 0.02:
            fails.append(f"{kind} 开口率 {rate_of(kind):.1%} —— 被点名的不是她，不该接")
    if t.get("at_self") and rate_of("at_self") < 0.99:
        fails.append(f"at_self 开口率 {rate_of('at_self'):.1%} —— 点名叫她必须应")
    if t.get("burst_follow") and rate_of("burst_follow") > 0.02:
        fails.append(f"burst_follow 开口率 {rate_of('burst_follow'):.1%} —— 刷屏时不该插嘴")
    if t.get("statement") and rate_of("statement") > 0.45:
        fails.append(f"statement 开口率 {rate_of('statement'):.1%} —— 陈述句接太多（rate=0.15 应为 15%~30%）")
    for kind in ("_group_last", "_group_tail", "_group_names"):
        size = len(getattr(resp, kind))
        if size > res["groups"] * 1.1:
            fails.append(f"{kind} 有 {size} 项，超过群数 {res['groups']} —— 状态没收住")
    return fails


def main() -> int:
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    all_fails: list[str] = []

    print("#### 单群长跑")
    all_fails += report(soak(rounds))

    print("\n#### 多群隔离（10 群 × 1/10 轮数）")
    all_fails += report(soak(rounds, groups=10, seed=7))

    print("\n#### 话头延续（45 秒窗口）")
    resp = build(rate=0.0)
    base = datetime(2026, 12, 10, 20, 0, 0)
    resp._group_last[GROUP] = base - timedelta(seconds=10)
    near = bool(resp._group_allowed(payload("哈哈哈哈", "小明"), GROUP, now=base))
    resp._group_last[GROUP] = base - timedelta(seconds=60)
    far = bool(resp._group_allowed(payload("哈哈哈哈", "小明"), GROUP, now=base))
    print(f"  刚接过话头（10 秒前）-> {near}；一分钟前 -> {far}")
    if not near:
        all_fails.append("45 秒窗口内她刚说过话，陈述句仍被挡")
    if far:
        all_fails.append("45 秒窗口外仍被当成话头延续")

    print("\n#### 关掉 autonomy")
    resp = build()
    resp._settings.group_autonomy = False
    spoke = resp._group_allowed(payload("随便说说", "小明"), GROUP,
                                now=datetime(2026, 12, 10, 20))
    if spoke:
        all_fails.append("group_autonomy 关着还开口")
    print(f"  关着时开口? {spoke}")

    if all_fails:
        print("\n失败项：")
        for f in all_fails:
            print("  ❌ " + f)
        return 1
    print("\n✅ 全部断言通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
