# -*- coding: utf-8 -*-
"""好感度够了主动找别人门禁（2026-10-27）

用户定调：亲密度 >= 60、QQ 好友，达到就自动发；但仍受频控/隐私/去重约束。

  P-1  候选：好友 + 亲密度 >=60 + 非群/非主人/非 hostile
  P-2  fail closed：好友名单没拉到 → 一个候选都没有
  P-3  每人 24h 冷却
  P-4  解析：TARGET/TEXT；SKIP/非法/渠道标记/超长一律不发
  P-5  发送走 outbox 且 approved_by=auto:relation；台账记 outbox_id
  P-6  主人硬边界字面量命中 → 整条不发
  P-7  due：主人主动 30 分钟内不抢话；每天 3 条、间隔 60 分钟
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from src.services import proactive_peers as pp
from src.services.proactive_system import ProactiveSystem
from src.services.contact_registry import ContactRegistry
from src.services.outbox import Outbox
from src.services.qq_sender import QqReplySink
from src.services.storage_service import StorageService
from src.services.relationship_stage import RelationshipStage

NOW = datetime(2026, 10, 27, 15, 0)


class _API:
    def __init__(self, reply="TARGET: 1\nTEXT: 好久没聊了，最近怎么样"):
        self.reply = reply
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append(messages)
        return self.reply


class _PM:
    def get_persona(self, name):
        return SimpleNamespace(system_prompt="银狼是个嘴硬的游戏少女")


class _Proactive(ProactiveSystem):
    def __init__(self, last=None):
        super().__init__("银狼")
        self._last = last

    def last_proactive_at(self):
        return self._last


class _Sim:
    def __init__(self, events=None, new=False):
        self.events = events or []
        self._new = new

    def recent_events(self, within_hours=12.0, limit=3, now=None):
        return self.events[-limit:]

    def has_event_since(self, since, now=None):
        return self._new


class _Mood:
    mood = "calm"
    valence = 0.1


class _Sink:
    def __init__(self):
        self.calls = []
        self.next_id = 42

    def submit_reply(self, contact_id, text, approved_by=""):
        self.calls.append((contact_id, text, approved_by))
        return self.next_id


class _CM:
    def __init__(self, storage, api=None, last_proactive=None, new_event=False,
                 sink=None):
        self.storage = storage
        self.api_client = api or _API()
        self.persona_manager = _PM()
        self._proactive = _Proactive(last_proactive)
        self._sim = _Sim(new=new_event)
        self._sink = sink or _Sink()

    def _get_proactive(self, persona):
        return self._proactive

    def _get_life_sim(self, persona):
        return self._sim

    def _get_mood_engine(self, persona):
        return _Mood()

    def get_qq_reply_sink(self):
        return self._sink

    def _build_session(self, persona, contact_id=None):
        from src.models.chat_message import ChatSession
        sess = ChatSession(id=f"sess-{contact_id}", title="", persona_id=persona,
                           metadata={"contact_id": contact_id})
        self.storage.save_session(sess)
        return sess


@pytest.fixture(autouse=True)
def _isolate_data(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.relationship_stage.data_root", lambda: tmp_path)
    monkeypatch.setattr("src.services.proactive_system.data_root", lambda: tmp_path)
    monkeypatch.setattr("src.services.proactive_peers.data_root", lambda: tmp_path)
    monkeypatch.setattr("src.services.owner_facts.data_root", lambda: tmp_path)
    monkeypatch.setattr("src.services.qq_sender.OwnerFacts", _NoFacts, raising=False)
    from src.services import qq_friends
    qq_friends.set_friends(["20001", "20002", "20003"])
    yield
    qq_friends.clear()


class _NoFacts:
    def __init__(self, *a, **k):
        pass

    def scrub_facts(self):
        return []


def _seed(storage, tmp_path):
    reg = ContactRegistry(storage)
    for uin, name, tier, met in [
        ("20001", "阿明", 2, "direct"),
        ("20002", "小红", 2, "direct"),
        ("20003", "敌意的人", 3, "direct"),
    ]:
        reg.upsert(f"qq:{uin}", persona_id="银狼", platform="qq",
                   external_id=uin, display_name=name, trust_tier=tier,
                   met_via=met, last_seen="2026-10-20T10:00:00")
    reg.upsert("qq:group:7", persona_id="银狼", platform="qq",
               external_id="group:7", display_name="群", trust_tier=2,
               met_via="direct")
    reg.ensure_owner("银狼")
    RelationshipStage("银狼", contact_id="qq:20001").add_intimacy(60)
    RelationshipStage("银狼", contact_id="qq:20002").add_intimacy(59)
    RelationshipStage("银狼", contact_id="qq:20003").add_intimacy(90)
    RelationshipStage("银狼", contact_id="qq:group:7").add_intimacy(90)
    return reg


def _targets(storage, tmp_path, ledger=None, friend_check=None):
    reg = _seed(storage, tmp_path)
    return pp.select_targets(
        reg, "银狼", owner_uin="99999", min_intimacy=60,
        limit=5, cooldown_hours=24, ledger=ledger or {}, now=NOW,
        friend_check=friend_check or (lambda uin: True))


def test_p1_candidates_friend_and_threshold(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    got = _targets(st, tmp_path)
    assert [t.uin for t in got] == ["20001"]


def test_p2_friend_list_fail_closed(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    assert _targets(st, tmp_path, friend_check=lambda uin: False) == []


def test_p3_per_contact_cooldown(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    ledger = {"last_by_contact": {"qq:20001": (NOW - timedelta(hours=1)).isoformat()}}
    assert _targets(st, tmp_path, ledger=ledger) == []


def test_p4_parse_reply():
    assert pp.parse_peer_reply("TARGET: 1\nTEXT: 在吗", 2) == (1, "在吗")
    assert pp.parse_peer_reply("TARGET: SKIP\nTEXT: ", 2) == (None, "")
    assert pp.parse_peer_reply("TARGET: 9\nTEXT: x", 2) == (None, "")
    assert pp.parse_peer_reply("TARGET: 1\nTEXT: [给群：x]", 2) == (None, "")
    assert pp.parse_peer_reply("TARGET: 1\nTEXT: " + "字" * 201, 2) == (None, "")


def test_p5_fire_sends_auto_relation_and_records_outbox(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = _seed(st, tmp_path)
    api = _API()
    sink = _Sink()
    cm = _CM(st, api=api, sink=sink)
    p = pp.PeerProactive(
        SimpleNamespace(persona="银狼", owner_uin="99999"), cm,
        bridge=SimpleNamespace(connections=1), config={"enabled": True},
        registry=reg, path=tmp_path / "银狼_peer_proactive.json")
    assert p.due(NOW) is True
    rec = asyncio.run(p.fire(NOW))
    assert rec and rec["outbox_id"] == 42
    assert sink.calls == [("qq:20001", "好久没聊了，最近怎么样", "auto:relation")]
    data = json.loads((tmp_path / "银狼_peer_proactive.json").read_text(encoding="utf-8"))
    assert data["sent"][0]["outbox_id"] == 42
    assert data["last_by_contact"]["qq:20001"]
    # 这条主动消息必须进"与那个人的会话"，否则对方回复时她接不上
    sess = st.load_latest_session_by_persona("银狼", contact_id="qq:20001")
    assert sess is not None
    assert [m.content for m in sess.messages][-1] == "好久没聊了，最近怎么样"
    assert sess.messages[-1].metadata.get("proactive") is True


def test_p6_owner_fact_hit_drops_message(tmp_path, monkeypatch):
    class _Facts:
        def __init__(self, *a, **k):
            pass

        def scrub_facts(self):
            return ["秘密地址"]

    monkeypatch.setattr("src.services.owner_facts.OwnerFacts", _Facts)
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = _seed(st, tmp_path)
    sink = _Sink()
    cm = _CM(st, api=_API("TARGET: 1\nTEXT: 你家秘密地址在哪"), sink=sink)
    p = pp.PeerProactive(
        SimpleNamespace(persona="银狼", owner_uin="99999"), cm,
        bridge=SimpleNamespace(connections=1), config={"enabled": True},
        registry=reg, path=tmp_path / "银狼_peer_proactive.json")
    assert asyncio.run(p.fire(NOW)) is None
    assert sink.calls == []


def test_p7_due_respects_owner_recent_and_daily_cap(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = _seed(st, tmp_path)
    cm = _CM(st, last_proactive=NOW - timedelta(minutes=10))
    p = pp.PeerProactive(
        SimpleNamespace(persona="银狼", owner_uin="99999"), cm,
        bridge=SimpleNamespace(connections=1), config={"enabled": True},
        registry=reg, path=tmp_path / "银狼_peer_proactive.json")
    assert p.due(NOW) is False, "主人刚被主动找过，别抢话"

    cm._proactive = _Proactive(last=None)
    ledger = {"sent": [{"ts": NOW.replace(hour=h).isoformat()} for h in (9, 10, 11)]}
    (tmp_path / "银狼_peer_proactive.json").write_text(
        json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
    assert p.due(NOW) is False, "每天 3 条上限"


def test_p8_sink_approved_by_relation(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = ContactRegistry(st)
    reg.upsert("qq:20001", persona_id="银狼", platform="qq",
               external_id="20001", display_name="阿明", trust_tier=2)
    sink = QqReplySink(Outbox(st), reg, "银狼")
    oid = sink.submit_reply("qq:20001", "在吗", approved_by="auto:relation")
    assert oid > 0
    row = Outbox(st).list_auto(limit=5)[0]
    assert row["status"] == "approved"
    assert row["approved_by"] == "auto:relation"


def _peer_with_budget(tmp_path, sink=None, api=None):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = _seed(st, tmp_path)
    cm = _CM(st, sink=sink, api=api)
    p = pp.PeerProactive(
        SimpleNamespace(persona="银狼", owner_uin="99999"), cm,
        bridge=SimpleNamespace(connections=1), registry=reg,
        path=tmp_path / "银狼_peer_proactive.json")
    return p, cm


@pytest.mark.parametrize("raises", [False, True])
def test_peer_failed_enqueue_returns_shared_slot(tmp_path, monkeypatch, raises):
    monkeypatch.setattr("src.services.proactive_system._TOTAL_DAILY_CAP", 1)
    p, cm = _peer_with_budget(tmp_path)
    cm._sink.next_id = None
    if raises:
        def fail(*a, **kw):
            raise RuntimeError("queue offline")
        cm._sink.submit_reply = fail
    assert asyncio.run(p.fire(NOW)) is None
    cm._sink = _Sink()
    assert asyncio.run(p.fire(NOW))["outbox_id"] == 42
    assert not cm._proactive.claim_outbound_slot(NOW)


def test_peer_two_drafts_only_one_enqueued(tmp_path):
    class Parallel(_API):
        async def chat(self, messages, persona):
            await asyncio.sleep(0)
            return "TARGET: 1\nTEXT: 好久不见"
    p, cm = _peer_with_budget(tmp_path, api=Parallel())
    async def run():
        return await asyncio.gather(p.fire(NOW), p.fire(NOW))
    assert sum(bool(x) for x in asyncio.run(run())) == 1
    assert len(cm._sink.calls) == 1


def test_peer_denied_when_owner_has_taken_last_slot(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.proactive_system._TOTAL_DAILY_CAP", 1)
    p, cm = _peer_with_budget(tmp_path)
    cm._proactive.ack_proactive({"delivery_id": "owner"}, sent_at=NOW - timedelta(hours=2))
    assert asyncio.run(p.fire(NOW)) is None
    assert cm._sink.calls == []


def test_peer_count_and_shared_slots_roll_over_together():
    sent = [{"ts": "2026-10-27T23:00:00"}, {"ts": "2026-10-28T02:00:00"}]
    assert pp._today_count(sent, datetime(2026, 10, 28, 3, 59)) == 2
    assert pp._today_count(sent, datetime(2026, 10, 28, 4)) == 0
