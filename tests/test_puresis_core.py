# -*- coding: utf-8 -*-
"""核心宿主门禁（批次 2a，2026-10-24）

守的命题：**关掉 GUI，QQ 上的她还活着** —— 由三块组成：
  ① CoreRuntime.tick 语义（与 GUI 侧 qq_panel 逐拍对齐，可互相替换）
  ② 角色锁（gui 与 core 两把锁同时活；is_role_running 探测）
  ③ GUI 分支（core.enabled 默认接管；false 回退旧路径）+ 拓扑断言

变异方式（应让对应条变红）：
  G-C1: tick 里删掉 conns>0 的门 / drain 只认 0→1
  G-C2: build_core_stack 里某个挂件失败时 return（连坐）
  G-C3: 锁名不按角色分（core 与 gui 共用一把）
  G-C4: spawn_core 丢掉 DETACHED 标志 / frozen 分支
  G-C5: _auto_start_qq_bridge 删掉 core 分支（拓扑断言红）
"""

import asyncio
import inspect
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.services.core_host import (CoreRuntime, CoreStack, build_core_stack,
                                    spawn_core)
from src.utils.single_instance import (InstanceLock, acquire_single_instance,
                                       default_candidates, is_role_running)

_ROOT = Path(__file__).resolve().parents[1]


# ══════════════════════════════════════════════════════════
#  假件
# ══════════════════════════════════════════════════════════

class _FakeSender:
    def __init__(self):
        self.sent = 0
        self.fail = False

    async def send_approved(self):
        if self.fail:
            raise RuntimeError("boom")
        self.sent += 1


class _FakeSync:
    def __init__(self):
        self.synced = self.pulled = 0

    async def sync_once(self):
        self.synced += 1

    async def pull(self):
        self.pulled += 1


class _FakeBridge:
    def __init__(self, connections=0):
        self.connections = connections
        self.started = 0

    async def start(self):
        self.started += 1
        await asyncio.sleep(3600)


def _stack(connections=1, sender=None, profile=None, sticker=None):
    return CoreStack(bridge=_FakeBridge(connections),
                     sender=sender or _FakeSender(),
                     profile_sync=profile, sticker_sync=sticker,
                     qzone_publishers=[], persona="银狼")


# ── G-C1: tick 语义与 GUI 侧逐拍对齐 ────────────────────────────────

def test_gc1_no_connection_no_drain():
    """断着不硬发 —— 每行都会白烧 MAX_RETRY 额度（GUI 侧同款纪律）。"""
    sender = _FakeSender()
    rt = CoreRuntime(_stack(connections=0, sender=sender))
    asyncio.run(rt.tick())
    assert sender.sent == 0


def test_gc1b_drain_every_tick_while_connected():
    """连着就每拍 drain（不只 0→1 一次）—— GUI 侧 _sync_qq_profile 同款。"""
    sender = _FakeSender()
    rt = CoreRuntime(_stack(connections=1, sender=sender))
    asyncio.run(rt.tick())
    asyncio.run(rt.tick())
    asyncio.run(rt.tick())
    assert sender.sent == 3


def test_gc1c_sender_failure_does_not_kill_tick():
    sender = _FakeSender()
    sender.fail = True
    rt = CoreRuntime(_stack(connections=1, sender=sender))
    asyncio.run(rt.tick())          # 不许抛
    sender.fail = False
    asyncio.run(rt.tick())          # 下一拍恢复
    assert sender.sent == 1


def test_gc1d_profile_sync_gated_on_connection_and_pull_cadence():
    profile = _FakeSync()
    rt = CoreRuntime(_stack(connections=1, profile=profile))
    asyncio.run(rt.tick())                      # tick1: sync + pull(每10拍第1拍)
    assert (profile.synced, profile.pulled) == (1, 1)
    asyncio.run(rt.tick())                      # tick2: 只 sync
    assert (profile.synced, profile.pulled) == (2, 1)


def test_gc1e_qzone_tick_respects_due():
    pub = SimpleNamespace(due=lambda: False, published=0)

    async def _pub():
        pub.published += 1

    pub.publish = _pub
    stack = _stack()
    stack.qzone_publishers = [pub]
    rt = CoreRuntime(stack)
    asyncio.run(rt.qzone_tick())
    assert pub.published == 0, "due() 不过也发 —— 违反『一次 API 都不调』"
    pub.due = lambda: True
    asyncio.run(rt.qzone_tick())
    assert pub.published == 1


# ── G-C1f: 出站 2 秒快拍（2026-10-27）──────────────────────────────

def test_gc1f_outbox_tick_drains_every_fast_tick():
    """连上时每一快拍都 drain —— 回复不能等 30 秒的 profile 钟。"""
    sender = _FakeSender()
    rt = CoreRuntime(_stack(connections=1, sender=sender))
    asyncio.run(rt.outbox_tick())
    asyncio.run(rt.outbox_tick())
    assert sender.sent == 2


def test_gc1g_outbox_tick_refuses_when_down():
    """断着不硬发 —— 与 30 秒 tick 同一条纪律。"""
    sender = _FakeSender()
    rt = CoreRuntime(_stack(connections=0, sender=sender))
    asyncio.run(rt.outbox_tick())
    assert sender.sent == 0


def test_gc1h_outbox_tick_failure_is_contained():
    """发送器炸了不许拖死快拍循环；下一拍要能恢复。"""
    sender = _FakeSender()
    sender.fail = True
    rt = CoreRuntime(_stack(connections=1, sender=sender))
    asyncio.run(rt.outbox_tick())      # 不许抛
    sender.fail = False
    asyncio.run(rt.outbox_tick())
    assert sender.sent == 1


def test_gc1i_fast_outbox_loop_is_wired_and_fast():
    """主循环必须挂上快拍，且间隔足够短（≤5 秒）。"""
    from src.services import core_host as ch
    assert hasattr(ch, "OUTBOX_TICK_SEC"), "没定义出站快拍间隔"
    assert 0 < ch.OUTBOX_TICK_SEC <= 5, \
        f"出站快拍间隔 {ch.OUTBOX_TICK_SEC}s 太长，回复会像没回"
    src = inspect.getsource(ch.CoreRuntime.run)
    assert "self.outbox_tick" in src, "core 主循环没挂出站快拍"


# ── G-C2: 装配不连坐 ───────────────────────────────────────────────

def _patch_components(monkeypatch, bridge_factory, *,
                      fail_sender=False, fail_qzone=False):
    import src.services.qq_bridge as qb
    import src.services.qq_sender as qs
    import src.services.sticker_sync as ss
    import src.services.qq_profile_sync as ps
    import src.services.qzone_publisher as zp
    import src.services.outbox as ob

    monkeypatch.setattr(qb, "build_bridge", bridge_factory)
    if fail_sender:
        monkeypatch.setattr(qs, "QqSender", lambda *a, **k: 1 / 0)
    else:
        monkeypatch.setattr(qs, "QqSender", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(ss, "StickerSync", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(ps, "QqProfileSync", lambda *a, **k: SimpleNamespace())
    if fail_qzone:
        monkeypatch.setattr(zp, "qzone_options", lambda cfg: 1 / 0)
    else:
        monkeypatch.setattr(zp, "QzonePublisher",
                            lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(ob, "Outbox", lambda storage: SimpleNamespace())


def test_gc2_bridge_none_means_not_alive(monkeypatch):
    """批次 2b 后语义：QQ 没启用**且**生活时钟也建不成，core 才无事可做
    （只有前者时 GL2 钉着：时钟独立支撑 alive）。"""
    import src.services.life_clock as lc

    def _broken(cm, n):
        raise RuntimeError("clock broken")

    monkeypatch.setattr(lc, "LifeClock", _broken)
    _patch_components(monkeypatch, lambda cfg, cm: None)
    stack = build_core_stack(SimpleNamespace(), SimpleNamespace())
    assert not stack.alive
    assert stack.sender is None


def test_gc2b_full_stack_builds(monkeypatch):
    fake = SimpleNamespace(settings=SimpleNamespace(persona="流萤"))
    _patch_components(monkeypatch, lambda cfg, cm: fake)
    cm = SimpleNamespace(
        storage=SimpleNamespace(),
        current_session=SimpleNamespace(persona_id="流萤"),
        _get_persona_self=lambda p: SimpleNamespace())
    stack = build_core_stack(SimpleNamespace(get=lambda k, d=None: {}), cm)
    assert stack.alive
    assert stack.persona == "流萤"
    assert stack.sender is not None and stack.qzone_publishers


def test_gc2c_component_failure_does_not_take_others(monkeypatch):
    """发送器构建炸了，桥/同步器/说说必须还在 —— 观测件/挂件不许连坐。"""
    fake = SimpleNamespace(settings=SimpleNamespace(persona="银狼"))
    _patch_components(monkeypatch, lambda cfg, cm: fake, fail_sender=True)
    cm = SimpleNamespace(
        storage=SimpleNamespace(),
        current_session=SimpleNamespace(persona_id="银狼"),
        _get_persona_self=lambda p: SimpleNamespace())
    stack = build_core_stack(SimpleNamespace(get=lambda k, d=None: {}), cm)
    assert stack.alive
    assert stack.sender is None, "发送器构建异常必须被吞，而不是炸装配"


# ── G-C3: 角色锁 ───────────────────────────────────────────────────

def test_gc3_gui_and_core_locks_coexist(tmp_path):
    """两把锁同时活是常态 —— 一把锁会把她顶掉，正是本批要消灭的形态。"""
    gui = acquire_single_instance(tmp_path, role="gui")
    core = acquire_single_instance(tmp_path, role="core")
    try:
        assert gui.acquired and core.acquired, "gui 与 core 互顶了"
        assert gui.acquired.name == "instance.lock"
        assert core.acquired.name == "instance-core.lock"
    finally:
        gui.release()
        core.release()


def test_gc3b_second_core_is_rejected(tmp_path):
    first = acquire_single_instance(tmp_path, role="core")
    try:
        second = InstanceLock(default_candidates(tmp_path, "core"))
        assert not second.acquire(), "第二个 core 被放行了 —— 双写 chats.db"
    finally:
        first.release()


def test_gc3c_is_role_running(tmp_path):
    assert not is_role_running(tmp_path, role="core")
    holder = acquire_single_instance(tmp_path, role="core")
    try:
        assert is_role_running(tmp_path, role="core"), "活锁探测不到"
    finally:
        holder.release()
    assert not is_role_running(tmp_path, role="core"), "释放后仍报运行中"


# ── G-C4: 拉起命令 ────────────────────────────────────────────────

def test_gc4_spawn_dev_command(monkeypatch, tmp_path):
    captured = {}
    import subprocess as sp

    def _fake_popen(cmd, **kw):
        captured["cmd"] = cmd
        captured["kw"] = kw
        return SimpleNamespace(pid=4321)

    monkeypatch.setattr(sp, "Popen", _fake_popen)
    proc = spawn_core(tmp_path)
    assert proc is not None
    assert captured["cmd"] == [sys.executable,
                               str(tmp_path / "puresis_core.py")]
    if os.name == "nt":
        assert captured["kw"]["creationflags"] & 0x00000008, \
            "没有 DETACHED_PROCESS —— GUI 退出会连坐杀掉 core"


def test_gc4b_spawn_frozen_command(monkeypatch, tmp_path):
    captured = {}
    import subprocess as sp
    monkeypatch.setattr(sp, "Popen",
                        lambda cmd, **kw: (captured.update(cmd=cmd), SimpleNamespace(pid=1))[1])
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"D:\fake\Puresis.exe")
    spawn_core(tmp_path)
    assert captured["cmd"] == [r"D:\fake\Puresis.exe", "--core"]


# ── G-C5: GUI 分支 + 拓扑断言 ─────────────────────────────────────

def _fake_window(core_enabled=True):
    from src.gui.background_wiring import BackgroundWiringMixin

    class _W(BackgroundWiringMixin):
        def __init__(self):
            self.config_manager = SimpleNamespace(
                get=lambda k, d=None: {"enabled": core_enabled} if k == "core" else {})
            self.chat_manager = SimpleNamespace()
            self._qq_bridge = "unset"

        def _current_persona_name(self):
            return "银狼"

    return _W()


def test_gc5_core_mode_takes_over(monkeypatch, tmp_path):
    """core.enabled=True：GUI 不建桥，只探测/拉起 core。"""
    import src.services.core_host as ch
    calls = {"running": 0, "spawn": 0}
    monkeypatch.setattr(ch, "core_running", lambda root: (calls.__setitem__("running", calls["running"] + 1) or True))
    monkeypatch.setattr(ch, "spawn_core", lambda root: calls.__setitem__("spawn", calls["spawn"] + 1))

    import src.services.qq_bridge as qb
    monkeypatch.setattr(qb, "build_bridge", lambda *a: (_ for _ in ()).throw(
        AssertionError("core 模式下 GUI 不该建桥")))

    w = _fake_window(core_enabled=True)
    w._auto_start_qq_bridge()
    assert calls["running"] == 1 and calls["spawn"] == 0, "已在运行时不许重复拉起"
    assert w._qq_bridge is None


def test_gc5b_fallback_mode_uses_legacy_path(monkeypatch):
    """core.enabled=False：回到今天的一体式行为（回退开关）。"""
    import src.services.qq_bridge as qb
    import src.services.qq_sender as qs
    import src.services.outbox as ob
    import src.services.sticker_sync as ss
    import src.services.qq_profile_sync as ps
    built = {}
    fake_bridge = SimpleNamespace(settings=SimpleNamespace(persona="银狼"),
                                  is_running=False)

    async def _noop_start():
        await asyncio.sleep(0)

    fake_bridge.start = _noop_start
    monkeypatch.setattr(qb, "build_bridge",
                        lambda cfg, cm: built.setdefault("bridge", fake_bridge))
    monkeypatch.setattr(qs, "QqSender", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(ob, "Outbox", lambda s: SimpleNamespace())
    monkeypatch.setattr(ss, "StickerSync", lambda *a, **k: SimpleNamespace())
    monkeypatch.setattr(ps, "QqProfileSync", lambda *a, **k: SimpleNamespace())

    import asyncio as aio
    ensured = []
    monkeypatch.setattr(aio, "ensure_future", lambda coro: ensured.append(coro))

    w = _fake_window(core_enabled=False)
    w._qq_profile_timer = SimpleNamespace(start=lambda ms: None)
    w._auto_start_qq_bridge()
    assert built.get("bridge") is fake_bridge, "回退开关失效 —— 旧路径没走"
    assert ensured, "旧路径要把桥 start 起来（ensure_future 被捕获）"
    # 关掉捕获到的协程，避免 never-awaited 警告
    for c in ensured:
        c.close()


def test_gc5c_topology_gate():
    """拓扑：core 宿主存在且接线 QQ；main.py 分流 --core；GUI 分支在位。"""
    entry = (_ROOT / "puresis_core.py").read_text(encoding="utf-8")
    assert "build_core_stack" in entry and "role=\"core\"" in entry

    main_src = (_ROOT / "main.py").read_text(encoding="utf-8")
    assert '"--core" in sys.argv' in main_src, "--core 分流丢了"

    from src.gui import background_wiring as bw
    src = inspect.getsource(bw)
    assert "_core_host_enabled" in src and "core_running" in src, \
        "GUI 的 core 分支被删了 —— QQ 又回到只活在窗口里"


# ══════════════════════════════════════════════════════════
#  批次 2b · 生活时钟属主移交（2026-10-25）
# ══════════════════════════════════════════════════════════

class _FakeClock:
    def __init__(self, persona="银狼", due=True, fail=False):
        self.persona = persona
        self._due = due
        self._fail = fail
        self.ticked = 0
        self.caught_up = 0

    def due(self):
        return self._due

    async def tick(self):
        if self._fail:
            raise RuntimeError("boom")
        self.ticked += 1

    async def catch_up(self):
        self.caught_up += 1
        return []


# ── G-L1: life_tick 的 due() 纪律 ───────────────────────────────────

def test_gl1_life_tick_respects_due():
    idle, busy = _FakeClock("银狼", due=False), _FakeClock("流萤", due=True)
    stack = _stack()
    stack.life_clocks = [idle, busy]
    rt = CoreRuntime(stack)
    asyncio.run(rt.life_tick())
    assert idle.ticked == 0, "due() 不过也推进 —— 违反『一次 API 都不发』"
    assert busy.ticked == 1


def test_gl1b_one_clock_failure_does_not_take_others():
    broken, ok = _FakeClock("凯尔希", fail=True), _FakeClock("流萤")
    stack = _stack()
    stack.life_clocks = [broken, ok]
    rt = CoreRuntime(stack)
    asyncio.run(rt.life_tick())          # 不许抛
    assert ok.ticked == 1, "一个时钟炸了连坐别的时钟"


def test_gl1c_prime_catches_up_all():
    a, b = _FakeClock("银狼"), _FakeClock("流萤")
    stack = _stack()
    stack.life_clocks = [a, b]
    asyncio.run(CoreRuntime(stack).prime())
    assert a.caught_up == 1 and b.caught_up == 1


# ── G-L2: 无桥也活（生活是独立的活着理由）─────────────────────────

def test_gl2_life_clocks_built_even_without_bridge(monkeypatch):
    import src.services.life_clock as lc
    import src.services.qq_bridge as qb
    made = []

    class _Rec:
        def __init__(self, cm, name):
            made.append(name)

    monkeypatch.setattr(lc, "LifeClock", _Rec)
    monkeypatch.setattr(qb, "build_bridge", lambda cfg, cm: None)
    cm = SimpleNamespace(
        persona_manager=SimpleNamespace(get_all_personas=lambda: [
            SimpleNamespace(name="银狼"), SimpleNamespace(name="流萤")]),
        current_session=None)
    stack = build_core_stack(SimpleNamespace(get=lambda k, d=None: {}), cm)
    assert made == ["银狼", "流萤"], "没给全部人设建时钟"
    assert stack.bridge is None
    assert stack.alive, "QQ 没启用就退出 —— 生活时钟被连坐（批次 2b 的核心回归点）"


# ── G-L4: GUI 分支（core 模式跳过，回退模式旧行为）────────────────

def test_gl4_gui_core_mode_skips_life_clock(monkeypatch):
    import src.services.life_clock as lc
    made = []
    monkeypatch.setattr(lc, "LifeClock",
                        lambda cm, n: made.append(n) or _FakeClock(n))
    w = _fake_window(core_enabled=True)
    started = []
    w._life_timer = SimpleNamespace(start=lambda ms: started.append(ms))
    w.persona_manager = SimpleNamespace(
        get_all_personas=lambda: [SimpleNamespace(name="银狼")])
    w._start_life_clock()
    assert made == [] and started == [], \
        "core 模式下 GUI 还在推进生活 —— 双时钟会把她的生活推两倍速"
    assert w._life_clocks == []


def test_gl4b_gui_fallback_mode_keeps_legacy_path(monkeypatch):
    import src.services.life_clock as lc
    made = []
    monkeypatch.setattr(lc, "LifeClock",
                        lambda cm, n: made.append(n) or _FakeClock(n))
    import asyncio as aio
    ensured = []
    monkeypatch.setattr(aio, "ensure_future", lambda c: ensured.append(c))

    w = _fake_window(core_enabled=False)
    started = []
    w._life_timer = SimpleNamespace(start=lambda ms: started.append(ms))
    w.persona_manager = SimpleNamespace(
        get_all_personas=lambda: [SimpleNamespace(name="银狼"),
                                  SimpleNamespace(name="流萤")])
    w._qq_bridge = None
    w._start_life_clock()
    assert made == ["银狼", "流萤"], "回退模式旧路径失效"
    assert started == [60000], "回退模式 60 秒拍没起"
    assert len(ensured) == 2, "回退模式要先 catch_up 两个时钟"
    for c in ensured:
        c.close()


# ── G-L5: 拓扑断言 ─────────────────────────────────────────────────

def test_gl5_topology_gate():
    """core 宿主必须真跑生活时钟；GUI 的 core 分支必须在位。"""
    from src.services import core_host as ch
    src = inspect.getsource(ch.CoreRuntime.run)
    assert "self.life_tick" in src, "core 主循环没挂生活拍钟"
    assert "self.prime()" in src, "core 启动没做离线补算"

    from src.gui import background_wiring as bw
    gui_src = inspect.getsource(bw.BackgroundWiringMixin._start_life_clock)
    assert "_core_host_enabled" in gui_src, "GUI 的生活时钟 core 分支被删了"


# ── 2026-10-27：发说说请求队列 / 空间人设 ─────────────────────────

def test_gc1j_qzone_request_tick_publishes_queued_text(tmp_path, monkeypatch):
    """GUI core 模式排进来的请求：core 用真 bridge 发，并标 sent。"""
    from src.services.storage_service import StorageService
    from src.services.qzone_requests import QzoneRequests
    from src.services import core_host as ch

    monkeypatch.setattr("src.services.qzone_publisher.data_root", lambda: tmp_path)
    storage = StorageService(db_path=str(tmp_path / "chats.db"))
    reqs = QzoneRequests(storage)
    rid = reqs.submit("银狼", "这是 GUI 排进来的")

    class _CM:
        pass

    cm = _CM()
    cm.storage = storage

    class _Bridge:
        connections = 1
        calls = []

        # 2026-11-03：发说说要按"这个号是谁"选，所以桥得知道自己的人设。
        # 没有 settings.persona 的桥一律不发（宁可攒着，不冒名用别人的号）。
        from types import SimpleNamespace as _NS
        settings = _NS(persona="银狼")

        async def call_action(self, action, params=None, timeout=15.0):
            self.calls.append((action, dict(params or {})))
            return {"tid": "tid-core"}

    class _Cfg:
        def get(self, key, default=None):
            return {"enabled": True, "max_per_day": 3,
                    "min_interval_min": 60}.get(key, default) if key == "qzone" else default

    bridge = _Bridge()
    rt = CoreRuntime(CoreStack(bridge=bridge, chat_manager=cm,
                               config_manager=_Cfg()))
    asyncio.run(rt.qzone_request_tick())
    assert bridge.calls and bridge.calls[0][0] == "send_qzone_msg"
    assert bridge.calls[0][1]["content"] == "这是 GUI 排进来的"
    assert reqs.count_pending() == 0
    row = storage._get_connection().__enter__().execute(
        "SELECT status, tid FROM qzone_requests WHERE id=?", (rid,)).fetchone()
    assert row[0] == "sent" and row[1] == "tid-core"


def test_gc1k_build_qzone_uses_bridge_persona_not_desktop():
    """桌面当前人设是普瑞塞斯，QQ 号是银狼：说说必须用银狼的嘴。"""
    from src.services.core_host import _build_qzone

    class _PM:
        def get_all_personas(self):
            return []

    class _CM:
        persona_manager = _PM()
        current_session = SimpleNamespace(persona_id="普瑞塞斯")

    class _Bridge:
        connections = 1
        settings = SimpleNamespace(persona="银狼")

    class _Cfg:
        def get(self, key, default=None):
            return {} if key == "qzone" else default

    pubs = _build_qzone(_Cfg(), _CM(), _Bridge())
    assert [p.persona for p in pubs] == ["银狼"]


def test_gc1l_peer_proactive_tick_respects_due():
    """due() 不过零 API —— 与 proactive_tick/qzone_tick 同一条纪律。"""
    peer = SimpleNamespace(due=lambda: False, fired=0)

    async def _fire():
        peer.fired += 1

    peer.fire = _fire
    stack = CoreStack(bridge=_FakeBridge(1), peer_proactive=peer)
    rt = CoreRuntime(stack)
    asyncio.run(rt.peer_proactive_tick())
    assert peer.fired == 0
    peer.due = lambda: True
    asyncio.run(rt.peer_proactive_tick())
    assert peer.fired == 1


def test_supervisor_respawns_real_failed_worker(tmp_path, monkeypatch, caplog):
    import logging
    from src.services import core_supervisor

    crash = tmp_path / "restart-count.txt"
    worker = tmp_path / "fixture_worker.py"
    worker.write_text(
        "import os, sys\n"
        "from pathlib import Path\n"
        "path = Path(sys.argv[1])\n"
        "count = int(path.read_text()) if path.exists() else 0\n"
        "path.write_text(str(count + 1))\n"
        "os._exit(23 if count == 0 else 0)\n", encoding="utf-8")
    monkeypatch.setattr(core_supervisor, "core_command",
                        lambda *a, **k: [sys.executable, str(worker), str(crash)])
    assert core_supervisor.supervise(tmp_path, logging.getLogger("restart-probe")) == 0
    assert crash.read_text() == "2"
    assert "异常退出（23）" in caplog.text
    assert not is_role_running(tmp_path, role=core_supervisor.ROLE)


def test_recover_pending_bridge_and_remember_completed_disconnect(tmp_path):
    from src.services.bridge_control import BridgeControl
    from src.services.storage_service import StorageService

    db = tmp_path / "restart.db"
    before = BridgeControl(StorageService(str(db)))
    request_id = before.submit("大肥鱼", "disable")
    assert before.claim_next()["id"] == request_id
    after = BridgeControl(StorageService(str(db)))
    assert after.recover_interrupted() == 1
    assert after.claim_next()["id"] == request_id
    after.mark_done(request_id)
    assert after.disabled_personas() == {"大肥鱼"}
    reenable = after.submit("大肥鱼", "enable")
    after.mark_done(reenable)
    assert not after.disabled_personas()


def test_qq_outbox_loop_progresses_during_slow_life_catchup():
    async def scenario():
        runtime = CoreRuntime(CoreStack())
        priming = asyncio.Event()
        sent = asyncio.Event()
        life_ticked = asyncio.Event()
        release = asyncio.Event()

        async def slow_catchup():
            priming.set()
            await release.wait()

        async def run_stub(method, interval):
            if method == runtime.outbox_tick:
                sent.set()
            if method == runtime.life_tick:
                life_ticked.set()
            await asyncio.Future()

        runtime.prime = slow_catchup
        runtime._loop = run_stub
        task = asyncio.create_task(runtime.run())
        try:
            await asyncio.wait_for(priming.wait(), 2)
            await asyncio.wait_for(sent.wait(), 2)
            assert not life_ticked.is_set()
            release.set()
            await asyncio.wait_for(life_ticked.wait(), 2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
