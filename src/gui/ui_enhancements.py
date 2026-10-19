"""UI 增强模块 — 快捷键参考面板"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QDialog, QScrollArea,
)
from PyQt6.QtCore import Qt

from .styles import theme, apply_px_font, color_alpha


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
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        t = theme()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # 标题
        title = QLabel("⌨ 快捷键参考")
        apply_px_font(title, 16, "mono", bold=True)
        # 字重**只由登记下发**(F3 收尾 2026-09-16): 表里原本还有一条 `font-weight: bold;`,
        # 那是同一属性的**第二个**写入者 —— QSS 是确定性赢家, 登记值形同虚设
        # (见 test_chat_glass.py::test_qss_never_writes_a_registered_px_font)。
        title.setObjectName("shortcutTitle")
        title.setStyleSheet(f"#shortcutTitle {{ color: {t.neon_cyan}; background: transparent; }}")
        layout.addWidget(title)

        # 内容
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setObjectName("shortcutScroll")
        scroll.setStyleSheet("#shortcutScroll { border: none; background: transparent; }")
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(16)

        for category, keys in SHORTCUTS.items():
            # 分类标题
            cat_label = QLabel(category)
            apply_px_font(cat_label, 12, "mono")
            cat_label.setObjectName("shortcutCat")
            cat_label.setStyleSheet(f"#shortcutCat {{ color: {t.text_secondary}; background: transparent; border-bottom: 1px solid {t.border}; padding-bottom: 4px; }}")
            content_layout.addWidget(cat_label)

            for key, desc in keys:
                row = QHBoxLayout()
                key_label = QLabel(key)
                apply_px_font(key_label, 11, "mono")
                key_label.setObjectName("shortcutKey")
                key_label.setStyleSheet(f"""
                    #shortcutKey {{ color: {t.neon_cyan}; background: {color_alpha(t.neon_cyan, 10)};
                    border: 1px solid {color_alpha(t.neon_cyan, 20)};
                    border-radius: 6px; padding: 3px 10px; min-width: 100px;
                    }}
                """)
                key_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                row.addWidget(key_label)

                desc_label = QLabel(desc)
                apply_px_font(desc_label, 11, "mono")
                desc_label.setObjectName("shortcutDesc")
                desc_label.setStyleSheet(f"#shortcutDesc {{ color: {t.text_primary}; background: transparent; }}")
                row.addWidget(desc_label, 1)
                content_layout.addLayout(row)

        content_layout.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll)

        # 关闭按钮
        close_btn = QPushButton("关闭 (Esc)")
        apply_px_font(close_btn, 11, "mono")
        close_btn.clicked.connect(self.close)
        close_btn.setObjectName("shortcutCloseBtn")
        close_btn.setStyleSheet(f"""
            QPushButton#shortcutCloseBtn {{
                background: {color_alpha(t.neon_cyan, 10)};
                color: {t.text_secondary}; border: 1px solid {t.border};
                border-radius: 8px; padding: 8px;
            }}
            QPushButton#shortcutCloseBtn:hover {{ color: {t.neon_cyan}; }}
        """)
        layout.addWidget(close_btn)

        self.setObjectName("shortcutPanel")
        self.setStyleSheet(f"""
            #shortcutPanel {{
                background: {t.bg_card};
                border: 1px solid {t.border};
                border-radius: 16px;
            }}
        """)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        super().keyPressEvent(event)
