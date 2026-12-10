# -*- coding: utf-8 -*-
"""她的"手里有活" —— 计算、换算、运势、塔罗、冷笑话、古诗（2026-12-10）

为什么要有这一层
----------------
复刻清单里的工具类与娱乐类（`calc` / `unit` / `morse` / `fortune` / `tarot`
/ `joke` / `poem` ……）看着像"玩具"，但它们解决的是同一个真问题：

**群聊里 90% 的插话机会，落在"有人问了个小问题"和"气氛需要个人接一句"上。**

一个只会聊天的机器人在这两种场合全靠模型现场编：算错了没人纠正、讲笑话
每次都是那三个、问运势就来回说"你会好运"。这些工具把"确实有答案的部分"
交给确定性代码，把"需要语气"的部分留给模型 —— 于是她算得对、讲得新、
每次抽的签真不一样。

设计口径
--------
1. **纯本地**。除了 `ping_host`（一个 TCP 连通性探测），这一批不联网。
   群聊里最高频的用法不该依赖网络，也不该为了一句"今天运势"多花一次
   外部调用。
2. **同一人同一天结果稳定**。运势 / 星座 / 抽签的随机种子取
   `(工具, 日期, 联系人, 角色)` 的哈希 —— 同一天问两遍答案一样，
   换一天才变。这是"运势"该有的行为，也是它不像随机数的原因。
3. **玩法类必须自曝是玩法**。塔罗/梅花/运势的返回文本里写明"随机结果，
   图个乐"，避免她把这些当事实接着推演（"你今年会发财所以建议辞职"）。
4. **不 eval**。`calc` 走 AST 白名单，指数限幅 —— 一个群友发来
   `9**9**9` 不该把整台机器卡死。
5. **`ping_host` 拒私网**。它存在的意义是"我这边连不连得上外面"，
   不是内网扫描器；私有/环回/链路本地地址一律拒，理由写在返回里。

开关沿用 `PURESIS_TOOLS`（这些工具归 `qq` 组，默认开）。
"""

from __future__ import annotations

import ast
import hashlib
import logging
import math
import random
import re
import socket
import string
from datetime import datetime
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

_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


# ── 共用小工具 ────────────────────────────────────────────────


def _rng(ctx: ToolContext, salt: str, *, daily: bool = True) -> random.Random:
    """按「工具 + 日期 + 联系人 + 角色」定种子。

    同一天同一个人问两遍得到同一个答案 —— 这不是偷懒，是**运势该有的样子**：
    早上抽到大吉，中午再问还是大吉；换一天才重开一局。
    """
    day = datetime.now().strftime("%Y-%m-%d") if daily else str(datetime.now().timestamp())
    key = "|".join((salt, day, str(ctx.contact_id or ""), str(ctx.persona_name or "")))
    seed = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:16], 16)
    return random.Random(seed)


def _stars(n: int) -> str:
    n = max(0, min(5, int(n)))
    return "★" * n + "☆" * (5 - n)


def _pick(rng: random.Random, seq) -> Any:
    return seq[rng.randrange(len(seq))]


# ── 1. 计算器 ────────────────────────────────────────────────

_CALC_BIN = {ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow}
_CALC_UNARY = {ast.UAdd, ast.USub}
_CALC_CONST = {
    "pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf,
    # 中文里常出现的写法，模型不一定转成 ASCII
    "兀": math.pi,
}
_MAX_POW = 128.0


def _calc_node(node: ast.AST, depth: int = 0) -> float:
    if depth > 24:
        raise ValueError("括号套太深了")
    if isinstance(node, ast.Expression):
        return _calc_node(node.body, depth + 1)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("只支持数字")
        return float(node.value)
    if isinstance(node, ast.Name):
        key = node.id.lower()
        if key in _CALC_CONST:
            return float(_CALC_CONST[key])
        raise ValueError(f"不认识的符号：{node.id}")
    if isinstance(node, ast.UnaryOp):
        if type(node.op) not in _CALC_UNARY:
            raise ValueError("不支持的一元运算")
        val = _calc_node(node.operand, depth + 1)
        return -val if isinstance(node.op, ast.USub) else val
    if isinstance(node, ast.BinOp):
        if type(node.op) not in _CALC_BIN:
            raise ValueError("只支持 + - * / // % **")
        left = _calc_node(node.left, depth + 1)
        right = _calc_node(node.right, depth + 1)
        if isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_POW or (abs(left) > 1e6 and abs(right) > 8):
                raise ValueError("这个数太大了，算不动")
            return left ** right
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ValueError("除数不能是 0")
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            if right == 0:
                raise ValueError("除数不能是 0")
            return float(left // right)
        if isinstance(node.op, ast.Mod):
            if right == 0:
                raise ValueError("取余的除数不能是 0")
            return left % right
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        raise ValueError("不支持的四则运算")
    raise ValueError("这段算式里有我不认识的东西")


def _fmt_number(value: float) -> str:
    if math.isinf(value) or math.isnan(value):
        return str(value)
    if abs(value - round(value)) < 1e-12 and abs(value) < 1e15:
        return str(int(round(value)))
    text = f"{value:.10g}"
    return text


async def _calc(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("expression") or "").strip()
    if not raw:
        return ToolResult.fail("算式是空的，给我个式子。")
    # 全角转半角 + 中文运算符，群里从别人消息里复制过来常见这个
    table = str.maketrans({
        "（": "(", "）": ")", "＋": "+", "－": "-", "×": "*", "÷": "/",
        "％": "%", "，": ",", "　": "",
    })
    expr = raw.translate(table)
    expr = re.sub(r"(?<=\d),(?=\d{3}\b)", "", expr)  # 1,000 → 1000
    try:
        tree = ast.parse(expr, mode="eval")
        value = _calc_node(tree)
    except SyntaxError:
        return ToolResult.fail(f"「{raw}」不是能算的式子（只支持数字和 + - * / // % ** 和括号）。")
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        return ToolResult.fail(f"算不了：{exc}")
    return ToolResult.done(f"{raw} = {_fmt_number(value)}", f"calc {raw}")


# ── 2. 单位换算 ──────────────────────────────────────────────

_UNIT_GROUPS: Dict[str, Dict[str, float]] = {
    "长度": {
        "mm": 0.001, "毫米": 0.001, "cm": 0.01, "厘米": 0.01,
        "m": 1.0, "米": 1.0, "km": 1000.0, "千米": 1000.0, "公里": 1000.0,
        "inch": 0.0254, "英寸": 0.0254, "ft": 0.3048, "英尺": 0.3048,
        "mile": 1609.344, "英里": 1609.344,
        "里": 500.0, "尺": 1 / 3, "寸": 1 / 30,
    },
    "质量": {
        "mg": 1e-6, "毫克": 1e-6, "g": 0.001, "克": 0.001,
        "kg": 1.0, "千克": 1.0, "公斤": 1.0,
        "t": 1000.0, "吨": 1000.0, "斤": 0.5, "两": 0.05,
        "lb": 0.45359237, "磅": 0.45359237, "oz": 0.028349523125, "盎司": 0.028349523125,
    },
    "面积": {
        "m2": 1.0, "平方米": 1.0, "cm2": 1e-4, "km2": 1e6,
        "公顷": 10000.0, "亩": 2000 / 3, "ft2": 0.09290304, "平方英尺": 0.09290304,
    },
    "体积": {
        "ml": 0.001, "毫升": 0.001, "l": 1.0, "升": 1.0, "m3": 1000.0,
        "立方米": 1000.0, "杯": 0.24, "汤匙": 0.015,
    },
    "速度": {
        "m/s": 1.0, "米每秒": 1.0, "km/h": 1 / 3.6, "公里每小时": 1 / 3.6,
        "mph": 0.44704, "节": 0.514444, "马赫": 340.3,
    },
    "数据": {
        "B": 1.0, "字节": 1.0, "KB": 1024.0, "MB": 1024.0 ** 2,
        "GB": 1024.0 ** 3, "TB": 1024.0 ** 4, "bit": 0.125, "位": 0.125,
    },
    "时间": {
        "ms": 0.001, "毫秒": 0.001, "s": 1.0, "秒": 1.0, "min": 60.0, "分钟": 60.0,
        "h": 3600.0, "小时": 3600.0, "day": 86400.0, "天": 86400.0,
        "week": 604800.0, "周": 604800.0,
    },
}

_TEMP_UNITS = ("c", "f", "k", "摄氏", "华氏", "开尔文", "℃", "℉")


def _temp_to_c(value: float, unit: str) -> float:
    u = unit.strip().lower()
    if u in ("f", "华氏", "℉"):
        return (value - 32.0) * 5.0 / 9.0
    if u in ("k", "开尔文"):
        return value - 273.15
    return value


def _c_to_temp(value: float, unit: str) -> float:
    u = unit.strip().lower()
    if u in ("f", "华氏", "℉"):
        return value * 9.0 / 5.0 + 32.0
    if u in ("k", "开尔文"):
        return value + 273.15
    return value


async def _unit_convert(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        value = float(args.get("value"))
    except (TypeError, ValueError):
        return ToolResult.fail("要换算的数值不是数字。")
    src = str(args.get("from_unit") or "").strip()
    dst = str(args.get("to_unit") or "").strip()
    if not src or not dst:
        return ToolResult.fail("需要给出 from_unit 和 to_unit，例如 公里 / 英里。")

    if src.lower() in _TEMP_UNITS or dst.lower() in _TEMP_UNITS:
        celsius = _temp_to_c(value, src)
        out = _c_to_temp(celsius, dst)
        return ToolResult.done(f"{_fmt_number(value)} {src} = {_fmt_number(out)} {dst}",
                               f"unit {src}->{dst}")

    for kind, table in _UNIT_GROUPS.items():
        if src in table and dst in table:
            out = value * table[src] / table[dst]
            return ToolResult.done(f"{_fmt_number(value)} {src} = {_fmt_number(out)} {dst}",
                                   f"unit {src}->{dst}")
    # 归一化再试一次（大小写 / 简繁差异）
    low = {k.lower(): v for k, v in _UNIT_GROUPS.get("长度", {}).items()}
    if src.lower() in low and dst.lower() in low:
        out = value * low[src.lower()] / low[dst.lower()]
        return ToolResult.done(f"{_fmt_number(value)} {src} = {_fmt_number(out)} {dst}",
                               f"unit {src}->{dst}")
    return ToolResult.fail(
        f"「{src}」和「{dst}」不在同一个可换算的量纲里（或者我没收录这两个单位）。"
        "支持：长度、质量、面积、体积、速度、数据、时间、温度。")


# ── 3. 进制换算 ──────────────────────────────────────────────


async def _base_convert(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("value") or "").strip().replace(" ", "")
    if not raw:
        return ToolResult.fail("要转换的数字是空的。")
    try:
        base = int(args.get("from_base") or 10)
    except (TypeError, ValueError):
        return ToolResult.fail("from_base 要给 2 / 8 / 10 / 16。")
    if base not in (2, 8, 10, 16):
        return ToolResult.fail("只支持 2 / 8 / 10 / 16 进制。")
    try:
        number = int(raw, base)
    except ValueError:
        return ToolResult.fail(f"「{raw}」不是合法的 {base} 进制数。")
    sign = "-" if number < 0 else ""
    n = abs(number)
    return ToolResult.done(
        f"{sign}{raw}（{base} 进制）\n"
        f"· 二进制 {sign}{bin(n)[2:]}\n"
        f"· 八进制 {sign}{oct(n)[2:]}\n"
        f"· 十进制 {sign}{n}\n"
        f"· 十六进制 {sign}{hex(n)[2:].upper()}",
        f"base {base}->all",
    )


# ── 4. 摩斯电码 ──────────────────────────────────────────────

_MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "!": "-.-.--",
    "/": "-..-.", "-": "-....-", "'": ".----.", "@": ".--.-.",
}
_MORSE_REV = {v: k for k, v in _MORSE.items()}


async def _morse_code(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    text = str(args.get("text") or "").strip()
    mode = str(args.get("mode") or "encode").strip().lower()
    if not text:
        return ToolResult.fail("要转换的内容是空的。")
    if mode in ("decode", "解", "解码"):
        parts = re.split(r"\s*/\s*|\s{2,}", text)
        out: List[str] = []
        for part in parts:
            if not part.strip():
                out.append(" ")
                continue
            letters = []
            for code in part.split():
                if code not in _MORSE_REV:
                    return ToolResult.fail(f"「{code}」不是合法的摩斯码。")
                letters.append(_MORSE_REV[code])
            out.append("".join(letters))
        return ToolResult.done("解出来是：" + "".join(out), "morse decode")
    # 编码：只支持拉丁字母、数字、少量标点
    unsupported = sorted({ch for ch in text.upper() if ch not in _MORSE and ch != " "})
    if unsupported:
        return ToolResult.fail(
            "摩斯电码只有英文字母、数字和少量标点；"
            f"这些字符编不了：{' '.join(unsupported)}（中文要先转拼音）")
    encoded = " ".join(_MORSE[ch] for ch in text.upper() if ch in _MORSE)
    return ToolResult.done(encoded, "morse encode")


# ── 5. 密码生成 ──────────────────────────────────────────────

_PW_SYMBOLS = "!@#$%^&*()-_=+[]{};:,.?"


async def _gen_password(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        length = int(args.get("length") or 16)
    except (TypeError, ValueError):
        return ToolResult.fail("length 要给个整数。")
    length = max(6, min(128, length))
    pool = string.ascii_letters + string.digits
    if bool(args.get("symbols", True)):
        pool += _PW_SYMBOLS
    avoid = str(args.get("avoid_chars") or "")
    pool = "".join(ch for ch in pool if ch not in avoid)
    if len(pool) < 4:
        return ToolResult.fail("可用字符太少了，别把字母数字都排除掉。")
    rng = random.SystemRandom()
    # 先给每一类各留一个位子，再补齐 —— 纯随机的 16 位里常常一个符号都不出，
    # 那种密码过不了大多数"必须含符号"的校验，用户还得自己改。
    buckets = [string.ascii_lowercase, string.ascii_uppercase, string.digits]
    if bool(args.get("symbols", True)):
        buckets.append(_PW_SYMBOLS)
    picked: List[str] = []
    for bucket in buckets:
        pool_i = [ch for ch in bucket if ch not in avoid]
        if pool_i:
            picked.append(rng.choice(pool_i))
    while len(picked) < length:
        picked.append(rng.choice(pool))
    rng.shuffle(picked)
    pwd = "".join(picked[:length])
    return ToolResult.done(f"生成好了（{length} 位，用了系统随机源）：\n{pwd}",
                           f"passgen len={length}")


# ── 6. 网络缩写 ──────────────────────────────────────────────


async def _lookup_abbr(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("term") or "").strip()
    if not raw:
        return ToolResult.fail("要查哪个缩写？")
    key = raw.lower().strip("。.,，!！?？")
    if key in C.ABBR:
        return ToolResult.done(f"{key} = {C.ABBR[key]}", f"abbr {key}")
    hits = [f"{k} = {v}" for k, v in C.ABBR.items() if key in k or key in v]
    if hits:
        return ToolResult.done("没找到完全一致的，相近的有：\n" + "\n".join(hits[:6]),
                               f"abbr~{key} n={len(hits)}")
    return ToolResult.fail(f"「{raw}」不在我的缩写表里。表里只有常见的几十个，"
                           "太新的梗我确实不知道 —— 别硬猜，问发这句话的人。")


# ── 7. 报时 ──────────────────────────────────────────────────


async def _tell_time(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    now = datetime.now()
    weekday = _WEEKDAYS[now.weekday()]
    hour = now.hour
    if hour < 6:
        seg = "凌晨"
    elif hour < 9:
        seg = "早上"
    elif hour < 12:
        seg = "上午"
    elif hour < 14:
        seg = "中午"
    elif hour < 18:
        seg = "下午"
    elif hour < 23:
        seg = "晚上"
    else:
        seg = "深夜"
    day_of_year = now.timetuple().tm_yday
    return ToolResult.done(
        f"现在是 {now.strftime('%Y-%m-%d %H:%M:%S')}（{weekday}，{seg}）。"
        f"今年第 {day_of_year} 天。",
        "clock",
    )


# ── 8. 抛硬币 / 骰子 ────────────────────────────────────────


async def _flip_coin(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        times = int(args.get("times") or 1)
    except (TypeError, ValueError):
        times = 1
    times = max(1, min(20, times))
    rng = random.SystemRandom()
    faces = ["正面", "反面"]
    results = [rng.choice(faces) for _ in range(times)]
    heads = results.count("正面")
    if times == 1:
        return ToolResult.done(f"抛出来是{results[0]}。", "coin")
    return ToolResult.done(
        f"抛了 {times} 次：{'、'.join(results)}\n正面 {heads} 次，反面 {times - heads} 次。",
        f"coin x{times}",
    )


async def _roll_dice(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    spec = str(args.get("dice") or "1d6").strip().lower()
    m = re.fullmatch(r"(\d{1,2})?d(\d{1,3})([+-]\d{1,3})?", spec.replace(" ", ""))
    if not m:
        return ToolResult.fail("骰子要写成 NdM，例如 1d6、2d20、3d8+2。点数只看工具返回，别自己编。")
    count = int(m.group(1) or 1)
    sides = int(m.group(2))
    bonus = int(m.group(3) or 0)
    if not 2 <= sides <= 1000:
        return ToolResult.fail("骰子面数要在 2 到 1000 之间。")
    if not 1 <= count <= 20:
        return ToolResult.fail("一次最多掷 20 个骰子。")
    rng = random.SystemRandom()
    rolls = [rng.randint(1, sides) for _ in range(count)]
    total = sum(rolls) + bonus
    detail = " + ".join(str(r) for r in rolls)
    if bonus:
        detail += f" {'+' if bonus > 0 else '-'} {abs(bonus)}"
    return ToolResult.done(f"{spec}：{detail} = {total}", f"dice {spec}")


# ── 9. 颜色卡 ────────────────────────────────────────────────

_COLOR_HINTS: Tuple[Tuple[str, Tuple[int, int, int]], ...] = (
    ("红", (220, 40, 40)), ("橙", (240, 140, 40)), ("黄", (240, 210, 60)),
    ("绿", (60, 170, 90)), ("青", (60, 190, 200)), ("蓝", (60, 110, 220)),
    ("紫", (140, 80, 190)), ("粉", (240, 140, 180)), ("棕", (140, 95, 60)),
    ("灰", (130, 130, 130)), ("白", (245, 245, 245)), ("黑", (25, 25, 25)),
)


def _hex_to_rgb(text: str) -> Optional[Tuple[int, int, int]]:
    raw = text.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if not re.fullmatch(r"[0-9a-fA-F]{6}", raw):
        return None
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _rgb_to_hsl(r: int, g: int, b: int) -> Tuple[int, int, int]:
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    light = (mx + mn) / 2
    if mx == mn:
        return 0, 0, int(round(light * 100))
    delta = mx - mn
    sat = delta / (2 - mx - mn) if light > 0.5 else delta / (mx + mn)
    if mx == rf:
        hue = ((gf - bf) / delta) % 6
    elif mx == gf:
        hue = (bf - rf) / delta + 2
    else:
        hue = (rf - gf) / delta + 4
    return int(round(hue * 60)) % 360, int(round(sat * 100)), int(round(light * 100))


async def _color_card(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("color") or "").strip()
    if not raw:
        return ToolResult.fail("给个色值，例如 #3A7BD5 或 58,123,213。")
    rgb: Optional[Tuple[int, int, int]] = None
    if re.fullmatch(r"[\d,\s]+", raw):
        parts = [p for p in re.split(r"[\s,]+", raw) if p]
        if len(parts) == 3:
            try:
                rgb = tuple(max(0, min(255, int(p))) for p in parts)  # type: ignore[assignment]
            except ValueError:
                rgb = None
    if rgb is None:
        rgb = _hex_to_rgb(raw)
    if rgb is None:
        return ToolResult.fail("看不懂这个色值。支持 #RRGGBB / #RGB / R,G,B。")
    r, g, b = rgb
    hue, sat, light = _rgb_to_hsl(r, g, b)
    # 找最近的色名（只做粗略提示，不冒称自己是取色器）
    nearest = min(_COLOR_HINTS,
                  key=lambda item: (item[1][0] - r) ** 2 + (item[1][1] - g) ** 2 + (item[1][2] - b) ** 2)
    tone = "浅" if light > 70 else ("深" if light < 30 else "")
    return ToolResult.done(
        f"#{r:02X}{g:02X}{b:02X}\n"
        f"· RGB {r}, {g}, {b}\n"
        f"· HSL {hue}°, {sat}%, {light}%\n"
        f"· 大致是{tone}{nearest[0]}色\n"
        f"· QQ 富文本里可用 &color#{r:02X}{g:02X}{b:02X}&",
        "color",
    )


# ── 10. 连通性探测（只对外网） ──────────────────────────────

_PRIVATE_HOST_RE = re.compile(
    r"^(localhost|127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|169\.254\.|0\.|::1$|fe80:|fc|fd)",
    re.IGNORECASE,
)


def _private_host_reason(host: str) -> str:
    if _PRIVATE_HOST_RE.match(host):
        return "这是内网/本机地址，不在这个工具的用途里（它只测对外连通性）。"
    return ""


async def _ping_host(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    host = str(args.get("host") or "").strip()
    if not host:
        return ToolResult.fail("要测哪个地址？")
    host = re.sub(r"^https?://", "", host).split("/")[0]
    try:
        port = int(args.get("port") or 443)
    except (TypeError, ValueError):
        return ToolResult.fail("端口要是数字。")
    if not 1 <= port <= 65535:
        return ToolResult.fail("端口要在 1 到 65535 之间。")
    reason = _private_host_reason(host)
    if reason:
        return ToolResult.fail(reason)
    if len(host) > 253 or not re.fullmatch(r"[A-Za-z0-9.\-:]+", host):
        return ToolResult.fail("地址里有不认识的字符。")
    import asyncio

    started = datetime.now()
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=6.0)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
    except asyncio.TimeoutError:
        return ToolResult.fail(f"连 {host}:{port} 超时了（6 秒没连上）。")
    except socket.gaierror:
        return ToolResult.fail(f"解析不了这个域名：{host}")
    except OSError as exc:
        return ToolResult.fail(f"连不上 {host}:{port} —— {exc}")
    cost = int((datetime.now() - started).total_seconds() * 1000)
    return ToolResult.done(f"{host}:{port} 通，握手耗时约 {cost} ms。", f"ping {host}:{port}")


# ── 11. 今日运势 ────────────────────────────────────────────

_FORTUNE_DIMS = ("综合", "事业", "学业", "心情", "财运")
_FORTUNE_ADVICE = (
    "适合把拖了三天的那件事开了个头，不用做完。",
    "别在今天做重大决定，你现在的信息还不够。",
    "有人会主动找你，别急着回，想清楚再说。",
    "今天适合收拾东西 —— 桌面、聊天记录、脑子，都算。",
    "少说话，多听。你今天听出来的东西比说出去的值钱。",
    "该花的钱就花，但别在情绪上头的时候花。",
    "有件事你一直觉得是自己的问题，今天该换个角度看了。",
    "把想说的话说清楚，比说得漂亮重要。",
    "今天的运气在细节里：多看一眼，少赶一步。",
    "有人会误解你。别急着解释，过两天他自己会明白。",
    "适合联系一个很久没联系的人，但别带目的。",
    "今天不用证明什么，休息也算正经事。",
)
_LUCKY_COLOR = ("深蓝", "雾灰", "米白", "墨绿", "酒红", "浅金", "橘", "淡紫")


async def _draw_fortune(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = _rng(ctx, "fortune")
    who = str(args.get("who") or "").strip() or "你"
    lines = [f"{who}今天的运气（{datetime.now().strftime('%m-%d')}）："]
    for dim in _FORTUNE_DIMS:
        lines.append(f"· {dim} {_stars(rng.randint(2, 5))}")
    lines.append(f"· 幸运色 {_pick(rng, _LUCKY_COLOR)}，幸运数字 {rng.randint(0, 9)}")
    lines.append(f"· 一句提醒：{_pick(rng, _FORTUNE_ADVICE)}")
    lines.append("（随机生成的，图个乐，别拿它当决策依据。）")
    return ToolResult.done("\n".join(lines), "fortune")


# ── 12. 抽签 / 浅草寺 ───────────────────────────────────────


async def _draw_lots(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = _rng(ctx, "lots")
    level, text = _pick(rng, C.LOTS)
    question = str(args.get("question") or "").strip()
    head = f"问：{question}\n" if question else ""
    return ToolResult.done(f"{head}抽到 **{level}**\n{text}\n（随机签，图个乐。）", f"lots {level}")


async def _omikuji(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = _rng(ctx, "omikuji")
    level, text = _pick(rng, C.OMIKUJI)
    return ToolResult.done(
        f"第 {rng.randint(1, 100)} 签 · {level}\n{text}\n"
        "（赛博浅草寺，抽完就把签系在树上吧 —— 明天再抽会换。）",
        f"omikuji {level}",
    )


# ── 13. 塔罗 ────────────────────────────────────────────────


async def _draw_tarot(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    try:
        count = int(args.get("count") or 1)
    except (TypeError, ValueError):
        count = 1
    count = max(1, min(3, count))
    rng = random.SystemRandom()
    picks = rng.sample(C.TAROT, count)
    question = str(args.get("question") or "").strip()
    lines = []
    if question:
        lines.append(f"问：{question}")
    labels = ("过去", "现在", "未来") if count == 3 else tuple(f"第{i+1}张" for i in range(count))
    for label, (name, upright, reversed_) in zip(labels, picks):
        flipped = rng.random() < 0.5
        meaning = reversed_ if flipped else upright
        lines.append(f"{label} · {name}（{'逆位' if flipped else '正位'}）\n  {meaning}")
    lines.append("（塔罗给的是看问题的角度，不是预言。）")
    return ToolResult.done("\n".join(lines), f"tarot x{count}")


# ── 14. 星座 ────────────────────────────────────────────────


def _zodiac_of(month: int, day: int) -> str:
    for name, sm, sd, em, ed in C.ZODIAC:
        if sm == em == month and sd <= day <= ed:
            return name
        if sm < em:
            if (month == sm and day >= sd) or (month == em and day <= ed):
                return name
        else:  # 跨年（摩羯）
            if (month == sm and day >= sd) or (month == em and day <= ed):
                return name
    return "摩羯座"


async def _zodiac_sign(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("birthday") or "").strip()
    m = re.search(r"(\d{1,2})\s*[月\-/\.]\s*(\d{1,2})", raw)
    if not m:
        return ToolResult.fail("生日给成「3月21日」或「03-21」这种。")
    month, day = int(m.group(1)), int(m.group(2))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ToolResult.fail("这个日期不存在。")
    sign = _zodiac_of(month, day)
    trait = C.ZODIAC_TRAIT.get(sign, "")
    rng = _rng(ctx, f"zodiac:{sign}")
    return ToolResult.done(
        f"{month} 月 {day} 日是{sign}。\n{trait}\n"
        f"今日 {_stars(rng.randint(2, 5))}\n（星座按公历算，运势是随机生成的。）",
        f"zodiac {sign}",
    )


# ── 15. 梅花易数 ────────────────────────────────────────────

_HEXAGRAM_READ = (
    "此事可成，但成在别人手上，你只负责把该做的做完。",
    "先难后易。开头会卡，卡过之后顺得很。",
    "宜静不宜动。现在动只会把水搅浑。",
    "有反复。你以为定了的事，还会再翻一次。",
    "事在人为。卦象只说你有力气，没说你会用。",
    "所求之物在近处，不必远求。",
    "会有人来问你意见，顺便带来你要的消息。",
    "此卦主变。变的方向由你当下这一念决定。",
)


async def _meihua_yishu(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    now = datetime.now()
    # 传统时间起卦：年+月+日 为上卦，加时 为下卦，总数取动爻
    upper_num = now.year % 100 + now.month + now.day
    lower_num = upper_num + now.hour
    upper = C.TRIGRAMS[upper_num % 8]
    lower = C.TRIGRAMS[lower_num % 8]
    move = lower_num % 6 + 1
    rng = _rng(ctx, "meihua", daily=False)
    question = str(args.get("question") or "").strip()
    head = f"所问：{question}\n" if question else ""
    return ToolResult.done(
        f"{head}起卦时间 {now.strftime('%Y-%m-%d %H:%M')}\n"
        f"· 上卦 {upper[0]}（{upper[1]}）\n"
        f"· 下卦 {lower[0]}（{lower[1]}）\n"
        f"· 动爻 第 {move} 爻\n"
        f"· {_pick(rng, _HEXAGRAM_READ)}\n"
        "（梅花易数是玩法，不是预测。真要拿主意，还是看你自己怎么想。）",
        "meihua",
    )


# ── 16. 一言 / 冷笑话 / 毒鸡汤 / 急转弯 / 古诗 ──────────────


async def _hitokoto(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = random.SystemRandom()
    return ToolResult.done(_pick(rng, C.HITOKOTO), "hitokoto")


async def _cold_joke(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = random.SystemRandom()
    return ToolResult.done(_pick(rng, C.JOKES), "joke")


async def _poison_soup(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = random.SystemRandom()
    return ToolResult.done(_pick(rng, C.POISON_SOUP), "poison_soup")


async def _brain_teaser(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    rng = random.SystemRandom()
    question, answer = _pick(rng, C.TEASERS)
    show = bool(args.get("show_answer"))
    if show:
        return ToolResult.done(f"{question}\n答案：{answer}", "riddle")
    return ToolResult.done(f"{question}\n（想知道答案就再问一次，说「揭晓」。）", "riddle")


async def _recite_poem(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    keyword = str(args.get("keyword") or "").strip()
    rng = random.SystemRandom()
    if keyword:
        hits = [p for p in C.POEMS
                if keyword in p[0] or keyword in p[1] or keyword in p[2]]
        if not hits:
            return ToolResult.fail(f"我背的诗里没有和「{keyword}」相关的。")
        title, author, body = _pick(rng, hits)
    else:
        title, author, body = _pick(rng, C.POEMS)
    return ToolResult.done(f"《{title}》—{author}\n{body}", f"poem {title}")


# ── 17. 抽群友卡 ────────────────────────────────────────────

_CARD_RARITY = (
    ("N", 60, "路人"),
    ("R", 27, "有点眼熟"),
    ("SR", 10, "群里的熟面孔"),
    ("SSR", 3, "本群之光"),
)


def _roll_rarity(rng: random.Random) -> Tuple[str, str]:
    total = sum(w for _, w, _ in _CARD_RARITY)
    roll = rng.uniform(0, total)
    upto = 0.0
    for name, weight, desc in _CARD_RARITY:
        upto += weight
        if roll <= upto:
            return name, desc
    return _CARD_RARITY[-1][0], _CARD_RARITY[-1][2]


async def _gacha_member(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    if not ctx.is_group and not str(ctx.contact_id or "").startswith("qq:group:"):
        return ToolResult.fail("抽群友卡只能在群里抽 —— 私聊里抽谁？")
    bridge = getattr(ctx, "bridge", None)
    if bridge is None:
        return ToolResult.fail("现在没接上 QQ，拿不到群成员名单。")
    group_id = str(args.get("group_id") or "")
    if not group_id:
        # 从会话标识里取：qq:group:<gid>[:<uid>]
        parts = str(ctx.contact_id or "").split(":")
        if len(parts) >= 3 and parts[1] == "group":
            group_id = parts[2]
    if not group_id:
        return ToolResult.fail("不知道是哪个群，给个 group_id。")
    try:
        members = await bridge.call_action("get_group_member_list",
                                           {"group_id": int(group_id)})
    except Exception as exc:  # noqa: BLE001
        logger.info("取群成员失败: %s", exc)
        return ToolResult.fail("拿不到群成员名单（网关没响应或者没权限）。")
    if not isinstance(members, list) or not members:
        return ToolResult.fail("群成员名单是空的。")
    rng = random.SystemRandom()
    person = rng.choice(members)
    name = str(person.get("card") or person.get("nickname") or person.get("user_id") or "某位群友")
    rarity, desc = _roll_rarity(rng)
    return ToolResult.done(
        f"抽到一张 {rarity} 卡：{name}\n{desc}",
        f"gacha {rarity}",
    )


# ── 注册 ────────────────────────────────────────────────────


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="calc",
        description="需要算数的时候用。加减乘除、括号、乘方、取余都行，别自己心算 —— 算错了没人会当场纠正你，但会记住。",
        parameters={
            "type": "object",
            "properties": {
                "expression": {"type": "string",
                               "description": "算式，例如 (128*3+17)/5 或 2**10"},
            },
            "required": ["expression"],
        },
        handler=_calc, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="unit_convert",
        description="换算单位时用：公里和英里、斤和公斤、摄氏和华氏、GB 和 MB 这类。别凭印象报数。",
        parameters={
            "type": "object",
            "properties": {
                "value": {"type": "number", "description": "数值"},
                "from_unit": {"type": "string", "description": "原单位，例如 公里 / kg / 摄氏 / GB"},
                "to_unit": {"type": "string", "description": "目标单位，例如 英里 / 斤 / 华氏 / MB"},
            },
            "required": ["value", "from_unit", "to_unit"],
        },
        handler=_unit_convert, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="base_convert",
        description="二进制/八进制/十进制/十六进制互转时用，比如有人问某个十六进制色值或内存地址。",
        parameters={
            "type": "object",
            "properties": {
                "value": {"type": "string", "description": "要转换的数字"},
                "from_base": {"type": "integer", "enum": [2, 8, 10, 16],
                              "description": "它现在是几进制，默认 10"},
            },
            "required": ["value"],
        },
        handler=_base_convert, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="morse_code",
        description="有人要摩斯电码、或者发来一串点和横让你翻译时用。只支持英文字母数字和少量标点。",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要编码的文字，或要解码的摩斯串"},
                "mode": {"type": "string", "enum": ["encode", "decode"],
                         "description": "encode 编码 / decode 解码，默认 encode"},
            },
            "required": ["text"],
        },
        handler=_morse_code, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="gen_password",
        description="有人要随机密码、或者需要给临时凭证时用。不要在群里念出主人真实在用的密码。",
        parameters={
            "type": "object",
            "properties": {
                "length": {"type": "integer", "description": "长度，默认 16，最多 128"},
                "symbols": {"type": "boolean", "description": "是否包含符号，默认 true"},
                "avoid_chars": {"type": "string", "description": "要排除的字符，比如容易看错的 0O1l"},
            },
            "required": [],
        },
        handler=_gen_password, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="lookup_abbr",
        description="群里出现 yyds / xswl / srds 这类缩写看不懂时用。查不到就直说不知道，别硬猜意思。",
        parameters={
            "type": "object",
            "properties": {"term": {"type": "string", "description": "要查的缩写"}},
            "required": ["term"],
        },
        handler=_lookup_abbr, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="tell_time",
        description="需要知道现在几点、今天星期几、或者要算「还有多久」的时候用。别靠感觉猜时间。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_tell_time, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="flip_coin",
        description="需要随机二选一、或者有人在群里让你「抛个硬币」时用。结果只看工具返回的正反，别自己编。",
        parameters={
            "type": "object",
            "properties": {"times": {"type": "integer",
                                     "description": "抛几次，默认 1，最多 20"}},
            "required": [],
        },
        handler=_flip_coin, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="roll_dice",
        description="要掷骰子的时候用，也用于随机决定一件事。写成 NdM，例如 1d6、2d20、3d8+2。点数只看工具返回，别自己编。",
        parameters={
            "type": "object",
            "properties": {"dice": {"type": "string", "description": "骰子表达式，默认 1d6"}},
            "required": [],
        },
        handler=_roll_dice, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="color_card",
        description="有人问某个色值、或者要给设计配色时用。支持 #RRGGBB / #RGB / R,G,B 互转，并给出 QQ 用的颜色标记。",
        parameters={
            "type": "object",
            "properties": {"color": {"type": "string", "description": "色值，例如 #3A7BD5 或 58,123,213"}},
            "required": ["color"],
        },
        handler=_color_card, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="ping_host",
        description="想知道某个外部网址/服务通不通时用（只做一次 TCP 连接测试）。只测公网地址，不测内网和本机。",
        parameters={
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "域名或 IP，例如 api.deepseek.com"},
                "port": {"type": "integer", "description": "端口，默认 443"},
            },
            "required": ["host"],
        },
        handler=_ping_host, danger=DANGER_SAFE, group=GROUP_QQ, timeout=10.0,
    ))
    reg.register(ToolSpec(
        name="draw_fortune",
        description="有人问「我今天运势怎么样」、或者需要给今天开个话头时用。同一天问同一个人答案不会变。",
        parameters={
            "type": "object",
            "properties": {"who": {"type": "string",
                                   "description": "给谁算，默认「你」"}},
            "required": [],
        },
        handler=_draw_fortune, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="draw_lots",
        description="有人求签、问「这事能不能成」时用。给的是签文角度，不是判断。签文只看工具返回，别自己编。",
        parameters={
            "type": "object",
            "properties": {"question": {"type": "string", "description": "要求的事（可选）"}},
            "required": [],
        },
        handler=_draw_lots, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="omikuji",
        description="群里有人玩「赛博浅草寺」、或者想要个日式抽签的仪式感时用。运势只看工具返回，别自己编。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_omikuji, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="draw_tarot",
        description="有人问感情、选择、方向，想要塔罗时用。抽 1 到 3 张，3 张按过去/现在/未来解。牌面只看工具返回，别自己编。",
        parameters={
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "想问的事（可选）"},
                "count": {"type": "integer", "description": "抽几张，1 到 3，默认 1"},
            },
            "required": [],
        },
        handler=_draw_tarot, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="zodiac_sign",
        description="需要知道某人是哪个星座、或者有人问星座时用。给出星座和当天运势。",
        parameters={
            "type": "object",
            "properties": {"birthday": {"type": "string",
                                        "description": "生日，例如 3月21日 或 03-21"}},
            "required": ["birthday"],
        },
        handler=_zodiac_sign, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="meihua_yishu",
        description="有人要梅花易数、问事情走向时用。按当前时间起卦，给出上下卦与动爻。",
        parameters={
            "type": "object",
            "properties": {"question": {"type": "string", "description": "所问之事（可选）"}},
            "required": [],
        },
        handler=_meihua_yishu, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="hitokoto",
        description="气氛需要一句短句收尾、或者有人要「来一句」时用。别连着用，一句话说多了就成口头禅。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_hitokoto, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="cold_joke",
        description="群里气氛松、或者有人要听笑话时用。每次给的不一样，别自己现编（现编的一般不好笑）。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_cold_joke, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="poison_soup",
        description="需要一句又扎又暖的吐槽、或者有人在卖惨/自嘲时用。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_poison_soup, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="brain_teaser",
        description="有人要脑筋急转弯、或者群里需要个小游戏时用。默认不给答案，对方说「揭晓」再给。",
        parameters={
            "type": "object",
            "properties": {"show_answer": {"type": "boolean",
                                           "description": "是否直接给答案，默认 false"}},
            "required": [],
        },
        handler=_brain_teaser, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="recite_poem",
        description="要背诗、用一句诗接话、或者有人问某首诗时用。可以按关键词找（题目、作者、诗句都行）。",
        parameters={
            "type": "object",
            "properties": {"keyword": {"type": "string",
                                       "description": "关键词，例如 月 / 李白 / 送别（可不填）"}},
            "required": [],
        },
        handler=_recite_poem, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="gacha_member",
        description="群里要抽人、抽幸运群友、做点名时用。需要 QQ 在线并拿到群成员名单。",
        parameters={
            "type": "object",
            "properties": {"group_id": {"type": "string",
                                        "description": "群号；群里对话时可不填"}},
            "required": [],
        },
        handler=_gacha_member, danger=DANGER_SAFE, group=GROUP_QQ, timeout=20.0,
    ))
