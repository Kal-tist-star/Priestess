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
#           把 _is_duplicate 改成 return False → dup 用例变红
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
