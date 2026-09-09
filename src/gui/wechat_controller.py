"""微信桥接控制器 — 从 MainWindow 提取的独立模块

管理微信 Bot 的生命周期、状态回调和 QR 弹窗。
"""

import threading
import traceback

from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QApplication,
)
from PyQt5.QtCore import Qt

from .styles import theme, mono_font, sans_font


class WeChatController:
    """微信桥接生命周期管理

    用法（在 MainWindow 中）：
        self._wechat_ctrl = WeChatController(self)
        self._wechat_ctrl.start(persona_name)
        self._wechat_ctrl.stop()
    """

    def __init__(self, parent_window, status_label, status_signal):
        """
        Args:
            parent_window: QMainWindow 实例（用于弹窗父级）
            status_label: QLabel 实例（显示微信状态）
            status_signal: pyqtSignal(str, str) 实例（线程安全信号）
        """
        self._parent = parent_window
        self._status_label = status_label
        self._status_signal = status_signal
        self._bot = None
        self._thread = None

        # 连接信号
        self._status_signal.connect(self._update_ui)

    @property
    def is_running(self) -> bool:
        return self._bot is not None

    def start(self, persona_name: str = "银狼"):
        """启动微信桥接（后台线程）"""
        if self._bot:
            return

        def _run_bot():
            import asyncio
            try:
                from src.services.wechat_bot import WechatBot
                self._bot = WechatBot(persona_name=persona_name)
                self._bot.on_status_change = self._on_status

                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(self._bot.run())
            except Exception as e:
                err = traceback.format_exc()
                print(f"[WeChat] 线程异常:\n{err}")
                self._on_status("error", str(e))

        self._thread = threading.Thread(target=_run_bot, daemon=True, name="wechat-bot")
        self._thread.start()
        print("[WeChat] 后台线程已启动")
        self._status_label.setText("⏳ 连接中...")
        self._status_label.setStyleSheet("color: #ffaa00; background: transparent; border: none;")

    def stop(self):
        """停止微信桥接（保留 token，下次自动重连）"""
        if self._bot:
            self._bot.stop()
            self._bot = None
        self._status_label.setText("")
        self._status_label.setStyleSheet("color: #888; background: transparent; border: none;")

    def revoke(self):
        """退出登录（清除 token，下次需要重新扫码）"""
        if self._bot:
            self._bot.revoke()
            self._bot = None
        self._status_label.setText("")
        self._status_label.setStyleSheet("color: #888; background: transparent; border: none;")

    def _on_status(self, status: str, detail: str = ""):
        """微信状态回调（从后台线程调用，通过信号回到主线程）"""
        self._status_signal.emit(status, detail)

    def _update_ui(self, status: str, detail: str):
        """在主线程更新微信状态 UI"""
        if status == "qr_ready":
            self._status_label.setText("🔗 扫码")
            self._status_label.setStyleSheet("color: #00e5ff; background: transparent; border: none;")
            self._show_qr_dialog(detail)
        elif status == "scanned":
            self._status_label.setText("📱 已扫码")
            self._status_label.setStyleSheet("color: #ffaa00; background: transparent; border: none;")
        elif status == "connected":
            self._status_label.setText("✅ 微信已连接")
            self._status_label.setStyleSheet("color: #00ff88; background: transparent; border: none;")
        elif status == "disconnected":
            self._status_label.setText("")
            self._status_label.setStyleSheet("color: #888; background: transparent; border: none;")
        elif status == "token_expired":
            self._status_label.setText("⚠ Token过期")
            self._status_label.setStyleSheet("color: #ff4060; background: transparent; border: none;")
        elif status == "error":
            self._status_label.setText(f"❌ {detail[:30]}")
            self._status_label.setStyleSheet("color: #ff4060; background: transparent; border: none;")
            self._status_label.setToolTip(detail)

    def _show_qr_dialog(self, qr_url: str):
        """显示二维码链接对话框"""
        t = theme()
        dialog = QDialog(self._parent)
        dialog.setWindowTitle("微信扫码登录")
        dialog.setFixedSize(420, 200)
        dialog.setStyleSheet(f"""
            QDialog {{
                background: {t.bg_card};
                color: {t.text_primary};
            }}
            QLabel {{
                color: {t.text_primary};
                background: transparent;
            }}
        """)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("请用微信扫描二维码登录")
        title.setFont(mono_font(12))
        title.setStyleSheet(f"color: {t.neon_cyan}; font-weight: bold;")
        layout.addWidget(title)

        hint = QLabel("复制下方链接到微信中打开，或扫描二维码：")
        hint.setFont(sans_font(11))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        link_label = QLabel(f'<a href="{qr_url}" style="color: {t.neon_cyan};">{qr_url[:60]}...</a>')
        link_label.setOpenExternalLinks(True)
        link_label.setFont(mono_font(9))
        link_label.setWordWrap(True)
        link_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        layout.addWidget(link_label)

        btn_layout = QHBoxLayout()
        copy_btn = QPushButton("复制链接")
        copy_btn.setStyleSheet(f"""
            QPushButton {{
                background: {t.bg_hover};
                color: {t.text_primary};
                border: 1px solid {t.border};
                border-radius: 6px;
                padding: 6px 16px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                border-color: {t.neon_cyan};
                color: {t.neon_cyan};
            }}
        """)
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(qr_url))
        btn_layout.addWidget(copy_btn)

        close_btn = QPushButton("关闭")
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                color: {t.text_secondary};
                border: 1px solid {t.border};
                border-radius: 6px;
                padding: 6px 16px;
                font-size: 12px;
            }}
            QPushButton:hover {{
                border-color: {t.neon_pink};
                color: {t.neon_pink};
            }}
        """)
        close_btn.clicked.connect(dialog.close)
        btn_layout.addWidget(close_btn)

        layout.addLayout(btn_layout)
        dialog.exec_()
