"""用户输入的原子提交、会话草稿和桌面恢复查询。"""
from datetime import datetime
from contextlib import closing, contextmanager
from pathlib import Path
import json
import os
import sqlite3
import tempfile
import uuid

from ..models.chat_message import ChatMessage
from ..utils.logger import get_logger

logger = get_logger(__name__)
INPUT_SCHEMA_VERSION = 8


class UserMessageSaveError(RuntimeError):
    """用户输入没有获得明确的提交结果，调用方必须保留输入。"""


class StorageInputMixin:
    @contextmanager
    def _draft_connection(self):
        """草稿由 Qt 防抖保存；遇写锁尽快反馈，保留连接的原等待策略。"""
        with self._get_connection() as conn:
            timeout = conn.execute('PRAGMA busy_timeout').fetchone()[0]
            conn.execute('PRAGMA busy_timeout=100')
            try:
                yield conn
            finally:
                conn.execute(f'PRAGMA busy_timeout={int(timeout)}')

    def _backup_before_input_migration(self):
        """在任何初始化写入前保留既有库的一致性快照，失败就不迁移。"""
        if not self.db_path.exists() or self.db_path.stat().st_size == 0:
            return
        source = sqlite3.connect(str(self.db_path))
        temporary = None
        try:
            has_input_tables = source.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='input_submissions'"
            ).fetchone()
            has_sessions = source.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone()
            if has_input_tables or not has_sessions:
                return
            backup = self.db_path.with_name(self.db_path.name + '.pre-a2a-v8.bak')
            if backup.exists():
                with closing(sqlite3.connect(str(backup))) as saved:
                    if saved.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise RuntimeError('输入迁移前备份校验失败')
                return
            fd, temporary = tempfile.mkstemp(prefix=backup.name + '.', suffix='.tmp',
                                             dir=self.db_path.parent)
            os.close(fd)
            with closing(sqlite3.connect(temporary)) as destination:
                source.backup(destination)
                if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise RuntimeError('输入迁移前备份校验失败')
            os.replace(temporary, backup)
            temporary = None
        finally:
            source.close()
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)

    def _migrate_input_state(self, conn):
        # 守卫不看 user_version：M1(kind) 回填把版本推到 9，而本迁移编号是 8，
        # 旧的 `>= INPUT_SCHEMA_VERSION` 会让**已升到 9 的库永久跳过建表**
        # （2026-12-11 实测：OperationalError: no such table: input_submissions，
        #  test_input_persistence 20 failed）。按表是否存在判断。
        if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='input_submissions'"
        ).fetchone():
            return
        try:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute("""
                CREATE TABLE IF NOT EXISTS desktop_drafts (
                    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
                    text TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS input_submissions (
                    submission_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE
                )
            """)
            current = conn.execute('PRAGMA user_version').fetchone()[0]
            conn.execute(f'PRAGMA user_version = {max(int(current), INPUT_SCHEMA_VERSION)}')
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    @staticmethod
    def _save_session_header(cursor, session, *, updated_at=None):
        # UPSERT 保留父记录身份；REPLACE 会触发消息/草稿的级联删除。
        cursor.execute("""
            INSERT INTO sessions (id, title, persona_id, created_at, updated_at, metadata)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                persona_id=excluded.persona_id, updated_at=excluded.updated_at,
                metadata=excluded.metadata
        """, (session.id, session.title, session.persona_id,
              session.created_at.isoformat(), (updated_at or session.updated_at).isoformat(),
              json.dumps(session.metadata or {}, ensure_ascii=False)))

    def commit_user_message(self, session, message, submission_id):
        """原子写会话/消息/幂等记录，并只清理本次提交对应的草稿。

        返回 (已提交的消息, 本次是否新增)。同一编号的重试保留原时间戳，
        冲突或写失败抛 UserMessageSaveError；此处不修改内存会话。
        """
        if not isinstance(submission_id, str) or not submission_id:
            raise UserMessageSaveError('缺少输入提交编号')
        metadata = dict(message.metadata or {}, submission_id=submission_id)
        committed = ChatMessage(message.role, message.content, message.timestamp, metadata)
        try:
            with self._get_connection() as conn:
                try:
                    conn.execute('BEGIN IMMEDIATE')
                    cursor = conn.cursor()
                    row = cursor.execute("""
                        SELECT s.session_id, m.role, m.content, m.timestamp, m.metadata
                        FROM input_submissions s JOIN messages m ON m.id=s.message_id
                        WHERE s.submission_id=?
                    """, (submission_id,)).fetchone()
                    if row is not None:
                        previous_meta = json.loads(row['metadata'] or '{}')
                        original_meta = {k: v for k, v in previous_meta.items()
                                         if k not in ('image_description', 'sticker_meaning')}
                        incoming_meta = {k: v for k, v in metadata.items()
                                         if k not in ('image_description', 'sticker_meaning')}
                        if (row['session_id'] != session.id or row['role'] != message.role
                                or row['content'] != message.content or original_meta != incoming_meta):
                            raise UserMessageSaveError('输入提交编号与原会话或内容不一致')
                        committed = ChatMessage(row['role'], row['content'],
                                                datetime.fromisoformat(row['timestamp']), previous_meta)
                        inserted = False
                    else:
                        self._save_session_header(cursor, session, updated_at=message.timestamp)
                        self._save_message(cursor, session.id, committed)
                        cursor.execute("""
                            INSERT INTO input_submissions(submission_id, session_id, message_id)
                            VALUES (?, ?, ?)
                        """, (submission_id, session.id, cursor.lastrowid))
                        inserted = True
                    cursor.execute('DELETE FROM desktop_drafts WHERE session_id=? AND revision=?',
                                   (session.id, submission_id))
                    conn.commit()
                    committed._stored_session = session.id
                    return committed, inserted
                except Exception:
                    conn.rollback()
                    raise
        except UserMessageSaveError:
            raise
        except Exception as error:
            logger.error('用户输入提交失败: %s', type(error).__name__)
            raise UserMessageSaveError('输入未能保存，请重试') from error

    def save_input_image_description(self, session_id, submission_id, description, meaning=None):
        """仅补充已提交附件的识别结果，不能创建或迁移用户消息。"""
        try:
            with self._get_connection() as conn:
                try:
                    conn.execute('BEGIN IMMEDIATE')
                    row = conn.execute("""
                        SELECT m.id, m.metadata FROM input_submissions s
                        JOIN messages m ON m.id=s.message_id
                        WHERE s.submission_id=? AND s.session_id=? AND m.role='user'
                    """, (submission_id, session_id)).fetchone()
                    if row is None:
                        conn.rollback()
                        return False
                    metadata = json.loads(row['metadata'] or '{}')
                    metadata['image_description'] = description
                    if meaning:
                        metadata['sticker_meaning'] = meaning
                    else:
                        metadata.pop('sticker_meaning', None)
                    conn.execute('UPDATE messages SET metadata=? WHERE id=?',
                                 (json.dumps(metadata, ensure_ascii=False), row['id']))
                    conn.commit()
                    return True
                except Exception:
                    conn.rollback()
                    raise
        except Exception as error:
            logger.error('图片描述保存失败: %s', type(error).__name__)
            return False

    def save_draft(self, session_id, text, revision=None):
        revision = revision or uuid.uuid4().hex
        try:
            with self._draft_connection() as conn:
                try:
                    conn.execute('BEGIN IMMEDIATE')
                    # 已提交版本的迟到防抖写不能复活草稿，也不能删掉后来的版本。
                    submitted = conn.execute("""
                        SELECT 1 FROM input_submissions WHERE submission_id=? AND session_id=?
                    """, (revision, session_id)).fetchone()
                    if submitted is None:
                        if text:
                            conn.execute("""
                                INSERT INTO desktop_drafts(session_id, text, revision, updated_at)
                                VALUES (?, ?, ?, ?) ON CONFLICT(session_id) DO UPDATE SET
                                    text=excluded.text, revision=excluded.revision,
                                    updated_at=excluded.updated_at
                            """, (session_id, text, revision, datetime.now().isoformat()))
                        else:
                            conn.execute('DELETE FROM desktop_drafts WHERE session_id=?', (session_id,))
                    conn.commit()
                    return True
                except Exception:
                    conn.rollback()
                    raise
        except Exception as error:
            logger.error('草稿保存失败: %s', type(error).__name__)
            return False

    def load_draft_record(self, session_id):
        with self._draft_connection() as conn:
            row = conn.execute('SELECT text, revision FROM desktop_drafts WHERE session_id=?',
                               (session_id,)).fetchone()
            return dict(row) if row is not None else None

    def load_draft(self, session_id):
        row = self.load_draft_record(session_id)
        return row['text'] if row else ''

    def delete_draft(self, session_id):
        return self.save_draft(session_id, '')

    def load_recent_desktop_session(self, persona_id):
        """桌面恢复专用；不改变外部通道按联系人选择会话的旧约定。"""
        with self._get_connection() as conn:
            rows = conn.execute("""
                SELECT id, metadata FROM sessions WHERE persona_id=?
                ORDER BY updated_at DESC, created_at DESC, id DESC
            """, (persona_id,)).fetchall()
            for row in rows:
                metadata = json.loads(row['metadata'] or '{}')
                if not metadata.get('contact_id'):
                    return self.load_session(row['id'])
        return None
