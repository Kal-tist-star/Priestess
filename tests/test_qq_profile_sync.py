"""B2.3 跨通道自我形象同步 —— 门禁。

覆盖四件事：
1. **本地改动才推**：快照比对，不重复推、不漏推（含"推失败不推进"）。
2. **尺寸闸门真的挡**：低于 200px 的头像不发 action，且留在 pending 里。
3. **断线不发 action**：``connections == 0`` 时一个动作都不发，状态不推进。
4. **只读不写**：``pull()`` 读到 QQ 侧偏离只记 ``drift``，本地状态不动。

这里全程用假桥（``_FakeBridge``）：真 NapCat 不在测试里出现。桥的真实
接口契约由 ``tests/test_qq_bridge.py`` 钉着，同步层只依赖
``connections`` / ``call_action`` 两个属性。
"""

import asyncio
from types import SimpleNamespace

import pytest
from PIL import Image

from src.services.persona_self import PersonaSelf
from src.services.qq_profile_sync import (
    CODE_STATUS,
    STATUS_CODES,
    QqProfileSync,
    qq_status_kind,
)


class _FakeBridge:
    """只实现同步层依赖的两个属性 + 一个方法。"""

    def __init__(self, connections=1):
        self.connections = connections
        self.calls = []
        self.fail = set()
        self.responses = {}
        self.settings = SimpleNamespace(self_uin="10000")

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        if action in self.fail:
            raise RuntimeError(f"{action} 不支持")
        return self.responses.get(action, {})


@pytest.fixture
def store(tmp_path):
    return PersonaSelf("银狼", path=tmp_path / "self.json")


@pytest.fixture
def sync(store, tmp_path):
    return QqProfileSync(_FakeBridge(), store,
                         state_path=tmp_path / "qq_profile.json")


def _make_png(path, size=200):
    Image.new("RGB", (size, size), (10, 20, 30)).save(path)
    return path


# ── 1. 快照比对 ─────────────────────────────────────────────


def test_nothing_local_means_no_action(store, sync):
    assert sync.pending() == []
    res = asyncio.run(sync.sync_once())
    assert res["ok"] is True
    assert res["pushed"] == []
    assert sync._bridge.calls == []


def test_avatar_pushed_once_then_not_again(store, sync, tmp_path):
    img = _make_png(tmp_path / "me.png")
    store.set_avatar(str(img), "换张头像试试")

    assert sync.pending() == ["avatar"]
    res = asyncio.run(sync.sync_once())
    assert res["pushed"] == ["avatar"]
    assert sync._bridge.calls == [("set_qq_avatar", {"file": str(img)})]

    assert sync.pending() == []
    asyncio.run(sync.sync_once())
    assert len(sync._bridge.calls) == 1


def test_longnick_and_status_pushed_with_correct_params(store, sync):
    store.set_longnick("今天也在打排位")
    store.set_status("busy")

    res = asyncio.run(sync.sync_once())
    assert res["pushed"] == ["longnick", "status"]
    # 签名走 set_qq_profile 的 personal_note；nickname 只在读得到时才带
    assert ("set_qq_profile", {"personal_note": "今天也在打排位"}) in sync._bridge.calls
    assert ("set_online_status",
            {"status": STATUS_CODES["busy"], "ext_status": 0,
             "battery_status": 100}) in sync._bridge.calls

def test_small_avatar_skipped_and_stays_pending(store, sync, tmp_path):
    img = _make_png(tmp_path / "tiny.png", size=50)
    store.set_avatar(str(img), "随手截的图")

    res = asyncio.run(sync.sync_once())
    assert res["pushed"] == []
    assert "avatar" in res["skipped"]
    assert sync._bridge.calls == []
    assert sync.pending() == ["avatar"]


def test_unknown_status_kind_skipped(store, sync):
    store.set_status("flying")
    res = asyncio.run(sync.sync_once())
    assert res["pushed"] == []
    assert "status" in res["skipped"]


# ── 2. 断线 / 失败 ─────────────────────────────────────────


def test_not_connected_sends_nothing(store, tmp_path):
    bridge = _FakeBridge(connections=0)
    sync = QqProfileSync(bridge, store, state_path=tmp_path / "s.json")
    store.set_longnick("签名先放着")

    res = asyncio.run(sync.sync_once())
    assert res["ok"] is False
    assert res["reason"] == "not_connected"
    assert bridge.calls == []
    assert sync.pending() == ["longnick"]


def test_failure_keeps_pending_then_retries(store, sync, tmp_path):
    img = _make_png(tmp_path / "me.png")
    store.set_avatar(str(img), "换张头像试试")
    sync._bridge.fail = {"set_qq_avatar"}

    res = asyncio.run(sync.sync_once())
    assert res["ok"] is False
    assert "avatar" in res["errors"]
    assert sync.pending() == ["avatar"]

    sync._bridge.fail = set()
    res = asyncio.run(sync.sync_once())
    assert res["pushed"] == ["avatar"]
    assert sync.pending() == []


# ── 3. 反向读：只记 drift ───────────────────────────────────


def test_pull_records_drift_without_overwriting_local(store, sync):
    store.set_status("online")
    sync._bridge.responses["get_user_status"] = {"status": 50}

    res = asyncio.run(sync.pull())
    assert res["ok"] is True
    assert res["drift"] is True
    assert res["qq_status"] == "busy"
    assert sync.load_state()["drift"]["qq_status"] == "busy"
    # 本地仍是真相
    assert store.status["kind"] == "online"


def test_pull_unsupported_is_silent(store, sync):
    store.set_status("online")
    sync._bridge.fail = {"get_user_status"}

    res = asyncio.run(sync.pull())
    assert res["ok"] is False
    assert "drift" not in sync.load_state()


def test_pull_same_status_no_drift(store, sync):
    store.set_status("online")
    sync._bridge.responses["get_user_status"] = {"status": 10}
    res = asyncio.run(sync.pull())
    assert res["drift"] is False
    assert "drift" not in sync.load_state()


# ── 4. 状态码映射 ──────────────────────────────────────────


def test_status_code_roundtrip():
    assert all(CODE_STATUS[code] == kind for kind, code in STATUS_CODES.items())
    assert qq_status_kind({"status": 10}) == "online"
    assert qq_status_kind(50) == "busy"
    assert qq_status_kind("70") == "dnd"
    assert qq_status_kind({"online": True}) == ""
    assert qq_status_kind({}) == ""
    assert qq_status_kind(None) == ""
