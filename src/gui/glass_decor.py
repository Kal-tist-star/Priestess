"""玻璃组件样式合成器 — 从令牌层生成 QSS(选择器契约见下)

Qt 无真毛玻璃: 半透明面 + 细边框 + 圆角 + 渐变即为"玻璃"实现口径。
所有色值来自 styles.resolved_tokens(), 本模块不得硬编码色值。
控件认领样式: setObjectName("GlassCard") 等。

选择器契约(OBJECT_NAMES, P3 复用):
  GlassCard         卡片/分组容器
  GlassSectionTitle 分组标题
  GlassPrimaryBtn   主按钮(角色色)
  GlassSecondaryBtn 次按钮
  GlassInput        输入框(含 placeholder 说明: 用 text_hint 色, 见 QSS)
  GlassSwitch       勾选框/开关
  GlassTab          QTabWidget(QTabWidget.setObjectName + QSS 里 #GlassTab::pane / QTabBar)
  GlassScroll       滚动容器(QScrollArea 等)
"""
from . import design_tokens as _dt

OBJECT_NAMES = ("GlassCard", "GlassSectionTitle", "GlassPrimaryBtn",
                "GlassSecondaryBtn", "GlassInput", "GlassSwitch",
                "GlassTab", "GlassScroll")


def glass_qss(t: dict) -> str:
    """按令牌合成整页玻璃样式表。t = styles.resolved_tokens()"""
    p = t["primary"]                    # 角色主色(已按模式折叠)
    r = t["radius"]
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
    background: {t['primary_glow']};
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
    """给控件(或其子树)施加玻璃样式; 每次调用按当前角色×模式令牌刷新"""
    from . import styles as _styles
    widget.setStyleSheet(glass_qss(_styles.resolved_tokens()))
