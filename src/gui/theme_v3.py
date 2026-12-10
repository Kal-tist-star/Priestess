"""视觉语言 v3「台面」— QSS 合成器（唯一出口）

锚：像 Telegram Desktop 的对话页叠在 Linear 的侧栏上 —— 密、静、单色高对比。
反：不像 AI 陪伴落地页 —— 不要星空、不要玻璃、不要渐变、不要光晕、不要 emoji 图标。

冻结的约束（本文件不出现表外数值）：
  间距   8 基数：4 / 8 / 12 / 16 / 24 / 32 / 48
  字阶   1.2：11 / 13 / 15 / 18 / 24
  圆角   8（控件）/ 10（卡片、气泡）
  阴影   0 级 —— 深色靠 1px 边框分界，浅色靠底色差，不画投影
  动效   120 / 200 / 320 ms，ease-out
  主色   只出现在：发送键、选中态、用户气泡、进度。其余全中性。

层级只由字号、字重、空间建立。颜色是第四顺位 —— 所以正文一律 text_primary，
不要给标题上角色色（那会让整屏同时有三个"最响"的东西）。
"""

from __future__ import annotations

from .design_tokens import DESIGN_BASE_PX, scaled_px

__all__ = ["build_qss", "titlebar_qss", "persona_header_qss",
           "persona_header_text_styles", "MENU_QSS"]


def _rgba(hex_color: str, alpha: float) -> str:
    """#RRGGBB → rgba(r,g,b,a)。QSS 只认这种形式。"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha:g})"


def _solid(t: dict) -> str:
    """实心填充色（发送键 / 用户气泡）：角色色的暗端，白字对比 >= 4.5"""
    return t["bubble_me_stops"][0]


def _solid_hover(t: dict) -> str:
    """实心件的 hover 态。

    v3 的气泡/发送键是**两端同色**的实心块，所以 bubble_me_stops[1] 与 [0]
    逐字节相同 —— 直接取它做 hover 等于没有反馈（子代理 B 实测五角色全中）。
    这里对同色情况朝白提 **5%**：肉眼能看出"指针按上去了"，又不把白字对比
    拉破（8% 时 flare 掉到 4.45 / dafeiyu 4.49，刚好踩线；5% 后最低 4.62）。
    """
    stops = t["bubble_me_stops"]
    if stops[0] != stops[1]:
        return stops[1]
    h = stops[0].lstrip("#")
    rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    f = 0.05
    return "#%02X%02X%02X" % tuple(round(c + (255 - c) * f) for c in rgb)


def build_qss(t: dict, scale: float = 1.0) -> str:
    """按令牌合成整页样式表。t = styles.resolved_tokens()

    契约名与 v2 逐条对齐（OBJECT_NAMES / CONTAINER_NAMES 不变）——
    换的是配方，不是接线：任何控件都不需要改 objectName。
    """
    p = t["primary"]                       # 角色主色（按模式折叠）
    solid = _solid(t)                      # 实心填充
    solid_hi = _solid_hover(t)             # 实心填充 hover
    on_solid = t["bubble_me_text"]         # 实心上的文字
    r = t["radius"]
    base_px = round(DESIGN_BASE_PX * scale)
    body_px = scaled_px(t["font_sizes"]["body"], base_px)
    sub_px = scaled_px(t["font_sizes"]["sub"], base_px)
    hint_px = scaled_px(t["font_sizes"]["hint"], base_px)
    accent_soft = _rgba(p, 0.14)           # 选中底：14% 角色色，不再是"光斑"
    accent_line = _rgba(p, 0.55)

    return f"""
/* ══ 抽屉 / 浮层容器 ══════════════════════════════════════════════
   覆盖在聊天区之上，必须不透明（半透明会让下层气泡透上来压字）。 */
QWidget#settingsPanel {{
    background: {t['overlay_bg']};
    border-left: 1px solid {t['border']};
}}
#panelHeader {{
    background: {t['bg_container']};
    border-bottom: 1px solid {t['border_soft']};
}}
#GlassDrawerSurface {{
    background: {t['overlay_bg']};
    border-right: 1px solid {t['border']};
}}

/* ══ 表面 ════════════════════════════════════════════════════════
   两级：容器（页面底）< 卡片（内容块）。只差一档明度 + 一条 1px 边。 */
#GlassSurface {{
    background: {t['bg_container']};
    border: 1px solid {t['border_soft']};
    border-radius: {r['card']}px;
}}
#GlassCard {{
    background: {t['bg_card']};
    border: 1px solid {t['border_soft']};
    border-radius: {r['card']}px;
}}
#GlassSectionTitle {{
    color: {t['text_primary']};
    background: transparent;
    font-size: {sub_px}px;
    font-weight: 600;
    padding: 2px 0;
}}
#GlassSectionTitle[memoryTitle="true"] {{
    font-size: {scaled_px(t['font_sizes']['title'], base_px)}px;
}}
#GlassSettingHint {{
    color: {t['text_secondary']};
    background: transparent;
    font-size: {sub_px}px;
}}
/* 多桥状态条：陈述事实，不抢注意力（2026-11-03） */
#QqBridgeSummary {{
    color: {t['text_hint']};
    background: {t['bg_container']};
    border-bottom: 1px solid {t['border_soft']};
    font-size: {hint_px}px;
    letter-spacing: 0.2px;
}}
/* 角色卡上的「接上 QQ」（2026-11-03）：尺寸跟卡内小字走，靠底色区分三态。
   没配 = 描边（可有可无）；已配未连 = 实心角色色；在线 = 低调的 accent 底。 */
#PersonaCardQq {{
    background: transparent;
    color: {t['text_secondary']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    padding: 3px 8px;
    /* 字号不在这里写：`apply_px_font` 是唯一入口（QSS 的 font-size 会把
       QFont 的 pixelSize 钉死在构造那一刻，改设置到不了它）。 */
    min-width: 34px;
}}
#PersonaCardQq:hover {{
    background: {t['bg_hover']};
    color: {t['text_primary']};
    border-color: {t['border']};
}}
#PersonaCardQq[qqState="ready"] {{
    background: transparent;
    color: {p};
    border: 1px solid {accent_line};
}}
#PersonaCardQq[qqState="ready"]:hover {{
    background: {accent_soft};
    color: {p};
}}
#PersonaCardQq[qqState="online"] {{
    background: {accent_soft};
    color: {p};
    border: 1px solid {accent_line};
}}
#PersonaCardQq[qqState="busy"] {{
    color: {t['text_hint']};
    border: 1px solid {t['border_soft']};
}}

/* ══ 消息 ════════════════════════════════════════════════════════
   用户 = 实心角色色（白字）；AI = 卡片底 + 边框。
   没有渐变、没有尖角、没有描边装饰 —— 气泡靠"底色反转"区分说话人。 */
#GlassUserBubble {{
    background: {solid};
    color: {on_solid};
    border: none;
    border-radius: {r['bubble']}px;
    padding: 9px 13px;
    font-size: {body_px}px;
}}
#GlassAiBubble {{
    background: {t['bg_card']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    border-radius: {r['bubble']}px;
    padding: 10px 14px;
    font-size: {body_px}px;
}}
#GlassBubbleTime {{
    color: {t['text_secondary']};
    background: transparent;
    border: none;
    font-size: {hint_px}px;
}}

/* ══ 按钮 ════════════════════════════════════════════════════════ */
#GlassPrimaryBtn {{
    background: {solid};
    color: {on_solid};
    border: none;
    border-radius: {r['button']}px;
    padding: 7px 16px;
    font-size: {sub_px}px;
}}
#GlassPrimaryBtn:hover {{ background: {solid_hi}; }}
#GlassSecondaryBtn {{
    background: transparent;
    color: {t['text_secondary']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    padding: 7px 16px;
    font-size: {sub_px}px;
}}
#GlassSecondaryBtn:hover {{
    color: {t['text_primary']};
    border-color: {t['text_hint']};
}}

/* ══ 输入 ════════════════════════════════════════════════════════ */
#GlassInput {{
    background: {t['bg_input']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    border-radius: {r['input']}px;
    padding: 9px 12px;
    font-size: {body_px}px;
    selection-background-color: {solid};
    selection-color: {on_solid};
}}
#GlassInput:focus {{ border-color: {p}; }}
#GlassInput QAbstractItemView {{
    background: {t['bg_card']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    selection-background-color: {solid};
    selection-color: {on_solid};
    outline: 0;
}}

/* 输入条：贴在会话底边的一条，只有顶缘分隔线 */
#inputContainer {{
    background: {t['bg_container']};
    border-top: 1px solid {t['border_soft']};
}}

/* 工具键：平时是幽灵键，hover 才出现底 */
#GlassIconBtn {{
    background: transparent;
    color: {t['text_hint']};
    border: none;
    border-radius: {r['button']}px;
    font-size: {sub_px}px;
}}
#GlassIconBtn:hover {{
    background: {t['bg_hover']};
    color: {t['text_primary']};
}}
#GlassIconBtn:checked {{
    background: {accent_soft};
    color: {p};
}}

#GlassSendBtn {{
    background: {solid};
    color: {on_solid};
    border: none;
    border-radius: {r['button']}px;
    font-size: {sub_px}px;
    font-weight: 600;
}}
#GlassSendBtn:hover {{ background: {solid_hi}; }}

#GlassInputHint {{
    color: {t['text_hint']};
    background: transparent;
    border: none;
    font-size: {hint_px}px;
}}
#GlassInputHint[over="true"] {{ color: {t['error']}; }}

#GlassCallStatus, #GlassThinkingLabel {{
    color: {p};
    background: transparent;
    border: none;
    font-size: {sub_px}px;
    font-weight: 700;
}}
#GlassStopBtn {{
    background: transparent;
    color: {t['error']};
    border: 1px solid {_rgba(t['error'], 0.45)};
    border-radius: {r['button']}px;
    padding: 5px 14px;
    font-size: {sub_px}px;
    font-weight: 700;
}}
#GlassStopBtn:hover {{ background: {_rgba(t['error'], 0.10)}; }}
#GlassStopBtn:pressed {{ background: {_rgba(t['error'], 0.18)}; }}

/* ══ 开关 / 页签 ═════════════════════════════════════════════════ */
#GlassSwitch {{ color: {t['text_primary']}; spacing: 8px; font-size: {sub_px}px; }}
#GlassSwitch::indicator {{
    width: 16px; height: 16px;
    border-radius: 4px;
    border: 1px solid {t['border']};
    background: {t['bg_input']};
}}
#GlassSwitch::indicator:checked {{
    background: {solid};
    border: 1px solid {solid};
}}
#GlassTab::pane {{ border: none; border-top: 1px solid {t['border_soft']}; }}
#GlassTab QTabBar::tab {{
    color: {t['text_secondary']};
    background: transparent;
    padding: 8px 14px;
    border-bottom: 2px solid transparent;
    font-size: {sub_px}px;
}}
#GlassTab QTabBar::tab:hover {{ color: {t['text_primary']}; }}
#GlassTab QTabBar::tab:selected {{
    color: {t['text_primary']};
    border-bottom: 2px solid {p};
}}

/* ══ 导航列表 ════════════════════════════════════════════════════ */
#GlassNav {{
    background: transparent;
    border: none;
    outline: 0;
}}
#GlassNav::item {{
    color: {t['text_secondary']};
    padding: 9px 12px;
    border-radius: {r['button']}px;
    font-size: {sub_px}px;
}}
#GlassNav::item:hover {{ color: {t['text_primary']}; background: {t['bg_hover']}; }}
#GlassNav::item:selected {{
    color: {t['text_primary']};
    background: {accent_soft};
}}
#GlassNav[memoryDirectory="true"]::item {{
    padding: 4px 8px;
}}

/* ══ 图标栏（Rail） ══════════════════════════════════════════════
   一条通高的窄栏，右侧 1px 分隔。选中态只有一块 14% 角色色底 + 角色色图标，
   没有左缘光条、没有外发光 —— 一屏只许有一个"亮"的东西。 */
#GlassRail {{
    background: {t['bg_container']};
    border: none;
    border-right: 1px solid {t['border_soft']};
}}
#GlassRailItem {{
    background: transparent;
    color: {t['text_secondary']};
    border: none;
    border-radius: {r['button']}px;
}}
#GlassRailItem:hover {{
    background: {t['bg_hover']};
    color: {t['text_primary']};
}}
#GlassRailItem:checked {{
    background: {accent_soft};
    color: {p};
}}
#GlassRailItem::menu-indicator {{ image: none; width: 0; }}

#GlassDrawerTitle {{
    color: {t['text_primary']};
    background: transparent;
    font-size: {sub_px}px;
    font-weight: 600;
}}

/* ══ 滑块 / 进度 ═════════════════════════════════════════════════ */
#GlassSlider::groove:horizontal {{
    height: 3px; background: {t['border']}; border-radius: 2px;
}}
#GlassSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -6px 0;
    background: {t['text_primary']}; border-radius: 7px;
}}
#GlassSlider::handle:horizontal:hover {{ background: {p}; }}
#GlassSlider::sub-page:horizontal {{ background: {p}; border-radius: 2px; }}
#GlassProgress {{
    background: {t['bg_input']};
    border: none;
    border-radius: 2px;
    height: 4px;
}}
#GlassProgress::chunk {{ background: {p}; border-radius: 2px; }}

/* ══ 滚动 ════════════════════════════════════════════════════════
   transparent 是硬要求：视口缺它会按调色板 Window 底画成白板。
   滚动条 8px、无箭头、只有一根细拇指 —— 它是背景，不该被看见。 */
#GlassScroll {{
    background: transparent;
    border: none;
    outline: 0;
}}
#GlassScroll QScrollBar:vertical {{
    background: transparent; width: 8px; margin: 2px 0;
}}
#GlassScroll QScrollBar::handle:vertical {{
    background: {t['scrollbar_thumb']};
    border-radius: 3px;
    min-height: 32px;
}}
#GlassScroll QScrollBar::handle:vertical:hover {{ background: {t['text_hint']}; }}
#GlassScroll QScrollBar::add-line, #GlassScroll QScrollBar::sub-line {{ height: 0; }}
#GlassScroll QScrollBar::add-page, #GlassScroll QScrollBar::sub-page {{ background: transparent; }}
"""


def titlebar_qss() -> str:
    """标题条：一条 38px 的静默栏。品牌字距撑开，其余全部 text_hint。"""
    from .styles import color_alpha, resolved_tokens
    tok = resolved_tokens()
    r = tok["radius"]["button"]
    return f"""
        QWidget#titleBar {{
            background: {tok['bg_container']};
            border-bottom: 1px solid {tok['border']};
        }}
        QLabel#titleBarLogo {{
            color: {tok['primary']};
            background: transparent;
            border: none;
        }}
        QLabel#titleBarTitle {{
            color: {tok['text_primary']};
            background: transparent;
            border: none;
            letter-spacing: 3px;
        }}
        QLabel#titleBarPersona {{
            color: {tok['text_hint']};
            background: transparent;
            border: none;
        }}
        QLabel#titleBarPersona {{ margin-left: 4px; }}
        QLabel#titleBarVersion {{
            color: {tok['text_hint']};
            background: transparent;
            border: none;
            padding-left: 2px;
        }}
        QPushButton#titleBarSettings,
        QPushButton#titleBarMin,
        QPushButton#titleBarClose {{
            background: transparent;
            color: {tok['text_hint']};
            border: none;
            border-radius: {r}px;
        }}
        QPushButton#titleBarSettings:hover {{
            color: {tok['text_primary']};
            background: {color_alpha(tok['text_primary'], 16)};
        }}
        QPushButton#titleBarMin:hover {{
            color: {tok['text_primary']};
            background: {color_alpha(tok['text_primary'], 16)};
        }}
        QPushButton#titleBarClose:hover {{
            color: "#ffffff";
            background: {tok['error']};
        }}
    """


def persona_header_qss() -> str:
    """角色头部：与标题条同一块底，只用一条底线收口。"""
    from .styles import resolved_tokens
    tok = resolved_tokens()
    return f"""
        QWidget#personaHeader {{
            background: {tok['bg_container']};
            border-bottom: 1px solid {tok['border']};
        }}
    """


#: 角色头部三条文字：(属性名, 令牌键, 附加声明)
PERSONA_HEADER_TEXT = (
    ("name", "text_primary", ""),
    ("desc", "text_secondary", ""),
    ("tagline", "text_hint", ""),
)


def persona_header_text_styles() -> dict:
    from .styles import resolved_tokens
    tok = resolved_tokens()
    return {role: (f"color: {tok[key]}; background: transparent; border: none;"
                   + (f" {extra}" if extra else ""))
            for role, key, extra in PERSONA_HEADER_TEXT}


#: 右键菜单：无圆角浮岛，只有一块实底 + 一条边
MENU_QSS = """
QMenu {
    background: %(menu_bg)s;
    color: %(text_primary)s;
    border: 1px solid %(border)s;
    border-radius: 8px;
    padding: 4px;
    font-size: %(menu_font_px)dpx;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 6px;
}
QMenu::item:selected {
    background: %(hover)s;
    color: %(text_primary)s;
}
QMenu::separator {
    height: 1px;
    background: %(border_soft)s;
    margin: 4px 8px;
}
"""
