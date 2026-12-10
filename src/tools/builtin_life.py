# -*- coding: utf-8 -*-
"""生活琐事工具 —— 引用、汇率、番茄钟、转盘（2026-12-10）

这四个的共性：**一次调用就该给出一个明确结果**，不需要多轮、不碰主人
的隐私存储。所以它们和 `builtin_fun`（随机娱乐）、`builtin_games`（带
状态的游戏）分开。

其中三条与"别瞎编"直接相关：

- `quote_line` 只收**出处确定**的短句。语录类工具最容易翻车 —— 模型
  会顺手把"爱因斯坦说过"编给一句没人说过的话。所以词库里每条都带作者
  与篇目，工具回给模型的是"某某在《某某》里写过：……"，让它在转述时
  有据可依。
- `convert_currency` 是**离线静态表**，不是实时行情。回包第一句就写明
  这一点，否则她会把 2024 年的汇率当今天的讲给主人听。
- `pomodoro` 的剩余时间由**开始时刻**算，不是每次减一。进程休眠、对话
  中断再回来，数字仍然对得上。
"""

from __future__ import annotations

import hashlib
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .spec import (
    DANGER_SAFE,
    GROUP_QQ,
    ToolContext,
    ToolResult,
    ToolSpec,
)

# ── 共用 ────────────────────────────────────────────────────────────────


def _scope(ctx: ToolContext) -> str:
    cid = str(ctx.contact_id or "")
    parts = cid.split(":")
    if len(parts) >= 3 and parts[0] == "qq" and parts[1] == "group":
        return "group:" + parts[2]
    return "dm:" + (cid or (ctx.persona_name or "anon"))


def _key(ctx: ToolContext, kind: str) -> str:
    return f"{kind}:{_scope(ctx)}"


def _rng(ctx: ToolContext, salt: str, *, daily: bool = True):
    """可复现的随机源。

    与 `builtin_fun._rng` 同一取舍：同一人同一天抽到的东西应当稳定，
    否则主人问一句"我刚抽的是什么"她会给出第二个答案。
    """
    import random

    day = datetime.now().strftime("%Y-%m-%d") if daily else str(time.time_ns())
    seed = f"{salt}|{day}|{ctx.contact_id}|{ctx.persona_name}"
    h = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return random.Random(int(h[:16], 16))


# ── 语录 ────────────────────────────────────────────────────────────────

#: 每条都要能说出**谁、在哪本书/哪一篇**。宁可少，不可编。
_QUOTES: Tuple[Tuple[str, str, str], ...] = (
    ("孔子", "《论语·学而》", "学而时习之，不亦说乎？有朋自远方来，不亦乐乎？"),
    ("孔子", "《论语·里仁》", "见贤思齐焉，见不贤而内自省也。"),
    ("孔子", "《论语·卫灵公》", "工欲善其事，必先利其器。"),
    ("孔子", "《论语·子罕》", "岁寒，然后知松柏之后凋也。"),
    ("老子", "《道德经·第六十三章》", "天下难事，必作于易；天下大事，必作于细。"),
    ("老子", "《道德经·第六十四章》", "合抱之木，生于毫末；九层之台，起于累土。"),
    ("老子", "《道德经·第三十三章》", "知人者智，自知者明。胜人者有力，自胜者强。"),
    ("庄子", "《庄子·养生主》", "吾生也有涯，而知也无涯。"),
    ("孟子", "《孟子·告子下》", "天将降大任于是人也，必先苦其心志，劳其筋骨。"),
    ("荀子", "《荀子·劝学》", "不积跬步，无以至千里；不积小流，无以成江海。"),
    ("荀子", "《荀子·劝学》", "锲而舍之，朽木不折；锲而不舍，金石可镂。"),
    ("《周易》", "《周易·乾卦》", "天行健，君子以自强不息。"),
    ("《礼记》", "《礼记·学记》", "学然后知不足，教然后知困。"),
    ("《礼记》", "《礼记·中庸》", "凡事豫则立，不豫则废。"),
    ("屈原", "《离骚》", "路漫漫其修远兮，吾将上下而求索。"),
    ("陶渊明", "《饮酒·其五》", "采菊东篱下，悠然见南山。"),
    ("王勃", "《滕王阁序》", "落霞与孤鹜齐飞，秋水共长天一色。"),
    ("李白", "《将进酒》", "天生我材必有用，千金散尽还复来。"),
    ("杜甫", "《望岳》", "会当凌绝顶，一览众山小。"),
    ("苏轼", "《定风波》", "回首向来萧瑟处，归去，也无风雨也无晴。"),
    ("苏轼", "《题西林壁》", "不识庐山真面目，只缘身在此山中。"),
    ("陆游", "《冬夜读书示子聿》", "纸上得来终觉浅，绝知此事要躬行。"),
    ("朱熹", "《观书有感》", "问渠那得清如许？为有源头活水来。"),
    ("王阳明", "《传习录》", "知是行之始，行是知之成。"),
    ("鲁迅", "《故乡》", "其实地上本没有路，走的人多了，也便成了路。"),
    ("鲁迅", "《热风·随感录四十一》", "愿中国青年都摆脱冷气，只是向上走。"),
    ("泰戈尔", "《飞鸟集》", "如果你因失去了太阳而流泪，那么你也将失去群星了。"),
    ("泰戈尔", "《飞鸟集》", "生如夏花之绚烂，死如秋叶之静美。"),
    ("歌德", "《浮士德》", "凡是值得思考的事情，没有不是被人思考过的；我们必须做的只是试图重新加以思考而已。"),
    ("罗曼·罗兰", "《约翰·克利斯朵夫》", "世界上只有一种真正的英雄主义，那就是认清生活的真相后依然热爱生活。"),
    ("加缪", "《西西弗神话》", "在隆冬，我终于知道，我身上有一个不可战胜的夏天。"),
    ("汪曾祺", "《人间草木》", "如果你来访我，我不在，请和我门外的花坐一会儿。"),
    ("木心", "《文学回忆录》", "岁月不饶人，我亦未曾饶过岁月。"),
)


async def _quote_line(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    who = str(args.get("author") or "").strip()
    picked = [q for q in _QUOTES if not who or who in q[0]]
    if not picked:
        known = "、".join(sorted({q[0] for q in _QUOTES}))
        return ToolResult.fail(
            f"词库里没有 {who} 的句子。手上有这些：{known}。"
            "要别的就直说没有，别自己编一句安到他头上。"
        )
    name, where, line = _rng(ctx, f"quote:{who}").choice(picked)
    return ToolResult.done(
        f"{name}{where}：「{line}」",
        audit_text=f"引用 {name}",
        author=name, source=where, line=line,
    )


# ── 汇率（离线参考） ────────────────────────────────────────────────────

#: 以人民币为基准的**离线参考**汇率（1 单位外币 ≈ 多少元）。
#: 数值是量级参考，不是行情。回包必须让模型看见这一点。
_FX_TO_CNY: Dict[str, float] = {
    "CNY": 1.0, "RMB": 1.0, "人民币": 1.0,
    "USD": 7.20, "美元": 7.20,
    "EUR": 7.80, "欧元": 7.80,
    "JPY": 0.047, "日元": 0.047,
    "GBP": 9.15, "英镑": 9.15,
    "HKD": 0.92, "港币": 0.92,
    "KRW": 0.0052, "韩元": 0.0052,
    "TWD": 0.222, "新台币": 0.222,
    "SGD": 5.35, "新加坡元": 5.35,
    "AUD": 4.70, "澳元": 4.70,
    "CAD": 5.25, "加元": 5.25,
    "RUB": 0.078, "卢布": 0.078,
    "THB": 0.20, "泰铢": 0.20,
    "INR": 0.086, "卢比": 0.086,
}

_FX_ALIAS = {"rmb": "CNY", "cny": "CNY", "usd": "USD", "eur": "EUR",
             "jpy": "JPY", "gbp": "GBP", "hkd": "HKD", "krw": "KRW",
             "twd": "TWD", "sgd": "SGD", "aud": "AUD", "cad": "CAD",
             "rub": "RUB", "thb": "THB", "inr": "INR"}

#: 中文名 → 规范代码。表里的键混了两种写法，返回时必须**统一成代码**，
#: 否则 `data["src"]` 一会儿是 "JPY" 一会儿是 "日元"，下游没法用。
_FX_CANON = {"人民币": "CNY", "美元": "USD", "欧元": "EUR", "日元": "JPY",
             "英镑": "GBP", "港币": "HKD", "韩元": "KRW", "新台币": "TWD",
             "新加坡元": "SGD", "澳元": "AUD", "加元": "CAD", "卢布": "RUB",
             "泰铢": "THB", "卢比": "INR"}


def _fx_code(raw: str) -> Optional[str]:
    s = str(raw or "").strip()
    if not s:
        return None
    if s in _FX_CANON:
        return _FX_CANON[s]
    up = s.upper()
    if up in _FX_TO_CNY:
        return up
    return _FX_ALIAS.get(s.lower())


async def _convert_currency(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    src, dst = _fx_code(args.get("from")), _fx_code(args.get("to"))
    if not src or not dst:
        bad = args.get("from") if not src else args.get("to")
        cn = "、".join(k for k in _FX_TO_CNY if not k.isascii())
        return ToolResult.fail(
            f"不认识「{bad}」这个币种。认得的有：{cn}"
            f"（也可以直接写代码，如 USD / CNY / JPY）。"
        )
    # `or 1` 会把 0 变成 1 —— 那是「多少美元」问成零却被当成一块钱答，
    # 所以只把 None / 空串当缺省，0 留给下面的合法性检查去拦。
    raw_amount = args.get("amount")
    if raw_amount is None or raw_amount == "":
        amount = 1.0
    else:
        try:
            amount = float(raw_amount)
        except (TypeError, ValueError):
            return ToolResult.fail("数额得是个数字。")
    if amount <= 0:
        return ToolResult.fail("数额得大于零。")

    out = amount * _FX_TO_CNY[src] / _FX_TO_CNY[dst]
    nice = f"{out:,.2f}" if out >= 0.01 else f"{out:.6f}"
    return ToolResult.done(
        f"{amount:g} {src} ≈ {nice} {dst}（离线参考汇率，不是实时行情，"
        f"真要用钱别拿这个数）",
        audit_text=f"{amount:g}{src}->{dst}",
        amount=amount, src=src, dst=dst, result=out,
    )


# ── 番茄钟 ──────────────────────────────────────────────────────────────

#: 内存里的计时器：key → {"start": epoch, "minutes": n, "label": str}
_TIMERS: Dict[str, Dict[str, Any]] = {}


def _get_timer(ctx: ToolContext) -> Optional[Dict[str, Any]]:
    return _TIMERS.get(_key(ctx, "pomodoro"))


def _fmt_left(sec: float) -> str:
    sec = max(0, int(sec))
    m, s = divmod(sec, 60)
    return f"{m} 分 {s} 秒" if m else f"{s} 秒"


async def _pomodoro(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "status").strip().lower()
    k = _key(ctx, "pomodoro")
    now = time.time()

    if action in ("start", "restart"):
        try:
            minutes = int(args.get("minutes") or 25)
        except (TypeError, ValueError):
            return ToolResult.fail("分钟数得是整数。")
        minutes = max(1, min(180, minutes))
        label = str(args.get("label") or "").strip()
        _TIMERS[k] = {"start": now, "minutes": minutes, "label": label}
        tail = f"（{label}）" if label else ""
        return ToolResult.done(
            f"番茄钟起好了{tail}：{minutes} 分钟，到点我会提醒。",
            audit_text=f"start {minutes}m",
            minutes=minutes,
        )

    room = _TIMERS.get(k)
    if not room:
        return ToolResult.fail("现在没有在走的番茄钟。要开就说「开个番茄钟」。")

    total = room["minutes"] * 60
    left = room["start"] + total - now

    if action in ("stop", "cancel"):
        _TIMERS.pop(k, None)
        spent = max(0, total - left) / 60
        return ToolResult.done(
            f"停了。这次专注了大约 {spent:.0f} 分钟。",
            audit_text=f"stop after {spent:.0f}m",
        )

    if left <= 0:
        _TIMERS.pop(k, None)
        return ToolResult.done(
            f"时间到了！{room['minutes']} 分钟完成，起来动一动。",
            audit_text="done",
            finished=True,
        )

    done_pct = int((total - left) / total * 100)
    return ToolResult.done(
        f"还剩 {_fmt_left(left)}（已完成 {done_pct}%，共 {room['minutes']} 分钟）。",
        audit_text=f"left {int(left)}s",
        left=int(left), percent=done_pct,
    )


# ── 转盘 ────────────────────────────────────────────────────────────────

_DEFAULT_WHEEL = ("吃火锅", "吃烧烤", "点外卖", "下楼随便走走", "煮面", "算了不吃了")


async def _roulette(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = args.get("options") or args.get("items")
    opts: List[str] = []
    if isinstance(raw, str):
        opts = [p.strip() for p in raw.replace("，", ",").replace("、", ",").split(",") if p.strip()]
    elif isinstance(raw, (list, tuple)):
        opts = [str(p).strip() for p in raw if str(p).strip()]

    if not opts:
        opts = list(_DEFAULT_WHEEL)
    if len(opts) == 1:
        return ToolResult.fail("只有一个选项就没得转了，至少给两个。")
    if len(opts) > 20:
        opts = opts[:20]

    rnd = _rng(ctx, "roulette", daily=False)
    idx = rnd.randrange(len(opts))
    return ToolResult.done(
        f"转盘停在「{opts[idx]}」。（{len(opts)} 个选项：" + "、".join(opts) + "）",
        audit_text=f"roulette->{opts[idx]}",
        picked=opts[idx], index=idx, options=opts,
    )


# ── 注册 ────────────────────────────────────────────────────────────────


def _spec(name: str, description: str, parameters: Dict[str, Any], handler) -> ToolSpec:
    return ToolSpec(
        name=name,
        description=description,
        parameters=parameters,
        handler=handler,
        danger=DANGER_SAFE,
        group=GROUP_QQ,
    )


def register_into(reg) -> None:
    reg.register(_spec(
        "quote_line",
        "找一句有出处的名言/诗词原文。主人说「说句名言」「来句诗」「谁说过…」时用。"
        "回包带作者和篇目，转述时必须照抄作者与篇目，不许改署名、不许自己补写。",
        {
            "type": "object",
            "properties": {
                "author": {"type": "string", "description": "按作者筛（如 苏轼、泰戈尔）。不填就随机。"},
            },
        },
        _quote_line,
    ))

    reg.register(_spec(
        "convert_currency",
        "把一种货币换算成另一种。主人问「100 美元多少人民币」「这个多少钱」。"
        "结果是**离线参考汇率**，转述时要把「不是实时行情」这句一起说，不许省略。",
        {
            "type": "object",
            "properties": {
                "amount": {"type": "number", "description": "数额，默认 1"},
                "from": {"type": "string", "description": "源币种代码或中文名，如 USD、美元"},
                "to": {"type": "string", "description": "目标币种，如 CNY、人民币"},
            },
            "required": ["from", "to"],
        },
        _convert_currency,
    ))

    reg.register(_spec(
        "pomodoro",
        "番茄钟：开始一段专注、查这件正在做的事还剩多少时间、提前结束。"
        "主人说「我要专心半小时」「开个番茄钟」「我这个还剩多久」时用。"
        "问「现在几点」是 tell_time 的活，别抢。查状态不打扰他，直接报数字。",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["start", "status", "stop"],
                    "description": "start 开始 / status 查剩余 / stop 结束",
                },
                "minutes": {"type": "integer", "description": "专注多少分钟，默认 25"},
                "label": {"type": "string", "description": "这段在做什么（可选）"},
            },
            "required": ["action"],
        },
        _pomodoro,
    ))

    reg.register(_spec(
        "roulette",
        "转盘/抽签决定选哪个。主人说「吃什么好呢」「帮我选一个」「转个盘」时用。"
        "给了选项就用他的，没给就用吃喝的默认项。",
        {
            "type": "object",
            "properties": {
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "候选，比如 [\"火锅\",\"烧烤\"]。也可以直接传逗号分隔的一串。",
                },
            },
        },
        _roulette,
    ))
