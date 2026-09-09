"""径向工具菜单 — 参考 N.E.K.O. 的圆形弹出菜单

圆形排列的工具按钮，从中心展开/收起，带旋转动画。

用法:
    from .radial_menu import RadialMenu
    menu = RadialMenu(parent)
    menu.popup(QPoint(x, y))
"""

import math
from PyQt5.QtWidgets import QWidget, QPushButton, QGraphicsOpacityEffect
from PyQt5.QtCore import (
    Qt, QPoint, QTimer, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup, pyqtProperty,
)
from PyQt5.QtGui import (
    QPainter, QColor, QPen, QBrush, QPainterPath, QRadialGradient,
)
from .styles import theme, mono_font, color_alpha


class RadialMenuItem(QPushButton):
    """径向菜单项"""

    def __init__(self, icon: str, label: str, parent=None):
        super().__init__(icon, parent)
        self._label = label
        self.setFixedSize(48, 48)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(label)
        self.setFont(mono_font(16))

        t = theme()
        self.setStyleSheet(f"""
            QPushButton {{
                background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                    fx:0.5, fy:0.5,
                    stop:0 {color_alpha(t.neon_cyan, 20)},
                    stop:1 {color_alpha(t.bg_card, 95)});
                color: {t.neon_cyan};
                border: 1.5px solid {color_alpha(t.neon_cyan, 30)};
                border-radius: 24px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                    fx:0.5, fy:0.5,
                    stop:0 {color_alpha(t.neon_cyan, 40)},
                    stop:1 {color_alpha(t.bg_card, 90)});
                border-color: {t.neon_cyan};
            }}
        """)


class RadialMenu(QWidget):
    """径向工具菜单 — 圆形弹出菜单"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(300, 300)

        self._items = []
        self._anim_group = None
        self._expanded = False

    def add_item(self, icon: str, label: str, callback):
        """添加菜单项"""
        item = RadialMenuItem(icon, label, self)
        item.clicked.connect(callback)
        item.clicked.connect(self.hide)
        item.hide()
        self._items.append(item)

    def popup(self, center: QPoint):
        """在指定位置弹出菜单"""
        self.move(center.x() - 150, center.y() - 150)

        # 展开动画
        self.show()
        self._expand()

    def _expand(self):
        """展开菜单项"""
        if self._anim_group:
            self._anim_group.stop()

        cx, cy = 150, 150  # 中心点
        radius = 100
        count = len(self._items)
        self._anim_group = QParallelAnimationGroup()

        for i, item in enumerate(self._items):
            # 计算目标位置（圆形排列，从顶部开始顺时针）
            angle = -math.pi / 2 + (2 * math.pi * i / count)
            target_x = int(cx + radius * math.cos(angle) - 24)
            target_y = int(cy + radius * math.sin(angle) - 24)

            item.move(cx - 24, cy - 24)  # 从中心开始
            item.show()

            # 位置动画
            pos_anim = QPropertyAnimation(item, b"pos")
            pos_anim.setDuration(250 + i * 50)
            pos_anim.setStartValue(QPoint(cx - 24, cy - 24))
            pos_anim.setEndValue(QPoint(target_x, target_y))
            pos_anim.setEasingCurve(QEasingCurve.OutBack)

            self._anim_group.addAnimation(pos_anim)

        self._anim_group.start()
        self._expanded = True

    def paintEvent(self, event):
        """绘制背景"""
        if not self._expanded:
            return

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        t = theme()

        # 半透明圆形背景
        gradient = QRadialGradient(150, 150, 140)
        gradient.setColorAt(0, QColor(color_alpha(t.bg_card, 80)))
        gradient.setColorAt(0.5, QColor(color_alpha(t.bg_card, 50)))
        gradient.setColorAt(1, QColor(0, 0, 0, 0))
        p.setBrush(QBrush(gradient))
        p.setPen(Qt.NoPen)
        p.drawEllipse(10, 10, 280, 280)

        # 中心按钮
        center_gradient = QRadialGradient(150, 150, 30)
        center_gradient.setColorAt(0, QColor(color_alpha(t.neon_cyan, 30)))
        center_gradient.setColorAt(1, QColor(color_alpha(t.neon_cyan, 10)))
        p.setBrush(QBrush(center_gradient))
        pen = QPen(QColor(color_alpha(t.neon_cyan, 40)))
        pen.setWidth(1.5)
        p.setPen(pen)
        p.drawEllipse(125, 125, 50, 50)

        p.end()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        self.hide()
        super().focusOutEvent(event)
