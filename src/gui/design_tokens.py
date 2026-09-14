"""设计令牌层 — 深空玻璃重设计（纯数据, 无 Qt 依赖）

规格来源: docs/superpowers/specs/2026-09-10-ui-redesign-design.md

颜色格式契约（消费方必读）:
  - "#RRGGBB"  → 可交给 QColor / 需要具体色的场景
  - "rgba(...)" → 仅用于 QSS 字符串插值; QColor("rgba(...)") 无效且不报错,
    直接使用会静默画成黑色。需要带 alpha 的 QColor 时, 用 styles.color_alpha()
    从 #hex 主色派生。
  - 常量容器(BASES/ACCENTS/RADIUS/FONT_SIZES)为只读(MappingProxyType),
    禁止就地修改。
  卡片阴影不纳入令牌: 深色卡片无阴影(靠边框), 浅色卡片微影
  0 2px 8px rgba(30,40,90,0.06) —— 见 spec §3.2/§3.4。
"""
import math
import re as _re
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

__all__ = ["BasePalette", "PersonaAccent", "DARK_BASE", "LIGHT_BASE",
           "BASES", "ACCENTS", "RADIUS", "SPACING", "FONT_SIZES",
           "BUBBLE_ME_ANGLE", "BG_ANGLE", "EMPHASIS_TEXT",
           "gradient_line", "bg_gradient_line",
           "relative_luminance", "contrast_ratio", "resolve_accent", "resolve",
           "DEFAULT_PERSONA", "DEFAULT_MODE", "scaled_px", "DESIGN_BASE_PX"]


@dataclass(frozen=True)
class BasePalette:
    """主题底座（深/浅两套）"""
    bg_start: str
    bg_end: str
    bg_card: str          # surface: 卡片/气泡底
    bg_hover: str         # surface.hi
    bg_input: str
    overlay_bg: str       # 抽屉/浮层底
    overlay_shadow: str
    # 页面容器层(抽屉内承载卡片的那一层, 比卡片低一档) —— spec 称 surface.lo。
    # 注意别与 spec 的 `surface` 混淆: 那个对应本类的 bg_card(卡片底)。
    # 深色取与 bg_card 同值: 半透明白纱靠逐层叠加自然提亮, 无需另设值(零回归);
    # 浅色必须另给一个比 #ffffff 暗一档的值, 否则容器与卡片同色, 卡片只剩边框可辨。
    bg_container: str
    text_primary: str
    text_secondary: str
    text_hint: str
    border: str
    border_soft: str
    scrollbar_bg: str
    scrollbar_thumb: str
    error: str
    success: str
    warning: str


@dataclass(frozen=True)
class PersonaAccent:
    """角色专属色（切换角色时全 UI 联动的部分）"""
    key: str
    label: str
    primary: str              # 深色模式主点缀色
    primary_glow: str         # 柔光（低透明度的 primary）; 为深色模式设计 —— 浅色模式如需光斑由 P2 从 light_primary 派生(暂不单设字段)
    light_primary: str        # 浅色模式加深版（对比度保障）
    secondary: str            # 次级点缀（挑染/眼部色等）
    tertiary: Optional[str]   # 第三色（金微线/星点等，可空）
    bubble_me_stops: Tuple[str, str]       # 用户气泡 130° 渐变
    bubble_me_text: str                     # 气泡文字色
    emphasis_stops: Tuple[str, str]         # 强调件（按钮/徽记）渐变
    bg_override: Optional[Tuple[str, str]]  # 底色变体（仅普瑞赛斯；仅深色模式生效，浅色忽略）
    light_bubble_me_stops: Tuple[str, str]
    light_emphasis_stops: Tuple[str, str]


# ── 深色底座（spec §3.1）──
DARK_BASE = BasePalette(
    bg_start="#0b0f16", bg_end="#151c2c",
    bg_card="rgba(255,255,255,0.06)", bg_hover="rgba(255,255,255,0.10)",
    bg_input="rgba(255,255,255,0.06)",
    overlay_bg="#0d1117", overlay_shadow="rgba(0,0,0,0.40)",
    bg_container="rgba(255,255,255,0.06)",   # = bg_card, 保持深色逐像素不变
    text_primary="#e6edf3", text_secondary="#b6c2cf", text_hint="#8b949e",
    border="rgba(255,255,255,0.12)", border_soft="rgba(255,255,255,0.08)",
    scrollbar_bg="rgba(255,255,255,0.04)", scrollbar_thumb="rgba(255,255,255,0.16)",
    error="#ff5f72", success="#3fd08a", warning="#e8b34b",
)

# ── 浅色底座（spec §3.2）──
LIGHT_BASE = BasePalette(
    bg_start="#f2f4f9", bg_end="#e9ecf5",
    bg_card="#ffffff", bg_hover="#f4f6fb",
    bg_input="#f2f3f8",
    # P2-3c: 抽屉底必须比卡片(bg_card=#ffffff)暗一档, 否则卡片只剩 1px 边框可辨。
    # 抬升阶梯: 画布 bg_start #f2f4f9 < 抽屉 overlay_bg #f7f8fc < 卡片 #ffffff
    overlay_bg="#f7f8fc", overlay_shadow="rgba(30,40,90,0.16)",
    bg_container="#f7f8fc",             # 与抽屉同档, 但比卡片 #ffffff 暗 → 卡片浮起
    text_primary="#23272f", text_secondary="#4b5563", text_hint="#7a8698",
    border="#e3e7f0", border_soft="#eceff5",
    scrollbar_bg="#eef0f6", scrollbar_thumb="#c9cfdb",
    error="#d93a52", success="#1e9e63", warning="#b97f18",
)

BASES: Mapping[str, BasePalette] = MappingProxyType({"dark": DARK_BASE, "light": LIGHT_BASE})

# ── 角色专属色（spec §2.1, 经用户逐角色确认）──
ACCENTS: Mapping[str, PersonaAccent] = MappingProxyType({
    "silver_wolf": PersonaAccent(
        key="silver_wolf", label="银狼",
        primary="#6f7bff", primary_glow="rgba(111,123,255,0.25)",
        light_primary="#4f5bd5",
        secondary="#4dd2ff", tertiary="#e2e8f0",
        bubble_me_stops=("#4a3fd0", "#6f7bff"), bubble_me_text="#ffffff",
        emphasis_stops=("#6f7bff", "#9fa8ff"),
        bg_override=None,
        light_bubble_me_stops=("#4f5bd5", "#7b6ff0"),
        light_emphasis_stops=("#4f5bd5", "#8a7cf0"),
    ),
    "flare": PersonaAccent(
        key="flare", label="流萤",
        primary="#2ee6d6", primary_glow="rgba(46,230,214,0.22)",
        light_primary="#0d9589",   # 对比度修正: 对 bg_card/bg_start/bg_end 3.70/3.36/3.13 (原 #0e9d90 对 bg_end 仅 2.85)
        secondary="#d0b070", tertiary=None,
        bubble_me_stops=("#1f8f86", "#3fc9b8"), bubble_me_text="#03221f",
        emphasis_stops=("#2ee6d6", "#e9f8f5"),
        bg_override=None,
        light_bubble_me_stops=("#18a99c", "#5fd8cb"),
        light_emphasis_stops=("#0d9589", "#8fe8dd"),   # 起点与 light_primary 同步(三锚点 3.70/3.36/3.13); 原 #0e9d90 对 bg_end 仅 2.85
    ),
    "kelsier": PersonaAccent(
        key="kelsier", label="凯尔希",
        primary="#b9c2c9", primary_glow="rgba(185,194,201,0.22)",
        light_primary="#7b8692",   # 对比度修正: 对 bg_card/bg_start/bg_end 3.71/3.37/3.14 (原 #86929f 对 bg_end 仅 2.68, 仅白底达标)
        secondary="#2fae7a", tertiary="#c9a961",
        bubble_me_stops=("#4a5a63", "#7d8f99"), bubble_me_text="#ffffff",
        emphasis_stops=("#8b98a5", "#c9d2d9"),
        bg_override=None,
        light_bubble_me_stops=("#5f6f7a", "#7b8a97"),   # 对比度修正: 亮端压暗(亮度<=0.30), 原 #93a2ae 对白字仅 2.62
        light_emphasis_stops=("#5f6f7a", "#86929f"),   # 浅色加深版(原 #8b98a5 对白底仅 2.94 不达标)
    ),
    "puresis": PersonaAccent(
        key="puresis", label="普瑞赛斯",
        primary="#a98cf0", primary_glow="rgba(169,140,240,0.25)",
        light_primary="#6a48c8",
        secondary="#ffffff", tertiary=None,
        # 气泡亮端压暗(亮度<=0.30, 保持色相): 原 #a98cf0 对白字仅 2.73
        bubble_me_stops=("#5b3fb0", "#8f6fd8"), bubble_me_text="#ffffff",
        emphasis_stops=("#a98cf0", "#ffffff"),
        bg_override=("#0d0820", "#171034"),
        light_bubble_me_stops=("#6a48c8", "#8f6fd8"),
        light_emphasis_stops=("#6a48c8", "#c9b6ff"),
    ),
})

# ── 形状常量（spec §3.4）──
BUBBLE_ME_ANGLE = 130    # 用户气泡渐变角度(消费方: glass_decor.glass_qss → gradient_line)
# 主底渐变角度。⚠️ 这个值原先写着 140(对应 spec §3.1 那句 `linear-gradient(140deg,…)`),
# 但**没有任何消费方** —— 渲染在 main_window._apply_window_base 里硬写竖直, 而唯一的
# "门禁"是 `assert BG_ANGLE == 140`(常量对常量, 结构上断不出没人用)。于是那句"唯一真相源"
# 是假的, 且一直绿着。P5 裁决(用户拍板): **竖直**才是既定方向(实现、像素门禁、验收都是它),
# 所以把值改成 180 追认竖直、并让渲染**真的读它**(见 bg_gradient_line), spec §3.1/§3.2 同步更正。
# 消费门禁: tests/test_chat_theme_switch.py 的两条(拨动本常量, 断表跟不跟、像素转不转轴)。
BG_ANGLE = 180
EMPHASIS_TEXT = "#0b0f16"  # 强调件(渐变徽记)文字色: 浅端 >=3.0(实测最低5.69); 全停靠点最低 3.08(普瑞赛斯浅色 #6a48c8)
RADIUS = MappingProxyType({"card": 12, "bubble": 14, "bubble_tail": 4, "button": 9, "input": 9, "drawer": 16})
SPACING = (4, 8, 12, 16, 24, 32)
FONT_SIZES = MappingProxyType({"body": 15, "sub": 13, "hint": 11})

# 设计稿基准(px) —— 全部字号换算的唯一基准常数。user base == 它时, 缩放是恒等
# 映射(设计值即像素值), 故既有 13px 契约零漂移。此前这个 13 散在 styles 的
# 两处 /13.0、FONTS()、glass_decor 的 round(13*scale)、apply_glass 的 /13 与
# 测试里 —— "一处来源"的任务里最不该有副本的就是它(P3C-2d 收拢)。
DESIGN_BASE_PX = 13


# ── 字号换算（纯 stdlib, 无 Qt）──
def scaled_px(px: int, base: int) -> int:
    """设计值 → 实际像素: 按用户字体设置相对 DESIGN_BASE_PX 线性缩放, 下限 8。

    只做整数像素, 不走 pt —— 本机 logicalDotsPerInch=120(125% 缩放)时 pt 会被
    ×1.667(而非设计稿假设的 ×1.333), 而 QSS 的 px 不受影响。同一屏上"契约用 px
    + 旧代码用 pt"必然错位(P3C-2 实测: 用户气泡 13px[QSS] / AI 气泡 ≈24px
    [markdown HTML 的 px] / 时间戳 ≈26px[QFont 的 pt] —— 三套尺子)。

    base == DESIGN_BASE_PX 时恒等返回设计值, 故既有 13px 契约零漂移。

    两处已知的量尺差异(审查登记 M3, 收口时统一):
      ① 本函数用 round(), 而 pt 口径的 sans_font/mono_font 用 int() 截断 ——
         非整数倍档位下两条路径会差 1px;
      ② round() 是银行家舍入(round-half-even): 恰好 .5 时向偶数取整。当前
         FONT_SIZES 的 13/11/15 与头像字形的 8 在 base 10~24 全档都不会落到 .5,
         所以暂时无害; 新增非整数设计值时要留意。
    """
    return max(8, round(px * base / DESIGN_BASE_PX))


# ── 气泡度量（spec §5, 纯 stdlib 无 Qt）──
# AI 气泡描边 = 角色色 22% 透明
AI_BUBBLE_BORDER_ALPHA = 0.22


def gradient_line(angle_deg: float) -> tuple:
    """CSS 角度 → QSS qlineargradient 的单位坐标 (x1, y1, x2, y2)

    CSS 约定: 0° 指向上方, 顺时针为正。Qt 的 y 轴向下, 故方向的 y 分量取负
    (等价于取 CSS 角度的负值 —— 但直接按分量算更直白, 免得多一次换算)。
    取过中心、两端各 0.5 单位的线段: 包围盒是单位正方形, 这足以表达方向,
    与 CSS 那种"按包围盒对角线放大到恰好覆盖四角"的取法在视觉上一致。

    纯 stdlib, 无 Qt。

    名字原为 `bubble_gradient_line`, 角度走默认参数(= BUBBLE_ME_ANGLE)。P5 改名:
    主底也用上了它, 而一个叫 "bubble" 的函数去画窗口背景, 正是"名不副实"那一类
    —— `BG_ANGLE` 就是这么烂掉的(注释说着一件事, 行为是另一件, 没人发现)。
    **角度改成必传**: 每个消费方都得点名自己那个常量, 免得又出现"这个默认值是谁的"。
    """
    rad = math.radians(angle_deg)
    dx, dy = math.sin(rad), -math.cos(rad)
    return (round(0.5 - dx / 2, 4), round(0.5 - dy / 2, 4),
            round(0.5 + dx / 2, 4), round(0.5 + dy / 2, 4))


def bg_gradient_line() -> tuple:
    """主底渐变的 QSS 坐标 —— `BG_ANGLE` **唯一**的消费口

    每次调用现读模块级 `BG_ANGLE`(不烘进默认参数), 于是门禁能把常量拨到别的角度、
    断言渲染真的跟着走 —— 那是"断取值来源"唯一可行的做法: 值比对分辨不出
    "读了常量"与"硬写了一串恰好相同的数"(竖直 180° 曾经两者逐字节相同)。
    """
    return gradient_line(BG_ANGLE)


# ── 对比度工具（WCAG 2.1, 供门禁测试与 P2 消费方复用）──
def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


_HEX6 = _re.compile(r"#[0-9a-fA-F]{6}")


def _hex_rgb(hex_color: str) -> Tuple[float, float, float]:
    if not _HEX6.fullmatch(hex_color):
        raise ValueError(f"仅支持 #RRGGBB 格式: {hex_color!r}")
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255)


def relative_luminance(hex_color: str) -> float:
    """WCAG 相对亮度(输入须为 #RRGGBB, 否则 ValueError)"""
    r, g, b = (_srgb_to_linear(c) for c in _hex_rgb(hex_color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """WCAG 对比度, 1.0 ~ 21.0"""
    la, lb = relative_luminance(hex_a), relative_luminance(hex_b)
    lo, hi = min(la, lb), max(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# ── 主题合成（P1-3: 供 GUI 侧按 角色 x 模式 取最终令牌）──
DEFAULT_PERSONA = "silver_wolf"
DEFAULT_MODE = "dark"


def resolve_accent(key_or_label: str) -> PersonaAccent:
    """接受 slug(silver_wolf/…) 或中文显示名(银狼/…); 均未命中回落默认角色。

    项目存在两套 id 空间(GUI 侧流动中文名, 语音侧流 slug), 容错收在这一个边界上。
    """
    if isinstance(key_or_label, str) and key_or_label in ACCENTS:
        return ACCENTS[key_or_label]
    for accent in ACCENTS.values():
        if accent.label == key_or_label:
            return accent
    return ACCENTS[DEFAULT_PERSONA]


def resolve(persona_key: str, mode: str) -> dict:
    """合成最终令牌: 底座字段 + 角色点缀字段(按模式挑选), 非法输入回落默认"""
    accent = resolve_accent(persona_key)
    mode_key = mode if isinstance(mode, str) and mode in BASES else DEFAULT_MODE
    base = BASES[mode_key]
    is_light = base is LIGHT_BASE
    bg_start, bg_end = base.bg_start, base.bg_end
    if accent.bg_override and not is_light:
        bg_start, bg_end = accent.bg_override
    return {
        "persona": accent.key, "mode": mode_key,
        "label": accent.label,
        # 底座
        "bg_start": bg_start, "bg_end": bg_end,
        "bg_card": base.bg_card, "bg_hover": base.bg_hover, "bg_input": base.bg_input,
        "overlay_bg": base.overlay_bg, "overlay_shadow": base.overlay_shadow,
        "bg_container": base.bg_container,
        "text_primary": base.text_primary, "text_secondary": base.text_secondary,
        "text_hint": base.text_hint,
        "border": base.border, "border_soft": base.border_soft,
        "scrollbar_bg": base.scrollbar_bg, "scrollbar_thumb": base.scrollbar_thumb,
        "error": base.error, "success": base.success, "warning": base.warning,
        # 角色点缀
        "primary": accent.light_primary if is_light else accent.primary,
        "primary_glow": accent.primary_glow,
        "secondary": accent.secondary, "tertiary": accent.tertiary,
        "bubble_me_stops": accent.light_bubble_me_stops if is_light else accent.bubble_me_stops,
        "bubble_me_text": accent.bubble_me_text,
        "emphasis_stops": accent.light_emphasis_stops if is_light else accent.emphasis_stops,
        "emphasis_text": EMPHASIS_TEXT,
        # 形状
        "radius": RADIUS, "spacing": SPACING, "font_sizes": FONT_SIZES,
    }
