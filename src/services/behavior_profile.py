"""行为档案 —— 把"她现在什么状态"换算成"这一轮该怎么调 API"。

为什么需要
----------
`MOOD_MODIFIERS` 早就算出了 `reply_length` / `warmth` / `proactive` / `snark`，
`PersonalityCore.get_behavior_modifiers()` 也算出了六维驱力到行为的映射，
`MoodEngine.get_combined_modifiers()` 甚至已经按 60/40 合并好了。

但那条链的终点只有一个：`describe_for_prompt()` —— 变成 prompt 里一句
"可能会多说几句"。于是她"心情差"和"心情好"的**实际区别**，只剩模型愿不愿意
听那句话。参数上完全一样：同样的 `max_tokens`，同样快慢。

本模块补的是最后这一段：修饰器 -> 真正传给 API 的数值。

三个换算（都可单测的纯函数）
    max_tokens        `reply_length` × 身体状态 vitality，夹在 0.35..1.30
    first_token_delay 越累越慢，封顶 1.2 秒（再多用户会以为卡了）
    proactive_bias    心情的主动倾向 + 社交/新鲜感的缺口

一个刻意的取向
--------------
`max_tokens` 只压**上限**，不压**期望长度**。压期望会让模型被逼着说到一半
截断；压上限则是"她自己不想说了"，句子仍然是完整的。所以下界留了 256，
足够说完一句完整的话。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional

from ..models.emotion_state import clamp

__all__ = [
    "BehaviorProfile",
    "build_profile",
    "profile_for",
    "register_provider",
    "unregister_provider",
    "clear_providers",
]

# ── 换算常量。改这里等于改她的手感，测试钉着上下界与单调性 ──

# 体力系数在中性状态下的取值必须**恰好等于 1.0** —— 否则"没有任何情绪信息"
# 时会算出比基准更长/更短的结果，退化行为就不再是"和以前一样"。
# VITALITY_BASE + 0.50 × 0.80(能量设定点) - 0.40 × 0.10(疲劳设定点) = 1.0
VITALITY_BASE = 0.64
VITALITY_ENERGY_WEIGHT = 0.50
VITALITY_FATIGUE_WEIGHT = 0.40
VITALITY_RANGE = (0.35, 1.15)

LENGTH_RANGE = (0.35, 1.30)
LENGTH_MIN_TOKENS = 256

DELAY_BASE = 0.15
DELAY_ENERGY_WEIGHT = 0.50
DELAY_FATIGUE_WEIGHT = 0.70
DELAY_RANGE = (0.05, 1.20)

PROACTIVE_GAP_BASE_SEC = 1800

# 分档只用于 prompt 文案与调试面板显示
HINT_SHORT = "简短"
HINT_NORMAL = "正常"
HINT_LONG = "多说几句"
HINT_SHORT_BELOW = 0.75
HINT_LONG_ABOVE = 1.10

_NEUTRAL_MOOD = {"reply_length": 1.0, "warmth": 0.5, "proactive": 0.1, "snark": 0.1}
_NEUTRAL_HOMEO = {"energy": 0.80, "social": 0.60, "novelty": 0.50, "fatigue": 0.10}


@dataclass(frozen=True)
class BehaviorProfile:
    """一轮回复的行为参数。不可变 —— 同一次调用里被读到两次也不该变。"""

    max_tokens: int
    first_token_delay: float
    length_hint: str
    warmth: float
    proactive_bias: float
    gap_base: int = PROACTIVE_GAP_BASE_SEC

    def summary(self) -> str:
        return (f"{self.length_hint} · {self.max_tokens} tok · "
                f"延迟 {self.first_token_delay:.2f}s")


def _vitality(homeo: Dict[str, float]) -> float:
    """体力系数：能量高、疲劳低时 >1，反之 <1。"""
    energy = float(homeo.get("energy", _NEUTRAL_HOMEO["energy"]))
    fatigue = float(homeo.get("fatigue", _NEUTRAL_HOMEO["fatigue"]))
    raw = (VITALITY_BASE
           + VITALITY_ENERGY_WEIGHT * energy
           - VITALITY_FATIGUE_WEIGHT * fatigue)
    return clamp(raw, *VITALITY_RANGE)


def vitality_of(homeo: Optional[Dict[str, float]] = None) -> float:
    """体力系数（对外版）。面板要单独把这一项画成一个环，所以公开出来 ——
    让调试面板自己再抄一遍公式，两边迟早会漂。
    """
    state = dict(_NEUTRAL_HOMEO)
    if homeo:
        state.update({k: v for k, v in homeo.items() if isinstance(v, (int, float))})
    return _vitality(state)


def _hint(length_ratio: float) -> str:
    if length_ratio < HINT_SHORT_BELOW:
        return HINT_SHORT
    if length_ratio > HINT_LONG_ABOVE:
        return HINT_LONG
    return HINT_NORMAL


def build_profile(
    base_max_tokens: int,
    *,
    mood_mods: Optional[Dict[str, float]] = None,
    drive_mods: Optional[Dict[str, float]] = None,
    homeo: Optional[Dict[str, float]] = None,
) -> BehaviorProfile:
    """把三路状态合成一份行为档案。

    `drive_mods` 目前只参与 `proactive_bias`（驱力表里没有 reply_length 这个维度），
    保留参数是为了将来接 `warmth` 时不用改签名。
    """
    mood = dict(_NEUTRAL_MOOD)
    if mood_mods:
        mood.update({k: v for k, v in mood_mods.items() if isinstance(v, (int, float))})
    homeo_state = dict(_NEUTRAL_HOMEO)
    if homeo:
        homeo_state.update({k: v for k, v in homeo.items() if isinstance(v, (int, float))})

    base = max(int(base_max_tokens), 1)

    length_ratio = clamp(
        float(mood["reply_length"]) * _vitality(homeo_state), *LENGTH_RANGE
    )
    # 地板不能越过基准：base 本身比地板还小时（通话档 128 token），
    # 把结果抬到 256 会**放大**而不是收紧，等于情绪把短回答撑长了。
    max_tokens = min(base, max(int(round(base * length_ratio)), LENGTH_MIN_TOKENS))

    delay = clamp(
        DELAY_BASE
        + (1.0 - homeo_state["energy"]) * DELAY_ENERGY_WEIGHT
        + homeo_state["fatigue"] * DELAY_FATIGUE_WEIGHT,
        *DELAY_RANGE,
    )

    social_gap = max(0.0, _NEUTRAL_HOMEO["social"] - homeo_state["social"])
    novelty_gap = max(0.0, _NEUTRAL_HOMEO["novelty"] - homeo_state["novelty"])
    drive_proactive = 0.0
    if drive_mods:
        drive_proactive = float(drive_mods.get("proactive", 0.0) or 0.0)
    proactive_bias = clamp(
        float(mood["proactive"]) + drive_proactive * 0.5 + social_gap * 0.5 + novelty_gap * 0.2,
        0.0, 1.0,
    )

    return BehaviorProfile(
        max_tokens=max_tokens,
        first_token_delay=round(delay, 3),
        length_hint=_hint(length_ratio),
        warmth=clamp(float(mood["warmth"]), 0.0, 1.0),
        proactive_bias=round(proactive_bias, 3),
    )


# ── 人设级注册表 ──
#
# `api_client` 在调用点只拿到 `persona` 对象，拿不到 ChatManager 里那一堆服务。
# 与其把七个服务塞进 APIClient 的构造参数，不如让上层在初始化时注册一个
# 取值函数 —— 不知道的时候（纯逻辑单测、脚本）自动退回基准值，不会炸。

Provider = Callable[[int], BehaviorProfile]

_PROVIDERS: Dict[str, Provider] = {}


def register_provider(persona: str, provider: Provider) -> None:
    _PROVIDERS[str(persona)] = provider


def unregister_provider(persona: str) -> None:
    _PROVIDERS.pop(str(persona), None)


def clear_providers() -> None:
    """测试用：清空注册表，避免用例之间互相污染。"""
    _PROVIDERS.clear()


def profile_for(persona: object, base_max_tokens: int) -> BehaviorProfile:
    """按人设名取档案。没注册过就给中性值 —— 退化行为必须是"和以前一样"。"""
    name = getattr(persona, "name", None) or (persona if isinstance(persona, str) else "")
    provider = _PROVIDERS.get(str(name))
    if provider is None:
        return build_profile(base_max_tokens)
    try:
        return provider(base_max_tokens)
    except Exception:
        # 取状态失败不该让整轮对话挂掉
        return build_profile(base_max_tokens)


# ── 主动找人的间隔 ──
#
# 主动系统原本钉死 30 分钟一条。那不是"她此刻想不想说话"，是定时器。
# 这里把 `proactive_bias` 折算成间隔：0.5（中性）恰好等于原来的 30 分钟，
# 所以没状态时行为一目不差；累了拉长、想找人时缩短，但有上下限 ——
# 再想也不能 5 分钟一条，再累也不能一整天不开口（那是"人设坏了"不是"累了"）。

PROACTIVE_GAP_RANGE = (900.0, 2700.0)
PROACTIVE_MUTE_BELOW = 0.25


def proactive_gap_seconds(proactive_bias: float, base=PROACTIVE_GAP_BASE_SEC) -> int:
    """把主动倾向（0~1）折算成"多久才允许她再开口"（秒）。

    `bias=0.5` → 1800（历史行为）；`bias=1.0` → 900（一半）；`bias=0.0` → 2700。
    """
    bias = max(0.0, min(1.0, float(proactive_bias)))
    raw = base * (1.3 - 0.6 * bias)
    low, high = PROACTIVE_GAP_RANGE
    return int(max(low, min(high, raw)))

