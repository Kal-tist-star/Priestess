import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services.memory_consolidator import MemoryConsolidator
from src.services.storage_service import StorageService

NOW = datetime(2026, 12, 14, 4)
OLD = "用户住在成都"
NEW = "用户住在重庆"
ANSWER = '{"supersede":true,"merged":"用户现在住在重庆"}'


def put(db, text, owner="qq:A", visibility="private", name="p"):
    mid, ok = db.save_memory(name, text, "（已记下）", ["住址", text[-2:]],
                             owner_id=owner, visibility=visibility, kind="fact",
                             entities={"地名": [text[-2:]]})
    assert ok
    return mid


def setup(tmp_path):
    db = StorageService(tmp_path / "daily.db")
    put(db, OLD)
    put(db, NEW)
    original = SimpleNamespace(system_prompt="original", temperature=.8)
    cm = SimpleNamespace(storage=db, api_client=SimpleNamespace(chat=AsyncMock(return_value=ANSWER)),
                         persona_manager=SimpleNamespace(get_persona=lambda name: original))
    return cm


def facts(db):
    with db._get_connection() as c:
        return [tuple(r) for r in c.execute(
            "SELECT user_msg,owner_id,visibility,kind FROM memories ORDER BY id")]


def run(cm, now=NOW, name="p", timeout=.5):
    return asyncio.run(MemoryConsolidator().run_daily(name, cm, now=now, timeout=timeout))


def test_owner_order_and_recall(tmp_path):
    from src.services.memory_retriever import HybridMemoryRetriever
    cm = setup(tmp_path)
    db = cm.storage
    put(db, "用户住在长沙", "qq:B")
    put(db, "用户住在苏州", visibility="shared")
    put(db, "用户住在武汉", name="other")
    before = facts(db)
    pairs = MemoryConsolidator().detect_contradiction_pairs("p", db)
    assert [(a["id"], b["id"]) for a,b,_ in pairs] == [(1,2)]
    assert run(cm, NOW - timedelta(seconds=1)) == 0
    assert not cm.api_client.chat.called
    assert run(cm) == 1
    body = cm.api_client.chat.call_args.kwargs["messages"][0]["content"]
    assert body.index(OLD) < body.index(NEW)
    assert all(word not in body for word in ("长沙","苏州","武汉","qq:A"))
    assert cm.persona_manager.get_persona("p").system_prompt == "original"
    assert facts(db) == before + [("用户现在住在重庆", "qq:A", "private", "fact")]
    got = HybridMemoryRetriever(use_semantic=False).retrieve("我的住址在哪里", "p", db, owner_id="qq:A")
    assert "重庆" in got[0]["user_msg"]
    cm.storage = StorageService(db.db_path)
    assert run(cm) == run(cm, NOW+timedelta(days=1)) == 0
    assert cm.api_client.chat.await_count == 1


@pytest.mark.parametrize("raw", ["", "broken", "[]", "null", '{"supersede":"true","merged":"用户住在重庆"}',
                                  '{"supersede":true,"merged":"用户住在南京"}',
                                  '{"supersede":false,"merged":"用户住在重庆"}',
                                  '{"supersede":1,"merged":"用户住在重庆"}'])
def test_uncertain_keeps_history(tmp_path, raw):
    cm = setup(tmp_path)
    cm.api_client.chat.return_value = raw
    before = facts(cm.storage)
    assert run(cm) == 0
    assert facts(cm.storage) == before
    assert cm.api_client.chat.await_count == 1


def test_race_limit_and_restart(tmp_path):
    cm = setup(tmp_path)
    for i in range(5):
        put(cm.storage, OLD, f"qq:{i}")
        put(cm.storage, NEW, f"qq:{i}")
    # 12 条候选来自历史，不占当天 8 条事实额度。
    with cm.storage._get_connection() as c, c:
        c.execute("UPDATE memories SET timestamp='2025-01-01T00:00:00'")
    other = SimpleNamespace(**vars(cm))
    other.storage = StorageService(cm.storage.db_path)

    async def race():
        return await asyncio.gather(*(MemoryConsolidator().run_daily("p", c, now=NOW)
                                      for c in (cm, other)))

    assert sorted(asyncio.run(race())) == [0, 3]
    assert run(cm) == 0
    assert cm.api_client.chat.await_count == 3
    assert run(cm, NOW+timedelta(days=1)) == 3
    assert cm.api_client.chat.await_count == 6


def test_stale_pair_not_written(tmp_path):
    cm = setup(tmp_path)

    async def stale(**kwargs):
        put(cm.storage, "用户住在南京")
        return ANSWER

    cm.api_client.chat.side_effect = stale
    assert run(cm) == 0
    assert len(facts(cm.storage)) == 3


def test_timeout_does_not_hold_write_lock(tmp_path):
    cm = setup(tmp_path)

    async def slow(**kwargs):
        put(cm.storage, "用户养了小猫", "qq:B")
        await asyncio.sleep(10)

    cm.api_client.chat.side_effect = slow
    assert run(cm, timeout=.05) == 0
    assert len(facts(cm.storage)) == 3
    assert run(cm) == 0
    assert cm.api_client.chat.await_count == 1


def test_quota_and_persona_separation(tmp_path):
    cm = setup(tmp_path)
    for i in range(6):
        put(cm.storage, f"用户收集第{i}款邮票")
    put(cm.storage, OLD, name="other")
    put(cm.storage, NEW, name="other")
    before = facts(cm.storage)
    assert run(cm) == 0
    assert facts(cm.storage) == before
    assert not cm.api_client.chat.called
    assert run(cm, name="other") == 1


def test_different_scope_hidden_and_old_sync_path(tmp_path):
    cm = setup(tmp_path)
    db = cm.storage
    engine = MemoryConsolidator()
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET proactive_use='no' WHERE id=2")
    assert not engine.detect_contradiction_pairs("p", db)
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET proactive_use='yes',sensitivity=2 WHERE id=2")
    assert not engine.detect_contradiction_pairs("p", db)
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET sensitivity=0,owner_id=NULL WHERE id=2")
    assert not engine.detect_contradiction_pairs("p", db)
    for owner in ("qq:A", "qq:B"):
        db.save_memory("p", "一段新的原话", "嗯", ["今晚", "骑车"], owner_id=owner, emotion="开心")
    before = facts(db)
    assert isinstance(engine.consolidate("p", db), dict)
    assert facts(db) == before
    assert not cm.api_client.chat.called


def test_revoked_during_arbitration(tmp_path):
    cm = setup(tmp_path)

    async def remove(**kwargs):
        with cm.storage._get_connection() as c, c:
            c.execute("UPDATE memories SET proactive_use='no' WHERE id=2")
        return ANSWER

    cm.api_client.chat.side_effect = remove
    assert run(cm) == 0
    assert len(facts(cm.storage)) == 2


def test_gui_and_core_schedule_without_waiting_for_life_event(tmp_path):
    from src.services.life_clock import LifeClock
    from src.services.core_host import CoreRuntime
    from src.gui.background_wiring import BackgroundWiringMixin

    async def exercise():
        cm = setup(tmp_path)
        clock = LifeClock(cm, "p")
        clock.due = lambda: False
        original = clock.schedule_daily
        clock.schedule_daily = lambda: original(NOW)
        started, release = asyncio.Event(), asyncio.Event()

        async def blocked(**kwargs):
            started.set()
            await release.wait()
            return ANSWER

        cm.api_client.chat.side_effect = blocked
        original(NOW - timedelta(seconds=1))
        assert not hasattr(clock, "_daily_task")
        runtime = SimpleNamespace(stack=SimpleNamespace(life_clocks=[clock]))
        await asyncio.wait_for(CoreRuntime.life_tick(runtime), 1)
        await asyncio.wait_for(started.wait(), 2)
        task = clock._daily_task
        assert not task.done()
        BackgroundWiringMixin._check_life_clocks(SimpleNamespace(_life_clocks=[clock]))
        assert clock._daily_task is task
        release.set()
        await asyncio.wait_for(task, 3)
        assert cm.api_client.chat.await_count == 1
        gui = LifeClock(cm, "p")
        gui.due = lambda: False
        gui.schedule_daily = lambda: LifeClock.schedule_daily(gui, NOW)
        BackgroundWiringMixin._check_life_clocks(SimpleNamespace(_life_clocks=[gui]))
        await gui._daily_task
        assert cm.api_client.chat.await_count == 1

    asyncio.run(exercise())


def test_api_error_consumes_daily_claim(tmp_path):
    cm = setup(tmp_path)
    cm.api_client.chat.side_effect = TimeoutError("offline")
    assert run(cm) == 0
    assert len(facts(cm.storage)) == 2
    assert run(cm) == 0
    assert cm.api_client.chat.await_count == 1


def test_latest_pair_only_and_tie_break(tmp_path):
    cm = setup(tmp_path)
    put(cm.storage, "用户住在厦门")
    put(cm.storage, "用户住在苏州")
    with cm.storage._get_connection() as c, c:
        c.execute("UPDATE memories SET timestamp='2025-01-01T00:00:00'")
    engine = MemoryConsolidator()
    assert not engine.detect_contradiction_pairs("p", cm.storage, 0)
    assert [(a["id"], b["id"]) for a,b,_ in
            engine.detect_contradiction_pairs("p", cm.storage, 10)] == [(3,4)]
    assert run(cm) == 0  # 旧的重庆答案不能回写覆盖苏州。


def test_second_pair_revoked_before_prompt(tmp_path):
    cm = setup(tmp_path)
    put(cm.storage, "用户住在杭州", "qq:B")
    put(cm.storage, "用户住在上海", "qq:B")

    # B 的旧记录更早，使 B 先进入模型；其间撤回 A。
    with cm.storage._get_connection() as c, c:
        c.execute("UPDATE memories SET timestamp='2025-01-01T00:00:00' WHERE id=3")

    async def revoke(**kw):
        with cm.storage._get_connection() as c, c:
            c.execute("UPDATE memories SET proactive_use='no' WHERE id=1")
        return '{"supersede":true,"merged":"用户住在上海"}'

    cm.api_client.chat.side_effect = revoke
    assert run(cm) == 1
    assert cm.api_client.chat.await_count == 1
    assert facts(cm.storage)[-1][1] == "qq:B"


def test_same_entity_without_key_and_invalid_tags(tmp_path):
    cm = setup(tmp_path)
    db = cm.storage
    with db._get_connection() as c, c:
        c.execute("UPDATE memories SET entity_tags='invalid', user_msg='用户爱喝酸奶' WHERE id=1")
        c.execute("UPDATE memories SET entity_tags='[]', user_msg='用户爱喝咖啡' WHERE id=2")
    assert not MemoryConsolidator().detect_contradiction_pairs("p", db)
    for text in ("用户养的橘猫叫毛球", "用户给橘猫改名叫小雪"):
        db.save_memory("p", text, "（已记下）", ["橘猫"], owner_id="qq:A",
                       entities={"事物": ["橘猫"]}, kind="fact")
    pair, = MemoryConsolidator().detect_contradiction_pairs("p", db)
    assert pair[2] == ["橘猫"]
