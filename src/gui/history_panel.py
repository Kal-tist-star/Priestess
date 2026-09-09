"""主窗口 — 历史会话面板 mixin（从 main_window 拆分）"""

import os
import json
from datetime import datetime

from PyQt5.QtWidgets import (
    QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QFrame,
    QDialog, QDialogButtonBox,
)
from PyQt5.QtCore import Qt, QTimer, QSize
from PyQt5.QtGui import QIcon
from .styles import theme, mono_font, sans_font, color_alpha, get_menu_style
from .icons import IconProvider
from .toast import Toast
from ..utils.logger import get_logger

logger = get_logger(__name__)


class HistoryPanelMixin:
    """历史会话面板：展示/删除/导出/新建会话"""
    def _show_history(self):
        """显示会话历史面板"""
        if not hasattr(self, '_history_panel'):
            self._create_history_panel()
        self._refresh_history_list()
        self._history_panel.show()
        self._history_panel.raise_()
        # 动画滑入
        from PyQt5.QtCore import QPoint
        pr = self.rect()
        titlebar_h = 45
        w = 340
        target_x = 0
        self._history_panel.setGeometry(-w, titlebar_h, w, pr.height() - titlebar_h)
        self._history_panel.show()
        anim = QPropertyAnimation(self._history_panel, b"pos")
        anim.setDuration(250)
        anim.setStartValue(QPoint(-w, titlebar_h))
        anim.setEndValue(QPoint(target_x, titlebar_h))
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()
        self._history_anim = anim  # 保持引用

    def _hide_history(self):
        """隐藏会话历史面板"""
        if hasattr(self, '_history_panel') and self._history_panel.isVisible():
            from PyQt5.QtCore import QPoint
            w = self._history_panel.width()
            anim = QPropertyAnimation(self._history_panel, b"pos")
            anim.setDuration(200)
            anim.setStartValue(self._history_panel.pos())
            anim.setEndValue(QPoint(-w, self._history_panel.y()))
            anim.setEasingCurve(QEasingCurve.InCubic)
            anim.finished.connect(self._history_panel.hide)
            anim.start()
            self._history_anim = anim

    def _create_history_panel(self):
        """创建会话历史面板 — 现代设计"""
        from PyQt5.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QLabel, QPushButton
        t = theme()
        icons = IconProvider.instance(22)

        panel = QWidget(self)
        panel.setObjectName("historyPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏（增高以确保文字完整显示）
        header = QWidget()
        header.setFixedHeight(44)
        header.setStyleSheet(f"background: {t.header_bg};")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 8, 0)
        title = QLabel("◆ HISTORY")
        title.setFont(mono_font(10))
        title.setMinimumWidth(110)
        title.setStyleSheet(f"color: {t.neon_cyan}; background: transparent; border: none; font-weight: 700; padding: 0px;")
        hlay.addWidget(title)
        hlay.addStretch()

        # 新建会话按钮
        new_btn = QPushButton()
        new_btn.setFixedSize(28, 28)
        new_btn.setIcon(icons.plus())
        new_btn.setIconSize(QSize(18, 18))
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.setToolTip("新建会话")
        new_btn.setStyleSheet(f"""
            QPushButton {{ background: {color_alpha(t.neon_cyan, 8)}; border: 1px solid {color_alpha(t.neon_cyan, 15)}; border-radius: 7px; }}
            QPushButton:hover {{ background: {color_alpha(t.neon_cyan, 18)}; border-color: {t.neon_cyan}; }}
        """)
        new_btn.clicked.connect(self._new_session_from_history)
        hlay.addWidget(new_btn)

        # 清空按钮
        clear_btn = QPushButton()
        clear_btn.setFixedSize(28, 28)
        clear_btn.setIcon(icons.settings())
        clear_btn.setIconSize(QSize(18, 18))
        clear_btn.setCursor(Qt.PointingHandCursor)
        clear_btn.setToolTip("清空聊天记录")
        clear_btn.setStyleSheet(f"""
            QPushButton {{ background: {color_alpha(t.error, 8)}; border: 1px solid {color_alpha(t.error, 15)}; border-radius: 7px; }}
            QPushButton:hover {{ background: {color_alpha(t.error, 18)}; border-color: {t.error}; }}
        """)
        clear_btn.clicked.connect(self._clear_all_messages)
        hlay.addWidget(clear_btn)

        # 关闭按钮
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 28)
        close_btn.setFont(sans_font(12))
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                color: {t.text_secondary}; background: transparent; border: none; border-radius: 8px;
            }}
            QPushButton:hover {{ color: {t.neon_pink}; background: {color_alpha(t.neon_pink, 10)}; }}
        """)
        close_btn.clicked.connect(self._hide_history)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        # 分隔线
        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t.neon_cyan}, stop:1 transparent); border: none;")
        layout.addWidget(div)

        # 会话列表
        session_list = QListWidget()
        session_list.setObjectName("historyList")
        session_list.setStyleSheet(f"""
            QListWidget {{
                background: {t.bg_gradient_start};
                border: none; outline: none; padding: 4px;
            }}
            QListWidget::item {{
                color: {t.text_primary}; padding: 10px 12px; margin: 2px 4px;
                border-radius: 8px; background: transparent; border: none;
                font-size: 12px;
            }}
            QListWidget::item:selected {{
                background: {t.sidebar_active}; color: {t.neon_cyan};
            }}
            QListWidget::item:hover {{
                background: {color_alpha(t.neon_cyan, 8)};
            }}
        """)
        session_list.itemDoubleClicked.connect(self._on_history_item_clicked)
        session_list.setContextMenuPolicy(Qt.CustomContextMenu)
        session_list.customContextMenuRequested.connect(self._on_history_context_menu)
        layout.addWidget(session_list, 1)

        panel.setStyleSheet(f"""
            QWidget#historyPanel {{
                background: {t.bg_gradient_start};
                border-right: 1px solid {t.border};
            }}
        """)
        self._history_panel = panel
        self._history_list = session_list
        panel.hide()

    def _refresh_history_list(self):
        """刷新会话列表"""
        if not hasattr(self, '_history_list'):
            return
        self._history_list.clear()
        sessions = self.chat_manager.get_all_persona_sessions()
        for s in sessions:
            persona = s.get("persona_id", "?")
            title = s.get("title", "未命名")
            msg_count = s.get("message_count", 0)
            updated = s.get("updated_at")
            time_str = updated.strftime("%m/%d %H:%M") if updated else ""
            display = f"[{persona}] {title}\n  {msg_count}条消息 · {time_str}"
            item = QListWidgetItem(display)
            item.setData(Qt.UserRole, s.get("id", ""))
            self._history_list.addItem(item)

    def _on_history_item_clicked(self, item):
        """双击切换到选中的会话"""
        session_id = item.data(Qt.UserRole)
        if not session_id:
            return
        session = self.chat_manager.storage.load_session(session_id)
        if session:
            # 保存当前会话
            if self.chat_manager.current_session:
                self.chat_manager.storage.save_session(self.chat_manager.current_session)
            self.chat_manager.current_session = session
            self.chat_view._messages_loaded = False
            self.chat_view.clear_messages()
            self.chat_view.load_messages()
            self._update_persona_ui(session.persona_id)
            QTimer.singleShot(50, self.chat_view._scroll_bottom)
            self._hide_history()

    def _on_history_context_menu(self, pos):
        """历史列表右键菜单"""
        from .styles import get_menu_style
        item = self._history_list.itemAt(pos)
        if not item:
            return
        session_id = item.data(Qt.UserRole)
        menu = QMenu(self)
        menu.setStyleSheet(get_menu_style())

        delete_action = menu.addAction("◇ 删除会话")
        delete_action.triggered.connect(lambda: self._delete_session(session_id, item))

        clear_action = menu.addAction("◆ 清空记录")
        clear_action.triggered.connect(self._clear_all_messages)

        export_action = menu.addAction("◆ 导出会话")
        export_action.triggered.connect(lambda: self._export_session(session_id))

        menu.exec_(self._history_list.mapToGlobal(pos))

    def _delete_session(self, session_id, item):
        """删除会话"""
        if not session_id:
            return
        # 确认对话框
        reply = QMessageBox.question(
            self, "确认删除",
            "确定要删除这个会话吗？此操作不可撤销。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if reply == QMessageBox.Yes:
            self.chat_manager.storage.delete_session(session_id)
            # 如果删除的是当前会话，创建新会话
            if self.chat_manager.current_session and self.chat_manager.current_session.id == session_id:
                self.chat_manager.new_session_for_current_persona()
                self.chat_view._messages_loaded = False
                self.chat_view.clear_messages()
                self.chat_view.load_messages()
            self._refresh_history_list()
            Toast.success(self, "会话已删除")

    def _export_session(self, session_id):
        """导出会话为文件"""
        from PyQt5.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "导出会话", "", "Markdown (*.md);;JSON (*.json);;文本 (*.txt)"
        )
        if not path:
            return
        fmt = "md" if path.endswith(".md") else "json" if path.endswith(".json") else "txt"
        content = self.chat_manager.storage.export_session(session_id, fmt)
        if content:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            Toast.success(self, f"已导出到 {path.split('/')[-1]}")

    def _confirm_new_session(self) -> bool:
        """新建会话确认对话框"""
        t = theme()
        persona_name = ""
        if self.chat_manager.current_session:
            persona_name = self.chat_manager.current_session.persona_id

        msg = self.chat_manager.current_session
        msg_count = len(msg.messages) if msg else 0

        dialog = QMessageBox(self)
        dialog.setWindowTitle("新建会话")
        dialog.setIcon(QMessageBox.Question)
        dialog.setText(f"确定要创建新的会话吗？")
        info_parts = [f"当前角色：{persona_name}", f"当前会话消息数：{msg_count} 条"]
        dialog.setInformativeText("\n".join(info_parts) + "\n\n当前会话将被保存，新会话将使用相同角色。")
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        dialog.setDefaultButton(QMessageBox.No)
        dialog.button(QMessageBox.Yes).setText("创建新会话")
        dialog.button(QMessageBox.No).setText("取消")

        dialog.setStyleSheet(f"""
            QMessageBox {{
                background: {t.bg_card};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 12px;
            }}
            QMessageBox QLabel {{
                color: {t.text_primary};
                background: transparent;
                font-size: 13px;
            }}
            QMessageBox QPushButton {{
                background: {t.bg_hover};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
                font-size: 13px;
            }}
            QMessageBox QPushButton:hover {{
                border-color: {t.neon_cyan};
                color: {t.neon_cyan};
                background: {color_alpha(t.neon_cyan, 8)};
            }}
            QMessageBox QPushButton:default {{
                background: {color_alpha(t.neon_cyan, 15)};
                border-color: {t.neon_cyan};
                color: {t.neon_cyan};
            }}
        """)
        return dialog.exec_() == QMessageBox.Yes

    def _new_session_from_history(self):
        """从历史面板创建新会话（带确认）"""
        if not self._confirm_new_session():
            return
        session = self.chat_manager.new_session_for_current_persona()
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        self._update_persona_ui(session.persona_id)
        self._hide_history()
        Toast.success(self, "新会话已创建")

    def _new_session_from_sidebar(self):
        """从侧边栏创建新会话（带确认）"""
        if not self._confirm_new_session():
            return
        self._hide_settings()
        self._hide_history()
        self._hide_persona_panel()
        session = self.chat_manager.new_session_for_current_persona()
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        self._update_persona_ui(session.persona_id)
        Toast.success(self, "新会话已创建")

    def _clear_all_messages(self):
        """清空当前会话所有聊天记录（带确认）"""
        t = theme()
        if not self.chat_manager.current_session:
            Toast.warning(self, "没有活跃的会话")
            return

        msg_count = len(self.chat_manager.current_session.messages)

        dialog = QMessageBox(self)
        dialog.setWindowTitle("清空聊天记录")
        dialog.setIcon(QMessageBox.Warning)
        dialog.setText("确定要清空所有聊天记录吗？")
        dialog.setInformativeText(f"当前会话共有 {msg_count} 条消息。\n此操作不可撤销！")
        dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        dialog.setDefaultButton(QMessageBox.No)
        dialog.button(QMessageBox.Yes).setText("全部清空")
        dialog.button(QMessageBox.No).setText("取消")

        dialog.setStyleSheet(f"""
            QMessageBox {{
                background: {t.bg_card};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 12px;
            }}
            QMessageBox QLabel {{
                color: {t.text_primary};
                background: transparent;
                font-size: 13px;
            }}
            QMessageBox QPushButton {{
                background: {t.bg_hover};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
                font-size: 13px;
            }}
            QMessageBox QPushButton:hover {{
                border-color: {t.error};
                color: {t.error};
                background: {color_alpha(t.error, 8)};
            }}
        """)

        if dialog.exec_() != QMessageBox.Yes:
            return

        # 清空消息
        session = self.chat_manager.current_session
        session.messages.clear()
        self.chat_manager.storage.save_session(session)
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        Toast.success(self, "聊天记录已清空")

    # ── 角色切换面板 ────────────────────────────────────

    # 角色完整信息（用于面板卡片）
    _PERSONA_INFO = {
        "银狼": {
            "role": "黑客少女",
            "style": "慵懒淡漠 · 毒舌调侃",
            "color": "#00e5ff",
            "voice": "慵懒轻佻 · 175Hz",
            "mood_range": "30-60%",
            "avatar_file": "silver_wolf.png",
            "tagline": "「怎么样？别当真...」",
        },
        "凯尔希": {
            "role": "医疗专家",
            "style": "沉稳锐利 · 逻辑推理",
            "color": "#00ff88",
            "voice": "沉稳专业 · 165Hz",
            "mood_range": "0-15%",
            "avatar_file": "kelsier.png",
            "tagline": "「从专业角度看...」",
        },
        "流萤": {
            "role": "治愈艺术家",
            "style": "温柔恬静 · 细腻治愈",
            "color": "#ff6b9d",
            "voice": "轻柔治愈 · 185Hz",
            "mood_range": "50-80%",
            "avatar_file": "flare.png",
            "tagline": "「嗯...希望...」",
        },
        "普瑞赛斯": {
            "role": "文明终末守护者",
            "style": "沉静悲悯 · 宿命守护",
            "color": "#ffaa00",
            "voice": "低缓轻柔 · 160Hz",
            "mood_range": "0-20%",
            "avatar_file": "puresis.png",
            "tagline": "「请相信...救赎...」",
        },
    }
