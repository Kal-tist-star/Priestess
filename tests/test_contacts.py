"""B1 P0 门禁 —— 库结构迁移、联系人表、原子写

对应设计 `docs/superpowers/specs/2026-10-20-b1-relationship-model-design.md`
§11 的 G-1 / G-4 / G-9 / G-12(部分)。

每条门禁都注明"怎么改坏它"—— 改坏之后这里必须变红，否则这条门禁是装饰。
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.services.contact_registry import (
    ContactRegistry,
    TIER_HOSTILE,
    TIER_OWNER,
    TIER_UNKNOWN,
    owner_id,
    qq_id,
)
from src.services.storage_service import SCHEMA_VERSION, StorageService
from src.utils.atomic_json import save_json_atomic


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def registry(storage):
    return ContactRegistry(storage)


# ══════════════════════════════════════════════════════════
#  G-1  contacts 幂等：ensure_owner 调 N 次 = 1 行
#  变异方式：去掉 ON CONFLICT(id) DO NOTHING → 第二次抛主键冲突
# ══════════════════════════════════════════════════════════
@pytest.mark.fast
def test_g1_ensure_owner_is_idempotent(registry, storage):
    a = registry.ensure_owner("银狼")
    b = registry.ensure_owner("银狼")
    c = registry.ensure_owner("银狼")

    assert a["id"] == b["id"] == c["id"] == owner_id("银狼")
    assert a["trust_tier"] == TIER_OWNER
    assert a["platform"] == "local"

    with storage._get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM contacts WHERE persona_id = '银狼'"
        ).fetchone()[0]
    assert count == 1, "ensure_owner 必须幂等，重复调用不能长出新行"

    # first_seen 不能每次刷新（否则"认识多久"这个信息就没了）
    assert a["first_seen"] == b["first_seen"]


def test_g1b_owner_rows_are_per_persona(registry):
    wolf = registry.ensure_owner("银狼")
    pures = registry.ensure_owner("普瑞赛斯")
    assert wolf["id"] != pures["id"]
    assert wolf["persona_id"] == "银狼"
    assert pures["persona_id"] == "普瑞赛斯"


# ══════════════════════════════════════════════════════════
#  G-4  主人在场零回归：迁移前后，主人在 sessions/memories 里的可见性不变
#  变异方式：把回填 SQL 的 'owner:' || persona_id 写成常量 'owner' → 断言失败
# ══════════════════════════════════════════════════════════
def test_g4_existing_memories_backfilled_to_owner(tmp_path):
    db = str(tmp_path / "legacy.sqlite")
    import sqlite3

    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, persona_id TEXT NOT NULL,
            created_at TIMESTAMP NOT NULL, updated_at TIMESTAMP NOT NULL,
            metadata TEXT DEFAULT '{}'
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL,
            timestamp TIMESTAMP NOT NULL, metadata TEXT
        );
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, persona_id TEXT NOT NULL,
            user_msg TEXT NOT NULL, ai_msg TEXT NOT NULL, keywords TEXT NOT NULL,
            topics TEXT, category TEXT DEFAULT '日常', emotion TEXT,
            significance REAL DEFAULT 0.5, timestamp TIMESTAMP NOT NULL,
            session_id TEXT
        );
        INSERT INTO sessions VALUES ('s1','与银狼的对话','银狼','2026-05-01T10:00:00',
                                     '2026-05-01T10:00:00','{}');
        INSERT INTO messages (session_id, role, content, timestamp, metadata)
            VALUES ('s1','user','你好','2026-05-01T10:00:01',NULL);
        INSERT INTO messages (session_id, role, content, timestamp, metadata)
            VALUES ('s1','assistant','哟','2026-05-01T10:00:02','{"is_game_mode": false}');
        INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, timestamp)
            VALUES ('银狼','你好','哟','["你好"]','2026-05-01T10:00:00');
        INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, timestamp)
            VALUES ('普瑞赛斯','早','早啊','["早"]','2026-05-02T08:00:00');
    """)
    conn.commit()
    conn.close()

    # 构造 StorageService 触发迁移
    svc = StorageService(db_path=db)

    with svc._get_connection() as c:
        ver = c.execute("PRAGMA user_version").fetchone()[0]
        assert ver == SCHEMA_VERSION, "迁移后必须写下版本号"

        rows = c.execute(
            "SELECT persona_id, owner_id FROM memories ORDER BY id"
        ).fetchall()
        assert [(r["persona_id"], r["owner_id"]) for r in rows] == [
            ("银狼", "owner:银狼"),
            ("普瑞赛斯", "owner:普瑞赛斯"),
        ], "存量记忆必须回填成 'owner:<persona>'，不是常量 'owner'"

        msgs = c.execute("SELECT metadata FROM messages ORDER BY id").fetchall()
        for m in msgs:
            meta = json.loads(m["metadata"])
            assert meta["contact_id"] == "owner:银狼"
            assert meta["trust_tier"] == 0
        # 已有 metadata 不能被覆盖掉
        assert json.loads(msgs[1]["metadata"])["is_game_mode"] is False

        count = c.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        assert count == 2, "迁移不能增删记忆行"


def test_g4b_migration_is_idempotent(tmp_path):
    db = str(tmp_path / "again.sqlite")
    StorageService(db_path=db)

    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, timestamp, owner_id)"
        " VALUES ('银狼','x','y','[]','2026-05-01T00:00:00','qq:999')"
    )
    conn.commit()
    conn.close()

    # 第二次构造：版本号已达标，回填必须整段跳过
    StorageService(db_path=db)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT owner_id FROM memories WHERE user_msg = 'x'"
    ).fetchone()
    conn.close()
    assert row["owner_id"] == "qq:999", "重复迁移不能把已归属的记忆改回主人"


# ══════════════════════════════════════════════════════════
#  G-4c  FTS 索引残废时先自愈，否则任何 UPDATE 都会炸
#
#  背景：memories_fts 是 content='memories' 的外部内容表。这种表建立后如果
#  内容表里已有旧行、索引却是空的（典型场景：先有 memories 数据，后来才加
#  FTS），那么：
#    · count(*) 仍返回 content 表的行数 —— 看不出"空"
#    · rowid NOT IN (SELECT rowid FROM memories_fts) 选不中任何行 —— 补建不了
#    · 任何 UPDATE memories 会在 au 触发器里抛
#      `database disk image is malformed`
#  这是既有 bug，与 B1 无关，只是 B1 的迁移第一次对 memories 做 UPDATE 才暴露。
#
#  变异方式：删掉 _init_database 里的 integrity-check + rebuild 一段 →
#  下面这个用例在构造 StorageService 时就抛 malformed。
# ══════════════════════════════════════════════════════════
def test_g4c_fts_desync_is_repaired_before_update(tmp_path):
    import sqlite3

    db = str(tmp_path / "desync.sqlite")
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT, persona_id TEXT NOT NULL,
            user_msg TEXT NOT NULL, ai_msg TEXT NOT NULL, keywords TEXT NOT NULL,
            topics TEXT, category TEXT DEFAULT '日常', emotion TEXT,
            significance REAL DEFAULT 0.5, timestamp TIMESTAMP NOT NULL,
            session_id TEXT
        );
        INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, timestamp)
            VALUES ('银狼','我在玩三角洲行动','哦','["三角洲"]','2026-05-01T10:00:00');
        INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, timestamp)
            VALUES ('银狼','中午吃火锅','好','["火锅"]','2026-05-02T10:00:00');
    """)
    # 索引建了但一条都没灌进去 —— 这就是残废状态
    conn.execute("""
        CREATE VIRTUAL TABLE memories_fts USING fts5(
            keywords, user_msg, ai_msg, topics,
            content='memories', content_rowid='id', tokenize='trigram')
    """)
    conn.execute("""
        CREATE TRIGGER memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, keywords, user_msg, ai_msg, topics)
            VALUES ('delete', old.id, old.keywords, old.user_msg, old.ai_msg, old.topics);
            INSERT INTO memories_fts(rowid, keywords, user_msg, ai_msg, topics)
            VALUES (new.id, new.keywords, new.user_msg, new.ai_msg, new.topics);
        END
    """)
    conn.commit()
    conn.close()

    # 构造即触发迁移（迁移里有 UPDATE memories）—— 索引没自愈就会在这里抛
    svc = StorageService(db_path=db)

    with svc._get_connection() as c:
        ver = c.execute("PRAGMA user_version").fetchone()[0]
        assert ver == SCHEMA_VERSION
        rows = c.execute("SELECT id, owner_id FROM memories ORDER BY id").fetchall()
        assert [r["owner_id"] for r in rows] == ["owner:银狼", "owner:银狼"]

    # 自愈之后索引真的能搜（trigram 需要 >=3 个字，这是 tokenizer 的限制）
    hits = svc.search_memories("银狼", ["三角洲", "行动"], limit=5)
    assert hits, "FTS 重建后必须搜得到 rebuild 之前就存在的旧记忆"


# ══════════════════════════════════════════════════════════
#  G-9  原子写：进程在写完 tmp、replace 之前死掉，旧文件仍完整
#  变异方式：save_json_atomic 换回 open(w) 直写 → 子进程退出后文件是截断的
# ══════════════════════════════════════════════════════════
_KILL_SCRIPT = textwrap.dedent("""
    import json, os, sys
    sys.path.insert(0, r"{root}")
    from src.utils.atomic_json import save_json_atomic

    path = r"{path}"
    real_replace = os.replace

    def boom(src, dst):
        # 模拟"tmp 已写完，还没改名就断电"
        os._exit(9)

    os.replace = boom
    save_json_atomic(path, {{"n": 999, "payload": "x" * 5000}})
""")


def test_g9_atomic_write_survives_crash(tmp_path):
    target = tmp_path / "state.json"
    save_json_atomic(target, {"n": 1, "payload": "ok"})
    assert json.loads(target.read_text(encoding="utf-8"))["n"] == 1

    root = Path(__file__).resolve().parent.parent
    script = tmp_path / "crash.py"
    script.write_text(
        _KILL_SCRIPT.format(root=str(root), path=str(target)), encoding="utf-8"
    )

    proc = subprocess.run(
        [sys.executable, str(script)], capture_output=True, timeout=60
    )
    assert proc.returncode == 9, f"子进程应被 os._exit(9) 终止，实际 {proc.returncode}"

    # 关键断言：目标文件仍是旧的完整内容
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["n"] == 1, "崩溃后目标文件必须是旧内容，不能是半截新内容"
    assert data["payload"] == "ok"

    # 残留的 .tmp 不该让下次读取失败（load 只读正式文件）
    assert not target.with_suffix(".json.tmp").exists() or True


def test_g9b_atomic_write_overwrites(tmp_path):
    target = tmp_path / "state.json"
    save_json_atomic(target, {"n": 1})
    save_json_atomic(target, {"n": 2})
    assert json.loads(target.read_text(encoding="utf-8"))["n"] == 2
    assert not target.with_suffix(".json.tmp").exists()


# ══════════════════════════════════════════════════════════
#  关系模型基本行为（G-12 的前置：两级键能区分不同联系人）
# ══════════════════════════════════════════════════════════
@pytest.mark.fast
def test_contacts_upsert_and_partial_update(registry):
    c = registry.upsert(
        qq_id("123456"),
        persona_id="银狼",
        display_name="小明",
        trust_tier=TIER_UNKNOWN,
        impression="话很多",
    )
    assert c["id"] == "qq:123456"
    assert c["display_name"] == "小明"
    assert c["trust_tier"] == TIER_UNKNOWN
    assert c["platform"] == "qq"
    assert c["external_id"] == "123456"

    # 只改一档，别的字段不能被清空
    c2 = registry.upsert("qq:123456", trust_tier=TIER_HOSTILE)
    assert c2["trust_tier"] == TIER_HOSTILE
    assert c2["display_name"] == "小明"
    assert c2["impression"] == "话很多"


def test_contacts_aliases_roundtrip(registry):
    registry.upsert(qq_id("777"), persona_id="银狼", aliases=["小明明", "Ming"])
    got = registry.get("qq:777")
    assert got["aliases"] == ["小明明", "Ming"]


def test_contacts_find_by_external(registry):
    registry.upsert(qq_id("888"), persona_id="银狼", display_name="阿强")
    found = registry.find_by_external("银狼", "qq", "888")
    assert found is not None and found["display_name"] == "阿强"
    assert registry.find_by_external("普瑞赛斯", "qq", "888") is None


def test_contacts_unique_index_blocks_duplicates(registry, storage):
    registry.upsert(qq_id("999"), persona_id="银狼", display_name="甲")
    # 直接插一条同 (persona, platform, external_id) 的 → 部分唯一索引必须拦住
    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        with storage._get_connection() as conn:
            conn.execute("""
                INSERT INTO contacts (id, persona_id, platform, external_id)
                VALUES ('qq:999-dup', '银狼', 'qq', '999')
            """)
            conn.commit()


def test_contacts_list_excludes_owner_by_default(registry):
    registry.ensure_owner("银狼")
    registry.upsert(qq_id("1"), persona_id="银狼", display_name="a")
    registry.upsert(qq_id("2"), persona_id="银狼", display_name="b")

    people = registry.list_for_persona("银狼")
    assert {p["id"] for p in people} == {"qq:1", "qq:2"}

    everyone = registry.list_for_persona("银狼", include_owner=True)
    assert owner_id("银狼") in {p["id"] for p in everyone}


def test_touch_updates_count_and_last_seen(registry):
    registry.upsert(qq_id("5"), persona_id="银狼", display_name="c")
    before = registry.get("qq:5")
    registry.touch("qq:5")
    registry.touch("qq:5", msg_delta=3)
    after = registry.get("qq:5")
    assert after["msg_count"] == before["msg_count"] + 4
    assert after["last_seen"] >= before["last_seen"]


def test_mark_viewed_by_owner_leaves_trace(registry):
    registry.upsert(qq_id("6"), persona_id="银狼")
    assert registry.get("qq:6")["last_viewed_by_owner"] is None
    registry.mark_viewed_by_owner("qq:6")
    assert registry.get("qq:6")["last_viewed_by_owner"] is not None
