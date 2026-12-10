"""角色卡「接上 QQ」按钮的门禁（2026-11-03）。

主人要的是：「切换到对应角色都有功能按键，点击后链接到 QQ，就算切换到其他
角色也可以继续保持连接，并且正常使用，正常回复」。

这里钉的是那句话里的每一个分句：

1. **点按钮 ≠ 就地起桥**。GUI 和 core 是两个进程，界面点下去只能写一条
   `bridge_requests`；core 那一拍取出来执行。如果在界面里直接 `start()`，
   端口会和 core 那个撞车，而且 NapCat 连的是 core —— 号"连上了"却不回话。
2. **接上以后换角色照样回**。多桥并存，`_wire_one_bridge` 给新桥配齐
   发送器 / 表情 / 形象同步，`_rebuild_derived` 重算发说说与主动消息 ——
   漏了这一段就是"号连着、她的说说永远不发"。
3. **绝不借号**。`strict_settings_for` 找不到那个角色的配置就报错，不回落
   `qq_bridge`；回落等于拿主号的 token 和 uin 去冒充别人。
4. **主号不许在这里断**。`stack.bridge/sender/settings` 都指着第一个，
   摘掉它会让一票老调用方拿到 None。
"""

from __future__ import annotations

import asyncio
import copy

import pytest

from src.services import bridge_control as BC
from src.services import core_host as CH
from src.services.qq_bridge import QqBridgeSettings, strict_settings_for
from src.services.storage_service import StorageService


# ── 夹具 ────────────────────────────────────────────────────────


class _Config:
    def __init__(self, data):
        self._data = data
        self.reloads = 0

    def get(self, key, default=None):
        got = self._data.get(key, default)
        return default if got is None else got

    def reload(self):
        """启动时加载的那份配置：这里没有磁盘可读，只记被叫过几次。"""
        self.reloads += 1


class _DiskConfig(_Config):
    """模拟 settings.json：`disk` 是界面写的那份，`_data` 是 core 启动时的快照。"""

    def __init__(self, disk):
        super().__init__(copy.deepcopy(disk))
        self.disk = disk

    def reload(self):
        self.reloads += 1
        self._data = copy.deepcopy(self.disk)


class _Chat:
    def __init__(self, storage):
        self.storage = storage
        self.current_session = None


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


BASE = {
    "enabled": True,
    "listen_port": 6700,
    "token": "tok-main",
    "persona": "银狼",
    "self_uin": "3901285918",
    "owner_uin": "172379699",
    "mode": "L2",
}

MULTI = {
    "qq_bridge": BASE,
    "qq_bridges": [
        {"bridge_id": "silver_wolf", "persona": "银狼", "enabled": True},
        {"bridge_id": "dafeiyu", "persona": "大肥鱼", "listen_port": 6701,
         "token": "tok-fish", "self_uin": "111", "mode": "L2",
         # 列表里写着 false：按钮点的是"接上"，应该照接
         "enabled": False},
    ],
}


# ── 1. 请求表 ───────────────────────────────────────────────────


def test_bridge_requests_table_exists(storage):
    """迁移到 v7 且表里有这次要用的列。"""
    with storage._get_connection() as conn:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(bridge_requests)").fetchall()}
    assert {"id", "ts", "persona", "action", "status", "result"} <= cols


def test_submit_dedupes_a_double_click(storage):
    """连点两下只排一条 —— 否则第二下会去起一个已经在起的桥。"""
    ctl = BC.BridgeControl(storage)
    first = ctl.submit("大肥鱼", BC.ACTION_ENABLE)
    second = ctl.submit("大肥鱼", BC.ACTION_ENABLE)
    assert first == second
    assert ctl.count_pending() == 1


def test_claim_is_exclusive(storage):
    """两条请求，两次 claim 拿到不同的行（认领之后别人拿不到）。"""
    ctl = BC.BridgeControl(storage)
    ctl.submit("大肥鱼", BC.ACTION_ENABLE)
    ctl.submit("流萤", BC.ACTION_ENABLE)
    one = ctl.claim_next()
    two = ctl.claim_next()
    assert one and two and one["id"] != two["id"]
    assert ctl.claim_next() is None


def test_mark_done_and_latest(storage):
    """回执写回库里 —— 界面靠 latest() 显示"正在接上 / 失败原因"。"""
    ctl = BC.BridgeControl(storage)
    rid = ctl.submit("大肥鱼", BC.ACTION_ENABLE)
    assert ctl.latest("大肥鱼")["status"] == "pending"
    ctl.mark_done(rid, "大肥鱼 已接上（端口 6701）")
    got = ctl.latest("大肥鱼")
    assert got["status"] == "done"
    assert "6701" in got["result"]


def test_mark_failed_keeps_the_reason(storage):
    ctl = BC.BridgeControl(storage)
    rid = ctl.submit("大肥鱼", BC.ACTION_ENABLE)
    ctl.mark_failed(rid, "配置不合法: token 不能为空")
    got = ctl.latest("大肥鱼")
    assert got["status"] == "failed"
    assert "token" in got["result"]


# ── 2. 严格取配置：绝不借号 ─────────────────────────────────────


def test_strict_settings_finds_the_right_account():
    st, why = strict_settings_for(_Config(MULTI), "大肥鱼")
    assert st is not None, why
    assert st.persona == "大肥鱼"
    assert st.listen_port == 6701
    assert st.token == "tok-fish"
    # owner_uin 从 qq_bridge 继承 —— 主人是谁跟哪个号无关
    assert st.owner_uin == "172379699"


def test_strict_settings_forces_enabled():
    """配置里写着 enabled: false，点"接上"也要接上。"""
    st, _why = strict_settings_for(_Config(MULTI), "大肥鱼")
    assert st is not None and st.enabled is True


def test_strict_settings_never_falls_back_to_main():
    """没配号的角色必须报错，不能拿主桥顶上（那是冒名）。"""
    st, why = strict_settings_for(_Config(MULTI), "流萤")
    assert st is None
    assert "没配" in why or "QQ 号" in why


# ── 3. 运行期起停桥 ─────────────────────────────────────────────


class _FakeBridge:
    """最小桥替身：只记 start/stop 被叫过。"""

    def __init__(self, persona="大肥鱼", port=6701):
        self.settings = QqBridgeSettings(
            persona=persona, listen_port=port, token="t", owner_uin="1")
        self.started = 0
        self.stopped = 0
        self.is_running = False
        self.owner_state = None
        self.responder = None

    async def start(self):
        self.started += 1
        self.is_running = True

    async def stop(self):
        self.stopped += 1
        self.is_running = False


class _Runtime(CH.CoreRuntime):
    """绕过 __init__ 的 runtime：只测 bridge_control 那几个方法。"""

    def __init__(self, stack):
        self.stack = stack


def _stack(bridges, chat):
    st = CH.CoreStack(config_manager=_Config(MULTI), chat_manager=chat)
    st.bridges = list(bridges)
    return st


def test_enable_appends_and_wires(storage, monkeypatch):
    """接上一个号：四张并行列表同步增长（长度不一致 = tick 里下标错位）。"""
    chat = _Chat(storage)
    main = _FakeBridge("银狼", 6700)
    stack = _stack([main], chat)
    rt = _Runtime(stack)

    def _fake_build(settings, chat_manager):
        br = _FakeBridge(settings.persona, settings.listen_port)
        return br

    monkeypatch.setattr("src.services.qq_bridge._build_one_bridge", _fake_build)
    monkeypatch.setattr(CH, "_build_profile_sync", lambda *a, **k: None)
    msg = asyncio.run(rt.enable_bridge("大肥鱼"))
    assert "6701" in msg
    assert [CH._persona_of(b) for b in stack.bridges] == ["银狼", "大肥鱼"]
    assert len(stack.senders) == len(stack.sticker_syncs) == \
        len(stack.profile_syncs) == 1, "新桥的 sender/sticker/profile 必须等长补上"


def test_enable_refuses_a_port_clash(storage):
    """端口撞车要说清是谁占的 —— 日志里只有一行 address in use，看不出。"""
    chat = _Chat(storage)
    main = _FakeBridge("银狼", 6701)   # 故意和 MULTI 里大肥鱼的 6701 撞
    stack = _stack([main], chat)
    rt = _Runtime(stack)
    with pytest.raises(RuntimeError) as err:
        asyncio.run(rt.enable_bridge("大肥鱼"))
    assert "6701" in str(err.value)


def test_enable_reuses_a_running_bridge(storage):
    """已经在听的号不重建（重建会掉线一次，NapCat 那边看得到）。"""
    chat = _Chat(storage)
    fish = _FakeBridge("大肥鱼", 6701)
    fish.is_running = True
    stack = _stack([_FakeBridge("银狼", 6700), fish], chat)
    rt = _Runtime(stack)
    msg = asyncio.run(rt.enable_bridge("大肥鱼"))
    assert "等待 NapCat 接入" in msg
    fish.connections = 1
    assert "QQ 已连接" in asyncio.run(rt.enable_bridge("大肥鱼"))
    assert fish.started == 0


def test_disable_stops_and_unwires(storage):
    chat = _Chat(storage)
    fish = _FakeBridge("大肥鱼", 6701)
    stack = _stack([_FakeBridge("银狼", 6700), fish], chat)
    rt = _Runtime(stack)
    msg = asyncio.run(rt.disable_bridge("大肥鱼"))
    assert "断开" in msg
    assert fish.stopped == 1
    assert [CH._persona_of(b) for b in stack.bridges] == ["银狼"]


def test_disable_refuses_the_main_bridge(storage):
    """主号不给断 —— `stack.bridge/sender/settings` 都指着它。"""
    chat = _Chat(storage)
    stack = _stack([_FakeBridge("银狼", 6700)], chat)
    rt = _Runtime(stack)
    with pytest.raises(RuntimeError) as err:
        asyncio.run(rt.disable_bridge("银狼"))
    assert "主号" in str(err.value)


def test_tick_executes_and_writes_back(storage, monkeypatch):
    """一拍：取请求 → 起桥 → 回执进库（界面下次刷新就变"已连"）。"""
    chat = _Chat(storage)
    stack = _stack([_FakeBridge("银狼", 6700)], chat)
    rt = _Runtime(stack)
    BC.BridgeControl(storage).submit("大肥鱼", BC.ACTION_ENABLE)

    def _fake_build(settings, chat_manager):
        return _FakeBridge(settings.persona, settings.listen_port)

    monkeypatch.setattr("src.services.qq_bridge._build_one_bridge", _fake_build)
    monkeypatch.setattr(CH, "_build_profile_sync", lambda *a, **k: None)
    asyncio.run(rt.bridge_control_tick())
    got = BC.BridgeControl(storage).latest("大肥鱼")
    assert got["status"] == "done"
    assert "6701" in got["result"]


def test_tick_records_failures_as_failed(storage):
    """起不来要留原因，不能静默吞掉（按钮会一直转圈）。"""
    chat = _Chat(storage)
    stack = _stack([_FakeBridge("银狼", 6701)], chat)  # 撞端口 → 必然失败
    rt = _Runtime(stack)
    BC.BridgeControl(storage).submit("大肥鱼", BC.ACTION_ENABLE)
    asyncio.run(rt.bridge_control_tick())
    got = BC.BridgeControl(storage).latest("大肥鱼")
    assert got["status"] == "failed"
    assert "6701" in got["result"]


def test_tick_rereads_the_config_the_gui_just_wrote(storage, monkeypatch):
    """界面填的号在磁盘上，core 手里是启动时的快照 —— 一拍必须先重读。

    不重读的实际表现（2026-11-04）：界面显示三项都填好了，core 连报三次
    「qq_bridge.token 必填」，6701 从头到尾没监听起来。
    """
    stale = copy.deepcopy(MULTI)
    for row in stale["qq_bridges"]:
        if row.get("persona") == "大肥鱼":
            row["token"] = ""
            row["self_uin"] = ""
    disk = _DiskConfig(stale)

    chat = _Chat(storage)
    stack = CH.CoreStack(config_manager=disk, chat_manager=chat)
    stack.bridges = [_FakeBridge("银狼", 6700)]
    rt = _Runtime(stack)

    # 界面那边把号补全了（只落到"磁盘"，core 手里的快照还是空的）
    for row in disk.disk["qq_bridges"]:
        if row.get("persona") == "大肥鱼":
            row["token"] = "tok-fish"
            row["self_uin"] = "3976910655"
    BC.BridgeControl(storage).submit("大肥鱼", BC.ACTION_ENABLE)

    monkeypatch.setattr(
        "src.services.qq_bridge._build_one_bridge",
        lambda settings, chat_manager: _FakeBridge(settings.persona,
                                                   settings.listen_port))
    monkeypatch.setattr(CH, "_build_profile_sync", lambda *a, **k: None)

    asyncio.run(rt.bridge_control_tick())

    assert disk.reloads >= 1, "取请求之前必须重读配置"
    got = BC.BridgeControl(storage).latest("大肥鱼")
    assert got["status"] == "done", got["result"]
    assert "6701" in got["result"]


def test_tick_does_not_touch_the_disk_when_idle(storage):
    """没有请求的空拍不重读 —— 5 秒一次的 tick 不该白读文件。"""
    chat = _Chat(storage)
    disk = _DiskConfig(MULTI)
    stack = CH.CoreStack(config_manager=disk, chat_manager=chat)
    stack.bridges = [_FakeBridge("银狼", 6700)]
    rt = _Runtime(stack)
    asyncio.run(rt.bridge_control_tick())
    assert disk.reloads == 0

