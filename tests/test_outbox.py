"""B2.1 出站门禁 —— outbox 状态机 + 节流 + 打字延迟 + 回复投递。

这组用例守的是"**没有任何一条消息能在没被主人批准的情况下发出去**"。
每条门禁都配了变异方式（把实现改坏，这里必须红）：
见 `docs/superpowers/specs/2026-10-21-b2-napcat-integration-design.md` §9。
"""

from __future__ import annotations

import asyncio
import json

import pytest

from src.services.contact_registry import ContactRegistry
from src.services.outbox import (
    KIND_TEXT, STATUS_APPROVED, STATUS_DROPPED, STATUS_FAILED, STATUS_PENDING,
    STATUS_SENDING, STATUS_SENT, STATUS_STALE, Outbox)
from src.services.qq_sender import QqReplySink, QqSender, delay_for, merge_texts
from src.services.storage_service import StorageService


@pytest.fixture()
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "chats.db"))


@pytest.fixture()
def box(storage):
    return Outbox(storage)


class FakeSettings:
    max_out_per_10min = 6
    typing_delay_ms_per_char = 45
    typing_delay_max_ms = 3000


class FakeBridge:
    """假桥：记下每一条 action，不连网。"""

    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on or set()

    async def call_action(self, action, params=None, timeout=15.0):
        if action in self.fail_on:
            raise RuntimeError(f"{action} 失败")
        self.calls.append((action, dict(params or {})))
        return {"message_id": len(self.calls)}


# ── G-24 outbox 状态机 ─────────────────────────────────────────


def test_g24_new_message_starts_pending(box):
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    row = box.get(outbox_id)
    assert row["status"] == STATUS_PENDING
    assert row["payload"]["text"] == "在吗"


def test_g24_approve_requires_a_name(box):
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    with pytest.raises(ValueError):
        box.approve(outbox_id, "   ")
    assert box.get(outbox_id)["status"] == STATUS_PENDING


def test_g24_pending_never_claimable(box):
    """**L0 的核心**：没批准的行在 SQL 层就取不出来。"""
    box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    assert box.claim_next() is None
    assert box.count(STATUS_SENT) == 0


def test_g24_claim_is_one_shot(box):
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    box.approve(outbox_id, "panda")
    first = box.claim_next()
    assert first and first["id"] == outbox_id and first["status"] == STATUS_SENDING
    # 第二次取不到同一条 —— 双重点"发"只发一次
    assert box.claim_next() is None


def test_g24_approve_only_from_pending(box):
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    assert box.approve(outbox_id, "panda") is True
    assert box.approve(outbox_id, "panda") is False
    assert box.get(outbox_id)["status"] == STATUS_APPROVED


def test_g24_drop_and_rewrite(box):
    a = box.submit("qq:123", KIND_TEXT, {"text": "原话"})
    assert box.drop(a) is True
    assert box.get(a)["status"] == STATUS_DROPPED
    assert box.claim_next() is None

    b = box.submit("qq:123", KIND_TEXT, {"text": "原话"})
    assert box.rewrite(b, "改过的话", "panda") is True
    row = box.get(b)
    assert row["status"] == STATUS_APPROVED
    assert row["payload"]["text"] == "改过的话"
    assert row["approved_by"] == "panda"


def test_g24_mark_failed_retries_then_parks(box):
    from src.services.outbox import MAX_RETRY
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "在吗"})
    box.approve(outbox_id, "panda")
    box.claim_next()
    for _ in range(MAX_RETRY):
        box.mark_failed(outbox_id, "网络断了")
        if box.get(outbox_id)["status"] == STATUS_APPROVED:
            box.claim_next()
    row = box.get(outbox_id)
    assert row["status"] == STATUS_FAILED
    assert row["retry_count"] >= MAX_RETRY
    assert box.claim_next() is None


def test_g24_expire_stale_does_not_resend(box):
    from datetime import datetime, timedelta
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "晚安"})
    box.approve(outbox_id, "panda")
    assert box.expire_stale(now=datetime.now() + timedelta(hours=5)) == 1
    assert box.get(outbox_id)["status"] == STATUS_STALE
    assert box.claim_next() is None


def test_g24_scrub_hits_are_kept_for_review(box):
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "我住 138****"},
                           scrub_hits=["手机号"])
    assert box.get(outbox_id)["scrub_hits"] == ["手机号"]


def test_g24_submit_requires_contact(box):
    with pytest.raises(ValueError):
        box.submit("", KIND_TEXT, {"text": "无主"})


# ── 节流 / 合并 / 延迟 ────────────────────────────────────────


def test_delay_has_floor_and_ceiling():
    assert delay_for("嗯", FakeSettings()) == pytest.approx(1.2)
    long_text = "字" * 500
    assert delay_for(long_text, FakeSettings()) == pytest.approx(3.0)
    # 中段按字数线性
    mid = "字" * 60          # 60 * 45ms = 2.7s
    assert delay_for(mid, FakeSettings()) == pytest.approx(2.7)


def test_merge_short_texts():
    assert merge_texts(["嗯", "好"]) == ["嗯\n好"]
    assert merge_texts(["嗯", "好", "行"]) == ["嗯\n好", "行"]
    assert merge_texts(["a" * 30, "b" * 30]) == ["a" * 30, "b" * 30]
    assert merge_texts(["", "  "]) == []


def _run(coro):
    """跑一个协程，**每次新建事件循环**。

    不能用 `asyncio.get_event_loop()`：全量跑时前面的用例（`asyncio.run()`
    那批）会把线程的默认循环关掉，于是这里是 `RuntimeError: There is no
    current event loop in thread 'MainThread'`，而单文件跑却全绿 —— 典型的
    "顺序依赖"假红。`asyncio.run()` 自己管创建/关闭，不受别人影响。
    """
    return asyncio.run(coro)


def test_g23_sender_dispatches_private_and_group(storage, box):
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings())
    box.approve(box.submit("qq:123", KIND_TEXT, {"text": "你好"}), "panda")
    box.approve(box.submit("qq:group:456", KIND_TEXT, {"text": "群消息"}), "panda")
    stats = _run(sender.send_approved())
    assert stats["sent"] == 2
    apis = [c[0] for c in bridge.calls]
    assert apis == ["send_private_msg", "send_group_msg"]
    assert bridge.calls[0][1]["user_id"] == "123"
    assert bridge.calls[1][1]["group_id"] == "456"
    assert box.count(STATUS_SENT) == 2


def test_g23_throttle_blocks_after_limit(storage, box):
    class Tight(FakeSettings):
        max_out_per_10min = 1

    bridge = FakeBridge()
    sender = QqSender(bridge, box, Tight())
    for i in range(2):
        box.approve(box.submit("qq:123", KIND_TEXT, {"text": f"第{i}句"}), "panda")
    stats = _run(sender.send_approved())
    assert stats["sent"] == 1
    assert stats["skipped_throttle"] == 1
    assert len(bridge.calls) == 1
    # 被节流的那条退回待发，不丢
    assert box.count(STATUS_APPROVED) == 1


def test_reconnect_expired_proactive_does_not_delay_a_qq_reply(storage, box):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    bridge = FakeBridge()
    tracker = SimpleNamespace(can_deliver=lambda _: True)
    sender = QqSender(bridge, box, FakeSettings(), proactive_for=lambda _: tracker)
    previous = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
    old = box.submit("qq:123", KIND_TEXT, {"text": "旧主动消息", "_proactive": {"delivery_id": "old"}})
    pending = box.submit("qq:123", KIND_TEXT, {"text": "旧待批消息", "_proactive": {"delivery_id": "old"}})
    followup = box.submit("qq:123", KIND_TEXT, {"text": "已约定的跟进", "_proactive": {"episode": "planned"}})
    with storage._get_connection() as conn:
        conn.executemany("UPDATE outbox SET ts=? WHERE id=?", [(previous, i) for i in (old, pending, followup)])
        conn.commit()
    box.approve(old, "owner")
    box.approve(followup, "owner")
    reply = box.submit("qq:123", KIND_TEXT, {"text": "正在聊的问题的答案"})
    box.approve(reply, "owner")

    stats = _run(sender.send_approved(limit=1))

    assert stats["expired"] == 2
    assert box.get(old)["status"] == box.get(pending)["status"] == STATUS_STALE
    assert box.get(reply)["status"] == STATUS_SENT
    assert box.get(followup)["status"] == STATUS_APPROVED


def test_live_reply_is_claimed_before_fresh_proactive(box):
    old = box.submit("qq:123", KIND_TEXT, {"text": "主动闲聊", "_proactive": {"delivery_id": "fresh"}})
    reply = box.submit("qq:123", KIND_TEXT, {"text": "答题"})
    box.approve(old, "owner")
    box.approve(reply, "owner")
    assert box.claim_next(prioritize_replies=True)["id"] == reply
    assert box.claim_next()["id"] == old


def test_g23_send_failure_marks_failed_and_continues(storage, box):
    bridge = FakeBridge(fail_on={"send_private_msg"})
    sender = QqSender(bridge, box, FakeSettings())
    box.approve(box.submit("qq:123", KIND_TEXT, {"text": "这句会失败"}), "panda")
    stats = _run(sender.send_approved())
    assert stats["failed"] == 1
    assert box.count(STATUS_APPROVED) == 1   # 可以重试
    assert sender.last_error


def test_g23_non_qq_contact_refused(box):
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings())
    box.approve(box.submit("owner:银狼", KIND_TEXT, {"text": "不该发"}), "panda")
    stats = _run(sender.send_approved())
    assert stats["failed"] == 1
    assert bridge.calls == []


# ── G-28 回复投递（含隐私打码）────────────────────────────────


def test_g28_reply_sink_scrubs_before_storage(storage, box):
    registry = ContactRegistry(storage)
    registry.upsert("qq:777", display_name="网友", trust_tier=2)
    sink = QqReplySink(box, registry, "银狼")
    outbox_id = sink.submit_reply("qq:777", "我的手机号是 13812345678")
    row = box.get(outbox_id)
    assert "13812345678" not in row["payload"]["text"]
    assert "手机号" in row["scrub_hits"]
    assert row["contact_id"] == "qq:777"


def test_g28_reply_to_owner_not_scrubbed(storage, box):
    registry = ContactRegistry(storage)
    registry.ensure_owner("银狼")
    sink = QqReplySink(box, registry, "银狼")
    outbox_id = sink.submit_reply("owner:银狼", "我的手机号是 13812345678")
    assert "13812345678" in box.get(outbox_id)["payload"]["text"]


def test_g28_unknown_contact_still_scrubbed(storage, box):
    """群里没见过的人（contacts 里没有行）**必须按陌生人处理**。

    变异方式：`scrub_outgoing` 里把 `if not contact: return text, []` 改成
    直接返回 —— 这条会红。
    """
    sink = QqReplySink(box, ContactRegistry(storage), "银狼")
    outbox_id = sink.submit_reply("qq:999", "身份证 110101199001011234 别外传")
    assert "110101199001011234" not in box.get(outbox_id)["payload"]["text"]


def test_g28c_reply_sink_scrubs_literal_owner_facts(storage, box, monkeypatch):
    """`{persona}_owner_facts.json` 里的字面量必须真的进打码管线。

    变异方式：`submit_reply` 里把 `owner_facts=owner_facts` 改成
    `owner_facts=None` —— 上面三条 G-28 全都还是绿的（它们打的是 PII 正则），
    只有这一条会红。这就是"清单存了但没接线"的漏检点。
    """
    import src.services.owner_facts as of_mod

    class _FakeFacts:
        def __init__(self, persona, path=None):
            self.persona = persona

        def scrub_facts(self):
            return ["浦东新区"]

    monkeypatch.setattr(of_mod, "OwnerFacts", _FakeFacts)
    registry = ContactRegistry(storage)
    registry.upsert("qq:778", display_name="网友", trust_tier=2)
    sink = QqReplySink(box, registry, "银狼")
    outbox_id = sink.submit_reply("qq:778", "我住在浦东新区那边")
    row = box.get(outbox_id)
    assert "浦东新区" not in row["payload"]["text"]
    assert any(h.startswith("主人信息:") for h in row["scrub_hits"])


def test_g28_empty_reply_not_submitted(box):
    sink = QqReplySink(box, ContactRegistry.__new__(ContactRegistry), "银狼")
    assert sink.submit_reply("qq:1", "   ") == 0
    assert box.count(STATUS_PENDING) == 0


# ── 端到端：outbox → 传输层 ───────────────────────────────────


def test_g24_approved_roundtrip_json(storage, box):
    """outbox 行能被 JSON 化（审核面板要把它塞进 UI 模型）。"""
    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "带表情 [sticker:smug]"})
    payload = json.dumps(box.get(outbox_id), ensure_ascii=False, default=str)
    assert "sticker:smug" in payload


# ── 断线期积压补偿（2026-10-30）────────────────────────────────
#
# 背景：主人发图那天，`outbox` 里四条主动消息从 00:35 躺到 02:52。写它们的
# 时候桥是断的，好友名单为空 ⇒ `is_friend()` 恒 False ⇒ pending；桥恢复后
# 没有任何环节回头重问。这三条守的就是"恢复时要补，但只补该补的"。


@pytest.fixture()
def friends_172(tmp_path):
    """把 172379699 放进好友缓存，用例结束清干净（模块级全局）。"""
    from src.services import qq_friends

    qq_friends.set_friends({"172379699"})
    try:
        yield "172379699"
    finally:
        qq_friends.clear()


def _replay_sink(box, storage):
    return QqReplySink(box, ContactRegistry(storage), "银狼",
                       full_auto_friends=True)


def test_g28d_replay_pending_approves_recent_row(box, storage, friends_172):
    """窗口内的 pending 在桥恢复后被补批准（不然她憋着的话永远发不出去）。"""
    sink = _replay_sink(box, storage)
    outbox_id = box.submit("qq:172379699", KIND_TEXT, {"text": "喂。吃饭那个提醒。"})
    assert box.get(outbox_id)["status"] == STATUS_PENDING

    assert sink.replay_pending() == 1

    row = box.get(outbox_id)
    assert row["status"] == STATUS_APPROVED
    assert row["approved_by"] == "auto:l2"


def test_g28d_replay_pending_skips_rows_older_than_window(box, storage, friends_172):
    """10-27 的「晚了三天」不该现在念出来 —— 补偿只补"刚才想说没说成"。"""
    sink = _replay_sink(box, storage)
    outbox_id = box.submit("qq:172379699", KIND_TEXT, {"text": "晚了三天，我刚看到。"})
    with box._conn() as conn:          # 直接把 ts 拨回三天前
        conn.execute("UPDATE outbox SET ts = ? WHERE id = ?",
                     ("2026-10-27T16:11:25", outbox_id))

    assert sink.replay_pending(max_age_hours=6.0) == 0
    assert box.get(outbox_id)["status"] == STATUS_PENDING


def test_g28d_replay_pending_limit_scans_oldest_first(box, storage, friends_172):
    """`Outbox.list` 是 `ORDER BY id` 升序 —— limit 太小时最新的行根本扫不到。

    首版 `limit=20` 就是这样：日志报"11 条已补批准"，而真正该发的四条
    （id 55~58）一条都没被看到。用例把这个语义钉住，免得有人再把 limit 调小。
    """
    sink = _replay_sink(box, storage)
    older = box.submit("qq:172379699", KIND_TEXT, {"text": "第一条"})
    newer = box.submit("qq:172379699", KIND_TEXT, {"text": "第二条"})

    assert sink.replay_pending(limit=1) == 1
    assert box.get(older)["status"] == STATUS_APPROVED
    assert box.get(newer)["status"] == STATUS_PENDING


def test_worker_restart_holds_uncertain_send_without_retry(box):
    row = box.submit("qq:1234", KIND_TEXT, {"text": "孤立队列"})
    assert box.approve(row, "owner")
    assert box.claim_next()["id"] == row
    assert box.recover_interrupted_sends() == 1
    assert box.get(row)["status"] == STATUS_FAILED
    assert "送达状态未知" in box.get(row)["error"]
    assert box.claim_next() is None
    assert box.recover_interrupted_sends() == 0


def test_reopened_queue_delivers_after_onebot_reconnect(tmp_path, monkeypatch):
    from websockets.asyncio.client import connect
    from src.services import qq_sender
    from src.services.qq_bridge import QqBridge, QqBridgeSettings
    from src.services.write_gate import WriteGate

    path = str(tmp_path / "recovery.db")
    before = Outbox(StorageService(path))
    interrupted = before.submit("qq:30303", KIND_TEXT, {"text": "unknown"})
    before.approve(interrupted, "fixture")
    assert before.claim_next()["id"] == interrupted
    waiting = before.submit("qq:30303", KIND_TEXT, {"text": "queued"})
    before.approve(waiting, "fixture")

    storage = StorageService(path)
    after = Outbox(storage)
    assert after.recover_interrupted_sends() == 1
    settings = QqBridgeSettings(enabled=True, persona="测试", listen_port=0, token="fixture")
    bridge = QqBridge(settings, WriteGate(storage), state_path=str(tmp_path / "bridge.json"))
    sender = QqSender(bridge, after, settings)
    monkeypatch.setattr(qq_sender, "delay_for", lambda *_: 0)

    async def scenario():
        await bridge.start()
        try:
            async with connect(f"ws://127.0.0.1:{bridge.port()}",
                               additional_headers={"Authorization": "Bearer fixture"}) as client:
                async def reply():
                    frame = json.loads(await client.recv())
                    assert frame["action"] == "send_private_msg"
                    assert frame["params"]["message"][0]["data"] == {"text": "queued"}
                    await client.send(json.dumps({
                        "status": "ok", "echo": frame["echo"], "data": {"message_id": 3}}))

                stats, _ = await asyncio.wait_for(
                    asyncio.gather(sender.send_approved(), reply()), 4)
                assert stats["sent"] == 1
                assert (await sender.send_approved())["sent"] == 0
        finally:
            await bridge.stop()

    asyncio.run(scenario())
    assert after.get(waiting)["status"] == STATUS_SENT
    assert after.get(interrupted)["status"] == STATUS_FAILED


def test_prune_deletes_only_old_terminal_rows(box):
    """清理只删「早就落幕」的行：老的 sent/failed 走，未发的活行一条不动。

    2026-12-10 实测 784 B/条 —— 一天 300 条就是 85 MB/年，这张表原本只增不减。
    变异：把 `statuses` 白名单过滤去掉 ⇒ 老 pending 被一起删 ⇒ 本用例红。
    """
    from datetime import datetime, timedelta

    old = (datetime.now() - timedelta(days=45)).isoformat(timespec="seconds")
    fresh = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")

    def _seed(ts, status):
        oid = box.submit("qq:1", "text", {"text": f"x-{ts}-{status}"})
        with box._conn() as conn:
            conn.execute("UPDATE outbox SET ts = ?, status = ? WHERE id = ?",
                         (ts, status, oid))
            conn.commit()
        return oid

    old_sent = _seed(old, STATUS_SENT)
    old_pending = _seed(old, STATUS_PENDING)      # 老但没发：删了就是丢消息
    fresh_sent = _seed(fresh, STATUS_SENT)
    old_failed = _seed(old, STATUS_FAILED)

    n = box.prune(keep_days=30)

    assert n == 2, f"该删 2 条（老 sent + 老 failed），实际 {n}"
    assert box.get(old_sent) is None
    assert box.get(old_failed) is None
    assert box.get(old_pending) is not None, "未发出的旧行被删了 —— 这是丢消息"
    assert box.get(fresh_sent) is not None, "1 天前的 sent 不该被删"


def test_prune_floor_and_illegal_status_are_harmless(box):
    """keep_days<=0 不删；就算调用方点名要删 pending，白名单也得挡住。

    变异：去掉 `if s in allowed` 那道过滤 ⇒ 这条 45 天前的 pending 会被删
    ⇒ 本用例红（清理变成丢消息）。
    """
    from datetime import datetime, timedelta

    old = (datetime.now() - timedelta(days=45)).isoformat(timespec="seconds")
    oid = box.submit("qq:1", "text", {"text": "老的活行"})
    with box._conn() as conn:
        conn.execute("UPDATE outbox SET ts = ? WHERE id = ?", (old, oid))
        conn.commit()

    assert box.prune(keep_days=0) == 0
    assert box.prune(keep_days=-5) == 0
    assert box.prune(keep_days=30, statuses=("pending", "bogus")) == 0
    assert box.get(oid) is not None, "pending 被清理删掉了 —— 这就是丢消息"


def test_claim_next_logs_when_accept_has_wrong_signature(box, caplog):
    """accept 签名写错必须留痕。

    2026-12-10 压测踩到：传成单参 lambda，300 条全卡在 approved、claim_next
    永远返回 None，日志里一个字都没有 —— 现场只能靠猜。
    变异：把 warning 换成 pass/continue 静默 ⇒ 本用例红。
    """
    import logging

    oid = box.submit("qq:1", "text", {"text": "hi"})
    box.approve(oid, "owner")

    with caplog.at_level(logging.WARNING):
        got = box.claim_next(accept=lambda only_one_arg: True)

    assert got is None, "签名错的 accept 不该误认领任何行"
    assert any("accept" in r.getMessage() for r in caplog.records), \
        "accept 抛异常时没有任何 WARNING —— 整队列卡死且静默"
