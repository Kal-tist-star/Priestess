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
import os
import subprocess
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton

from ..services.bridge_control import ACTION_DISABLE, ACTION_ENABLE, BridgeControl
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
_SIDECAR_DIR = Path(r"D:\AI\napcat\shell-dafeiyu")
_SIDECAR_TASK = "PuresisNapCatDafeiyu"
_SIDECAR_BAT = "start-dafeiyu-qq.bat"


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

    def _qq_persona_row(self, persona: str) -> dict:
        """这个角色在 `qq_bridges` 里那一条（没有就空 dict）。"""
        cfg = getattr(self, "config_manager", None)
        if cfg is None:
            return {}
        try:
            rows = list(cfg.get("qq_bridges", []) or [])
        except Exception:  # noqa: BLE001
            rows = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("persona") or row.get("bridge_id") or "").strip()
            if name == persona:
                return row
        return {}

    def _qq_persona_configured(self, persona: str) -> bool:
        """这个角色**能不能真的连** —— 不只是"有条目"。

        判据是「有这条 且 号与 token 都填了」。只写了 `{bridge_id: dafeiyu}`
        这种空壳条目不算：按钮显示「连QQ」而点下去必然被 validate 打回，
        比直接显示「＋QQ」让人去补更让人困惑。

        不能用 `bridge_settings_list()`：它按 `enabled` 过滤，一个配好了但
        暂时关着的号会被当成"没配"，用户会以为自己填的东西丢了。
        """
        row = self._qq_persona_row(persona)
        if row:
            uin = str(row.get("self_uin") or "").strip()
            token = str(row.get("token") or "").strip()
            return bool(uin and token)
        cfg = getattr(self, "config_manager", None)
        try:
            main = (cfg.get("qq_bridge", {}) or {}) if cfg is not None else {}
        except Exception:  # noqa: BLE001
            main = {}
        if str((main or {}).get("persona") or "").strip() != persona:
            return False
        # 主桥（`qq_bridge` 那块）只要 persona 对上就算配好 —— 它的 token
        # 早就在，从来不用界面填。
        return True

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
            if self._qq_setup_dialog(persona_name):
                self._submit_qq_action(persona_name, ACTION_ENABLE)
            return
        if state == _STATE_ONLINE:
            self._submit_qq_action(persona_name, ACTION_DISABLE)
            return
        # 先把 QQ 那侧拉起来（配了启动脚本才做），再让 core 开监听
        self._launch_qq_client(persona_name)
        self._submit_qq_action(persona_name, ACTION_ENABLE)

    def _qq_process_scan(self) -> str:
        """看看 QQ 现在是个什么状态。

        返回 `hooked`（NapCat 的 hook 已经注进去了）/ `bare`（QQ 开着但没带
        NapCat —— 这种连不上，得先关掉重开）/ `none`（根本没开）。

        只看进程名不够：用户随手双击 QQ 图标就有一个 `QQ.exe`，那种是不会连
        OneBot 的。判据是进程里有没有加载 NapCat 的 hook 模块。
        """
        try:
            import psutil
        except Exception:  # noqa: BLE001 —— 没装 psutil 就退回只看进程名
            try:
                out = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq QQ.exe", "/NH"],
                    capture_output=True, text=True, timeout=3,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return "bare" if "QQ.exe" in (out.stdout or "") else "none"
            except Exception:  # noqa: BLE001
                return "none"
        found_bare = False
        for proc in psutil.process_iter(["pid", "name"]):
            if (proc.info.get("name") or "").lower() != "qq.exe":
                continue
            found_bare = True
            try:
                for mm in proc.memory_maps():
                    if "napcat" in (mm.path or "").lower():
                        return "hooked"
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                continue
        return "bare" if found_bare else "none"

    def _qq_client_running(self) -> bool:
        """NapCat 已经注进去了没 —— 注进去了就别再开第二个。"""
        return self._qq_process_scan() == "hooked"

    def _launch_qq_client(self, persona_name: str) -> None:
        """点「连QQ」时顺手把 QQ/NapCat 拉起来。

        只做一件事：把配置里写的启动脚本送出去 —— 脚本自己提权（弹一次 UAC），
        这里不碰 UAC。没配脚本 / 脚本不存在 / 已经注好了，都静默跳过。
        最麻烦的是「裸 QQ 开着」：那玩意儿不连 OneBot，还得先让用户关掉。
        """
        row = self._qq_persona_row(persona_name)
        raw = str((row or {}).get("launcher") or "").strip()
        task = str((row or {}).get("launcher_task") or "").strip()
        if not raw and not task:
            # 配置里没这两项时，本机那份 NapCat 侧车兜底（见模块顶部常量）。
            sidecar = _SIDECAR_DIR / _SIDECAR_BAT
            if sidecar.is_file():
                raw, task = str(sidecar), _SIDECAR_TASK
                logger.info("QQ 按钮：%s 配置里没写启动器，改用侧车兜底 %s", persona_name, task)
        if not raw and not task:
            return
        script = Path(raw) if raw else None
        if script is not None and not script.is_file():
            logger.warning("QQ 按钮：启动脚本不存在：%s", raw)
            script = None
            if not task:
                return
        state = self._qq_process_scan()
        if state == "hooked":
            logger.info("QQ 按钮：%s 的 NapCat 已经在跑了，不重复启动", persona_name)
            return
        if state == "bare":
            # 裸 QQ 占着单实例锁，这时候再点启动只会被它吃掉参数、hook 注不进去。
            self._toast_qq("QQ 已经开着但没带 NapCat，先把它关掉再点")
            logger.warning("QQ 按钮：%s 有一个裸 QQ 在跑（没注入 hook），跳过启动",
                           persona_name)
            return
        if task:
            # 计划任务是「最高权限 + 隐藏窗口」的入口：不弹 UAC、不留黑窗口。
            try:
                done = subprocess.run(
                    ["schtasks", "/run", "/tn", task],
                    capture_output=True, text=True, timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if done.returncode == 0:
                    logger.info("QQ 按钮：%s 的计划任务 %s 已触发", persona_name, task)
                    return
                logger.warning("QQ 按钮：计划任务 %s 没跑起来：%s", task,
                               ((done.stdout or "") + (done.stderr or "")).strip()[:200])
            except Exception as exc:  # noqa: BLE001 —— 回退到直接开脚本
                logger.warning("QQ 按钮：触发计划任务 %s 失败：%s", task, exc)
        if script is None:
            return
        try:
            os.startfile(str(script))  # noqa: S606 —— 用户自己填的本地脚本
            logger.info("QQ 按钮：%s 的启动脚本已送出（%s）", persona_name, script)
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 按钮：没能启动 QQ（%s）：%s", raw, exc)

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
        from PyQt6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout,
                                     QLabel, QLineEdit, QVBoxLayout)

        dlg = QDialog(self)
        dlg.setWindowTitle(f"给 {persona_name} 接 QQ")
        dlg.setMinimumWidth(380)
        outer = QVBoxLayout(dlg)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)

        tip = QLabel("填这个角色自己的号。一个 NapCat 只管一个号，"
                     "所以要另开一个 NapCat 实例，把它连到下面的端口。")
        tip.setWordWrap(True)
        outer.addWidget(tip)

        form = QFormLayout()
        form.setSpacing(8)
        uin = QLineEdit()
        uin.setPlaceholderText("例如 1234567890")
        port = QLineEdit()
        port.setPlaceholderText("6701")
        token = QLineEdit()
        token.setPlaceholderText("和那个 NapCat 里填的一致")
        launcher = QLineEdit()
        launcher.setPlaceholderText("可留空。填了就能点「连QQ」自动开 QQ")
        # 之前填过的带出来，免得每次从头输（缺的那项留空让人补）
        row = self._qq_persona_row(persona_name)
        if row:
            uin.setText(str(row.get("self_uin") or ""))
            port.setText(str(row.get("listen_port") or ""))
            token.setText(str(row.get("token") or ""))
            launcher.setText(str(row.get("launcher") or ""))
        form.addRow("QQ 号", uin)
        form.addRow("监听端口", port)
        form.addRow("Token", token)
        form.addRow("启动脚本", launcher)
        outer.addLayout(form)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(dlg.accept)
        box.rejected.connect(dlg.reject)
        outer.addWidget(box)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False

        uin_text = uin.text().strip()
        port_text = port.text().strip() or "6701"
        token_text = token.text().strip()
        if not uin_text or not token_text:
            self._toast_qq("QQ 号和 Token 都得填")
            return False
        try:
            port_num = int(port_text)
        except ValueError:
            self._toast_qq("端口要填数字")
            return False

        try:
            self._qq_save_bridge_config(persona_name, uin_text, port_num,
                                        token_text, launcher.text().strip())
        except Exception as exc:  # noqa: BLE001
            self._toast_qq(f"没存进去：{exc}")
            return False
        return True

    def _qq_save_bridge_config(self, persona_name: str, uin: str,
                               port: int, token: str,
                               launcher: str = "") -> None:
        """把这条写进 `settings.json` 的 `qq_bridges`（存在就改，没有就加）。"""
        cfg = self.config_manager
        rows = list(cfg.get("qq_bridges", []) or [])
        base = cfg.get("qq_bridge", {}) or {}
        entry = {
            "bridge_id": persona_name,
            "enabled": True,
            "persona": persona_name,
            "self_uin": uin,
            "listen_port": port,
            "token": token,
            "mode": base.get("mode", "L2"),
        }
        if launcher:
            entry["launcher"] = launcher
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
        cfg.save_config()
        logger.info("QQ 按钮：%s 的号已写进配置（端口 %s）", persona_name, port)
