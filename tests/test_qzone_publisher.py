# -*- coding: utf-8 -*-
"""B4 发说说门禁（`src/services/qzone_publisher.py`）。

验收落到行为：**什么时候发、发什么、失败时素材留不留** —— 这三件事各有一组
用例；不测实现细节（不 monkeypatch 内部方法、不数 API 调用次数的实现细节，
只看 `_FakeBridge.calls` 与台账文件内容）。
"""

import asyncio
from datetime import datetime

from src.services.qzone_publisher import QzonePublisher, _clean

NOW = datetime(2026, 10, 23, 20, 0)
MORNING = datetime(2026, 10, 23, 10, 0)


class _FakeAPI:
    def __init__(self, reply="今天累了 想躺着"):
        self.reply = reply
        self.messages = []

    async def chat(self, messages, persona, **kwargs):
        self.messages.append((messages, persona))
        return self.reply


class _FakePersona:
    system_prompt = "银狼是个嘴硬的游戏少女"


class _FakePersonaManager:
    def __init__(self, persona):
        self._persona = persona

    def get_persona(self, name):
        return self._persona


class _FakeCM:
    def __init__(self, sim, api, persona):
        self._sim = sim
        self.api_client = api
        self.persona_manager = _FakePersonaManager(persona)

    def _get_life_sim(self, name):
        return self._sim


class _FakeSim:
    def __init__(self, event=None, life_text=""):
        self._event = event
        self._life_text = life_text
        self.shared = []

    def unshared_event(self, within_hours=6.0, now=None):
        return dict(self._event) if self._event else None

    def get_life_text(self, now=None):
        return self._life_text

    def mark_shared(self, event_id):
        self.shared.append(event_id)


class _FakeBridge:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        if self.fail:
            raise RuntimeError("模拟 QQ 未连接")
        return {"tid": "tid-123"}


def _publisher(tmp_path, sim, api=None, bridge=None, **kwargs):
    api = api or _FakeAPI()
    bridge = bridge or _FakeBridge()
    cm = _FakeCM(sim, api, _FakePersona())
    pub = QzonePublisher(
        cm, "银狼", bridge, path=tmp_path / "银狼_qzone.json", **kwargs)
    return pub, api, bridge


def _run(pub, now=NOW):
    return asyncio.run(pub.publish(now))


# ── 发什么 ──

def test_no_event_falls_back_to_life_text_and_sends(tmp_path):
    """没有可分享的事件 → 自由发挥，但素材必须是她的生活，不是空 prompt。"""
    sim = _FakeSim(event=None, life_text="## 你最近的生活\n[昨晚] 困得厉害")
    pub, api, bridge = _publisher(tmp_path, sim)
    assert pub.due(NOW) is True
    result = _run(pub)
    assert result and result["text"] == "今天累了 想躺着"
    assert result["tid"] == "tid-123"
    assert len(bridge.calls) == 1
    action, params = bridge.calls[0]
    assert action == "send_qzone_msg"
    assert params["content"] == "今天累了 想躺着"
    assert params["ugc_right"] == 1
    # 素材确实进了 prompt
    assert "困得厉害" in str(api.messages[0][0])


def test_picks_unshared_event_and_marks_shared(tmp_path):
    """有未分享事件 → 用它当素材，发完才标记 shared。"""
    event = {"id": "ev-1", "text": "打排位输了，气得把可乐放桌上"}
    sim = _FakeSim(event=event, life_text="## 你最近的生活\n[今晚] 赢了")
    pub, api, bridge = _publisher(tmp_path, sim)
    result = _run(pub)
    assert result is not None
    assert sim.shared == ["ev-1"]
    assert "打排位输了" in str(api.messages[0][0])
    # 素材用的是事件不是 life_text
    assert "赢了" not in str(api.messages[0][0])


def test_clean_strips_prefix_and_quotes():
    assert _clean('说说：“今天不想出门”') == "今天不想出门"
    assert _clean('【说说】：赢了 心情好') == "赢了 心情好"
    assert _clean("第一行\n第二行") == "第一行 第二行"
    assert _clean("") == ""


# ── 什么时候发 ──

def test_second_publish_same_day_is_blocked(tmp_path):
    """一天最多一条：第一次发完 `due()` 立刻 False，第二次连 bridge 都不碰。"""
    sim = _FakeSim(event=None, life_text="生活")
    pub, api, bridge = _publisher(tmp_path, sim)
    assert _run(pub) is not None
    assert pub.due(NOW) is False
    assert _run(pub) is None
    assert len(bridge.calls) == 1
    assert len(api.messages) == 1


def test_outside_window_does_not_send(tmp_path):
    """窗口外（上午 10 点）一次 API 都不调。"""
    sim = _FakeSim(event=None, life_text="生活")
    pub, api, bridge = _publisher(tmp_path, sim)
    assert pub.due(MORNING) is False
    assert _run(pub, now=MORNING) is None
    assert bridge.calls == []
    assert api.messages == []


def test_disabled_never_sends(tmp_path):
    sim = _FakeSim(event=None, life_text="生活")
    pub, api, bridge = _publisher(tmp_path, sim, enabled=False)
    assert pub.due(NOW) is False
    assert _run(pub) is None
    assert bridge.calls == []


def test_daily_max_two_allows_two_posts(tmp_path):
    sim = _FakeSim(event=None, life_text="生活")
    pub, api, bridge = _publisher(tmp_path, sim, daily_max=2)
    assert _run(pub, now=datetime(2026, 10, 23, 18, 30)) is not None
    assert _run(pub, now=datetime(2026, 10, 23, 20, 30)) is not None
    assert pub.due(datetime(2026, 10, 23, 22, 0)) is False
    assert len(bridge.calls) == 2


# ── 失败时素材留不留 ──

def test_send_failure_keeps_event_for_next_time(tmp_path):
    """发送失败 → 不 mark_shared、不写台账，明天还能用这条素材。"""
    event = {"id": "ev-2", "text": "在调试一个奇怪的 bug"}
    sim = _FakeSim(event=event)
    pub, api, bridge = _publisher(tmp_path, sim, bridge=_FakeBridge(fail=True))
    result = _run(pub)
    assert result is None
    assert sim.shared == []
    assert pub.due(NOW) is True, "没发出去不该消耗当天的额度"
    assert not (tmp_path / "银狼_qzone.json").exists()


def test_send_failure_sets_last_error(tmp_path):
    sim = _FakeSim(event=None, life_text="生活")
    pub, api, bridge = _publisher(tmp_path, sim, bridge=_FakeBridge(fail=True))
    _run(pub)
    assert "模拟 QQ 未连接" in (pub.last_error or "")


def test_window_start_zero_is_not_swallowed_by_or():
    """2026-10-23 真机：`int(cfg.get("window_start", 18) or 18)` 把 0 当 falsy
    换成 18，配 0-24 实际跑 18-24，due() 永远 False。`qzone_options` 不许用 or。"""
    from src.services.qzone_publisher import qzone_options

    opts = qzone_options({"enabled": True, "daily_max": 1, "window_start": 0, "window_end": 24})
    assert opts["window_start"] == 0
    assert opts["window_end"] == 24


def test_qzone_options_fills_defaults():
    from src.services.qzone_publisher import qzone_options

    opts = qzone_options({})
    assert opts["window_start"] == 18
    assert opts["window_end"] == 24
    assert opts["daily_max"] == 1
    assert opts["enabled"] is True
