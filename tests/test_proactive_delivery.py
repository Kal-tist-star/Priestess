"""跨日跟进、桌面与 QQ 争用，以及真实 outbox 的投递确认。"""
import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from types import SimpleNamespace

import pytest

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatMessage, ChatSession
from src.services import episodic_memory, proactive_system, qq_sender
from src.services.contact_registry import ContactRegistry
from src.services.outbox import Outbox
from src.services.proactive_qq import ProactiveQq
from src.services.storage_service import StorageService


PERSONA = "普瑞赛斯"
MONDAY = datetime(2026, 11, 2, 9)


@pytest.fixture
def state(tmp_path, monkeypatch):
    for module in (episodic_memory, proactive_system):
        monkeypatch.setattr(module, "data_root", lambda: tmp_path)
    monkeypatch.setattr(qq_sender, "delay_for", lambda *args: 0)
    def make():
        memory = episodic_memory.EpisodicMemory(PERSONA)
        return proactive_system.ProactiveSystem(PERSONA, episodic_memory=memory)
    return make


def test_followup_refresh_after_atomic_replace_with_same_mtime(state):
    desktop, qq = state(), state()
    memory = desktop._episodic
    now = datetime.now()
    memory.observe_follow_up("我明天面试，最怕开场卡住", now)
    path = memory._persistence_path
    timestamp = int(now.timestamp())
    os.utime(path, (timestamp, timestamp))
    assert qq._check_follow_up(now + timedelta(days=3))
    memory.observe_follow_up("又延期了", now + timedelta(hours=1))
    os.utime(path, (timestamp, timestamp))
    assert not qq._check_follow_up(now + timedelta(days=3))


def test_reschedule_and_unknown_time_propagate_across_instances(state):
    desktop, qq = state(), state()
    memory = desktop._episodic
    memory.observe_follow_up("我周三面试，最怕开场卡住", MONDAY)
    old = qq._check_follow_up(MONDAY + timedelta(days=3))
    assert "开场" in old["content"]
    memory.observe_follow_up("改周五了", MONDAY + timedelta(days=1))
    assert not qq.topic_current(old)
    assert not qq._check_follow_up(MONDAY + timedelta(days=3))
    assert qq._check_follow_up(MONDAY + timedelta(days=5))
    memory.observe_follow_up("又延期了", MONDAY + timedelta(days=3))
    assert not qq._check_follow_up(MONDAY + timedelta(days=10))


@pytest.mark.parametrize("update", ["面试过了！", "这事先别问了", "改周五了"])
def test_queued_followup_revalidated_before_channel_send(state, tmp_path, update):
    first, other = state(), state()
    first._episodic.observe_follow_up("我周三面试，怕开场卡住", MONDAY)
    topic = first._check_follow_up(MONDAY + timedelta(days=3))
    topic.update(delivery_id="queued", previous_delivery=None, created_at=datetime.now().isoformat())
    assert first.reserve(topic) and first.queue_delivery(topic)
    box, sink, sender, calls = make_channel(tmp_path, other)
    row = sink.submit_reply("qq:123", topic["content"], approved_by="owner", proactive=topic)
    other._episodic.observe_follow_up(update, MONDAY + timedelta(days=2))
    assert asyncio.run(sender.send_approved())["expired"] == 1
    assert box.get(row)["status"] == "stale"
    assert not calls and first.last_proactive_at() is None


def test_same_persona_two_instances_can_only_reserve_once(state):
    a, b = state(), state()
    for pro in (a, b):
        pro._check_share = lambda now: {"content": "见到只猫", "type": "分享"}
    candidates = [a.check(), b.check()]
    assert a.last_proactive_at() is None
    barrier = Barrier(2)
    def compete(pro, topic):
        barrier.wait()
        return pro.reserve(topic)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(compete, (a, b), candidates))
    assert sorted(results) == [False, True]
    chosen = candidates[results.index(True)]
    a.ack_proactive(chosen)
    b.ack_proactive(chosen)
    assert len(state()._data["sent_at"]) == 1


def make_channel(tmp_path, tracker):
    storage = StorageService(db_path=str(tmp_path / "test.db"))
    box = Outbox(storage)
    sink = qq_sender.QqReplySink(box, ContactRegistry(storage), PERSONA, auto_approve_uins=["123"])
    calls = []
    async def send(action, params):
        calls.append(params)
        return {"message_id": len(calls)}
    sender = qq_sender.QqSender(SimpleNamespace(call_action=send), box,
                                SimpleNamespace(persona=PERSONA), proactive_for=lambda persona: tracker)
    return box, sink, sender, calls


def test_qq_retry_restart_and_multiple_bubbles(state, tmp_path):
    pro = state()
    box, sink, sender, calls = make_channel(tmp_path, pro)
    seen = []
    def choose(now):
        seen.append(now)
        return {"content": "见到只猫", "type": "分享"}
    pro._check_share = choose
    cm = SimpleNamespace(current_session=SimpleNamespace(persona_id=PERSONA),
                         _get_proactive=lambda p: pro, get_qq_reply_sink=lambda p: sink)
    qq = ProactiveQq(SimpleNamespace(persona=PERSONA, owner_uin="123"), cm)
    async def compose(persona, topic, now):
        return "看到只猫。\n它在晒太阳。", ""
    qq._compose = compose
    assert qq.due() and asyncio.run(qq.fire()) == "qq:123"
    assert len(seen) == 1 and pro.last_proactive_at() is None
    rows = box.list(status="approved")
    assert len(rows) == 2
    real_send = sender._bridge.call_action
    async def broken(*args):
        raise OSError("断网")
    sender._bridge.call_action = broken
    assert asyncio.run(sender.send_approved())["failed"] == 1
    assert pro.last_proactive_at() is None
    sender._bridge.call_action = real_send
    # 模拟渠道已确认、历史已提交，记账前本进程失去连接。
    real_ack = pro.ack_proactive
    def crash(*args, **kwargs):
        raise OSError("记账中断")
    pro.ack_proactive = crash
    with pytest.raises(OSError, match="记账中断"):
        asyncio.run(sender.send_approved())
    pro.ack_proactive = real_ack
    fresh = qq_sender.QqSender(sender._bridge, box, sender._settings, proactive_for=lambda p: state())
    assert asyncio.run(fresh.send_approved())["sent"] == 1
    assert len(calls) == 2 and not box.pending_proactive_receipts(PERSONA)
    persisted = state()
    assert persisted._unanswered_streak == 1 and len(persisted._data["sent_at"]) == 1
    history = box._storage.load_latest_session_by_persona(PERSONA, contact_id=f"owner:{PERSONA}")
    assert [m.content for m in history.messages] == ["看到只猫。", "它在晒太阳。"]


def test_only_owner_inbound_resets_contact_and_updates_event(state):
    pro = state()
    pro._unanswered_streak = 2
    pro._save()
    cm = ChatManager.__new__(ChatManager)
    cm._get_proactive = lambda who: pro
    cm._get_episodic = lambda who: pro._episodic
    session = ChatSession(id="one", title="", persona_id=PERSONA)
    for cid, group in (("qq:2", False), ("qq:group:3", True)):
        msg = ChatMessage("user", "周五面试", metadata={"contact_id": cid, "is_group": group})
        cm.accept_user_message(session, msg, True)
    assert pro._unanswered_streak == 2 and not pro._episodic._episodes
    msg = ChatMessage("user", "周五面试", metadata={"contact_id": f"owner:{PERSONA}"})
    cm.accept_user_message(session, msg, True)
    assert pro._unanswered_streak == 0 and pro._episodic._episodes[0].follow_up_topic == "面试"


def test_old_records_and_ambiguous_or_unrelated_updates(state):
    memory = state()._episodic
    old = episodic_memory.Episode.from_dict({"timestamp": MONDAY.isoformat(), "user_msg": "准备考试",
                                              "tags": ["准备"], "follow_up_resolved": True})
    memory._episodes.append(old)
    memory._save()
    memory.observe_follow_up("我周三面试", MONDAY)
    memory.observe_follow_up("周四答辩", MONDAY)
    memory.observe_follow_up("过了！", MONDAY)
    memory.observe_follow_up("别问我密码", MONDAY)
    memory.observe_follow_up("作业改周五交", MONDAY)
    memory.observe_follow_up("明天提醒我准备考试", MONDAY)
    fresh = state()._episodic
    assert {e.follow_up_topic for e in fresh.get_follow_ups(MONDAY + timedelta(days=6))} == {"面试", "答辩"}
    memory.observe_follow_up("面试过了！", MONDAY)
    assert [e.follow_up_topic for e in fresh.get_follow_ups(MONDAY + timedelta(days=6))] == ["答辩"]


def test_desktop_delivery_and_storage_failure(state):
    from src.gui.message_flow import MessageFlowMixin
    pro = state()
    pro._check_share = lambda now: {"content": "路上看到只猫", "type": "分享"}
    session = ChatSession(id="desktop", title="", persona_id=PERSONA)
    storage = SimpleNamespace(add_message=lambda *args: False)
    cm = SimpleNamespace(current_session=session, check_proactive=pro.check,
                         _get_proactive=lambda who: pro, storage=storage)
    displayed = []
    window = SimpleNamespace(chat_manager=cm, chat_view=SimpleNamespace(display_ai_response=displayed.append))
    MessageFlowMixin._check_proactive(window)
    assert not displayed and not session.messages and pro.last_proactive_at() is None
    storage.add_message = lambda *args: True
    MessageFlowMixin._check_proactive(window)
    assert displayed == ["路上看到只猫"] and session.messages[0].content == displayed[0]
    assert pro._unanswered_streak == 1


def test_missing_channel_receipt_does_not_count_or_automatically_resend(state, tmp_path):
    pro = state()
    pro._check_share = lambda now: {"content": "见到只猫", "type": "分享"}
    topic = pro.check()
    assert pro.reserve(topic) and pro.queue_delivery(topic)
    box, sink, sender, calls = make_channel(tmp_path, pro)
    row = sink.submit_reply("qq:123", topic["content"], approved_by="owner", proactive=topic)
    async def unconfirmed(action, params):
        calls.append(params)
        return {}
    sender._bridge.call_action = unconfirmed
    assert asyncio.run(sender.send_approved())["failed"] == 1
    assert box.get(row)["status"] == "failed" and pro.last_proactive_at() is None
    assert asyncio.run(sender.send_approved())["sent"] == 0 and len(calls) == 1


def test_received_question_and_user_outcome_are_separate(state):
    pro = state()
    pro._episodic.observe_follow_up("我周三面试", MONDAY)
    candidate = pro._check_follow_up(MONDAY + timedelta(days=4))
    candidate.update(delivery_id="asked", previous_delivery=None, created_at=datetime.now().isoformat())
    assert pro.reserve(candidate)
    pro.ack_proactive(candidate)
    memory = state()._episodic
    episode = memory._episodes[0]
    assert episode.follow_up_asked and not episode.follow_up_resolved
    assert not memory.get_follow_ups(MONDAY + timedelta(days=5))
    memory.observe_follow_up("过了！", MONDAY + timedelta(days=5), previous="面试怎么样？")
    assert state()._episodic._episodes[0].follow_up_resolved


def test_interview_result_requires_topic_and_handles_thanks(state):
    memory = state()._episodic
    memory.observe_follow_up("我周三面试", MONDAY)
    memory.observe_follow_up("过了！", MONDAY, previous="这关打得怎么样？")
    assert not memory._episodes[0].follow_up_resolved
    memory.observe_follow_up("面试过了！谢谢你陪我练开场。", MONDAY)
    memory.observe_follow_up("我周三面试", MONDAY)
    assert len(memory._episodes) == 1 and memory._episodes[0].follow_up_resolved


def test_greeting_day_persisted_and_new_input_invalidates_draft(state):
    pro = state()
    now = datetime.now()
    ticket = {"delivery_id":"morning", "previous_delivery":None, "type":"早安",
              "created_at":now.isoformat()}
    assert pro.reserve(ticket)
    pro.note_user_reply(now=now + timedelta(seconds=1))
    assert not pro.can_deliver(ticket) and not pro.reserve(ticket)
    pro.ack_proactive(ticket, sent_at=now)
    other = state()
    assert not other._period_available(ticket, now + timedelta(minutes=5))
    assert other._period_available(ticket, now + timedelta(days=1))


def test_cross_day_concern_uses_owner_ledger_and_forget_rules(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    from src.models.emotion_state import EmotionState
    from src.services import episodic_memory
    from src.services.affective import care_window, pending_concerns, reply_affect

    monkeypatch.setattr(episodic_memory, "data_root", lambda: tmp_path)
    start = datetime(2026, 12, 8, 11)
    owner = episodic_memory.EpisodicMemory("大肥鱼")
    owner.observe_follow_up("我有点担心面试", start, submission_id="a")
    owner.observe_follow_up("我有点担心面试", start, submission_id="a")
    restarted = episodic_memory.EpisodicMemory("大肥鱼")
    tomorrow = start + timedelta(days=1)
    pending = pending_concerns(restarted, now=tomorrow)
    assert [ep.follow_up_topic for ep in pending] == ["面试"]
    assert restarted.get_follow_ups(tomorrow) == []
    assert pending_concerns(episodic_memory.EpisodicMemory("大肥鱼", "qq:23"), now=tomorrow) == []
    assert reply_affect(EmotionState(valence=-0.2), "chat", "calm", pending).gentle
    assert not reply_affect(EmotionState(valence=-0.2), "chat", "calm").gentle
    forgotten = {"message_time": start.isoformat(), "user_text": "我有点担心面试", "reply_text": ""}
    assert pending_concerns(restarted, [forgotten], tomorrow) == []
    restarted.observe_follow_up("今天上午面试", tomorrow, submission_id="b")
    assert care_window(restarted, now=tomorrow.replace(hour=12, minute=45))
    restarted.observe_follow_up("面试通过了", tomorrow.replace(hour=13))
    assert pending_concerns(restarted, now=tomorrow.replace(hour=13)) == []


def test_owner_cap_blocks_stale_drafts_and_resets_at_four(state):
    pro = state()
    now = datetime.now()
    ticket = dict(delivery_id="new", previous_delivery="7", type="分享", created_at=now.isoformat())
    for i in range(8):
        pro.ack_proactive({"delivery_id": str(i)}, owner=False, sent_at=now)
    assert pro._daily_cap() == 8
    assert not state().reserve(ticket)
    assert pro._sent_today(now) == 8
    next_day = (now + timedelta(hours=20)).replace(hour=4, minute=0, second=0)
    assert pro._sent_today(next_day) == 0
    assert pro._sent_today(next_day - timedelta(minutes=1)) == 8


def test_shared_slots_honor_pending_rollback_and_duplicate_receipt(state, monkeypatch):
    monkeypatch.setattr(proactive_system, "_TOTAL_DAILY_CAP", 2)
    pro, other = state(), state()
    now = datetime.now()
    owner = dict(delivery_id="one", previous_delivery=None, type="分享", created_at=now.isoformat())
    assert pro.reserve(owner)
    key = other.claim_outbound_slot(now)
    assert key and not state().claim_outbound_slot(now)
    other.release_outbound_slot(key)
    other.release_outbound_slot(key)
    pro.ack_proactive(owner)
    other.ack_proactive(owner)
    assert state().claim_outbound_slot(now)
    assert not pro.claim_outbound_slot(now)
    assert not state().reserve(dict(owner, delivery_id="two", previous_delivery="one"))
    assert state().claim_outbound_slot(now + timedelta(days=1))


def test_shared_slot_race(state, monkeypatch):
    monkeypatch.setattr(proactive_system, "_TOTAL_DAILY_CAP", 1)
    now = datetime.now()
    copies = [state() for _ in range(6)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda p: p.claim_outbound_slot(now), copies))
    assert sum(bool(r) for r in results) == 1


def test_user_scheduled_deliveries_bypass_full_budget(state, monkeypatch):
    from src.services import future_tasks, reminders
    from src.services.core_host import CoreRuntime

    pro = state()
    monkeypatch.setattr(proactive_system, "_TOTAL_DAILY_CAP", 1)
    assert pro.claim_outbound_slot() and not pro.claim_outbound_slot()
    sent, marked = [], []
    sink = SimpleNamespace(submit_reply=lambda cid, text: sent.append((cid, text)))
    cm = SimpleNamespace(api_client=None, persona_manager=None, storage=object(),
                         get_qq_reply_sink=lambda: sink, _get_proactive=lambda _: pro)
    core = SimpleNamespace(stack=SimpleNamespace(chat_manager=cm, persona_names=[PERSONA],
                                                settings=SimpleNamespace(owner_uin="123")))

    async def remind(api, pm, persona, handle):
        handle({}, "提醒")

    async def scheduled(storage, execute):
        pass

    jobs = SimpleNamespace(pending_qq=lambda: [{"run_id": 42}], mark_qq_delivered=marked.append)
    monkeypatch.setenv("PURESIS_REMINDER", "1")
    monkeypatch.setenv("PURESIS_FUTURE_TASK", "1")
    monkeypatch.setattr(reminders, "run_due", remind)
    monkeypatch.setattr(future_tasks, "run_due", scheduled)
    monkeypatch.setattr(future_tasks, "FutureTasks", lambda _: jobs)
    monkeypatch.setattr(future_tasks, "format_run", lambda _: "任务完成")
    asyncio.run(CoreRuntime.reminder_tick(core))
    asyncio.run(CoreRuntime.future_task_tick(core))
    assert sent == [("qq:123", "提醒"), ("qq:123", "任务完成")]
    assert marked == [42]
    assert not pro.claim_outbound_slot()


def test_peer_slots_do_not_increment_owner_streak_or_survive_cutoff(state):
    pro = state()
    now = MONDAY.replace(hour=3, minute=59)
    assert all(pro.claim_outbound_slot(now) for _ in range(3))
    assert not state().claim_outbound_slot(now)
    assert state()._unanswered_streak == 0 and state()._sent_today(now) == 0
    assert state().claim_outbound_slot(now + timedelta(minutes=1))
