"""存储服务"""

import sqlite3
import json
import os
import threading
from datetime import datetime
from typing import List, Dict, Any, Optional
from contextlib import closing, contextmanager
from tempfile import TemporaryDirectory
from pathlib import Path

from ..models.chat_message import ChatMessage, ChatSession
from ..utils.logger import get_logger
from .storage_memory import StorageMemoryMixin
from . import storage_sync
from .storage_input import StorageInputMixin
from ..utils.state_lock import state_lock

logger = get_logger(__name__)

# 库结构版本 —— 用 PRAGMA user_version 记录，替代"全靠 ALTER TABLE try/except 猜"
#   0 = 从未标记过（本版本之前的老库）
#   1 = 基线：sessions / messages / memories + 8 条幂等 ALTER（引入版本号之前就存在）
#   2 = B1 P0：contacts 表 + memories.owner_id / visibility + 存量归属回填
#   3 = B1 P2：inbox 表（写入闸门）
#   4 = B2：inbox.dedup_key（重连重投去重）+ outbox 表（出站审核）
#   5 = 2026-10-27：qzone_requests 表（GUI core 模式 → core 的发说说交接）
#   6 = 2026-10-27：future_tasks / future_task_runs（定时任务）
#   7 = 2026-11-03：bridge_requests（角色卡上点「接上 QQ」→ core 的交接）
#   8 = 2026-11-12：desktop_drafts / input_submissions（草稿与输入提交）
#   9 = 2026-12-10：memories.kind（'fact' / 'utterance'）+ 存量按「用户」前缀回填
#  10 = 2026-12-14：正式回复使用账本
SCHEMA_VERSION = 10
_USAGE_VERSION = 10

# 每一步迁移自己的目标版本号。**不能都写 SCHEMA_VERSION**：老库（version=0）
# 跑完 P0 会把版本直接顶到最新，后面的步骤就永远进不去了。
_B1_P0_VERSION = 2
_B1_P2_VERSION = 3
_B2_VERSION = 4
_B5_VERSION = 5
_B6_VERSION = 6
_B7_VERSION = 7
_M1_KIND_VERSION = 9

# `fact_extractor.FACT_AI_MSG` 的镜像（存储层是底层，不能反过来 import 它 ——
# 会形成循环）。两处必须一致，`test_memory_kind_column` 有一条断言钉着；
# 想改标记得两边一起改，改漏了会红。
FACT_AI_MSG_MARK = "（已记下）"


class StorageService(StorageInputMixin, StorageMemoryMixin):
    """存储服务 — 线程级连接池 + WAL 模式"""

    def __init__(self, db_path: str = None):
        if db_path is None:
            from ..utils.path_utils import data_root
            db_path = str(data_root() / "chats.db")
        self.db_path = Path(db_path)
        from contextvars import ContextVar
        self._injected_rows = ContextVar("injected_memory_rows", default=())
        self._local = threading.local()  # 线程级连接池
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with state_lock(str(self.db_path) + '.schema'):
            self._backup_before_input_migration()
            self._init_database()

    def _init_database(self):
        """初始化数据库"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        with self._get_connection() as conn:
            cursor = conn.cursor()

            # 开启 WAL 模式 — 提升并发读写性能
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")

            from .memory_feedback import init_tables
            init_tables(conn)
            from . import life_projects
            life_projects.init_tables(conn)

            # 创建会话表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    persona_id TEXT NOT NULL,
                    created_at TIMESTAMP NOT NULL,
                    updated_at TIMESTAMP NOT NULL,
                    metadata TEXT DEFAULT '{}'
                )
            """)

            # 迁移：给旧表加 metadata 列（如果不存在）
            try:
                cursor.execute("ALTER TABLE sessions ADD COLUMN metadata TEXT DEFAULT '{}'")
            except Exception:
                pass  # 列已存在

            # 创建消息表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp TIMESTAMP NOT NULL,
                    metadata TEXT,
                    FOREIGN KEY (session_id) REFERENCES sessions (id) ON DELETE CASCADE
                )
            """)

            storage_sync.init_tables(conn)
            # 创建索引
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_session_id
                ON messages (session_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_messages_timestamp
                ON messages (timestamp)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_sessions_updated_at
                ON sessions (updated_at)
            """)

            # 创建记忆表 — 关键词索引的对话记忆
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    persona_id TEXT NOT NULL,
                    user_msg TEXT NOT NULL,
                    ai_msg TEXT NOT NULL,
                    keywords TEXT NOT NULL,
                    topics TEXT,
                    category TEXT DEFAULT '日常',
                    emotion TEXT,
                    significance REAL DEFAULT 0.5,
                    timestamp TIMESTAMP NOT NULL,
                    session_id TEXT
                )
            """)
            # 与 memory_origins 一样只附着于记忆行，旧数据不推测全文指纹。
            cursor.execute("""CREATE TABLE IF NOT EXISTS memory_long_fingerprints (
                memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
                digest BLOB NOT NULL)""")
            # 摘要进度和情景升级的回执随记忆行删除，在同一写事务内登记。
            cursor.execute("""CREATE TABLE IF NOT EXISTS memory_write_events (
                persona_id TEXT NOT NULL, owner_id TEXT NOT NULL, kind TEXT NOT NULL,
                event_key TEXT NOT NULL, memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                PRIMARY KEY (persona_id, owner_id, kind, event_key))""")
            # 兼容旧表：添加 category 列（如果不存在）
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN category TEXT DEFAULT '日常'")
            except sqlite3.OperationalError:
                pass  # 列已存在
            # 记忆衰减字段
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN last_recalled TIMESTAMP")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN recall_count INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 回访闭环（2026-10-27）：recall_count 只记"被检索到"（遥测），
            # 真正参与加分/抗遗忘的是 used_count —— 回复里真用上才 +1
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN used_count INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            # 记忆策略字段（Phase 2: 混合检索升级）
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN proactive_use TEXT DEFAULT 'yes'")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN sensitivity INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN evidence_count INTEGER DEFAULT 1")
            except sqlite3.OperationalError:
                pass
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN entity_tags TEXT DEFAULT '{}'")
            except sqlite3.OperationalError:
                pass
            # S1（2026-12-10）：这条记忆是「事实摘要」还是「对话原话」。
            # 原来靠 `user_msg.startswith("用户")` 猜，改一句 prompt 就静默失效。
            # 存量回填在 _migrate_m1_kind_backfill（user_version 9，只跑一次）。
            try:
                cursor.execute("ALTER TABLE memories ADD COLUMN kind TEXT DEFAULT 'utterance'")
            except sqlite3.OperationalError:
                pass
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_memories_persona
                ON memories (persona_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_memories_timestamp
                ON memories (timestamp)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_memories_category
                ON memories (persona_id, category)
            """)

            # FTS5 全文索引 — 加速关键词/内容检索
            # 使用 trigram 分词器：支持中文子串匹配（"上海" 能匹配 "在上海浦东"）
            try:
                cursor.execute("""
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                        keywords, user_msg, ai_msg, topics,
                        content='memories',
                        content_rowid='id',
                        tokenize='trigram'
                    )
                """)
                # 保持 FTS 索引与 memories 表同步的触发器
                cursor.execute("""
                    CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                        INSERT INTO memories_fts(rowid, keywords, user_msg, ai_msg, topics)
                        VALUES (new.id, new.keywords, new.user_msg, new.ai_msg, new.topics);
                    END
                """)
                cursor.execute("""
                    CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                        INSERT INTO memories_fts(memories_fts, rowid, keywords, user_msg, ai_msg, topics)
                        VALUES ('delete', old.id, old.keywords, old.user_msg, old.ai_msg, old.topics);
                    END
                """)
                cursor.execute("""
                    CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                        INSERT INTO memories_fts(memories_fts, rowid, keywords, user_msg, ai_msg, topics)
                        VALUES ('delete', old.id, old.keywords, old.user_msg, old.ai_msg, old.topics);
                        INSERT INTO memories_fts(rowid, keywords, user_msg, ai_msg, topics)
                        VALUES (new.id, new.keywords, new.user_msg, new.ai_msg, new.topics);
                    END
                """)
            except Exception as e:
                logger.warning(f"FTS5 初始化失败（回退到普通查询）: {e}")

            conn.commit()

            # ── B1 P0 迁移：版本号 + 联系人 + 记忆归属 ──────────────────
            self._migrate_b1_p0(conn, cursor)
            # ── B1 P2 迁移：inbox（写入闸门）────────────────────────────
            self._migrate_b1_p2(conn, cursor)
            # ── B2 迁移：inbox 去重键 + outbox（出站审核）───────────────
            self._migrate_b2(conn, cursor)
            # ── 2026-10-27：qzone_requests（GUI core 模式 → core 交接）──
            self._migrate_b5_qzone_requests(conn, cursor)
            # ── 2026-10-27：future_tasks / future_task_runs ─────────────
            self._migrate_b6_future_tasks(conn, cursor)
            # ── 2026-11-03：bridge_requests（角色卡"接上 QQ"→ core 执行）──
            self._migrate_b7_bridge_control(conn, cursor)
            # ── S1：memories.kind 存量回填（user_version 9，只跑一次）──────
            self._migrate_m1_kind_backfill(conn, cursor)
            self._migrate_input_state(conn)
            self._migrate_usage(conn)

    @staticmethod
    def _migrate_usage(conn):
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA user_version").fetchone()[0] > _USAGE_VERSION:
                logger.warning("数据库版本高于当前支持版本，跳过使用账本迁移")
                return
            conn.execute("""CREATE TABLE IF NOT EXISTS memory_usage_ledger (
                memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                reply_id TEXT NOT NULL, ts TEXT NOT NULL,
                PRIMARY KEY(memory_id, reply_id))""")
            columns = [(r[1], r[2], r[3], r[5]) for r in
                       conn.execute("PRAGMA table_info(memory_usage_ledger)")]
            if columns != [("memory_id", "INTEGER", 1, 1), ("reply_id", "TEXT", 1, 2),
                           ("ts", "TEXT", 1, 0)]:
                raise RuntimeError("unexpected memory_usage_ledger schema")
            # 兼容已建表的早期 v10 副本。孤儿记录不能再引用已删除记忆。
            if not any(r[2:5] == ("memories", "memory_id", "id") and r[6] == "CASCADE"
                       for r in conn.execute("PRAGMA foreign_key_list(memory_usage_ledger)")):
                conn.execute("""CREATE TABLE usage_upgrade (
                    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                    reply_id TEXT NOT NULL, ts TEXT NOT NULL, PRIMARY KEY(memory_id, reply_id))""")
                conn.execute("""INSERT INTO usage_upgrade SELECT l.* FROM memory_usage_ledger l
                                JOIN memories m ON m.id=l.memory_id""")
                lost = conn.execute("""SELECT (SELECT count(*) FROM memory_usage_ledger)
                                        - (SELECT count(*) FROM usage_upgrade)""").fetchone()[0]
                if lost:
                    logger.warning("账本升级跳过 %d 条已无记忆的记录", lost)
                conn.execute("DROP TABLE memory_usage_ledger")
                conn.execute("ALTER TABLE usage_upgrade RENAME TO memory_usage_ledger")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ledger_reply ON memory_usage_ledger(reply_id)")
            if "attempts" not in {r[1] for r in conn.execute("PRAGMA table_info(inbox)")}:
                conn.execute("ALTER TABLE inbox ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if conn.execute("PRAGMA user_version").fetchone()[0] < _USAGE_VERSION:
                conn.execute(f"PRAGMA user_version = {_USAGE_VERSION}")

    def _repair_fts_if_needed(self):
        """FTS 索引与内容表失同步时整体重建。

        为什么需要：memories_fts 是 content='memories' 的外部内容表，建表之后
        如果内容表里已有旧行、索引里却是空的（典型场景：先有 memories 数据，
        后来才加 FTS），会出现三个连锁症状 ——

          · count(*) 仍返回内容表行数，看不出"索引是空的"
          · `rowid NOT IN (SELECT rowid FROM memories_fts)` 选不中任何行，
            所以旧的"补建"写法永远补不进东西
          · **任何 UPDATE memories 都会在 au 触发器里抛
            `database disk image is malformed`**

        最后一条是致命的：B1 迁移第一次对 memories 做 UPDATE 就撞上它。

        为什么开独立连接：integrity-check 本身就是一条 INSERT，在同一连接里
        跑完不 commit 会把写事务一直挂着，后续任何连接都是 "database is
        locked"。这里的规则是"自查自清"，进来开连接、出去关连接。
        """
        import sqlite3 as _sqlite3

        try:
            conn = _sqlite3.connect(str(self.db_path), timeout=30)
        except Exception as e:
            logger.warning(f"FTS 自检连不上库（跳过）: {e}")
            return
        try:
            mem_rows = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
            if not mem_rows:
                return

            try:
                conn.execute(
                    "INSERT INTO memories_fts(memories_fts, rank) "
                    "VALUES('integrity-check', 1)"
                )
                conn.commit()
                return  # 索引是好的
            except _sqlite3.DatabaseError:
                conn.rollback()

            conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
            conn.commit()
            logger.info(f"FTS 索引与内容表不一致，已重建 {mem_rows} 条")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.warning(f"FTS 索引校验/重建失败（继续）: {e}")
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _migrate_b1_p0(self, conn, cursor):
        """B1 P0 —— 加版本号、contacts 表、memories 归属两列，并回填存量。

        幂等：靠 PRAGMA user_version 判断是否已执行，重复构造 StorageService
        不会重复回填。失败时整体回滚，不会留下"半迁移"的库。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0

        if current >= _B1_P0_VERSION:
            return

        # FTS 残废时，下面任何一条 UPDATE memories 都会炸。先自愈。
        self._repair_fts_if_needed()

        logger.info(f"数据库迁移: user_version {current} → {_B1_P0_VERSION}")
        try:
            # 1. 联系人表 —— "对面是谁"这一维
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS contacts (
                    id TEXT PRIMARY KEY,
                    persona_id TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT 'local',
                    external_id TEXT,
                    display_name TEXT,
                    aliases TEXT DEFAULT '[]',
                    relation TEXT DEFAULT 'stranger',
                    trust_tier INTEGER DEFAULT 2,
                    first_seen TIMESTAMP,
                    last_seen TIMESTAMP,
                    met_via TEXT,
                    impression TEXT,
                    note TEXT,
                    boundaries TEXT DEFAULT '[]',
                    msg_count INTEGER DEFAULT 0,
                    last_viewed_by_owner TIMESTAMP,
                    metadata TEXT DEFAULT '{}'
                )
            """)
            cursor.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_contacts_ext
                ON contacts (persona_id, platform, external_id)
                WHERE external_id IS NOT NULL
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_contacts_persona
                ON contacts (persona_id, trust_tier)
            """)

            # 2. 记忆归属两列。
            #    owner_id 不加 DEFAULT 'owner'：裸值 'owner' 匹配不到任何
            #    contact_id（真实键是 'owner:<persona>'），new 行若漏显式赋值会
            #    变成"谁都查不到"，比 NULL 更难排查。NULL 语义显式定义为
            #    "未归属 = 按迁移前的行为对所有对话可见"。
            for ddl in (
                "ALTER TABLE memories ADD COLUMN owner_id TEXT",
                "ALTER TABLE memories ADD COLUMN visibility TEXT DEFAULT 'shared'",
            ):
                try:
                    cursor.execute(ddl)
                except sqlite3.OperationalError:
                    pass  # 列已存在

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_memories_owner
                ON memories (persona_id, owner_id)
            """)

            # 3. 存量回填：167 条记忆全部属于主人
            cursor.execute("""
                UPDATE memories
                SET owner_id = 'owner:' || persona_id
                WHERE owner_id IS NULL OR owner_id = ''
            """)
            backfilled = cursor.rowcount

            # 4. 消息归属写 metadata（不建新表，见设计 §2.3）
            cursor.execute("""
                UPDATE messages
                SET metadata = json_set(
                        CASE WHEN metadata IS NULL OR metadata = '' THEN '{}' ELSE metadata END,
                        '$.contact_id', 'owner:' || (
                            SELECT s.persona_id FROM sessions s WHERE s.id = messages.session_id
                        ),
                        '$.trust_tier', 0
                    )
                WHERE session_id IN (SELECT id FROM sessions)
                  AND (metadata IS NULL OR json_extract(metadata, '$.contact_id') IS NULL)
            """)
            msgs = cursor.rowcount

            cursor.execute(f"PRAGMA user_version = {_B1_P0_VERSION}")
            conn.commit()
            logger.info(
                f"B1 P0 迁移完成: memories 回填 {backfilled} 行, messages 回填 {msgs} 行"
            )
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B1 P0 迁移失败，已回滚: {e}")
            raise

    def _migrate_b1_p2(self, conn, cursor):
        """B1 P2 —— inbox 表（所有跨来源写入的唯一入口）。

        为什么单独一张表而不是直接写 memories：QQ 一天几百条消息，写者会有
        GUI 线程、微信机器人线程、将来的 NapCat 线程三个来源。让它们各自
        `INSERT memories` 就是三个写者抢同一个库；而先进 inbox、由
        `WriteGate.drain()` 单线程消费，则并发问题变成排队问题。

        附带两个白拿的好处：
          · **对账** —— 断线时没被消费的东西还在 pending，重启不会消失。
            这是"答应了就一定能做到"的技术底座。
          · **审计** —— 每条记忆是谁的话、什么原因被丢弃，都留了痕。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0

        if current >= _B1_P2_VERSION:
            return

        logger.info(f"数据库迁移: user_version {current} → {_B1_P2_VERSION}")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS inbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TIMESTAMP NOT NULL,
                    kind TEXT NOT NULL,
                    contact_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    consumed_at TIMESTAMP,
                    error TEXT
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_inbox_status
                ON inbox (status, ts)
            """)
            cursor.execute(f"PRAGMA user_version = {_B1_P2_VERSION}")
            conn.commit()
            logger.info("B1 P2 迁移完成: inbox 表就绪")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B1 P2 迁移失败，已回滚: {e}")
            raise

    def _migrate_b2(self, conn, cursor):
        """B2 —— inbox 去重键 + outbox 出站审核表。

        **去重键为什么是必需项**：NapCat 断线重连后会重投最近的事件。没有
        `dedup_key` 的唯一索引，同一句"在吗"会进 inbox 两次、被回两次，
        而症状出现在半夜、表现为"她怎么把同一句话说了三遍"。这是 B2 最
        容易漏、也最难事后追查的一条。

        **outbox 为什么现在就建**：B2.0 是"只收不发"，但表结构属于数据层，
        分两次迁移只会让版本号多跳一级。表空着不产生任何行为，`enabled=false`
        时全链路零副作用（G-31）。

        `approved_by` 是 L0 的物证：没有它，任何一条消息都不许进 NapCat。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0

        if current >= _B2_VERSION:
            return

        logger.info(f"数据库迁移: user_version {current} → {_B2_VERSION}")
        try:
            # 幂等：列已存在时 sqlite 报 OperationalError，忽略
            try:
                cursor.execute("ALTER TABLE inbox ADD COLUMN dedup_key TEXT")
            except sqlite3.OperationalError:
                pass
            cursor.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_inbox_dedup
                ON inbox (dedup_key) WHERE dedup_key IS NOT NULL
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TIMESTAMP NOT NULL,
                    contact_id TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'text',
                    payload TEXT NOT NULL,
                    status TEXT DEFAULT 'pending',
                    approved_by TEXT,
                    approved_at TIMESTAMP,
                    sent_at TIMESTAMP,
                    error TEXT,
                    retry_count INTEGER DEFAULT 0
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_outbox_status
                ON outbox (status, ts)
            """)
            cursor.execute(f"PRAGMA user_version = {_B2_VERSION}")
            conn.commit()
            logger.info("B2 迁移完成: inbox.dedup_key + outbox 就绪")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B2 迁移失败，已回滚: {e}")
            raise

    def _migrate_b5_qzone_requests(self, conn, cursor):
        """2026-10-27 —— GUI(core 模式) → core 的「发说说」请求队列。

        为什么需要一张表：core 模式下 GUI 故意不持有 bridge（`background_wiring`
        会把 `qq_bridge` 清空），而 `post_qzone` 工具是 GUI 侧生成的。没有这条
        队列，工具只能回一句"我发不了"；有了它，GUI 只负责落一条 pending，
        core 的 30 秒拍钟取走、用真正的 bridge 发。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0
        if current >= _B5_VERSION:
            return
        logger.info(f"数据库迁移: user_version {current} → {_B5_VERSION}")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS qzone_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TIMESTAMP NOT NULL,
                    persona TEXT NOT NULL,
                    text TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'tool',
                    status TEXT NOT NULL DEFAULT 'pending',
                    tid TEXT,
                    error TEXT,
                    processed_at TIMESTAMP
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_qzone_requests_status
                ON qzone_requests (status, ts)
            """)
            cursor.execute(f"PRAGMA user_version = {_B5_VERSION}")
            conn.commit()
            logger.info("B5 迁移完成: qzone_requests 就绪")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B5 迁移失败，已回滚: {e}")
            raise

    def _migrate_b6_future_tasks(self, conn, cursor):
        """2026-10-27 —— 定时任务台账（Skills/Future Task 第二批）。

        为什么放 SQLite 而不是 JSON：任务要跨 GUI/core 两进程 claim、要有
        run 历史、失败状态和投递标记；JSON 抢锁做不到这些状态迁移。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0
        if current >= _B6_VERSION:
            return
        logger.info(f"数据库迁移: user_version {current} → {_B6_VERSION}")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS future_tasks (
                    id TEXT PRIMARY KEY,
                    persona TEXT NOT NULL,
                    title TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    schedule_kind TEXT NOT NULL DEFAULT 'once',
                    run_at TEXT NOT NULL,
                    weekdays TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'waiting',
                    allow_confirm_tools INTEGER NOT NULL DEFAULT 0,
                    catch_up TEXT NOT NULL DEFAULT 'run_once',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_run_at TEXT,
                    last_error TEXT,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    metadata TEXT NOT NULL DEFAULT '{}'
                )
            """)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS future_task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    scheduled_for TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    trigger TEXT NOT NULL DEFAULT 'schedule',
                    attempt INTEGER NOT NULL DEFAULT 0,
                    worker TEXT,
                    lease_until TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    output TEXT,
                    error TEXT,
                    trace TEXT,
                    desktop_delivered_at TEXT,
                    qq_delivered_at TEXT,
                    created_at TEXT NOT NULL,
                    UNIQUE(task_id, scheduled_for)
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_future_tasks_due
                ON future_tasks (status, run_at)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_future_runs_status
                ON future_task_runs (status, scheduled_for)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_future_runs_task
                ON future_task_runs (task_id, id)
            """)
            cursor.execute(f"PRAGMA user_version = {_B6_VERSION}")
            conn.commit()
            logger.info("B6 迁移完成: future_tasks / future_task_runs 就绪")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B6 迁移失败，已回滚: {e}")
            raise

    def _migrate_b7_bridge_control(self, conn, cursor):
        """bridge_requests：角色卡上的「接上 QQ」按钮 → core 执行（2026-11-03）。

        为什么要一张表而不是直接改配置：core 模式下桥活在 core 进程里，GUI
        没有桥。点了按钮得让 core 真的去 `start()`，并把失败原因说回来
        （端口被占 / token 没填 / NapCat 没开，界面要分得开）。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0
        if current >= _B7_VERSION:
            return
        logger.info(f"数据库迁移: user_version {current} → {_B7_VERSION}")
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS bridge_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    persona TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result TEXT,
                    processed_at TEXT
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_bridge_requests_status
                ON bridge_requests (status, id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_bridge_requests_persona
                ON bridge_requests (persona, id)
            """)
            cursor.execute(f"PRAGMA user_version = {_B7_VERSION}")
            conn.commit()
            logger.info("B7 迁移完成: bridge_requests 就绪")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"B7 迁移失败，已回滚: {e}")
            raise

    def _migrate_m1_kind_backfill(self, conn, cursor):
        """memories.kind 存量回填（S1，2026-12-10）。

        为什么必须回填：`_source_weight` 从"看文本前缀"改成"读 kind 列"之后，
        老库里那些以「用户」开头的摘要行 kind 还是默认的 ``utterance`` ——
        不打折了，等于**升级后排序反而倒退**。所以按旧判据把历史行认回来。

        判据取并集，两个都收：
          · ``ai_msg = '（已记下）'`` —— fact_extractor 的独有标记，最准
          · ``ltrim(user_msg) LIKE '用户%'`` —— 旧打折规则覆盖的历史行，
            收它是为了"升级前后排序一致"。单用这条会误伤真说了「用户协议
            好烦」之类的行，所以它只在这一步、只跑一次。

        ``kind IS NULL`` 的（建列前写入的老行）一并覆盖。
        """
        try:
            cursor.execute("PRAGMA user_version")
            current = int(cursor.fetchone()[0])
        except Exception:
            current = 0
        if current >= _M1_KIND_VERSION:
            return
        logger.info(f"数据库迁移: user_version {current} → {_M1_KIND_VERSION}")
        try:
            cursor.execute("""
                UPDATE memories
                   SET kind = 'fact'
                 WHERE COALESCE(kind, 'utterance') = 'utterance'
                   AND (ai_msg = ? OR ltrim(user_msg) LIKE '用户%')
            """, (FACT_AI_MSG_MARK,))
            marked = cursor.rowcount
            cursor.execute(f"PRAGMA user_version = {_M1_KIND_VERSION}")
            conn.commit()
            logger.info(f"M1 迁移完成: kind 列回填 {marked} 行")
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error(f"M1 迁移失败，已回滚: {e}")
            raise

    @contextmanager
    def _get_connection(self):
        """获取数据库连接（线程级复用，WAL 模式）"""
        conn = getattr(self._local, 'conn', None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            self._local.conn = conn
        try:
            yield conn
        finally:
            pass  # 不关闭，复用连接

    # 会话管理
    def save_session(self, session: ChatSession, incremental: bool = True) -> bool:
        """保存会话（增量模式：只写入新消息，不清空旧数据）

        增量模式避免多线程/多进程同时写入时的数据覆盖问题。
        微信端和PC端共享同一个数据库，任何一方的save_session都不能删除对方的消息。
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                self._save_session_header(cursor, session)

                if incremental:
                    # 增量模式：只插入DB中不存在的消息（按时间戳+角色+内容去重）
                    existing_ts = set()
                    cursor.execute(
                        "SELECT timestamp, role, content FROM messages WHERE session_id = ?",
                        (session.id,)
                    )
                    for row in cursor.fetchall():
                        existing_ts.add((row[0], row[1], row[2]))

                    prior = getattr(session, "_message_cursor", None)
                    new_session = not existing_ts and prior is None
                    stale = (prior and prior.session_id == session.id and
                             storage_sync.revision(conn, session.id) != prior.revision)
                    new_count = 0
                    for message in session.messages:
                        # 只跳过已经持久化的旧行，不能按列表长度跳过新插入的消息。
                        if stale and getattr(message, "_stored_session", None) == session.id:
                            continue
                        key = (message.timestamp.isoformat() if hasattr(message.timestamp, 'isoformat') else str(message.timestamp),
                               message.role, message.content)
                        if key not in existing_ts:
                            self._save_message(cursor, session.id, message)
                            existing_ts.add(key)
                            new_count += 1
                else:
                    # 全量模式（仅用于首次创建或显式重建）
                    cursor.execute("DELETE FROM messages WHERE session_id = ?", (session.id,))
                    for message in session.messages:
                        self._save_message(cursor, session.id, message)

                initial = None
                if incremental and new_session and new_count == len(session.messages):
                    initial = storage_sync.MessageCursor(
                        session.id, id(conn), storage_sync.revision(conn, session.id),
                        cursor.lastrowid if new_count else 0, new_count)
                conn.commit()
                if initial is not None:
                    session._message_cursor = initial
                for message in session.messages:
                    message._stored_session = session.id
                return True

        except Exception as e:
            if 'conn' in locals():
                conn.rollback()
            logger.error(f"保存会话失败: {e}")
            return False

    def save_summary_metadata(self, session, owner_id, prior, update):
        """只更新摘要字段，防止异步回调复活已删除会话或覆盖新进度。"""
        with self._memory_transaction() as conn:
            row = conn.execute("SELECT metadata FROM sessions WHERE id=? AND persona_id=?",
                               (session.id, session.persona_id)).fetchone()
            if not row:
                return False
            meta = json.loads(row[0] or "{}")
            if (meta.get("contact_id") or f"owner:{session.persona_id}") != owner_id:
                return False
            if any(meta.get(k) != v for k, v in prior.items()):
                return False
            meta.update(update)
            conn.execute("UPDATE sessions SET metadata=? WHERE id=?",
                         (json.dumps(meta, ensure_ascii=False), session.id))
        return True

    def load_session(self, session_id: str) -> Optional[ChatSession]:
        """加载会话"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # 加载会话信息
                cursor.execute("""
                    SELECT * FROM sessions WHERE id = ?
                """, (session_id,))
                session_row = cursor.fetchone()

                if not session_row:
                    return None

                # 创建会话对象
                try:
                    meta = json.loads(session_row["metadata"]) if session_row["metadata"] else {}
                except (json.JSONDecodeError, TypeError):
                    meta = {}

                session = ChatSession(
                    id=session_row["id"],
                    title=session_row["title"],
                    persona_id=session_row["persona_id"],
                    created_at=datetime.fromisoformat(session_row["created_at"]),
                    updated_at=datetime.fromisoformat(session_row["updated_at"]),
                    metadata=meta,
                )

                _, session.messages, session._message_cursor = storage_sync.read_page(conn, session)
                return session

        except Exception as e:
            logger.error(f"加载会话失败: {e}")
            return None

    def read_message_changes(self, session):
        """Read without advancing the displayed cursor on errors."""
        with self._get_connection() as conn:
            return storage_sync.read_page(conn, session)

    def load_latest_session_by_persona(self, persona_id: str,
                                       contact_id: str = None) -> Optional[ChatSession]:
        """按角色和联系人加载会话，未标记联系人的旧会话归主人。"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT s.id, COUNT(m.id) AS msg_count FROM sessions s
                    LEFT JOIN messages m ON m.session_id = s.id
                    WHERE s.persona_id=? AND json_valid(COALESCE(s.metadata, '{}'))
                      AND COALESCE(json_extract(s.metadata, '$.contact_id'), '') = ?
                    GROUP BY s.id ORDER BY msg_count DESC, s.updated_at DESC LIMIT 1
                """, (persona_id, contact_id or ""))
                row = cursor.fetchone()
                if row:
                    return self.load_session(row["id"])
                return None
        except Exception as e:
            logger.error(f"按人设加载会话失败: {e}")
            return None

    def load_qq_owner_messages(self, persona_id: str, limit: int = 120, *,
                               exclude_session_id: str = "", not_after: str = "",
                               include_misrouted: bool = False) -> List[ChatMessage]:
        """按时间读取该角色与主人的私聊，包括旧版本写进不同会话的消息。"""
        with self._get_connection() as conn:
            rows = conn.execute("""
                SELECT m.role, m.content, m.timestamp,
                    CASE WHEN json_valid(m.metadata) THEN m.metadata ELSE '{}' END AS metadata
                FROM messages m JOIN sessions s ON s.id = m.session_id
                WHERE (s.persona_id = ? OR ? OR m.role = 'user') AND s.id <> ?
                  AND m.role IN ('user', 'assistant')
                  AND CASE WHEN json_valid(s.metadata) THEN json_extract(s.metadata, '$.contact_id') END = ?
                  AND (? = '' OR m.timestamp <= ?)
                ORDER BY m.timestamp DESC, m.id DESC LIMIT ?
            """, (persona_id, include_misrouted, exclude_session_id, f"owner:{persona_id}",
                  not_after, not_after, limit)).fetchall()
        return [ChatMessage.from_dict({**dict(row), "metadata": json.loads(row["metadata"] or "{}")})
                for row in reversed(rows)]

    def delete_session(self, session_id: str) -> bool:
        """删除会话"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                conn.commit()
                return cursor.rowcount > 0
        except Exception as e:
            if 'conn' in locals():
                conn.rollback()
            logger.error(f"删除会话失败: {e}")
            return False

    def list_sessions(self, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        """列出会话"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT
                        s.id,
                        s.title,
                        s.persona_id,
                        s.created_at,
                        s.updated_at,
                        COUNT(m.id) as message_count,
                        MAX(m.timestamp) as last_message_time
                    FROM sessions s
                    LEFT JOIN messages m ON s.id = m.session_id
                    GROUP BY s.id
                    ORDER BY s.updated_at DESC
                    LIMIT ? OFFSET ?
                """, (limit, offset))

                sessions = []
                for row in cursor.fetchall():
                    sessions.append({
                        "id": row["id"],
                        "title": row["title"],
                        "persona_id": row["persona_id"],
                        "created_at": datetime.fromisoformat(row["created_at"]),
                        "updated_at": datetime.fromisoformat(row["updated_at"]),
                        "message_count": row["message_count"],
                        "last_message_time": datetime.fromisoformat(row["last_message_time"])
                            if row["last_message_time"] else None
                    })

                return sessions

        except Exception as e:
            logger.error(f"列出会话失败: {e}")
            return []

    # 消息管理
    def _save_message(self, cursor, session_id: str, message: ChatMessage):
        """保存消息"""
        cursor.execute("""
            INSERT INTO messages
            (session_id, role, content, timestamp, metadata)
            VALUES (?, ?, ?, ?, ?)
        """, (
            session_id,
            message.role,
            message.content,
            message.timestamp.isoformat(),
            json.dumps(message.metadata) if message.metadata else None
        ))

    def add_message(self, session_id: str, message: ChatMessage) -> bool:
        """添加消息"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                self._save_message(cursor, session_id, message)

                # 更新会话的更新时间
                cursor.execute("""
                    UPDATE sessions
                    SET updated_at = ?
                    WHERE id = ?
                """, (datetime.now().isoformat(), session_id))

                conn.commit()
                message._stored_session = session_id
                return True

        except Exception as e:
            if 'conn' in locals():
                conn.rollback()
            logger.error(f"添加消息失败: {e}")
            return False

    def update_last_ai_message(self, session_id: str, new_content: str) -> bool:
        """更新指定会话中最后一条 AI 消息的内容（用于微信端去掉动作描写后回写）"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                # 找到最后一条 assistant 消息的 id
                cursor.execute("""
                    SELECT id FROM messages
                    WHERE session_id = ? AND role = 'assistant'
                    ORDER BY timestamp DESC
                    LIMIT 1
                """, (session_id,))
                row = cursor.fetchone()
                if not row:
                    return False
                cursor.execute("""
                    UPDATE messages SET content = ? WHERE id = ?
                """, (new_content, row["id"]))
                conn.commit()
                return True
        except Exception as e:
            logger.error(f"更新AI消息失败: {e}")
            return False

    def get_session_messages(self, session_id: str, limit: int = 100) -> List[ChatMessage]:
        """获取会话消息"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT * FROM messages
                    WHERE session_id = ?
                    ORDER BY timestamp ASC
                    LIMIT ?
                """, (session_id, limit))

                messages = []
                for row in cursor.fetchall():
                    message = ChatMessage(
                        role=row["role"],
                        content=row["content"],
                        timestamp=datetime.fromisoformat(row["timestamp"]),
                        metadata=json.loads(row["metadata"]) if row["metadata"] else {}
                    )
                    messages.append(message)

                return messages

        except Exception as e:
            logger.error(f"获取消息失败: {e}")
            return []

    # 统计功能
    def get_session_stats(self, session_id: str) -> Dict[str, Any]:
        """获取会话统计信息"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # 获取消息统计
                cursor.execute("""
                    SELECT
                        COUNT(*) as total_messages,
                        COUNT(CASE WHEN role = 'user' THEN 1 END) as user_messages,
                        COUNT(CASE WHEN role = 'assistant' THEN 1 END) as ai_messages,
                        SUM(LENGTH(content)) as total_chars,
                        AVG(CASE WHEN role = 'user' THEN LENGTH(content) END) as avg_user_chars,
                        AVG(CASE WHEN role = 'assistant' THEN LENGTH(content) END) as avg_ai_chars
                    FROM messages
                    WHERE session_id = ?
                """, (session_id,))

                stats_row = cursor.fetchone()

                # 获取会话时间信息
                cursor.execute("""
                    SELECT created_at, updated_at
                    FROM sessions
                    WHERE id = ?
                """, (session_id,))
                time_row = cursor.fetchone()

                if not stats_row or not time_row:
                    return {}

                created_at = datetime.fromisoformat(time_row["created_at"])
                updated_at = datetime.fromisoformat(time_row["updated_at"])
                duration_hours = (updated_at - created_at).total_seconds() / 3600

                return {
                    "total_messages": stats_row["total_messages"] or 0,
                    "user_messages": stats_row["user_messages"] or 0,
                    "ai_messages": stats_row["ai_messages"] or 0,
                    "total_characters": stats_row["total_chars"] or 0,
                    "avg_user_chars": round(stats_row["avg_user_chars"] or 0, 1),
                    "avg_ai_chars": round(stats_row["avg_ai_chars"] or 0, 1),
                    "duration_hours": round(duration_hours, 1),
                    "created_at": created_at,
                    "updated_at": updated_at
                }

        except Exception as e:
            logger.error(f"获取统计信息失败: {e}")
            return {}

    def get_overall_stats(self) -> Dict[str, Any]:
        """获取总体统计信息"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # 总体统计
                cursor.execute("""
                    SELECT
                        COUNT(DISTINCT s.id) as total_sessions,
                        COUNT(m.id) as total_messages,
                        SUM(LENGTH(m.content)) as total_chars,
                        MIN(s.created_at) as first_session_time,
                        MAX(s.updated_at) as last_activity_time
                    FROM sessions s
                    LEFT JOIN messages m ON s.id = m.session_id
                """)

                stats_row = cursor.fetchone()

                # 活跃度统计
                cursor.execute("""
                    SELECT
                        DATE(created_at) as date,
                        COUNT(*) as session_count
                    FROM sessions
                    GROUP BY DATE(created_at)
                    ORDER BY date DESC
                    LIMIT 30
                """)

                activity_data = []
                for row in cursor.fetchall():
                    activity_data.append({
                        "date": row["date"],
                        "session_count": row["session_count"]
                    })

                if not stats_row:
                    return {}

                first_session = datetime.fromisoformat(stats_row["first_session_time"]) \
                    if stats_row["first_session_time"] else None
                last_activity = datetime.fromisoformat(stats_row["last_activity_time"]) \
                    if stats_row["last_activity_time"] else None

                total_days = (last_activity - first_session).days if first_session and last_activity else 0

                return {
                    "total_sessions": stats_row["total_sessions"] or 0,
                    "total_messages": stats_row["total_messages"] or 0,
                    "total_characters": stats_row["total_chars"] or 0,
                    "first_session": first_session,
                    "last_activity": last_activity,
                    "total_days": total_days,
                    "avg_messages_per_day": round(
                        (stats_row["total_messages"] or 0) / max(total_days, 1), 1
                    ),
                    "activity_data": activity_data
                }

        except Exception as e:
            logger.error(f"获取总体统计失败: {e}")
            return {}

    # 搜索功能
    def search_messages(self, query: str, limit: int = 50) -> List[Dict[str, Any]]:
        """搜索消息"""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT
                        m.*,
                        s.title as session_title
                    FROM messages m
                    JOIN sessions s ON m.session_id = s.id
                    WHERE m.content LIKE ?
                    ORDER BY m.timestamp DESC
                    LIMIT ?
                """, (f"%{query}%", limit))

                results = []
                for row in cursor.fetchall():
                    results.append({
                        "session_id": row["session_id"],
                        "session_title": row["session_title"],
                        "role": row["role"],
                        "content": row["content"],
                        "timestamp": datetime.fromisoformat(row["timestamp"]),
                        "metadata": json.loads(row["metadata"]) if row["metadata"] else {}
                    })

                return results

        except Exception as e:
            logger.error(f"搜索消息失败: {e}")
            return []

    # 清理功能
    def cleanup_old_sessions(self, days: int = 30) -> int:
        """清理旧会话"""
        try:
            from datetime import timedelta
            cutoff_date = datetime.now() - timedelta(days=days)

            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    DELETE FROM sessions
                    WHERE updated_at < ?
                """, (cutoff_date.isoformat(),))

                deleted_count = cursor.rowcount
                conn.commit()

                # 清理孤立的消息（如果有的话）
                cursor.execute("""
                    DELETE FROM messages
                    WHERE session_id NOT IN (SELECT id FROM sessions)
                """)
                conn.commit()

                return deleted_count

        except Exception as e:
            logger.error(f"清理会话失败: {e}")
            return 0

    def export_session(self, session_id: str, format: str = "json",
                       date_from: str = None, date_to: str = None) -> Optional[str]:
        """导出会话

        Args:
            session_id: 会话ID
            format: "json" | "txt" | "md" | "html"
            date_from: 起始日期 "YYYY-MM-DD"（可选）
            date_to: 结束日期 "YYYY-MM-DD"（可选）
        """
        session = self.load_session(session_id)
        if not session:
            return None

        # 按日期过滤
        messages = session.messages
        if date_from or date_to:
            filtered = []
            for msg in messages:
                msg_date = msg.timestamp.strftime("%Y-%m-%d")
                if date_from and msg_date < date_from:
                    continue
                if date_to and msg_date > date_to:
                    continue
                filtered.append(msg)
            messages = filtered

        if format == "json":
            data = session.to_dict()
            data["messages"] = [m.to_dict() for m in messages]
            data["export_stats"] = {
                "total_messages": len(messages),
                "user_messages": sum(1 for m in messages if m.role == "user"),
                "ai_messages": sum(1 for m in messages if m.role == "assistant"),
                "date_range": f"{date_from or '开始'} ~ {date_to or '结束'}",
            }
            return json.dumps(data, ensure_ascii=False, indent=2)
        elif format == "txt":
            lines = [
                f"会话: {session.title}",
                f"人设: {session.persona_id}",
                f"创建时间: {session.created_at}",
                f"更新时间: {session.updated_at}",
                f"消息数: {len(messages)}",
                ""
            ]

            for message in messages:
                time_str = message.timestamp.strftime("%Y-%m-%d %H:%M:%S")
                role_str = "你" if message.role == "user" else "AI"
                lines.append(f"[{time_str}] {role_str}: {message.content}")

            return "\n".join(lines)
        elif format == "md":
            user_count = sum(1 for m in messages if m.role == "user")
            ai_count = sum(1 for m in messages if m.role == "assistant")

            lines = [
                f"# {session.title}",
                "",
                f"- **人设**: {session.persona_id}",
                f"- **创建时间**: {session.created_at}",
                f"- **消息数**: {len(messages)}（你: {user_count}, AI: {ai_count}）",
                "",
                "## 对话记录",
                ""
            ]

            last_date = None
            for message in messages:
                # 日期分隔
                msg_date = message.timestamp.strftime("%Y-%m-%d")
                if msg_date != last_date:
                    lines.append(f"### 📅 {msg_date}")
                    lines.append("")
                    last_date = msg_date

                time_str = message.timestamp.strftime("%H:%M")
                role_str = "**你**" if message.role == "user" else "**AI**"
                lines.append(f"**{time_str}** {role_str}: {message.content}")
                lines.append("")

            return "\n".join(lines)
        elif format == "html":
            return self._export_html(session, messages)

        return None

    def _export_html(self, session, messages) -> str:
        """导出为 HTML 格式"""
        user_count = sum(1 for m in messages if m.role == "user")
        ai_count = sum(1 for m in messages if m.role == "assistant")

        html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>{session.title}</title>
<style>
body {{ font-family: 'Microsoft YaHei', sans-serif; max-width: 800px; margin: 0 auto; padding: 20px; background: #f5f5f5; }}
.header {{ background: #6c5ce7; color: white; padding: 20px; border-radius: 12px; margin-bottom: 20px; }}
.header h1 {{ margin: 0; font-size: 24px; }}
.header p {{ margin: 5px 0 0; opacity: 0.8; }}
.msg {{ margin: 12px 0; display: flex; }}
.msg.user {{ justify-content: flex-end; }}
.msg.ai {{ justify-content: flex-start; }}
.bubble {{ max-width: 70%; padding: 12px 16px; border-radius: 18px; word-break: break-word; }}
.msg.user .bubble {{ background: #6c5ce7; color: white; border-bottom-right-radius: 4px; }}
.msg.ai .bubble {{ background: white; color: #333; border: 1px solid #ddd; border-bottom-left-radius: 4px; }}
.time {{ font-size: 11px; color: #999; margin: 4px 8px; }}
.date-sep {{ text-align: center; color: #999; margin: 20px 0; font-size: 13px; }}
.stats {{ background: white; padding: 16px; border-radius: 8px; margin-bottom: 20px; }}
</style>
</head>
<body>
<div class="header">
<h1>{session.title}</h1>
<p>人设: {session.persona_id} | 消息数: {len(messages)}（你: {user_count}, AI: {ai_count}）</p>
</div>
<div class="stats">
<p>创建时间: {session.created_at.strftime('%Y-%m-%d %H:%M')}</p>
<p>最后更新: {session.updated_at.strftime('%Y-%m-%d %H:%M')}</p>
</div>
"""
        last_date = None
        for msg in messages:
            msg_date = msg.timestamp.strftime("%Y-%m-%d")
            if msg_date != last_date:
                html += f'<div class="date-sep">📅 {msg_date}</div>\n'
                last_date = msg_date

            role_class = "user" if msg.role == "user" else "ai"
            time_str = msg.timestamp.strftime("%H:%M")
            content = msg.content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
            html += f'<div class="msg {role_class}"><div class="bubble">{content}</div></div>\n'
            html += f'<div class="time" style="text-align: {"right" if msg.role == "user" else "left"}">{time_str}</div>\n'

        html += "</body></html>"
        return html

    # ================================================================
    # 自动备份系统
    # ================================================================

    def auto_backup_all(self, backup_dir: str = None) -> dict:
        """自动备份所有会话到专用备份目录

        返回: {"saved": N, "size": bytes, "dir": path}
        """
        if backup_dir is None:
            from ..utils.path_utils import data_root
            backup_dir = str(data_root() / "backups")
        backup_path = Path(backup_dir)
        backup_path.mkdir(parents=True, exist_ok=True)
        with state_lock(backup_path / "backup_info.json"):
            return self._write_backup(backup_path)

    def _write_backup(self, backup_path):
        count = 0
        total_size = 0

        # 备份数据库（最完整的格式）
        #
        # ⚠️ 必须走 sqlite3 的 backup API，不能用 shutil.copy2：
        #    本库是 WAL 模式，已提交的事务可能还留在 -wal 文件里没合并进主库，
        #    copy2 只拷主库文件 → 备份缺尾部数据（2026-10-24 实测 1149 条只拷到
        #    1144 条，缺 5 条）。backup API 走 SQLite 的一致性快照，不受 WAL 影响。
        db_backup = backup_path / "chats.db"
        if db_backup.resolve() == self.db_path.resolve():
            raise ValueError("备份目录不能指向活动数据库")
        with self._get_connection() as src_conn:
            self._verified_snapshot(src_conn, db_backup)
        total_size = db_backup.stat().st_size

        # 备份每个活跃会话为 Markdown（人类可读）
        sessions = self.list_sessions(limit=500)
        for s in sessions:
            sid = s.get("id", "")
            if not sid:
                continue
            try:
                md = self.export_session(sid, "md")
                if md:
                    persona = s.get("persona_id", "unknown")
                    title = s.get("title", sid[:8])
                    safe_name = f"{persona}_{sid[:8]}.md"
                    md_file = backup_path / safe_name
                    with open(md_file, "w", encoding="utf-8") as f:
                        f.write(md)
                    total_size += os.path.getsize(md_file)
                    count += 1
            except Exception:
                pass

        # 写备份索引
        index = {
            "time": datetime.now().isoformat(),
            "sessions": count,
            "total_size_bytes": total_size,
        }
        with open(backup_path / "backup_info.json", "w", encoding="utf-8") as f:
            json.dump(index, f, ensure_ascii=False, indent=2)

        return {"saved": count, "size": total_size, "dir": str(backup_path)}

    @staticmethod
    def _validate_snapshot(conn):
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("数据库完整性校验失败")
        for table, columns in (("sessions", "id, persona_id, title, updated_at"),
                               ("messages", "id, session_id, role, content, timestamp"),
                               ("memories", "id, persona_id, user_msg, ai_msg")):
            conn.execute(f"SELECT {columns} FROM {table} LIMIT 0")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("数据库存在无效关联")

    @classmethod
    def _verified_snapshot(cls, source, destination):
        with TemporaryDirectory(dir=destination.parent) as staging:
            snapshot = Path(staging) / "snapshot.db"
            with closing(sqlite3.connect(snapshot)) as target:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                cls._validate_snapshot(target)
            os.replace(snapshot, destination)

    def restore_from_backup(self, backup_dir: str = None) -> bool:
        """先验证备份并保留含 WAL 的回退副本，再通过 SQLite 恢复活动库。"""
        from ..utils.path_utils import data_root
        source = Path(backup_dir or data_root() / "backups") / "chats.db"
        if not source.is_file() or source.resolve() == self.db_path.resolve():
            return False
        try:
            with closing(sqlite3.connect(self.db_path)) as db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("ATTACH DATABASE ? AS snapshot", (str(source),))
                db.execute("BEGIN IMMEDIATE")
                db.execute("PRAGMA defer_foreign_keys=ON")
                schema_sql = ("SELECT type,name,sql FROM {}.sqlite_master "
                              "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")
                if (db.execute(schema_sql.format("main")).fetchall() !=
                        db.execute(schema_sql.format("snapshot")).fetchall() or
                        db.execute("PRAGMA main.user_version").fetchone() !=
                        db.execute("PRAGMA snapshot.user_version").fetchone()):
                    raise ValueError("快照结构与当前版本不同")
                if db.execute("PRAGMA snapshot.quick_check").fetchone()[0] != "ok":
                    raise ValueError("快照完整性校验失败")
                if db.execute("PRAGMA snapshot.foreign_key_check").fetchone():
                    raise ValueError("快照存在无效关联")
                # 写锁覆盖回退快照和导入。其他连接只能看到完整的前态或后态。
                with closing(sqlite3.connect(self.db_path)) as reader:
                    self._verified_snapshot(reader, Path(str(self.db_path) + ".before_restore"))
                tables = [r[1] for r in db.execute("PRAGMA main.table_list")
                          if r[2] == "table" and not r[1].startswith("sqlite_")]
                for name in tables:
                    table = '"' + name.replace('"', '""') + '"'
                    db.execute(f"DELETE FROM main.{table}")
                for name in tables:
                    table = '"' + name.replace('"', '""') + '"'
                    db.execute(f"INSERT INTO main.{table} SELECT * FROM snapshot.{table}")
                db.execute("DELETE FROM main.sqlite_sequence")
                db.execute("INSERT INTO main.sqlite_sequence SELECT * FROM snapshot.sqlite_sequence")
                if db.execute("PRAGMA main.foreign_key_check").fetchone():
                    raise ValueError("恢复数据关联校验失败")
                db.commit()
            return True
        except (OSError, sqlite3.Error, ValueError) as exc:
            logger.warning(f"恢复备份失败: {exc}")
            return False

    def get_all_messages_for_learning(self, persona_id: str, limit: int = 500,
                                      contact_id: str = None) -> list:
        """最近的完整问答，同一联系人、同一会话内配对，按时间正序返回。"""
        contact = contact_id or f"owner:{persona_id}"
        with self._get_connection() as conn:
            rows = conn.execute("""
                WITH turns AS (
                    SELECT m.id, m.timestamp, m.role, m.content, m.metadata,
                           LAG(m.metadata) OVER w AS prev_metadata,
                           LAG(m.role) OVER w AS prev_role, LAG(m.content) OVER w AS user,
                           LAG(m.timestamp) OVER w AS time
                    FROM messages m JOIN sessions s ON m.session_id=s.id
                    WHERE s.persona_id=:persona AND json_valid(COALESCE(s.metadata, '{}'))
                      AND COALESCE(json_extract(s.metadata, '$.contact_id'), :owner)=:contact
                    WINDOW w AS (PARTITION BY s.id ORDER BY m.timestamp, m.id)
                ) SELECT user, content AS ai, time FROM turns
                WHERE role='assistant' AND prev_role='user' AND trim(content) NOT IN ('','[已读不回]')
                  AND CASE WHEN json_valid(prev_metadata) THEN
                        COALESCE(json_extract(prev_metadata,'$.contact_id'), :contact) = :contact ELSE prev_metadata IS NULL END
                  AND CASE WHEN json_valid(metadata) THEN
                        COALESCE(json_extract(metadata,'$.contact_id'), :contact) = :contact ELSE metadata IS NULL END
                  AND CASE WHEN json_valid(metadata) THEN
                        NOT (COALESCE(json_extract(metadata,'$.is_error'),0)
                          OR COALESCE(json_extract(metadata,'$.proactive'),0)
                          OR COALESCE(json_extract(metadata,'$.silence'),0)) ELSE 1 END
                ORDER BY timestamp DESC, id DESC LIMIT :limit
            """, {"persona": persona_id, "owner": f"owner:{persona_id}", "contact": contact,
                  "limit": max(0, limit)})
            from .memory_feedback import matches
            rules = self.memory_rules(persona_id, contact)
            return list(reversed([dict(row) for row in rows if not any(
                row["time"] == rule["message_time"] or matches(row["user"], rule)
                or matches(row["ai"], rule) for rule in rules)]))

    def load_recent_private_inputs(self, persona_id: str, contact_id: str | None, *,
                                   before: str, limit: int) -> list:
        """返回同一角色和联系人的历史原话，最新的在前。旧桌面会话归主人。"""
        owner = f"owner:{persona_id}"
        contact = contact_id or owner
        if contact.startswith("qq:group:"):
            return []
        with self._get_connection() as conn:
            rows = conn.execute("""
                SELECT s.id AS session_id, m.timestamp, m.content
                FROM messages m JOIN sessions s ON s.id = m.session_id
                WHERE m.role = 'user' AND m.timestamp < :before
                  AND s.persona_id = :persona
                  AND CASE WHEN json_valid(COALESCE(s.metadata, '{}')) THEN
                        COALESCE(json_extract(s.metadata, '$.contact_id'), :owner) = :contact
                      ELSE 0 END
                  AND CASE WHEN json_valid(COALESCE(m.metadata, '{}')) THEN
                        COALESCE(json_extract(m.metadata, '$.contact_id'), :contact) = :contact
                        AND NOT COALESCE(json_extract(m.metadata, '$.is_group'), 0)
                      ELSE 0 END
                ORDER BY m.timestamp DESC, m.id DESC LIMIT :limit
            """, {"persona": persona_id, "owner": owner, "contact": contact,
                  "before": before, "limit": max(0, limit)})
            return [dict(row) for row in rows]

    # ── 数据库健康维护 ──

    def check_integrity(self) -> Dict[str, Any]:
        """数据库完整性检查

        Returns:
            {"ok": bool, "issues": list, "size_mb": float}
        """
        issues = []
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()

                # PRAGMA integrity_check
                cursor.execute("PRAGMA integrity_check")
                result = cursor.fetchone()
                if result[0] != "ok":
                    issues.append(f"完整性检查失败: {result[0]}")

                # 检查表是否存在
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
                tables = [row[0] for row in cursor.fetchall()]
                required = ["sessions", "messages", "memories"]
                for t in required:
                    if t not in tables:
                        issues.append(f"缺少表: {t}")

                # 检查索引
                cursor.execute("SELECT name FROM sqlite_master WHERE type='index'")
                indexes = [row[0] for row in cursor.fetchall()]

                # 数据库大小
                size_mb = self.db_path.stat().st_size / (1024 * 1024) if self.db_path.exists() else 0

                return {
                    "ok": len(issues) == 0,
                    "issues": issues,
                    "tables": tables,
                    "indexes": indexes,
                    "size_mb": round(size_mb, 2),
                }
        except Exception as e:
            return {"ok": False, "issues": [str(e)], "size_mb": 0}

    def vacuum(self) -> bool:
        """VACUUM 数据库（释放空间、碎片整理）"""
        try:
            with self._get_connection() as conn:
                conn.execute("VACUUM")
                logger.info("数据库 VACUUM 完成")
                return True
        except Exception as e:
            logger.warning(f"VACUUM 失败: {e}")
            return False
