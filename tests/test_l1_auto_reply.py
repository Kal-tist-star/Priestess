"""L1 放权门禁 —— 白名单联系人的回复自动放行，其余仍走人工审核。

守四件事：

  1. **L0 一个字节都不变**：`auto_approve_uins=None` 时提交的回复仍是
     `pending`，`QqSender` 取不到它（`claim_next` 只认 `approved`）。
  2. **L1 只放行白名单**：显式 uin 列表里的号，或 `trust_tier<=1`
     （B1 信任层）的联系人，提交后立刻 `approved`，`approved_by`
     记 `auto:l1`；不在名单里的一律 `pending`。
  3. **群聊永不自动放行**：responder 本来就不回群，sink 这层再挡一道。
  4. **自动放行要真发得出去**：30 秒同步钟每轮都 drain outbox，
     否则自动 approved 的行没人点面板、永远停在库里。

测试手法同 `test_qq_reconnect_drain.py`：用 `SimpleNamespace` +
`MainWindow._x.__get__` 把方法体绑到普通对象上，不实例化 Qt。

变异方式（改坏实现，这里必须红）：

  · 删 `submit_reply` 里的 `_maybe_auto_approve` → `test_l1_allowlisted_sender_auto_approved` 红；
  · 把白名单判定改成恒真 → `test_l1_other_sender_stays_pending` 红；
  · 删群聊前缀检查 → `test_l1_group_never_auto_approved` 红；
  · 删 `validate()` 里 L1 空名单检查 → `test_l1_requires_allowlist` 红；
  · 删 `_sync_qq_profile` 里的周期 drain → `test_auto_approved_row_is_drained_periodically` 红。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.gui.main_window import MainWindow
from src.services.contact_registry import ContactRegistry, TIER_VERIFIED
from src.services.outbox import (
    KIND_TEXT, STATUS_APPROVED, STATUS_PENDING, Outbox,
)
from src.services.qq_bridge import QqBridgeSettings
from src.services.qq_sender import QqReplySink
from src.services.storage_service import StorageService


@pytest.fixture()
def env(tmp_path):
    storage = StorageService(db_path=str(tmp_path / "chats.db"))
    box = Outbox(storage)
    registry = ContactRegistry(storage)
    return storage, box, registry


def _sink(box, registry, allow=None, persona: str = "银狼",
          group_autonomy: bool = False,
          full_auto_friends: bool = False) -> QqReplySink:
    return QqReplySink(box, registry, persona, auto_approve_uins=allow,
                       group_autonomy=group_autonomy,
                       full_auto_friends=full_auto_friends)


def _status(box: Outbox, oid: int) -> str:
    row = box.get(oid) or {}
    return str(row.get("status") or "")


# ── 设置校验 ─────────────────────────────────────────────────


def test_l0_mode_ok():
    QqBridgeSettings(mode="L0").validate()


def test_l1_requires_allowlist():
    with pytest.raises(ValueError):
        QqBridgeSettings(mode="L1", l1_allow="").validate()


def test_l1_with_allowlist_ok():
    QqBridgeSettings(mode="L1", l1_allow="123,456").validate()


def test_l2_mode_ok():
    """L2（只对 QQ 好友全自动）从 2026-10-23 起合法：名单由 NapCat 拉。"""
    QqBridgeSettings(mode="L2").validate()


# ── sink 自动放行 ────────────────────────────────────────────


def test_l0_does_not_auto_approve(env):
    _, box, registry = env
    sink = _sink(box, registry, allow=None)
    oid = sink.submit_reply("qq:123", "在吗")
    assert _status(box, oid) == STATUS_PENDING


def test_l1_allowlisted_sender_auto_approved(env):
    _, box, registry = env
    sink = _sink(box, registry, allow={"123"})
    oid = sink.submit_reply("qq:123", "在的")
    row = box.get(oid)
    assert row["status"] == STATUS_APPROVED
    assert row["approved_by"] == "auto:l1"


def test_l1_other_sender_stays_pending(env):
    _, box, registry = env
    sink = _sink(box, registry, allow={"123"})
    oid = sink.submit_reply("qq:999", "你好")
    assert _status(box, oid) == STATUS_PENDING


def test_l1_verified_tier_auto_approved(env):
    """B1 信任层里已认证的人，即使没写进 l1_allow 也自动放行。"""
    _, box, registry = env
    registry.upsert("qq:555", trust_tier=TIER_VERIFIED)
    sink = _sink(box, registry, allow={"123"})
    oid = sink.submit_reply("qq:555", "记得吃饭")
    assert _status(box, oid) == STATUS_APPROVED
    assert (box.get(oid) or {}).get("approved_by") == "auto:l1"


def test_l1_group_never_auto_approved(env):
    """L1 白名单**不能**把群聊一并放开：群有它自己的开关。

    变异方式：把 `_maybe_auto_approve` 里群聊前缀那一段删掉 ⇒ 群消息会
    落到 L1 判定上，本用例红。
    """
    _, box, registry = env
    sink = _sink(box, registry, allow={"123"})
    oid = sink.submit_reply("qq:group:777", "群消息")
    assert _status(box, oid) == STATUS_PENDING


# ── L2：只对 QQ 好友全自动（2026-10-23）───────────────────────


@pytest.fixture()
def friends():
    """隔离好友名单缓存；每个用例跑完清空，避免串味。"""
    from src.services import qq_friends

    qq_friends.clear()
    yield qq_friends
    qq_friends.clear()


def test_l2_friend_sender_auto_approved(env, friends):
    """好友名单里的人，私聊回复不经人点就发；`approved_by` 记 `auto:l2`。

    变异方式：把 `_maybe_auto_approve` 里 `if self._full_auto_friends`
    分支删掉 ⇒ 本用例红（退回 pending）。
    """
    _, box, registry = env
    friends.set_friends({"123"})
    sink = _sink(box, registry, allow=None, full_auto_friends=True)
    oid = sink.submit_reply("qq:123", "在的")
    row = box.get(oid)
    assert row["status"] == STATUS_APPROVED
    assert row["approved_by"] == "auto:l2"


def test_l2_stranger_stays_pending(env, friends):
    """名单里没有的人仍然要主人点头 —— L2 不是"谁都放行"。"""
    _, box, registry = env
    friends.set_friends({"123"})
    sink = _sink(box, registry, allow=None, full_auto_friends=True)
    oid = sink.submit_reply("qq:999", "你好")
    assert _status(box, oid) == STATUS_PENDING


def test_l2_empty_list_fails_closed(env, friends):
    """一次都没拉到名单时，L2 一个都不放行（fail closed）。

    变异方式：把 `qq_friends.is_friend` 的未拉取判断改成 `return True`
    ⇒ 本用例红。
    """
    _, box, registry = env
    friends.clear()
    sink = _sink(box, registry, allow=None, full_auto_friends=True)
    oid = sink.submit_reply("qq:123", "在的")
    assert _status(box, oid) == STATUS_PENDING


def test_l2_off_ignores_friend_list(env, friends):
    """开关没开时，即使名单里有这个人也不放行（L0/L1 行为不变）。"""
    _, box, registry = env
    friends.set_friends({"123"})
    sink = _sink(box, registry, allow=None, full_auto_friends=False)
    oid = sink.submit_reply("qq:123", "在的")
    assert _status(box, oid) == STATUS_PENDING


def test_l2_does_not_open_groups(env, friends):
    """群聊不看好友名单：群有 `group_autonomy` 自己的开关。"""
    _, box, registry = env
    friends.set_friends({"777"})
    sink = _sink(box, registry, allow=None, full_auto_friends=True)
    oid = sink.submit_reply("qq:group:777", "群消息")
    assert _status(box, oid) == STATUS_PENDING


def test_l2_numeric_uins_match_string_ids(friends):
    """NapCat 的 user_id 是数字，contact_id 里切出来是字符串。

    变异方式：`set_friends` 不转 str ⇒ 数字好友永远匹配不上（静默失效）。
    """
    friends.set_friends([123, 456])
    assert friends.is_friend("123") is True
    assert friends.count() == 2


# ── 群聊自由发言（B3 前置）──────────────────────────────────


def test_group_autonomy_approves_group_reply(env):
    """开了群聊开关，群回复不经人点也能发；`approved_by` 记 `auto:group`。

    变异方式：把 `_maybe_auto_approve` 里 `if not self._group_autonomy:
    return False` 去掉（恒放行）⇒ `test_group_autonomy_off_keeps_pending` 红。
    """
    _, box, registry = env
    sink = _sink(box, registry, allow=None, group_autonomy=True)
    oid = sink.submit_reply("qq:group:777", "群里我自己说")

    assert _status(box, oid) == STATUS_APPROVED
    assert (box.get(oid) or {}).get("approved_by") == "auto:group"


def test_group_autonomy_off_keeps_pending(env):
    """开关关着（默认）时群回复必须等审 —— B2 的旧行为逐字节不变。

    变异方式：把群聊分支改成无条件 `approve(outbox_id, "auto:group")` ⇒ 红。
    """
    _, box, registry = env
    sink = _sink(box, registry, allow=None)
    oid = sink.submit_reply("qq:group:777", "群消息")

    assert _status(box, oid) == STATUS_PENDING


def test_group_autonomy_does_not_open_private(env):
    """群开关不许顺带把私聊放开：两个场子两套开关。

    变异方式：把群聊分支的判断去掉、让所有 `qq:` 都走 `auto:group` ⇒ 红。
    """
    _, box, registry = env
    sink = _sink(box, registry, allow=None, group_autonomy=True)
    oid = sink.submit_reply("qq:20001", "私聊还是等审")

    assert _status(box, oid) == STATUS_PENDING


def test_group_auto_rows_are_listed_for_audit(env):
    """群聊自动发的行也要能事后查出来（`list_auto` 认 `auto:` 前缀）。"""
    _, box, registry = env
    sink = _sink(box, registry, allow=None, group_autonomy=True)
    oid = sink.submit_reply("qq:group:777", "群里一句")

    rows = box.list_auto(limit=10)
    assert [r["id"] for r in rows] == [oid]
    assert rows[0]["approved_by"] == "auto:group"


def test_l1_empty_text_returns_zero(env):
    _, box, registry = env
    sink = _sink(box, registry, allow={"123"})
    assert sink.submit_reply("qq:123", "   ") == 0


def test_auto_rows_are_listed_for_audit(env):
    """事后审计：自动放行的行必须能按 approved_by 前缀查出来。"""
    _, box, registry = env
    sink = _sink(box, registry, allow={"123"})
    oid = sink.submit_reply("qq:123", "晚安")
    rows = box.list_auto(limit=10)
    assert [r["id"] for r in rows] == [oid]
    assert rows[0]["approved_by"] == "auto:l1"


# ── 30 秒同步钟：自动放行的行要真发得出去 ───────────────────


class _FakeSender:
    def __init__(self):
        self.calls = 0

    async def send_approved(self, *args, **kwargs):
        self.calls += 1
        return {"sent": 0}


class _FakeBridge:
    connections = 1
    is_running = True


def _sync_window(monkeypatch, sender):
    win = SimpleNamespace(
        _qq_bridge=_FakeBridge(),
        _qq_sender=sender,
        _qq_last_connections=1,
        _qq_profile_sync=None,
    )
    win._drain_qq_outbox = MainWindow._drain_qq_outbox.__get__(
        win, SimpleNamespace)
    win._sync_qq_profile = MainWindow._sync_qq_profile.__get__(
        win, SimpleNamespace)

    def _run(coro):
        return asyncio.run(coro)

    monkeypatch.setattr(asyncio, "ensure_future", _run)
    return win


def test_auto_approved_row_is_drained_periodically(monkeypatch):
    """稳定连接时，同步钟每轮都要 drain —— 没人点审核面板也能发出去。"""
    sender = _FakeSender()
    win = _sync_window(monkeypatch, sender)
    win._check_qq_reconnect = lambda: None  # 只看周期 drain 这一条路径
    win._sync_qq_profile()
    assert sender.calls == 1


def test_drain_skipped_when_sync_disabled(monkeypatch):
    """同步器没建（B2.3 关着）时也不能崩，drain 照样发生在 bridge 上。"""
    sender = _FakeSender()
    win = _sync_window(monkeypatch, sender)
    win._check_qq_reconnect = lambda: None
    win._sync_qq_profile()
    assert sender.calls >= 1


# ── 设置解析：l1_allow 逗号分隔 ─────────────────────────────


def test_settings_parses_allowlist():
    s = QqBridgeSettings.from_dict({"mode": "L1", "l1_allow": " 123, 456 ,"})
    assert s.l1_allow == " 123, 456 ,"
    s.validate()


def test_get_qq_reply_sink_reads_mode(monkeypatch):
    """`get_qq_reply_sink` 按 settings 的 mode 决定传不传白名单。

    顺带钉住群聊开关的**独立性**：`mode=L1` 而没配 `group_autonomy` 时，
    `group_autonomy` 必须是 False —— 私聊放权不该顺手把群也放开。
    """
    from src.core.chat_parts.contact_view import ContactViewMixin

    storage = StorageService(db_path=":memory:")
    sentinel = object()

    def _fake_sink(box, reg, persona, auto_approve_uins=None,
                   group_autonomy=False, full_auto_friends=False):
        assert auto_approve_uins == {"123"}
        assert group_autonomy is False
        assert full_auto_friends is False
        return sentinel

    monkeypatch.setattr("src.services.qq_sender.QqReplySink", _fake_sink)
    cm = SimpleNamespace(
        storage=storage,
        current_session=SimpleNamespace(persona_id="银狼"),
        config_manager=SimpleNamespace(
            get=lambda key, default=None: {"mode": "L1", "l1_allow": "123"}),
    )
    cm.get_qq_reply_sink = ContactViewMixin.get_qq_reply_sink.__get__(
        cm, SimpleNamespace)
    assert cm.get_qq_reply_sink() is sentinel


def test_get_qq_reply_sink_reads_config_through_the_real_chatmanager(monkeypatch):
    """**真机回归**：`ChatManager` 上没有 `config_manager` 属性。

    `ChatManager.__init__` 把注入的 ConfigManager 存进 `self._cfg`
    （`src/core/chat_manager.py:221`）。上一版 `get_qq_reply_sink` 写的是
    `getattr(self, "config_manager", None)` —— 在真 ChatManager 上恒 None，
    于是 `raw` 恒 `{}`，`group_autonomy` 恒 False。

    这条用例必须**用真的 `ChatManager`**：上面那条假件按 `config_manager`
    这个名字注入，恰好绕过了真缺陷，2026-10-23 真机验证（群消息进 outbox
    后停在 pending、`approved_by=None`）才把它抓出来。
    """
    from src.core.chat_parts.contact_view import ContactViewMixin
    from src.core.chat_manager import ChatManager

    storage = StorageService(db_path=":memory:")
    seen = {}

    def _fake_sink(box, reg, persona, auto_approve_uins=None,
                   group_autonomy=False, full_auto_friends=False):
        seen["auto"] = auto_approve_uins
        seen["group"] = group_autonomy
        seen["full"] = full_auto_friends
        return object()

    monkeypatch.setattr("src.services.qq_sender.QqReplySink", _fake_sink)

    class _Cfg:
        def get(self, key, default=None):
            if key == "qq_bridge":
                return {"mode": "L1", "l1_allow": "123",
                        "group_autonomy": True}
            return default

    cm = ChatManager.__new__(ChatManager)
    cm.storage = storage
    cm.current_session = SimpleNamespace(persona_id="银狼")
    cm._cfg = _Cfg()

    # 真 ChatManager 上确实没有这个属性 —— 这正是缺陷的土壤
    assert not hasattr(cm, "config_manager")

    sink = ContactViewMixin.get_qq_reply_sink.__get__(
        cm, SimpleNamespace)()
    assert sink is not None, "配置读不到 → sink 建不出来"
    assert seen["auto"] == {"123"}, "L1 白名单没读到"
    assert seen["group"] is True, "group_autonomy 没读到（群里会永远 pending）"


def test_get_qq_reply_sink_falls_back_to_config_manager_attr(monkeypatch):
    """老替身按 `config_manager` 打名字时仍要走通（不破坏既有调用面）。"""
    from src.core.chat_parts.contact_view import ContactViewMixin

    storage = StorageService(db_path=":memory:")
    seen = {}

    def _fake_sink(box, reg, persona, auto_approve_uins=None,
                   group_autonomy=False, full_auto_friends=False):
        seen["group"] = group_autonomy
        return object()

    monkeypatch.setattr("src.services.qq_sender.QqReplySink", _fake_sink)
    cm = SimpleNamespace(
        storage=storage,
        current_session=SimpleNamespace(persona_id="银狼"),
        config_manager=SimpleNamespace(
            get=lambda key, default=None: {"group_autonomy": True}),
    )
    assert ContactViewMixin.get_qq_reply_sink.__get__(
        cm, SimpleNamespace)() is not None
    assert seen["group"] is True


def test_get_qq_reply_sink_reads_l2_mode_from_config(monkeypatch):
    """mode=L2 时 `full_auto_friends` 必须传进 sink，否则配置了也不生效。"""
    from src.core.chat_parts.contact_view import ContactViewMixin
    from src.core.chat_manager import ChatManager

    storage = StorageService(db_path=":memory:")
    seen = {}

    def _fake_sink(box, reg, persona, auto_approve_uins=None,
                   group_autonomy=False, full_auto_friends=False):
        seen["auto"] = auto_approve_uins
        seen["full"] = full_auto_friends
        return object()

    monkeypatch.setattr("src.services.qq_sender.QqReplySink", _fake_sink)

    class _Cfg:
        def get(self, key, default=None):
            if key == "qq_bridge":
                return {"mode": "L2"}
            return default

    cm = ChatManager.__new__(ChatManager)
    cm.storage = storage
    cm.current_session = SimpleNamespace(persona_id="银狼")
    cm._cfg = _Cfg()

    assert ContactViewMixin.get_qq_reply_sink.__get__(
        cm, SimpleNamespace)() is not None
    assert seen["auto"] is None, "L2 不该从 l1_allow 拿名单"
    assert seen["full"] is True, "L2 开关没读到（好友回复会永远停在 pending）"
