"""B4 语音消息：门禁（2026-10-23）。

三条边界，各一组用例：

1. **该发才发**：两小时内有没分享过的生活事件，或 `|valence| >= 0.5`；
   同一个联系人 30 分钟内最多一条。语音太占注意力，每条都发会从「有性格」
   变成「烦人」。
2. **合成失败必须补投文字**：文字在生成阶段就被 sink 拦下来了（改签成语音），
   合成失败不补投 = 这条回复凭空消失。
3. **隐私闸命中整条不发**：音频没法打码，`scrub_outgoing` 认为原文要改时
   `submit_voice` 返回 0，由调用方回退成文字。
"""

from __future__ import annotations

import asyncio

import pytest

from src.services.contact_registry import ContactRegistry
from src.services.outbox import KIND_TEXT, KIND_VOICE, Outbox
from src.services.qq_bridge import QqBridgeSettings
from src.services.qq_responder import QqResponder
from src.services.qq_sender import QqReplySink
from src.services.storage_service import StorageService


def _run(coro):
    return asyncio.run(coro)


def _settings(**kw):
    base = dict(
        enabled=True, token="t0ken", persona="银狼",
        self_uin="10000", owner_uin="99999", mode="L0",
        merge_window_s=0.0,
    )
    base.update(kw)
    return QqBridgeSettings(**base)


class _Sim:
    def __init__(self, events=()):
        self._events = list(events)

    def unshared_event(self, within_hours=6.0, now=None):
        return self._events[0] if self._events else None


class _Mood:
    def __init__(self, valence=0.0):
        self.valence = valence


class _FakeCM:
    """只实现 responder 用到的方法，`get_ai_response` 仿真真实现的投递。"""

    def __init__(self, storage, reply="行，知道了"):
        self.storage = storage
        self.reply = reply
        self.sink = QqReplySink(Outbox(storage), ContactRegistry(storage), "银狼")
        self.sim = _Sim()
        self.mood = _Mood()
        self._scope = None

    def switch_persona(self, persona_name, contact_id=None):
        self._scope = contact_id

    def add_user_message(self, content, contact_id=None, trust_tier=None, **extra):
        return None

    async def get_ai_response(self):
        from types import SimpleNamespace
        if self._scope and str(self._scope).startswith("qq:"):
            self.sink.submit_reply(self._scope, self.reply)
        return SimpleNamespace(content=self.reply, metadata={})

    def get_qq_reply_sink(self, persona=None):
        return self.sink

    def _get_life_sim(self, persona):
        return self.sim

    def _get_mood_engine(self, persona):
        return self.mood


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def voice_on(monkeypatch):
    """语音服务可用 + 合成成功，除用例自己覆盖的部分。"""
    monkeypatch.setattr("src.services.qq_responder.is_available", lambda: True)
    monkeypatch.setattr(
        "src.services.qq_responder.synthesize_text",
        lambda text, persona: "/tmp/a.wav",
    )


def _items(storage):
    return Outbox(storage).list(status="pending", limit=50)


def test_voice_goes_out_when_life_event_exists(storage, voice_on):
    cm = _FakeCM(storage)
    cm.sim = _Sim([{"event_id": "ev1", "ts": "2026-10-23T10:00:00"}])
    r = QqResponder(_settings(), cm)
    out = _run(r.handle({"text": "在干嘛", "is_group": False}, "qq:20001"))
    assert out == "行，知道了"
    items = _items(storage)
    kinds = [it["kind"] for it in items]
    assert kinds == [KIND_VOICE], f"生活事件在 2h 内应发语音，实际 {kinds}"
    assert items[0]["payload"]["path"] == "/tmp/a.wav"
    assert items[0]["payload"]["text"] == "行，知道了"
    assert r.stats["voice"] == 1


def test_voice_goes_out_when_mood_is_strong(storage, voice_on):
    cm = _FakeCM(storage)
    cm.mood = _Mood(valence=-0.7)
    r = QqResponder(_settings(), cm)
    _run(r.handle({"text": "烦死了", "is_group": False}, "qq:20001"))
    kinds = [it["kind"] for it in _items(storage)]
    assert kinds == [KIND_VOICE]


def test_voice_skipped_when_service_down(storage, monkeypatch):
    monkeypatch.setattr("src.services.qq_responder.is_available", lambda: False)
    # 合成这条路给成"成功"：若探活失效、真进了语音分支，就会投出 KIND_VOICE，
    # 用例才抓得住 —— 否则合成失败也会回退文字，探活坏掉也测不出来。
    monkeypatch.setattr(
        "src.services.qq_responder.synthesize_text",
        lambda text, persona: "/tmp/a.wav",
    )
    cm = _FakeCM(storage)
    cm.mood = _Mood(valence=0.9)
    r = QqResponder(_settings(), cm)
    _run(r.handle({"text": "在吗", "is_group": False}, "qq:20001"))
    kinds = [it["kind"] for it in _items(storage)]
    assert kinds == [KIND_TEXT], "服务不可用时必须退回文字，不能丢消息"


def test_voice_falls_back_to_text_when_synthesis_fails(storage, monkeypatch):
    monkeypatch.setattr("src.services.qq_responder.is_available", lambda: True)
    monkeypatch.setattr(
        "src.services.qq_responder.synthesize_text", lambda text, persona: None
    )
    cm = _FakeCM(storage)
    cm.mood = _Mood(valence=0.9)
    r = QqResponder(_settings(), cm)
    out = _run(r.handle({"text": "在吗", "is_group": False}, "qq:20001"))
    assert out == "行，知道了"
    items = _items(storage)
    assert [it["kind"] for it in items] == [KIND_TEXT], "合成失败必须补投文字"
    assert items[0]["payload"]["text"] == "行，知道了"
    assert r.stats["voice"] == 0


def test_voice_rate_limited_per_contact(storage, voice_on):
    cm = _FakeCM(storage)
    cm.mood = _Mood(valence=0.9)
    r = QqResponder(_settings(), cm)
    _run(r.handle({"text": "第一条", "is_group": False}, "qq:20001"))
    _run(r.handle({"text": "第二条", "is_group": False}, "qq:20001"))
    kinds = [it["kind"] for it in _items(storage)]
    assert kinds == [KIND_VOICE, KIND_TEXT], (
        f"30 分钟内同一个人只该有一条语音，实际 {kinds}"
    )
    assert r.stats["voice"] == 1


def test_submit_voice_refuses_when_scrub_hits(storage, monkeypatch):
    monkeypatch.setattr(
        "src.services.source_trust.scrub_outgoing",
        lambda text, contact, owner_facts=None: ("打码后的句子", ["hit"]),
    )
    sink = QqReplySink(Outbox(storage), ContactRegistry(storage), "银狼")
    outbox_id = sink.submit_voice("qq:20001", "原始句子", "/tmp/a.wav")
    assert outbox_id == 0, "隐私闸命中时整条语音不发（音频没法打码）"
    assert _items(storage) == []


def test_submit_voice_without_path_is_noop(storage):
    sink = QqReplySink(Outbox(storage), ContactRegistry(storage), "银狼")
    assert sink.submit_voice("qq:20001", "有话说", "") == 0
    assert _items(storage) == []


def test_voice_request_only_consumes_once(storage, voice_on):
    cm = _FakeCM(storage)
    cm.mood = _Mood(valence=0.9)
    r = QqResponder(_settings(), cm)
    _run(r.handle({"text": "一", "is_group": False}, "qq:20001"))
    assert cm.sink.take_voice_text() is None, "语音文本只能被取走一次"
    _run(r.handle({"text": "二", "is_group": False}, "qq:20001"))
    kinds = [it["kind"] for it in _items(storage)]
    assert kinds == [KIND_VOICE, KIND_TEXT]


def test_is_available_probes_a_real_route(monkeypatch):
    """探活必须打服务真有的路由（2026-10-23 真机：`GET /tts` 恒 500 → 永不发语音）。"""
    import src.services.gpt_sovits_service as gs

    seen = []

    class _Resp:
        status_code = 200

    def fake_get(url, timeout=None, **kw):
        seen.append(url)
        return _Resp()

    monkeypatch.setattr(gs._SESSION, "get", fake_get)
    assert gs.is_available() is True
    assert seen and seen[0].endswith("/docs"), f"探活打了 {seen}"
