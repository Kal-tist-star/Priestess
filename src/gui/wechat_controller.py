"""微信桥接控制器 — 从 MainWindow 提取的独立模块

管理微信 Bot 的生命周期、状态回调和 QR 弹窗。

色值口径（P4 微信批次收口）：本文件**一个颜色字面量都不写**。
  · 状态标签 —— 只写文案 + `wxState` 属性；色由 `get_titlebar_style()` 里
    `QLabel#titleBarWechat[wxState="..."]` 那组规则从令牌层下发。改属性后必须
    unpolish/polish 一次，否则样式不重算。
    (改前是 9 处硬编码色直接 setStyleSheet 覆写标签 —— 那是 P4-3 时点在
    标题栏那边的第 3 件"不跟条走"的控件，收口点在这里。)
  · QR 弹窗 —— 取 `resolved_tokens()`。
"""

import threading
import traceback

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QApplication,
)
from PyQt6.QtCore import Qt

from .styles import resolved_tokens, apply_px_font, chat_font_px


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
        # 扫码弹窗只弹一次(见 _update_ui)。`_qr_dialog` 只是保引用:
        # 非模态窗口若没人持有 Python 引用, 会被 GC 掉、窗口瞬间消失。
        self._qr_notified = False
        self._qr_dialog = None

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
        self._set_state("connecting")

    def stop(self):
        """停止微信桥接（保留 token，下次自动重连）"""
        if self._bot:
            self._bot.stop()
            self._bot = None
        self._drop_qr_dialog()
        self._status_label.setText("")
        self._set_state("idle")

    def revoke(self):
        """退出登录（清除 token，下次需要重新扫码）"""
        if self._bot:
            self._bot.revoke()
            self._bot = None
        self._drop_qr_dialog()
        self._status_label.setText("")
        self._set_state("idle")

    def _drop_qr_dialog(self):
        """收起遗留的扫码窗并复位"只弹一次"标记（下次手动开启还能弹）"""
        self._qr_notified = False
        d, self._qr_dialog = self._qr_dialog, None
        if d is not None:
            try:
                d.close()
            except Exception:
                pass

    def _on_status(self, status: str, detail: str = ""):
        """微信状态回调（从后台线程调用，通过信号回到主线程）"""
        self._status_signal.emit(status, detail)

    # 状态 → (标签文案, wxState 属性值)。色不在表里 —— 见模块 docstring:
    # 色由 get_titlebar_style() 的 [wxState="..."] 规则下发。
    # ⚠️ 这张表**不是** wxState 取值域的全部: `connecting` 是 start() 直接设的
    # **本地态**, bot 不会发它, 所以它不在这张表里(先前这里写着"唯一真相源",
    # 是错的)。取值域由门禁 test_wxstate_vocabulary_matches_the_bar_rules 从
    # 源码扫 _set_state 字面量 + 本表的值, 与条上的规则集合求**相等**, 多一档
    # 少一档都红 —— 别再在这句话里下"唯一"这类断言。
    _STATUS = {
        "qr_ready":      ("🔗 扫码",      "qr"),
        "scanned":       ("📱 已扫码",    "scanned"),
        "connected":     ("✅ 微信已连接", "connected"),
        "disconnected":  ("",            "idle"),
        "token_expired": ("⚠ Token过期",  "expired"),
        "error":         ("",            "error"),   # 文案要拼 detail, 下面单独写
    }

    def _set_state(self, state: str):
        """改 wxState 属性并让样式重算 —— 全程不碰 setStyleSheet

        polish 是必须的: 属性选择器的生效靠它, 老样式表下改属性不会自动重算。
        """
        w = self._status_label
        w.setProperty("wxState", state)
        w.style().unpolish(w)
        w.style().polish(w)

    def _update_ui(self, status: str, detail: str):
        """在主线程更新微信状态 UI —— 只写文案与状态属性, 颜色一律由条下发"""
        if status not in self._STATUS:
            return
        text, state = self._STATUS[status]
        if status == "error":
            text = f"❌ {detail[:30]}"
        self._status_label.setText(text)
        self._set_state(state)
        if status == "qr_ready":
            # 只弹第一次。bot 侧 run() 是 `while not await login()` 的死循环,
            # 二维码 4 分钟超时后会再来一次 qr_ready; 每次都 exec() 就是每 4 分钟
            # 一块模态遮罩砸脸上(2026-10-29 实测: 用户关一次弹一次, 以为程序坏了)。
            # 后续 qr_ready 只更新状态栏文案 —— 想再看弹窗就重新开关一次微信按钮。
            if not self._qr_notified:
                self._qr_notified = True
                self._show_qr_dialog(detail)
        elif status == "error":
            self._status_label.setToolTip(detail)

    def _show_qr_dialog(self, qr_url: str):
        """显示二维码链接对话框（色值全来自令牌层, 不再读旧 Theme）"""
        tok = resolved_tokens()
        p = tok["primary"]              # 原 neon_cyan
        e = tok["error"]                # 原 neon_pink（与标题栏 ✕ 悬停同一语义）
        r = tok["radius"]["button"]     # §3.4 按钮 9
        dialog = QDialog(self._parent)
        dialog.setObjectName("wxQrDialog")     # ← 表挂在自己身上, 选择器也认领这个名字
        dialog.setWindowTitle("微信扫码登录")
        dialog.setFixedSize(420, 200)
        # ⚠️ 自建弹窗**不适用** CLAUDE.md 那条"叶子像素件"豁免 —— 它嵌真实子控件,
        # 所以每一段选择器都得 #objectName。改前这里是裸 `QDialog{}` + 裸 `QLabel{}`,
        # 在本子树里等价 `*{...}`(门禁实测点名过这两条)。三个标签各自认领名字之后,
        # 那条"给所有 QLabel 上色"的共享规则也就不需要了 —— 谁要什么色写在谁头上。
        dialog.setStyleSheet(f"""
            #wxQrDialog {{
                background: {tok["overlay_bg"]};
                color: {tok["text_primary"]};
            }}
        """)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("请用微信扫描二维码登录")
        title.setObjectName("wxQrTitle")
        apply_px_font(title, 12, "mono", bold=True)
        # 改前这里是**整张表就是裸声明**的写法(`"color: X; font-weight: bold;"`),
        # 作用域同样是本控件 + 全部子孙; 认领名字之后跟另外两个标签一个口径。
        # 表里的 `font-weight: bold;` 2026-09-16 起删掉 —— 字重**只由登记下发**
        # (同一属性的第二个写入者是确定性赢家, 登记值会形同虚设)。
        title.setStyleSheet(
            f'#wxQrTitle {{ color: {p}; background: transparent; }}')
        layout.addWidget(title)

        hint = QLabel("复制下方链接到微信中打开，或扫描二维码：")
        hint.setObjectName("wxQrHint")
        apply_px_font(hint, 11, "sans")
        hint.setWordWrap(True)
        hint.setStyleSheet(
            f'#wxQrHint {{ color: {tok["text_primary"]}; background: transparent; }}')
        layout.addWidget(hint)

        link_label = QLabel(f'<a href="{qr_url}" style="color: {p};">{qr_url[:60]}...</a>')
        link_label.setObjectName("wxQrLink")
        link_label.setOpenExternalLinks(True)
        apply_px_font(link_label, 9, "mono")
        link_label.setWordWrap(True)
        link_label.setStyleSheet(
            f'#wxQrLink {{ color: {tok["text_primary"]}; background: transparent; }}')
        link_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        layout.addWidget(link_label)

        btn_layout = QHBoxLayout()
        # 按钮自带表 → 选择器必须 #objectName 限定(禁裸 QPushButton:
        # 裸选择器会匹配整棵子树, 是"就近级联覆盖"的经典踩点)
        copy_btn = QPushButton("复制链接")
        copy_btn.setObjectName("wxQrCopy")
        copy_btn.setStyleSheet(f"""
            QPushButton#wxQrCopy {{
                background: {tok["bg_hover"]};
                color: {tok["text_primary"]};
                border: 1px solid {tok["border"]};
                border-radius: {r}px;
                padding: 6px 16px;
                font-size: {chat_font_px(12)}px;
            }}
            QPushButton#wxQrCopy:hover {{
                border-color: {p};
                color: {p};
            }}
        """)
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(qr_url))
        btn_layout.addWidget(copy_btn)

        close_btn = QPushButton("关闭")
        close_btn.setObjectName("wxQrClose")
        close_btn.setStyleSheet(f"""
            QPushButton#wxQrClose {{
                background: transparent;
                color: {tok["text_secondary"]};
                border: 1px solid {tok["border"]};
                border-radius: {r}px;
                padding: 6px 16px;
                font-size: {chat_font_px(12)}px;
            }}
            QPushButton#wxQrClose:hover {{
                border-color: {e};
                color: {e};
            }}
        """)
        close_btn.clicked.connect(dialog.close)
        btn_layout.addWidget(close_btn)

        layout.addLayout(btn_layout)
        # 非模态: 扫码是"有空再处理"的事, 不该挡住聊天窗口(模态 exec 期间
        # 主窗口不响应输入)。关窗只关窗, bot 仍在轮询 —— 这是原设计,
        # 但现在不会再自动弹第二次。
        dialog.finished.connect(self._on_qr_closed)
        dialog.show()
        self._qr_dialog = dialog

    def _on_qr_closed(self, _result: int = 0):
        self._qr_dialog = None
