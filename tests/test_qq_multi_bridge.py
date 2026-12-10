"""QQ 多开门禁 —— 一个号一个桥，几个号都行（2026-11-03）。

背景：主人要给大肥鱼单独一个 QQ 号，而且明说了「万一以后还有很多角色
的创建需要」。所以这里钉的不是"两个号的 if"，是"N 个号"。

两个语义必须同时成立，缺一个就是回归：

1. **单桥逐字节不变**。没有 `qq_bridges` 的配置，行为和 11-02 之前完全
   一样 —— 包括配置写错时 `build_bridge()` 抛 `ValueError`（G-31b/c）。
2. **多桥互不连坐**。一个号端口写错、token 漏了、id 撞了，只跳过那一个，
   别的号照常起。两个号都没了比两个号里少一个糟得多。

另有一条不太显眼但很要命的：**状态文件是按 persona 命名的**
（`data/memories/{persona}_bridge_state.json`）。多开时 persona 不同 ⇒
状态天然隔离；要是哪天有人把两个桥配成同一个 persona，它们的连接数、
收包健康会互相覆盖 —— 这条在 `test_state_files_do_not_collide` 里钉着。
"""

from __future__ import annotations

import pytest

from src.services.core_host import CoreStack
from src.services.qq_bridge import (
    QqBridgeSettings,
    bridge_settings_list,
    build_bridge,
    build_bridges,
)
from src.services.storage_service import StorageService


# ── 夹具 ────────────────────────────────────────────────────────


class _Config:
    """最小配置替身：只要 `get(key, default)`。"""

    def __init__(self, data):
        self._data = data

    def get(self, key, default=None):
        got = self._data.get(key, default)
        return default if got is None else got


class _Chat:
    def __init__(self, storage):
        self.storage = storage


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def chat(storage):
    return _Chat(storage)


BASE = {
    "enabled": True,
    "listen_port": 6700,
    "token": "tok-main",
    "persona": "银狼",
    "self_uin": "3901285918",
    "owner_uin": "172379699",
    "mode": "L2",
}


def _cfg(**over):
    data = {"qq_bridge": dict(BASE)}
    data.update(over)
    return _Config(data)


# ── 配置解析 ────────────────────────────────────────────────────


def test_single_bridge_is_unchanged_when_no_list_present():
    """没有 qq_bridges ⇒ 老路。一条，id 空，不抛不吞。"""
    got = bridge_settings_list(_cfg())
    assert len(got) == 1
    assert got[0].persona == "银狼"
    assert got[0].bridge_id == ""
    assert got[0].listen_port == 6700


def test_multi_bridge_inherits_shared_fields_from_qq_bridge():
    """每桥只写自己的差异；owner_uin / token 这类共用的从 qq_bridge 继承。

    主人只有一个号，让他把 owner_uin 写两遍，第二遍就一定会写错。
    """
    got = bridge_settings_list(_cfg(qq_bridges=[
        {"bridge_id": "silver_wolf", "listen_port": 6700},
        {"bridge_id": "dafeiyu", "listen_port": 6701,
         "token": "tok-fish", "persona": "大肥鱼", "self_uin": "111222"},
    ]))
    assert [b.bridge_id for b in got] == ["silver_wolf", "dafeiyu"]
    assert [b.persona for b in got] == ["银狼", "大肥鱼"]
    assert all(b.owner_uin == "172379699" for b in got)
    assert got[1].token == "tok-fish"
    assert got[1].listen_port == 6701


def test_one_broken_bridge_does_not_kill_the_others():
    """缺 token / 端口撞 / id 重复 —— 三种都只跳过自己那一条。"""
    got = bridge_settings_list(_cfg(qq_bridges=[
        {"bridge_id": "ok", "listen_port": 6700},
        {"bridge_id": "no_token", "listen_port": 6702, "token": ""},
        {"bridge_id": "port_clash", "listen_port": 6700},
        {"bridge_id": "ok", "listen_port": 6703},   # id 重复
    ]))
    assert [b.bridge_id for b in got] == ["ok"]


def test_disabled_bridge_in_list_is_skipped():
    got = bridge_settings_list(_cfg(qq_bridges=[
        {"bridge_id": "on", "listen_port": 6700},
        {"bridge_id": "off", "listen_port": 6701, "enabled": False},
    ]))
    assert [b.bridge_id for b in got] == ["on"]


def test_bridge_id_defaults_to_persona_when_omitted():
    """id 是可选的 —— 不写就用 persona 当标识，日志里至少认得出是谁。"""
    got = bridge_settings_list(_cfg(qq_bridges=[
        {"listen_port": 6700, "persona": "银狼"},
    ]))
    assert got[0].bridge_id == "银狼"


# ── 造桥 ────────────────────────────────────────────────────────


def test_build_bridges_makes_one_per_enabled_entry(chat):
    """真造桥（listen_port=0 不占端口，也不 start）。

    钉的是「配置里几条启用、就几个桥」，以及每个桥的 persona 各自对。
    """
    bridges = build_bridges(_cfg(qq_bridges=[
        {"bridge_id": "a", "listen_port": 0, "persona": "银狼"},
        {"bridge_id": "b", "listen_port": 0, "persona": "大肥鱼",
         "token": "tok-b", "self_uin": "111222"},
    ]), chat)
    assert len(bridges) == 2
    assert [b.settings.persona for b in bridges] == ["银狼", "大肥鱼"]
    for b in bridges:
        assert b.settings.bridge_id in ("a", "b")


def test_build_bridges_returns_empty_when_all_off(chat):
    assert build_bridges(_cfg(qq_bridge={**BASE, "enabled": False}), chat) == []


@pytest.mark.parametrize("message_type", ["private", "group"])
def test_second_bridge_cannot_consume_the_first_bridges_message(chat, monkeypatch, message_type):
    bridges = build_bridges(_cfg(qq_bridges=[
        {"persona": "银狼", "listen_port": 6700},
        {"persona": "大肥鱼", "listen_port": 6701, "self_uin": "100001", "token": "fish-token"},
    ]), chat)
    wolf, fish = bridges
    received = []
    for bridge in bridges:
        monkeypatch.setattr(bridge, "_save_state", lambda: None)
        monkeypatch.setattr(bridge.responder, "submit", lambda payload, contact, br=bridge:
                            received.append((br.settings.persona, payload["persona_id"], contact)))
    raw = {"post_type": "message", "message_type": message_type, "user_id": int(BASE["owner_uin"]),
           "message_id": 7, "message": "给大肥鱼的消息", "group_id": 100000}
    event = fish.handle_event(raw)
    assert event["accepted"]

    assert wolf.drain_once()["consumed"] == 0
    assert fish.drain_once()["consumed"] == 1
    assert received == [("大肥鱼", "大肥鱼", event["contact_id"])]


def test_build_bridge_keeps_strict_single_semantics(chat):
    """单桥壳子**不宽容**：配错了就该起不来。

    G-31b/c 钉的就是这个 —— 静默起一个空转的桥比不启动坑多了。
    """
    with pytest.raises(ValueError):
        build_bridge(_cfg(qq_bridge={**BASE, "token": ""}), chat)
    with pytest.raises(ValueError):
        build_bridge(_cfg(qq_bridge={**BASE, "mode": "L9"}), chat)


def test_build_bridge_ignores_the_multi_list(chat):
    """单桥壳子只认老的那块 —— 免得两条路各说各的。"""
    only_multi = _Config({"qq_bridges": [
        {"bridge_id": "a", "enabled": True, "listen_port": 0,
         "token": "t", "persona": "大肥鱼", "owner_uin": "1", "mode": "L2"},
    ]})
    # qq_bridge 缺省 ⇒ enabled=False ⇒ None，而不是"从 list 里猜一个"
    assert build_bridge(only_multi, chat) is None


# ── 装配面 ──────────────────────────────────────────────────────


def test_core_stack_has_per_bridge_slots():
    """CoreStack 必须能装下"全部桥"，而主桥语义保持不变。"""
    stack = CoreStack()
    assert stack.bridges == [] and stack.senders == []
    assert stack.sticker_syncs == [] and stack.profile_syncs == []
    assert stack.bridge is None and stack.sender is None


def test_state_files_do_not_collide(tmp_path, monkeypatch):
    """两个桥的状态文件按 persona 分 —— 共用一份会互相覆盖连接数。"""
    monkeypatch.setattr(
        "src.services.qq_bridge.data_root", lambda: tmp_path, raising=False)
    a = QqBridgeSettings(enabled=True, token="t", persona="银狼",
                         owner_uin="1", listen_port=0)
    b = QqBridgeSettings(enabled=True, token="t", persona="大肥鱼",
                         owner_uin="1", listen_port=0)
    from src.services.qq_bridge import QqBridge

    class _Gate:
        def __init__(self):
            pass

    ba = QqBridge(a, _Gate(), on_incoming=None)
    bb = QqBridge(b, _Gate(), on_incoming=None)
    assert ba._state_path != bb._state_path
    assert "银狼" in ba._state_path and "大肥鱼" in bb._state_path


# ── 按号选路（2026-11-03 补齐的三处欠账）────────────────────────
#
# 桥建起来只是"端口能听"。真正的多开还要三件事各认各的号：
#   ① 权限判断（L1 名单 / L2 好友自动放行）走**当前角色**那条配置；
#   ② 工具推送形象（换头像/改签名）推到自己那个号上；
#   ③ 发送器只发自己产生的那条 outbox。


def test_raw_settings_for_persona_picks_that_bridge():
    """L1/L2 放权跟着"现在说话的这个角色"走，不是跟着主桥走。"""
    from src.services.qq_bridge import raw_settings_for_persona

    cfg = _cfg(qq_bridges=[
        {"bridge_id": "silver_wolf"},
        {"bridge_id": "dafeiyu", "persona": "大肥鱼", "mode": "L1",
         "l1_allow": "111,222"},
    ])
    got = raw_settings_for_persona(cfg, "大肥鱼")
    assert got["mode"] == "L1"
    assert got["l1_allow"] == "111,222"
    assert got["owner_uin"] == "172379699"      # 从 qq_bridge 继承下来
    assert raw_settings_for_persona(cfg, "银狼")["mode"] == "L2"


def test_raw_settings_for_persona_falls_back_to_main_not_empty():
    """找不到就回落 `qq_bridge`，**不能**回落空 dict。

    空 dict 读出来的 mode 是 L0 —— 等于悄悄把这个号降成"条条都要人工审"，
    表现是"她突然不回话了"，而日志里一行错都没有。
    """
    from src.services.qq_bridge import raw_settings_for_persona

    cfg = _cfg(qq_bridges=[{"bridge_id": "dafeiyu", "persona": "大肥鱼"}])
    got = raw_settings_for_persona(cfg, "流萤")
    assert got["mode"] == "L2"
    assert got["owner_uin"] == "172379699"


def test_raw_settings_single_bridge_is_the_old_dict():
    from src.services.qq_bridge import raw_settings_for_persona

    got = raw_settings_for_persona(_cfg(), "银狼")
    assert got["listen_port"] == 6700 and got["token"] == "tok-main"


def test_select_bridge_matches_persona_then_falls_back_to_first():
    """挑不到就给她主桥 —— 宁可让她用主号说话，也别整个不吭声。"""
    from types import SimpleNamespace

    from src.services.qq_bridge import select_bridge, select_sync

    class _B:
        def __init__(self, persona, bid):
            self.settings = SimpleNamespace(persona=persona, bridge_id=bid)

    bridges = [_B("银狼", "silver_wolf"), _B("大肥鱼", "dafeiyu")]
    assert select_bridge(bridges, "大肥鱼") is bridges[1]
    assert select_bridge(bridges, "dafeiyu") is bridges[1]
    assert select_bridge(bridges, "流萤") is bridges[0]     # 回落主桥
    assert select_bridge([], "银狼") is None

    syncs = ["s0", "s1"]
    assert select_sync(syncs, bridges, "大肥鱼") == "s1"    # 同下标
    assert select_sync(syncs, bridges, "流萤") == "s0"


def test_claim_next_skips_rows_belonging_to_another_bridge(storage):
    """两个号共用一张 outbox，认领时必须能跳过别人的行。"""
    from src.services.outbox import Outbox

    ob = Outbox(storage)
    id_main = ob.submit("qq:1", "text", {"text": "主桥的话"})
    id_fish = ob.submit("qq:1", "text",
                        {"text": "大肥鱼的话", "_bridge": "dafeiyu"})
    for oid in (id_main, id_fish):
        ob._transition(oid, from_status="pending", to_status="approved")

    got = []
    while True:
        item = ob.claim_next(
            accept=lambda cid, payload: payload.get("_bridge") == "dafeiyu")
        if item is None:
            break
        got.append(item["payload"]["text"])
    assert got == ["大肥鱼的话"]
    # 主桥那行还在，没被吃掉
    assert ob.get(id_main)["status"] == "approved"


def test_sender_accepts_only_its_own_rows():
    """没写 `_bridge` 的老行只归主桥 —— 副桥碰它就会用错号发出去。"""
    from types import SimpleNamespace

    from src.services.qq_sender import QqSender

    st = SimpleNamespace(bridge_id="dafeiyu", persona="大肥鱼",
                         max_out_per_10min=6)
    sub = QqSender(None, None, st, primary=False)
    assert sub._accepts("qq:1", {"_bridge": "大肥鱼"}) is True
    assert sub._accepts("qq:1", {"_bridge": "银狼"}) is False
    assert sub._accepts("qq:1", {}) is False        # 无标记 → 副桥不碰

    main = QqSender(None, None, st, primary=True)
    assert main._accepts("qq:1", {}) is True        # 无标记 → 主桥收
    assert main._accepts("qq:1", {"_bridge": "银狼"}) is False


def test_reply_sink_stamps_which_bridge_spoke(storage):
    """落库那一刻就盖上号的戳，发送器才有东西可认。

    戳用的是 **persona**（一个号一个角色），不是 `bridge_id` ——
    `bridge_id` 是可选的（单桥时为空串），而 sink 手上只有 persona。
    """
    from src.services.contact_registry import ContactRegistry
    from src.services.outbox import Outbox
    from src.services.qq_sender import QqReplySink

    sink = QqReplySink(Outbox(storage), ContactRegistry(storage), "大肥鱼")
    oid = sink.submit_reply("qq:111222", "嗯")
    row = Outbox(storage).get(oid)
    assert (row.get("payload") or {}).get("_bridge") == "大肥鱼"


def test_qq_panel_summary_lists_every_bridge():
    """审核面板要能一眼看出哪个号在跑 —— 单个绿点已经不够用了。"""
    from types import SimpleNamespace

    from src.gui.qq_panel import QqPanelMixin

    class _B:
        def __init__(self, persona, port, running, conns):
            self.settings = SimpleNamespace(persona=persona, listen_port=port)
            self.port = port
            self.is_running = running
            self.connections = conns

    fake = SimpleNamespace(_qq_bridges=[
        _B("银狼", 6700, True, 1),
        _B("大肥鱼", 6701, False, 0),
    ])
    text = QqPanelMixin._qq_bridge_summary(fake)
    assert "银狼@6700" in text and "在线" in text
    assert "大肥鱼@6701" in text and "没起来" in text

    # 单桥不显示这行（老界面不该多出一条没人看得懂的状态）
    one = SimpleNamespace(_qq_bridges=[_B("银狼", 6700, True, 0)])
    assert QqPanelMixin._qq_bridge_summary(one) == ""


# ── 「只能用自己的账号发信息」（2026-11-03） ────────────────────
#
# 主人原话：「不同的人有不同账号，而且只能用自己的账号发信息」。
# 这条比"多开能不能跑"更要紧：号串了不会有异常、不会有日志，只有对面
# 发现"这不是我的号"。所以下面四例钉的都是**归属**，不是功能。


class _Bridge:
    """桥替身：只带发说说 / 主动消息要用的三个面。"""

    def __init__(self, persona, port=6700, conns=1):
        self.settings = QqBridgeSettings(persona=persona,
                                         listen_port=port,
                                         token="t", owner_uin="172379699")
        self.port = port
        self.connections = conns


def test_qzone_publishers_are_one_per_bridge(tmp_path, monkeypatch):
    """两个号 = 两个发说说器，各拿各的桥。"""
    from src.services import qzone_publisher as qp
    from src.services.core_host import _build_qzones

    monkeypatch.setattr(qp, "data_root", lambda: tmp_path)

    silver = _Bridge("银狼", 6700)
    fish = _Bridge("大肥鱼", 6701)
    pubs = _build_qzones(_Config({"qzone": {}}), _Chat(None), [silver, fish])

    assert [p._persona for p in pubs] == ["银狼", "大肥鱼"]
    assert [p._bridge for p in pubs] == [silver, fish]


def test_proactive_qq_uses_its_own_settings_persona():
    """主动消息的身份跟号走，不跟桌面当前会话走。

    桌面正跟普瑞塞斯聊天、银狼这条主动消息到点 —— 原来会顶着普瑞塞斯的
    身份、经银狼的号发给主人。
    """
    from src.services.proactive_qq import ProactiveQq

    class _S:
        persona = "大肥鱼"
        owner_uin = "172379699"

    class _Sess:
        persona_id = "普瑞赛斯"

    class _C:
        current_session = _Sess()

    assert ProactiveQq(_S(), _C())._my_persona() == "大肥鱼"

    # 没写 persona 的旧配置退回当前会话（老行为，不能炸）
    class _S2:
        owner_uin = "1"

    assert ProactiveQq(_S2(), _C())._my_persona() == "普瑞赛斯"


def test_proactive_tick_walks_every_bridge():
    """一拍要问遍每个号 —— 漏一个那个号就永远不开口。"""
    import asyncio

    from src.services.core_host import CoreRuntime

    fired = []

    class _Pro:
        def __init__(self, who):
            self._who = who

        def due(self):
            return True

        async def fire(self):
            fired.append(self._who)
            return "ok"

    stack = CoreStack()
    stack.proactive_qqs = [_Pro("银狼"), _Pro("大肥鱼")]
    stack.proactive_qq = stack.proactive_qqs[0]

    asyncio.run(CoreRuntime(stack).proactive_tick())
    assert fired == ["银狼", "大肥鱼"]


def test_qzone_request_tick_never_borrows_another_account(storage, tmp_path,
                                                         monkeypatch):
    """她的号没连上时，请求攒着；绝不借主桥代发。"""
    import asyncio

    from src.services import qzone_publisher as qp
    from src.services.core_host import CoreRuntime
    from src.services.qzone_requests import QzoneRequests

    monkeypatch.setattr(qp, "data_root", lambda: tmp_path)

    silver = _Bridge("银狼", 6700, conns=1)
    fish = _Bridge("大肥鱼", 6701, conns=0)      # 她的号没连上

    chat = _Chat(storage)
    stack = CoreStack()
    stack.chat_manager = chat
    stack.bridge = silver
    stack.bridges = [silver, fish]
    stack.config_manager = _Config({"qzone": {}})

    reqs = QzoneRequests(storage)
    reqs.submit("大肥鱼", "被老大叫去测表情包测了半天")

    asyncio.run(CoreRuntime(stack).qzone_request_tick())

    # 既没发出去，也没被银狼的号发掉 —— 留在 pending 等她的号
    assert reqs.count_pending("大肥鱼") == 1
