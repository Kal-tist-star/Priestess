import asyncio
import shutil

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                             QPlainTextEdit, QPushButton, QVBoxLayout)

from ..services import phone_feed
from .dpi import scale_pixmap


class PhonePanel(QDialog):
    def __init__(self, parent, cfg, persona):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(f"{persona} · 视频模拟器")
        self.resize(540, 420)
        self.cfg, self.persona = cfg, persona
        self.task = None
        saved = (cfg.get("content_intake.phones", {}) or {}).get(persona, {})
        self.binary = saved.get("adb") or shutil.which("adb")
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.serial = QComboBox()
        self.serial.setAccessibleName("已授权的 Android 设备")
        if saved.get("persona") == persona and saved.get("serial"):
            self.serial.addItem(saved["serial"])
        bar.addWidget(self.serial)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("在专用模拟器里打开 B 站或抖音，再读取当前画面文字。")
        for name, fn in (("选择 ADB", self.choose), ("刷新设备", lambda: self.start("devices"))):
            btn = QPushButton(name)
            btn.clicked.connect(fn)
            bar.addWidget(btn)
        layout.addWidget(self.output)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        for name, action in (("绑定并读取", "read"), ("下一条", "next"),
                             ("看画面", "snapshot"), ("解除绑定", "unbind")):
            btn = QPushButton(name)
            btn.clicked.connect(lambda _, act=action: self.start(act))
            controls.addWidget(btn)
        self.finished.connect(self.cancel)

    def cancel(self, *_):
        if self.task:
            self.task.cancel()

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 adb.exe", "", "Android 调试桥 (adb.exe)")
        if path:
            self.binary = path
            self.start("devices")

    def start(self, action):
        if self.task and not self.task.done():
            return
        self.task = asyncio.ensure_future(self.perform(action))

    async def perform(self, action):
        try:
            if action == "devices":
                found = await asyncio.to_thread(phone_feed.devices, self.binary)
                self.serial.clear()
                self.serial.addItems(found)
                self.output.setPlainText("请选择设备并绑定。" if found else "未发现已授权设备。")
                return
            if action == "unbind":
                phones = dict(self.cfg.get("content_intake.phones", {}) or {})
                phones.pop(self.persona, None)
                self.cfg.set("content_intake.phones", phones)
                self.output.setPlainText("当前角色已解除绑定。")
                return
            options = dict(serial=self.serial.currentText(), adb=self.binary, persona=self.persona)
            if action == "snapshot":
                data = await asyncio.to_thread(phone_feed.snapshot, options)
                self.show_snapshot(data)
                return
            result = await asyncio.to_thread(phone_feed.read_feed, options, next_item=action == "next")
            phones = dict(self.cfg.get("content_intake.phones", {}) or {})
            phones[self.persona] = options
            self.cfg.set("content_intake.phones", phones)
            self.output.setPlainText(result)
        except Exception as exc:
            self.output.setPlainText(str(exc))

    def show_snapshot(self, data):
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("模拟器画面")
        pixmap = QPixmap()
        pixmap.loadFromData(data, "PNG")
        image = QLabel(dialog)
        image.setPixmap(scale_pixmap(pixmap, 680, 620))
        QVBoxLayout(dialog).addWidget(image)
        dialog.show()
