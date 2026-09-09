"""桌面宠物覆盖层 — 参考 N.E.K.O. 的桌面精灵

可拖拽、可交互、会动的桌面小精灵。

功能:
  - 始终在桌面最上层
  - 可拖拽移动
  - 双击回到聊天窗口
  - 右键菜单（聊天/最小化/退出）
  - 自动切换表情
  - 点击互动反应

用法:
    from .desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona="银狼")
    pet.show()
"""

import random
from PyQt5.QtWidgets import (
    QWidget, QLabel, QMenu, QAction, QVBoxLayout, QGraphicsDropShadowEffect,
)
from PyQt5.QtCore import Qt, QPoint, QTimer, pyqtSignal
from PyQt5.QtGui import QPixmap, QPainter, QColor, QPen

from ..utils.path_utils import project_root
from .styles import theme, mono_font, color_alpha


class DesktopOverlay(QWidget):
    """桌面宠物覆盖层"""

    # 信号
    clicked = pyqtSignal()           # 单击
    double_clicked = pyqtSignal()    # 双击回到聊天
    emotion_changed = pyqtSignal(str) # 表情变化

    # 表情集合（使用现有chibi素材）
    EMOTIONS = {
        "idle":     "Sticker PPG 27 Silver Wolf LV.999 01.png",
        "happy":    "Sticker PPG 27 Silver Wolf LV.999 01.png",
        "smug":     "Sticker PPG 27 Silver Wolf LV.999 02.png",
        "thinking": "Sticker PPG 27 Silver Wolf LV.999 03.png",
        "surprised":"Sticker PPG 27 Silver Wolf LV.999 04.png",
        "angry":    "Sticker PPG 02 Silver Wolf 01.png",
        "sad":      "Sticker PPG 04 Silver Wolf 02.png",
        "shy":      "Sticker PPG 04 Silver Wolf 01.png",
        "love":     "Sticker PPG 19 Silver Wolf 01.png",
    }

    FIREFLY_EMOTIONS = {
        "idle":  "Sticker PPG 15 Firefly 01.png",
        "happy": "Sticker PPG 15 Firefly 01.png",
        "shy":   "Sticker PPG 15 Firefly 02.png",
        "sad":   "Sticker PPG 15 Firefly 03.png",
        "love":  "Sticker PPG 15 Firefly 04.png",
    }

    CHIBI_DIR = project_root() / "assets" / "chibi"

    def __init__(self, persona: str = "银狼", parent=None):
        super().__init__(parent)
        self._persona = persona
        self._current_emotion = "idle"
        self._dragging = False
        self._drag_pos = QPoint()
        self._pet_size = 120

        # 窗口属性
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.Tool |
            Qt.WindowStaysOnTopHint |
            Qt.SubWindow
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)

        self._init_ui()
        self._init_menu()

        # 初始位置（右下角）
        screen = self.screen().availableGeometry()
        self.move(
            screen.width() - self._pet_size - 60,
            screen.height() - self._pet_size - 80,
        )
        self.resize(self._pet_size + 20, self._pet_size + 40)

        # 随机表情切换
        self._emotion_timer = QTimer(self)
        self._emotion_timer.timeout.connect(self._random_emotion)
        self._emotion_timer.start(8000)

        # 注意：此窗口基于 UpdateLayeredWindow 绘制，逐帧移动/缩放会触发
        # UpdateLayeredWindowIndirect 报错并刷屏日志，故不做弹跳/呼吸等物理动画

    def _init_ui(self):
        """初始化UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(4)

        # 角色图片
        self._image_label = QLabel()
        self._image_label.setFixedSize(self._pet_size, self._pet_size)
        self._image_label.setAlignment(Qt.AlignCenter)
        self._image_label.setStyleSheet("background: transparent;")
        self._update_image("idle")

        # 阴影效果（发光）
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(20)
        shadow.setColor(QColor(128, 0, 255, 60))
        shadow.setOffset(0, 0)
        self._image_label.setGraphicsEffect(shadow)

        layout.addWidget(self._image_label)

        # 名字标签
        self._name_label = QLabel(self._persona)
        self._name_label.setAlignment(Qt.AlignCenter)
        self._name_label.setFont(mono_font(10))
        self._name_label.setFixedHeight(18)
        self._name_label.setStyleSheet(f"""
            QLabel {{
                color: {theme().neon_cyan};
                background: transparent;
                border: none;
            }}
        """)
        layout.addWidget(self._name_label)

        layout.addStretch()

    def _init_menu(self):
        """初始化右键菜单"""
        self._menu = QMenu(self)
        self._menu.setStyleSheet(f"""
            QMenu {{
                background: {theme().bg_card};
                color: {theme().text_primary};
                border: 1px solid {theme().border};
                border-radius: 8px;
                padding: 4px;
            }}
            QMenu::item {{
                padding: 6px 20px;
                border-radius: 4px;
            }}
            QMenu::item:selected {{
                background: {color_alpha(theme().neon_cyan, 15)};
                color: {theme().neon_cyan};
            }}
        """)

        chat_action = self._menu.addAction("💬 打开聊天")
        chat_action.triggered.connect(self.double_clicked.emit)

        self._menu.addSeparator()

        minimize_action = self._menu.addAction("➖ 最小化")
        minimize_action.triggered.connect(self.minimize_mode)

        self._menu.addSeparator()

        hide_action = self._menu.addAction("❌ 隐藏")
        hide_action.triggered.connect(self.hide)

    def set_persona(self, persona: str):
        """切换角色"""
        self._persona = persona

    def persona(self) -> str:
        return getattr(self, '_persona', '银狼')

    def set_emotion(self, emotion: str):
        """设置表情"""
        if emotion != self._current_emotion:
            self._current_emotion = emotion
            self._update_image(emotion)
            self.emotion_changed.emit(emotion)

    def _update_image(self, emotion: str):
        """更新表情图片"""
        emotions = self.FIREFLY_EMOTIONS if self.persona() == "流萤" else self.EMOTIONS
        filename = emotions.get(emotion, emotions["idle"])
        path = str(self.CHIBI_DIR / filename)

        if __import__('os').path.exists(path):
            pixmap = QPixmap(path)
            scaled = pixmap.scaled(
                self._pet_size, self._pet_size,
                Qt.KeepAspectRatio, Qt.SmoothTransformation,
            )
            self._image_label.setPixmap(scaled)

    def _random_emotion(self):
        """随机切换表情"""
        emotions = list(self.EMOTIONS.keys())
        if random.random() < 0.3:
            new_emotion = random.choice(emotions[:4])  # 正面表情
        else:
            new_emotion = "idle"
        self.set_emotion(new_emotion)

    def minimize_mode(self):
        """最小化模式 — 缩小到 40px"""
        if self._pet_size == 40:
            self._pet_size = 120
        else:
            self._pet_size = 40
        self.resize(self._pet_size + 20, self._pet_size + 40)
        self._update_image(self._current_emotion)
        self._name_label.setVisible(self._pet_size > 60)

    # ── 鼠标事件 ──

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
            self.clicked.emit()
        elif event.button() == Qt.RightButton:
            self._menu.exec_(event.globalPos())

    def mouseMoveEvent(self, event):
        if self._dragging:
            self.move(event.globalPos() - self._drag_pos)

    def mouseReleaseEvent(self, event):
        self._dragging = False

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.double_clicked.emit()

    def enterEvent(self, event):
        """鼠标进入时切换开心表情"""
        if self._pet_size < 80:
            return
        self.set_emotion("happy")

    def leaveEvent(self, event):
        """鼠标离开时恢复默认表情"""
        self.set_emotion("idle")

    def show_and_dance(self):
        """显示并切换开心表情"""
        self.show()
        self.set_emotion("happy")
