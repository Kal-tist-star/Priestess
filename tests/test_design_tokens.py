"""设计令牌层测试（纯 Python，不依赖 Qt）"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import design_tokens as dt


def test_bases_exist_and_differ():
    assert dt.DARK_BASE.bg_start == "#0b0f16"
    assert dt.LIGHT_BASE.bg_start == "#f2f4f9"
    for field in ("bg_start", "bg_end", "bg_card", "text_primary", "border"):
        assert getattr(dt.DARK_BASE, field) != getattr(dt.LIGHT_BASE, field)


def test_four_accents_present():
    assert set(dt.ACCENTS) == {"silver_wolf", "flare", "kaltsit", "puresis"}
    assert dt.ACCENTS["silver_wolf"].primary == "#6f7bff"
    assert dt.ACCENTS["flare"].primary == "#2ee6d6"
    assert dt.ACCENTS["kaltsit"].primary == "#b9c2c9"
    assert dt.ACCENTS["puresis"].primary == "#a98cf0"


def test_every_accent_complete():
    for key, a in dt.ACCENTS.items():
        assert a.bubble_me_stops[0].startswith("#") and a.bubble_me_stops[1].startswith("#")
        assert a.emphasis_stops[0].startswith("#") and a.emphasis_stops[1].startswith("#")
        assert a.light_primary.startswith("#")
        assert a.label
