"""角色卡「＋QQ」按钮的在线判据。

2026-11-04 的现场：用户根本没启动 QQ / NapCat，角色卡上却写着「已连」。
根因是判据读了 `bridge_state.json` 的 `listening`（本机端口开着）
而不是 `connected`（真有客户端连上来）。
"""

import json

import pytest

from src.gui.persona_qq_card import (
    _STATE_ONLINE,
    _STATE_READY,
    PersonaQqCardMixin,
)


class _Card(PersonaQqCardMixin):
    """只带判据需要的最小外壳：一个 config_manager。"""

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
    "self_uin": "3976910655",
    "listen_port": 6701,
    "token": "puresis-dafeiyu-0ohf9yztumx7rnlqkp652w1g",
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


def test_connect_button_launches_the_configured_script(mem, monkeypatch, tmp_path):
    """填了「启动脚本」之后，点「连QQ」要顺手把 QQ 那侧拉起来。"""
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched = []
    monkeypatch.setattr("src.gui.persona_qq_card.os.startfile",
                        lambda p: launched.append(p), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: "none", raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")   # 状态文件不存在 -> READY

    assert launched == [str(script)]


def test_qq_already_running_is_not_launched_twice(mem, monkeypatch, tmp_path):
    """NapCat 已经注进去了就不要再开一个（两个实例会互相把号踢下线）。"""
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched = []
    monkeypatch.setattr("src.gui.persona_qq_card.os.startfile",
                        lambda p: launched.append(p), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: "hooked", raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []


def test_bare_qq_blocks_the_launch(mem, monkeypatch, tmp_path):
    """开着的是裸 QQ（没 hook）：这时候再启动会被单实例锁吃掉，必须拦住。"""
    script = tmp_path / "start-dafeiyu-qq.bat"
    script.write_text("@echo off\n", encoding="utf-8")
    card = _Card([dict(BRIDGE, launcher=str(script))])
    launched, toast = [], []
    monkeypatch.setattr("src.gui.persona_qq_card.os.startfile",
                        lambda p: launched.append(p), raising=False)
    monkeypatch.setattr(card, "_qq_process_scan", lambda: "bare", raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)
    monkeypatch.setattr(card, "_toast_qq", lambda t: toast.append(t), raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []
    assert toast and "关掉" in toast[0]


def test_no_launcher_configured_just_starts_the_bridge(mem, monkeypatch):
    """没填启动脚本的人走原来的手动流程：只提交，不去碰系统。"""
    card = _Card([BRIDGE])
    launched = []
    monkeypatch.setattr("src.gui.persona_qq_card.os.startfile",
                        lambda p: launched.append(p), raising=False)
    monkeypatch.setattr(card, "_submit_qq_action", lambda p, a: None, raising=False)

    card._on_qq_button_clicked("大肥鱼")

    assert launched == []
