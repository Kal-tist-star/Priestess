"""断点规则门禁(spec §4.2)

纯 stdlib, 不需要 QApplication。
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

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
    for bad in (None, [], float("inf"), float("nan")):
        assert lb.layout_mode(bad) == lb.MODE_NARROW, bad
    # 数字字符串按数字处理(配置项/命令行可能传字符串)
    assert lb.layout_mode("800") == lb.MODE_MID


def test_float_width_is_truncated_not_rejected():
    """浮点走 int() 截断(不拒绝): 截断在正数域只会往小取, 方向与"宁窄勿宽"一致。

    注意与字符串的不对称: "800.5" 转 int 会抛 ValueError → narrow, 而 800.5
    截断成 800 → mid。这个不对称是有意的取舍(数值型输入按数值处理), 但必须钉住,
    否则后来人改动时会以为它已被测过。
    """
    assert lb.layout_mode(800.5) == lb.MODE_MID    # int(800.5) -> 800
    assert lb.layout_mode(799.9) == lb.MODE_NARROW # int(799.9) -> 799
    assert lb.layout_mode("800.5") == lb.MODE_NARROW  # 字符串非整数 → 拒绝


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
    # v3「台面」: 46 → 56（图标栏加宽，给 36px 按钮留出 10px 边距）
    assert lb.RAIL_WIDTH == 56
    # P3D-1: 限宽 760 → 900(用户实测"聊天框外的空白占比太大": 默认 1200 窗里
    # 760 的列两侧各留 197px)。v3 再改 900 → 1180: 限宽列与下方输入行**同轴**
    # —— 气泡自己用 MAX_BUBBLE(520) 兜住单行可读性, 不再靠列宽。
    # 这条是**消费侧的字面读数**, 改常量必须一起改这里。
    assert lb.CHAT_MAX_WIDTH == 1180
    assert lb.WIDE_MIN == 1200
    assert lb.MID_MIN == 800
    assert lb.MODE_WIDE == "wide"
    assert lb.MODE_MID == "mid"
    assert lb.MODE_NARROW == "narrow"


def test_module_has_zero_imports():
    """模块必须零 import —— 这是它存在的理由(纯 stdlib, 无需 QApplication 可测)

    运行时查 sys.modules 不可靠(PyQt 已装且其它测试会导入它), 故用 AST 钉死。
    实测: 插入 `from PyQt6.QtCore import Qt` 后全量测试依旧全绿, 只能这样抓。
    """
    import ast
    path = os.path.join(_ROOT, "src", "gui", "layout_breakpoints.py")
    src = open(path, encoding="utf-8").read()
    tree = ast.parse(src)
    imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not imports, f"模块出现 import: {[ast.dump(n)[:60] for n in imports]}"
