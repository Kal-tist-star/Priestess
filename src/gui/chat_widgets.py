"""聊天视图 — 头像 / AI 气泡 / 声波纹控件（从 chat_view 拆分）"""

import os
import math
import weakref
from typing import Optional

from PyQt6.QtWidgets import QWidget, QLabel, QTextBrowser
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import (
    QColor, QPainter, QPainterPath, QPixmap,
    QBrush, QPen, QRadialGradient,
)

from .styles import px_font, resolved_tokens
from .dpi import current_dpr, scale_pixmap
from ..services.persona_self import get_avatar_override
from ..utils.path_utils import project_root


# ── 头像缩放缓存 ────────────────────────────────────────────────
# 她自己换的头像可能来自 wiki 立绘（1800×1800 / 3.7MB），而气泡头像是"每条消息
# 建一个"——每建一个都 QPixmap(path) 解码 + scale_pixmap 平滑缩放，滚一屏就能
# 把大图解码上百遍。缓存键带 mtime_ns 是为了她刚换头像时立刻生效（与
# persona_self.get_avatar_override 的失效口径一致）；带 size/dpr 是因为同一张图
# 在不同尺寸或不同 dpr 下必须是不同的位图。头像种类远少于 32 种，满了直接清空，
# 比维护 LRU 便宜，也不会让旧图长期占内存。
_SCALED_AVATAR_CACHE: dict = {}
_SCALED_AVATAR_CACHE_MAX = 32


def _scaled_avatar(path: str, size: int):
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    key = (path, mtime, size, current_dpr())
    cached = _SCALED_AVATAR_CACHE.get(key)
    if cached is not None:
        return cached
    px = QPixmap(str(path))
    if px.isNull():
        return None
    out = scale_pixmap(
        px, size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding)
    if len(_SCALED_AVATAR_CACHE) >= _SCALED_AVATAR_CACHE_MAX:
        _SCALED_AVATAR_CACHE.clear()
    _SCALED_AVATAR_CACHE[key] = out
    return out


class AvatarLabel(QLabel):
    """圆形头像 — 像素裁剪 + 霓虹圆环呼吸

    性能优化：所有头像共享一个全局定时器，避免每个实例各持一个 QTimer。
    颜色一律走令牌层(P3): 构造参数只管填充, 圆环/光晕取当前角色色。
    """
    PERSONA_AVATARS = {
        "普瑞赛斯": "puresis.png",
        "银狼": "silver_wolf.png",
        "凯尔希": "kelsier.png",
        "流萤": "flare.png",
        # 大肥鱼（批次 5e 入库后补的第五张; 2026-10-31 D-5）—— 头部/气泡/情绪
        # 面板都经 get_avatar_path 走这张表, 缺她就是主色圆盘兜底。
        "大肥鱼": "dafeiyu.png",
    }

    # ── 类级共享定时器 ──
    _shared_timer: Optional[QTimer] = None
    _shared_phase: float = 0.0
    _instances: list = []  # weakref.ref —— 见 _tick_all / _ensure_shared_timer

    @classmethod
    def _ensure_shared_timer(cls):
        if cls._shared_timer is None:
            cls._shared_timer = QTimer()
            cls._shared_timer.setInterval(100)
            cls._shared_timer.timeout.connect(cls._tick_all)
            cls._shared_timer.start()

    @classmethod
    def _tick_all(cls):
        """100ms 心跳: 只刷新可见头像

        两个守卫各挡一路:
        - `ref()` 为 None: Python 包装已被回收 —— **这一条就足以修掉实测到的
          缺陷**(切角色/切主题会 clear_messages() 销毁消息控件, 之后旧代码的
          强引用表仍握着它们, 每 100ms 抛一次 `RuntimeError: wrapped C/C++
          object ... has been deleted`; 在 Qt 定时器回调里抛未捕获异常, **没装自定义
          excepthook 的宿主**(PyQt 默认钩子)会 qFatal 掉整个进程 —— 实测 exit 127、
          无 summary; 装了钩子的宿主则只是记一条(crash.log / logs/puresis.log)。
          口径与登记见 tests/conftest.py 顶部的 P3C-9 更正)。独立验证过: 只留这一条,
          测试也全绿。
        - `sip.isdeleted(av)`: 包装还活着但 C++ 对象已销毁 —— 只有**别处仍持有
          Python 引用**时才会走到。属防御性(与 glass_drawer.widget_alive 同口径),
          非本缺陷的必需项; 留着是因为"谁持有引用"不由这里决定。
        """
        from PyQt6 import sip
        cls._shared_phase += 0.08
        if cls._shared_phase > 6.28:
            cls._shared_phase = 0.0
        alive = []
        for ref in cls._instances:
            av = ref() if isinstance(ref, weakref.ref) else ref
            if av is None or sip.isdeleted(av):
                continue
            alive.append(ref)
            if av.isVisible():
                av.update()
        if len(alive) != len(cls._instances):
            cls._instances[:] = alive        # 顺手清掉死引用, 表不再只增不减

    @staticmethod
    def get_avatar_path(persona_name: str):
        """当前该用哪张头像：她自己换的优先，没换过才回退到随包素材。

        她自己换的那张落在 ``data/memories/{persona}_self.json`` 的
        ``avatar.current``（运行时产物，不能写进随包 assets）。这一步只换
        **图源**，不动任何几何量：``setFixedSize(size + 6)`` / ``scale_pixmap``
        / 圆环半径全部照旧，由 G-17 的离屏逐像素门禁钉着。
        """
        override = get_avatar_override(persona_name)
        if override:
            return override
        filename = AvatarLabel.PERSONA_AVATARS.get(persona_name)
        if not filename:
            return None
        path = str(project_root() / "assets" / "avatars" / filename)
        return path if os.path.exists(path) else None

    # `color` **必填**(P5-T4): 原默认值是旧霓虹青 "#00e5ff" —— 一个纯地雷: src/ 的
    # 调用者(chat_view 气泡头像 / main_window 图标栏+头部)本来就都显式传色, 那个默认值
    # 唯一的作用就是"谁漏传谁静默拿到旧霓虹青"。改动后漏传当场 TypeError。
    # ⚠️ `text` 随之也必填 —— 无默认值的形参不能跟在有默认值的后面, 而 color 是第 2 个。
    def __init__(self, text, color, size=36, image_path=None,
                 ring_color=None):
        super().__init__()
        self._text = text
        self._bg_color = color
        self._size = size
        # None = 跟随令牌层的当前角色色(圆环曾写死 theme().neon_cyan, 与实际角色不符)
        self._ring_color = ring_color
        self._active = False
        self.setFixedSize(size + 6, size + 6)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if image_path:
            # 走缩放缓存：同一条消息列表里同一个人设的头像只解码/缩放一次。
            # 控件几何仍由上面那行 setFixedSize(size + 6, ...) 决定, 不受这里影响。
            self._pixmap = _scaled_avatar(image_path, size)
        else:
            self._pixmap = None
        # 裸声明在 Qt 里等同 `*{...}`, 会**整棵子树**通吃; 本件是自绘叶子
        # (无子件), 收口成 #avatarLabel 后只作用于自身 —— 观感逐字节不变。
        self.setObjectName("avatarLabel")
        self.setStyleSheet(
            "#avatarLabel { background: transparent; border: none; }")

        # 注册到共享定时器(弱引用: 强引用会让 __del__ 永不触发, 表只增不减)
        AvatarLabel._instances.append(weakref.ref(self))
        AvatarLabel._ensure_shared_timer()

    def ring_color(self) -> str:
        """圆环颜色 —— 未显式指定时跟随令牌层的当前角色色"""
        return self._ring_color or resolved_tokens()["primary"]

    def set_active(self, active: bool):
        """激活态(Rail 的头像位在角色抽屉开着时): 圆环加粗提亮"""
        if self._active != active:
            self._active = active
            self.update()

    @property
    def active(self) -> bool:
        return self._active

    def paintEvent(self, event):
        """画头像(光晕 + 圆形裁剪 + 角色色圆环)

        **try/finally 收尾(P3C-9)**: 帧内任何异常都会让 `p.end()` 不被执行, 而未收尾
        的 QPainter 会被 traceback 的帧链拴住、活过控件销毁, 之后某次 GC 打到已销毁
        的 paint device 上 → **访问违例**(实测 exit=139, 连 summary 都打不出来)。
        形态与注释照 radial_menu.py / WaveformWidget 的 paintEvent(P3C-3e / P3C-7d
        的现场) —— 本件是最后一个漏补的(本阶段的字号改动动过它内部的 px_font 行)。
        """
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            cx, cy = self.width() // 2, self.height() // 2
            r = self._size // 2

            # 外发光光晕
            glow_alpha = int(20 + 25 * (1 + math.sin(AvatarLabel._shared_phase)))
            t = resolved_tokens()
            glow_color = QColor(t["primary"] if self._pixmap else self._bg_color)
            glow_color.setAlpha(glow_alpha)
            gradient = QRadialGradient(cx, cy, r + 4)
            gradient.setColorAt(0.6, glow_color)
            gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(gradient))
            p.drawEllipse(cx - r - 4, cy - r - 4, (r + 4) * 2, (r + 4) * 2)

            # 裁剪圆形
            path = QPainterPath()
            path.addEllipse(cx - r, cy - r, r * 2, r * 2)
            p.setClipPath(path)

            if self._pixmap:
                p.drawPixmap(cx - r, cy - r, r * 2, r * 2, self._pixmap)
            else:
                p.fillRect(cx - r, cy - r, r * 2, r * 2, QColor(self._bg_color))
                p.setPen(QColor("white"))
                # 头像字形 = 头像尺寸的四分之一(r = size//2, 再取半), 走 px 出口 ——
                # 原先 sans_font 的第二个参数是 **pt**: 本机 120 DPI 下 8pt 按 120/72
                # 换算 ≈13.3px, 而设计意图是 8px, 大了 1.67 倍(与气泡/时间戳同一个
                # 缺陷, P3C-2c)。家族沿用原选择(无衬线)。
                p.setFont(px_font(r // 2))
                p.drawText(cx - r, cy - r, r * 2, r * 2, Qt.AlignmentFlag.AlignCenter, self._text)

            # 霓虹圆环 —— 令牌层角色色; 激活态更亮更粗
            p.setClipping(False)
            ring_alpha = int(50 + 40 * (1 + math.sin(AvatarLabel._shared_phase)))
            if self._active:
                ring_alpha = min(255, ring_alpha + 90)
            ring_color = QColor(self.ring_color())
            ring_color.setAlpha(ring_alpha)
            p.setPen(QPen(ring_color, 2.5 if self._active else 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(cx - r - 1, cy - r - 1, (r + 1) * 2, (r + 1) * 2)
        finally:
            p.end()


class AiBubble(QTextBrowser):
    """AI 消息气泡 —— 高度由**真实排版结果**给出, 不是构造时手算的那个数

    现场(用户两次报"气泡吞字", 截图里 `（盯着屏幕发呆）` 只画到"发"):
    QTextBrowser 在 WidgetWidth 换行模式下, 每次 resizeEvent 都会把
    `document().setTextWidth()` 设成**视口宽**; 视口 = 控件宽 - QSS padding(12×2)
    - border(1×2)。chat_view 构造气泡时手算高度用的却是自己 setTextWidth 进去的
    另一个值(少算那 1px 描边) —— 差这 2px 就够让末字换到第二行, 而 setFixedHeight
    只留了第一行的高度: 第二行整行落在视口外, 一个字都看不见。
    CJK 换行规则会放大它: "）"/"？" 这类收尾标点不许行首, 换行点被迫前挪,
    于是"呆）"整块消失, 而"了？"消失时看起来只丢了半行。

    这里改成**排完再量**: 高度永远是"当前 document 的实际高度 + 上下内缩", 两条
    触发路径都要挂上 ——
      · `documentSizeChanged`: 文档重排(换行数变了)时跟着长高;
      · `resizeEvent`: 视口几何变了(控件宽变、或 polish 时 padding/描边才落地)
        而文档尺寸没变时, 内缩那一项也得重算。
    只挂后者会漏掉"宽度没变但字体被换大"那条路(QSS 的 font-size 恰恰是在首次
    polish 才落到控件上的), 只挂前者会漏掉内缩变化。上下内缩量取
    `height - viewport().height()`(由 QSS 说了算), 不在这儿抄第二份 padding 常量
    —— 契约改了它自动跟。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.document().documentLayout().documentSizeChanged.connect(self._sync_height)

    def _sync_height(self, *_):
        vp = self.viewport()
        if self.height() <= 0 or vp.height() <= 0:
            return
        inset = self.height() - vp.height()
        if inset < 0:
            return
        # 向上取整: document 高度带小数(行高 1.6 倍), 截断那半像素就是白丢一行底边
        want = int(math.ceil(self.document().size().height())) + inset
        if want != self.height():
            self.setFixedHeight(want)

    def resizeEvent(self, event):
        super().resizeEvent(event)   # 先让基类把视口与文档排好, 再量
        self._sync_height()


class WaveformWidget(QWidget):
    """声波纹 — 32 根竖条 + 角色色渐变 + 余辉效果 + 30fps

    渐变的两个端点是令牌 bubble_me_stops(角色专属色的双色渐变, 已按模式折叠)——
    换皮前是**算式硬编码**的 r=0→255 / g=229→0 / b=255, 即青→品红: 与角色无关的
    旧霓虹调色板, 切角色纹丝不动。这里是 QPainter 自绘 ⇒ 每帧读令牌, 不需要任何
    刷新钩子(切角色/切主题下一帧就跟随)。
    30fps 重绘是既有行为, 保留不动(禁止逐帧动画的约定只针对桌宠)。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(100)
        self._level = 0.0
        self._bars = [0.0] * 32
        self._bars_prev = [0.0] * 32
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)  # ~30fps

    def set_level(self, level: float):
        self._level = min(1.0, max(0.0, level))

    def _tick(self):
        import random
        for i in range(len(self._bars)):
            target = self._level * (0.3 + 0.7 * random.random())
            self._bars_prev[i] = self._bars[i]
            self._bars[i] = self._bars[i] * 0.7 + target * 0.3
        self.update()

    def paintEvent(self, event):
        """绘制 32 根竖条(当前柱 + 余辉)

        **try/finally 收尾(P3C-7d)**: 帧内任何异常都会让 `p.end()` 不被执行, 而
        未收尾的 QPainter 会被 traceback 的帧链拴住、活过控件销毁, 之后某次 GC
        打到已销毁的 paint device 上 → **访问违例**(实测 exit=139, 无 summary)。
        形态与注释照 radial_menu.py 的 paintEvent(P3C-3e 的现场)。
        """
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)

            w = self.width()
            h = self.height()
            num_bars = len(self._bars)
            bar_w = max(4, (w - (num_bars - 1) * 3) / num_bars)
            cy = h // 2

            # 渐变端点: 令牌的用户气泡双色渐变(逐柱线性过渡)
            stop0, stop1 = resolved_tokens()["bubble_me_stops"]
            c0, c1 = QColor(stop0), QColor(stop1)

            for i, level in enumerate(self._bars):
                x = int(i * (bar_w + 3))
                bar_h = max(2, int(level * cy * 0.9))

                # 渐变色：令牌端点 stop0 → stop1
                ratio = i / max(num_bars - 1, 1)
                r = int(c0.red() + ratio * (c1.red() - c0.red()))
                g = int(c0.green() + ratio * (c1.green() - c0.green()))
                b = int(c0.blue() + ratio * (c1.blue() - c0.blue()))

                # 当前柱
                color = QColor(r, g, b, 200)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(color)
                rect_h = bar_h * 2
                p.drawRoundedRect(x, cy - bar_h, int(bar_w), rect_h, 3, 3)

                # 余辉（上一帧的高度，更暗）
                prev_h = max(1, int(self._bars_prev[i] * cy * 0.9))
                prev_color = QColor(r, g, b, 40)
                p.setBrush(prev_color)
                p.drawRoundedRect(x, cy - prev_h, int(bar_w), prev_h * 2, 3, 3)
        finally:
            p.end()
