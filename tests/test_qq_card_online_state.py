"""角色卡「＋QQ」按钮的在线判据。

2026-11-04 的现场：用户根本没启动 QQ / NapCat，角色卡上却写着「已连」。
根因是判据读了 `bridge_state.json` 的 `listening`（本机端口开着）
而不是 `connected`（真有客户端连上来）。
"""

import json
from types import SimpleNamespace

import pytest

from src.gui.persona_qq_card import (
    _STATE_ONLINE,
    _STATE_READY,
    PersonaQqCardMixin,
)
from src.services.napcat_launcher import QQ_BARE_NOTICE, QQ_UNKNOWN_NOTICE, scan_qq_process


class _Card(PersonaQqCardMixin):
    """只带判据需要的最小外壳：一个 config_manager。"""

    def _show_qq_login(self, persona):
        self.opened = persona

    def __init__(self, bridges):
        self.config_manager = _Cfg(bridges)


class _Cfg:
    def __init__(self, bridges):
        self._bridges = bridges

    def get(self, key, default=None):
        if key == "qq_bridges":
            return self._bridges
        return default


BRIDGE = {
    "bridge_id": "大肥鱼",
    "persona": "大肥鱼",
    "self_uin": "100001",
    "owner_uin": "100002",
    "listen_port": 6701,
    "token": "synthetic-bridge-token",
    "enabled": True,
}


def _write_state(tmp_path, persona, **fields):
    mem = tmp_path / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    payload = {"schema_version": 1, "persona": persona, "enabled": True}
    payload.update(fields)
    (mem / f"{persona}_bridge_state.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setattr("src.gui.persona_qq_card.data_root", lambda: tmp_path)
    return tmp_path


def test_port_listening_alone_is_not_online(mem):
    """端口开着、但没有任何客户端连上来 —— 按钮必须是「连QQ」，不能是「已连」。"""
    _write_state(mem, "大肥鱼", listening=True, connected=False, listen="127.0.0.1:6701")
    state, hint = _Card([BRIDGE])._qq_persona_state("大肥鱼")
    assert state == _STATE_READY
    assert "已连" not in hint


def test_real_connection_reads_as_online(mem):
    """真有客户端连上（connected=true）才算在线。"""
    _write_state(mem, "大肥鱼", listening=True, connected=True, listen="127.0.0.1:6701")
    state, hint = _Card([BRIDGE])._qq_persona_state("大肥鱼")
    assert state == _STATE_ONLINE
    assert "在线" in hint


def test_missing_state_file_is_not_online(mem):
    """状态文件还没写出来（core 刚启动）也不能冒充在线。"""
    state, _hint = _Card([BRIDGE])._qq_persona_state("大肥鱼")
    assert state == _STATE_READY


def test_unconfigured_persona_offers_the_setup_dialog(mem):
    """空壳条目（有 bridge_id 没号没 token）显示「＋QQ」，引导去填。"""
    state, _hint = _Card([{"bridge_id": "大肥鱼"}])._qq_persona_state("大肥鱼")
    assert state == "none"


def test_first_run_requires_owner_before_bridge_can_connect(mem):
    card = _Card([dict(BRIDGE, owner_uin="")])
    assert card._qq_persona_state("大肥鱼")[0] == "none"


def test_selected_napcat_directory_controls_qr_and_hidden_launcher(tmp_path, monkeypatch):
    from src.services import napcat_launcher

    selected = tmp_path / "NapCat test"
    selected.mkdir()
    (selected / "napcat.mjs").touch()
    launcher = selected / "launcher-user.bat"
    launcher.touch()
    calls = []
    monkeypatch.setattr(napcat_launcher.os, "startfile",
                        lambda path, op, **kwargs: calls.append((path, op, kwargs)), raising=False)
    row = {"napcat_dir": str(selected)}
    legacy = tmp_path / "old"
    assert napcat_launcher.resolve_napcat(row, "银狼", sidecar_dir=legacy) == (selected, launcher)
    assert napcat_launcher.launch_qq(row, "银狼", sidecar_dir=legacy, scan=lambda: "none",
                                     status=pytest.fail)
    assert calls == [(str(launcher), "open", {"cwd": str(selected), "show_cmd": 0})]


@pytest.mark.parametrize("select_inner_folder", [False, True])
def test_standalone_node_uses_the_same_directory_for_qr_and_onebot(tmp_path, monkeypatch, select_inner_folder):
    from src.services import napcat_launcher as launcher

    folder = tmp_path / "独立实例"
    instance = folder / "napcat"
    instance.mkdir(parents=True)
    for filename in ("node.exe", "index.js", "napcat.bat", "napcat/napcat.mjs"):
        (folder / filename).touch()
    selected = instance if select_inner_folder else folder
    row = {"napcat_dir": str(selected)}
    assert launcher.is_napcat_directory(selected)
    assert launcher.resolve_napcat(row, "大肥鱼", sidecar_dir=tmp_path / "legacy") == (instance, folder / "napcat.bat")

    launcher.configure_local_onebot(selected, "大肥鱼", "100001", 6701, "synthetic-token")
    assert (instance / "config/onebot11_100001.json").is_file()
    launches = []
    monkeypatch.setattr(launcher, "_standalone_running", lambda _: bool(launches))
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda args, **options: launches.append((args, options)))
    monkeypatch.setenv("NAPCAT_WEBUI_SECRET_KEY", "unrelated-global-token")
    for _ in range(2):
        assert launcher.launch_qq(row, "大肥鱼", sidecar_dir=tmp_path / "legacy",
                                  scan=lambda: pytest.fail("Standalone does not inspect QQ.exe"), status=pytest.fail)
    (args, options), = launches
    assert args == [str(folder.resolve() / "node.exe"), str(folder.resolve() / "index.js")]
    assert options["creationflags"] == getattr(launcher.subprocess, "CREATE_NO_WINDOW", 0)
    assert options["env"]["NAPCAT_QQ_DATA_DIR"] == str(instance.resolve() / "qq-data")
    assert "NAPCAT_WEBUI_SECRET_KEY" not in options["env"]
    webui = json.loads((instance / "config/webui.json").read_text(encoding="utf-8"))
    assert webui["host"] == "127.0.0.1" and webui["autoLoginAccount"] == "" and len(webui["token"]) >= 24


def test_app_configures_only_selected_onebot_client_and_can_retry(tmp_path):
    from src.services.napcat_launcher import configure_local_onebot

    config = tmp_path / "config"
    config.mkdir()
    (config / "webui.json").write_text("{}", encoding="utf-8")
    original = {"network": {"websocketClients": [{"name": "Other", "url": "ws://127.0.0.1:6799"}],
                            "websocketServers": [{"name": "Keep"}]}}
    path = config / "onebot11_100001.json"
    path.write_text(json.dumps(original), encoding="utf-8")
    configure_local_onebot(tmp_path, "大肥鱼", "100001", 6701, "test-token")
    configure_local_onebot(tmp_path, "大肥鱼", "100001", 6702, "second-token")
    network = json.loads(path.read_text(encoding="utf-8"))["network"]
    other, puresis = network["websocketClients"]
    assert other == original["network"]["websocketClients"][0]
    assert network["websocketServers"] == original["network"]["websocketServers"]
    assert puresis["url"] == "ws://127.0.0.1:6702"
    assert puresis["token"] == "second-token" and puresis["messagePostFormat"] == "array"


def test_connect_button_launches_the_configured_script(mem, monkeypatch, tmp_path):
    """填了「启动脚本」之后，点「连QQ」要顺手把 QQ 那侧拉起来。"""
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched = []
    monkeypatch.setattr("src.services.napcat_launcher.os.startfile",
                        lambda p, op, **kw: launched.append((p, op, kw["show_cmd"])), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: "none", raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")   # 状态文件不存在 -> READY

    assert launched == [(str(script), "open", 0)]
    assert card.opened == "大肥鱼"


def test_qq_already_running_is_not_launched_twice(mem, monkeypatch, tmp_path):
    """NapCat 已经注进去了就不要再开一个（两个实例会互相把号踢下线）。"""
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched = []
    monkeypatch.setattr("src.services.napcat_launcher.os.startfile",
                        lambda p, op, **kw: launched.append((p, op, kw["show_cmd"])), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: "hooked", raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []


@pytest.mark.parametrize(("state", "notice"), [("bare", QQ_BARE_NOTICE), ("unknown", QQ_UNKNOWN_NOTICE)])
def test_qq_without_confirmed_napcat_blocks_the_launch(mem, monkeypatch, tmp_path, state, notice):
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched, toast = [], []
    monkeypatch.setattr("src.services.napcat_launcher.os.startfile",
                        lambda p, op, **kw: launched.append((p, op, kw["show_cmd"])), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: state, raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)
    monkeypatch.setattr(card, "_toast_qq", lambda t: toast.append(t), raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []
    assert toast == [notice]


@pytest.mark.parametrize(("inspection", "expected"), [
    ("gone", "none"), ("gone_after_inspection", "none"), ("denied", "unknown"),
    ("QQ.exe", "bare"), ("NapCatWinBootHook.dll", "hooked"),
])
def test_qq_process_scan_reports_only_confirmed_plain_qq(monkeypatch, inspection, expected):
    import psutil

    running = iter((True, inspection != "gone_after_inspection"))

    def memory_maps():
        if inspection == "gone":
            raise psutil.NoSuchProcess(123)
        if inspection == "denied":
            raise psutil.AccessDenied(123)
        return [SimpleNamespace(path=rf"C:\NapCat\QQ\{inspection}")]

    proc = SimpleNamespace(info={"name": "QQ.exe"}, is_running=lambda: next(running), memory_maps=memory_maps)
    monkeypatch.setattr(psutil, "process_iter", lambda _: iter((proc,)))
    assert scan_qq_process() == expected


def test_no_launcher_configured_just_starts_the_bridge(mem, monkeypatch):
    """没填启动脚本的人走原来的手动流程：只提交，不去碰系统。"""
    monkeypatch.setattr("src.gui.persona_qq_card._SIDECAR_DIR", mem / "missing")
    card = _Card([BRIDGE])
    launched = []
    monkeypatch.setattr("src.services.napcat_launcher.os.startfile",
                        lambda p, op, **kw: launched.append((p, op, kw["show_cmd"])), raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []


def test_login_image_expiry_and_connected_status(tmp_path):
    from PyQt6.QtGui import QImage
    from PyQt6.QtWidgets import QApplication
    from src.gui.qq_login import QqLoginDialog
    import os
    app = QApplication.instance() or QApplication([])
    image = tmp_path / "qrcode.png"
    qr = QImage(24, 24, QImage.Format.Format_RGB32)
    qr.fill(0xffffff)
    assert qr.save(str(image))
    online = []
    dialog = QqLoginDialog(None, "合成账号", image, lambda: bool(online), lambda: {}, lambda _: None)
    assert not dialog.image.pixmap().isNull()
    os.utime(image, (1, 1))
    dialog.refresh()
    assert dialog.image.pixmap().isNull() and "过期" in dialog.status.text()
    online.append(True)
    dialog.refresh()
    assert not dialog.timer.isActive() and "已连接" in dialog.status.text()
    dialog.close()


def test_missing_webui_offers_retry_instead_of_renew(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from src.gui.qq_login import QqLoginDialog

    app = QApplication.instance() or QApplication([])
    called = []
    dialog = QqLoginDialog(None, "大肥鱼", tmp_path / "cache/qrcode.png", lambda: False,
                           lambda: {}, lambda _: None, reconnect=lambda: called.append(True))
    dialog.webui = "offline"
    dialog.refresh()
    assert "等待 NapCat 启动" == dialog.status.text()
    assert dialog.renew.isHidden() and dialog.qr_card.isHidden()
    assert not dialog.retry_button.isHidden()
    dialog.retry_button.click()
    assert called == [True]
    dialog.close()


def test_choosing_standalone_root_uses_resolved_qr_directory(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication, QFileDialog
    from src.gui.qq_login import QqLoginDialog

    app = QApplication.instance() or QApplication([])
    root = tmp_path / "NapCat-银狼"
    instance = root / "napcat"
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(root))
    dialog = QqLoginDialog(None, "银狼", None, lambda: False, lambda: {}, lambda _: instance)

    dialog.choose()

    assert dialog.qr_path == instance / "cache" / "qrcode.png"
    dialog.close()


def test_new_qr_with_offline_webui_reports_interrupted_startup(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from src.gui.qq_login import QqLoginDialog

    app = QApplication.instance() or QApplication([])
    image = tmp_path / "cache/qrcode.png"
    image.parent.mkdir()
    dialog = QqLoginDialog(None, "大肥鱼", image, lambda: False, lambda: {}, lambda _: None,
                           reconnect=lambda: None)
    image.touch()
    dialog.webui = "offline"
    dialog.refresh()

    assert dialog.status.text() == "NapCat 启动中断"
    assert dialog.qr_card.isHidden()
    assert not dialog.retry_button.isHidden()
    dialog.close()


def test_offline_webui_stops_showing_wait_after_startup_timeout(tmp_path):
    from PyQt6.QtWidgets import QApplication
    from src.gui.qq_login import QqLoginDialog

    app = QApplication.instance() or QApplication([])
    dialog = QqLoginDialog(None, "大肥鱼", tmp_path / "cache/qrcode.png", lambda: False,
                           lambda: {}, lambda _: None, reconnect=lambda: None)
    dialog._attempt_started -= 60
    dialog.webui = "offline"
    dialog.refresh()

    assert dialog.status.text() == "NapCat 未能启动"
    dialog.close()


def test_login_rechecks_and_clears_a_previous_process_conflict(tmp_path, monkeypatch):
    import asyncio

    from PyQt6.QtWidgets import QApplication
    from src.gui import qq_login

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(qq_login, "check_webui", lambda _: "offline")
    error = {"text": QQ_BARE_NOTICE}
    reconnected = []
    dialog = qq_login.QqLoginDialog(
        None, "合成账号", tmp_path / "cache/qrcode.png", lambda: False, lambda: {}, lambda _: None,
        reconnect=lambda: reconnected.append(True), launch_error=lambda: error.get("text"),
        process_scan=lambda: "none", clear_launch_error=error.clear,
    )
    assert dialog.status.text() == "等待普通 QQ 退出"

    asyncio.run(dialog._probe(dialog.qr_path, QQ_BARE_NOTICE))

    assert not error
    assert dialog.status.text() == "等待 NapCat 启动"
    assert not dialog.retry_button.isHidden()
    assert not reconnected
    dialog.close()


def test_renew_targets_local_napcat_instance(tmp_path, monkeypatch):
    import hashlib
    import requests
    from src.gui.qq_login import request_new_code

    folder = tmp_path / "config"
    folder.mkdir()
    (folder / "webui.json").write_text('{"port":6099,"token":"isolated"}', encoding="utf-8")
    calls = []

    class Session:
        trust_env = True
        headers = {}
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def post(self, url, json, timeout, allow_redirects):
            from types import SimpleNamespace
            calls.append((url, json, dict(self.headers), self.trust_env, allow_redirects))
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {"code": 0, "data": {"Credential": "session"}})

    monkeypatch.setattr(requests, "Session", Session)
    request_new_code(tmp_path)
    digest = hashlib.sha256(b"isolated.napcat").hexdigest()
    assert calls == [
        ("http://127.0.0.1:6099/api/auth/login", {"hash": digest}, {}, False, False),
        ("http://127.0.0.1:6099/api/QQLogin/RefreshQRcode", {}, {"Authorization": "Bearer session"},
         False, False),
    ]
