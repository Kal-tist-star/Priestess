"""样式合成器 — 从令牌层生成整页 QSS（视觉语言 v3「台面」）

**唯一出口**。配方本身在 `theme_v3.build_qss()`；本模块只负责
"契约表 + 下发"两件事：`objectName` 认领哪些名字、以及 `apply_glass()` 怎么把它们
挂到控件上。改视觉 = 改 `theme_v3.py`，不要在这里加规则。

锚：像 Telegram Desktop 的对话页叠在 Linear 的侧栏上 —— 密、静、单色高对比。
反：不像 AI 陪伴落地页 —— 不要星空、不要玻璃、不要渐变、不要光晕。

选择器契约（OBJECT_NAMES）：
  GlassSurface       页面容器表面（承载卡片的那一层）
  GlassCard          卡片 / 分组容器
  GlassSectionTitle  分组标题
  GlassSettingHint   表单行的提示文字
  GlassPrimaryBtn    主按钮        GlassSecondaryBtn 次按钮
  GlassInput         输入框
  GlassSwitch        勾选框        GlassTab          页签容器
  GlassScroll        滚动容器（background: transparent 是硬要求，见下）
  GlassSlider        滑块          GlassProgress     进度条
  GlassNav           导航列表（必须自带 ::item，否则选中态退回 Qt 原生高亮蓝）
  GlassDrawerSurface 抽屉页面容器
  GlassRail          图标栏容器    GlassRailItem     图标栏内的项（:checked）
  GlassDrawerTitle   抽屉标题
  GlassUserBubble    用户气泡（实心角色色 + 白字）
  GlassAiBubble      AI 气泡（卡片底 + 1px 边框）
  GlassBubbleTime    气泡时间戳
  GlassIconBtn       输入行工具键  GlassSendBtn      发送键
  GlassInputHint     输入行字数提示（[over="true"] → error 色）
  GlassCallStatus    通话态文字    GlassThinkingLabel 思考中文字
  GlassStopBtn       停止键

容器契约（CONTAINER_NAMES）：
  settingsPanel  覆盖式抽屉根节点（必须不透明）
  panelHeader    抽屉标题条
  inputContainer 底部输入行横条

⚠️ `GlassScroll` 的 `background: transparent` 不能删：视口缺它会吃调色板 Window 底
画成白板（P3A-5 实测深色下正文对比度 1.04:1）。
⚠️ 标题栏那七个名字（#titleBar*）由 `styles.get_titlebar_style()` 单独认领，
不在本表、也不由 build_qss 下发 —— 别给单只挂内联表（就近级联会压过条上下发）。
"""
from .design_tokens import DESIGN_BASE_PX  # noqa: F401  (测试与调用方按此基准换算)

OBJECT_NAMES = ("GlassCard", "GlassSectionTitle", "GlassSettingHint",
                "GlassPrimaryBtn",
                "GlassSecondaryBtn", "GlassInput", "GlassSwitch",
                "GlassTab", "GlassScroll", "GlassSlider", "GlassProgress",
                "GlassNav", "GlassSurface", "GlassDrawerSurface",
                "GlassRail", "GlassRailItem", "GlassDrawerTitle",
                "GlassUserBubble", "GlassAiBubble",
                "GlassBubbleTime",
                "GlassIconBtn", "GlassSendBtn", "GlassInputHint",
                "GlassCallStatus", "GlassThinkingLabel", "GlassStopBtn")

# 抽屉/浮层容器: 这些是既有 objectName, 不套用 Glass* 命名(改名会牵动 main_window)
CONTAINER_NAMES = ("settingsPanel", "panelHeader", "inputContainer")


def _rgba_from_hex(hex_color: str, alpha: float) -> str:
    """#RRGGBB → rgba(r,g,b,alpha)。保留给外部派生色用（v3 里用得很少）。"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def glass_qss(t: dict, scale: float = 1.0) -> str:
    """按令牌合成整页样式表。实现见 theme_v3.build_qss（单一配方源）。"""
    from .theme_v3 import build_qss
    return build_qss(t, scale)


def apply_glass(widget):
    """给控件(或其子树)下发当前角色×模式的样式。

    placeholder 色经 QPalette 逐输入控件下发（本 Qt 版本 palette 不跨层继承）。
    首次 show() 的 polish 会把下发值冲回 "Text 50% alpha" 派生默认 —— 所以在
    show() 之后再调一次本函数（设置面板 slide_in() 已如此）。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QPalette
    from PyQt6.QtWidgets import QLineEdit, QTextEdit, QWidget
    from . import styles as _styles
    t = _styles.resolved_tokens()
    # 自定义 QWidget 子类不设这个属性时, 样式表里的 background 根本不绘制。
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    for name in CONTAINER_NAMES:
        for w in widget.findChildren(QWidget, name):
            w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    # 字号缩放由**下发点**算（与 styles.chat_font_px() 同源）。
    widget.setStyleSheet(glass_qss(t, _styles.get_base_font_size() / DESIGN_BASE_PX))
    # 首次 polish 之前改样式表, 改动对根节点背景不生效 → 强制重解析。
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
    for cls in (QLineEdit, QTextEdit):
        for w in widget.findChildren(cls):
            pal = w.palette()
            pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["text_hint"]))
            w.setPalette(pal)
