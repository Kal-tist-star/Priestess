# -*- coding: utf-8 -*-
"""de_ai 后处理门禁（2026-10-27 去脚本化）

旧实现会**随机选目标长度**、按句号截断、随机加语气词/省略号/emoji ——
那是系统替她决定说多长、加什么料。新契约：

  · 只去 AI 套话；
  · 不再缩短、不再随机加语气词/省略号/emoji；
  · 只保留一个 800 字的安全天花板（超过才在句末截）。
"""

import random

from src.core.prompt_builder import PromptBuilder
from src.services.de_ai_processor import DeAIPostProcessor, _contains_emoji


def _proc():
    return DeAIPostProcessor()


def test_g1_contains_emoji():
    assert _contains_emoji("懒得抬 🎮呢") is True
    assert _contains_emoji("🌸樱花") is True
    assert _contains_emoji("纯文本没有") is False
    assert _contains_emoji("") is False


def test_g2_no_random_shortening():
    """把骰子钉成 0：旧实现必进极短分支；新实现必须原样返回。"""
    text = "这是一段两百字左右的正常回复。" * 12
    orig = random.random
    random.random = lambda: 0.0
    try:
        out = _proc().process(text, persona="银狼", mood="calm")
    finally:
        random.random = orig
    assert out == text, f"de_ai 又按随机长度截断了：{len(text)} -> {len(out)}"


def test_g3_no_random_injection():
    """把骰子钉成 0：旧实现会加语气词/省略号/emoji；新实现不许加料。"""
    text = "行 那正好 我胳膊也懒得抬"
    orig = random.random
    random.random = lambda: 0.0
    try:
        out = _proc().process(text, persona="银狼", mood="happy")
    finally:
        random.random = orig
    assert out == text, f"de_ai 往里加了料: {out!r}"
    assert "🎮" not in out and "……" not in out


def test_g4_only_ceiling_above_800():
    proc = _proc()
    short = "短句。" * 50
    assert proc.process(short) == short, "800 字以下不该被改长度"
    long = "这是一句完整的话。" * 200
    out = proc.process(long)
    assert len(out) <= 800, f"超过 800 字没有天花板: {len(out)}"
    assert out.endswith("。"), f"天花板截断必须落在句末: {out[-10:]!r}"


def test_g5_still_removes_ai_slop():
    out = _proc().process("首先，这样做。其次，那样做。综上所述，很好。")
    for word in ("首先", "其次", "综上所述"):
        assert word not in out, f"de_ai 没去掉 AI 套话 {word!r}: {out!r}"


def test_g6_prompt_discipline_section():
    """P0 纪律段仍在（与后处理是两条独立的边界）。"""
    out = PromptBuilder.build(base_prompt="人设基础", persona_name="银狼")
    assert "表情符号纪律" in out
    assert "最多一个" in out and "句尾" in out
