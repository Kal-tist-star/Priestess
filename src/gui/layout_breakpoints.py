"""断点档位与自适应规则 —— 纯 stdlib, 无 Qt 依赖(spec §4.2)

抽成纯函数的原因: 宽窄只由窗口像素宽决定, 与 Qt 无关, 因此可以无 QApplication
测试。主窗口的 resizeEvent 只负责"取宽度 → 问档位 → 应用"。

注: 当前 wide 与 mid 的行为完全相同 —— spec §4.2 只对 narrow 定义了额外行为
(工具组收进 ⋯), 对 ≥1200 那档只写了"抽屉仍为覆盖式"(而"固定为常驻右栏"
被 spec 明确列为范围外)。保留三档是为了让将来那块改动落在这个文件里,
而不是散回 resizeEvent。
"""

RAIL_WIDTH = 46          # 图标栏宽度(spec §4.1)
CHAT_MAX_WIDTH = 760     # 聊天区限宽, 居中(spec §4.2)
WIDE_MIN = 1200
MID_MIN = 800

MODE_WIDE = "wide"
MODE_MID = "mid"
MODE_NARROW = "narrow"

# 输入行工具组固定顺序(spec §4.1): 麦克风 · 通话 · 游戏模式 · 宠物 · ⋯(溢出) · 发送
_ALL_TOOLS = ("mic", "call", "game", "pet", "more", "send")
_NARROW_TOOLS = ("mic", "send")


def layout_mode(width) -> str:
    """按窗口宽度返回档位。

    非法输入一律回落 narrow: 窄档少显示控件, 猜错只是少几个按钮;
    猜成宽档会让工具组溢出输入行。数字字符串("800")按数字处理。
    """
    try:
        w = int(width)
    except (TypeError, ValueError, OverflowError):
        return MODE_NARROW
    if w >= WIDE_MIN:
        return MODE_WIDE
    if w >= MID_MIN:
        return MODE_MID
    return MODE_NARROW


def visible_input_tools(mode: str) -> tuple:
    """该档位下输入行应显示的工具按钮(顺序即界面顺序)

    只认显式已知的宽/中档; 未知档位按最保守处理, 与 layout_mode 的
    "宁窄勿宽"同一取向 —— 少显示按钮只是少几个控件, 多显示了会溢出输入行。
    """
    return _ALL_TOOLS if mode in (MODE_WIDE, MODE_MID) else _NARROW_TOOLS
