"""B2.2 出站门禁 —— 她说"就这"+甩一张嘲讽脸时，QQ 那边真的收到两样东西。

这组用例守的是"**收藏表情真的能在 QQ 里发出来，而不是发成一串标签或一张图**"。
三个环节各有一条硬边界：

  1. **切行**（`QqReplySink._outbound_segments`）：``[sticker:x]`` 必须变成
     独立的 ``kind=sticker`` 行，前后文本各成一行、**顺序不能颠倒**。
     不切的话标签原样飞出去，对方看到 ``[sticker:smug]`` 这串字符 ——
     那是 B2.1 就存在的显形 bug，只是当时没有载体能把它变成真表情。
  2. **原生优先**（`QqSender._send_one`）：台账里拼得出完整 ``mface``
     就发原生表情；拼不出才退回 ``image``。图片是**降级**不是等价物。
  3. **不硬凑**（`sticker_sync.face_segment` 的调用方）：字段缺一个就
     宁可发图片 —— schema 校验失败会让整条消息发不出去，比降级糟。

变异方式（改坏实现，这里必须红）：

  · `submit_reply` 里不切段、整条当文本提交 → `test_sticker_becomes_its_own_row` 红；
  · 切段顺序改成"文本全在前、表情全在后" → `test_segments_keep_speaking_order` 红；
  · `_send_one` 永远走 image → `test_sender_prefers_native_mface` 红；
  · `_mface_segment` 缺字段也硬拼 → `test_sender_falls_back_when_face_incomplete` 红；
  · 没有本地图的表情标签保留成行 → `test_tag_without_local_file_is_dropped` 红。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

import pytest

from src.services.contact_registry import ContactRegistry
from src.services.outbox import KIND_STICKER, KIND_TEXT, Outbox
from src.services.qq_sender import QqReplySink, QqSender
from src.services.storage_service import StorageService
from src.services.sticker_service import iter_sticker_segments


class FakeSettings:
    max_out_per_10min = 6
    typing_delay_ms_per_char = 0
    typing_delay_max_ms = 1


class FakeBridge:
    def __init__(self) -> None:
        self.calls: List[Any] = []

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        return {"message_id": len(self.calls)}


@pytest.fixture()
def env(tmp_path):
    storage = StorageService(db_path=str(tmp_path / "chats.db"))
    return storage, Outbox(storage), ContactRegistry(storage)


@pytest.fixture()
def local_files(tmp_path, monkeypatch):
    """``tag -> 本地路径``，并让 ``get_sticker_path`` 只认这个字典。

    直接 monkeypatch 取图函数而不是造一套真素材目录：这里要验的是
    "有图/没图"两条分支，不是素材扫描（那由 `test_sticker_timing.py` 管）。
    """
    path = tmp_path / "smug.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    files = {"smug": str(path)}

    def _fake_path(tag, persona=""):
        return files.get(str(tag or "").lower())

    monkeypatch.setattr(
        "src.services.sticker_service.get_sticker_path", _fake_path)
    return files


def _rows(box: Outbox) -> List[Dict[str, Any]]:
    with box._conn() as conn:
        cur = conn.execute("SELECT * FROM outbox ORDER BY id")
        return [dict(r) for r in cur.fetchall()]


# ── 切段 ──────────────────────────────────────────────────────


def test_segments_keep_speaking_order():
    """顺序是语义：先说话再甩脸，和先甩脸再说话不是一回事。"""
    segs = iter_sticker_segments("就这[sticker:smug]你再说一遍")
    assert segs == [("text", "就这"), ("sticker", "smug"), ("text", "你再说一遍")]


def test_segments_drop_empty_text():
    """纯表情不该在前面留一条空文本行。"""
    assert iter_sticker_segments("[sticker:smug]") == [("sticker", "smug")]
    assert iter_sticker_segments("  [sticker:smug]  ") == [("sticker", "smug")]


def test_segments_accept_chinese_colon_and_alias():
    """她写 ``[表情包：smug]`` 也得认（同一套正则，别只测英文冒号）。"""
    assert iter_sticker_segments("哈[表情包：smug]") == [
        ("text", "哈"), ("sticker", "smug")]


# ── 切行（sink）──────────────────────────────────────────────


def test_sticker_becomes_its_own_row(env, local_files):
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    sink.submit_reply("qq:10001", "就这[sticker:smug]")
    rows = _rows(box)
    assert [r["kind"] for r in rows] == [KIND_TEXT, KIND_STICKER]
    assert rows[0]["payload"] == '{"text": "就这"}'
    payload = rows[1]["payload"]
    assert "smug" in payload and local_files["smug"].replace("\\", "\\\\") in payload


def test_sticker_row_is_not_scrubbed(env, local_files):
    """表情行没有文字可打码，`scrub_hits` 必须是空 —— 不能记一条假命中。"""
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    sink.submit_reply("qq:10001", "[sticker:smug]")
    rows = _rows(box)
    assert len(rows) == 1
    assert '"scrub_hits": []' in rows[0]["error"]


def test_tag_without_local_file_is_dropped(env, monkeypatch):
    """没本地图的标签不留行：既发不出 mface 也没 image 可退回。"""
    monkeypatch.setattr(
        "src.services.sticker_service.get_sticker_path", lambda *a, **k: None)
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    sink.submit_reply("qq:10001", "就这[sticker:unknown]")
    rows = _rows(box)
    assert [r["kind"] for r in rows] == [KIND_TEXT]
    assert rows[0]["payload"] == '{"text": "就这"}'


def test_all_tags_without_files_fall_back_to_text(env, monkeypatch):
    """整条只有没图的表情标签 —— 退回原文，绝不静默丢话。"""
    monkeypatch.setattr(
        "src.services.sticker_service.get_sticker_path", lambda *a, **k: None)
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    oid = sink.submit_reply("qq:10001", "[sticker:unknown]")
    rows = _rows(box)
    assert len(rows) == 1 and rows[0]["kind"] == KIND_TEXT
    assert "[sticker:unknown]" in rows[0]["payload"]
    assert oid == rows[0]["id"]


def test_submit_returns_first_row_id(env, local_files):
    """返回值契约不变：仍然是"第一条落库的 int"，调用方无需改。"""
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    oid = sink.submit_reply("qq:10001", "就这[sticker:smug]")
    rows = _rows(box)
    assert oid == rows[0]["id"] < rows[1]["id"]


def test_plain_text_still_single_row(env, local_files):
    """没有标签的普通回复行为不变（B2.1 逐字节不变）。"""
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    sink.submit_reply("qq:10001", "在的")
    rows = _rows(box)
    assert len(rows) == 1 and rows[0]["kind"] == KIND_TEXT


# ── 发送（sender）────────────────────────────────────────────


def _approve_all(box: Outbox) -> None:
    for row in _rows(box):
        box.approve(row["id"], "owner")


def _face_lookup(table: Dict[str, Optional[Dict[str, Any]]]):
    return lambda tag: table.get(str(tag or "").lower())


FACE = {
    "package_id": 1,
    "emoji_id": "abc123",
    "key": "k1",
    "desc": "嘲讽",
}


def test_sender_prefers_native_mface(env, local_files):
    storage, box, registry = env
    QqReplySink(box, registry, "银狼").submit_reply("qq:10001", "[sticker:smug]")
    _approve_all(box)
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings(),
                      sticker_faces=_face_lookup({"smug": FACE}))
    asyncio.run(sender.send_approved())
    action, params = bridge.calls[0]
    assert action == "send_private_msg"
    seg = params["message"][0]
    assert seg["type"] == "mface"
    assert seg["data"] == {
        "emoji_package_id": 1, "emoji_id": "abc123", "key": "k1",
        "summary": "嘲讽",
    }


def test_sender_falls_back_when_face_incomplete(env, local_files):
    """台账项缺 key —— 必须退回 image，不能硬凑一个发不出去的 mface。"""
    storage, box, registry = env
    QqReplySink(box, registry, "银狼").submit_reply("qq:10001", "[sticker:smug]")
    _approve_all(box)
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings(),
                      sticker_faces=_face_lookup({"smug": {"package_id": 1}}))
    asyncio.run(sender.send_approved())
    seg = bridge.calls[0][1]["message"][0]
    assert seg["type"] == "image"
    assert seg["data"]["file"].startswith("file:///")


def test_sender_without_ledger_keeps_b21_behavior(env, local_files):
    """没有台账（B2.0/B2.1 链路）→ 发图片，行为与 B2.2 之前一致。"""
    storage, box, registry = env
    QqReplySink(box, registry, "银狼").submit_reply("qq:10001", "[sticker:smug]")
    _approve_all(box)
    bridge = FakeBridge()
    asyncio.run(QqSender(bridge, box, FakeSettings()).send_approved())
    assert bridge.calls[0][1]["message"][0]["type"] == "image"


def test_sender_survives_broken_ledger(env, local_files):
    """台账查询抛异常只该降级，不该让消息发不出去。"""
    storage, box, registry = env
    QqReplySink(box, registry, "银狼").submit_reply("qq:10001", "[sticker:smug]")
    _approve_all(box)

    def _boom(tag):
        raise RuntimeError("台账坏了")

    bridge = FakeBridge()
    asyncio.run(QqSender(bridge, box, FakeSettings(),
                         sticker_faces=_boom).send_approved())
    assert bridge.calls[0][1]["message"][0]["type"] == "image"


def test_sender_keeps_text_and_sticker_together(env, local_files):
    """文本+表情两张行、各自发送，顺序与她说的顺序一致。"""
    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼")
    sink.submit_reply("qq:10001", "就这[sticker:smug]")
    _approve_all(box)
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings(),
                      sticker_faces=_face_lookup({"smug": FACE}))
    asyncio.run(sender.send_approved())
    kinds = [c[1]["message"][0]["type"] for c in bridge.calls]
    assert kinds == ["text", "mface"]


def test_l1_auto_approve_covers_sticker_rows(env, local_files):
    """L1 下表情行也要被自动放行，否则她"说了句话+表情"只发出去一半。"""
    from src.services.outbox import STATUS_APPROVED

    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼", auto_approve_uins={"10001"})
    sink.submit_reply("qq:10001", "就这[sticker:smug]")
    rows = _rows(box)
    assert len(rows) == 2
    assert all(r["status"] == STATUS_APPROVED for r in rows)
    assert all(r["approved_by"] == "auto:l1" for r in rows)


def test_allowlist_accepts_numeric_uin(env, local_files):
    """配置里写数字 10001（JSON 常见）也得命中 —— 否则"配了却没生效"。"""
    from src.services.outbox import STATUS_APPROVED

    storage, box, registry = env
    sink = QqReplySink(box, registry, "银狼", auto_approve_uins=[10001])
    oid = sink.submit_reply("qq:10001", "在的")
    assert (box.get(oid) or {}).get("status") == STATUS_APPROVED


# ── 接线：台账必须有人填，发送器才读得到 ─────────────────────


class _Timer:
    def __init__(self):
        self.interval = None

    def start(self, ms):
        self.interval = ms


class _FakeSync:
    def __init__(self):
        self.rounds = 0

    async def sync_once(self, *a, **k):
        self.rounds += 1
        return {}


def test_wiring_builds_sticker_sync_and_hands_it_to_sender(monkeypatch):
    """桥起来时同时建 StickerSync，并把 `face_by_tag` 交给发送器。

    没有这一步，表情永远发成图片 —— 台账会被建出来但没人读。
    """
    from types import SimpleNamespace

    from src.gui.main_window import MainWindow

    captured = {}

    class _Sender:
        def __init__(self, bridge, box, settings, owner_facts=None,
                     sticker_faces=None):
            captured["sticker_faces"] = sticker_faces

    class _Sync:
        def __init__(self, bridge, persona):
            captured["sync_persona"] = persona

        def face_by_tag(self, tag, now=None):
            return {"tag": tag}

    class _Bridge:
        settings = SimpleNamespace(persona="银狼")
        connections = 1
        is_running = True

        async def start(self):
            return None

    monkeypatch.setattr("src.services.qq_bridge.build_bridge",
                        lambda cm, mgr: _Bridge())
    monkeypatch.setattr("src.services.qq_sender.QqSender", _Sender)
    monkeypatch.setattr("src.services.sticker_sync.StickerSync", _Sync)

    def _drop(coro):
        """不真跑事件循环：关掉 coro 免得留 `never awaited` 警告。"""
        close = getattr(coro, "close", None)
        if close:
            close()

    monkeypatch.setattr("asyncio.ensure_future", _drop)

    win = SimpleNamespace(
        config_manager=object(),
        chat_manager=SimpleNamespace(storage=None),
        _qq_profile_timer=_Timer(),
        _current_persona_name=lambda: "银狼",
    )
    win._auto_start_qq_bridge = MainWindow._auto_start_qq_bridge.__get__(
        win, SimpleNamespace)
    win._auto_start_qq_bridge()

    assert captured["sync_persona"] == "银狼"
    assert callable(captured["sticker_faces"])


def test_sticker_tick_runs_on_its_own_cadence(monkeypatch):
    """表情对账每 10 轮（5 分钟）跑一次，且**不依赖**形象同步器是否建起来。"""
    import asyncio as _asyncio
    from types import SimpleNamespace

    from src.gui.main_window import MainWindow

    stickers = _FakeSync()
    win = SimpleNamespace(
        _qq_bridge=SimpleNamespace(connections=1, is_running=True),
        _qq_sender=None,
        _qq_last_connections=1,
        _qq_profile_sync=None,      # B2.3 没建起来
        _qq_sticker_sync=stickers,
    )
    win._check_qq_reconnect = lambda: None
    win._drain_qq_outbox = lambda: None
    win._sync_qq_profile = MainWindow._sync_qq_profile.__get__(
        win, SimpleNamespace)
    win._qq_sticker_tick = MainWindow._qq_sticker_tick.__get__(
        win, SimpleNamespace)

    pending = []
    monkeypatch.setattr(_asyncio, "ensure_future", pending.append)

    win._sync_qq_profile()          # 第 1 轮：跑
    assert len(pending) == 1
    _asyncio.run(pending.pop())
    assert stickers.rounds == 1
    for _ in range(9):
        win._sync_qq_profile()      # 2..10 轮：不跑
    assert len(pending) == 0
    win._sync_qq_profile()          # 第 11 轮（隔 10 轮）：再跑
    assert len(pending) == 1
    _asyncio.run(pending.pop())
    assert stickers.rounds == 2
