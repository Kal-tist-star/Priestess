# -*- coding: utf-8 -*-
"""群聊里的小游戏（2026-12-10）

为什么值得单独一层
------------------
游戏是**唯一一种让群友主动回来找她**的交互。问答是一次性的，游戏是有回合的：
有人开了局，别人会围观、会插话、会问"还有吗"。

但游戏工具和别的工具不一样，它们**有状态**，而且是"跨轮、按群隔离、会过期"
的状态。这一层把这件事收在一个地方：

- `_ROOMS[<kind>:<群/私聊>] = {...}` —— 一个群同一时刻只能有一局同类游戏，
  但可以同时开一局猜数字和一局成语接龙（互不干扰）。
- 30 分钟没人动就过期（`_TTL`）。不做定时清理线程，每次取的时候顺手扫。
- **状态在进程内存里**。core 进程重启 = 所有局作废，玩家会看到"这局没了"，
  这比假装还在要好。

设计口径
--------
1. **一个游戏一个工具**，内部用 `action` 分派 `start/play/stop`。不合并成
   一个大工具，也不拆成十几个 —— 工具名是模型唯一的路标，`blackjack`
   比 `game(action="bj")` 好选得多。
2. **不替玩家玩**。猜错了就是猜错了，不给"要不要再来一次"的商量。
   机器人的活儿是把提示说清楚。
3. **不超过 6 行**。游戏回复要塞进 QQ 消息，长文会把对话压死。
4. **成语接龙只认真成语**。用 `fun_corpus.IDIOMS` 校验，编的词一律不认 ——
   群友最爱干的事就是编一个出来看你认不认。
"""

from __future__ import annotations

import logging
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from . import fun_corpus as C
from .spec import (
    DANGER_SAFE,
    GROUP_QQ,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

#: 一局游戏多久没人碰就作废（秒）
_TTL = 30 * 60

#: 所有在进行的局。key = f"{kind}:{scope}"
_ROOMS: Dict[str, Dict[str, Any]] = {}

_SYS_RNG = random.SystemRandom()


# ── 房间管理 ──────────────────────────────────────────────────


def _scope(ctx: ToolContext) -> str:
    """群 → 按群隔离；私聊 → 按人隔离。

    按群隔离是必须的：A 群在玩猜数字，B 群不该被同一个目标的提示串进去。
    """
    parts = str(ctx.contact_id or "").split(":")
    if len(parts) >= 3 and parts[1] == "group":
        return f"group:{parts[2]}"
    return f"dm:{ctx.contact_id or 'unknown'}"


def _key(ctx: ToolContext, kind: str) -> str:
    return f"{kind}:{_scope(ctx)}"


def _sweep() -> None:
    """顺手清过期局。局数很少（几十个），全扫也不心疼。"""
    now = time.time()
    stale = [k for k, room in _ROOMS.items() if now - room.get("ts", 0) > _TTL]
    for k in stale:
        _ROOMS.pop(k, None)


def _get(ctx: ToolContext, kind: str) -> Optional[Dict[str, Any]]:
    _sweep()
    room = _ROOMS.get(_key(ctx, kind))
    if room is None:
        return None
    if time.time() - room.get("ts", 0) > _TTL:
        _ROOMS.pop(_key(ctx, kind), None)
        return None
    return room


def _put(ctx: ToolContext, kind: str, room: Dict[str, Any]) -> None:
    room["ts"] = time.time()
    _ROOMS[_key(ctx, kind)] = room


def _drop(ctx: ToolContext, kind: str) -> None:
    _ROOMS.pop(_key(ctx, kind), None)


def _no_room(what: str) -> ToolResult:
    return ToolResult.fail(f"这个群现在没有在玩的{what}。要开一局就说 start。")


# ── 1. 猜数字 ────────────────────────────────────────────────


async def _guess_number(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "start").strip().lower()
    if action in ("stop", "结束", "不玩了"):
        had = _get(ctx, "guess") is not None
        _drop(ctx, "guess")
        return ToolResult.done("这局猜数字结束了。" if had else "本来就没在玩。", "guess stop")

    if action in ("start", "开", "开始"):
        room = _get(ctx, "guess")
        if room is not None:
            return ToolResult.fail(
                f"已经在玩了：{room['lo']} 到 {room['hi']} 之间，"
                f"猜了 {room['tries']} 次。要重开先说 stop。")
        try:
            upper = int(args.get("upper") or 100)
        except (TypeError, ValueError):
            upper = 100
        upper = max(10, min(9999, upper))
        _put(ctx, "guess", {
            "target": _SYS_RNG.randint(1, upper),
            "lo": 1, "hi": upper, "tries": 0,
            "who": str(args.get("who") or "").strip(),
        })
        return ToolResult.done(
            f"想好了一个 1 到 {upper} 之间的数。开始猜吧，我只会说大了还是小了。",
            f"guess start upper={upper}")

    # play
    room = _get(ctx, "guess")
    if room is None:
        return _no_room("猜数字")
    try:
        guess = int(str(args.get("number") or "").strip())
    except (TypeError, ValueError):
        return ToolResult.fail("给我一个整数。")
    room["tries"] += 1
    if guess == room["target"]:
        tries = room["tries"]
        _drop(ctx, "guess")
        return ToolResult.done(f"对了！就是 {guess}，猜了 {tries} 次。", f"guess win {tries}")
    if guess < room["target"]:
        room["lo"] = max(room["lo"], guess + 1)
        hint = "小了"
    else:
        room["hi"] = min(room["hi"], guess - 1)
        hint = "大了"
    _put(ctx, "guess", room)
    span = room["hi"] - room["lo"] + 1
    return ToolResult.done(
        f"{hint}。现在范围是 {room['lo']} 到 {room['hi']}（还剩 {span} 个数），"
        f"第 {room['tries']} 次。",
        f"guess miss tries={room['tries']}")


# ── 2. 数字炸弹 ──────────────────────────────────────────────


async def _bomb_game(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "start").strip().lower()
    if action in ("stop", "结束"):
        had = _get(ctx, "bomb") is not None
        _drop(ctx, "bomb")
        return ToolResult.done("炸弹拆了。" if had else "本来就没埋。", "bomb stop")

    if action in ("start", "开", "开始"):
        if _get(ctx, "bomb") is not None:
            return ToolResult.fail("这局还没炸呢，直接报数，或者先 stop。")
        _put(ctx, "bomb", {"target": _SYS_RNG.randint(1, 100), "lo": 1, "hi": 100,
                           "rounds": 0})
        return ToolResult.done(
            "炸弹埋在 1 到 100 之间。轮流报数，谁报中了谁请客。",
            "bomb start")

    room = _get(ctx, "bomb")
    if room is None:
        return _no_room("数字炸弹")
    raw = args.get("number")
    if raw is None:
        raw = args.get("n")
    try:
        number = int(str(raw).strip())
    except (TypeError, ValueError):
        return ToolResult.fail("报个整数。")
    if not room["lo"] <= number <= room["hi"]:
        return ToolResult.fail(f"现在只能报 {room['lo']} 到 {room['hi']} 之间的数。")
    room["rounds"] += 1
    if number == room["target"]:
        _drop(ctx, "bomb")
        return ToolResult.done(f"💥 炸了。就是 {number}，第 {room['rounds']} 轮。",
                               "bomb boom")
    if number < room["target"]:
        room["lo"] = number + 1
    else:
        room["hi"] = number - 1
    _put(ctx, "bomb", room)
    if room["lo"] == room["hi"]:
        # 只剩一个数，直接让他踩
        return ToolResult.done(f"安全。现在只剩 {room['lo']} 了 —— 没得选，报它吧。",
                               "bomb narrow")
    return ToolResult.done(
        f"安全。范围缩到 {room['lo']} 到 {room['hi']}，第 {room['rounds']} 轮。",
        "bomb safe")


# ── 3. 成语接龙 ──────────────────────────────────────────────


def _pick_idiom_starting_with(char: str, used: List[str]) -> Optional[str]:
    candidates = [w for w in C.IDIOM_BY_HEAD.get(char, ()) if w not in used]
    if not candidates:
        return None
    return _SYS_RNG.choice(candidates)


async def _idiom_chain(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "start").strip().lower()
    if action in ("stop", "结束"):
        had = _get(ctx, "idiom") is not None
        _drop(ctx, "idiom")
        return ToolResult.done("接龙结束了。" if had else "本来就没开始。", "idiom stop")

    if action in ("start", "开", "开始"):
        if _get(ctx, "idiom") is not None:
            return ToolResult.fail("已经在接了，直接报你的词。")
        seed = _SYS_RNG.choice(C.IDIOMS)
        _put(ctx, "idiom", {"last": seed, "used": [seed], "score": 0})
        return ToolResult.done(
            f"我先来：{seed}\n该你了 —— 首字要是「{seed[-1]}」。",
            f"idiom start {seed}")

    room = _get(ctx, "idiom")
    if room is None:
        return _no_room("成语接龙")
    word = str(args.get("word") or args.get("idiom") or "").strip()
    word = word.strip("，。！？,.!? \t\"'“”")
    if not word:
        return ToolResult.fail("报个成语。")
    if word not in C.IDIOM_SET:
        return ToolResult.fail(
            f"「{word}」不在我的成语库里 —— 要么不是四字成语，要么是你现编的。"
            "换一个。")
    if word in room["used"]:
        return ToolResult.fail(f"「{word}」这局用过了。")
    want = room["last"][-1]
    if word[0] != want:
        return ToolResult.fail(f"接不上：上一个是「{room['last']}」，"
                               f"你的词得从「{want}」开头。")
    room["used"].append(word)
    room["score"] += 1
    reply = _pick_idiom_starting_with(word[-1], room["used"])
    if reply is None:
        _drop(ctx, "idiom")
        return ToolResult.done(
            f"「{word}」—— 我接不上了（库里没有以「{word[-1]}」开头的）。你赢，"
            f"连了 {room['score']} 个。", "idiom win")
    room["used"].append(reply)
    room["last"] = reply
    _put(ctx, "idiom", room)
    return ToolResult.done(
        f"{word} → 我接：{reply}\n下一个首字是「{reply[-1]}」。已连 {room['score']} 个。",
        f"idiom {room['score']}")


# ── 4. 猜单词（Wordle） ─────────────────────────────────────


def _wordle_feedback(guess: str, answer: str) -> str:
    """绿=位置对，黄=字母在但位置不对，灰=没有。"""
    guess = guess.lower()
    answer = answer.lower()
    marks = ["⬜"] * 5
    pool = list(answer)
    for i, ch in enumerate(guess):
        if ch == answer[i]:
            marks[i] = "🟩"
            pool[i] = None  # type: ignore[call-overload]
    for i, ch in enumerate(guess):
        if marks[i] == "🟩":
            continue
        if ch in pool:
            marks[i] = "🟨"
            pool[pool.index(ch)] = None  # type: ignore[call-overload]
    return "".join(marks)


async def _wordle(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "start").strip().lower()
    if action in ("stop", "结束"):
        room = _get(ctx, "wordle")
        _drop(ctx, "wordle")
        if room:
            return ToolResult.done(f"不猜了，那颗词是 {room['answer'].upper()}。",
                                   "wordle giveup")
        return ToolResult.done("本来就没在猜。", "wordle stop")

    if action in ("start", "开", "开始"):
        if _get(ctx, "wordle") is not None:
            return ToolResult.fail("已经在猜了，直接报五个字母的单词。")
        _put(ctx, "wordle", {"answer": _SYS_RNG.choice(C.WORDS5).upper(),
                             "tries": 0, "history": []})
        return ToolResult.done(
            "猜一个五个字母的英文单词，六次机会。\n"
            "🟩 位置对 · 🟨 有这个字母但位置不对 · ⬜ 没有这个字母。",
            "wordle start")

    room = _get(ctx, "wordle")
    if room is None:
        return _no_room("猜单词")
    guess = str(args.get("word") or "").strip().lower()
    if len(guess) != 5 or not guess.isalpha() or not guess.isascii():
        return ToolResult.fail("要五个英文字母，比如 apple。")
    room["tries"] += 1
    marks = _wordle_feedback(guess, room["answer"])
    room["history"].append(f"{guess.upper()} {marks}")
    # 答案存的是大写（显示用），猜词是小写 —— 比较必须统一，
    # 否则会出现"五个绿但没判赢"这种最让玩家火大的情况。
    if guess == str(room["answer"]).lower():
        tries = room["tries"]
        _drop(ctx, "wordle")
        return ToolResult.done(
            f"{marks}\n对了！{guess.upper()}，用了 {tries} 次。", f"wordle win {tries}")
    if room["tries"] >= 6:
        answer = room["answer"]
        _drop(ctx, "wordle")
        return ToolResult.done(
            "\n".join(room["history"]) + f"\n六次用完，答案是 {answer}。",
            "wordle lose")
    _put(ctx, "wordle", room)
    left = 6 - room["tries"]
    return ToolResult.done(
        f"{guess.upper()}  {marks}\n还剩 {left} 次。", f"wordle try {room['tries']}")


# ── 5. 21 点 ────────────────────────────────────────────────

_SUITS = ("♠", "♥", "♣", "♦")
_RANKS: Tuple[Tuple[str, int], ...] = (
    ("A", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 5), ("6", 6), ("7", 7),
    ("8", 8), ("9", 9), ("10", 10), ("J", 10), ("Q", 10), ("K", 10),
)


def _draw_card() -> Tuple[str, int]:
    rank, value = _SYS_RNG.choice(_RANKS)
    return f"{rank}{_SYS_RNG.choice(_SUITS)}", value


def _hand_value(cards: List[Tuple[str, int]]) -> int:
    total = sum(v for _, v in cards)
    aces = sum(1 for label, _ in cards if label.startswith("A"))
    while aces and total + 10 <= 21:
        total += 10
        aces -= 1
    return total


def _show(cards: List[Tuple[str, int]]) -> str:
    return " ".join(label for label, _ in cards)


async def _blackjack(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "start").strip().lower()
    if action in ("stop", "结束"):
        had = _get(ctx, "bj") is not None
        _drop(ctx, "bj")
        return ToolResult.done("牌局收了。" if had else "本来就没开牌。", "bj stop")

    if action in ("start", "开", "开始"):
        if _get(ctx, "bj") is not None:
            return ToolResult.fail("牌已经发过了，说 hit 或 stand。")
        room = {"player": [_draw_card(), _draw_card()],
                "dealer": [_draw_card()], "done": False}
        _put(ctx, "bj", room)
        pv = _hand_value(room["player"])
        if pv == 21:
            _drop(ctx, "bj")
            return ToolResult.done(
                f"你：{_show(room['player'])} = 21 —— 天胡，直接赢。", "bj natural")
        return ToolResult.done(
            f"你：{_show(room['player'])} = {pv}\n"
            f"我明牌：{_show(room['dealer'])}\n"
            "要牌（hit）还是不要（stand）？", "bj deal")

    room = _get(ctx, "bj")
    if room is None:
        return _no_room("21 点")
    move = str(args.get("move") or args.get("action") or "").strip().lower()
    if move in ("hit", "要", "要牌", "来一张"):
        room["player"].append(_draw_card())
        pv = _hand_value(room["player"])
        if pv > 21:
            _drop(ctx, "bj")
            return ToolResult.done(
                f"你：{_show(room['player'])} = {pv} —— 爆了。", "bj bust")
        _put(ctx, "bj", room)
        return ToolResult.done(
            f"你：{_show(room['player'])} = {pv}\n"
            f"我明牌：{_show(room['dealer'])}\n再来一张？",
            "bj hit")
    if move in ("stand", "不", "不要", "停", "过"):
        while _hand_value(room["dealer"]) < 17:
            room["dealer"].append(_draw_card())
        pv = _hand_value(room["player"])
        dv = _hand_value(room["dealer"])
        _drop(ctx, "bj")
        head = f"你：{_show(room['player'])} = {pv}\n我：{_show(room['dealer'])} = {dv}\n"
        if dv > 21:
            verdict = "我爆了，你赢。"
        elif dv > pv:
            verdict = "我大，这局我的。"
        elif dv == pv:
            verdict = "平手。"
        else:
            verdict = "你大，你赢。"
        return ToolResult.done(head + verdict, f"bj stand {pv}v{dv}")
    return ToolResult.fail("说 hit 要牌，或者 stand 不要。")


# ── 注册 ────────────────────────────────────────────────────

_ACTION_DOC = "start 开一局 / play 出一步 / stop 结束"


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="guess_number",
        description="群里一起猜数字时用。先 start 开局，之后每报一个数，你只回"
                    "「大了」或者「小了」，猜中说抱歉没用 —— 说对了。私聊也能玩。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "play", "stop"],
                           "description": _ACTION_DOC + "，默认 start"},
                "upper": {"type": "integer",
                          "description": "start 时用：上界，默认 100"},
                "number": {"type": "integer",
                           "description": "play 时用：对方报的数"},
            },
            "required": [],
        },
        handler=_guess_number, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="bomb_game",
        description="陪主人玩一局数字炸弹（范围里埋雷，轮流报数，谁报中谁输）。"
                    "他说「玩数字炸弹」「猜个炸弹」时用。"
                    "start 开局，之后每轮把他报的数传进来，范围会自动缩小。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "play", "stop"],
                           "description": _ACTION_DOC + "，默认 start"},
                "number": {"type": "integer", "description": "play 时用：对方报的数"},
            },
            "required": [],
        },
        handler=_bomb_game, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="idiom_chain",
        description="成语接龙。start 由你出第一个词，之后每轮把对方说的成语传进来；"
                    "工具会校验它是不是真成语、首字对不对，并给出你可以接的下一个词。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "play", "stop"],
                           "description": _ACTION_DOC + "，默认 start"},
                "word": {"type": "string", "description": "play 时用：对方说的成语"},
            },
            "required": [],
        },
        handler=_idiom_chain, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="wordle",
        description="陪主人玩一局 Wordle 猜词（五个字母的英文单词，六次机会）。"
                    "他说「玩 wordle」「猜单词」时用。"
                    "start 开局，之后每轮把他猜的词传进来。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["start", "play", "stop"],
                           "description": _ACTION_DOC + "，默认 start"},
                "word": {"type": "string", "description": "play 时用：对方猜的五字母单词"},
            },
            "required": [],
        },
        handler=_wordle, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="blackjack",
        description="陪主人玩一局 21 点（黑杰克）。他说「来把 21 点」「玩黑杰克」时用。"
                    "start 发牌，之后用 hit（要牌）/ stand（不要）推进；"
                    "你当庄、他当闲家，点到为止别加戏。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["start", "hit", "stand", "stop"],
                           "description": "start 发牌 / hit 要牌 / stand 不要 / stop 收局"},
            },
            "required": [],
        },
        handler=_blackjack, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
