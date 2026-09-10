"""断点规则门禁(spec §4.2)

纯 stdlib, 不需要 QApplication。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import layout_breakpoints as lb


def test_three_tiers_at_boundaries():
    """三档边界: 1199/1200 与 799/800 是两侧各自的最后一格/第一格"""
    assert lb.layout_mode(1199) == lb.MODE_MID
    assert lb.layout_mode(1200) == lb.MODE_WIDE
    assert lb.layout_mode(799) == lb.MODE_NARROW
    assert lb.layout_mode(800) == lb.MODE_MID


def test_extreme_and_invalid_widths():
    """极端值与非法输入必须有确定行为(宁窄勿宽: 宽档会多显示按钮, 猜错就溢出)"""
    assert lb.layout_mode(0) == lb.MODE_NARROW
    assert lb.layout_mode(10 ** 6) == lb.MODE_WIDE
    for bad in (None, [], 8.5, float("inf"), float("nan")):
        assert lb.layout_mode(bad) == lb.MODE_NARROW, bad
    # 数字字符串按数字处理(配置项/命令行可能传字符串)
    assert lb.layout_mode("800") == lb.MODE_MID


def test_input_tools_collapse_only_in_narrow():
    """<800 只留 麦克风+发送; 其余档位全显示, 且顺序固定(spec §4.1)"""
    assert lb.visible_input_tools(lb.MODE_NARROW) == ("mic", "send")
    for mode in (lb.MODE_MID, lb.MODE_WIDE):
        assert lb.visible_input_tools(mode) == ("mic", "call", "game", "pet", "more", "send")
    # 未知档位按最保守处理
    assert lb.visible_input_tools("whatever") == ("mic", "send")


def test_constants_are_spec_values():
    """spec §4.1/§4.2 的定值

    档位必须钉字面量: 全用 lb.MODE_* 符号比较时, 把 MODE_MID 改成 "MID"
    也能全绿(规格审查实测) —— 而这些字符串是跨模块契约(resizeEvent 与
    P3B 的输入行都要按它们分支)。
    """
    assert lb.RAIL_WIDTH == 46
    assert lb.CHAT_MAX_WIDTH == 760
    assert lb.WIDE_MIN == 1200
    assert lb.MID_MIN == 800
    assert lb.MODE_WIDE == "wide"
    assert lb.MODE_MID == "mid"
    assert lb.MODE_NARROW == "narrow"
