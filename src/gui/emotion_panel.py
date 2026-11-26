"""情绪与身体状态面板 —— 她此刻是什么状态，以及"这一轮会怎么回"。

为什么要有这个面板
------------------
在接内稳态与行为档案之前，"她现在什么心情"这件事只有两种看法：翻
`data/memories/<persona>_mood.json`，或者凭聊天手感猜。前者不是给用户看的，
后者在参数接上之后**会骗人**：她可能心情不错（`reply_length` 1.3），但能量见底
（`vitality` 0.4），于是回复依然很短 —— 只看心情会以为链路坏了。

所以这个面板的第一目的不是"看看她的数值"，而是**把换算过程摆出来**：
左边是输入（心情 / 身体 / 驱力），右边是输出（这一轮的 token 上限、首字延迟、
长度提示）。看着两边能对上，才说明中间那段算对了。

v4（2026-10-31 定稿，设计稿 D:\\AI\\tmp\\prev\\panel_v4.html）
------------------
v3（竖版 660×700）能跑，但用户两次否掉（"太丑""没新鲜感"）。v4 定稿改了四件事：

1. **她出现在面板上** —— 左上圆形头像（人设色描边 + 淡光晕）。这是最大差别，
   数据挂在人身上而不是框里；
2. **顶部那句话是主视觉** —— 左侧竖线 + 关键词加粗，先说感觉再说数据；
3. **性格从六行横条改成六轴雷达** —— 横条只读得出大小，雷达读得出**形状**
   （"好奇和玩心顶出去、保护欲塌着"是个能记住的性格，六个百分比不是）；
4. **横版消掉空白** —— 760×396 分三列（她 / 数据 / 形状），竖版中间永远填不满。

保留的部分：四维仍是横条 + 设定点刻度（这里要比大小不是比形状）；疲劳用中性灰
不用蓝（它是"欠着的债"，不是"另一种能量"）。

口径（按项目规矩）
------------------
· 颜色一律走 `resolved_tokens()`，不写死色值 —— 换角色/换明暗要跟着变。
  例外是三个设计稿定稿色（`_SAYS_INK` / `_FATIGUE_GRAY` / `_LIVE_GREEN`）：
  它们是"这张图"的一部分而不是"当前主题"的一部分，有门禁钉着；
· 字体一律 `px_font_of()`（px 口径 + 登记），不自建 QFont；
· 令牌只能下标取（`t[key]`）—— `t.get` 会被
  `test_no_attribute_style_access_on_the_token_dict` 判红；
· 几何常量全部收在模块顶部：这一组值就是"用户点过头的那张图"，任何一个动了
  面板就不再是定稿 —— `tests/test_emotion_panel.py` 逐个钉着，改前先过用户。
"""

from __future__ import annotations

import math

from PyQt6.QtCore import Qt, QRectF, QPointF, QTimer
from PyQt6.QtGui import (
    QColor,
    QFontMetrics,
    QPainter,
    QPixmap,
    QPolygonF,
    QPen,
)
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QWidget

from .chat_widgets import AvatarLabel
from .dpi import circular_pixmap
from .styles import apply_px_font, px_font_of, resolved_tokens

__all__ = ["EmotionPanel"]

# ══ 定稿几何（v4，设计稿 panel_v4.html）═════════════════════════════════

PANEL_W = 760         # 横版定稿尺寸 —— 消掉竖版填不满的中间空白
PANEL_H = 396
HEAD_H = 43           # 头部条高（标题 + 认知心跳），底部一根发丝线
WHO_W = 178           # 左列"她"的宽度
AVATAR_D = 88         # 头像直径（含 1.5px 人设色描边）
VITAL_D = 68          # 活力环的占位外径
VITAL_R = 29.5        # 活力环描边圆心半径（描边 5px：外 32 / 内 27）
VITAL_STROKE = 5.0
TRACK_H = 7.0         # 四维横条轨道高
VITALS_W = 344.0      # 四维块总宽（44 标签 + 242 轨道 + 38 数值 + 2×10 间距）
LAB_W = 44.0
NUM_W = 38.0
GRID_GAP = 10.0
RADAR_BOX_W = 176     # 雷达列宽
RADAR_R = 50.0        # 雷达外圈半径
RADAR_LABEL_R = 64.0  # 标签圆周（外圈 + 14）
BOTTOM_PAD = 13.0

# 设计稿定稿色。不走令牌的理由见模块 docstring；改之前先过用户。
_SAYS_INK = "#cbd4e2"      # 那句话的正文：比正文暗、比次级亮，读作"她说的话"
_FATIGUE_GRAY = "#8b93a3"  # 疲劳条：中性灰 —— 它是"欠着的债"，不是"另一种能量"
_LIVE_GREEN = "#3fbf7f"    # 认知心跳活点
_DOT_LIGHT_T = 0.38        # 雷达顶点色 = 主色向白 lerp 的比例（#6f7bff→#aab3ff）

# 认知心跳的展示口径。真源是 background_wiring._COGNITIVE_TICK_MS（20s）——
# 不直接 import 它：那是个 mixin 模块，拖进来只为一个常数不值当，两边漂了
# 面板只是少个数字，服务照常走。这里钉 20 作兜底。
_COG_FALLBACK_S = 20

# 六维驱力的展示名。顺序即画布上的顺序（雷达从 12 点顺时针）。
_DRIVE_LABELS = (
    ("curiosity", "好奇"),
    ("self_assertion", "自我主张"),
    ("trust_seeking", "寻求信任"),
    ("independence", "独立"),
    ("playfulness", "玩心"),
    ("protectiveness", "保护欲"),
)

# 雷达轴用两字短名（设计稿定稿）：九宫格里的"自我主张/寻求信任/保护欲"
# 三个全名在 9px 下会把标签区撑出画布，短名读起来也更像性格而不是字段。
_RADAR_LABELS = ("好奇", "主张", "求信", "独立", "玩心", "保护")

_HOMEO_LABELS = (
    ("energy", "能量"),
    ("social", "社交"),
    ("novelty", "新鲜感"),
    ("fatigue", "疲劳"),
)

# 设定点（四维条上那条横贯刻度要用）。直接取稳态层的常量，两边各写一份迟早
# 会漂 —— 这条线一旦漂了，"她离设定点多远"就变成假的。
from ..services.homeostasis import Homeostasis as _Homeostasis  # noqa: E402

_SETPOINTS = _Homeostasis.SETPOINTS

_MOOD_LABELS = {
    "calm": "平静",
    "happy": "愉悦",
    "annoyed": "烦躁",
    "cold": "冷淡",
    "lonely": "寂寞",
}


# ══ 纯函数小工具（tests/test_emotion_panel.py 直接单测）═════════════════

def _qcolor(spec, fallback="#888888") -> QColor:
    """把令牌里的颜色字符串变成 QColor。

    令牌用的是 CSS 口径（`#e6edf3` / `rgba(255,255,255,0.06)`），而 `QColor(str)`
    只认前者。这里补上后者 —— 面板是唯一在 painter 里直接吃令牌的地方。
    """
    if not spec or not isinstance(spec, str):
        return QColor(fallback)
    text = spec.strip()
    if text.startswith("rgba(") or text.startswith("rgb("):
        body = text[text.index("(") + 1: text.rindex(")")]
        parts = [p.strip() for p in body.split(",")]
        try:
            r, g, b = (int(float(p)) for p in parts[:3])
            a = float(parts[3]) if len(parts) > 3 else 1.0
            return QColor(r, g, b, max(0, min(255, int(round(a * 255)))))
        except (ValueError, IndexError):
            return QColor(fallback)
    color = QColor(text)
    return color if color.isValid() else QColor(fallback)


def _fmt2(v: float) -> str:
    """0.35 → ".35"（设计稿口径：小于 1 的数不带前导零）。1.00 原样。"""
    s = f"{v:.2f}"
    return s[1:] if s.startswith("0.") else s


def _say_text(raw: str) -> str:
    """把 prompt 用语整理成面板用语：去括号、补句号。

    `describe_for_prompt` 的尾缀是"（另外能量也不足）"，直接上屏是一对孤零零的
    全角括号；设计稿里它是接在句号后面的一句平文，句号要补上。
    """
    text = raw.replace("（", "").replace("）", "")
    if text and text[-1] not in "。！？…":
        text += "。"
    return text


def _emphasis_segments(text: str) -> list:
    """把那句话拆成（片段, 是否加粗），逗号留在原位（拆走会丢）。

    设计稿的加粗打在**中间那半句**（"你现在很累，**反应会慢半拍**，……"）——
    那是"感觉 → 后果"里的后果，也是用户要一眼看到的部分。三段式才拆，
    两段式（能量/社交模板）没有"后果半句"，整句平排。
    """
    parts = text.split("，")
    if len(parts) == 3:
        return [(parts[0] + "，", False), (parts[1], True),
                ("，" + parts[2], False)]
    return [(text, False)]


def _heartbeat_text(interval_s: int, elapsed_s) -> str:
    """头部右侧的活态：认知心跳 20s · 上次 4 秒前。取不到上次就只报档位。"""
    base = f"认知心跳 {int(interval_s)}s"
    if elapsed_s is None:
        return base
    return f"{base} · 上次 {int(elapsed_s)} 秒前"


def _lerp_to_white(c: QColor, t: float) -> QColor:
    return QColor(
        int(round(c.red() + (255 - c.red()) * t)),
        int(round(c.green() + (255 - c.green()) * t)),
        int(round(c.blue() + (255 - c.blue()) * t)),
    )


class _PanelCanvas(QWidget):
    """整块面板都由这里画 —— 横版三列的构图拆成十几个控件不值当。

    版式（760×396）：
      ┌ 头部：情绪与身体 …… 认知心跳 20s · 上次 N 秒前 ┐
      │ 她        │ 那句话（主视觉）                    │
      │ 头像      │ 三个大数（token/延迟/主动）          │
      │ 活力环    │ 四维横条          │ 六轴雷达        │
      │ 回复长度  │                   │                │
      └──────────────────────────────────────────────┘
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._data = {}
        self._avatar = QPixmap()
        self.setFixedSize(PANEL_W, PANEL_H)
        self._primary = QColor("#6f7bff")
        self._ink = QColor("#e8ecf2")
        self._ink2 = QColor("#9aa4b2")
        self._hint = QColor("#5d6673")
        self._border = QColor(255, 255, 255, 20)
        self._track = QColor(255, 255, 255, 17)
        self._live = QColor(_LIVE_GREEN)

    def set_data(self, data: dict, avatar: QPixmap = None) -> None:
        self._data = data or {}
        if avatar is not None:
            self._avatar = avatar
        self.update()

    # ── 颜色 / 文字小工具 ──

    def _col(self, t, key, fallback):
        """取令牌色。

        ⚠️ **不能用 `t.get(...)`** —— `test_no_attribute_style_access_on_the_token_dict`
        把 tokens 上的属性访问一律判违规（令牌是 dict，写成属性访问会让"哪个键
        拼错了"变成静默的 None）。
        """
        return _qcolor(t[key] if key in t else fallback, fallback)

    def _text(self, p, x, y, w, h, text, font, color,
              align=Qt.AlignmentFlag.AlignLeft):
        p.setFont(font)
        p.setPen(QPen(color))
        p.drawText(QRectF(x, y, w, h), align | Qt.AlignmentFlag.AlignVCenter, text)

    def _elide(self, text, font, width):
        """按像素宽截断。用 QFontMetrics(font) 而不是 QPainter.fontMetrics() ——
        paintEvent 里再 new 一个 QPainter(self) 是不允许的。"""
        fm = QFontMetrics(font)
        return fm.elidedText(text, Qt.TextElideMode.ElideRight, int(width))

    def _hairline(self, p, x1, y1, x2, y2):
        p.setPen(QPen(self._border, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    # ── 绘制 ──

    def paintEvent(self, event):  # noqa: N802 (Qt 命名)
        t = resolved_tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), self._col(t, "bg_start", "#0e1014"))

        self._primary = self._col(t, "primary", "#6f7bff")
        self._ink = self._col(t, "text_primary", "#e8ecf2")
        self._ink2 = self._col(t, "text_secondary", "#9aa4b2")
        self._hint = self._col(t, "text_hint", "#5d6673")
        self._border = self._col(t, "border_soft", "rgba(255,255,255,0.08)")
        self._track = QColor(self._ink)
        self._track.setAlphaF(0.065)
        self._live = QColor(_LIVE_GREEN)

        self._draw_header(p)
        self._draw_who(p)
        self._draw_main(p, t)
        p.end()

    def _draw_header(self, p) -> None:
        self._text(p, 20, 0, 300, HEAD_H, "情 绪 与 身 体",
                   px_font_of(12, "sans", True), self._hint)
        interval_s, elapsed_s = self._data.get("cog") or (_COG_FALLBACK_S, None)
        text = _heartbeat_text(interval_s, elapsed_s)
        fm = QFontMetrics(px_font_of(11, "sans"))
        w = fm.horizontalAdvance(text)
        right = PANEL_W - 20
        self._text(p, right - w, 0, w, HEAD_H, text,
                   px_font_of(11, "sans"), self._ink2)
        # 活点：无模糊可用的 QPainter 里用两层圆近似 box-shadow 光晕
        dot_x, dot_y = right - w - 12, HEAD_H / 2
        glow = QColor(self._live)
        glow.setAlphaF(0.28)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(dot_x, dot_y), 5.5, 5.5)
        p.setBrush(self._live)
        p.drawEllipse(QPointF(dot_x, dot_y), 2.6, 2.6)
        self._hairline(p, 0, HEAD_H, PANEL_W, HEAD_H)

    def _draw_who(self, p) -> None:
        """左列：头像 / 名字 / 心情 / 活力环 / 回复长度。宽度定死 WHO_W。"""
        d = self._data
        self._hairline(p, WHO_W, HEAD_H, WHO_W, PANEL_H)

        cx = WHO_W / 2
        a_top = HEAD_H + 16
        a_r = AVATAR_D / 2
        acy = a_top + a_r

        # 光晕（0.06 主色）→ 头像（椭圆裁切）→ 人设色描边（0.40 主色）
        glow = QColor(self._primary)
        glow.setAlphaF(0.06)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, acy), a_r + 5, a_r + 5)

        if not self._avatar.isNull():
            # 位图已是 circular_pixmap 的成品：圆形镂空 + dpr 声明齐全，
            # 按 QPointF 落位即可（逻辑尺寸 = side）
            p.drawPixmap(QPointF(cx - a_r, a_top), self._avatar)
        else:
            # 缺图兜底与 main_window 头像同口径：主色圆盘 + 首字，不白板
            disc = QColor(self._primary)
            disc.setAlphaF(0.30)
            p.setBrush(disc)
            p.drawEllipse(QPointF(cx, acy), a_r, a_r)
            first = (d.get("persona") or "？")[:1]
            self._text(p, 0, acy - 16, WHO_W, 32, first,
                       px_font_of(24, "sans", True), self._ink,
                       Qt.AlignmentFlag.AlignHCenter)
        ring = QColor(self._primary)
        ring.setAlphaF(0.40)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(ring, 1.5))
        p.drawEllipse(QPointF(cx, acy), a_r, a_r)

        # 名字 / 心情
        name_top = a_top + AVATAR_D + 9
        self._text(p, 0, name_top, WHO_W, 20, d.get("persona") or "",
                   px_font_of(14, "sans", True), self._ink,
                   Qt.AlignmentFlag.AlignHCenter)
        mood = d.get("mood", "calm")
        mood_label = _MOOD_LABELS.get(mood, mood)
        self._text(p, 0, name_top + 21, WHO_W, 16, " ".join(mood_label),
                   px_font_of(11, "sans"), self._primary,
                   Qt.AlignmentFlag.AlignHCenter)

        # 活力环：轨道 + 从 12 点顺时针的前景弧（弧长 = 展示的百分比本身）
        vit = max(0.0, min(1.0, float(d.get("vitality", 1.0) or 1.0)))
        vcy = name_top + 21 + 16 + 12 + VITAL_D / 2
        box = QRectF(cx - VITAL_R, vcy - VITAL_R, VITAL_R * 2, VITAL_R * 2)
        p.setPen(QPen(self._border, VITAL_STROKE, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(box)
        p.setPen(QPen(self._primary, VITAL_STROKE, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap))
        p.drawArc(box, 90 * 16, int(-360 * 16 * vit))
        self._text(p, cx - VITAL_D / 2, vcy - 18, VITAL_D, 20,
                   f"{int(round(vit * 100))}%", px_font_of(15, "mono", True),
                   self._ink, Qt.AlignmentFlag.AlignHCenter)
        self._text(p, cx - VITAL_D / 2, vcy + 3, VITAL_D, 12, "活力",
                   px_font_of(9, "sans"), self._hint,
                   Qt.AlignmentFlag.AlignHCenter)

        # 回复长度：合成后真正生效的倍率（心情自己的 reply_length 是半个原因，
        # 真正把她压短的是身体 —— 钉在左列底部，与设计稿一致）
        k_top = PANEL_H - BOTTOM_PAD - 3 - 7 - 16 - 4 - 11
        self._text(p, 14, k_top, WHO_W - 28, 11, "回 复 长 度",
                   px_font_of(10, "sans"), self._hint)
        prof = d.get("profile")
        base = int(d.get("base_tokens") or 0)
        v_baseline = k_top + 11 + 4
        if prof and base > 0:
            got = prof.max_tokens / base
            font_b = px_font_of(13, "mono", True)
            fm_b = QFontMetrics(font_b)
            p.setFont(font_b)
            p.setPen(QPen(self._ink))
            run1 = f"{got:.2f} ×"
            p.drawText(QPointF(14, v_baseline + fm_b.ascent()), run1)
            p.setFont(px_font_of(12, "mono"))
            p.setPen(QPen(self._ink2))
            p.drawText(QPointF(14 + fm_b.horizontalAdvance(run1) + 6,
                               v_baseline + fm_b.ascent()),
                       f"→ {prof.length_hint}")
        else:
            self._text(p, 14, v_baseline, WHO_W - 28, 16, "—",
                       px_font_of(12, "mono"), self._ink2)
        bar_y = PANEL_H - BOTTOM_PAD - 3
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._track)
        p.drawRoundedRect(QRectF(14, bar_y, WHO_W - 28, 3), 1.5, 1.5)
        if prof and base > 0:
            p.setBrush(self._primary)
            p.drawRoundedRect(
                QRectF(14, bar_y, max(3.0, (WHO_W - 28) * max(0.0, min(1.0, got))), 3),
                1.5, 1.5)

    def _draw_main(self, p, t) -> None:
        """右舱：那句话（主视觉）→ 三个大数 → 四维横条 + 六轴雷达。"""
        d = self._data
        x0 = WHO_W + 20
        w = PANEL_W - 20 - x0

        # ── 那句话 ──
        if d.get("need_text"):
            text = _say_text(d["need_text"])
        else:
            text = "四维都在设定点附近 —— 没什么特别想要的"
        sent_top = HEAD_H + 15
        sent_h = self._draw_rich(p, x0 + 10, sent_top, w - 10,
                                 _emphasis_segments(text), 14)
        bar = QColor(self._primary)
        bar.setAlphaF(0.55)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bar)
        p.drawRoundedRect(QRectF(x0, sent_top, 2, sent_h), 1, 1)

        # ── 这一轮会怎么回（三个大数）──
        round_top = sent_top + sent_h + 14
        col_w = w / 3
        prof = d.get("profile")
        if prof:
            cols = (
                (f"{prof.max_tokens}", f"/{int(d.get('base_tokens') or 0)}",
                 "TOKEN 上限"),
                (f"+{prof.first_token_delay:.2f}", "s", "首字延迟"),
                (f"{int(round(prof.proactive_bias * 100))}", "%", "主动倾向"),
            )
        else:
            cols = (("—", "", "TOKEN 上限"), ("—", "", "首字延迟"),
                    ("—", "", "主动倾向"))
        fm_big = QFontMetrics(px_font_of(20, "mono", True))
        for i, (value, suffix, label) in enumerate(cols):
            col_x = x0 + col_w * i
            if i:
                self._hairline(p, col_x, round_top, col_x, round_top + 44)
            tx = col_x + (14 if i else 0)
            base_y = round_top + fm_big.ascent()
            p.setFont(px_font_of(20, "mono", True))
            p.setPen(QPen(self._ink))
            p.drawText(QPointF(tx, base_y), value)
            if suffix:
                p.setFont(px_font_of(11, "mono"))
                p.setPen(QPen(self._ink2))
                p.drawText(QPointF(tx + fm_big.horizontalAdvance(value) + 3,
                                   base_y), suffix)
            self._text(p, tx, round_top + 29, col_w - 22, 14, label,
                       px_font_of(10, "sans"), self._hint)

        # ── 下半：四维横条（左） + 六轴雷达（右），各自在剩余高度里居中 ──
        lower_top = round_top + 44 + 16
        lower_h = (PANEL_H - BOTTOM_PAD) - lower_top

        state = d.get("homeo") or {}
        track_x = x0 + LAB_W + GRID_GAP
        track_w = VITALS_W - LAB_W - NUM_W - GRID_GAP * 2
        block_h = 4 * 16 + 3 * 12
        vy0 = lower_top + max(0.0, (lower_h - block_h) / 2)
        for i, (key, label) in enumerate(_HOMEO_LABELS):
            cy = vy0 + 8 + i * 28
            value = max(0.0, min(1.0, float(state.get(key, 0.0) or 0.0)))
            self._text(p, x0, cy - 8, LAB_W, 16, label, px_font_of(11, "sans"),
                       self._ink2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._track)
            p.drawRoundedRect(QRectF(track_x, cy - TRACK_H / 2, track_w, TRACK_H),
                              TRACK_H / 2, TRACK_H / 2)
            fill = QColor(_FATIGUE_GRAY) if key == "fatigue" else QColor(self._primary)
            p.setBrush(fill)
            if value > 0:
                p.drawRoundedRect(
                    QRectF(track_x, cy - TRACK_H / 2,
                           max(TRACK_H, track_w * value), TRACK_H),
                    TRACK_H / 2, TRACK_H / 2)
            # 设定点刻度：横贯条身、上下各探出 3px —— "她离设定点多远"一眼可读
            target = max(0.0, min(1.0, float(_SETPOINTS.get(key, 0.0))))
            tick = QColor(self._ink)
            tick.setAlphaF(0.55)
            p.setBrush(tick)
            p.drawRoundedRect(
                QRectF(track_x + target * track_w - 0.75, cy - TRACK_H / 2 - 3,
                       1.5, TRACK_H + 6), 0.75, 0.75)
            num_color = self._ink2 if key == "fatigue" else self._ink
            self._text(p, x0 + VITALS_W - NUM_W, cy - 8, NUM_W, 16,
                       _fmt2(value), px_font_of(11, "mono"), num_color,
                       Qt.AlignmentFlag.AlignRight)

        box_x = PANEL_W - 20 - RADAR_BOX_W
        radar_block = 12 + 4 + 150
        ry0 = lower_top + max(0.0, (lower_h - radar_block) / 2)
        self._text(p, box_x, ry0, RADAR_BOX_W, 12, "性 格 · 驱 力",
                   px_font_of(10, "sans"), self._hint,
                   Qt.AlignmentFlag.AlignHCenter)
        ccx = box_x + (RADAR_BOX_W - 172) / 2 + 86
        ccy = ry0 + 16 + 74
        self._draw_radar(p, ccx, ccy, d.get("drives") or {})

        # ── 取数失败时的诊断行（正常态下面板与设计稿零出入）──
        problems = d.get("problems") or []
        if problems:
            err = self._col(t, "error", "#ff5f5f")
            text = "取不到：" + "；".join(problems)
            self._text(p, x0, PANEL_H - BOTTOM_PAD - 13, w, 12,
                       self._elide(text, px_font_of(10, "mono"), w),
                       px_font_of(10, "mono"), err)

    def _draw_rich(self, p, x, y, w, segments, px: int) -> float:
        """那句话的排版：左起逐字排，放不下折行；加粗片段用粗体 + 正文色。

        逐字排而不是 drawText 整段 —— 同一行里要换字体（关键词加粗），
        整段交给 QPainter 就没法在半句换 weight。中文逐字折行是自然行为，
        这段文本全是中文短句，够用。
        """
        font_n = px_font_of(px, "sans")
        font_b = px_font_of(px, "sans", True)
        fm_n, fm_b = QFontMetrics(font_n), QFontMetrics(font_b)
        line_h = px * 1.55

        lines, cur, cur_w = [], [], 0.0
        for seg, bold in segments:
            fm = fm_b if bold else fm_n
            for ch in seg:
                cw = fm.horizontalAdvance(ch)
                if cur and cur_w + cw > w:
                    lines.append(cur)
                    cur, cur_w = [], 0.0
                cur.append((ch, bold))
                cur_w += cw
        if cur:
            lines.append(cur)

        top = y
        for line in lines:
            cx = x
            for ch, bold in line:
                fm = fm_b if bold else fm_n
                p.setFont(font_b if bold else font_n)
                p.setPen(QPen(self._ink if bold else QColor(_SAYS_INK)))
                p.drawText(QPointF(cx, top + fm_n.ascent()), ch)
                cx += fm.horizontalAdvance(ch)
            top += line_h
        return len(lines) * line_h

    def _draw_radar(self, p, cx, cy, drives) -> None:
        """六轴雷达：读的是**形状**，不是大小 —— v4"新鲜感"的来源。"""
        n = len(_RADAR_LABELS)
        step = 360.0 / n

        def pt(i: int, r: float) -> QPointF:
            a = math.radians(-90 + i * step)
            return QPointF(cx + math.cos(a) * r, cy + math.sin(a) * r)

        # 三圈网格（外圈略亮）+ 六辐条
        for f in (1.0, 0.66, 0.33):
            alpha = 0.12 if f == 1.0 else 0.055
            ring = QColor(255, 255, 255, int(round(255 * alpha)))
            p.setPen(QPen(ring, 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(QPolygonF([pt(i, RADAR_R * f) for i in range(n)]))
        spoke = QColor(255, 255, 255, 13)
        p.setPen(QPen(spoke, 1))
        for i in range(n):
            p.drawLine(QPointF(cx, cy), pt(i, RADAR_R))

        if drives:
            vals = [max(0.0, min(1.0, float(drives.get(k, 0.0) or 0.0)))
                    for k, _ in _DRIVE_LABELS]
            poly = QPolygonF([pt(i, RADAR_R * v) for i, v in enumerate(vals)])
            fill = QColor(self._primary)
            fill.setAlphaF(0.24)
            pen = QPen(self._primary, 1.6)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setBrush(fill)
            p.setPen(pen)
            p.drawPolygon(poly)
            dot = _lerp_to_white(QColor(self._primary), _DOT_LIGHT_T)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(dot)
            for i, v in enumerate(vals):
                p.drawEllipse(pt(i, RADAR_R * v), 2.1, 2.1)

        for i, label in enumerate(_RADAR_LABELS):
            q = pt(i, RADAR_LABEL_R)
            self._text(p, q.x() - 22, q.y() - 8, 44, 16, label,
                       px_font_of(9, "sans"), self._hint,
                       Qt.AlignmentFlag.AlignHCenter)


class EmotionPanel(QDialog):
    """独立窗口。`host` 是主窗口 —— 状态全在它的 chat_manager 里。

    打开方式是 health_panel_host 的懒建复用（关掉不销毁，再点开直接 refresh），
    所以这里自带一只与认知心跳同拍（20s）的自动刷新定时器 —— v4 没了刷新键，
    "活着的状态面板"靠它保持新鲜；隐藏时不取数，showEvent 里本来会刷一遍。
    """

    _AUTO_REFRESH_MS = 20_000

    def __init__(self, host, persona: str = None, parent=None):
        # `host` 是主窗口（QWidget），但面板只依赖它身上的 chat_manager ——
        # 所以不强制它必须是 QWidget，否则离屏测试得先造一个假窗口。
        parent_widget = parent if isinstance(parent, QWidget) else None
        if parent_widget is None and isinstance(host, QWidget):
            parent_widget = host
        super().__init__(parent_widget)
        self._host = host
        self._persona = persona
        self.setWindowTitle("情绪与身体状态")
        self.setFixedSize(PANEL_W, PANEL_H)
        self._build_ui()
        self.refresh()

    # ── UI ──

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _PanelCanvas(self)
        apply_px_font(self._canvas, 13, "sans")
        layout.addWidget(self._canvas)

        self._auto = QTimer(self)
        self._auto.setInterval(self._AUTO_REFRESH_MS)
        self._auto.timeout.connect(self._on_auto_refresh)
        self._auto.start()

    def _on_auto_refresh(self) -> None:
        # 藏起来时别白取一遍；showEvent 里本来就会刷新
        if self.isVisible():
            self.refresh()

    # ── 取值 ──

    def _persona_name(self) -> str:
        if self._persona:
            return self._persona
        cm = getattr(self._host, "chat_manager", None)
        session = getattr(cm, "current_session", None) if cm else None
        pid = getattr(session, "persona_id", None) if session else None
        if pid:
            return pid
        try:
            return self._host.persona_manager.get_all_personas()[0].name
        except Exception:
            return "银狼"

    def _avatar_pixmap(self, name: str) -> QPixmap:
        """头像：她自己换过的优先，缺图回空（canvas 画主色圆盘兜底）。

        走 `dpi.circular_pixmap` —— cover 式扩缩 + 正圆镂空 + dpr 声明一次到位
        （`setDevicePixelRatio` 的唯一合法出口在 dpi 模块，手调会被
        test_dpi_module_is_the_only_place_calling_set_device_pixel_ratio 判红）。
        """
        path = None
        try:
            path = AvatarLabel.get_avatar_path(name)
        except Exception:
            path = None
        if not path:
            return QPixmap()
        pm = QPixmap(path)
        if pm.isNull():
            return QPixmap()
        return circular_pixmap(pm, AVATAR_D)

    def refresh(self) -> None:
        name = self._persona_name()
        data: dict = {"persona": name, "problems": []}
        problems = []
        cm = getattr(self._host, "chat_manager", None)

        try:
            mood_engine = cm._get_mood_engine(name)
            data["mood"] = mood_engine.mood
        except Exception as exc:
            problems.append(f"心情 {exc}")

        try:
            homeo = cm._get_homeostasis(name)
            data["homeo"] = homeo.state()
            data["need_text"] = homeo.describe_for_prompt()
        except Exception as exc:
            problems.append(f"内稳态 {exc}")

        try:
            core = cm._get_personality_core(name)
            core._refresh()
            drives = core._drives
            data["drives"] = {
                key: float(getattr(drives, key, 0.0)) for key, _ in _DRIVE_LABELS
            }
        except Exception as exc:
            problems.append(f"驱力 {exc}")

        try:
            persona_obj = cm.persona_manager.get_persona(name)
            base = persona_obj.get_max_tokens_for_mode(False)
            data["base_tokens"] = base
            data["profile"] = cm._get_behavior_profile(name, base)
        except Exception as exc:
            problems.append(f"档案 {exc}")

        try:
            from ..services.behavior_profile import vitality_of
            data["vitality"] = vitality_of(data.get("homeo"))
        except Exception:
            data["vitality"] = 1.0

        # 认知心跳：间隔与"距上次"都从主窗那只 QTimer 现读 ——
        # remainingTime() 是"还有多久跳"，elapsed = 间隔 - 剩余。
        interval_ms = _COG_FALLBACK_S * 1000
        elapsed = None
        timer = getattr(self._host, "_cognitive_timer", None)
        if timer is not None:
            try:
                interval_ms = int(timer.interval()) or interval_ms
                rem = int(timer.remainingTime())
                if 0 <= rem <= interval_ms:
                    elapsed = max(0, (interval_ms - rem) // 1000)
            except RuntimeError:
                pass    # C++ 对象已销毁（关程序时面板还开着）—— 按无心跳画
        data["cog"] = (interval_ms // 1000, elapsed)

        data["problems"] = problems
        self._canvas.set_data(data, self._avatar_pixmap(name))

    # ── 生命周期 ──

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self.refresh()      # 每次打开都取一次，别拿上次的旧数看
