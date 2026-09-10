"""聊天视图 V5 — N.E.K.O. 风格参考

视觉语言：柔和紫黑底 + 霓虹青渐变气泡 + 圆角毛玻璃输入区 + 紧凑布局
参考：Project N.E.K.O. 的 Steam UI 设计
"""

import asyncio
import os
import math
from datetime import datetime
from enum import Enum
from typing import Optional

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton,
    QScrollArea, QFrame, QLabel, QSizePolicy, QGraphicsDropShadowEffect,
    QMenu, QWidgetAction, QTextBrowser,
)
from PyQt5.QtCore import Qt, pyqtSignal, QTimer, QPropertyAnimation, QEasingCurve, QEvent
from PyQt5.QtGui import (
    QFont, QColor, QPainter, QPainterPath, QPixmap,
    QLinearGradient, QBrush, QPen, QRadialGradient,
)

from .styles import (
    theme, mono_font, sans_font,
    get_neon_button_style, get_glass_input_style, get_menu_style,
    get_scrollable_style, get_input_area_style, color_alpha,
)
from .sw_decor import PixelLabel, PixelButton, StatusDot, NeonDivider, ScanlineOverlay, NeonRing
from .bg_grid import BackgroundGrid
from .chat_widgets import AvatarLabel, WaveformWidget
from .chibi_pet import ChibiPet
from .radial_menu import RadialMenu
from ..utils.path_utils import project_root


class CallState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"


class ChatView(QWidget):
    """聊天视图 — 主聊天区"""
    message_sent = pyqtSignal(str)
    image_sent = pyqtSignal(str, str)  # (text, base64_image)
    stop_requested = pyqtSignal()
    call_toggled = pyqtSignal()
    voice_toggled = pyqtSignal(bool)
    settings_requested = pyqtSignal()
    persona_switch_requested = pyqtSignal(str)
    wechat_toggled = pyqtSignal()
    wechat_revoke_requested = pyqtSignal()
    speak_stop_requested = pyqtSignal()

    def __init__(self, chat_manager, config_manager, parent=None):
        super().__init__(parent)
        self.chat_manager = chat_manager
        self.config_manager = config_manager
        self.call_state = CallState.IDLE
        self._messages_loaded = False
        self._current_persona = ""
        self._thinking_frame = 0
        self._game_chat_mode = False

        self.init_ui()

    def init_ui(self):
        self.setObjectName("chatArea")
        t = theme()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── 消息滚动区 ──
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(get_scrollable_style())

        self.msg_container = QWidget()
        self.msg_container.setStyleSheet("background: transparent;")
        self.msg_layout = QVBoxLayout(self.msg_container)
        self.msg_layout.setContentsMargins(20, 16, 20, 16)
        self.msg_layout.setSpacing(8)
        self.msg_layout.addStretch()

        self.scroll.setWidget(self.msg_container)
        layout.addWidget(self.scroll)

        # 背景六边形底纹
        self.bg_grid = BackgroundGrid(self.scroll)
        self.bg_grid.setGeometry(0, 0, 4000, 4000)
        self.bg_grid.lower()

        # 扫描线覆盖
        self.scanline = ScanlineOverlay(self.scroll)
        self.scanline.setGeometry(0, 0, 4000, 4000)
        self.scanline.setAttribute(Qt.WA_TransparentForMouseEvents)

        # ── 声波纹区域（通话中显示） ──
        self.waveform_widget = WaveformWidget(self)
        self.waveform_widget.hide()
        layout.addWidget(self.waveform_widget)

        # ── 通话状态文字 ──
        self.call_status_label = PixelLabel("", "#00e5ff", 10)
        self.call_status_label.setAlignment(Qt.AlignCenter)
        self.call_status_label.hide()
        self.call_status_label.installEventFilter(self)  # 朗读中点击可中止
        layout.addWidget(self.call_status_label)

        # ── 思考动画 + 停止按钮 ──
        self.thinking_row = QWidget()
        self.thinking_row.setStyleSheet("background: transparent;")
        self.thinking_row.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        thinking_layout = QHBoxLayout(self.thinking_row)
        thinking_layout.setContentsMargins(28, 3, 28, 3)

        # 加载环
        self._loading_ring = NeonRing(self, size=28)
        thinking_layout.addWidget(self._loading_ring)

        self.thinking_label = PixelLabel("", "#ff2d78", 11)
        thinking_layout.addWidget(self.thinking_label)
        thinking_layout.addStretch()

        self.stop_btn = PixelButton("■ STOP", "#ff2d78")
        self.stop_btn.clicked.connect(self._on_stop)
        self.stop_btn.hide()
        thinking_layout.addWidget(self.stop_btn)
        self.thinking_row.hide()
        layout.addWidget(self.thinking_row)

        # ── 底部输入区 ──
        self.input_container = QFrame()
        self.input_container.setObjectName("inputContainer")
        self.input_container.setStyleSheet(get_input_area_style())
        self.input_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        ia = QHBoxLayout(self.input_container)
        ia.setContentsMargins(12, 6, 12, 6)
        ia.setSpacing(8)

        # ── 角色 Chibi 头像（桌宠组件）──
        self.chibi_label = ChibiPet(size=48)
        ia.addWidget(self.chibi_label)

        # ── 折叠菜单按钮 ──
        self.tool_menu_btn = QPushButton("⋯")
        self.tool_menu_btn.setFixedSize(36, 36)
        self.tool_menu_btn.setCursor(Qt.PointingHandCursor)
        self.tool_menu_btn.setToolTip("更多功能")
        self.tool_menu_btn.setStyleSheet(f"""
            QPushButton {{
                background: {t.bg_card};
                color: {t.text_hint};
                border: 1px solid {t.border};
                border-radius: 10px;
                /* font-size controlled by setFont */
                font-weight: bold;
            }}
            QPushButton:hover {{
                color: {t.neon_cyan};
                border-color: {color_alpha(t.neon_cyan, 40)};
                background: {t.bg_hover};
            }}
        """)
        self.tool_menu_btn.clicked.connect(self._show_tool_menu)
        ia.addWidget(self.tool_menu_btn)

        # ── 输入框 ──
        self.input_field = QTextEdit()
        self.input_field.setPlaceholderText("输入消息... (Enter 发送, Shift+Enter 换行)")
        self.input_field.setMaximumHeight(110)
        self.input_field.setMinimumHeight(48)
        self.input_field.setAcceptRichText(False)
        self.input_field.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.input_field.installEventFilter(self)
        self._style_input_box(t)
        ia.addWidget(self.input_field, 1)

        # ── 字数统计 ──
        self.char_count = QLabel("")
        self.char_count.setFont(mono_font(9))
        self.char_count.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none;")
        self.char_count.setAlignment(Qt.AlignRight | Qt.AlignBottom)
        ia.addWidget(self.char_count)

        # ── 图片按钮 ──
        self._pending_image = None  # base64 string
        self.image_btn = QPushButton("◇")
        self.image_btn.setFont(mono_font(14))
        self.image_btn.setCursor(Qt.PointingHandCursor)
        self.image_btn.setFixedSize(40, 40)
        self.image_btn.setToolTip("发送图片")
        self.image_btn.setStyleSheet(f"""
            QPushButton {{
                background: {t.bg_card};
                color: {t.text_hint};
                border: 1px solid {t.border};
                border-radius: 12px;
            }}
            QPushButton:hover {{
                color: {t.neon_purple};
                border-color: {color_alpha(t.neon_purple, 40)};
                background: {color_alpha(t.neon_purple, 8)};
            }}
        """)
        self.image_btn.clicked.connect(self._pick_image)
        ia.addWidget(self.image_btn)

        # ── 发送按钮 ──
        self.send_btn = QPushButton("↑")
        self.send_btn.setFont(mono_font(14))
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedSize(48, 40)
        self.send_btn.setStyleSheet(get_neon_button_style("primary"))
        self.send_btn.clicked.connect(self._send)
        ia.addWidget(self.send_btn)

        layout.addWidget(self.input_container)

        # ── 隐藏工具按钮（由折叠菜单代理） ──
        self.voice_btn = QPushButton()
        self.voice_btn.setCheckable(True)
        self.voice_btn.toggled.connect(self._on_voice_toggled)

        self.call_btn = QPushButton()
        self.call_btn.setCheckable(True)
        self.call_btn.toggled.connect(self._on_call_toggled)

        self.game_chat_btn = QPushButton()
        self.game_chat_btn.setCheckable(True)
        self.game_chat_btn.toggled.connect(self._on_game_chat_toggled)

        self.game_mode_button = QPushButton()
        self.game_mode_button.setCheckable(True)
        self.game_mode_button.toggled.connect(self._on_game_mode_toggled)

        self.wechat_btn = QPushButton()
        self.wechat_btn.setCheckable(True)
        self.wechat_btn.toggled.connect(self._on_wechat_toggled)

        # 思考动画定时器
        self.think_timer = QTimer(self)
        self.think_timer.timeout.connect(self._animate_thinking)

        # 字数统计
        self.input_field.textChanged.connect(self._update_char_count)

    def _style_input_box(self, t):
        self.input_field.setStyleSheet(f"""
            QTextEdit {{
                background: {t.bg_card};
                border: 1px solid {t.border};
                border-radius: 14px;
                padding: 6px 14px;
                /* font-size controlled by setFont */
                color: {t.text_primary};
                selection-background-color: {color_alpha(t.neon_cyan, 25)};
                selection-color: {t.text_primary};
            }}
            QTextEdit:focus {{
                border-color: {t.neon_cyan};
                background: {t.bg_hover};
            }}
            QTextEdit:hover {{
                border-color: {t.border_glow};
            }}
        """)

    # ── 折叠菜单 ──────────────────────────────────────

    def _show_tool_menu(self):
        if not hasattr(self, '_radial_menu'):
            self._radial_menu = RadialMenu(self)
            self._radial_menu.add_item("🎤", "语音输入", lambda: self.voice_btn.toggle())
            self._radial_menu.add_item("📞", "通话模式", lambda: self.call_btn.toggle())
            self._radial_menu.add_item("🎮", "游戏模式", lambda: self.game_mode_button.toggle())
            self._radial_menu.add_item("🔍", "搜索消息", self._show_search)
            self._radial_menu.add_item("💬", "微信连接", lambda: self.wechat_btn.toggle())
        center = self.tool_menu_btn.mapToGlobal(self.tool_menu_btn.rect().center())
        self._radial_menu.popup(center)

    # ── 工具按钮代理 ──────────────────────────────────

    def _on_voice_toggled(self, checked):
        self.voice_toggled.emit(checked)

    def _on_call_toggled(self, checked):
        self.call_toggled.emit()

    def _on_game_chat_toggled(self, checked):
        self._game_chat_mode = checked

    def _on_game_mode_toggled(self, checked):
        self.chat_manager.set_game_mode(checked)
        if checked:
            self.chat_manager.start_screen_monitoring()
        else:
            self.chat_manager.stop_screen_monitoring()

    def _on_wechat_toggled(self, checked):
        self.wechat_toggled.emit()

    def _on_wechat_revoke(self):
        self.wechat_revoke_requested.emit()

    # ── Chibi 情绪切换 ────────────────────────────────

    def set_chibi_emotion(self, emotion: str = "default"):
        mapping = {
            "default": "默认", "happy": "开心", "smug": "得意",
            "thinking": "思考", "surprised": "惊讶", "angry": "生气",
            "sad": "伤心", "love": "爱",
        }
        self.chibi_label.set_emotion(mapping.get(emotion, "默认"))

    # ── 事件处理 ──────────────────────────────────────

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def eventFilter(self, obj, event):
        if obj == self.input_field and event.type() == event.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if event.modifiers() & Qt.ShiftModifier:
                    return False  # Shift+Enter 换行
                self._send()
                return True
        return super().eventFilter(obj, event)

    def _pick_image(self):
        """选择图片文件"""
        from PyQt5.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图片", "",
            "图片文件 (*.png *.jpg *.jpeg *.gif *.webp *.bmp)"
        )
        if not path:
            return
        import base64
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("utf-8")
        self._pending_image = data
        # 显示预览
        fname = os.path.basename(path)
        self.image_btn.setText("📎")
        self.image_btn.setToolTip(f"已附加: {fname}")
        print(f"[ChatView] 已附加图片: {fname} ({len(data)} bytes base64)")

    def _send(self):
        text = self.input_field.toPlainText().strip()
        if not text and not self._pending_image:
            return
        # 输入长度限制
        MAX_INPUT = 2000
        if len(text) > MAX_INPUT:
            text = text[:MAX_INPUT]
            print(f"[ChatView] 输入已截断到 {MAX_INPUT} 字符")
        self.input_field.clear()
        # 发送带图片的消息
        if self._pending_image:
            self._add_message("user", text or "[图片]")
            self.image_sent.emit(text, self._pending_image)
            self._pending_image = None
            self.image_btn.setText("🖼")
            self.image_btn.setToolTip("发送图片")
        else:
            self._add_message("user", text)
            self.message_sent.emit(text)
        self._show_thinking(self._current_persona)

    def _on_stop(self):
        self.stop_requested.emit()
        self._hide_thinking()

    def _update_char_count(self):
        """更新字数统计显示"""
        MAX_INPUT = 2000
        count = len(self.input_field.toPlainText())
        if count > MAX_INPUT * 0.8:
            self.char_count.setText(f"{count}/{MAX_INPUT}")
            self.char_count.setStyleSheet(f"color: #ff2d78; background: transparent; border: none;")
        elif count > 0:
            self.char_count.setText(str(count))
            self.char_count.setStyleSheet(f"color: {theme().text_hint}; background: transparent; border: none;")
        else:
            self.char_count.setText("")

    def _toggle_call(self):
        self.call_toggled.emit()

    # ── 思考动画 ──────────────────────────────────────

    def _show_thinking(self, persona_name: str = ""):
        self.thinking_row.show()
        self.stop_btn.show()
        self._loading_ring.show()
        self._thinking_frame = 0
        # 根据人设定制输入提示
        typing_texts = {
            "银狼": "正在hack",
            "普瑞赛斯": "正在思考",
            "凯尔希": "正在分析",
            "流萤": "正在组织语言",
        }
        base = typing_texts.get(persona_name, "正在输入")
        self._thinking_base = base
        self.thinking_label.setText(base)
        self.think_timer.start(400)
        # 安全超时：60秒后自动隐藏（防止卡死）
        QTimer.singleShot(60000, self._hide_thinking)

    def _hide_thinking(self):
        self.think_timer.stop()
        self.thinking_row.hide()
        self.stop_btn.hide()
        self._loading_ring.hide()

    def _animate_thinking(self):
        dots = ["   ", ".", "..", "..."]
        base = getattr(self, '_thinking_base', '正在输入')
        self.thinking_label.setText(base + dots[self._thinking_frame % 4])
        self._thinking_frame += 1

    # ── 里程碑通知 ──────────────────────────────────────

    def _add_milestone_notification(self, milestone: dict):
        """在聊天区显示里程碑解锁通知"""
        t = theme()
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(20, 8, 20, 8)

        # 居中的通知卡片
        card = QWidget()
        card.setStyleSheet(f"""
            QWidget {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {color_alpha(t.neon_cyan, 15)},
                    stop:0.5 {color_alpha(t.primary, 15)},
                    stop:1 {color_alpha(t.neon_cyan, 15)});
                border: 1px solid {color_alpha(t.neon_cyan, 30)};
                border-radius: 16px;
                padding: 6px 16px;
            }}
        """)
        card_layout = QHBoxLayout(card)
        card_layout.setContentsMargins(12, 6, 12, 6)
        card_layout.setSpacing(8)

        icon_label = QLabel(milestone.get("icon", "🏆"))
        icon_label.setFont(mono_font(16))
        icon_label.setStyleSheet("background: transparent; border: none;")
        card_layout.addWidget(icon_label)

        text = f"{milestone.get('name', '里程碑')} — {milestone.get('desc', '')}"
        text_label = QLabel(text)
        text_label.setFont(mono_font(10))
        text_label.setStyleSheet(f"color: {t.neon_cyan}; background: transparent; border: none; font-weight: bold;")
        card_layout.addWidget(text_label)

        row_layout.addStretch()
        row_layout.addWidget(card)
        row_layout.addStretch()

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, row)
        QTimer.singleShot(80, self._scroll_bottom_cached)

    # ── 消息气泡 ──────────────────────────────────────

    def _add_time_separator(self, msg_time):
        """插入时间分隔线（今天 14:30 / 昨天 / 3天前 / 2024-01-15）"""
        from datetime import datetime, timedelta
        t = theme()
        now = datetime.now()
        delta = now - msg_time

        if delta.days == 0:
            time_text = f"今天 {msg_time.strftime('%H:%M')}"
        elif delta.days == 1:
            time_text = f"昨天 {msg_time.strftime('%H:%M')}"
        elif delta.days < 7:
            time_text = f"{delta.days}天前 {msg_time.strftime('%H:%M')}"
        else:
            time_text = msg_time.strftime("%Y-%m-%d %H:%M")

        sep_widget = QWidget()
        sep_widget.setStyleSheet("background: transparent;")
        sep_layout = QHBoxLayout(sep_widget)
        sep_layout.setContentsMargins(20, 8, 20, 8)

        line1 = QWidget()
        line1.setFixedHeight(1)
        line1.setStyleSheet(f"background: {t.border};")
        sep_layout.addWidget(line1)

        label = QLabel(time_text)
        label.setFont(mono_font(9))
        label.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none; padding: 0 8px;")
        sep_layout.addWidget(label)

        line2 = QWidget()
        line2.setFixedHeight(1)
        line2.setStyleSheet(f"background: {t.border};")
        sep_layout.addWidget(line2)

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, sep_widget)

    def _add_message(self, role, content, persona_name=None, timestamp=None):
        from ..services.sticker_service import parse_stickers
        from datetime import datetime as _dt

        t = theme()
        msg_time = timestamp if timestamp else _dt.now()
        now = _dt.now()

        # ── 消息分组：同角色 + 2分钟内 → 连续消息（隐藏头像、合并时间戳）──
        is_continuation = False
        if hasattr(self, '_last_msg_role') and self._last_msg_time:
            if self._last_msg_role == role:
                gap = (msg_time - self._last_msg_time).total_seconds()
                if abs(gap) < 120:
                    is_continuation = True
        self._last_msg_role = role

        # 超过5分钟 → 时间分隔线
        if hasattr(self, '_last_sep_time') and self._last_sep_time:
            if (msg_time - self._last_sep_time).total_seconds() > 300:
                self._add_time_separator(msg_time)
                is_continuation = False  # 时间线打断连续分组
        if not is_continuation:
            self._last_sep_time = msg_time
        self._last_msg_time = msg_time

        row = QWidget()
        row.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(row)
        # 连续消息用更小边距
        vm = 1 if is_continuation else 5
        row_layout.setContentsMargins(16, vm, 20, vm)
        row_layout.setSpacing(8)

        # ── 头像（连续消息时隐藏，用透明占位保持布局）──
        avatar_text = "你" if role == "user" else (persona_name or "AI")[0]
        avatar_path = None if role == "user" else AvatarLabel.get_avatar_path(persona_name or "")
        avatar = AvatarLabel(avatar_text, "#95EC69" if role == "user" else t.neon_cyan, 34, avatar_path)
        if is_continuation:
            avatar.setVisible(False)

        # ── 气泡阴影（统一为所有气泡添加微妙层次）──
        def _add_shadow(widget):
            shadow = QGraphicsDropShadowEffect()
            shadow.setBlurRadius(8)
            shadow.setOffset(0, 1)
            shadow.setColor(QColor(0, 0, 0, 20))
            widget.setGraphicsEffect(shadow)

        # 解析表情包标签
        sticker_paths = []
        display_content = content
        if role == "assistant":
            display_content, sticker_paths = parse_stickers(content, persona_name or self._current_persona)

        # 消息内容区
        content_widget = QWidget()
        content_widget.setStyleSheet("background: transparent;")
        content_col = QVBoxLayout(content_widget)
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(2)

        MAX_BUBBLE = 520
        PAD_H = 24   # 水平内边距 (12+12) — 紧致适配
        PAD_V = 20

        from .styles import get_base_font_size
        base = get_base_font_size()

        # ── 气泡 ──
        if role == "user":
            bubble = QLabel(display_content)
            bubble.setFont(sans_font(13))
            bubble.setTextFormat(Qt.PlainText)

            fm = bubble.fontMetrics()
            text_w = fm.horizontalAdvance(display_content)
            # stylesheet padding: 10px上下 12px左右 → 左右共24px
            PAD_LR = 24
            if text_w > MAX_BUBBLE - PAD_LR:
                bubble.setWordWrap(True)
                bubble.setFixedWidth(MAX_BUBBLE)
                bubble.setMinimumHeight(20)
            else:
                bubble.setWordWrap(False)
                bubble.setFixedWidth(text_w + PAD_LR)

            bubble.setStyleSheet(f"""
                QLabel {{
                    background: {t.bubble_user};
                    color: {t.bubble_user_text};
                    border-radius: 10px 10px 4px 10px;
                    border: none;
                    padding: 10px 12px;
                    font-size: {base}px;
                }}
            """)
            _add_shadow(bubble)
            content_col.addWidget(bubble)

        else:
            from ..utils.markdown_renderer import render_markdown
            bubble = QTextBrowser()
            bubble.setOpenExternalLinks(True)
            bubble.setReadOnly(True)
            bubble.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            bubble.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            bubble.setFont(sans_font(13))

            # 先用无换行模式让Qt计算自然宽度
            bubble.setFixedWidth(MAX_BUBBLE)  # 临时宽，让document能layout
            bubble.setHtml("<span style='white-space:nowrap;'>" + display_content.replace('\n', '<br>') + "</span>")
            doc = bubble.document()
            doc.setTextWidth(2000)  # 足够宽，不触发换行
            natural_w = int(doc.idealWidth()) + 24  # 24=css padding(12+12)
            if natural_w > MAX_BUBBLE:
                bubble.setFixedWidth(MAX_BUBBLE)
            else:
                bubble.setFixedWidth(max(natural_w, 40))

            bubble.setStyleSheet(f"""
                QTextBrowser {{
                    background: {t.bubble_ai};
                    color: {t.bubble_ai_text};
                    border-radius: 10px 10px 10px 4px;
                    border: 1px solid {t.bubble_ai_border};
                    padding: 10px 12px;
                    font-family: 'Microsoft YaHei', 'Noto Sans SC', sans-serif;
                    font-size: {base}px;
                    line-height: 1.6;
                }}
            """)
            # 重新渲染为正式markdown
            from ..utils.markdown_renderer import get_theme_markdown_colors
            colors = get_theme_markdown_colors()
            html = render_markdown(display_content, colors)
            html = html.replace('<body>', '<body style="line-height:1.6;">') if '<body>' in html else f'<body style="line-height:1.6;">{html}</body>'
            bubble.setHtml(html)
            doc2 = bubble.document()
            text_w = (MAX_BUBBLE if natural_w > MAX_BUBBLE else natural_w) - 24
            doc2.setTextWidth(max(text_w, 16))
            bubble.setFixedHeight(int(doc2.size().height()) + PAD_V)
            _add_shadow(bubble)
            content_col.addWidget(bubble)

        # 右键菜单
        bubble.setContextMenuPolicy(Qt.CustomContextMenu)
        bubble._msg_role = role
        bubble._msg_content = content
        if isinstance(bubble, QTextBrowser):
            bubble.customContextMenuRequested.connect(
                lambda pos, b=bubble: self._show_msg_context_menu(pos, b)
            )
        else:
            bubble.customContextMenuRequested.connect(
                lambda pos, b=bubble: self._show_msg_context_menu(pos, b)
            )

        # ── 时间戳（连续消息不显示，降低透明度）──
        if not is_continuation:
            ts_label = QLabel(msg_time.strftime("%H:%M"))
            ts_label.setFont(mono_font(9))
            ts_label.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none;")

            ts_row = QHBoxLayout()
            ts_row.setContentsMargins(4, 3, 4, 0)
            if role == "user":
                ts_row.addStretch()
                ts_row.addWidget(ts_label)
            else:
                ts_row.addWidget(ts_label)
                ts_row.addStretch()
            content_col.addLayout(ts_row)

        # 贴纸图片
        for spath in sticker_paths:
            sticker_label = QLabel()
            sticker_label.setStyleSheet("background: transparent; border: none;")
            sticker_label.setAlignment(Qt.AlignLeft)
            px = QPixmap(spath)
            if not px.isNull():
                sticker_size = 120
                scaled = px.scaled(sticker_size, sticker_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                sticker_label.setPixmap(scaled)
                sticker_label.setFixedSize(scaled.size())
                content_col.addWidget(sticker_label)

        # ── 组装 ──
        avatar_col = QWidget()
        avatar_col.setFixedWidth(42)
        avatar_col.setStyleSheet("background: transparent;")
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(0, 2, 6, 0)
        avatar_layout.addWidget(avatar)
        avatar_layout.addStretch()

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        inner.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        inner_layout = QHBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        inner_layout.setSpacing(4)

        if role == "user":
            inner_layout.addWidget(content_widget)
            inner_layout.addWidget(avatar_col)
        else:
            inner_layout.addWidget(avatar_col)
            inner_layout.addWidget(content_widget)

        row_layout.addWidget(inner)
        if role == "user":
            row_layout.setAlignment(Qt.AlignRight)
        else:
            row_layout.setAlignment(Qt.AlignLeft)

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, row)
        QTimer.singleShot(80, self._scroll_bottom_cached)

    def _show_msg_context_menu(self, pos, bubble):
        """消息右键菜单"""
        menu = QMenu(self)
        menu.setStyleSheet(get_menu_style())

        copy_action = menu.addAction("📋 复制")
        copy_action.triggered.connect(lambda: QApplication.clipboard().setText(bubble._msg_content))

        if bubble._msg_role == "user":
            resend_action = menu.addAction("🔄 重新发送")
            resend_action.triggered.connect(lambda: self._resend_message(bubble._msg_content))
        else:
            regen_action = menu.addAction("🔄 重新生成")
            regen_action.triggered.connect(self._regenerate_last)

        menu.addSeparator()
        quote_action = menu.addAction("💬 引用回复")
        quote_action.triggered.connect(lambda: self._quote_message(bubble._msg_content))

        branch_action = menu.addAction("🌿 从此处分支")
        branch_action.triggered.connect(lambda: self._branch_from_message(bubble))

        # 书签
        bm_id = f"{bubble._msg_role}_{hash(bubble._msg_content[:50])}"
        is_bm = self._is_bookmarked(bm_id)
        bm_text = "🔖 取消收藏" if is_bm else "🔖 收藏消息"
        bm_action = menu.addAction(bm_text)
        bm_action.triggered.connect(lambda: self._toggle_bookmark(bm_id, bubble._msg_content, bubble._msg_role))

        menu.exec_(bubble.mapToGlobal(pos))

    def _resend_message(self, content):
        """重新发送用户消息"""
        self.input_field.setPlainText(content)
        self._send()

    def _get_bookmark_service(self):
        persona = self._current_persona or ""
        if not hasattr(self, '_bookmark_svc') or self._bookmark_persona != persona:
            from ..services.bookmark_service import BookmarkService
            self._bookmark_svc = BookmarkService(persona)
            self._bookmark_persona = persona
        return self._bookmark_svc

    def _is_bookmarked(self, msg_id: str) -> bool:
        try:
            return self._get_bookmark_service().is_bookmarked(msg_id)
        except Exception:
            return False

    def _toggle_bookmark(self, msg_id: str, content: str, role: str):
        try:
            svc = self._get_bookmark_service()
            if svc.is_bookmarked(msg_id):
                svc.remove_by_message(msg_id)
            else:
                svc.add(msg_id, content, role)
        except Exception:
            pass

    def _regenerate_last(self):
        """重新生成最后一条 AI 回复"""
        self.message_sent.emit("[重新生成上一条回复]")

    def _quote_message(self, content):
        """引用消息到输入框"""
        quote = content[:50] + ("..." if len(content) > 50 else "")
        current = self.input_field.toPlainText()
        self.input_field.setPlainText(f'> {quote}\n{current}')
        self.input_field.setFocus()

    def _branch_from_message(self, bubble):
        """从指定消息处创建新会话分支"""
        # 找到该消息在会话中的索引
        session = self.chat_manager.current_session
        if not session:
            return
        content = bubble._msg_content
        idx = -1
        for i, msg in enumerate(session.messages):
            if msg.content == content and msg.role == bubble._msg_role:
                idx = i
                break
        if idx < 0:
            return
        # 创建新会话，复制到该消息为止的历史
        from ..models.chat_message import ChatSession
        import uuid
        new_session = ChatSession(
            id=str(uuid.uuid4()),
            title=f"分支: {content[:20]}...",
            persona_id=session.persona_id,
        )
        for msg in session.messages[:idx + 1]:
            new_session.add_message(msg)
        self.chat_manager.storage.save_session(new_session)
        self.chat_manager.current_session = new_session
        # 刷新显示
        self._messages_loaded = False
        self.clear_messages()
        self.load_messages()
        print(f"[ChatView] 已创建分支会话，保留 {idx + 1} 条消息")

    def clear_messages(self):
        """清空消息显示"""
        self._oldest_rendered_idx = 0
        while self.msg_layout.count() > 1:
            item = self.msg_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _show_search(self):
        """消息搜索 — 高亮匹配的消息"""
        from PyQt5.QtWidgets import QInputDialog
        text, ok = QInputDialog.getText(self, "搜索消息", "关键词：")
        if not ok or not text.strip():
            return
        keyword = text.strip().lower()
        # 遍历消息气泡，高亮匹配的
        found = 0
        for i in range(self.msg_layout.count()):
            item = self.msg_layout.itemAt(i)
            if not item or not item.widget():
                continue
            row = item.widget()
            # 找到气泡 QLabel
            for child in row.findChildren(QLabel):
                if hasattr(child, '_msg_content') and keyword in child._msg_content.lower():
                    child.setStyleSheet(child.styleSheet().replace(
                        "border: 1px solid", "border: 2px solid #00e5ff; border-color: #00e5ff;"
                    ))
                    found += 1
                    break
        if found == 0:
            print(f"[Search] 未找到包含「{text}」的消息")

    # ── 公开方法 ──────────────────────────────────────

    def load_messages(self):
        if self._messages_loaded:
            return
        session = self.chat_manager.current_session
        if not session:
            return
        self._current_persona = session.persona_id

        # 懒加载：只渲染最近 30 条消息
        BATCH_SIZE = 30
        all_msgs = [m for m in session.messages if m.role in ("user", "assistant")]
        total = len(all_msgs)

        if total > BATCH_SIZE:
            # 还有更早的消息，添加"加载更多"按钮
            self._oldest_rendered_idx = total - BATCH_SIZE
            self._add_load_more_button(total - BATCH_SIZE)
        else:
            self._oldest_rendered_idx = 0

        # 渲染最后 BATCH_SIZE 条
        last_date = None
        for msg in all_msgs[total - BATCH_SIZE:]:
            # 插入时间分隔线
            msg_date = msg.timestamp.strftime("%Y-%m-%d")
            if msg_date != last_date:
                self._add_time_separator(msg.timestamp)
                last_date = msg_date
            self._add_message(msg.role, msg.content, session.persona_id, getattr(msg, 'timestamp', None))

        self._messages_loaded = True

    def _add_load_more_button(self, remaining: int):
        """在消息列表顶部添加「加载更多历史」按钮"""
        t = theme()
        btn_widget = QWidget()
        btn_widget.setStyleSheet("background: transparent;")
        btn_layout = QHBoxLayout(btn_widget)
        btn_layout.setContentsMargins(0, 8, 0, 8)

        btn = QPushButton(f"↑ 加载更早的 {remaining} 条消息")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setFont(mono_font(10))
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {color_alpha(t.neon_cyan, 8)};
                color: {t.text_hint};
                border: 1px solid {t.border};
                border-radius: 14px;
                padding: 6px 20px;
            }}
            QPushButton:hover {{
                color: {t.neon_cyan};
                border-color: {color_alpha(t.neon_cyan, 30)};
                background: {color_alpha(t.neon_cyan, 15)};
            }}
        """)
        btn.clicked.connect(lambda: self._load_more_messages(btn_widget))
        btn_layout.addWidget(btn)

        # 插入到消息列表最顶部（stretch 之前）
        self.msg_layout.insertWidget(0, btn_widget)

    def _load_more_messages(self, button_widget):
        """加载更多历史消息"""
        session = self.chat_manager.current_session
        if not session:
            return

        BATCH_SIZE = 30
        all_msgs = [m for m in session.messages if m.role in ("user", "assistant")]
        total = len(all_msgs)
        end_idx = self._oldest_rendered_idx

        if end_idx <= 0:
            button_widget.deleteLater()
            return

        start_idx = max(0, end_idx - BATCH_SIZE)
        load_count = end_idx - start_idx

        # 记录当前滚动位置
        sb = self.scroll.verticalScrollBar()
        old_max = sb.maximum()
        old_val = sb.value()

        # 移除旧按钮
        button_widget.deleteLater()

        # 如果还有更早的消息，重新添加按钮
        if start_idx > 0:
            self._add_load_more_button(start_idx)
            self._oldest_rendered_idx = start_idx
        else:
            self._oldest_rendered_idx = 0

        # 在顶部插入旧消息（倒序插入，保持正序）
        for msg in all_msgs[start_idx:end_idx]:
            self._add_message_at_top(msg.role, msg.content, session.persona_id, getattr(msg, 'timestamp', None))

        # 保持滚动位置不跳
        new_max = sb.maximum()
        sb.setValue(old_val + (new_max - old_max))

    def _add_message_at_top(self, role, content, persona_name=None, timestamp=None):
        """在消息列表顶部插入一条消息（不自动滚动）"""
        from ..services.sticker_service import parse_stickers
        from datetime import datetime as _dt
        t = theme()
        msg_time = timestamp if timestamp else _dt.now()
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(8, 4, 8, 4)
        row_layout.setSpacing(12)

        avatar_text = "你" if role == "user" else (persona_name or "AI")[0]
        avatar_path = None if role == "user" else AvatarLabel.get_avatar_path(persona_name or "")
        avatar_color = "#6c5ce7" if role == "user" else t.neon_cyan
        avatar = AvatarLabel(avatar_text, avatar_color, 36, avatar_path)

        sticker_paths = []
        display_content = content
        if role == "assistant":
            display_content, sticker_paths = parse_stickers(content, persona_name or self._current_persona)

        content_widget = QWidget()
        content_widget.setStyleSheet("background: transparent;")
        content_col = QVBoxLayout(content_widget)
        content_col.setContentsMargins(0, 0, 0, 0)
        content_col.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        username = "你" if role == "user" else (persona_name or "AI")
        uname_label = QLabel(username)
        uname_label.setFont(mono_font(10))
        uname_label.setStyleSheet(f"color: {t.text_secondary}; background: transparent; border: none; font-weight: 600;")

        ts_label = QLabel(msg_time.strftime("%H:%M"))
        ts_label.setFont(mono_font(9))
        ts_label.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none;")

        if role == "user":
            header_row.addStretch()
            header_row.addWidget(uname_label)
            header_row.addWidget(ts_label)
        else:
            header_row.addWidget(uname_label)
            header_row.addWidget(ts_label)
            header_row.addStretch()
        content_col.addLayout(header_row)

        if role == "user":
            bubble = QLabel(display_content)
            bubble.setWordWrap(True)
            bubble.setFont(sans_font(13))
            bubble.setTextFormat(Qt.PlainText)
            from .styles import get_base_font_size
            base = get_base_font_size()
            fm = bubble.fontMetrics()
            lines = display_content.split('\n')
            max_line_w = max((fm.horizontalAdvance(line) for line in lines), default=0)
            text_width = min(max_line_w + 52, 560)
            bubble.setMinimumWidth(50)
            bubble.setMaximumWidth(max(text_width, 50))
            bubble.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
            bubble.setStyleSheet(f"""
                QLabel {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 {t.neon_cyan}, stop:1 {t.primary_dim});
                    color: {t.bubble_user_text};
                    border-radius: 18px 18px 4px 18px;
                    border: none;
                    padding: 12px 18px;
                    font-size: {base}px;
                }}
            """)
        else:
            from ..utils.markdown_renderer import render_markdown, get_theme_markdown_colors
            bubble = QTextBrowser()
            bubble.setOpenExternalLinks(True)
            bubble.setReadOnly(True)
            bubble.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            bubble.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            bubble.setFont(sans_font(13))
            from .styles import get_base_font_size
            base = get_base_font_size()
            fm = bubble.fontMetrics()
            ai_lines = display_content.split('\n')
            ai_max_line = max((fm.horizontalAdvance(line) for line in ai_lines), default=0)
            ai_text_w = min(int(ai_max_line) + 52, 560)
            bubble.setMinimumWidth(80)
            bubble.setMaximumWidth(max(ai_text_w, 80))
            bubble.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
            bubble.setStyleSheet(f"""
                QTextBrowser {{
                    background: {t.bubble_ai};
                    color: {t.bubble_ai_text};
                    border-radius: 18px 18px 18px 4px;
                    border: 1px solid {t.bubble_ai_border};
                    padding: 12px 18px;
                    font-family: 'Microsoft YaHei', 'Noto Sans SC', sans-serif;
                    font-size: {base}px;
                }}
            """)
            html = render_markdown(display_content, get_theme_markdown_colors())
            bubble.setHtml(html)
            doc = bubble.document()
            doc.setTextWidth(max(ai_text_w, 80) - 36)
            bubble.setFixedHeight(int(doc.size().height()) + 24)
        content_col.addWidget(bubble)

        avatar_col = QWidget()
        avatar_col.setFixedWidth(48)
        avatar_col.setStyleSheet("background: transparent;")
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(4, 0, 4, 0)
        avatar_layout.addWidget(avatar)
        avatar_layout.addStretch()

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        inner.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        inner_layout = QHBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 0)
        inner_layout.setSpacing(12)

        if role == "user":
            inner_layout.addWidget(content_widget)
            inner_layout.addWidget(avatar_col)
        else:
            inner_layout.addWidget(avatar_col)
            inner_layout.addWidget(content_widget)

        row_layout.addWidget(inner)
        if role == "user":
            row_layout.setAlignment(Qt.AlignRight)
        else:
            row_layout.setAlignment(Qt.AlignLeft)

        # 插入到最顶部
        self.msg_layout.insertWidget(0, row)

    def display_ai_response(self, content):
        self._hide_thinking()
        persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        self._add_message("assistant", content, persona)

    def display_stream_start(self):
        """开始流式输出 — 创建一个空的 AI 气泡"""
        self._hide_thinking()
        self._stream_text = ""
        self._stream_pending = ""  # 待刷新的缓冲区
        self._stream_persona = self.chat_manager.current_session.persona_id if self.chat_manager.current_session else ""
        t = theme()

        self._stream_row = QWidget()
        self._stream_row.setStyleSheet("background: transparent;")
        row_layout = QHBoxLayout(self._stream_row)
        row_layout.setContentsMargins(8, 4, 8, 4)
        row_layout.setSpacing(12)

        avatar_path = AvatarLabel.get_avatar_path(self._stream_persona)
        avatar = AvatarLabel(self._stream_persona[0] if self._stream_persona else "A", t.neon_cyan, 36, avatar_path)
        avatar_col = QWidget()
        avatar_col.setFixedWidth(48)
        avatar_col.setStyleSheet("background: transparent;")
        avatar_layout = QVBoxLayout(avatar_col)
        avatar_layout.setContentsMargins(4, 0, 4, 0)
        avatar_layout.addWidget(avatar)
        avatar_layout.addStretch()

        content_col = QVBoxLayout()
        content_col.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        uname = QLabel(self._stream_persona or "AI")
        uname.setFont(mono_font(10))
        uname.setStyleSheet(f"color: {t.text_secondary}; background: transparent; border: none; font-weight: 600;")
        header_row.addWidget(uname)
        ts = QLabel(datetime.now().strftime("%H:%M"))
        ts.setFont(mono_font(9))
        ts.setStyleSheet(f"color: {t.text_hint}; background: transparent; border: none;")
        header_row.addWidget(ts)
        header_row.addStretch()
        content_col.addLayout(header_row)

        self._stream_bubble = QTextBrowser()
        self._stream_bubble.setOpenExternalLinks(True)
        self._stream_bubble.setReadOnly(True)
        self._stream_bubble.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._stream_bubble.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._stream_bubble.setMinimumWidth(80)
        self._stream_bubble.setMaximumWidth(560)
        self._stream_bubble.setFont(sans_font(13))
        from .styles import get_base_font_size
        base = get_base_font_size()
        self._stream_bubble.setStyleSheet(f"""
            QTextBrowser {{
                background: {t.bubble_ai};
                color: {t.bubble_ai_text};
                border-radius: 18px 18px 18px 4px;
                border: 1px solid {t.bubble_ai_border};
                padding: 12px 18px;
                font-family: 'Microsoft YaHei', 'Noto Sans SC', sans-serif;
                font-size: {base}px;
            }}
        """)
        content_col.addWidget(self._stream_bubble)
        content_col.addStretch()

        row_layout.addWidget(avatar_col)
        row_layout.addLayout(content_col)
        row_layout.addStretch()

        self.msg_layout.insertWidget(self.msg_layout.count() - 1, self._stream_row)
        QTimer.singleShot(50, self._scroll_bottom)

    def display_stream_chunk(self, content):
        """追加流式文本片段到当前气泡 — 直接更新"""
        if not hasattr(self, '_stream_bubble') or not self._stream_bubble:
            return
        self._stream_text += content
        # 直接更新 UI，不用定时器
        try:
            self._stream_bubble.setPlainText(self._stream_text)
            doc = self._stream_bubble.document()
            doc.setTextWidth(self._stream_bubble.maximumWidth() - 36)
            self._stream_bubble.setFixedHeight(int(doc.size().height()) + 24)
        except Exception:
            pass

    def _flush_stream_chunk(self):
        """刷新流式缓冲区到气泡 — 流式阶段用纯文本，结束后统一渲染 Markdown"""
        if not hasattr(self, '_stream_bubble') or not self._stream_bubble:
            return
        if self._stream_pending:
            # 流式阶段用纯文本避免频繁 HTML 重排
            self._stream_bubble.setPlainText(self._stream_text)
            self._stream_pending = ""
            # 自适应高度
            doc = self._stream_bubble.document()
            doc.setTextWidth(self._stream_bubble.maximumWidth() - 36)
            self._stream_bubble.setFixedHeight(int(doc.size().height()) + 24)
            QTimer.singleShot(10, self._scroll_bottom)

    def display_stream_end(self):
        """流式输出结束 — 渲染 Markdown，解析表情包，清理"""
        if not hasattr(self, '_stream_bubble') or not self._stream_bubble:
            return
        from ..services.sticker_service import parse_stickers
        from ..utils.markdown_renderer import render_markdown
        clean, sticker_paths = parse_stickers(self._stream_text, self._current_persona)
        # 最终渲染 Markdown
        from ..utils.markdown_renderer import get_theme_markdown_colors
        html = render_markdown(clean, get_theme_markdown_colors())
        self._stream_bubble.setHtml(html)
        doc = self._stream_bubble.document()
        doc.setTextWidth(self._stream_bubble.maximumWidth() - 36)
        self._stream_bubble.setFixedHeight(int(doc.size().height()) + 24)
        # 添加表情包图片
        if sticker_paths and hasattr(self, '_stream_row'):
            content_col = self._stream_row.layout().itemAt(1).layout()
            for spath in sticker_paths:
                sticker_label = QLabel()
                sticker_label.setStyleSheet("background: transparent; border: none;")
                sticker_label.setAlignment(Qt.AlignLeft)
                px = QPixmap(spath)
                if not px.isNull():
                    scaled = px.scaled(120, 120, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    sticker_label.setPixmap(scaled)
                    sticker_label.setFixedSize(scaled.size())
                    content_col.insertWidget(content_col.count() - 1, sticker_label)
        self._stream_bubble = None
        self._stream_row = None
        self._stream_text = ""

    def eventFilter(self, obj, event):
        """朗读中点击状态标签 → 请求中止朗读"""
        if (obj is self.call_status_label
                and event.type() == QEvent.MouseButtonPress
                and self.call_state == CallState.SPEAKING):
            self.speak_stop_requested.emit()
            return True
        return super().eventFilter(obj, event)

    def set_call_state(self, state: CallState):
        self.call_state = state
        if state == CallState.IDLE:
            self.waveform_widget.hide()
            self.call_status_label.hide()
            self.call_status_label.setText("")
        elif state == CallState.LISTENING:
            self.waveform_widget.show()
            self.call_status_label.show()
            self.call_status_label.setText("聆听中...")
        elif state == CallState.PROCESSING:
            self.call_status_label.show()
            self.call_status_label.setText("正在回复...")
        elif state == CallState.SPEAKING:
            self.waveform_widget.show()
            self.call_status_label.show()
            self.call_status_label.setText("朗读中 · 点击停止")
            self.call_status_label.setCursor(Qt.PointingHandCursor)

    def sync_if_needed(self):
        """检查数据库是否有新消息（微信端写入的），有则刷新显示

        使用消息 (timestamp, role, content) 三元组去重，避免重复追加。
        """
        if not self._messages_loaded:
            return
        session = self.chat_manager.current_session
        if not session:
            return
        db_session = self.chat_manager.storage.load_session(session.id)
        if not db_session or not db_session.messages:
            return

        # 构建本地消息的去重集合
        local_keys = set()
        for m in session.messages:
            ts = m.timestamp.isoformat() if hasattr(m.timestamp, 'isoformat') else str(m.timestamp)
            local_keys.add((ts, m.role, m.content))

        # 只追加本地没有的消息
        new_appended = False
        for db_msg in db_session.messages:
            if db_msg.role not in ("user", "assistant"):
                continue
            ts = db_msg.timestamp.isoformat() if hasattr(db_msg.timestamp, 'isoformat') else str(db_msg.timestamp)
            key = (ts, db_msg.role, db_msg.content)
            if key not in local_keys:
                self._add_message(db_msg.role, db_msg.content,
                                  db_session.persona_id,
                                  getattr(db_msg, 'timestamp', None))
                session.messages.append(db_msg)
                local_keys.add(key)
                new_appended = True

        if new_appended:
            session.updated_at = db_session.updated_at

    def _scroll_bottom(self):
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _scroll_bottom_cached(self):
        """防抖滚动到底部"""
        sb = self.scroll.verticalScrollBar()
        target = sb.maximum()
        current = sb.value()
        if current < target - 50:  # 用户在看历史，不滚动
            return
        sb.setValue(target)


# ── 声波纹 ─────────────────────────────────────────

