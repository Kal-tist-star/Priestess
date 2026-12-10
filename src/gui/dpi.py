"""高 DPI 位图出口 —— 一张 QPixmap 该按几个物理像素画

Qt6 起高 DPI 缩放默认开启（Qt5 时代项目里 `AA_EnableHighDpiScaling` 全仓 0 命中，
等于从来没管过）。本机 2048x1152 @125% 实测 `devicePixelRatio()==1.25`：逻辑 100px
的桌宠实际占 125 个物理像素。

`QPixmap` 的 `devicePixelRatio()` 默认是 1.0。把一张 100x100 的位图贴到 125 物理
像素的位置上，Qt 只能插值放大 —— 边缘发虚（实测图标在 125% 下多出 56 个半透明
过渡像素）。正确姿势是**按 dpr 铺足物理像素，再声明 dpr**：

    pm = scaled_pixmap(src, 100, 100)     # 125x125 物理像素, dpr=1.25
    label.setPixmap(pm)                   # 布局上仍按逻辑 100x100 占位

⚠️ 这里只在**缩放**这一层处理。QSS 与字号全走 px，由 Qt 统一乘 dpr，逻辑几何不变
（`tests/test_modernization_dpi.py::test_logical_geometry_does_not_scale_with_dpr`）。

⚠️ 不要拿 `QPixmap.scaled()` 的返回值直接改 dpr —— 那样物理像素数没变，只是骗
Qt"这张图更密"，结果是显示尺寸缩小、内容被裁。必须先按 `逻辑尺寸 * dpr` 缩放。
"""
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication, QPixmap


def current_dpr() -> float:
    """当前主屏的 devicePixelRatio（无 QGuiApplication 时按 1.0）

    取**主屏**而不是"某个控件所在的屏"：位图在构造期就定了密度，控件那时通常还没
    上屏（`show()` 之前 `window().windowHandle()` 是 None）。控件真的跨屏移动后要靠
    缓存键里的 dpr 重画 —— 见 `src/gui/icons.py` 的 `IconProvider._get`。
    """
    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    screen = app.primaryScreen()
    if screen is None:
        return 1.0
    try:
        return float(screen.devicePixelRatio()) or 1.0
    except Exception:
        return 1.0


def scale_pixmap(pixmap: QPixmap, w: int, h: int, mode=None, dpr: float = None, *,
                 transformation=Qt.TransformationMode.SmoothTransformation) -> QPixmap:
    """按 dpr 把 pixmap 缩到逻辑 w×h（返回的新图已 `setDevicePixelRatio`）

    `mode` 缺省 `KeepAspectRatio`；要铺满裁切就传 `KeepAspectRatioByExpanding`。
    空图原样返回 —— 上游用 `isNull()` 判"缺图"的路径不能因为这里多一层而变味。
    """
    if pixmap is None or pixmap.isNull():
        return pixmap if pixmap is not None else QPixmap()
    if dpr is None:
        dpr = current_dpr()
    if mode is None:
        mode = Qt.AspectRatioMode.KeepAspectRatio
    px_w = max(1, int(round(w * dpr)))
    px_h = max(1, int(round(h * dpr)))
    out = pixmap.scaled(px_w, px_h, mode, transformation)
    out.setDevicePixelRatio(dpr)
    return out


def circular_pixmap(pixmap: QPixmap, side: int, dpr: float = None) -> QPixmap:
    """把 pixmap 裁成 side 逻辑像素的正圆（返回的图已 `setDevicePixelRatio`）

    用法与 `scale_pixmap` 一样，但结果是圆形镂空 —— 气泡头像、角色卡头像都用它。
    ⚠️ 画布按物理像素开、QPainter 先 `scale(dpr)` 再按逻辑坐标画：两套坐标系混用
    会让圆偏离正中（省掉 `p.scale` 就是拿 44 的半径去裁 55 的画布，四角露白）。
    """
    from PyQt6.QtCore import QRectF
    from PyQt6.QtGui import QPainter, QPainterPath

    if pixmap is None or pixmap.isNull():
        return pixmap if pixmap is not None else QPixmap()
    if dpr is None:
        dpr = current_dpr()
    src = scale_pixmap(pixmap, side, side,
                       Qt.AspectRatioMode.KeepAspectRatioByExpanding, dpr=dpr)
    px_side = max(1, int(round(side * dpr)))
    canvas = QPixmap(px_side, px_side)
    canvas.fill(Qt.GlobalColor.transparent)
    p = QPainter(canvas)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(dpr, dpr)
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, side, side))
        p.setClipPath(clip)
        p.drawPixmap(0, 0, src)
    finally:
        p.end()
    canvas.setDevicePixelRatio(dpr)
    return canvas
