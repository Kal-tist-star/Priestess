"""角色卡上的「接上 QQ」按钮（2026-11-03）。

主人要的是：「切换到对应角色都有功能按键，点击后链接到 QQ，就算切换到其他
角色也可以继续保持连接，并且正常使用，正常回复」。

所以这里只做三件事：
1. 在每张角色卡右侧挂一个按钮，显示这个号当前是「没配 / 已配未连 / 在线」；
2. 点下去**不改任何运行期状态**，只往库里写一条 `bridge_requests`；
3. 回执从 `BridgeControl.latest()` 读，按钮自己跟着变。

**为什么不在这里直接 start 桥**：core 是独立进程（`spawn_core`），真正持有
`QqBridge` 的是它。GUI 里 new 一个 bridge 只会监听同一个端口然后撞车，而且
NapCat 连的是 core 那个进程 —— 号看着"连上了"，消息却一条都不回。

一个号一个角色，所以按钮的归属键是 persona（不是 bridge_id / 端口）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton

from ..services.bridge_control import ACTION_DISABLE, ACTION_ENABLE, BridgeControl
from ..services.napcat_launcher import (
    _SIDECAR_DIR, configure_local_onebot, is_napcat_directory, launch_qq,
    napcat_account_row, resolve_napcat, scan_qq_process,
)
from ..services.qq_bridge import QqBridgeSettings
from ..utils.path_utils import data_root

logger = logging.getLogger(__name__)

# 三种状态（按钮上的字 / tooltip 分开写：字要短，说明要能看懂）
_STATE_NONE = "none"
_STATE_READY = "ready"
_STATE_ONLINE = "online"
_STATE_BUSY = "busy"

# NapCat 侧车的默认入口。配置里 `launcher` / `launcher_task` 是可选字段，
# 而整份配置会被 `save_config()` 重写 —— 界面上没露过面的键有丢的风险，
# 丢了以后按钮就静默变成"点了没反应"。这里给本机那份侧车兜底：目录在就认。



class PersonaQqCardMixin:
    """给 `_make_persona_card` 用的按钮装配与刷新。"""

    # ---------------------------------------------------------------- 状态

    def _qq_persona_state(self, persona_name: str) -> tuple:
        """返回 `(state, 说明)`。

        在线与否看 core 写的桥状态文件，不看按钮上次点了什么 —— 用户可能
        在另一台窗口/NapCat 那边把号关了，界面不能一直显示"已连"。
        """
        persona = (persona_name or "").strip()
        if not persona:
            return _STATE_NONE, ""
        if not self._qq_persona_configured(persona):
            return _STATE_NONE, "这个角色还没配 QQ 号，点一下填"

        if self._qq_bridge_listening(persona):
            return _STATE_ONLINE, "在线。点一下断开"

        latest = self._qq_control_latest(persona)
        if latest and str(latest.get("status")) in ("pending", "sending"):
            return _STATE_BUSY, "正在接上…"
        if latest and str(latest.get("status")) == "failed":
            why = str(latest.get("result") or "").strip() or "没连上"
            return _STATE_READY, f"上次失败：{why}"
        return _STATE_READY, "点一下接上 QQ"

    def _qq_persona_configured(self, persona: str) -> bool:
        """连接需要已配置机器人 QQ 号、主人 QQ 号和 Token。"""
        row = self._login_options(persona)
        base = self.config_manager.get("qq_bridge", {}) or {}
        return all(str(value or "").strip() for value in (
            row.get("self_uin"), row.get("token"), row.get("owner_uin") or base.get("owner_uin"),
        ))

    def _qq_bridge_listening(self, persona: str) -> bool:
        """core 的桥状态文件：**真的有人连上来**才算在线。

        判据必须是 `connected`（`self._connected > 0` 的落盘值），不能是
        `listening` —— 后者只表示「本机这个端口开着、等谁来连」，QQ / NapCat
        一个进程都没起的时候它照样是 true。

        2026-11-04 就是被这个骗过：用户没启动 QQ，角色卡已经写「已连」，
        点下去还会去发断开请求。`connected` 两边都是 force 落盘的
        （`qq_bridge.py` 连接/断开分支都走 `_save_state(force=True, ...)`），
        不吃 30 秒节流，实时可信。
        """
        path = data_root() / "memories" / f"{persona}_bridge_state.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if not isinstance(raw, dict):
            return False
        return bool(raw.get("connected"))

    def _qq_control_latest(self, persona: str):
        try:
            storage = getattr(self.chat_manager, "storage", None)
            if storage is None:
                return None
            return BridgeControl(storage).latest(persona)
        except Exception:  # noqa: BLE001
            return None

    # ---------------------------------------------------------------- 装配

    def _attach_qq_button(self, card, card_layout, persona_name: str) -> None:
        """在角色卡右侧挂按钮（`_make_persona_card` 调）。

        整段包 try：一个按钮没挂上，角色卡本身必须还在 —— 否则切角色会
        少一张卡，比没有 QQ 按钮严重得多。
        """
        try:
            btn = QPushButton()
            btn.setObjectName("PersonaCardQq")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            # 字号走登记制（QSS 里的 font-size 会钉死 pixelSize，改设置到不了）
            from .styles import apply_px_font

            apply_px_font(btn, 11, "sans")
            # 卡片本身用 mousePressEvent 切角色；按钮自己吃掉按下事件，不会误切。
            btn.clicked.connect(
                lambda _checked=False, pn=persona_name:
                self._on_qq_button_clicked(pn))
            card_layout.addWidget(btn, 0)
            self._paint_qq_button(btn, persona_name)
            # 抽屉每次重灌卡片都是新按钮，旧列表随卡片一起被 deleteLater，
            # 所以这里只追加不清理（清理反而会碰到已删除的 C++ 对象）。
            if not hasattr(self, "_qq_card_buttons"):
                self._qq_card_buttons = []
            self._qq_card_buttons.append((btn, persona_name))
            self._start_qq_card_timer()
        except Exception:  # noqa: BLE001 —— 按钮坏不拖角色卡
            logger.exception("角色卡：%s 的 QQ 按钮没挂上", persona_name)

    def _start_qq_card_timer(self) -> None:
        """8 秒一刷：core 那边把号接上了，按钮要自己变，不用重开面板。

        首张卡挂按钮时懒启动 —— 没配 QQ 的人一次都不该起定时器。
        """
        if getattr(self, "_qq_card_timer", None) is not None:
            return
        try:
            from PyQt6.QtCore import QTimer

            timer = QTimer(self)
            timer.setInterval(8000)
            timer.timeout.connect(self._refresh_qq_buttons)
            timer.start()
            self._qq_card_timer = timer
        except Exception:  # noqa: BLE001
            logger.debug("QQ 按钮：定时刷新没起来")

    def _paint_qq_button(self, btn, persona_name: str) -> None:
        state, hint = self._qq_persona_state(persona_name)
        text = {
            _STATE_NONE: "＋QQ",
            _STATE_READY: "连QQ",
            _STATE_ONLINE: "已连",
            _STATE_BUSY: "…",
        }.get(state, "连QQ")
        btn.setText(text)
        btn.setToolTip(hint)
        btn.setProperty("qqState", state)
        # Qt 只认"属性变了要重新求值选择器"，否则换态不变色。
        style = btn.style()
        if style is not None:
            style.unpolish(btn)
            style.polish(btn)

    def _refresh_qq_buttons(self) -> None:
        """刷新所有还活着的角色卡按钮（回执变了、切角色、定时都调）。"""
        from .glass_drawer import widget_alive

        alive = []
        for btn, persona_name in list(getattr(self, "_qq_card_buttons", [])):
            try:
                if not widget_alive(btn):
                    continue
                self._paint_qq_button(btn, persona_name)
                alive.append((btn, persona_name))
            except RuntimeError:  # 抽屉重建时的死壳
                continue
        self._qq_card_buttons = alive

    # ---------------------------------------------------------------- 点击

    def _on_qq_button_clicked(self, persona_name: str) -> None:
        state, _hint = self._qq_persona_state(persona_name)
        if state == _STATE_NONE:
            if not self._qq_setup_dialog(persona_name):
                return
        if state == _STATE_ONLINE:
            self._submit_qq_action(persona_name, ACTION_DISABLE)
            return
        dialogs = getattr(self, "_qq_login_dialogs", {})
        if persona_name in dialogs:
            dialogs[persona_name].raise_()
            dialogs[persona_name].activateWindow()
            return
        if state != _STATE_BUSY:
            self._connect_qq(persona_name)
        self._show_qq_login(persona_name)

    def _connect_qq(self, persona):
        if not hasattr(self, "_qq_launch_errors"):
            self._qq_launch_errors = {}
        self._qq_launch_errors.pop(persona, None)
        if self._launch_qq_client(persona) is not False:
            self._submit_qq_action(persona, ACTION_ENABLE)

    def _login_options(self, persona):
        return napcat_account_row(self.config_manager, persona)

    def _show_qq_login(self, persona):
        from .qq_login import QqLoginDialog
        row = self._login_options(persona)
        folder, _ = resolve_napcat(row, persona, sidecar_dir=_SIDECAR_DIR)
        cfg = self.config_manager

        def save_folder(value):
            instance = Path(value)
            if not is_napcat_directory(instance):
                raise ValueError("请选择包含 napcat.mjs 或 config/webui.json 的 NapCat 实例目录")
            current = self._login_options(persona)
            base = cfg.get("qq_bridge", {}) or {}
            bridge = QqBridgeSettings.from_dict({**base, **current, "enabled": True})
            bridge.validate()
            configure_local_onebot(instance, persona, str(bridge.self_uin),
                                   bridge.listen_port, bridge.token)
            updated = dict(current, napcat_dir=str(instance))
            selected, _ = resolve_napcat(updated, persona, sidecar_dir=_SIDECAR_DIR)
            previous, _ = resolve_napcat(current, persona, sidecar_dir=_SIDECAR_DIR)
            if previous is None or selected.resolve() != previous.resolve():
                updated.pop("launcher", None)
                updated.pop("launcher_task", None)
            rows = list(cfg.get("qq_bridges", []) or [])
            for i, item in enumerate(rows):
                if isinstance(item, dict) and (item.get("persona") or item.get("bridge_id")) == persona:
                    rows[i] = updated
                    cfg.set("qq_bridges", rows)
                    break
            else:
                cfg.set("qq_bridge", updated)
            return selected

        dialog = QqLoginDialog(self, persona, folder / "cache" / "qrcode.png" if folder else None,
                               lambda: self._qq_bridge_listening(persona),
                               lambda: self._qq_control_latest(persona), save_folder,
                               reconnect=lambda: self._connect_qq(persona),
                               launch_error=lambda: getattr(self, "_qq_launch_errors", {}).get(persona),
                               process_scan=self._qq_process_scan,
                               clear_launch_error=lambda: getattr(self, "_qq_launch_errors", {}).pop(persona, None))
        if not hasattr(self, "_qq_login_dialogs"):
            self._qq_login_dialogs = {}
        self._qq_login_dialogs[persona] = dialog
        dialog.finished.connect(lambda _: self._qq_login_dialogs.pop(persona, None))
        dialog.show()

    def _qq_process_scan(self) -> str:
        return scan_qq_process()

    def _qq_client_running(self) -> bool:
        """NapCat 已经注进去了没 —— 注进去了就别再开第二个。"""
        return self._qq_process_scan() == "hooked"

    def _launch_qq_client(self, persona_name: str):
        def report(text):
            self._qq_launch_errors[persona_name] = text
            logger.warning("角色 %s 的 NapCat 启动失败：%s", persona_name, text)
            self._toast_qq(text)

        return launch_qq(self._login_options(persona_name), persona_name,
                         sidecar_dir=_SIDECAR_DIR, scan=self._qq_process_scan, status=report)

    def _submit_qq_action(self, persona_name: str, action: str) -> None:
        try:
            storage = getattr(self.chat_manager, "storage", None)
            if storage is None:
                raise RuntimeError("没有存储，core 收不到这条请求")
            BridgeControl(storage).submit(persona_name, action)
        except Exception as exc:  # noqa: BLE001 —— 界面只报一句，不炸
            logger.warning("QQ 按钮：%s 的 %s 请求没写进去: %s",
                           persona_name, action, exc)
            self._toast_qq(f"没能提交：{exc}")
            return
        self._refresh_qq_buttons()
        self._toast_qq("已提交，几秒内生效" if action == ACTION_ENABLE
                       else "正在断开…")

    def _toast_qq(self, text: str) -> None:
        """走窗口统一的 Toast；它自己会挑父窗口定位。"""
        try:
            from .toast import Toast
            Toast.info(self, text)
        except Exception:  # noqa: BLE001 —— 弹不出提示不该影响按钮
            logger.debug("QQ 按钮：toast 没弹出来（%s）", text)

    # ---------------------------------------------------------------- 配置

    def _qq_setup_dialog(self, persona_name: str) -> bool:
        """给这个角色填「QQ 号 / 端口 / token」，写进 `qq_bridges` 再返回 True。

        第二个号必须另开一个 NapCat 实例并把它反向 WS 指到这里的端口 ——
        一个 NapCat 只管一个号，这点在对话框里写清楚，不然会以为填错号了。
        """
        from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
                                     QLabel, QLineEdit, QHBoxLayout, QVBoxLayout, QWidget)
        from .glass_decor import apply_glass

        dlg = QDialog(self)
        dlg.setObjectName("GlassSurface")
        dlg.setWindowTitle(f"给 {persona_name} 接 QQ")
        dlg.setMinimumWidth(380)
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)

        tip = QLabel("给这个角色分配一个 QQ 号和一个 NapCat 实例。"
                     "选择本机 NapCat 目录后，保存时会为它配置反向连接。")
        tip.setWordWrap(True)
        outer.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)
        uin = QLineEdit()
        uin.setPlaceholderText("例如 1234567890")
        owner = QLineEdit()
        owner.setPlaceholderText("你用来与角色聊天的 QQ 号")
        port = QLineEdit()
        port.setPlaceholderText("6701")
        token = QLineEdit()
        token.setEchoMode(QLineEdit.EchoMode.Password)
        token.setPlaceholderText("和那个 NapCat 里填的一致")
        launcher = QLineEdit()
        launcher.setPlaceholderText("可留空。填了就能点「连QQ」自动开 QQ")
        folder_input = QLineEdit()
        folder_input.setPlaceholderText("已安装的 NapCat 实例目录")
        browse = QPushButton("选择目录")
        def choose_directory():
            selected = QFileDialog.getExistingDirectory(dlg, "选择 NapCat 实例目录", folder_input.text())
            if selected:
                folder_input.setText(selected)
        browse.clicked.connect(choose_directory)
        folder_fields = QWidget()
        folder_layout = QHBoxLayout(folder_fields)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.addWidget(folder_input)
        folder_layout.addWidget(browse)
        # 之前填过的带出来，免得每次从头输（缺的那项留空让人补）
        row = self._login_options(persona_name)
        base = self.config_manager.get("qq_bridge", {}) or {}
        owner.setText(str(row.get("owner_uin") or base.get("owner_uin") or ""))
        folder, _ = resolve_napcat(row, persona_name, sidecar_dir=_SIDECAR_DIR)
        if folder:
            folder_input.setText(str(folder))
        if row:
            uin.setText(str(row.get("self_uin") or ""))
            port.setText(str(row.get("listen_port") or ""))
            token.setText(str(row.get("token") or ""))
            launcher.setText(str(row.get("launcher") or ""))
        form.addRow("QQ 号", uin)
        form.addRow("主人 QQ 号", owner)
        form.addRow("监听端口", port)
        form.addRow("Token", token)
        form.addRow("NapCat 目录", folder_fields)
        form.addRow("启动脚本", launcher)
        for field in (uin, owner, port, token, folder_input, launcher):
            field.setObjectName("GlassInput")
        browse.setObjectName("GlassSecondaryBtn")
        tip.setObjectName("GlassSettingHint")
        outer.addLayout(form)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        box.button(QDialogButtonBox.StandardButton.Ok).setObjectName("GlassPrimaryBtn")
        box.button(QDialogButtonBox.StandardButton.Cancel).setObjectName("GlassSecondaryBtn")
        outer.addWidget(box)
        apply_glass(dlg)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False

        uin_text = uin.text().strip()
        port_text = port.text().strip() or "6701"
        owner_text = owner.text().strip()
        token_text = token.text().strip()
        if any(not value.isascii() or not value.isdecimal() for value in (uin_text, owner_text)):
            self._toast_qq("请填写有效的机器人 QQ 号和主人 QQ 号")
            return False
        if uin_text == owner_text:
            self._toast_qq("机器人 QQ 号和主人 QQ 号需要分开")
            return False
        folder_text = folder_input.text().strip()
        if folder_text and not token_text:
            from secrets import token_urlsafe
            token_text = token_urlsafe(24)
        if not token_text:
            self._toast_qq("请填写与外部 NapCat 一致的 Token")
            return False
        try:
            port_num = int(port_text)
        except ValueError:
            self._toast_qq("端口要填数字")
            return False

        try:
            self._qq_save_bridge_config(persona_name, uin_text, port_num,
                                        token_text, launcher.text().strip(), owner=owner_text,
                                        folder=folder_text)
        except Exception as exc:  # noqa: BLE001
            self._toast_qq(f"没存进去：{exc}")
            return False
        return True

    def _qq_save_bridge_config(self, persona_name: str, uin: str,
                               port: int, token: str,
                               launcher: str = "", *, owner: str, folder: str = "") -> None:
        """把这条写进 `settings.json` 的 `qq_bridges`（存在就改，没有就加）。"""
        cfg = self.config_manager
        rows = list(cfg.get("qq_bridges", []) or [])
        base = cfg.get("qq_bridge", {}) or {}
        if not 1 <= port <= 65535:
            raise ValueError("监听端口必须在 1 到 65535 之间")
        if not rows and base.get("enabled") and base.get("persona") and base.get("self_uin"):
            rows.append(dict(base, bridge_id=base.get("bridge_id") or base["persona"]))
        entry = {
            "bridge_id": persona_name,
            "enabled": True,
            "persona": persona_name,
            "self_uin": uin,
            "owner_uin": owner,
            "listen_port": port,
            "token": token,
            "mode": base.get("mode", "L2"),
        }
        entry["launcher"] = launcher
        entry["napcat_dir"] = folder
        for other in rows:
            if not isinstance(other, dict) or persona_name == (other.get("persona") or other.get("bridge_id")):
                continue
            if str(other.get("self_uin") or "") == uin:
                raise ValueError("这个 QQ 号已绑定其他角色")
            if str(other.get("listen_port") or base.get("listen_port") or 6700) == str(port):
                raise ValueError("这个监听端口已被其他角色使用")
        if folder:
            configure_local_onebot(Path(folder), persona_name, uin, port, token)
        hit = False
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            if str(row.get("persona") or "") == persona_name or \
                    str(row.get("bridge_id") or "") == persona_name:
                rows[idx] = {**row, **entry}
                hit = True
                break
        if not hit:
            rows.append(entry)
        cfg.set("qq_bridges", rows)
        logger.info("QQ 按钮：%s 的号已写进配置（端口 %s）", persona_name, port)
