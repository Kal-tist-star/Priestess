# -*- coding: utf-8 -*-
"""emoji 人性化瑕疵 门禁（2026-09-21 用户反馈: 句中/重复 🎮 无逻辑）

根因: 模型自发 emoji + quirks 叠插 + 0.25 高频。修复: 降频 0.10 +
「文本已含 emoji 则不再叠加」+ prompt_builder P0 纪律段。
"""
import random
import types

from src.services.de_ai_processor import (
    DeAIPostProcessor, PERSONA_QUIRKS, _contains_emoji,
)
from src.core.prompt_builder import PromptBuilder


def _proc():
    return DeAIPostProcessor.__new__(DeAIPostProcessor)  # 绕过 GUI/依赖构造


def test_g1_contains_emoji():
    assert _contains_emoji("懒得抬 🎮呢") is True
    assert _contains_emoji("🌸樱花") is True
    assert _contains_emoji("纯文本没有") is False
    assert _contains_emoji("") is False


def test_g2_no_stack_on_model_emoji():
    """模型自发过 emoji → quirks 不再叠加（确定性: random 钉 0 = 必触发分支）"""
    proc = _proc()
    text_with = "行 那正好 我胳膊也懒得抬 🎮呢"
    before = _contains_emoji(text_with)
    assert before
    # random.random 钉 0 → emoji_rate 0.10 分支必进入 → 但含 emoji 应跳过
    orig_random = random.random
    random.random = lambda: 0.0
    try:
        out = proc._apply_quirks(text_with, PERSONA_QUIRKS["银狼"])
    finally:
        random.random = orig_random
    # emoji 数量不得增加（只可能来自原文）
    assert out.count("🎮") <= text_with.count("🎮")


def test_g3_rate_lowered_and_gate():
    """银狼 emoji_rate 已降频(0.25→0.10); emoji 池仍在"""
    q = PERSONA_QUIRKS["银狼"]
    assert q["emoji_rate"] <= 0.10
    assert "🎮" in q["emojis"]


def test_g4_prompt_discipline_section():
    """P0 纪律段存在: 最多一个/句尾/不句中"""
    out = PromptBuilder.build(base_prompt="人设基础", persona_name="银狼")
    assert "表情符号纪律" in out
    assert "最多一个" in out and "句尾" in out
