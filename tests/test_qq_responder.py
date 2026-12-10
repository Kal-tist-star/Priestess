"""B2.2 前置：QQ 入站 → 回复生成 → 进 outbox 待审 的闭环门禁（G-33…G-36）。

## 这个文件在防什么

B2.0 落地时 `build_bridge` 的 `_on_incoming` 只调了
`chat_manager.add_user_message(text, contact_id=...)`，而那个方法写的是
`self.current_session` —— **桌面端此刻正打开的那条会话**。后果有两个：

1. 朋友在 QQ 上说一句话，会直接插进用户和她的聊天记录里；
2. `get_ai_response()` 只认 `current_session`，所以"别人的私聊"根本走不到
   生成那一步，B2.1 辛苦做出来的 outbox / 审核面板 / 发送链路没有输入端。

所以这一批的门禁不验"代码写了没有"，只验**行为**：入站时桌面端那条会话
必须一个字节都不变，而回复必须出现在 outbox 里等审。

## 为什么用假 ChatManager

真 `ChatManager` 要 API key、要 QApplication、一次生成要几秒。这里要验的是
**调用形状**（切到哪个会话、落哪条消息、结果去哪），不是 LLM 输出质量。
`_FakeChatManager` 只实现 `switch_persona` / `add_user_message` /
`get_ai_response` 三个方法，并且**故意让 `add_user_message` 像真的一样
写进 `self.current_session.messages`** —— 换句话说，谁把 `contact_id` 传错
（或者压根没切会话），`current_session` 就会串，G-33 当场变红。
"""

from __future__ import annotations

import asyncio

import pytest

from src.services.contact_registry import ContactRegistry
from src.services.outbox import Outbox
from src.services.qq_responder import QqResponder
from src.services.qq_bridge import QqBridgeSettings
from src.services.storage_service import StorageService


# ── 替身 ────────────────────────────────────────────────────


class _Msg:
    def __init__(self, role, content, metadata=None):
        self.role = role
        self.content = content
        self.metadata = metadata or {}


class _Session:
    def __init__(self, session_id):
        self.id = session_id
        self.messages = []
        self.metadata = {}


class _RecordingSink:
    """记录 `submit_reply` 调用的替身（主人 QQ 回执用）。"""

    def __init__(self):
        self.calls = []

    def submit_reply(self, contact_id, text, **kwargs):
        self.calls.append((contact_id, text))
        return len(self.calls)


class _FakeChatManager:
    """只实现 responder 用到的三个方法，但语义照真的抄。

    `switch_persona` 按 contact_id 分槽（与真实现一致：不同 contact_id 落到
    不同 session），`add_user_message` 写 `self.current_session`，`get_ai_response`
    生成一条回复并**顺手模拟 `_route_reply_outbound`** —— 真实现里它会把结果
    投进 outbox，这里必须仿真，否则"回复进没进 outbox"这条根本测不出来。
    """

    def __init__(self, storage, reply="行，知道了"):
        self.storage = storage
        self.reply = reply
        self.current_session = _Session("owner-session")  # 桌面端正看着的那条
        self._sessions = {"__owner__": self.current_session}
        self.switched_to = []
        self.silence = False
        self._outbox = Outbox(storage)
        self._registry = ContactRegistry(storage)
        # 连发合并的判据：她到底生成了几次、每次看到的是不是合并后的文本
        self.calls = 0
        self.received = []
        # 主人 QQ 回执（`get_qq_reply_sink`）的替身
        self._echo_sink = _RecordingSink()

    def set_current_contact(self, contact_id=None, speaker=None):
        self.current_contact = (contact_id, dict(speaker or {}))

    def switch_persona(self, persona_name, contact_id=None):
        self.switched_to.append((persona_name, contact_id))
        key = contact_id or "__owner__"
        if key not in self._sessions:
            sess = _Session(f"sess-{key}")
            sess.metadata = {"contact_id": contact_id} if contact_id else {}
            self._sessions[key] = sess
        self.current_session = self._sessions[key]
        return self.current_session

    def add_user_message(self, content, contact_id=None, trust_tier=None, **extra):
        self.received.append(content)
        meta = {"is_game_mode": False}
        if contact_id:
            meta["contact_id"] = contact_id
        if trust_tier is not None:
            meta["trust_tier"] = trust_tier
        # 2026-10-27：群发言人身份（sender_id/name/group/is_group/at_self）
        for key, value in extra.items():
            if value:
                meta[key] = value
        self.current_session.messages.append(_Msg("user", content, meta))

    async def get_ai_response(self):
        # 真实现在这里调 LLM；替身直接产出，并仿真出站路由
        from src.services.qq_sender import QqReplySink

        self.calls += 1
        if self.silence:
            # 真实现里沉默决策命中时仍会产出一条"内部"消息，只是带
            # metadata["silence"]=True，由调用方决定不发。这里照抄该形状，
            # 否则测的只是"返回 None"，测不到那道闸门本身。
            msg = _Msg("assistant", "嗯", {"silence": True})
            self.current_session.messages.append(msg)
            return msg
        msg = _Msg("assistant", self.reply, {"is_game_mode": False})
        self.current_session.messages.append(msg)
        scope = (self.current_session.metadata or {}).get("contact_id")
        if scope and str(scope).startswith("qq:"):
            QqReplySink(self._outbox, self._registry, "银狼").submit_reply(
                scope, self.reply
            )
        return msg

    def get_qq_reply_sink(self, persona=None):
        return self._echo_sink


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def settings():
    return QqBridgeSettings(
        enabled=True, token="t0ken", persona="银狼",
        self_uin="10000", owner_uin="99999", mode="L0",
    )


def _payload(text="在吗", is_group=False, trust_tier=2, at_self=False):
    return {
        "persona_id": "银狼",
        "text": text,
        "images": [],
        "sender_id": "qq:20001",
        "trust_tier": trust_tier,
        "is_group": is_group,
        "group_id": "qq:group:7" if is_group else "",
        "at_self": at_self,
        "message_id": 1,
    }


def _run(coro):
    return asyncio.run(coro)


# ── G-33 桌面端会话零污染 ────────────────────────────────────


def test_g33_incoming_does_not_touch_desktop_session(storage):
    """陌生人说一句话，桌面端正在看的会话必须一个字都不变。

    变异方式：把 `responder.handle` 里的 `cm.switch_persona(...)` 删掉
    ⇒ `add_user_message` 落进 `current_session`（= 桌面那条）⇒ 本用例红。
    """
    cm = _FakeChatManager(storage)
    desktop = cm.current_session
    before = len(desktop.messages)

    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)
    _run(resp.handle(_payload(), "qq:20001"))

    assert len(desktop.messages) == before, "桌面端会话被 QQ 消息污染"
    assert cm.current_session is not desktop, "responder 没有切到独立会话"
    # 而且切到的确实是对应的那个联系人
    assert cm.switched_to == [("银狼", "qq:20001")]


def test_g33b_each_contact_gets_its_own_session(storage):
    """A 和 B 不能共用一个会话（串记忆的根源）。

    变异方式：`switch_persona(persona, contact_id=None)`（丢掉 contact_id）
    ⇒ 两个人都落进 `__owner__` 槽 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)

    _run(resp.handle(_payload("我是 A"), "qq:20001"))
    sess_a = cm.current_session
    _run(resp.handle(_payload("我是 B"), "qq:20002"))
    sess_b = cm.current_session

    assert sess_a is not sess_b
    assert [m.content for m in sess_a.messages] == ["我是 A", "行，知道了"]
    assert [m.content for m in sess_b.messages] == ["我是 B", "行，知道了"]


# ── G-34 回复进 outbox 且是待审 ──────────────────────────────


def test_g34_reply_waits_for_approval_in_outbox(storage):
    """回复只进 outbox 的 pending，不许自己变成 approved/sent。

    变异方式：让 responder 直接 `outbox.approve(...)` ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="我看行")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)
    _run(resp.handle(_payload(), "qq:20001"))

    rows = Outbox(storage).list(limit=10)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "pending", "L0 下回复不许自己过审"
    assert row["contact_id"] == "qq:20001"
    assert "我看行" in row["payload"]["text"]
    assert resp.stats["replied"] == 1


def test_g34b_silence_produces_no_outbox_row(storage):
    """沉默决策命中时，outbox 不许有行（发了就是"她不该说话时说话"）。

    变异方式：`handle` 里删掉 `meta.get("silence")` 判断并返回空串
    ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage)
    cm.silence = True
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)
    out = _run(resp.handle(_payload(), "qq:20001"))

    assert out is None
    assert Outbox(storage).list(limit=10) == []
    assert resp.stats["empty"] == 1


# ── 群聊（B3 前置：自由发言）──────────────────────────────────
#
# 口径由用户定：**群聊直接自由发，不问**。所以这里不再是"群消息绝不出声"
# 一条铁律，而是拆成三件事各自上闸：
#   1. 开关关着 → 一个字都不说（B2 的旧行为逐字节不变）；
#   2. 开关开着 → 说，并且回复照旧投进 outbox；
#   3. 被 @ → 不受冷却限制（人点名叫她，不该被"刚说过话"堵住）。


def test_group_message_silent_when_autonomy_off(storage):
    """`group_autonomy` 默认关：群消息仍只入库、不出声。

    变异方式：把 `_group_allowed` 的第一道判断（`group_autonomy` 为假就
    False）删掉 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)
    out = _run(resp.handle(_payload("群里说话", is_group=True), "qq:group:7"))

    assert out is None
    assert Outbox(storage).list(limit=10) == []
    assert resp.stats["skipped"] == 1
    assert cm.switched_to == [], "群消息连会话都不该切"


def test_group_message_answered_when_autonomy_on(storage):
    """开关打开后群消息照常生成回复（并进 outbox 等发）。

    变异方式：删掉 `handle` 里群聊那段（回退成无条件 `return None`）⇒ 红。
    """
    cm = _FakeChatManager(storage, reply="这句我接了")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0,
    ), chat_manager=cm)
    out = _run(resp.handle(_payload("群里说话", is_group=True), "qq:group:7"))

    assert out == "这句我接了"
    assert resp.stats["group_spoke"] == 1
    assert resp.stats["skipped"] == 0
    assert cm.switched_to == [("银狼", "qq:group:7")], "群聊要用群自己的会话槽"
    rows = Outbox(storage).list(limit=10)
    assert len(rows) == 1 and rows[0]["contact_id"] == "qq:group:7"


def test_group_cooldown_blocks_second_speak(storage):
    """同一个群 `group_min_interval_s` 内只开口一次 —— 否则十条消息她开十次口。

    变异方式：把 `_group_allowed` 里冷却判断整段删掉（恒 True）⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=600,
    ), chat_manager=cm)

    first = _run(resp.handle(_payload("第一句", is_group=True), "qq:group:7"))
    second = _run(resp.handle(_payload("第二句", is_group=True), "qq:group:7"))

    assert first == "嗯"
    assert second is None, "冷却期内不该再开口"
    assert resp.stats["group_spoke"] == 1
    assert resp.stats["group_cooled"] == 1
    # 别的群不受这个群的影响
    other = _run(resp.handle(_payload("别的群", is_group=True), "qq:group:8"))
    assert other == "嗯"


def test_group_at_self_ignores_cooldown(storage):
    """被 @ 了就看不出冷却 —— 点名叫她还不应声是坏了，不是有性格。

    变异方式：把 `_group_allowed` 里 `if payload.get("at_self"): return True`
    删掉 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="在")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=600,
    ), chat_manager=cm)

    _run(resp.handle(_payload("闲聊", is_group=True), "qq:group:7"))
    called = _run(resp.handle(
        _payload("叫你一下", is_group=True, at_self=True), "qq:group:7"))

    assert called == "在"
    assert resp.stats["group_spoke"] == 2
    assert resp.stats["group_cooled"] == 0


def test_group_autonomy_does_not_leak_into_private(storage):
    """群开关打开不该让私聊也变自动 —— 两个场子两套开关。

    这里的判据在生成侧：私聊回复的 `approved_by` 仍为空（pending），
    因为 `QqResponder` 从来不 approve，放行在 sink 里按联系人类型分流。
    """
    cm = _FakeChatManager(storage, reply="私聊回一句")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0,
    ), chat_manager=cm)
    _run(resp.handle(_payload("私聊"), "qq:20001"))

    rows = Outbox(storage).list(limit=10)
    assert len(rows) == 1
    assert rows[0]["status"] == "pending", "群开关顺手把私聊也放行了"
    assert resp.stats["group_spoke"] == 0


# ── 连发合并（2026-10-23 用户定：同一个人连发多条算一次）────────


def test_group_zero_interval_speaks_back_to_back(storage):
    """冷却**默认**就是 0（「取消冷却限制」）：连说两次就回两次。

    不传 `group_min_interval_s`，测的就是 dataclass 默认值本身 —— 谁把它
    改回 120，这条会红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0,
    ), chat_manager=cm)

    assert _run(resp.handle(_payload("第一句", is_group=True), "qq:group:7")) == "嗯"
    assert _run(resp.handle(_payload("第二句", is_group=True), "qq:group:7")) == "嗯"
    assert resp.stats["group_spoke"] == 2
    assert resp.stats["group_cooled"] == 0


def test_merge_same_sender_burst_generates_once(storage):
    """同一个人窗口内连发两句 → 只生成一次，且两句一起给她看。

    变异方式：把 `submit` 改回每条直接 `create_task(handle)` ⇒ 本用例红
    （`cm.calls` 变成 2，她看到的是两条独立的"我先说一句"）。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        merge_window_s=0.15,
    ), chat_manager=cm)

    async def go():
        resp.submit(_payload("我先说一句"), "qq:20001")
        resp.submit(_payload("再说一句"), "qq:20001")
        await asyncio.sleep(0.45)

    _run(go())
    assert cm.calls == 1, "同人连发被生成了两次"
    assert cm.received == ["我先说一句\n再说一句"]


def test_merge_keeps_different_senders_separate(storage):
    """群里 A、B 各说一句不能合成一句 —— 合并键里必须带 sender_id。

    变异方式：把 `_enqueue` 的 key 改成只用 `contact_id` ⇒ 本用例红
    （群里两个人被合并成一次，她只回一次，而且回成"你们俩在说啥"）。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, merge_window_s=0.15,
    ), chat_manager=cm)
    a = _payload("A 说", is_group=True)
    b = _payload("B 说", is_group=True)
    b["sender_id"] = "qq:30001"

    async def go():
        resp.submit(a, "qq:group:7")
        resp.submit(b, "qq:group:7")
        await asyncio.sleep(0.45)

    _run(go())
    assert cm.calls == 2
    assert sorted(cm.received) == ["A 说", "B 说"]


def test_merge_window_restarts_on_every_message(storage):
    """窗口内再来一条要重置计时：从**最后一条**算满窗口才生成。

    变异方式：只保留第一个计时器（`if buf["timer"] is None: call_later`），
    或者不 cancel 旧计时器 ⇒ 本用例红 —— 第一条的窗口一到就生成，
    第二条只顾得上等 0.13 秒。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        merge_window_s=0.2,
    ), chat_manager=cm)

    async def go():
        resp.submit(_payload("一"), "qq:20001")
        await asyncio.sleep(0.12)
        resp.submit(_payload("二"), "qq:20001")
        # t≈0.25：第一条的窗口（0.2s）已过，第二条的窗口（≈0.32s）还没到
        await asyncio.sleep(0.13)
        assert cm.calls == 0, "窗口没有从最后一条重新计时"
        await asyncio.sleep(0.25)
        assert cm.calls == 1
        assert cm.received == ["一\n二"]

    _run(go())


def test_merge_keeps_at_self_flag(storage):
    """窗口里只要有一条 @ 了她，合并后整条就算被 @（它决定跳不跳冷却）。"""
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, merge_window_s=0.15,
    ), chat_manager=cm)
    seen = []
    orig = resp.handle

    async def spy(payload, contact_id):
        seen.append(dict(payload))
        return await orig(payload, contact_id)

    resp.handle = spy

    async def go():
        # @ 在前、闲聊在后：只记"最后一条"的实现会把 at_self 丢掉
        resp.submit(_payload("叫你一下", is_group=True, at_self=True), "qq:group:7")
        resp.submit(_payload("闲聊", is_group=True), "qq:group:7")
        await asyncio.sleep(0.45)

    _run(go())
    assert len(seen) == 1
    assert seen[0]["at_self"] is True


def test_merge_window_zero_disables_merging(storage):
    """`merge_window_s=0` = 关掉合并，每条消息各自生成（配置层的"关"要真能关）。"""
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        merge_window_s=0,
    ), chat_manager=cm)

    async def go():
        resp.submit(_payload("一"), "qq:20001")
        resp.submit(_payload("二"), "qq:20001")
        await asyncio.sleep(0.2)

    _run(go())
    assert cm.calls == 2
    assert cm.received == ["一", "二"]


# ── G-36 无事件循环时不崩 ───────────────────────────────────


def test_g36_submit_without_running_loop_is_silent(storage):
    """`submit()` 是同步入口。没有运行中的循环时必须静默跳过，不许抛。

    变异方式：去掉 `asyncio.get_event_loop` 的 try/except ⇒ 本用例红。

    注意：3.12 起主线程没有循环时 `get_event_loop()` 本身就抛 RuntimeError，
    这正是要 catch 的那种情况。
    """
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
    ), chat_manager=cm)

    resp.submit(_payload(), "qq:20001")  # 不许抛
    assert resp.stats["skipped"] >= 1
    assert Outbox(storage).list(limit=10) == []


def test_g36b_submit_dispatches_on_running_loop(storage):
    """有循环时必须真的跑起来，并且结果落到 outbox。"""
    cm = _FakeChatManager(storage, reply="收到")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        merge_window_s=0.05,  # 默认 3 秒的合并窗口，测试里缩到 50ms
    ), chat_manager=cm)

    async def scenario():
        resp.submit(_payload(), "qq:20001")
        # 等后台任务跑完（handle 里没有真实 IO，几轮 tick 够）
        for _ in range(50):
            await asyncio.sleep(0.01)
            if resp.stats["replied"]:
                break

    _run(scenario())
    assert resp.stats["replied"] == 1
    rows = Outbox(storage).list(limit=10)
    assert len(rows) == 1 and "收到" in rows[0]["payload"]["text"]


# ── G-37 接线：build_bridge 不许再碰桌面端的会话 ────────────


def test_g37_build_bridge_never_calls_desktop_add_user_message(storage):
    """闭环必须走 QQ 侧自己的视图，不是桌面那一个。

    这是本批次最容易悄悄回退的一行：B2.0 的 `_on_incoming` 曾经就是
    `chat_manager.add_user_message(...)`。它不会报错，只会把别人的私聊
    记进主人和她的聊天记录里 —— 而且因为 `get_ai_response()` 只认
    `current_session`，看起来"功能正常"（消息确实进库了），实际一条回复
    都生成不出来。

    变异方式：把 `_on_incoming` 里 `responder.submit(...)` 换回
    `chat_manager.add_user_message(...)` ⇒ 本用例红。
    """
    from src.services.qq_bridge import build_bridge

    class _Cfg:
        """照 ConfigManager 的形状：`get("qq_bridge")` 返回**那一段**，不是整棵树。

        （第一版这里返回整棵树，`QqBridgeSettings.from_dict` 拿到的是
        `{"qq_bridge": {...}}`，于是 `enabled` 读不到、`build_bridge` 直接
        返回 None —— 门禁自己先红了一次。值得记：假件要照真实签名造。）
        """

        _data = {"qq_bridge": {
            "enabled": True, "token": "x", "owner_uin": "2",
            "persona": "银狼", "self_uin": "1",
        }}

        def get(self, key_path, default=None):
            return self._data.get(key_path, default)

    cm = _FakeChatManager(storage)
    desktop = cm.current_session
    before = list(desktop.messages)

    bridge = build_bridge(_Cfg(), cm)
    assert bridge is not None
    # 拿到了 responder，但那不是桌面端的 ChatManager
    assert isinstance(bridge.responder, QqResponder)
    assert bridge.responder._cm is None

    # 真跑一条入站：handle_event 只写 inbox，drain 才把 payload 交给
    # gate 的 on_incoming（也就是 build_bridge 里那个闭包）
    bridge.handle_event({
        "post_type": "message", "message_type": "private",
        "sub_type": "friend", "message_id": 9001,
        "user_id": 20001, "time": 1750000000,
        "message": [{"type": "text", "data": {"text": "在吗"}}],
    })
    bridge.drain_once()

    assert list(desktop.messages) == before, "build_bridge 仍在写桌面会话"
    assert cm.switched_to == []


# ── 主人 QQ 私聊回执（2026-10-23 用户选「2」）───────────────────


def _owner_payload(text="我回来了"):
    p = _payload(text, is_group=False, trust_tier=0)
    p["sender_id"] = "qq:99999"
    return p


def test_owner_echo_private_reply_goes_back_to_owner_qq(storage, settings):
    """主人从 QQ 私聊来，回复要额外投一份 `qq:<owner_uin>`。

    桌面线（`owner:<persona>`）的 `_route_reply_outbound` 只认 `qq:` 前缀，
    所以那条回复本来只在桌面窗口显示 —— 主人在手机 QQ 上永远收不到。
    """
    cm = _FakeChatManager(storage, reply="又跑哪去了")
    r = QqResponder(settings, cm)

    out = _run(r.handle(_owner_payload(), "owner:银狼"))

    assert out == "又跑哪去了"
    assert cm._echo_sink.calls == [("qq:99999", "又跑哪去了")]


def test_owner_echo_is_only_for_owner_private(storage, settings):
    """陌生人的私聊不许被回执 —— 他们本来就走 `qq:` 正常路由。

    变异方式：去掉 `_maybe_echo_to_owner_qq` 里的 `startswith("owner:")`
    判断 ⇒ 本用例红（陌生人会被多投一份）。
    """
    cm = _FakeChatManager(storage)
    r = QqResponder(settings, cm)

    _run(r.handle(_payload("你好", is_group=False), "qq:20001"))

    assert cm._echo_sink.calls == []


def test_owner_echo_skipped_for_group_messages(storage, settings):
    """群聊不许被回执 —— 群回复走 `qq:group:` 正常路由，多投会重复。"""
    settings.group_autonomy = True
    cm = _FakeChatManager(storage)
    r = QqResponder(settings, cm)

    _run(r.handle(_payload("在吗", is_group=True), "qq:group:7"))

    assert cm._echo_sink.calls == []


def test_owner_echo_skipped_without_owner_uin(storage):
    """没配 `owner_uin` 时不许瞎猜一个空号往 QQ 发。

    变异方式：删掉 `if not uin: return` ⇒ `qq:` 空串被投递，本用例红。
    """
    s = QqBridgeSettings(
        enabled=True, token="t0ken", persona="银狼",
        self_uin="10000", owner_uin="", mode="L0",
    )
    cm = _FakeChatManager(storage)
    r = QqResponder(s, cm)

    _run(r.handle(_owner_payload(), "owner:银狼"))

    assert cm._echo_sink.calls == []



# ── 2026-10-27：群发言人身份送到 metadata / ChatManager ───────────

def test_group_sender_identity_reaches_message_metadata(storage):
    """群里的 sender_id/name/group/is_group/at_self 不能再被丢掉。

    变异方式：删掉 `add_user_message(..., sender_id=...)` 的五個 kwargs
    ⇒ 本用例红；同一个人在群/私聊就会是两套关系。
    """
    settings = QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    )
    cm = _FakeChatManager(storage)
    resp = QqResponder(settings, cm)

    payload = _payload("群里说话", is_group=True, at_self=True)
    payload["sender_id"] = "qq:20001"
    payload["sender_name"] = "阿明"
    _run(resp.handle(payload, "qq:group:7"))

    msg = cm.current_session.messages[0]
    meta = msg.metadata
    assert meta["sender_id"] == "qq:20001"
    assert meta["sender_name"] == "阿明"
    assert meta["group_id"] == "qq:group:7"
    assert meta["is_group"] is True
    assert meta["at_self"] is True
    assert cm.current_contact[0] == "qq:group:7"
    assert cm.current_contact[1]["sender_id"] == "qq:20001"

# ── 群聊旁听（2026-12-10）：什么情况下**不该**开口 ──────────────────
#
# 上面三条测的是"该说的时候说了"。这一组测它的反面 —— 人在对话中插嘴
# 比不说话更假，而缺的那两个闸正好是群聊里最常见的两种场合。


def test_group_at_others_keeps_silent(storage):
    """他们在跟别人说话（@ 了某个具体的人）→ 她不插嘴。

    变异方式：删掉 `_group_allowed` 里的 `at_others` 那道判断 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="我也说两句")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    payload = _payload("你觉得呢", is_group=True)
    payload["at_others"] = True
    assert _run(resp.handle(payload, "qq:group:7")) is None
    assert resp.stats["group_spoke"] == 0


def test_group_three_in_a_row_keeps_silent(storage):
    """同一个人连说三条还没停 —— 等他说完，别打断。

    变异方式：删掉 `len(tail) >= 3 and len(set(tail)) == 1` 那段 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    outs = [_run(resp.handle(_payload(f"第{i}句", is_group=True), "qq:group:7"))
            for i in (1, 2, 3)]
    assert outs[0] == "嗯" and outs[1] == "嗯"
    assert outs[2] is None, "第三条是同一人在刷屏，不该插嘴"


def test_group_alternating_voices_still_can_speak(storage):
    """A、B、A 交替不算刷屏 —— 别把正常群聊一起挡掉。

    变异方式：把连发判定改成 `len(set(tail)) < len(tail)`（任何重复都挡）
    ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    outs = []
    for i, sid in enumerate(["qq:1", "qq:2", "qq:1"]):
        payload = _payload(f"第{i}句", is_group=True)
        payload["sender_id"] = sid
        outs.append(_run(resp.handle(payload, "qq:group:7")))
    assert all(o == "嗯" for o in outs), "两个人交替说话，轮得到她接"


def test_group_at_self_beats_at_others(storage):
    """同时 @ 了她和别人 → 仍然要应声。叫到我了，别人的事回头再说。

    变异方式：把 `at_others` 判断挪到 `at_self` 之前 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="在")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    payload = _payload("来一下", is_group=True, at_self=True)
    payload["at_others"] = True
    assert _run(resp.handle(payload, "qq:group:7")) == "在"
def test_group_named_asking_someone_else_keeps_silent(storage):
    """不带 @ 的点名（「小明你说呢」）也算在跟别人说话 → 她不插嘴。

    中文群里点名很少带 @，只认 `at` 段会把最常见的场合漏掉。
    变异方式：删掉 `_group_allowed` 里 `addressed_to_others` 那道判断 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    first = _payload("今天吃啥", is_group=True)
    first["sender_name"] = "小明"
    assert _run(resp.handle(first, "qq:group:7")) == "嗯"      # 这句该接

    second = _payload("小明你说呢", is_group=True)
    second["sender_name"] = "小红"
    assert _run(resp.handle(second, "qq:group:7")) is None
    assert resp.stats["group_spoke"] == 1


def test_group_named_asking_herself_still_answers(storage):
    """句子里出现**她自己的名字**（「银狼你觉得呢」）→ 照常接。

    这是语义点名的误伤面：她的名字也在群成员名单里时，不能被当成"在问别人"。
    """
    cm = _FakeChatManager(storage, reply="在")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_ambient_rate=1.0, group_min_interval_s=0,
    ), chat_manager=cm)

    payload = _payload("银狼你觉得呢？", is_group=True)
    payload["sender_name"] = "小红"
    assert _run(resp.handle(payload, "qq:group:7")) == "在"
def test_group_statement_without_ambient_rate_keeps_silent(storage):
    """没被叫到、也不是问句 → 不搭话（`group_ambient_rate=0`）。

    2026-12-10 之前是「过了冷却就必接」—— 群里十条陈述句她接十条。
    变异方式：删掉 `_group_allowed` 里 `group_topic_relevant` 那道判断 ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="嗯")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_min_interval_s=0, group_ambient_rate=0.0,
    ), chat_manager=cm)

    assert _run(resp.handle(_payload("今天吃啥", is_group=True), "qq:group:7")) is None
    assert resp.stats["group_spoke"] == 0


def test_group_question_answers_even_at_zero_ambient_rate(storage):
    """问句是在冲所有人说话 → 照样接，不看概率。

    变异方式：把 `group_topic_relevant` 改成恒 False ⇒ 本用例红。
    """
    cm = _FakeChatManager(storage, reply="在")
    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_min_interval_s=0, group_ambient_rate=0.0,
    ), chat_manager=cm)

    out = _run(resp.handle(_payload("有人知道这个怎么弄吗？", is_group=True), "qq:group:7"))
    assert out == "在"
def test_group_ambient_rate_tolerates_bad_value(storage):
    """rate 配成 null / 字符串时按默认走，不许把群聊带哑。

    压测发现的：原写法 `float(getattr(...) or 0)` 遇到 None 会得到 0 ——
    等于「从不搭话」，一个写错的配置能让群里彻底安静，而且没有任何提示。
    变异方式：把 try/except 换回 `... or 0` ⇒ 本用例红（0 条接）。
    """
    from datetime import datetime, timedelta

    resp = QqResponder(settings=QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_min_interval_s=0, group_ambient_rate=None,
    ))
    when = datetime(2026, 12, 10, 20, 0, 0)
    hits = 0
    for i in range(200):
        p = _payload("今天天气不错", is_group=True)
        p["sender_id"] = f"qq:{i % 5}"        # 轮换发帖人，别被连发闸挡
        if resp._group_allowed(p, "qq:group:7", now=when + timedelta(seconds=i * 30)):
            hits += 1
    assert hits > 0, "rate 配成 None 后一条都不接 —— 配置写错被当成了 0"