"""输入保存确认与按会话草稿：真实 Qt 控件、临时 SQLite。"""
from PyQt6.QtCore import QEvent
from PyQt6.QtTest import QTest

import test_chat_glass as rendering_tests
from src.models.chat_message import ChatMessage, ChatSession


chat = rendering_tests.chat
qapp = rendering_tests.qapp


def select_session(view, session_id='composer-a'):
    session = view.chat_manager.storage.load_session(session_id)
    if session is None:
        session = ChatSession(session_id, '离线草稿', '银狼')
        assert view.chat_manager.storage.save_session(session)
    view.chat_manager.current_session = session
    view.clear_messages()
    view.load_messages()
    view.show()
    QTest.qWait(30)
    return session


def acknowledge(view, submission):
    message = ChatMessage('user', submission.text.strip() or '[图片]',
                          metadata={'submission_id': submission.id})
    session = view.chat_manager.storage.load_session(submission.session_id)
    committed, _ = view.chat_manager.storage.commit_user_message(
        session, message, submission.id)
    view.submission_saved(submission, committed)
    return committed


def test_send_keeps_input_and_waits_for_commit_before_drawing(chat):
    select_session(chat)
    sent = []
    chat.message_sent.connect(sent.append)
    chat.input_field.setPlainText('  原文第一行\n第二行  ')
    before = list(chat._history_rows())
    chat._send()
    submission = chat.pending_submission()
    assert submission is not None
    assert sent == ['原文第一行\n第二行']
    assert submission.text == '  原文第一行\n第二行  '
    assert chat.input_field.toPlainText() == submission.text
    assert chat._history_rows() == before
    assert not chat.send_btn.isEnabled()
    chat._send()
    assert len(sent) == 1

    message = acknowledge(chat, submission)
    QTest.qWait(30)
    assert chat.input_field.toPlainText() == ''
    assert len(chat._history_rows()) == len(before) + 1
    chat.submission_saved(submission, message)
    assert len(chat._history_rows()) == len(before) + 1


def test_immediate_send_persists_untrimmed_draft_before_dispatch(chat):
    session = select_session(chat)
    raw = '  尚未触发自动保存\n下一行  '
    observed = []
    chat.message_sent.connect(lambda _: observed.append(
        chat.chat_manager.storage.load_draft(session.id)))
    chat.input_field.setPlainText(raw)
    chat._send()
    assert observed == [raw]
    assert chat.chat_manager.storage.load_draft_record(session.id)['revision'] == chat.pending_submission().id
    acknowledge(chat, chat.pending_submission())
    assert chat.chat_manager.storage.load_draft(session.id) == ''


def test_send_stops_when_initial_draft_cannot_be_preserved(chat, monkeypatch):
    select_session(chat)
    sent = []
    chat.message_sent.connect(sent.append)
    monkeypatch.setattr(chat.chat_manager.storage, 'save_draft', lambda *a: False)
    chat.input_field.setPlainText('不能保存的草稿')
    chat._send()
    assert not sent
    assert chat.pending_submission() is None
    assert chat.input_field.toPlainText() == '不能保存的草稿'
    assert chat.send_btn.isEnabled()
    assert '草稿未保存' in chat.composer_notice.text()


def test_autosave_does_not_hide_failed_submission_retry(chat):
    session = select_session(chat)
    chat.input_field.setPlainText('发送失败的旧输入')
    chat._send()
    submitted = chat.pending_submission()
    chat.submission_failed(submitted, '输入保存失败')
    chat.set_reply_state('failed')
    chat.input_field.setPlainText('失败后继续编辑的新草稿')
    assert chat.flush_draft()
    assert chat.chat_manager.storage.load_draft(session.id) == '失败后继续编辑的新草稿'
    assert chat.composer_notice.isVisible()
    assert '点击重试' in chat.composer_notice.text()
    chat.composer_notice.click()
    assert chat.pending_submission() is submitted


def test_over_limit_is_visible_and_never_truncates_or_sends(chat):
    select_session(chat)
    text = '中' * 2001
    sent = []
    chat.message_sent.connect(sent.append)
    chat.input_field.setPlainText(text)
    chat._send()
    assert chat.input_field.toPlainText() == text
    assert not sent
    assert not chat._history_rows()
    assert chat.pending_submission() is None
    assert chat.composer_notice.isVisible()
    assert '2000' in chat.composer_notice.text()


def test_failed_image_input_keeps_attachment_and_retries_same_submission(chat):
    select_session(chat)
    sent = []
    chat.image_sent.connect(lambda text, image: sent.append((text, image)))
    chat.input_field.setPlainText('请看看这张图片')
    chat._pending_image = 'synthetic-base64'
    chat._send()
    first = chat.pending_submission()
    chat.submission_failed(first, '输入保存失败')
    chat.set_reply_state('failed')
    assert chat.input_field.toPlainText() == first.text
    assert chat._pending_image == first.image
    assert not chat._history_rows()
    assert chat.composer_notice.isVisible()
    chat.composer_notice.click()
    retry = chat.pending_submission()
    assert retry.id == first.id
    assert sent == [('请看看这张图片', 'synthetic-base64')] * 2
    acknowledge(chat, retry)
    assert chat._pending_image is None
    assert chat.input_field.toPlainText() == ''


def test_late_commit_does_not_clear_later_edit(chat):
    select_session(chat)
    chat.input_field.setPlainText('正在提交的原文')
    chat._send()
    submitted = chat.pending_submission()
    chat.input_field.setPlainText('保存期间写下的新草稿')
    assert chat.flush_draft()
    acknowledge(chat, submitted)
    assert chat.input_field.toPlainText() == '保存期间写下的新草稿'
    assert chat.chat_manager.storage.load_draft(submitted.session_id) == '保存期间写下的新草稿'


def test_failed_older_input_can_retry_without_replacing_new_draft(chat):
    select_session(chat)
    sent = []
    chat.message_sent.connect(sent.append)
    chat.input_field.setPlainText('第一次发送')
    chat._send()
    submitted = chat.pending_submission()
    chat.input_field.setPlainText('后来写的草稿')
    chat.submission_failed(submitted, '输入保存失败')
    chat.set_reply_state('failed')
    chat.composer_notice.click()
    assert chat.pending_submission().id == submitted.id
    assert sent == ['第一次发送', '第一次发送']
    acknowledge(chat, submitted)
    assert chat.input_field.toPlainText() == '后来写的草稿'


def test_old_session_ack_does_not_touch_another_session_draft(chat):
    select_session(chat)
    chat.input_field.setPlainText('甲会话输入')
    chat._send()
    old = chat.pending_submission()
    select_session(chat, 'composer-b')
    chat.input_field.setPlainText('乙会话草稿')
    before = list(chat._history_rows())
    acknowledge(chat, old)
    assert chat.input_field.toPlainText() == '乙会话草稿'
    assert chat._history_rows() == before


def test_two_sessions_keep_separate_drafts_across_new_view(chat, qapp):
    from src.gui.chat_view import ChatView

    select_session(chat)
    chat.input_field.setPlainText('甲会话\n未发送的文字')
    assert chat.flush_draft()
    select_session(chat, 'composer-b')
    assert chat.input_field.toPlainText() == ''
    chat.input_field.setPlainText('同角色乙会话草稿')
    assert chat.flush_draft()
    select_session(chat)
    assert chat.input_field.toPlainText() == '甲会话\n未发送的文字'

    fresh = ChatView(chat.chat_manager, chat.config_manager)
    try:
        fresh.load_messages()
        assert fresh.input_field.toPlainText() == '甲会话\n未发送的文字'
        select_session(fresh, 'composer-b')
        assert fresh.input_field.toPlainText() == '同角色乙会话草稿'
    finally:
        fresh.close()
        fresh.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_draft_read_failure_never_overwrites_saved_text(chat, monkeypatch):
    session = ChatSession('unread', '读取失败', '银狼')
    storage = chat.chat_manager.storage
    assert storage.save_session(session)
    assert storage.save_draft(session.id, '数据库里已有的草稿', 'old-revision')
    load = storage.load_draft_record
    def unread(_):
        raise OSError('synthetic read failure')
    monkeypatch.setattr(storage, 'load_draft_record', unread)
    select_session(chat, session.id)
    assert chat.composer_notice.isVisible()
    assert '读取失败' in chat.composer_notice.text()
    assert not chat.flush_draft()
    assert chat.input_field.isReadOnly()
    monkeypatch.setattr(storage, 'load_draft_record', load)
    assert storage.load_draft(session.id) == '数据库里已有的草稿'
    chat.composer_notice.click()
    assert chat.input_field.toPlainText() == '数据库里已有的草稿'
    assert not chat.input_field.isReadOnly()


def test_draft_write_failure_keeps_text_and_allows_explicit_retry(chat, monkeypatch):
    session = select_session(chat)
    chat.input_field.setPlainText('磁盘失败时保留的文字')
    save = chat.chat_manager.storage.save_draft
    monkeypatch.setattr(chat.chat_manager.storage, 'save_draft', lambda *a: False)
    assert not chat.flush_draft()
    assert chat.composer_notice.isVisible()
    assert chat.input_field.toPlainText() == '磁盘失败时保留的文字'
    monkeypatch.setattr(chat.chat_manager.storage, 'save_draft', save)
    chat.composer_notice.click()
    assert chat.chat_manager.storage.load_draft(session.id) == '磁盘失败时保留的文字'


def test_two_line_input_height_survives_theme_roundtrip(chat):
    from src.gui import styles

    select_session(chat)
    chat.input_field.setPlainText('中文第一行\n中文第二行')
    QTest.qWait(40)
    for mode in ('light', 'dark', 'light', 'dark'):
        styles.set_theme_mode(mode)
        chat.refresh_theme()
        QTest.qWait(40)
        line = chat.input_field.fontMetrics().height()
        assert chat.input_field.height() >= 2 * line + 18
        assert chat.input_field.minimumHeight() == chat.input_field.maximumHeight()
        assert chat.input_field.toPlainText() == '中文第一行\n中文第二行'


def test_deleted_session_forgets_retry_and_does_not_carry_draft_to_replacement(chat):
    original = select_session(chat)
    chat.input_field.setPlainText('已删除会话的未保存输入')
    chat._send()
    chat.submission_failed(chat.pending_submission(), '输入保存失败')
    chat.set_reply_state('failed')
    chat.forget_session_input(original.id, deleted=True)
    select_session(chat, 'replacement')
    assert chat.input_field.toPlainText() == ''
    assert original.id not in chat._failed_inputs
    assert original.id not in chat._draft_cache


def test_clear_history_forgets_failed_attempt_but_keeps_new_draft(chat):
    original = select_session(chat)
    chat.input_field.setPlainText('已取消的旧输入')
    chat._send()
    chat.submission_failed(chat.pending_submission(), '输入保存失败')
    chat.set_reply_state('failed')
    chat.input_field.setPlainText('清空后仍可发送的新草稿')
    chat.forget_session_input(original.id)
    assert original.id not in chat._failed_inputs
    assert chat.input_field.toPlainText() == '清空后仍可发送的新草稿'
    assert chat.flush_draft()
    assert chat.chat_manager.storage.load_draft(original.id) == '清空后仍可发送的新草稿'
