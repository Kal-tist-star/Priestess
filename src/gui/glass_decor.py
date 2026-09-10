"""玻璃组件样式合成器 — 从令牌层生成 QSS(选择器契约见下)

Qt 无真毛玻璃: 半透明面 + 细边框 + 圆角 + 渐变即为"玻璃"实现口径。
所有色值来自 styles.resolved_tokens(), 本模块不得硬编码色值。
控件认领样式: setObjectName("GlassCard") 等。

选择器契约(OBJECT_NAMES, P3 复用):
  GlassCard         卡片/分组容器
  GlassSectionTitle 分组标题
  GlassPrimaryBtn   主按钮(角色色)
  GlassSecondaryBtn 次按钮
  GlassInput        输入框(placeholder 色由 P2-3 经 QPalette 设置, QSS 无法表达)
  GlassSwitch       勾选框/开关
  GlassTab          QTabWidget(QTabWidget.setObjectName + QSS 里 #GlassTab::pane / QTabBar)
  GlassScroll       滚动容器(QScrollArea 等)
"""
OBJECT_NAMES = ("GlassCard", "GlassSectionTitle", "GlassPrimaryBtn",
                "GlassSecondaryBtn", "GlassInput", "GlassSwitch",
                "GlassTab", "GlassScroll")


def _rgba_from_hex(hex_color: str, alpha: float) -> str:
    """#RRGGBB → rgba(r,g,b,alpha); 供浅色光斑/半透明描边派生使用"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def glass_qss(t: dict) -> str:
    """按令牌合成整页玻璃样式表。t = styles.resolved_tokens()"""
    p = t["primary"]                    # 角色主色(已按模式折叠)
    r = t["radius"]
    # 浅色模式的光斑从"已折叠的 primary(即 light_primary)"派生(P1 指派);
    # 深色模式保持令牌原值, 零回归。
    # 浅色光斑上限实测(b725562 后, 对 bg_card): flare 0.17 / kelsier 0.19,
    # 取 0.10 留余量并保持可见
    glow = t["primary_glow"] if t["mode"] == "dark" else _rgba_from_hex(p, 0.10)
    return f"""
/* ── 卡片/分组 ── */
#GlassCard {{
    background: {t['bg_card']};
    border: 1px solid {t['border']};
    border-radius: {r['card']}px;
}}
#GlassSectionTitle {{
    color: {t['text_primary']};
    background: transparent;
    padding: 2px 0;
}}
/* ── 按钮 ── */
#GlassPrimaryBtn {{
    background: {glow};
    color: {p};
    border: 1px solid {p};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassPrimaryBtn:hover {{ background: {p}; color: {t['emphasis_text']}; }}
#GlassSecondaryBtn {{
    background: {t['bg_hover']};
    color: {t['text_secondary']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassSecondaryBtn:hover {{ color: {t['text_primary']}; }}
/* ── 输入 ── */
#GlassInput {{
    background: {t['bg_input']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    border-radius: {r['input']}px;
    padding: 7px 10px;
    selection-background-color: {p};
}}
#GlassInput:focus {{ border: 1px solid {p}; }}
/* ── 开关(勾选框即轻量开关) ── */
#GlassSwitch {{ color: {t['text_primary']}; spacing: 8px; }}
#GlassSwitch::indicator {{
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid {t['border']};
    background: {t['bg_input']};
}}
#GlassSwitch::indicator:checked {{ background: {p}; border: 1px solid {p}; }}
/* ── 页签 ── */
#GlassTab::pane {{ border: 1px solid {t['border_soft']}; border-radius: {r['card']}px; }}
#GlassTab QTabBar::tab {{
    color: {t['text_secondary']};
    background: transparent;
    padding: 6px 14px;
    border-bottom: 2px solid transparent;
}}
#GlassTab QTabBar::tab:selected {{ color: {p}; border-bottom: 2px solid {p}; }}
/* ── 滚动条 ── */
#GlassScroll QScrollBar:vertical {{
    background: {t['scrollbar_bg']}; width: 8px; border-radius: 4px;
}}
#GlassScroll QScrollBar::handle:vertical {{
    background: {t['scrollbar_thumb']}; border-radius: 4px; min-height: 24px;
}}
#GlassScroll QScrollBar::add-line, #GlassScroll QScrollBar::sub-line {{ height: 0; }}
"""


def apply_glass(widget):
    """给控件(或其子树)施加玻璃样式; 每次调用按当前角色×模式令牌刷新。
    placeholder 色经 QPalette 逐输入控件下发(本 Qt 版本 palette 不跨层继承)。"""
    from PyQt5.QtGui import QColor, QPalette
    from PyQt5.QtWidgets import QLineEdit, QTextEdit
    from . import styles as _styles
    t = _styles.resolved_tokens()
    widget.setStyleSheet(glass_qss(t))
    for cls in (QLineEdit, QTextEdit):
        for w in widget.findChildren(cls):
            # 先逼出 QSS 首次 polish(它会按 color 规则重算 palette), 否则 show() 时
            # 的首次 polish 会把下发值冲回 "Text 50% alpha" 派生默认
            w.ensurePolished()
            pal = w.palette()
            pal.setColor(QPalette.PlaceholderText, QColor(t["text_hint"]))
            w.setPalette(pal)
