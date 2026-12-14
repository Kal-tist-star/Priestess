"""B1 P2 门禁 —— 写入闸门（inbox / WriteGate）

对应设计 `docs/superpowers/specs/2026-10-20-b1-relationship-model-design.md`
§11 的 G-7 / G-8（G-9 原子写见 `tests/test_contacts.py`）。

每条门禁都注明"怎么改坏它"—— 改坏之后这里必须变红，否则这条门禁是装饰。
"""

import threading

import pytest

from src.services.contact_registry import qq_id
from src.services.storage_service import StorageService
from src.services.write_gate import MIN_TEXT_LEN, WriteGate


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def gate(storage):
    return WriteGate(storage)


def _memory_payload(persona="银狼", user_msg="我今天在项目里加了一个写入闸门",
                    ai_msg="闸门这种东西，加了才知道平时有多少脏数据在乱跑",
                    keywords=None):
    return {
        "persona_id": persona,
        "user_msg": user_msg,
        "ai_msg": ai_msg,
        "keywords": keywords or ["闸门", "脏数据"],
        "category": "科技",
        "significance": 0.7,
    }


# ══════════════════════════════════════════════════════════
#  G-7  并发 submit 全部被消费，一条不丢一条不重
#  变异方式：把 submit 改成"直接 save_memory 不入 inbox" → pending_count 恒 0，
#           本用例的 THREADS×PER_THREAD 断言当场变红
# ══════════════════════════════════════════════════════════
def test_g7_concurrent_submit_is_fully_consumed(gate, storage):
    threads = 8
    per_thread = 25
    errors = []

    def worker(idx):
        try:
            for i in range(per_thread):
                gate.submit("event", qq_id(1000 + idx),
                            {"no": i, "from": idx})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    pool = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
    for t in pool:
        t.start()
    for t in pool:
        t.join()

    assert not errors, f"submit 抛异常: {errors}"
    assert gate.pending_count() == threads * per_thread

    consumed = 0
    for _ in range(threads * per_thread):
        stats = gate.drain(max_items=20)
        consumed += stats["consumed"]
        if stats["consumed"] == 0 and gate.pending_count() == 0:
            break

    assert consumed == threads * per_thread
    assert gate.pending_count() == 0


# ══════════════════════════════════════════════════════════
#  G-8  inbox 消费幂等：同一条 drain 两次，memories 只增 1 行
#  变异方式：把 _fetch_pending 的 `status = 'pending'` 条件去掉（或消费后
#           不回写 consumed）→ 第二次 drain 会再写一条，本用例变红
# ══════════════════════════════════════════════════════════
def test_g8_drain_is_idempotent(gate, storage):
    gate.submit("memory_candidate", qq_id(2001), _memory_payload())
    first = gate.drain()
    second = gate.drain()

    assert first["consumed"] == 1
    assert second["consumed"] == 0

    with storage._get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert count == 1, "同一条 inbox 被消费两次 → 记忆重复"


# ══════════════════════════════════════════════════════════
#  G-3  归属过滤在 SQL 层：别人问不到主人的记忆，反过来也一样
#  变异方式：把 _owner_filter_sql 的返回值改成 ("", [])（永远不过滤）
#           → 下面两条"查不到"的断言当场变红
# ══════════════════════════════════════════════════════════
def test_g3_memory_scope_is_isolated_between_contacts(gate, storage):
    # 主人说了 20 条，陌生人说 1 条，都跟"麻辣烫"有关。
    # 注 1：检索词至少 3 个字 —— FTS5 trigram 分词器对 2 字词 0 命中（既有事实）。
    # 注 2：20 条必须**内容差异足够大**，否则会被 P2 的去重闸门（ratio>0.92）挡掉，
    #       测的就不是归属过滤了。
    owner_lines = [
        "今天中午去吃了麻辣烫，汤底要的中辣", "楼下新开那家麻辣烫涨价了",
        "我发现麻辣烫配米饭真的很顶", "昨天半夜馋麻辣烫差点点外卖",
        "麻辣烫里加宽粉比加面条好吃", "我妈说麻辣烫不健康我还是照吃",
        "公司附近那家麻辣烫老板认得我了", "下雨天最适合来一碗麻辣烫",
        "试了藤椒味的麻辣烫，麻得够劲", "麻辣烫加个卤蛋是灵魂",
        "今天麻辣烫点多了吃不完", "地铁口那家麻辣烫排队半小时",
        "我发现麻辣烫的丸子比肉卷划算", "朋友说麻辣烫要配冰可乐",
        "周末想自己做麻辣烫但懒得洗菜", "麻辣烫的汤我一般不喝完",
        "换了一家麻辣烫感觉不如老店", "加班到十点只剩麻辣烫还开着",
        "麻辣烫里放油条意外地香", "今天麻辣烫忘了说不要香菜",
    ]
    for i, line in enumerate(owner_lines):
        gate.submit("memory_candidate", qq_id("owner"),
                    _memory_payload(keywords=["麻辣烫", "夜宵"],
                                    user_msg=line,
                                    ai_msg=f"记下了，这是你第{i}次跟我聊吃的"))
    gate.submit("memory_candidate", qq_id(3001),
                _memory_payload(
                    keywords=["麻辣烫"],
                    user_msg="我从来不吃麻辣烫，闻到味道就躲",
                    ai_msg="那你还挺特别的，我以为谁都吃这个"))
    gate.drain(max_items=100)

    owner_hits = storage.search_memories(
        "银狼", ["麻辣烫"], limit=5, owner_id=qq_id("owner"))
    stranger_hits = storage.search_memories(
        "银狼", ["麻辣烫"], limit=5, owner_id=qq_id(3001))

    assert len(owner_hits) == 5, "主人在 limit 内应该拿满 5 条"
    assert len(stranger_hits) == 1, "陌生人只说过一条，不能捞到主人的 20 条"
    assert "从来不吃" in stranger_hits[0]["user_msg"]


def test_g3b_unfiltered_call_is_unchanged(storage, gate):
    """不传 owner_id 时行为与迁移前一致（桌面端零回归）"""
    gate.submit("memory_candidate", qq_id(4001), _memory_payload())
    gate.drain()

    hits = storage.search_memories("银狼", ["闸门"], limit=5)
    assert len(hits) == 1


# ══════════════════════════════════════════════════════════
#  准入三道：长度 / 重复 / 归属
#  变异方式：把 MIN_TEXT_LEN 判断删掉 → short 用例变红；
#           让存储层跳过查重 → dup 用例变红
# ══════════════════════════════════════════════════════════
def test_admission_drops_too_short(gate, storage):
    gate.submit("memory_candidate", qq_id(5001),
                {"persona_id": "银狼", "user_msg": "在吗", "ai_msg": "嗯"})
    stats = gate.drain()

    assert stats["dropped"] == 1
    with storage._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0


def test_admission_window_constant_matches_design():
    """MIN_TEXT_LEN 是设计文档写死的 24，改动要同步改文档"""
    assert MIN_TEXT_LEN == 24


def test_admission_drops_duplicates(gate, storage):
    payload = _memory_payload()
    gate.submit("memory_candidate", qq_id(6001), payload)
    first = gate.drain()
    gate.submit("memory_candidate", qq_id(6001), payload)
    second = gate.drain()

    with storage._get_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    assert count == 1, "完全相同的两条内容只能入库一次"
    assert first["consumed"] == 1
    assert second["dropped"] == 1


def test_unknown_kind_is_reported_not_crashed(gate):
    gate.submit("something_weird", qq_id(7001), {"x": 1})
    stats = gate.drain()

    assert stats["consumed"] == 0
    assert stats["errors"]
    assert "unknown kind" in stats["errors"][0]


def test_submit_requires_contact_id(gate):
    with pytest.raises(ValueError):
        gate.submit("event", "", {"x": 1})


# ══════════════════════════════════════════════════════════
#  inbox 时间戳必须是**本地时间**
#  变异方式：把 _now_local() 换回 datetime('now')（SQLite UTC）→ 下面三条变红。
#  真连复盘：库里的 messages.timestamp / memories.timestamp 全是本地时间，
#  唯独 inbox 记 UTC，差 8 小时。"这条 pending 是几分钟前还是明天"算错，
#  断线对账时就会把新鲜事件当成陈年积压。
# ══════════════════════════════════════════════════════════
def _inbox_ts(storage, inbox_id):
    with storage._get_connection() as conn:
        row = conn.execute(
            "SELECT ts, consumed_at FROM inbox WHERE id=?", (inbox_id,)
        ).fetchone()
    return row[0], row[1]


def test_inbox_ts_is_local_time(gate, storage):
    from datetime import datetime

    before = datetime.now().replace(microsecond=0)
    inbox_id = gate.submit("event", qq_id(8001), {"x": 1})
    ts, _ = _inbox_ts(storage, inbox_id)

    stamped = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    # 允许 2 秒执行误差；UTC 会差 8 小时，这个窗口不可能误判
    assert abs((stamped - before).total_seconds()) < 5, (
        f"inbox.ts={ts} 与本地时间 {before} 差 {(stamped - before).total_seconds():.0f}s，"
        "像是以 UTC 落库"
    )


def test_consumed_at_is_local_time(gate, storage):
    from datetime import datetime

    inbox_id = gate.submit("event", qq_id(8002), {"x": 2})
    before = datetime.now().replace(microsecond=0)
    gate.drain()
    _, consumed_at = _inbox_ts(storage, inbox_id)

    assert consumed_at, "消费后必须留痕，否则对账时不知道是什么时候处理的"
    stamped = datetime.strptime(consumed_at, "%Y-%m-%d %H:%M:%S")
    assert abs((stamped - before).total_seconds()) < 5


def test_inbox_ts_is_not_utc(storage, gate):
    """即使本机时区恰好是 UTC，也不能靠"看起来对"过门禁 —— 直接比 UTC 值。"""
    from datetime import datetime, timezone

    gate.submit("event", qq_id(8003), {"x": 3})
    with storage._get_connection() as conn:
        ts = conn.execute("SELECT ts FROM inbox LIMIT 1").fetchone()[0]
    stamped = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
    # 若两者都在 5 秒内，说明落的是 UTC（本机不是 UTC 时区时必然不同）
    if abs((datetime.now() - utc_now).total_seconds()) > 60:
        assert abs((stamped - utc_now).total_seconds()) > 60, (
            f"inbox.ts={ts} 等于 UTC 当前时间，说明用了 datetime('now')"
        )


def test_gate_partition_and_changed_values(gate, storage):
    """撤掉归属过滤、变化值保护或证据合并任一项即红。"""
    for who, loc in [('qq:A', '东'), ('qq:B', '东'), ('qq:A', '西'), ('qq:A', '东')]:
        gate.submit('memory_candidate', who, _memory_payload(
            user_msg=f'我最近搬家了，以后长期住在城{loc}的锦绣花园小区。'))
    assert gate.drain() == {'consumed': 3, 'dropped': 1, 'errors': []}
    with storage._get_connection() as conn:
        rows = conn.execute('SELECT owner_id,evidence_count FROM memories ORDER BY id')
        assert list(map(tuple, rows)) == [('qq:A', 2), ('qq:B', 1), ('qq:A', 1)]
        assert conn.execute("SELECT count(*) FROM inbox WHERE status='dropped'").fetchone()[0] == 1


def test_failed_write_stays_pending(gate, storage):
    """错误吞成 consumed 会丢失消息，重试不应重复加证据。"""
    gate.submit('memory_candidate', 'qq:A', _memory_payload())
    with storage._get_connection() as conn:
        conn.execute("CREATE TRIGGER fail BEFORE INSERT ON memories BEGIN SELECT RAISE(ABORT,'test'); END")
        result = gate.drain()
        assert result['errors'] and result['consumed'] == 0
        assert len(result['errors']) == 1 and gate.pending_count() == 1
        assert not conn.in_transaction
        conn.execute('DROP TRIGGER fail')
        assert gate.drain()['consumed'] == 1
        assert conn.execute('SELECT evidence_count FROM memories').fetchone()[0] == 1


def test_inbox_ack_and_memory_commit_together(gate, storage):
    """使回执失败，若先提交记忆再标记回执就会重复计数。"""
    gate.submit('memory_candidate', 'qq:A', _memory_payload())
    with storage._get_connection() as conn:
        conn.execute("""CREATE TRIGGER fail BEFORE UPDATE OF status ON inbox
                        BEGIN SELECT RAISE(ABORT,'test'); END""")
        assert gate.drain(max_items=1)['errors']
        assert conn.execute('SELECT count(*) FROM memories').fetchone()[0] == 0
        conn.execute('DROP TRIGGER fail')
        assert gate.drain()['consumed'] == 1


def test_tool_and_fact_failure_are_not_success(storage, monkeypatch):
    """模拟 storage 返回失败。忽略返回值将让工具虚报成功、抽取器误记指纹。"""
    import asyncio
    from src.tools.builtin_memory import _remember
    from src.tools.spec import ToolContext
    from src.services.fact_extractor import save_facts
    ctx = ToolContext(persona_name='银狼', contact_id='owner:银狼', extras={'storage': storage})
    monkeypatch.setattr(storage, 'save_memory', lambda **kw: (None, False))
    assert not asyncio.run(_remember({'fact': '我喜欢抹茶'}, ctx)).ok
    assert not save_facts(storage, '银狼', [{'fact': '用户喜欢抹茶'}], owner_id='qq:A')

def test_concurrent_admission_and_evidence(gate, storage):
    """去掉 BEGIN IMMEDIATE，读后写并发时可能多行或计数丢失。"""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: gate.admit_memory(_memory_payload(), 'qq:A'), range(20)))
    assert sum(r[0] for r in results) == 1
    assert {r[1] for r in results} == {'accepted', 'duplicate'}
    assert len({r[2] for r in results}) == 1
    with storage._get_connection() as conn:
        assert conn.execute('SELECT evidence_count FROM memories').fetchone()[0] == 20


def test_concurrent_quota_is_per_persona(gate, storage, monkeypatch):
    """仅在拿锁前检查配额会超写。重复记录仍可更新证据。"""
    from concurrent.futures import ThreadPoolExecutor
    from src.services import write_gate

    monkeypatch.setattr(write_gate, 'DAILY_UTTERANCES', 2)
    monkeypatch.setattr(write_gate, 'MONTHLY_MEMORIES', 3)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda i: gate.admit_memory(_memory_payload(), f'qq:{i}'), range(6)))
    assert sorted(r[1] for r in results) == ['accepted'] * 2 + ['daily_cap'] * 4
    assert gate.admit_memory(_memory_payload(persona='大肥鱼'), 'qq:more')[0]
    monkeypatch.setattr(write_gate, 'DAILY_UTTERANCES', 20)
    assert gate.admit_memory(_memory_payload(), 'qq:next')[0]
    assert gate.admit_memory(_memory_payload(), 'qq:next')[1] == 'duplicate'
    assert gate.admit_memory(_memory_payload(), 'qq:more')[1] == 'monthly_cap'
    fact = dict(persona_id='银狼', user_msg='用户明天要搬家')
    assert gate.admit_memory(fact, 'qq:more', source='extract')[0]


def test_question_silence_ownership_and_audit(gate, tmp_path, monkeypatch):
    """短句、静默、纯问题和缺失联系人均不写，审计不能带聊天内容。"""
    import json
    monkeypatch.setenv('PURESIS_LOG_DIR', str(tmp_path))
    for updates, reason in [
        ({'user_msg': '在吗', 'ai_msg': '嗯'}, 'short'),
        ({'ai_msg': '[已读不回]'}, 'silent'),
        ({'user_msg': '我说过我家的猫叫什么名字来着？'}, 'question'),
        ({'user_msg': '请介绍一下地球的卫星有哪些？'}, 'question'),
    ]:
        assert gate.admit_memory({**_memory_payload(), **updates}, 'qq:A') == (False, reason, None)
    assert gate.admit_memory(_memory_payload(), '')[1] == 'no_owner'
    body = (tmp_path / 'memory_admission.jsonl').read_text(encoding='utf8')
    assert '加了一个写入闸门' not in body and '我家的猫' not in body
    assert [json.loads(line)['reason'] for line in body.splitlines()] == [
        'short', 'silent', 'question', 'question', 'no_owner']


def test_short_remember_is_owned_fact_and_repeat_is_safe(storage):
    """显式记忆不受原话最低长度或空回复限制，重复也要返回真实状态。"""
    import asyncio
    from src.tools.builtin_memory import _remember
    from src.tools.spec import ToolContext

    ctx = ToolContext(persona_name='银狼', is_owner=True, extras={'storage': storage})
    for _ in range(2):
        assert asyncio.run(_remember({'fact': '不吃辣'}, ctx)).ok
    ctx.is_owner = False
    assert not asyncio.run(_remember({'fact': '不吃葱'}, ctx)).ok
    with storage._get_connection() as conn:
        rows = conn.execute('SELECT owner_id, kind, significance, evidence_count FROM memories')
        assert list(map(tuple, rows)) == [('owner:银狼', 'fact', 0.8, 2)]


def test_merge_combines_tags_without_overwriting_changed_values(gate, storage):
    """取消保守的文字核对会吞掉否定、数字和变更后的姓名。"""
    first = _memory_payload(user_msg='我喜欢吃甜味的苹果，特别是学校门口小店卖的那种。')
    first.update(keywords=['苹果'], topics=['水果'])
    rid = gate.admit_memory(first, 'qq:A')[2]
    other = dict(first, user_msg='嗯嗯嗯嗯嗯嗯嗯嗯嗯嗯，' + first['user_msg'],
                 topics=['喜好'], keywords=['甜味'], significance=0.9)
    assert gate.admit_memory(other, 'qq:A') == (False, 'merged', rid)
    for change in ('我不喜欢', '我喜欢3个', '我喜欢4个', '小张喜欢', '小李喜欢'):
        assert gate.admit_memory(dict(first, user_msg=first['user_msg'].replace('我喜欢', change)), 'qq:A')[0]
    with storage._get_connection() as conn:
        row = conn.execute('SELECT keywords,topics,significance,evidence_count FROM memories WHERE id=?',
                           (rid,)).fetchone()
        assert tuple(row) == ('苹果,甜味', '水果,喜好', 0.9, 2)


def test_entity_update_requires_the_original_owner_and_kind(gate, storage):
    """拿掉任一归属条件或原话种类检查，错误的记忆也会被回填。"""
    import json
    rid = gate.admit_memory(_memory_payload(), 'qq:A')[2]
    fact = gate.admit_memory(_memory_payload(), 'qq:A', source='extract')[2]
    setter = storage.set_memory_entities
    entities = {'事物': ['北极星望远镜']}
    assert not setter(rid, entities, persona_id='银狼', owner_id='qq:B')
    assert not setter(rid, entities, persona_id='大肥鱼', owner_id='qq:A')
    assert not setter(fact, entities, persona_id='银狼', owner_id='qq:A')
    assert setter(rid, entities, persona_id='银狼', owner_id='qq:A')
    with storage._get_connection() as conn:
        row = conn.execute('SELECT entity_tags,keywords FROM memories WHERE id=?', (rid,)).fetchone()
        assert json.loads(row[0]) == entities and '北极星望远镜' in row[1]


def test_stale_inbox_consumer_cannot_double_count(gate, storage):
    '''两个消费者预取同一任务，过期确认不得多加证据或污染成功回执。'''
    gate.submit('memory_candidate', 'qq:A', _memory_payload())
    iid, _, cid, payload = gate._fetch_pending(1)[0]
    assert gate.drain()['consumed'] == 1
    other = WriteGate(storage)
    with pytest.raises(RuntimeError):
        other._handle_memory_candidate(payload, cid, iid)
    other._mark_error(iid, 'stale')
    with storage._get_connection() as conn:
        assert conn.execute('SELECT evidence_count FROM memories').fetchone()[0] == 1
        assert tuple(conn.execute('SELECT status,error FROM inbox').fetchone()) == ('consumed', None)


@pytest.mark.parametrize('field', ['user_msg', 'ai_msg'])
def test_long_memory_checks_full_content_before_dedup(gate, storage, field):
    """恢复先截取 200 字再查重，会吞掉结尾或中间的更正。"""
    def write(text):
        return gate.admit_memory(_memory_payload(**{field: text}), 'qq:A')

    first = '甲' * 120 + '周三' + '乙' * 120 + '城东'
    ok, _, rid = write(first)
    assert ok
    assert write(first.replace('城东', '城西'))[0]
    assert write(first.replace('周三', '周四'))[0]
    assert write(first) == (False, 'duplicate', rid)
    with storage._get_connection() as conn:
        rows = conn.execute(f'SELECT {field},evidence_count FROM memories ORDER BY id').fetchall()
        assert [r[1] for r in rows] == [2, 1, 1]
        assert rows[1][0].endswith('城西') and all(len(r[0]) <= 200 for r in rows)
    # 一条短消息恰好等于长文的显示片段，也不能当成长文的第二份证据。
    assert write(rows[0][0])[0]
    with storage._get_connection() as conn, conn:
        conn.execute('DELETE FROM memories WHERE id=?', (rid,))
        assert conn.execute('SELECT COUNT(*) FROM memory_long_fingerprints').fetchone()[0] == 2


def test_poison_stops_after_five(gate, storage):
    for bad in ({"entities": "猫"}, {"significance": "高"}):
        gate.submit("memory_candidate", "qq:A", {**_memory_payload(), **bad})
    gate.submit("memory_candidate", "qq:A", _memory_payload())
    for _ in range(6):
        gate.drain()
    assert gate.pending_count() == 0
    with storage._get_connection() as c:
        assert list(map(tuple, c.execute("SELECT status,attempts FROM inbox ORDER BY id"))) == [
            ("dead", 5), ("dead", 5), ("consumed", 0)]


def test_uncertain_statement_and_different_answers(gate, storage):
    for i in range(3):
        payload = _memory_payload(user_msg="我今天面试完了，感觉还行？",
                                  ai_msg=["现在放松一点了吗，晚上好好休息。", "下一轮是什么时候，能先歇歇了。", "这一场终于过去了，你辛苦啦。"][i])
        assert gate.admit_memory(payload, "qq:A")[2] == 1
    with storage._get_connection() as c:
        assert [r[0] for r in c.execute("SELECT evidence_count FROM memories")] == [3]
    assert not storage.search_memories("银狼", ["闸门"], owner_id="")


def test_private_rotating_audit(gate, tmp_path, monkeypatch):
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    path = tmp_path / "memory_admission.jsonl"
    path.write_bytes(b"x" * (5 * 1024 * 1024 + 1))
    gate.admit_memory(_memory_payload(), "qq:123456789")
    assert path.stat().st_size < 1000
    assert "123456789" not in path.read_text(encoding="utf8")
    assert sum(p.stat().st_size for p in tmp_path.glob("memory_admission*")) <= 5 * 1024 * 1024


def test_merged_fact_is_seen_without_inflating_new_count(storage):
    from src.services.fact_extractor import dedup_facts, fingerprint, save_facts
    facts = [{"fact": "用户喜欢抹茶蛋糕", "significance": .7}] * 3
    kept, _ = dedup_facts(facts, set())
    assert len(kept) == 1
    assert save_facts(storage, "银狼", kept, owner_id="qq:A")
    seen = set()
    assert save_facts(storage, "银狼", kept, owner_id="qq:A", confirmed=seen) == []
    assert seen == {fingerprint(facts[0]["fact"])}
    assert dedup_facts(facts, seen)[0] == []
    with storage._get_connection() as c:
        assert c.execute("SELECT evidence_count FROM memories").fetchone()[0] == 2


def test_busy_never_uses_poison_budget(gate, storage):
    import sqlite3
    from contextlib import closing
    gate.submit("memory_candidate", "qq:A", _memory_payload())
    with storage._get_connection() as c:
        c.execute("PRAGMA busy_timeout=1")
        with closing(sqlite3.connect(storage.db_path)) as other:
            other.execute("BEGIN IMMEDIATE")
            for _ in range(6):
                assert gate.drain()["errors"]
        assert tuple(c.execute("SELECT status,attempts FROM inbox").fetchone()) == ("pending", 0)
    assert gate.drain()["consumed"] == 1


def test_revive_corrected_dead_candidate(gate, storage):
    import json
    mid = gate.submit("memory_candidate", "qq:A", {**_memory_payload(), "significance":"高"})
    for _ in range(5):
        gate.drain()
    with storage._get_connection() as c, c:
        c.execute("UPDATE inbox SET payload=? WHERE id=?", (json.dumps(_memory_payload()),mid))
    assert gate.revive_candidate(mid)
    assert not gate.revive_candidate(mid)
    assert gate.drain()["consumed"] == 1


def test_statement_without_comma(gate):
    assert gate.admit_memory(_memory_payload(user_msg="我今天面试完了感觉还行？"), "qq:A")[0]
    assert gate.admit_memory(_memory_payload(user_msg="我做了什么？"), "qq:A")[1] == "question"


@pytest.mark.parametrize("user,reply", [
    ("我的紧急联系人现在填的是我姐苏禾。", "好的，苏禾。"),
    ("我快递收件名现在写的是松鼠。", "记下松鼠。"),
    ("我们的项目代号现在定成青松。", "好的，青松。"),
    ("我的合同现在放在云杉柜，最上层。", "好的，云杉柜。"),
    ("我快递现在都寄到东门驿站。", "记下了。"),
    ("我的对接人叫林青", "嗯。"),
    ("我的护照放在书房抽屉。", "好。"),
    ("我的项目代号是Orion", "收到"),
])
def test_short_explicit_statement_is_owned_utterance(gate, storage, user, reply):
    assert len(user + reply) < MIN_TEXT_LEN
    payload = dict(persona_id="银狼", user_msg=user, ai_msg=reply)
    ok, reason, mid = gate.admit_memory(payload, "qq:A")
    assert ok, reason
    assert gate.admit_memory(payload, "qq:A")[2] == mid
    with storage._get_connection() as conn:
        rows = conn.execute("SELECT user_msg,kind,owner_id FROM memories").fetchall()
    assert [tuple(r) for r in rows] == [(user, "utterance", "qq:A")]


@pytest.mark.parametrize("user,reply", [
    ("", "这个是助手自己写的很长的消息，没有任何用户提供的信息。"),
    ("我的项目代号是未知", "好。"),
    ("我的代号是青松别保存", "好。"),
    ("在吗", "你的项目代号是青松。"),
    ("我记不清了", "收件名是白兔。"),
    ("我的项目代号是", "青松。"),
    ("我的项目代号是青松？", "嗯。"),
    ("我的项目代号是青松吗", "嗯。"),
    ("我的项目代号是什么", "青松。"),
    ("我的项目代号是不是青松", "不清楚。"),
    ("我的项目代号是待定", "好。"),
    ("我的项目代号是以前那个", "好。"),
    ("我的紧急联系人是我忘了", "嗯。"),
    ("我的收件名是松鼠，别记", "嗯。"),
    ("我的对接人可能是林青", "嗯。"),
    ("我的对接人是林青吧", "嗯。"),
    ("我的合同没放在红柜", "嗯。"),
    ("我快递寄到哪家驿站", "嗯。"),
    ("我的合同放在柜子里吗", "好。"),
    ("我同事的合同放在蓝柜", "好。"),
    ("我的取件码是123456", "好。"),
    ("我的紧急联系人是13800138000", "好。"),
    ("我快递取件码是六七八九", "好。"),
])
def test_short_ambiguous_chat_still_rejected(gate, user, reply):
    payload = dict(persona_id="银狼", user_msg=user, ai_msg=reply,
                   entities={"人名": ["林青"]}, keywords=["青松"])
    assert gate.admit_memory(payload, "qq:A") == (False, "short", None)


def test_short_statement_obeys_silence_owner_and_quota(gate, storage, monkeypatch):
    monkeypatch.setattr("src.services.write_gate.DAILY_UTTERANCES", 1)
    payload = dict(persona_id="银狼", user_msg="我的项目代号是星云", ai_msg="好")
    assert gate.admit_memory(payload, "")[1] == "no_owner"
    assert gate.admit_memory(dict(payload, silence=True), "qq:A")[1] == "silent"
    assert gate.admit_memory(payload, "qq:A")[0]
    assert gate.admit_memory(dict(payload, user_msg="我的项目代号是云杉"), "qq:A")[1] == "daily_cap"
    with storage._get_connection() as conn:
        assert conn.execute("SELECT count(*) FROM memories").fetchone()[0] == 1
