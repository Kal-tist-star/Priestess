"""断点档位与自适应规则 —— 纯 stdlib, 无 Qt 依赖(spec §4.2)

抽成纯函数的原因: 宽窄只由窗口像素宽决定, 与 Qt 无关, 因此可以无 QApplication
测试。主窗口的 resizeEvent 只负责"取宽度 → 问档位 → 应用"。

注: 当前 wide 与 mid 的行为完全相同 —— spec §4.2 只对 narrow 定义了额外行为
(工具组收进 ⋯), 对 ≥1200 那档只写了"抽屉仍为覆盖式"(而"固定为常驻右栏"
被 spec 明确列为范围外)。保留三档是为了让将来那块改动落在这个文件里,
而不是散回 resizeEvent。
"""

RAIL_WIDTH = 56          # 图标栏宽度（v3「台面」：56 是 40px 热区 + 两侧 8px 呼吸）
# 聊天列限宽（v3.1）。默认窗 1200 - Rail 56 = 1144 可用。
# v3 先试过 820（两侧各留 162px）—— 结果是消息列与下方输入行**不同轴**：
# 气泡在中间一条窄带里，输入框却贴着两边，整屏看起来"散"。v3.1 改成
# 1180：1200 的窗口下等于满宽（与输入行同轴），只有超宽屏才收边。
# 单行可读性由气泡自己的 MAX_BUBBLE（520）兜住，不靠列宽。
CHAT_MAX_WIDTH = 1180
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

    常见非法输入(None / 容器 / inf / nan)回落 narrow: 窄档少显示控件,
    猜错只是少几个按钮; 猜成宽档会让工具组溢出输入行。

    数据类型语义: 数字字符串("800")按数字处理; 数值型输入按 int() 截断
    (800.5 → 800 → mid), 非整数字符串("800.5")会因 ValueError 落入 narrow ——
    即同一个数值 "800.5" 与 800.5 会落到不同档位, 这是有意的取舍(数值型输入
    按数值处理)。截断在正数域只会往小取, 方向与"宁窄勿宽"一致。
    注意本函数只承诺接住常见非法输入, 不承诺接住任意对象的 __int__ 抛错
    (如自定义类型抛 RuntimeError 会穿透) —— 不用 except Exception 以免吞真 bug。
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
