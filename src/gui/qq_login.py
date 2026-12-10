"""QQ 接入窗。视觉沿用普瑞塞斯角色抽屉的墨空与纸窗配色；空态收起扫码区。"""
import asyncio
import hashlib
import json
import socket
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                             QPushButton, QVBoxLayout)

from ..services.napcat_launcher import QQ_BARE_NOTICE, QQ_UNKNOWN_NOTICE
from .design_tokens import resolve
from .dpi import scale_pixmap
from .styles import apply_px_font, get_theme_mode


NAPCAT_STARTUP_TIMEOUT = 15


def _webui_config(instance):
    return json.loads((instance / "config/webui.json").read_text("utf-8-sig"))


def check_webui(instance):
    try:
        port = int(_webui_config(instance)["port"])
        if not 1 <= port <= 65535:
            return "config"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "config"
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.7):
            return "ready"
    except OSError:
        return "offline"


def request_new_code(instance):
    import requests
    config = _webui_config(instance)
    base = f"http://127.0.0.1:{int(config['port'])}/api"
    with requests.Session() as session:
        session.trust_env = False

        def post(route, payload):
            response = session.post(base + route, json=payload, timeout=4, allow_redirects=False)
            response.raise_for_status()
            result = response.json()
            if result.get("code") != 0:
                raise ValueError("NapCat 暂未接受换码请求")
            return result.get("data")

        digest = hashlib.sha256((config["token"] + ".napcat").encode()).hexdigest()
        auth = post("/auth/login", {"hash": digest})
        session.headers["Authorization"] = "Bearer " + auth["Credential"]
        post("/QQLogin/RefreshQRcode", {})


class QqLoginDialog(QDialog):
    def __init__(self, parent, persona, qr_path, connected, latest, save_path, *,
                 reconnect=None, launch_error=None, process_scan=None, clear_launch_error=None):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"{persona} · QQ 登录")
        self.setFixedWidth(384)
        self.qr_path = qr_path
        self.connected = connected
        self.latest = latest
        self.save_path = save_path
        self.reconnect = reconnect
        self.launch_error = launch_error
        self.process_scan = process_scan
        self.clear_launch_error = clear_launch_error
        self.task = None
        self.webui_task = None
        self.webui = None
        self._attempt_started = time.time()
        self._webui_was_ready = False
        self.notice = ""
        self._next_probe = 0.0
        self._snapshot = None
        self._pixmap = QPixmap()
        self.setObjectName("qqLoginWindow")
        self._build_layout(persona)
        self._apply_theme(persona)
        self.finished.connect(self.cancel)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.refresh()

    def _build_layout(self, persona):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        heading = QVBoxLayout()
        heading.setSpacing(4)
        title = QLabel("连接 QQ")
        title.setObjectName("qqLoginTitle")
        apply_px_font(title, 24, "sans", bold=True)
        byline = QLabel(persona)
        byline.setTextFormat(Qt.TextFormat.PlainText)
        byline.setObjectName("qqLoginByline")
        heading.addWidget(title)
        heading.addWidget(byline)
        dismiss = QPushButton("×")
        dismiss.setObjectName("qqLoginClose")
        dismiss.setAccessibleName("关闭 QQ 登录")
        dismiss.setFixedSize(32, 32)
        apply_px_font(dismiss, 20, "sans")
        dismiss.clicked.connect(self.reject)
        header = QHBoxLayout()
        header.addLayout(heading, 1)
        header.addWidget(dismiss, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        self.qr_card = QFrame()
        self.qr_card.setObjectName("qqCodeCard")
        card = QVBoxLayout(self.qr_card)
        card.setContentsMargins(12, 12, 12, 12)
        self.image = QLabel()
        self.image.setObjectName("qqCodeImage")
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setFixedSize(240, 240)
        self.image.setAccessibleName("QQ 登录二维码")
        card.addWidget(self.image, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.qr_card)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("qqLoginStatus")
        self.status.setWordWrap(True)
        apply_px_font(self.status, 16, "sans", bold=True)
        self.detail = QLabel()
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setObjectName("qqLoginDetail")
        self.detail.setWordWrap(True)
        summary = QVBoxLayout()
        summary.setSpacing(6)
        summary.addWidget(self.status)
        summary.addWidget(self.detail)
        layout.addLayout(summary)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.choose_button = QPushButton("选择 NapCat")
        self.choose_button.setObjectName("qqChooseBtn")
        self.choose_button.setToolTip("选择并配置此角色使用的本机 NapCat")
        self.choose_button.clicked.connect(self.choose)
        actions.addWidget(self.choose_button)
        self.renew = QPushButton("获取新二维码")
        self.renew.setObjectName("qqRenewBtn")
        self.renew.clicked.connect(self.start_renew)
        actions.addWidget(self.renew, 1)
        if self.reconnect:
            self.retry_button = QPushButton("重试连接")
            self.retry_button.setObjectName("qqRetryBtn")
            self.retry_button.clicked.connect(self._retry)
            actions.addWidget(self.retry_button, 1)
        layout.addLayout(actions)

    def _apply_theme(self, persona):
        t = resolve(persona, get_theme_mode())
        self.setStyleSheet(f"""
            QDialog#qqLoginWindow {{
                background: {t['bg_container']}; border: 1px solid {t['border']};
            }}
            QLabel#qqLoginTitle, QLabel#qqLoginStatus {{
                color: {t['text_primary']}; background: transparent;
            }}
            QLabel#qqLoginByline, QLabel#qqLoginDetail {{
                color: {t['text_secondary']}; background: transparent;
            }}
            QFrame#qqCodeCard {{
                background: {t['bg_input']}; border: 1px solid {t['border_soft']};
                border-radius: {t['radius']['card']}px;
            }}
            QLabel#qqCodeImage {{ background: #fff; border: 4px solid #fff; }}
            #qqChooseBtn, #qqRenewBtn, #qqRetryBtn {{
                min-height: 36px; padding: 0 12px;
                background: {t['bg_card']}; color: {t['text_primary']};
                border: 1px solid {t['border']}; border-radius: {t['radius']['button']}px;
            }}
            #qqChooseBtn:hover, #qqRenewBtn:hover, #qqRetryBtn:hover {{
                background: {t['bg_hover']};
            }}
            #qqChooseBtn:focus, #qqRenewBtn:focus, #qqRetryBtn:focus {{
                border-color: {t['primary']};
            }}
            #qqRenewBtn[primary="true"], #qqRetryBtn[primary="true"] {{
                color: {t['primary']}; border-color: {t['primary']};
            }}
            #qqChooseBtn:disabled, #qqRenewBtn:disabled, #qqRetryBtn:disabled {{
                color: {t['text_hint']}; border-color: {t['border_soft']};
            }}
            #qqLoginClose {{ min-height: 0; padding: 0; }}
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 76:
            window = self.windowHandle()
            if window and window.startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def _show_state(self, title, detail, *, qr=False, renew=False):
        self.status.setText(title)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))
        if self.qr_card.isHidden() == qr:
            self.qr_card.setVisible(qr)
            self.adjustSize()
        self.renew.setVisible(renew or not self.reconnect)
        self.renew.setEnabled(renew and not (self.task and not self.task.done()))
        if self.reconnect:
            self.retry_button.setVisible(not renew)
        primary = self.renew if renew or not self.reconnect else self.retry_button
        buttons = (self.renew, self.retry_button) if self.reconnect else (self.renew,)
        for button in buttons:
            active = button is primary
            if button.property("primary") != active:
                button.setProperty("primary", active)
                button.style().unpolish(button)
                button.style().polish(button)

    def _retry(self):
        self.notice = ""
        self.webui = None
        self._attempt_started = time.time()
        self._webui_was_ready = False
        self._next_probe = 0.0
        self.reconnect()
        self.refresh()

    def cancel(self, *_):
        for task in (self.task, self.webui_task):
            if task:
                task.cancel()

    def _schedule_probe(self, error=None):
        if (not self.qr_path and not error) or time.monotonic() < self._next_probe or (
                self.webui_task and not self.webui_task.done()):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._next_probe = time.monotonic() + 3
        if self.webui is None:
            self.webui = "checking"
        self.webui_task = loop.create_task(self._probe(self.qr_path, error, self._attempt_started))

    async def _probe(self, path, error=None, attempt=None):
        if attempt is None:
            attempt = self._attempt_started
        result = await asyncio.to_thread(check_webui, path.parent.parent) if path else None
        if self.qr_path != path or self._attempt_started != attempt:
            return
        self.webui = result
        self._webui_was_ready |= result == "ready"
        if (error in (QQ_BARE_NOTICE, QQ_UNKNOWN_NOTICE) and self.process_scan
                and self.launch_error and self.clear_launch_error):
            state = await asyncio.to_thread(self.process_scan)
            if self.qr_path != path or self._attempt_started != attempt:
                return
            if (self.launch_error() == error
                    and (state in ("none", "hooked") or (error == QQ_UNKNOWN_NOTICE and result == "ready"))):
                self.clear_launch_error()
        self.refresh()

    def start_renew(self):
        if self.qr_path and not (self.task and not self.task.done()):
            self.task = asyncio.ensure_future(self.renew_code())

    async def renew_code(self):
        import requests
        self.renew.setEnabled(False)
        self.choose_button.setEnabled(False)
        self.status.setText("正在换码")
        try:
            await asyncio.to_thread(request_new_code, self.qr_path.parent.parent)
            self.notice = "已请求新码，等待 NapCat 更新。"
        except asyncio.CancelledError:
            return
        except requests.ConnectionError:
            self.webui = "offline"
            self.notice = "NapCat 的本机 WebUI 没有响应。请先重试启动。"
        except (OSError, requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            self.notice = "NapCat 未接受换码请求，请检查实例目录和本机 WebUI 配置。"
        if self.isVisible():
            self.choose_button.setEnabled(True)
            QTimer.singleShot(0, self.refresh)

    def choose(self):
        folder = QFileDialog.getExistingDirectory(self, "选择本机 NapCat 实例目录")
        if not folder:
            return
        try:
            selected = Path(self.save_path(folder) or folder)
        except (OSError, ValueError, TypeError, AttributeError):
            self.notice = "请检查选择的目录、配置格式和写入权限。"
            self._show_state("无法配置 NapCat", self.notice)
            return
        self.qr_path = selected / "cache" / "qrcode.png"
        self._snapshot = None
        if self.reconnect:
            self._retry()
        else:
            self.refresh()

    def refresh(self):
        if self.connected():
            self.image.clear()
            self._show_state("QQ 已连接", "此角色的 QQ 接入已上线。")
            self.renew.setEnabled(False)
            self.choose_button.setEnabled(False)
            if self.reconnect:
                self.retry_button.setVisible(True)
                self.retry_button.setText("完成")
                self.retry_button.clicked.disconnect()
                self.retry_button.clicked.connect(self.accept)
            self.timer.stop()
            return

        receipt = self.latest() or {}
        if receipt.get("status") == "failed":
            self.image.clear()
            self._show_state("QQ 桥启动失败", str(receipt.get("result") or "请重试连接。"))
            return
        error = self.launch_error() if self.launch_error else ""
        if error:
            self._schedule_probe(error if error in (QQ_BARE_NOTICE, QQ_UNKNOWN_NOTICE) else None)
            title = {QQ_BARE_NOTICE: "等待普通 QQ 退出",
                     QQ_UNKNOWN_NOTICE: "正在核对 QQ 进程"}.get(error, "NapCat 启动失败")
            self._show_state(title, error)
            return
        if not self.qr_path:
            self._show_state("选择 NapCat 实例", self.notice or "绑定本机实例后，扫码会在这个窗口完成。")
            return

        self._schedule_probe()
        if self.webui == "config":
            self.image.clear()
            self._show_state("需要配置 NapCat", "所选目录没有有效的 WebUI 配置，请重新选择实例。")
            return
        if self.webui == "offline":
            self.image.clear()
            try:
                generated_code = self.qr_path.stat().st_mtime >= self._attempt_started
            except OSError:
                generated_code = False
            if self._webui_was_ready or generated_code:
                self._show_state("NapCat 启动中断", "本机服务在登录完成前停止，请重试连接。")
            elif time.time() - self._attempt_started >= NAPCAT_STARTUP_TIMEOUT:
                self._show_state("NapCat 未能启动", "本机服务没有响应。可重试连接或重新选择 NapCat 实例。")
            else:
                self._show_state("等待 NapCat 启动", "本机服务就绪后，二维码会在这里显示。")
            return
        if self.task and not self.task.done():
            return
        try:
            stat = self.qr_path.stat()
        except OSError:
            self.image.clear()
            self._show_state("等待登录二维码", self.notice or "NapCat 生成新二维码后会在这里显示。",
                             renew=self.webui == "ready")
            return
        if time.time() - stat.st_mtime > 120:
            self.image.clear()
            self._show_state("二维码已过期", self.notice or "获取新二维码后，用手机 QQ 扫码确认。",
                             renew=self.webui in (None, "ready"))
            return
        snapshot = (self.qr_path, stat.st_mtime_ns, stat.st_size)
        if snapshot != self._snapshot:
            self._pixmap = QPixmap()
            if stat.st_size <= 512_000:
                pixmap = QPixmap()
                try:
                    if pixmap.loadFromData(self.qr_path.read_bytes(), "PNG"):
                        self._pixmap = scale_pixmap(pixmap, 228, 228,
                                                    transformation=Qt.TransformationMode.FastTransformation)
                        self._snapshot = snapshot
                except OSError:
                    pass
        if self._pixmap.isNull():
            self.image.clear()
            self._show_state("二维码暂不可用", self.notice or "正在等待 NapCat 写入新的二维码。",
                             renew=self.webui == "ready")
            return
        self.image.setPixmap(self._pixmap)
        self._show_state("用手机 QQ 扫码", "在手机上确认后，连接状态会自动更新。", qr=True, renew=True)
