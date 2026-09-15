"""样式系统 V4 — 深度赛博朋克银狼主题

设计语言：深紫黑底 + 霓虹青主色 + 品红强调 + 六边形底纹 + 粒子效果

新代码应使用:
    from .styles import theme, mono_font, sans_font, set_theme
    t = theme()
    color = t.primary

旧代码仍可使用:
    from .styles import COLORS, FONTS
"""

from dataclasses import dataclass
import logging
from PyQt5.QtGui import QFont, QFontDatabase, QColor


# ============================================================
#  新令牌层接入 (P1) — 旧 Theme/COLORS 全部保留, 此处只加新 API
# ============================================================
from . import design_tokens as _dt

_persona_accent = _dt.DEFAULT_PERSONA
_theme_mode = _dt.DEFAULT_MODE

_accent_logger = logging.getLogger(__name__)


def set_persona_accent(key: str):
    """切换角色专属色; 接受 slug 或中文显示名; 未命中回落默认角色并记 debug 日志(M5)。

    注意: 传入中文名时容器内保存的是 slug(如 "凯尔希" -> "kelsier")。
    """
    global _persona_accent
    resolved = _dt.resolve_accent(key)
    if not (isinstance(key, str) and (key in _dt.ACCENTS or key == resolved.label)):
        _accent_logger.debug("set_persona_accent(%r) 未命中, 回落 %s", key, resolved.key)
    _persona_accent = resolved.key


def get_persona_accent() -> str:
    return _persona_accent


def set_theme_mode(mode: str):
    """切换深色/浅色（非法值回落到 dark; 非 str/不可哈希同样回落, 与 resolve 边界一致）"""
    global _theme_mode
    _theme_mode = mode if isinstance(mode, str) and mode in _dt.BASES else _dt.DEFAULT_MODE


def get_theme_mode() -> str:
    return _theme_mode


def resolved_tokens() -> dict:
    """当前角色 × 当前模式 的合成令牌（P2 起各组件从这里取色）"""
    return _dt.resolve(_persona_accent, _theme_mode)


# ============================================================
#  Theme dataclass — 唯一真相源
# ============================================================

@dataclass
class Theme:
    # 背景
    bg_gradient_start: str
    bg_gradient_end: str
    bg_card: str           # 卡片/气泡底
    bg_hover: str          # hover 态
    bg_input: str          # 输入框底
    header_bg: str         # 标题栏/面板头部
    sidebar_bg: str        # 侧边栏

    # 主色
    primary: str           # 主色（霓虹青）
    primary_glow: str      # 主色发光版
    primary_dim: str       # 主色暗淡版
    secondary: str         # 辅色（品红）

    # 文字
    text_primary: str
    text_secondary: str
    text_hint: str

    # 边框
    border: str
    border_glow: str       # 发光边框
    divider: str           # 分隔线

    # 聊天气泡
    bubble_user: str
    bubble_user_text: str
    bubble_ai: str
    bubble_ai_text: str
    bubble_ai_border: str

    # 状态色
    error: str
    success: str
    warning: str

    # 滚动条
    scrollbar_bg: str
    scrollbar_thumb: str

    # 装饰
    scanline_enabled: bool
    shadow: str

    # 霓虹色（用于发光效果）
    neon_cyan: str
    neon_pink: str
    neon_purple: str

    # 侧边栏
    sidebar_active: str    # 侧边栏选中项背景
    sidebar_indicator: str # 侧边栏选中指示条


# ============================================================
#  浅紫白天（保留但调色）
# ============================================================

THEME_DAY = Theme(
    bg_gradient_start="#ede4ff",
    bg_gradient_end="#e2d8f6",
    bg_card="#ffffff",
    bg_hover="#f0e8ff",
    bg_input="#ffffff",
    header_bg="#ede4ff",
    sidebar_bg="#e3daf0",
    primary="#7c5ce7",
    primary_glow="#7c5ce744",
    primary_dim="#6a4bd6",
    secondary="#e84393",
    text_primary="#1a1a2e",
    text_secondary="#6c6c8a",
    text_hint="#9999b0",
    border="#d8d0f0",
    border_glow="#7c5ce733",
    divider="#d8d0f0",
    bubble_user="#95EC69",       # 微信绿
    bubble_user_text="#000000",   # 黑字
    bubble_ai="#ffffff",
    bubble_ai_text="#1a1a2e",
    bubble_ai_border="#e8e8e8",   # 浅灰边框
    error="#ff4060",
    success="#00c853",
    warning="#ffa000",
    scrollbar_bg="#e6e0f8",
    scrollbar_thumb="#b8b0d8",
    scanline_enabled=False,
    shadow="rgba(0,0,0,0.08)",
    neon_cyan="#6c5ce7",
    neon_pink="#e84393",
    neon_purple="#6c5ce7",
    sidebar_active="#d8d0f0",
    sidebar_indicator="#6c5ce7",
)


# ============================================================
#  N.E.K.O. 风格深夜紫 — 主题
#  参考: Project N.E.K.O. Steam UI
#  特点: 柔和紫黑底 + 霓虹青渐变 + 圆角毛玻璃
# ============================================================

THEME_NIGHT = Theme(
    bg_gradient_start="#1a1035",
    bg_gradient_end="#1e1538",
    bg_card="#221840",
    bg_hover="#2a1d50",
    bg_input="#1e1435",
    header_bg="#1c1230",
    sidebar_bg="#160e28",
    primary="#00e5ff",
    primary_glow="#00e5ff44",
    primary_dim="#00b8cc",
    secondary="#ff6b9d",
    text_primary="#f0e8ff",
    text_secondary="#8878b8",
    text_hint="#4a3870",
    border="#2e2050",
    border_glow="#00e5ff22",
    divider="#261a40",
    bubble_user="#57C53C",       # 微信绿(暗色模式)
    bubble_user_text="#ffffff",
    bubble_ai="#2a1d50",
    bubble_ai_text="#e0d8f0",
    bubble_ai_border="#3a2a60",
    error="#ff4060",
    success="#00ff88",
    warning="#ffaa00",
    scrollbar_bg="#1a1035",
    scrollbar_thumb="#2e2050",
    scanline_enabled=False,
    shadow="rgba(0,229,255,0.06)",
    neon_cyan="#00e5ff",
    neon_pink="#ff2d78",
    neon_purple="#a855f7",
    sidebar_active="#181338",
    sidebar_indicator="#00e5ff",
)


# ============================================================
#  当前主题状态
# ============================================================

_current: Theme = THEME_NIGHT


def set_theme(theme_name: str):
    """切换主题: 'day' / 'night'

    P2-3c: 同步令牌层模式。旧 _current 与令牌层是两套状态, 不桥接的话
    Ctrl+T 切浅色后玻璃组件仍按深色令牌出图(旧版面板原本是跟随的 → 是回归)。
    """
    global _current
    _current = THEME_DAY if theme_name == "day" else THEME_NIGHT
    set_theme_mode("light" if _current is THEME_DAY else "dark")


def theme() -> Theme:
    """获取当前主题"""
    return _current


# ============================================================
#  字体
# ============================================================

def _available_families():
    try:
        db = QFontDatabase()
        return set(db.families())
    except Exception:
        return set()


# 家族候选表(按优先级)。pt 与 px 两套出口共用这两张表 —— 分开写就是两份真相,
# 改一处漏一处就是"同一个 UI 里两种字体"。
MONO_FAMILIES = ("JetBrains Mono", "Cascadia Code", "Consolas", "Courier New")
SANS_FAMILIES = ("Microsoft YaHei", "Noto Sans SC", "SimHei")


# ── 三个 pt 出口已在 P6 删除（`mono_font` / `sans_font` / `_try_mono_font`）──
# 它们的第二个参数是 **pt**（`QFont(name, size)` 的构造口径），本机
# logicalDotsPerInch=120 时按 120/72 换算 —— 与 QSS 的 px 同屏并排差 67%
# （见 memory/qt-font-pt-vs-px-dpi）。现在全仓只有一把尺子。
#
# `_try_mono_font` 那份**不同的候选表**没有跟着消失：它搬去了
# `_PX_KINDS["mono_legacy"]`（比 MONO_FAMILIES 少一个 "Cascadia Code"）。当年那条
# ⚠️「别顺手把它并进 mono_font —— 两者不等价，合了就是视觉变化」**今天依然成立**，
# 所以 P6 做的是**保留家族差异、只换尺子**，不是合并。由
# tests/test_chat_glass.py::test_legacy_mono_keeps_its_own_family_table 钉住 ——
# 这条差异肉眼看不出、只在一部分机器上才显形，没人钉住就等于已经丢了。
_MONO_LEGACY_FAMILIES = ("JetBrains Mono", "Consolas", "Courier New")


_FAMILIES = None


def _get_families():
    global _FAMILIES
    if _FAMILIES is None:
        _FAMILIES = _available_families()   # ← 复用本模块已有的那份, 别再造第二个
    return _FAMILIES


# ============================================================
#  字号出口（P3C-2 起 px 口径; **P6 起是全仓唯一的一把尺子**）
#  ⚠️ 不再有 pt 出口: `sans_font` / `mono_font` / `_try_mono_font` 三个已在 P6
#     删除。它们的第二个参数是 **pt**(QFont 的构造口径), 本机
#     logicalDotsPerInch=120 时 13pt 按 120/72 换算 ≈21.7px, 与 QSS 的 13px
#     同屏并排就是一大一小 —— 同一个数字差 67%(见 memory/qt-font-pt-vs-px-dpi)。
#
#  家族: px_font = 无衬线 / px_mono_font = 等宽。**家族跟随换皮前的选择**,
#  只换单位不换观感(P3C-2b 裁定): 气泡原本是 sans_font → px_font;
#  时间戳/分隔线/里程碑/加载更多原本是 mono_font → px_mono_font。
#  特例 "mono_legacy" 是 _try_mono_font 原样的候选表 —— 理由见下面 _PX_KINDS。
#
#  ⚠️ 下发走 **apply_px_font(w, design_px, kind)**, 别直接 setFont(px_font(...)):
#     后者是"烘焙式"的, 事后改字号设置**到不了**它。完整理由写在 apply_px_font
#     上面那一段, 那是 P6 存在的原因。
# ============================================================

def chat_font_px(design_px: int = _dt.FONT_SIZES["sub"]) -> int:
    """字号换算器(px): 令牌设计值 × 用户缩放(相对 DESIGN_BASE_PX)

    ⚠️ 名字叫 chat_font_px, 但它其实是**带默认档的换算器**, 不是"聊天区字号"常量:
    调用方传什么设计档, 它就换算那一档(px_font/px_mono_font 与 markdown 正文都走它)。
    默认档 = FONT_SIZES["sub"](正文档位) —— 因为聊天正文与气泡同档, 不传参时就是
    "正文那一档的像素值"。要 hint/body 档请显式传令牌值。
    """
    return _dt.scaled_px(design_px, _base_font_size)


def _px_font(families, fallback: str, design_px: int, style_hint=None) -> QFont:
    """像素字号 QFont 的共用实现: 家族按候选表取第一个可用的, 否则用兜底项"""
    size = chat_font_px(design_px)
    # 走**缓存**(_get_families)而不是每次 _available_families(): 后者是一次
    # QFontDatabase() 构造 + families() 枚举。P6 起 refresh_px_fonts() 会按控件
    # 逐个重发字体, 字号 spinbox 每动一格就是几十次 —— 原来这行没有缓存, 是因为
    # 缓存那份(_FAMILIES)当时只服务 _try_mono_font; P6 删掉它之后, 缓存并到这里,
    # 两份实现合一(否则就是"留了一个死机制在旁边")。
    available = _get_families()
    name = next((n for n in families if n in available), fallback)
    f = QFont(name)
    f.setPixelSize(size)
    if style_hint is not None:
        f.setStyleHint(style_hint)
    return f


def px_font(design_px: int) -> QFont:
    """**像素字号**的无衬线 QFont(不是 pt) —— 与 QSS 的 px 同一把尺子

    setPixelSize 而非 setPointSize: QFont(name, size) 的 size 是 pt, 随 DPI
    变化(本机 logicalDotsPerInch=120 → 13pt 按 120/72 换算 ≈21.7px), 而 QSS 的
    font-size: Npx 就是 N 像素, 两者放在同一个气泡上必然对不齐。
    家族解析沿用 _available_families。
    """
    return _px_font(SANS_FAMILIES, "sans-serif", design_px)


def px_mono_font(design_px: int) -> QFont:
    """**像素字号**的等宽 QFont —— 聊天区的 chrome 文字(时间戳/分隔线/里程碑…)

    与 px_font 同一把尺子(也只差家族), 但家族取 MONO_FAMILIES 并带 Monospace
    风格提示 —— 与 mono_font 的选择口径一致, 故这批控件换皮前后**只有字号**
    从 pt 变 px, 家族不变(P3C-2b 裁定: 用户报的是"太大", 不是"想换字体")。
    """
    return _px_font(MONO_FAMILIES, "Courier New", design_px, QFont.Monospace)


# ============================================================
#  P6: 字体的**登记式下发** —— 让"设置里那格字号"真的到达全界面
# ============================================================
# 为什么要有下面这两个函数, 而不是让每个调用点自己 setFont(px_font(...)):
#
#   `chat_font_px()` 是**烘焙式**的 —— 它读的是**调用那一刻**的 `_base_font_size`。
#   `px_font(13)` 在 base=13 时烘成 13px, 事后把字号调到 19 它还是 13px。而
#   `apply_theme()` 排在 `init_ui()` **之后**(main_window.py:124), 于是构造期那批
#   控件全部烤死在 scale=1.0 上 —— 用户的字号设置**从来没到过**标题栏/设置页/
#   角色头部。这就是 P6 之前"改了字号只有聊天区动"的成因。
#
#   所以光换单位不够: pt 换成 px 之后照样是烘焙值, 只是把"21.7px 纹丝不动"变成
#   "13px 纹丝不动" —— **净负**。"能被设置改到"这件事必须有第二个机制。
#
# 设计值记在**控件自己**身上(Qt 动态属性), **不建旁挂注册表**:
#   · 没有弱引用的生命周期问题 —— 控件死了属性跟着死, 表里不会留死壳;
#   · 测试可以遍历控件树直接读, 不用去问某个全局表(门禁因此能做成"关类不关档");
#   · **惰性构建**的控件(抽屉/卡片/弹窗)在构建时读当前 base 并登记, 之后 base 再
#     变也跟着走 —— 不需要每个容器记得写一个 refresh_font()。
#
# 最后这条是关键: "靠每个新容器记得加"就是 P4-3 漏三件、P4 微信批次漏 connecting
# 那个形状(见 memory: 「唯一出口类收口必须问'范围划全了吗'」)。属性 + 遍历是
# **关"类"不关"档"** —— 将来新写的控件只要走 apply_px_font 就自动被盖住; 不走,
# 则由 test_px_font_sites_are_all_registered 的**覆盖方向**抓出来。
_PX_FONT_DESIGN = "_pxFontDesign"
_PX_FONT_KIND = "_pxFontKind"
_PX_FONT_BOLD = "_pxFontBold"

# kind → (候选表, 兜底家族, 风格提示)
#   "mono_legacy" 是 `_try_mono_font` 原样的候选表(没有 "Cascadia Code"), 定义在
#   上面那条 P6 注记旁边。P6 **不推翻**当初「别合并」的裁定: 只换尺子、不合并家族。
#   它原先还多背一条病 —— `_try_mono_font` 根本不缩放, 所以那个控件**任何**字号
#   设置都到不了它; 那一条在本轮被修掉。
_PX_KINDS = {
    "sans": (SANS_FAMILIES, "sans-serif", None),
    "mono": (MONO_FAMILIES, "Courier New", QFont.Monospace),
    "mono_legacy": (_MONO_LEGACY_FAMILIES, "Courier New", QFont.Monospace),
}


def px_font_of(design_px: int, kind: str, bold: bool = False) -> QFont:
    """按 kind 取 px 口径 QFont(不登记) —— apply_px_font 与 refresh 共用"""
    if kind not in _PX_KINDS:
        raise ValueError(
            f"未知字体种类 {kind!r} —— 只有 {sorted(_PX_KINDS)}。"
            f"漏传会**静默换掉家族而字号分毫不差**, 任何断字号的门禁都看不见它")
    families, fallback, hint = _PX_KINDS[kind]
    f = _px_font(families, fallback, design_px, hint)
    if bold:
        f.setBold(True)
    return f


def apply_px_font(widget, design_px: int, kind: str, bold: bool = False) -> None:
    """下发 px 口径字体, 并把**设计值**记在控件自己身上(理由见上)

    kind **必传、无默认值**: 全仓 36 处里 24 处等宽、12 处无衬线, 给个
    kind="sans" 的默认值等于"忘传就悄悄换家族" —— 那是一种任何断字号的门禁
    都看不见的错。

    bold 同理**必须一起登记**: refresh 是拿登记值**重建**一个 QFont 再 setFont,
    凡是影响字体而没进登记的东西都会在第一次拨字号时被静默抹掉。`setBold` 是
    全仓唯一一处这类"字体上还有别的属性"的站点(`settings_panel.py` 的
    `◆ SETTINGS`), 也是这条规则的活教材 —— 将来谁要加斜体/字距, 照 bold 办。
    """
    widget.setProperty(_PX_FONT_DESIGN, int(design_px))
    widget.setProperty(_PX_FONT_KIND, kind)
    widget.setProperty(_PX_FONT_BOLD, bool(bold))
    widget.setFont(px_font_of(design_px, kind, bold))


def refresh_px_fonts(root=None) -> None:
    """按**当前** base 重发所有登记过的控件的字体

    root=None ⇒ 遍历 `QApplication.allWidgets()`。**必须**是 allWidgets 而不是
    主窗口的 findChildren: 设置页 / 历史抽屉 / QR 弹窗 / 桌宠都是**独立顶层窗口**,
    挂在主窗口下的遍历够不到它们(桌宠批次已记过同一笔账: "无父顶层窗口,
    findChildren 管不到它的定时器")。
    root 给定则只走那棵子树 —— 测试用它, 免得量到别的用例漏下的控件。
    """
    from PyQt5.QtWidgets import QApplication, QWidget
    if root is not None:
        widgets = [root] + root.findChildren(QWidget)
    else:
        app = QApplication.instance()
        if app is None:      # 没有 QApplication(纯 stdlib 单测) ⇒ 根本没有控件要刷
            return
        widgets = app.allWidgets()
    for w in widgets:
        design = w.property(_PX_FONT_DESIGN)
        if design is None:
            continue
        kind = w.property(_PX_FONT_KIND) or "sans"
        if kind in _PX_KINDS:
            w.setFont(px_font_of(int(design), kind, bool(w.property(_PX_FONT_BOLD))))


# ============================================================
#  颜色工具
# ============================================================

def color_alpha(hex_color: str, alpha: int) -> str:
    """将 #RRGGBB 转为 rgba(r,g,b,a) 字符串（PyQt5兼容）"""
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def color_hex_alpha(hex_color: str, alpha_pct: float) -> str:
    """将 #RRGGBB 转为 #RRGGBBAA 格式（仅用于非stylesheet场景）"""
    alpha = int(255 * alpha_pct)
    return f"{hex_color}{alpha:02x}"


# ============================================================
#  全局样式表
# ============================================================

def get_global_stylesheet() -> str:
    t = _current
    return f"""
        QMainWindow {{
            background-color: {t.bg_gradient_start};
        }}
        QWidget {{
            color: {t.text_primary};
        }}
        QScrollBar:vertical {{
            background: {t.scrollbar_bg};
            width: 4px;
            margin: 0;
            border: none;
        }}
        QScrollBar::handle:vertical {{
            background: {t.scrollbar_thumb};
            min-height: 30px;
            border-radius: 2px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {t.primary};
        }}
        QScrollBar::add-line, QScrollBar::sub-line {{
            height: 0; width: 0;
            border: none;
            background: none;
        }}
        QScrollBar::add-page, QScrollBar::sub-page {{
            background: none;
        }}
        QToolTip {{
            background: {t.bg_card};
            color: {t.text_primary};
            border: 1px solid {t.primary};
            padding: 6px 10px;
            font-family: 'JetBrains Mono', 'Consolas', monospace;
            font-size: 11px;
            border-radius: 4px;
        }}
    """


# ============================================================
#  组件样式函数
# ============================================================

def get_chat_bubble_user() -> str:
    t = _current
    return f"""
        background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
            stop:0 {t.primary}, stop:1 {t.primary_dim});
        border-radius: 16px 16px 4px 16px;
        padding: 10px 16px;
        margin: 4px 0;
        color: {t.bubble_user_text};
    """


def get_chat_bubble_ai() -> str:
    t = _current
    return f"""
        background: {t.bubble_ai};
        border: 1px solid {t.bubble_ai_border};
        border-radius: 18px 18px 18px 4px;
        padding: 10px 16px;
        margin: 2px 0;
        color: {t.bubble_ai_text};
    """


def get_input_card_style() -> str:
    t = _current
    return f"""
        QWidget#inputCard {{
            background: {t.bg_input};
            border: 1px solid {t.border};
            border-radius: 14px;
        }}
        QTextEdit {{
            background: transparent;
            border: none;
            color: {t.text_primary};
            font-size: 13px;
            padding: 8px;
        }}
    """


def get_panel_style() -> str:
    t = _current
    return f"""
        QWidget#settingsPanel {{
            background: {t.bg_card};
            border-left: 1px solid {t.border};
        }}
    """


def get_menu_style() -> str:
    t = _current
    return f"""
        QMenu {{
            background: {t.bg_card};
            color: {t.text_primary};
            border: 1px solid {t.border};
            padding: 6px;
            border-radius: 10px;
        }}
        QMenu::item {{
            padding: 8px 28px;
            border-radius: 6px;
        }}
        QMenu::item:selected {{
            background: {t.bg_hover};
            color: {t.primary};
        }}
        QMenu::separator {{
            height: 1px;
            background: {t.divider};
            margin: 4px 10px;
        }}
    """


def get_glass_card_style() -> str:
    """毛玻璃卡片 — 半透明底 + 微弱发光边框"""
    t = _current
    return f"""
        QFrame {{
            background: {t.bg_card};
            border: 1px solid {t.border};
            border-radius: 12px;
        }}
    """


def get_gaming_checkbox_style() -> str:
    """游戏风复选框 — 青色填充 + 发光"""
    t = _current
    return f"""
        QCheckBox {{
            spacing: 8px;
            color: {t.text_primary};
            background: transparent;
            font-size: 13px;
        }}
        QCheckBox::indicator {{
            width: 16px;
            height: 16px;
            border-radius: 4px;
            border: 1.5px solid {t.border};
            background: {t.bg_input};
        }}
        QCheckBox::indicator:hover {{
            border-color: {color_alpha(t.primary, 40)};
        }}
        QCheckBox::indicator:checked {{
            background: {t.primary};
            border-color: {t.primary};
        }}
    """


def get_gaming_tab_style() -> str:
    """游戏风Tab — 霓虹下划线 + 发光选中"""
    t = _current
    return f"""
        QTabWidget::pane {{
            border: none;
            background: {t.bg_gradient_start};
        }}
        QTabBar {{
            background: {t.header_bg};
            border-bottom: 1px solid {t.divider};
        }}
        QTabBar::tab {{
            background: transparent;
            color: {t.text_hint};
            padding: 10px 16px;
            font-size: 13px;
            font-weight: 500;
            border: none;
            border-bottom: 2px solid transparent;
        }}
        QTabBar::tab:selected {{
            color: {t.primary};
            border-bottom: 2px solid {t.primary};
        }}
        QTabBar::tab:hover {{
            color: {t.text_secondary};
        }}
    """


def get_progress_bar_style() -> str:
    """霓虹进度条"""
    t = _current
    return f"""
        QProgressBar {{
            background: {t.bg_input};
            border: none;
            border-radius: 3px;
            min-height: 4px;
            max-height: 4px;
        }}
        QProgressBar::chunk {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 {t.primary}, stop:1 {t.secondary});
            border-radius: 3px;
        }}
    """


def get_slider_style() -> str:
    """霓虹滑块"""
    t = _current
    return f"""
        QSlider::groove:horizontal {{
            height: 3px;
            background: {t.border};
            border-radius: 1px;
        }}
        QSlider::handle:horizontal {{
            width: 14px;
            height: 14px;
            margin: -5px 0;
            background: {t.primary};
            border-radius: 7px;
        }}
        QSlider::handle:horizontal:hover {{
            background: {t.secondary};
        }}
        QSlider::sub-page:horizontal {{
            background: {t.primary};
            border-radius: 1px;
        }}
    """


def get_sidebar_nav_style() -> str:
    """侧边栏导航样式"""
    t = _current
    return f"""
        QListWidget {{
            background: {t.sidebar_bg};
            border: none;
            outline: none;
            padding: 4px;
        }}
        QListWidget::item {{
            color: {t.text_hint};
            padding: 10px 12px;
            margin: 2px 4px;
            border-radius: 8px;
            font-size: 12px;
            background: transparent;
            border: none;
        }}
        QListWidget::item:selected {{
            color: {t.primary};
            background: {t.sidebar_active};
            border-left: 3px solid {t.sidebar_indicator};
        }}
        QListWidget::item:hover {{
            color: {t.text_secondary};
            background: {color_alpha(t.primary, 8)};
        }}
    """


def get_titlebar_style() -> str:
    """标题栏样式 —— **整条**标题栏色值的唯一出口

    P4-3 之前这里只管条本身的底/圆角, 而条内那几件各写各的: ◆ logo 与 ⚙ 的 hover
    取旧 `Theme` 的 neon_cyan、✕ 的 hover 取 neon_pink、三只键的基色取旧
    `text_hint`、─ 的 hover 取旧 `text_secondary`, 都是构造期烘死的内联样式表;
    v4 徽记则是把色烤进自己的样式表。而切主题/切角色都只重发**这一份** QSS
    (见 MainWindow._refresh_titlebar 的两个调用点), 于是它们一个都不跟着走 ——
    浅色档留着深色档那支霓虹青, 切了角色也还是那支与角色无关的霓虹青
    (旧色是主题常量, 从来不是**任何**角色的色)。

    顺带记一个被这轮暴露出来的既有缺陷: 旧 `Theme.text_hint` 两档都不达标 ——
    深色档 #4a3870 对条底 1.77:1、浅色档 #9999b0 2.27:1(按令牌口径要求 ≥3:1)。
    改前看不出浅色那条, 是因为基色烘死在**深色档**、切浅色不重发: 深墨压浅底
    反而 8.20:1 的"错色高对比"。所以基色一并改令牌 `text_hint`(深 5.79 / 浅 3.01)。

    药方与 get_persona_header_style 的"两份字面量"同源: 子控件的色也收进这一个
    字符串, 由条统一下发。控件认领 objectName 之后**必须删掉自己的内联表** ——
    就近级联覆盖, 留着内联表就会压过这里(P4-2 在抽屉数据卡上刚踩过)。

    **本函数已零旧 `Theme` 取色**(P5-A 收口): 末了一处是底色的 `_current.header_bg`
    —— 它与令牌层的对应面(`bg_container`, 深色档是半透明白纱)**不是同色**, 换掉是
    一次可见的换肤, 用户已裁决走 **B 案**(条与角色头部**一起**迁: 只迁一条, 那道
    3px 分隔线两侧会露出接缝 —— 探针变体 C 实拍过)。⚠️ 这一改**不是** spec §9 的
    条目: §9 是"风险与对策", 唯一与 P5 相干的是浅色时间戳那格; P5 的范围在
    **spec §7** 第 5 行(移除扫描线/网格、旧霓虹组件减少引用、文档更新), 验收是
    "无死代码引用、模块清单同步" —— 里头**没有**可读性这类工作项。所以别把
    "对比度不达标"往 P5 的清理清单里塞。

    条内纯文字三件(PURESIS / `// 角色名` / 微信状态)**已在 P4-3 一并收进来**,
    这条原本登记成"归 P5"是错的 —— 收口前实测: 浅色档启动(配置 ui.theme=light,
    受支持路径)时 PURESIS 的墨色是深色档烘死的 `#f0e8ff`、对条底 `#ede4ff`
    **1.03:1**(字形照画, 等于看不见), 而 `// 角色名` 在**默认深色档**就是
    1.77:1 —— 与本函数上面刚修掉的三只键基色**同一个值、同一根条**。
    那两件 hint 文字取令牌 `text_hint`, 对条底: 深 5.79 / 浅 **3.012**(旧条底,
    只高于线 0.4%, 当年登记在 `模块清单.md` 备查)。**P5-A 条底迁到
    `bg_container #f7f8fc` 后复算 → 深 ≈6.0 / 浅 3.23**, 余量从 0.4% 松到 7.7%,
    那条贴线登记随之作废(登记原文写的就是"P5 后必须复算, 预期 3.48" —— 实测 3.23,
    与预期不同但结论相同: 松了一档)。

    ⚠️ 条**正下方**那道 3px `NeonDivider` **不归本函数管**(它是 main_layout 里另占
    一行的独立控件), 但取的是同一份角色色 —— **P5-A 已收口**: 原先读
    `theme().neon_cyan/neon_pink`(与角色无关, 且不是任何令牌), 现在读
    `resolved_tokens()["primary"]`; 它自绘且无定时器, 所以由 `_refresh_titlebar()`
    统一踢一脚(切主题/切角色两条漏斗都过那里)。

    ⚠️ 条内还有两件**不跟条走**的子件, 别以为"零内联表"就等于"跟着条走":
    v4 徽记(自带样式表, 由 _refresh_titlebar 单独重发)与 StatusDot(自绘, 色是
    sw_decor 里的类常量, 状态语义色, 本轮不动)。
    """
    tok = resolved_tokens()
    return f"""
        QWidget#titleBar {{
            background: {tok['bg_container']};
            border-top-left-radius: 8px;
            border-top-right-radius: 8px;
        }}
        QLabel#titleBarLogo {{
            color: {tok['primary']};
            background: transparent;
            border: none;
            font-weight: bold;
        }}
        QLabel#titleBarTitle {{
            color: {tok['text_primary']};
            background: transparent;
            border: none;
            font-weight: 700;
            letter-spacing: 4px;
        }}
        QLabel#titleBarPersona,
        QLabel#titleBarWechat {{
            color: {tok['text_hint']};
            background: transparent;
            border: none;
        }}
        QLabel#titleBarPersona {{
            margin-left: 8px;
        }}
        /* 微信状态: 只认属性, 不认内联表 —— WeChatController 改的是 wxState
           属性(改完 unpolish/polish), 色由这里下发。这样状态色跟得上主题/人设
           切换, 也**不会**在标签上留内联表压过本条。
           注意 `idle`(未连接/停止)**故意不列**: 它取上面那条基础 text_hint。 */
        QLabel#titleBarWechat[wxState="connecting"],
        QLabel#titleBarWechat[wxState="scanned"] {{
            color: {tok['warning']};
        }}
        QLabel#titleBarWechat[wxState="qr"] {{
            color: {tok['primary']};
        }}
        QLabel#titleBarWechat[wxState="connected"] {{
            color: {tok['success']};
        }}
        QLabel#titleBarWechat[wxState="expired"],
        QLabel#titleBarWechat[wxState="error"] {{
            color: {tok['error']};
        }}
        QPushButton#titleBarSettings,
        QPushButton#titleBarMin,
        QPushButton#titleBarClose {{
            background: transparent;
            color: {tok['text_hint']};
            border: none;
            border-radius: {tok['radius']['button']}px;
            font-weight: bold;
        }}
        QPushButton#titleBarSettings:hover {{
            color: {tok['primary']};
            background: {color_alpha(tok['primary'], 10)};
        }}
        QPushButton#titleBarMin:hover {{
            color: {tok['text_secondary']};
            background: {color_alpha(tok['text_secondary'], 10)};
        }}
        QPushButton#titleBarClose:hover {{
            color: {tok['error']};
            background: {color_alpha(tok['error'], 10)};
        }}
    """


def get_persona_header_style() -> str:
    """角色头部样式(P3C-1e)

    单出口的理由与 get_titlebar_style 相同: 这段 QSS 原先是**两份字面量**
    (main_window 的 _create_persona_header 构造期一份、_refresh_theme_surfaces
    刷新型一份), 改色时漏改一份就是"切主题只换一半"的经典漂移。

    **底色 P5-A 已迁令牌**(B 案, 与标题条同格 `bg_container`): 原来取旧 Theme 的
    `header_bg`, 与条同一个值 —— 只迁条不迁这里, 3px 分隔线两侧会露出接缝
    (实拍过, 变体 C)。`border-bottom` 还是旧 Theme 的 `divider`, 与条**下沿**那道
    3px(`sw_decor.NeonDivider`)是两件事: 那道在条与头部**之间**, 这道在头部**底下**。
    """
    tok = resolved_tokens()
    return f"""
        QWidget#personaHeader {{
            background: {tok['bg_container']};
            border-bottom: 1px solid {_current.divider};
        }}
    """

# 角色头部三条文字: (属性名, 令牌键, 附加声明)
# 这张表是**对外契约** —— main_window 的构造期与刷新型两个调用点都按它下发。
# 键名/顺序与 tests/test_chat_theme_switch.py 的 _TEXT_SURFACES 一一对应。
PERSONA_HEADER_TEXT = (
    ("name", "text_primary", "font-weight: 700;"),
    ("desc", "text_secondary", ""),
    ("tagline", "text_hint", "font-style: italic;"),
)


def get_persona_header_text_styles() -> dict:
    """角色头部三条文字的样式 —— 单出口(P5-B2)

    与上面的 `get_persona_header_style` 同一个病: 这三条**逐字相同的字面量**
    原先在 `_create_persona_header`(构造期)与 `_refresh_theme_surfaces`(刷新型)
    各写一份, 改一处漏一处就是"切主题只换一半"。

    ⚠️ 取值从**旧 Theme** 搬到令牌层是**语义变化, 不是改名** —— 两套色板的文字色
    不同, 而旧那套在屏上是**可读性缺陷**。真平台(windows 平台, offscreen 无字体
    渲染画不出来)实测的墨色众数对合成底色:

        desc     深色 4.27:1 → 9.14:1     浅色 4.77:1 → 7.12:1
        tagline  深色 **1.65:1** → 5.38:1  浅色 **2.63:1** → 3.48:1
        (name 两档基本不动: 14.07 → 14.13 / 16.07 → 14.11)

    1.65:1 连仓里那条 3.0 的非文本下限都不到。原门禁之所以全绿, 是因为它拿
    `styles.theme()` 当期望值(等于锁住旧色), P5-B2 已把它的来源改成
    `resolved_tokens()` —— 判据要断**取值来源**, 断字面量会连缺陷一起钉死。
    """
    tok = resolved_tokens()
    return {role: (f"color: {tok[key]}; background: transparent; border: none;"
                   + (f" {extra}" if extra else ""))
            for role, key, extra in PERSONA_HEADER_TEXT}



# ============================================================
#  旧 API 兼容层 — 供 memory_view 使用(settings_view / persona_view 已随 P5-T2 删除)
#  新代码请不要使用这些
# ============================================================

# 全局色值（银狼风格）
COLORS = {
    "violet": "#00e5ff",
    "violet_glow": "#00e5ff44",
    "violet_dim": "#00b8cc",
    "cyan": "#00e5ff",
    "cyan_glow": "#00e5ff33",
    "pink": "#ff2d78",
    "error": "#ff4060",
    "success": "#00ff88",
    "warning": "#ffaa00",
    "discord_bg": "#100d1e",
    "discord_card": "#161230",
}

# 字体规格
# 全局基础字体大小（用户设置）
# 初值 = 设计稿基准(DESIGN_BASE_PX): 两者同值时一切缩放都是恒等映射,
# 即"默认设置下渲染的就是设计稿像素值"。
_base_font_size = _dt.DESIGN_BASE_PX


def set_base_font_size(size: int):
    """设置基础字体大小（10-24px）—— **并重发全界面已登记的 px 字体**

    ⚠️ 重发挂在这里, 不挂在 apply_font_size 上: 本函数才是真正的**状态变更点**,
    apply_font_size 只是它的薄别名。实测有 6 处测试直接调本函数
    (tests/test_chat_glass.py / test_toast_pet_surfaces.py / test_glass_decor.py),
    挂在外层会让它们全部**静默脱钩** —— 字号变了而界面不动, 正是 P6 要修的病。
    """
    global _base_font_size
    _base_font_size = max(10, min(24, size))
    refresh_px_fonts()


def get_base_font_size() -> int:
    """获取当前基础字体大小"""
    return _base_font_size


def FONTS():
    """动态返回字体配置（根据基础字体大小缩放）"""
    base = _base_font_size
    scale = base / _dt.DESIGN_BASE_PX
    return {
        "sizes": {
            "h1": f"{int(22 * scale)}px",
            "h2": f"{int(16 * scale)}px",
            "md": f"{int(14 * scale)}px",
            "base": f"{base}px",
            "sm": f"{int(12 * scale)}px",
            "xs": f"{int(11 * scale)}px",
            "xxs": f"{int(10 * scale)}px",
        },
        "weights": {
            "bold": "700",
            "semibold": "600",
            "medium": "500",
            "normal": "400",
        },
    }


def font_sizes():
    """旧 API — 返回当前字体大小配置"""
    return FONTS()["sizes"]


def apply_font_size(size: int):
    """应用字体大小（10-24px）"""
    set_base_font_size(size)


def get_common_styles():
    """旧 API — 返回通用样式"""
    t = _current
    return f"""
        QWidget {{ color: {t.text_primary}; }}
        QToolTip {{
            background: {t.bg_card};
            color: {t.text_primary};
            border: 1px solid {t.primary};
            padding: 4px 8px;
        }}
    """


def get_tooltip_styles():
    """旧 API — 返回 tooltip 样式"""
    t = _current
    return f"""
        QToolTip {{
            background: {t.bg_card};
            color: {t.text_primary};
            border: 1px solid {t.primary};
            padding: 4px 8px;
            border-radius: 6px;
        }}
    """
