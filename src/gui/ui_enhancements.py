"""UI 增强模块 — Toast通知增强 + 消息动画 + 快捷键面板"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QDialog, QScrollArea, QGraphicsOpacityEffect,
)
from PyQt5.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve, QPoint
from PyQt5.QtGui import QPainter, QColor, QPen, QBrush, QFont

from .styles import theme, apply_px_font, color_alpha
from .toast import Toast


# ── 消息入场动画 ──

def animate_widget_enter(widget: QWidget, from_bottom: bool = True):
    """为 Widget 添加入场动画"""
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    effect.setOpacity(0)

    anim = QPropertyAnimation(effect, b"opacity")
    anim.setDuration(300)
    anim.setStartValue(0)
    anim.setEndValue(1)
    anim.setEasingCurve(QEasingCurve.OutCubic)
    anim.start()

    if from_bottom:
        pos_anim = QPropertyAnimation(widget, b"pos")
        start_pos = widget.pos() + QPoint(0, 30)
        end_pos = widget.pos()
        pos_anim.setDuration(300)
        pos_anim.setStartValue(start_pos)
        pos_anim.setEndValue(end_pos)
        pos_anim.setEasingCurve(QEasingCurve.OutBack)
        pos_anim.start()


# ── 平滑滚动 ──

def smooth_scroll_to_bottom(scroll_area: QScrollArea):
    """平滑滚动到底部"""
    vbar = scroll_area.verticalScrollBar()
    if vbar:
        start = vbar.value()
        end = vbar.maximum()

        anim = QPropertyAnimation(vbar, b"value")
        anim.setDuration(200)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()


# ── 快捷键参考面板 ──

SHORTCUTS = {
    "聊天": [
        ("Enter", "发送消息"),
        ("Shift+Enter", "换行"),
        ("Ctrl+Enter", "发送消息"),
        ("Ctrl+F", "搜索消息"),
        ("Ctrl+N", "新建会话（带确认）"),
        ("Ctrl+Shift+Del", "清空聊天记录"),
    ],
    "导航": [
        ("Ctrl+T", "切换主题"),
        ("Ctrl+H", "历史记录"),
        ("Ctrl+P", "角色管理（开/关）"),
        ("Ctrl+1..4", "切换角色（列表第 1..4 位）"),
        ("Esc", "关抽屉回聊天 / 朗读中则中止朗读"),
        ("Ctrl+K", "快捷键参考"),
    ],
    "语音": [
        ("Caps Lock", "按住说话（需开启）"),
    ],
    "游戏": [
        ("Ctrl+G", "切换游戏模式"),
    ],
}


class ShortcutPanel(QDialog):
    """快捷键参考面板"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("⌨ 快捷键参考")
        self.setMinimumSize(400, 350)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        t = theme()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # 标题
        title = QLabel("⌨ 快捷键参考")
        apply_px_font(title, 16, "mono")
        title.setStyleSheet(f"color: {t.neon_cyan}; background: transparent; font-weight: bold;")
        layout.addWidget(title)

        # 内容
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(16)

        for category, keys in SHORTCUTS.items():
            # 分类标题
            cat_label = QLabel(category)
            apply_px_font(cat_label, 12, "mono")
            cat_label.setStyleSheet(f"color: {t.text_secondary}; background: transparent; border-bottom: 1px solid {t.border}; padding-bottom: 4px;")
            content_layout.addWidget(cat_label)

            for key, desc in keys:
                row = QHBoxLayout()
                key_label = QLabel(key)
                apply_px_font(key_label, 11, "mono")
                key_label.setStyleSheet(f"""
                    color: {t.neon_cyan}; background: {color_alpha(t.neon_cyan, 10)};
                    border: 1px solid {color_alpha(t.neon_cyan, 20)};
                    border-radius: 6px; padding: 3px 10px; min-width: 100px;
                """)
                key_label.setAlignment(Qt.AlignCenter)
                row.addWidget(key_label)

                desc_label = QLabel(desc)
                apply_px_font(desc_label, 11, "mono")
                desc_label.setStyleSheet(f"color: {t.text_primary}; background: transparent;")
                row.addWidget(desc_label, 1)
                content_layout.addLayout(row)

        content_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)

        # 关闭按钮
        close_btn = QPushButton("关闭 (Esc)")
        apply_px_font(close_btn, 11, "mono")
        close_btn.clicked.connect(self.close)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: {color_alpha(t.neon_cyan, 10)};
                color: {t.text_secondary}; border: 1px solid {t.border};
                border-radius: 8px; padding: 8px;
            }}
            QPushButton:hover {{ color: {t.neon_cyan}; }}
        """)
        layout.addWidget(close_btn)

        self.setStyleSheet(f"""
            QDialog {{
                background: {t.bg_card};
                border: 1px solid {t.border};
                border-radius: 16px;
            }}
        """)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        super().keyPressEvent(event)


# ── 消息气泡分组辅助 ──

class MessageGrouper:
    """消息分组器 — 合并连续短时间内的同角色消息"""

    GROUP_INTERVAL_SEC = 60  # 60秒内的消息合并显示

    def __init__(self):
        self._last_role = None
        self._last_time = None

    def should_group(self, role: str, timestamp) -> bool:
        """判断是否应该和上一条消息合并显示"""
        from datetime import datetime
        now = timestamp if isinstance(timestamp, datetime) else datetime.now()

        if self._last_role != role:
            return False

        if self._last_time:
            diff = (now - self._last_time).total_seconds()
            return diff < self.GROUP_INTERVAL_SEC

        return False

    def update(self, role: str, timestamp):
        """更新最后消息信息"""
        self._last_role = role
        self._last_time = timestamp


# ── QGraphicsOpacityEffect 导入 ──
from PyQt5.QtWidgets import QGraphicsOpacityEffect
