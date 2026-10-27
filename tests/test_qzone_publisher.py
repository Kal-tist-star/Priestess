# -*- coding: utf-8 -*-
"""说说门禁（2026-10-27 改版：她决定，不再按日程）。

旧口径是「一天一条、18-24 点窗口、到点发」。新口径是：

  * 有新材料（新生活事件 / 强情绪）时，把事实摆给她，她决定 POST/SKIP；
  * 物理上限 3 条/天、间隔 60 分钟；没有固定时段；
  * 发说说不消耗 `LifeEvent.shared`（那是"告诉主人"通道的凭证）；
  * 发送失败只留 pending，不写 published；重试不再烧决策 LLM；
  * 断线/无新材料时零 API 调用。

变异应红：
  QZ1 去掉 60 分钟间隔 → 间隔用例红
  QZ2 去掉 3 条/天 → 上限用例红
  QZ3 发送前就写 published → 失败用例红
  QZ4 发说说调用 mark_shared → "仍可分享"用例红
  QZ5 无新事件也调 LLM → 零调用用例红
  QZ6 畸形输出当 POST → fail-closed 用例红
  QZ7 重试再调一次决策 → 重试用例的 API 次数红
"""

import asyncio
import json
from datetime import datetime, timedelta

from src.services.qzone_publisher import QzonePublisher, _clean, qzone_options

NOW = datetime(2026, 10, 27, 10, 0)


class _FakeAPI:
    def __init__(self, reply="DECIDE: POST\nTEXT: 今天这事值得记一下\nEVENT: ev-1"):
        self.reply = reply
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append(messages)
        return self.reply


class _FakePersona:
    system_prompt = "银狼是个嘴硬的游戏少女"


class _FakePersonaManager:
    def __init__(self, persona):
        self._persona = persona

    def get_persona(self, name):
        return self._persona


class _FakeMood:
    def __init__(self, valence=0.0):
        self.mood = "calm" if abs(valence) < 0.3 else "happy"
        self.valence = valence


class _FakeCM:
    def __init__(self, sim, api, persona, mood=None):
        self._sim = sim
        self.api_client = api
        self.persona_manager = _FakePersonaManager(persona)
        self._mood = mood or _FakeMood()

    def _get_life_sim(self, name):
        return self._sim

    def _get_mood_engine(self, name):
        return self._mood


class _FakeSim:
    def __init__(self, events=None):
        self.events = list(events or [])
        self.shared = []

    def recent_events(self, within_hours=12.0, limit=5, now=None):
        return self.events[-limit:]

    def has_event_since(self, since, now=None):
        if since is None:
            return bool(self.events)
        for ev in self.events:
            ts = datetime.fromisoformat(ev["ts"])
            if ts > since:
                return True
        return False

    def mark_shared(self, event_id):
        self.shared.append(event_id)


class _FakeBridge:
    def __init__(self, fail=False, connections=1):
        self.calls = []
        self.fail = fail
        self.connections = connections

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        if self.fail:
            raise RuntimeError("模拟 QQ 未连接")
        return {"tid": "tid-123"}


def _event(eid="ev-1", text="打排位赢了，心情很好", ts=None):
    ts = ts or (NOW - timedelta(minutes=5))
    return {"id": eid, "text": text,
            "ts": ts.isoformat(timespec="seconds"), "activity": "打游戏",
            "valence": 0.7}


def _publisher(tmp_path, sim, api=None, bridge=None, mood=None, **kwargs):
    api = api or _FakeAPI()
    bridge = bridge or _FakeBridge()
    cm = _FakeCM(sim, api, _FakePersona(), mood=mood)
    pub = QzonePublisher(
        cm, "银狼", bridge, path=tmp_path / "银狼_qzone.json", **kwargs)
    return pub, api, bridge


def _run(pub, now=NOW):
    return asyncio.run(pub.publish(now))


def _ledger(tmp_path):
    path = tmp_path / "银狼_qzone.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# ── 什么时候发 ──

def test_no_event_no_mood_does_not_call_llm(tmp_path):
    """没有新事件、没有强情绪 → due False，一次 API 都不调。"""
    sim = _FakeSim()
    pub, api, bridge = _publisher(tmp_path, sim)
    assert pub.due(NOW) is False
    assert _run(pub) is None
    assert api.calls == [] and bridge.calls == []


def test_new_event_triggers_her_decision_and_posts(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim)
    assert pub.due(NOW) is True
    result = _run(pub)
    assert result and result["tid"] == "tid-123"
    assert len(api.calls) == 1
    assert "打排位赢了" in str(api.calls[0])
    assert len(bridge.calls) == 1
    action, params = bridge.calls[0]
    assert action == "send_qzone_msg"
    assert params["content"] == "今天这事值得记一下"
    assert params["ugc_right"] == 1
    # 发说说不消耗聊天分享凭证
    assert sim.shared == []
    data = _ledger(tmp_path)
    assert len(data["published"]) == 1
    assert data["published"][0]["event_ids"] == ["ev-1"]


def test_skip_records_considered_and_sends_nothing(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim, api=_FakeAPI("DECIDE: SKIP"))
    assert _run(pub) is None
    assert bridge.calls == []
    data = _ledger(tmp_path)
    assert data["published"] == []
    assert data["considered"][-1]["decision"] == "SKIP"
    assert pub.due(NOW) is False, "SKIP 后应进入 30 分钟决策间隔"


def test_malformed_output_fails_closed(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim, api=_FakeAPI("我觉得今天挺好的"))
    assert _run(pub) is None
    assert bridge.calls == []
    assert _ledger(tmp_path)["published"] == []


def test_strong_mood_triggers_without_event(tmp_path):
    sim = _FakeSim()
    pub, api, bridge = _publisher(tmp_path, sim, mood=_FakeMood(0.8),
                                  api=_FakeAPI("DECIDE: POST\nTEXT: 今天真开心\nEVENT: none"))
    assert pub.due(NOW) is True
    assert _run(pub) is not None
    assert _ledger(tmp_path)["published"][0]["source"] == "mood"


# ── 物理上限 ──

def test_interval_60_minutes_is_enforced(tmp_path):
    t0 = datetime(2026, 10, 27, 10, 0)
    sim = _FakeSim([_event("ev-1", ts=t0 - timedelta(minutes=1))])
    pub, api, bridge = _publisher(tmp_path, sim, consider_gap_min=1)
    assert _run(pub, now=t0) is not None

    sim.events.append(_event("ev-2", ts=t0 + timedelta(minutes=30)))
    assert pub.due(t0 + timedelta(minutes=30)) is False
    assert _run(pub, now=t0 + timedelta(minutes=30)) is None
    assert len(api.calls) == 1, "60 分钟内不该再做一次决策"
    assert len(bridge.calls) == 1

    assert pub.due(t0 + timedelta(minutes=60)) is True
    assert _run(pub, now=t0 + timedelta(minutes=60)) is not None
    assert len(bridge.calls) == 2


def test_three_posts_per_day_then_blocked(tmp_path):
    t0 = datetime(2026, 10, 27, 9, 0)
    sim = _FakeSim()
    pub, api, bridge = _publisher(tmp_path, sim, consider_gap_min=1)
    for i in range(3):
        when = t0 + timedelta(minutes=60 * i)
        sim.events = [_event(f"ev-{i}", ts=when - timedelta(minutes=1))]
        assert _run(pub, now=when) is not None, f"第 {i + 1} 条没发出去"

    sim.events = [_event("ev-3", ts=t0 + timedelta(minutes=181))]
    assert pub.due(t0 + timedelta(minutes=181)) is False
    assert _run(pub, now=t0 + timedelta(minutes=181)) is None
    assert len(bridge.calls) == 3


def test_disabled_never_sends(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim, enabled=False)
    assert pub.due(NOW) is False
    assert _run(pub) is None
    assert api.calls == [] and bridge.calls == []


def test_offline_does_not_call_llm(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim,
                                  bridge=_FakeBridge(connections=0))
    assert pub.due(NOW) is False
    assert _run(pub) is None
    assert api.calls == [] and bridge.calls == []


# ── 失败 / 重试 ──

def test_send_failure_keeps_pending_and_retries_without_second_llm(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim, bridge=_FakeBridge(fail=True))
    assert _run(pub) is None
    data = _ledger(tmp_path)
    assert data["published"] == []
    assert data["pending"]["attempts"] == 1
    assert len(api.calls) == 1

    # 第二拍：桥恢复，直接重试 pending，不再问一次「发不发」
    bridge.fail = False
    assert _run(pub, now=NOW + timedelta(minutes=1)) is not None
    assert len(api.calls) == 1, "重试又烧了一次决策 LLM"
    data = _ledger(tmp_path)
    assert len(data["published"]) == 1
    assert data["pending"] is None


def test_second_send_failure_drops_pending_and_leaves_trace(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim, bridge=_FakeBridge(fail=True))
    _run(pub)
    _run(pub, now=NOW + timedelta(minutes=1))
    data = _ledger(tmp_path)
    assert data["pending"] is None
    assert data["published"] == []
    assert data["considered"][-1]["decision"] == "error"
    assert "模拟 QQ 未连接" in (pub.last_error or "")


def test_publish_text_bypasses_decision_llm(tmp_path):
    sim = _FakeSim()
    pub, api, bridge = _publisher(tmp_path, sim)
    result = asyncio.run(pub.publish_text("这条是我自己想发的"))
    assert result["ok"] is True
    assert api.calls == [], "工具直发不该再跑决策 LLM"
    assert bridge.calls[0][1]["content"] == "这条是我自己想发的"
    assert _ledger(tmp_path)["published"][0]["source"] == "tool"


def test_publish_text_respects_interval(tmp_path):
    sim = _FakeSim([_event()])
    pub, api, bridge = _publisher(tmp_path, sim)
    assert asyncio.run(pub.publish_text("第一条", now=NOW))["ok"] is True
    got = asyncio.run(pub.publish_text("第二条", now=NOW + timedelta(minutes=10)))
    assert got["ok"] is False and got["reason"] == "interval"


# ── 文本 / 配置 ──

def test_clean_strips_prefix_and_quotes():
    assert _clean('说说：“今天不想出门”') == "今天不想出门"
    assert _clean('【说说】：赢了 心情好') == "赢了 心情好"
    assert _clean("第一行\n第二行") == "第一行 第二行"
    assert _clean("") == ""
    assert len(_clean("字" * 200)) == 120


def test_qzone_options_defaults_and_hard_caps():
    opts = qzone_options({})
    assert opts["enabled"] is True
    assert opts["max_per_day"] == 3
    assert opts["min_interval_min"] == 60
    # 配置只能收紧，不能放宽
    loose = qzone_options({"max_per_day": 99, "min_interval_min": 1})
    assert loose["max_per_day"] == 3
    assert loose["min_interval_min"] == 60
    tight = qzone_options({"max_per_day": 1, "min_interval_min": 120})
    assert tight["max_per_day"] == 1
    assert tight["min_interval_min"] == 120
    # 旧键不再生效
    old = qzone_options({"daily_max": 1, "window_start": 18, "window_end": 24})
    assert old["max_per_day"] == 3
    assert "window_start" not in old


def test_publish_text_failure_leaves_no_pending_retry(tmp_path):
    """工具/队列已经拿到失败回执，tick 不许再默默补发一条。"""
    sim = _FakeSim()
    pub, api, bridge = _publisher(tmp_path, sim, bridge=_FakeBridge(fail=True))
    got = asyncio.run(pub.publish_text("这条会失败"))
    assert got["ok"] is False
    data = _ledger(tmp_path)
    assert data["pending"] is None
    assert data["published"] == []
