"""B2.4 断线对账门禁 —— 桥重连后，断线期积压的 approved 必须补发。

守三件事：

  1. **0→1 触发一次补发**：断线时批的行不能烂在库里等人再点一次。
  2. **1→1 不重复触发**：同步钟每 30 秒跑一次，只有"重新连上"才补发，
     否则每轮都重扫 outbox。
  3. **断着不发**：`_drain_qq_outbox` 在 `connections == 0` 时直接返回，
     不要把 message 送进 `mark_failed` 白白消耗 `MAX_RETRY`。

测试手法：`MainWindow.__new__` 造出来的对象没跑 Qt 的 `__init__`，`getattr`
一查不存在的属性就会抛 "super-class __init__() of type MainWindow was never
called"（RuntimeError，`getattr(..., None)` 兜不住）。所以这里用
`SimpleNamespace` + `MainWindow._x.__get__(fake)` 把**方法体**绑到普通对象上，
既不实例化 Qt，又测的是真方法。

变异方式（改坏实现，这里必须红）：

  · 删 `_check_qq_reconnect` 里的 `prev <= 0` → `test_steady_state_does_not_redrain` 红；
  · 删 `now_conns > 0` → `test_while_down_does_not_drain` 红；
  · 删 `_drain_qq_outbox` 里的 connections 检查 → `test_drain_refuses_when_down` 红；
  · 忘写 `self._qq_last_connections = now_conns` → `test_steady_state_does_not_redrain` 红。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from src.gui.main_window import MainWindow
from src.services.outbox import KIND_TEXT, STATUS_APPROVED, STATUS_SENT, Outbox
from src.services.qq_sender import QqSender
from src.services.storage_service import StorageService


class FakeSettings:
    max_out_per_10min = 6
    typing_delay_ms_per_char = 45
    typing_delay_max_ms = 3000


class FakeBridge:
    """只提供 `_check_qq_reconnect` / `_drain_qq_outbox` 需要的那几个属性。"""

    def __init__(self, connections: int = 0, running: bool = True):
        self.connections = connections
        self.is_running = running


class FakeSender:
    def __init__(self):
        self.calls = 0

    async def send_approved(self, *args, **kwargs):
        self.calls += 1
        return {"sent": 0}


def _window(bridge, sender):
    """不跑 Qt `__init__` 的窗口壳：只放这次要用的属性 + 绑真方法。"""
    win = SimpleNamespace(
        _qq_bridge=bridge,
        _qq_sender=sender,
        _qq_last_connections=0,
    )
    win._check_qq_reconnect = MainWindow._check_qq_reconnect.__get__(
        win, SimpleNamespace)
    win._drain_qq_outbox = MainWindow._drain_qq_outbox.__get__(
        win, SimpleNamespace)
    return win


@pytest.fixture()
def drive(monkeypatch):
    """让 `asyncio.ensure_future` 在同步测试里直接跑完协程。

    `_drain_qq_outbox` 里写的是 `asyncio.ensure_future(...)`，测试没有
    事件循环时它抛 RuntimeError 然后被 except 吞掉 —— 断言"调了没调"
    就永远看不到真相。这里把它换成立即 `asyncio.run()`。
    """
    def _run(coro):
        return asyncio.run(coro)

    monkeypatch.setattr(asyncio, "ensure_future", _run)
    return _run


# ── 触发时机 ─────────────────────────────────────────────────


def test_reconnect_fires_drain_once(drive):
    bridge = FakeBridge(connections=0)
    sender = FakeSender()
    win = _window(bridge, sender)
    bridge.connections = 1
    win._check_qq_reconnect()
    assert sender.calls == 1


def test_steady_state_does_not_redrain(drive):
    """启动时已经连着 → 首次 tick 补发一次；之后的 tick 不再重复。"""
    bridge = FakeBridge(connections=1)
    sender = FakeSender()
    win = _window(bridge, sender)
    drained = []
    win._drain_qq_outbox = lambda: drained.append(1)
    win._check_qq_reconnect()          # 首次看到已连接：补发一次
    assert drained == [1]
    for _ in range(5):
        win._check_qq_reconnect()
    assert drained == [1]


def test_while_down_does_not_drain(drive):
    bridge = FakeBridge(connections=0)
    sender = FakeSender()
    win = _window(bridge, sender)
    drained = []
    win._drain_qq_outbox = lambda: drained.append(1)
    win._check_qq_reconnect()
    assert drained == []


def test_reconnect_after_disconnect_fires_again(drive):
    """掉线再连上，是第二次"0→1"，必须再补发一次。"""
    bridge = FakeBridge(connections=1)
    sender = FakeSender()
    win = _window(bridge, sender)
    bridge.connections = 0
    win._check_qq_reconnect()          # 断线：不触发
    bridge.connections = 1
    win._check_qq_reconnect()          # 重连：触发
    assert sender.calls == 1


def test_no_bridge_is_a_noop(drive):
    win = _window(None, None)
    win._check_qq_reconnect()          # 桥没建：安静返回
    assert win._qq_last_connections == 0


# ── 断着的时候不碰发送器 ─────────────────────────────────────


def test_drain_refuses_when_down(drive):
    """`is_running` 为真但 `connections == 0` 是"在听但没人连"。

    这时候发只会把行送进 `mark_failed`，白烧一次重试额度。
    """
    bridge = FakeBridge(connections=0)
    sender = FakeSender()
    win = _window(bridge, sender)
    win._drain_qq_outbox()
    assert sender.calls == 0


def test_drain_refuses_when_not_running(drive):
    bridge = FakeBridge(connections=1, running=False)
    sender = FakeSender()
    win = _window(bridge, sender)
    win._drain_qq_outbox()
    assert sender.calls == 0


# ── 端到端：积压真的发出去 ───────────────────────────────────


class E2EBridge:
    def __init__(self):
        self.connections = 0
        self.is_running = True
        self.calls = []

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        return {"message_id": len(self.calls)}


def test_reconnect_sends_backlog(tmp_path, drive):
    """断线时批了一条，重连后 `_check_qq_reconnect` 把它送上传输层。"""
    storage = StorageService(db_path=str(tmp_path / "chats.db"))
    box = Outbox(storage)
    bridge = E2EBridge()
    sender = QqSender(bridge, box, FakeSettings())

    outbox_id = box.submit("qq:123", KIND_TEXT, {"text": "断线时说的话"})
    assert box.approve(outbox_id, "panda") is True

    win = _window(bridge, sender)
    win._check_qq_reconnect()          # 断着：不发
    assert bridge.calls == []
    assert box.count(STATUS_APPROVED) == 1

    bridge.connections = 1
    win._check_qq_reconnect()          # 重连：补发
    assert len(bridge.calls) == 1
    assert bridge.calls[0][0] == "send_private_msg"
    assert box.count(STATUS_SENT) == 1
