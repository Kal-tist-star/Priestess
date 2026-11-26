"""输入提交与草稿的真实 SQLite 行为；仅用临时数据库。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
import time
from unittest.mock import MagicMock

import pytest

from src.core.chat_manager import ChatManager, UserMessageSaveError
from src.models.chat_message import ChatMessage, ChatSession
from src.services.storage_service import StorageService


@pytest.fixture
def storage(tmp_path):
    value = StorageService(str(tmp_path / 'input.db'))
    yield value
    connection = getattr(value._local, 'conn', None)
    if connection:
        connection.close()


def manager(storage):
    value = ChatManager.__new__(ChatManager)
    value.storage = storage
    value.current_session = ChatSession('one', '对话', '银狼')
    value.is_game_mode = False
    value._get_proactive = MagicMock(return_value=MagicMock())
    value._get_life_sim = MagicMock(return_value=MagicMock())
    value._get_mood_engine = MagicMock(return_value=MagicMock())
    value._get_homeostasis = MagicMock(return_value=MagicMock())
    return value


def test_prepare_and_commit_are_separate_and_retry_is_idempotent(storage):
    cm = manager(storage)
    pending = cm.prepare_user_message('你好', submission_id='revision-1')
    assert cm.current_session.messages == []
    assert storage.load_session('one') is None
    committed, inserted = storage.commit_user_message(cm.current_session, pending, 'revision-1')
    assert inserted
    assert cm.current_session.messages == []
    cm.accept_user_message(cm.current_session, committed, inserted)
    retry = cm.add_user_message('你好', submission_id='revision-1')
    assert retry is committed
    assert len(cm.current_session.messages) == 1
    assert len(storage.load_session('one').messages) == 1
    cm._get_proactive().note_user_reply.assert_called_once()
    cm._get_homeostasis().satisfy.assert_called_once_with('chat')


def test_message_write_failure_rolls_back_header_and_memory(storage, monkeypatch):
    cm = manager(storage)
    original = storage._save_message

    def fail_after_insert(*args):
        original(*args)
        raise sqlite3.OperationalError('synthetic full disk')

    monkeypatch.setattr(storage, '_save_message', fail_after_insert)
    with pytest.raises(UserMessageSaveError):
        cm.add_user_message('不能丢失', submission_id='failed-1')
    assert cm.current_session.messages == []
    assert storage.load_session('one') is None
    cm._get_proactive.assert_not_called()
    cm._get_life_sim.assert_not_called()
    with storage._get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM input_submissions').fetchone()[0] == 0
        assert not conn.in_transaction
    monkeypatch.setattr(storage, '_save_message', original)
    cm.add_user_message('不能丢失', submission_id='failed-1')
    assert len(storage.load_session('one').messages) == 1


@pytest.mark.parametrize('change', ['content', 'session', 'metadata'])
def test_reused_submission_id_cannot_target_different_input(storage, change):
    cm = manager(storage)
    cm.add_user_message('第一条', submission_id='fixed-id')
    if change == 'session':
        cm.current_session = ChatSession('two', '另一对话', '流萤')
    if change == 'metadata':
        cm.is_game_mode = True
    with pytest.raises(UserMessageSaveError):
        cm.add_user_message('第二条' if change == 'content' else '第一条', submission_id='fixed-id')
    assert [m.content for m in storage.load_session('one').messages] == ['第一条']
    assert storage.load_session('two') is None


def test_same_text_is_distinct_when_submission_ids_differ(storage):
    cm = manager(storage)
    first = cm.add_user_message('同一句', submission_id='one')
    second = cm.add_user_message('同一句', submission_id='two')
    assert first is not second
    assert len(storage.load_session('one').messages) == 2


def test_simultaneous_commit_has_one_persisted_message(storage):
    session = ChatSession('parallel', '并发', '银狼')
    stamp = datetime(2026, 11, 12, 9, 0)

    def commit(_):
        try:
            return storage.commit_user_message(
                session, ChatMessage('user', '只保存一次', stamp), 'parallel-id')[1]
        finally:
            connection = getattr(storage._local, 'conn', None)
            if connection:
                connection.close()
                storage._local.conn = None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(commit, [0, 1]))
    assert sorted(results) == [False, True]
    assert len(storage.load_session('parallel').messages) == 1


def test_reload_retry_keeps_original_timestamp_without_input_side_effects(storage):
    first = manager(storage)
    message = first.add_user_message('持久提交', submission_id='restart-id')
    second = manager(storage)
    second.current_session = storage.load_session('one')
    retry = second.add_user_message('持久提交', submission_id='restart-id')
    assert retry.timestamp == message.timestamp
    assert len(second.current_session.messages) == 1
    second._get_proactive.assert_not_called()


@pytest.mark.parametrize('newer_draft', [False, True])
def test_commit_removes_only_submitted_draft_and_late_write_cannot_revive_it(storage, newer_draft):
    cm = manager(storage)
    assert storage.save_session(cm.current_session)
    assert storage.save_draft('one', '待发送', revision='send-id')
    if newer_draft:
        assert storage.save_draft('one', '后来编辑的草稿', revision='new-id')
    cm.add_user_message('待发送', submission_id='send-id')
    expected = '后来编辑的草稿' if newer_draft else ''
    assert storage.load_draft('one') == expected
    assert storage.save_draft('one', '迟到的原草稿', revision='send-id')
    assert storage.load_draft('one') == expected


def test_failed_commit_keeps_draft(storage, monkeypatch):
    cm = manager(storage)
    storage.save_session(cm.current_session)
    storage.save_draft('one', '要保留', revision='send-id')
    monkeypatch.setattr(storage, '_save_message', MagicMock(side_effect=OSError('no space')))
    with pytest.raises(UserMessageSaveError):
        cm.add_user_message('要保留', submission_id='send-id')
    assert storage.load_draft_record('one') == {'text': '要保留', 'revision': 'send-id'}


def test_drafts_survive_reopening_and_are_scoped_to_session(storage):
    for session_id, text in [('a', '甲草稿\n第二行'), ('b', '乙草稿')]:
        storage.save_session(ChatSession(session_id, session_id, '银狼'))
        assert storage.save_draft(session_id, text, revision=session_id + '-draft')
    other = StorageService(str(storage.db_path))
    try:
        assert other.load_draft('a') == '甲草稿\n第二行'
        assert other.load_draft('b') == '乙草稿'
        assert other.save_draft('a', '', revision='empty')
        assert other.load_draft_record('a') is None
        assert other.load_draft('b') == '乙草稿'
    finally:
        other._local.conn.close()


def test_locked_draft_write_fails_quickly_and_restores_connection_timeout(storage):
    storage.save_session(ChatSession('a', '甲', '银狼'))
    storage.save_draft('a', '原草稿', revision='original')
    with storage._get_connection() as conn:
        timeout = conn.execute('PRAGMA busy_timeout').fetchone()[0]
    locker = sqlite3.connect(storage.db_path)
    try:
        locker.execute('BEGIN IMMEDIATE')
        started = time.perf_counter()
        assert storage.save_draft('a', '未保存修改', revision='next') is False
        assert time.perf_counter() - started < 0.75
    finally:
        locker.rollback()
        locker.close()
    assert storage.load_draft('a') == '原草稿'
    with storage._get_connection() as conn:
        assert conn.execute('PRAGMA busy_timeout').fetchone()[0] == timeout
        assert not conn.in_transaction
    assert storage.save_draft('a', '未保存修改', revision='next')


def test_draft_read_error_is_not_reported_as_empty(storage, monkeypatch):
    monkeypatch.setattr(storage, '_draft_connection', MagicMock(side_effect=OSError('read failed')))
    with pytest.raises(OSError):
        storage.load_draft('missing')


def test_missing_parent_draft_fails_and_does_not_poison_next_write(storage):
    assert storage.save_draft('missing', '暂存失败', revision='first') is False
    assert storage.save_session(ChatSession('missing', '新对话', '银狼'))
    assert storage.save_draft('missing', '现在能保存', revision='second')


def test_legacy_session_save_preserves_draft_ledger_and_messages(storage):
    cm = manager(storage)
    cm.add_user_message('已有正文', submission_id='saved')
    storage.save_draft('one', '新草稿', revision='draft')
    cm.current_session.title = '改名'
    assert storage.save_session(cm.current_session)
    assert storage.load_draft('one') == '新草稿'
    assert len(storage.load_session('one').messages) == 1
    assert cm.add_user_message('已有正文', submission_id='saved').content == '已有正文'
    assert len(storage.load_session('one').messages) == 1


def test_failed_legacy_session_save_rolls_back_header(storage, monkeypatch):
    session = ChatSession('one', '原名', '银狼')
    assert storage.save_session(session)
    session.title = '不应提交的改名'
    session.add_message(ChatMessage('user', '写入失败'))
    monkeypatch.setattr(storage, '_save_message', MagicMock(side_effect=OSError('synthetic')))
    assert storage.save_session(session) is False
    assert storage.load_session('one').title == '原名'
    with storage._get_connection() as conn:
        assert not conn.in_transaction


def test_worker_delete_cascades_draft_and_ledger(storage):
    cm = manager(storage)
    cm.add_user_message('已保存', submission_id='saved')
    storage.save_draft('one', '待发送', revision='draft')

    def delete():
        try:
            return storage.delete_session('one')
        finally:
            storage._local.conn.close()
            storage._local.conn = None

    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(delete).result()
    with storage._get_connection() as conn:
        for table in ('messages', 'desktop_drafts', 'input_submissions'):
            assert conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] == 0


def test_desktop_restore_uses_recent_time_and_excludes_external_contact(storage):
    base = datetime(2026, 11, 12, 9)
    old = ChatSession('long', '旧长会话', '银狼', updated_at=base,
                      messages=[ChatMessage('user', str(i)) for i in range(20)])
    recent = ChatSession('short', '新短会话', '银狼', updated_at=base + timedelta(minutes=1))
    external = ChatSession('qq', '外部', '银狼', updated_at=base + timedelta(minutes=2),
                           metadata={'contact_id': 'qq:person'})
    for session in (old, recent, external):
        assert storage.save_session(session)
    assert storage.load_recent_desktop_session('银狼').id == 'short'
    assert storage.load_recent_desktop_session('不存在') is None


def _downgrade_to_seven(storage):
    with storage._get_connection() as conn:
        conn.executescript('DROP TABLE input_submissions; DROP TABLE desktop_drafts; PRAGMA user_version=7;')
    storage._local.conn.close()
    storage._local.conn = None


def test_existing_db_is_backed_up_before_additive_migration_and_backup_is_stable(storage):
    cm = manager(storage)
    cm.add_user_message('迁移前消息', submission_id='old')
    _downgrade_to_seven(storage)
    upgraded = StorageService(str(storage.db_path))
    upgraded._local.conn.close()
    backup = storage.db_path.with_name(storage.db_path.name + '.pre-a2a-v8.bak')
    original = backup.read_bytes()
    with closing(sqlite3.connect(backup)) as saved:
        assert saved.execute('PRAGMA user_version').fetchone()[0] == 7
        assert saved.execute('SELECT content FROM messages').fetchone()[0] == '迁移前消息'
        assert not saved.execute("SELECT name FROM sqlite_master WHERE name='desktop_drafts'").fetchone()
    reopened = StorageService(str(storage.db_path))
    try:
        assert reopened.load_session('one').messages[0].content == '迁移前消息'
        assert reopened.save_draft('one', '迁移后草稿', 'new')
        assert backup.read_bytes() == original
    finally:
        reopened._local.conn.close()


def test_backup_failure_prevents_schema_migration(storage, monkeypatch):
    storage.save_session(ChatSession('one', '既有', '银狼'))
    _downgrade_to_seven(storage)
    monkeypatch.setattr('src.services.storage_input.os.replace', MagicMock(side_effect=OSError('backup failed')))
    with pytest.raises(OSError):
        StorageService(str(storage.db_path))
    with closing(sqlite3.connect(storage.db_path)) as connection:
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 7
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name='desktop_drafts'").fetchone()
        assert connection.execute('SELECT title FROM sessions').fetchone()[0] == '既有'
    assert not list(storage.db_path.parent.glob('*.tmp'))


def test_input_migration_rolls_back_partial_ddl(storage):
    _downgrade_to_seven(storage)
    with storage._get_connection() as connection:
        class FailingDDL:
            def execute(self, statement, *args):
                if 'CREATE TABLE IF NOT EXISTS input_submissions' in statement:
                    raise sqlite3.OperationalError('synthetic migration failure')
                return connection.execute(statement, *args)

            def commit(self):
                connection.commit()

            def rollback(self):
                connection.rollback()

        with pytest.raises(sqlite3.OperationalError):
            storage._migrate_input_state(FailingDDL())
        assert connection.execute('PRAGMA user_version').fetchone()[0] == 7
        assert not connection.execute("SELECT name FROM sqlite_master WHERE name='desktop_drafts'").fetchone()
        assert not connection.in_transaction


def test_image_description_updates_only_original_input_and_does_not_break_retry(storage):
    cm = manager(storage)
    prepared = cm.prepare_user_message('[图片]', submission_id='image-id')
    prepared.metadata['image_base64'] = 'synthetic-base64'
    saved, inserted = storage.commit_user_message(cm.current_session, prepared, 'image-id')
    assert inserted
    assert storage.save_input_image_description('one', 'image-id', '离线图片描述')
    assert not storage.save_input_image_description('different', 'image-id', '不能改别的会话')
    assert not storage.save_input_image_description('one', 'missing-id', '不能创建消息')
    retried, inserted = storage.commit_user_message(cm.current_session, prepared, 'image-id')
    assert not inserted
    assert retried.timestamp == saved.timestamp
    assert retried.metadata['image_description'] == '离线图片描述'
    messages = storage.load_session('one').messages
    assert len(messages) == 1
    assert messages[0].content == '[图片]'
    assert messages[0].metadata['image_base64'] == 'synthetic-base64'
