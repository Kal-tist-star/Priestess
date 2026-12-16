"""历史阅读行为回归：数量、次序、滚动锚与原位主题切换。

只构造真实 ChatView；复用离线 fixture，不启动 MainWindow 后台服务。
"""
import json
from time import perf_counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QPushButton, QWidget

import test_chat_glass as rendering_tests
from src.models.chat_message import ChatMessage, ChatSession


chat = rendering_tests.chat
qapp = rendering_tests.qapp
main_window = rendering_tests.main_window


@pytest.fixture
def perf_dir(tmp_path, monkeypatch):
    from src.utils import perf_log
    monkeypatch.setattr(perf_log, "ENABLED", True)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    return tmp_path


def test_perf_scroll_requires_scrolling(perf_dir, chat):
    """只重绘或程序定位不计滚动。删掉输入判定就会在第一次断言失败。"""
    from PyQt6.QtWidgets import QAbstractSlider

    _seed(chat, 20, settle=650)
    bar = chat.scroll.verticalScrollBar()
    assert bar.maximum() > 100
    log = perf_dir / 'perf_gui.jsonl'
    chat._set_scroll_value(0)
    for _ in range(6):
        chat.scroll.viewport().update()
        QTest.qWait(60)
    chat._paint_counter._flush()  # 空闲界面仍可能重绘，强制结算这段样本
    assert not log.exists()
    for _ in range(4):
        bar.triggerAction(QAbstractSlider.SliderAction.SliderSingleStepAdd)
        QTest.qWait(40)
    assert bar.value() > 0
    QTest.qWait(400)
    row, = map(json.loads, log.read_text(encoding='utf-8').splitlines())
    assert row['kind'] == 'scroll' and row['paints'] >= 2 and row['fps'] > 0


def test_perf_history_waits_for_paint(perf_dir, chat, monkeypatch):
    """把计时起点挪到查库后，或使用零延时回调冒充首帧，都会失败。"""
    from src.gui.history_panel import HistoryPanelMixin

    _seed(chat, 2)
    target = ChatSession('target', '目标会话', '银狼')
    manager = chat.chat_manager
    assert manager.storage.save_session(target)
    manager.persona_manager = SimpleNamespace(get_persona_names=lambda: ['银狼'])
    manager._cfg = chat.config_manager
    reads = []

    def load(_):
        reads.append(perf_counter())
        return target

    monkeypatch.setattr(manager.storage, 'load_session', load)
    host = SimpleNamespace(chat_manager=manager, chat_view=chat,
                           _update_persona_ui=lambda _: None, _hide_history=lambda: None)
    vp = chat.scroll.viewport()
    vp.setUpdatesEnabled(False)
    HistoryPanelMixin._on_history_item_clicked(host, SimpleNamespace(data=lambda _: 'target'))
    QTest.qWait(50)
    log = perf_dir / 'turn.jsonl'
    assert not log.exists()
    resume = perf_counter()
    vp.setUpdatesEnabled(True)
    QTest.qWait(100)
    row = json.loads(log.read_text(encoding='utf-8'))
    assert row['session_id'] == 'target' and row['how'] == 'history'
    assert row['t_click'] <= reads[0] <= row['t_loaded'] <= resume <= row['t_first_paint']


def test_perf_persona_includes_fade_out(perf_dir, main_window):
    """若在淡出后才取 t_click，起点就会晚于点击处理函数返回。"""
    win = main_window
    target = next(p.name for p in win.persona_manager.get_all_personas()
                  if p.name != win.chat_manager.current_session.persona_id)
    before = perf_counter()
    win._on_persona_card_clicked(target)
    returned = perf_counter()
    QTest.qWait(650)
    row = json.loads((perf_dir / 'turn.jsonl').read_text(encoding='utf-8'))
    assert row['persona'] == target and row['how'] == 'persona'
    assert before <= row['t_click'] <= returned <= row['t_loaded'] <= row['t_first_paint']


def _rows(view):
    """按实际布局顺序读消息，不依赖 findChildren 的创建顺序。"""
    rows = []
    for index in range(view.msg_layout.count()):
        row = view.msg_layout.itemAt(index).widget()
        if row is None:
            continue
        bubble = next((w for w in row.findChildren(QWidget)
                       if hasattr(w, '_msg_content')), None)
        if bubble is not None:
            rows.append((row, bubble))
    return rows


def _contents(view):
    return [bubble._msg_content for _, bubble in _rows(view)]


def _seed(view, count, *, settle=40, session_id='history', duplicate=False):
    view.clear_messages()
    base = datetime(2026, 1, 1, 23, 50)
    messages = [ChatMessage(
        'user' if index % 2 == 0 else 'assistant',
        ('相同内容' if duplicate else f'{index:03d}') + ' 这是一条离线历史消息。' * 8,
        base + timedelta(seconds=index * 30),
    ) for index in range(count)]
    view.chat_manager.current_session = ChatSession(
        session_id, '离线历史', '银狼', messages=messages)
    assert view.chat_manager.storage.save_session(view.chat_manager.current_session)
    view._messages_loaded = False
    view.show()
    view.load_messages()
    QTest.qWait(settle)
    return messages


def _load_more(view):
    button = next((view.msg_layout.itemAt(index).widget()
                   for index in range(view.msg_layout.count())
                   if view.msg_layout.itemAt(index).widget() is not None
                   and view.msg_layout.itemAt(index).widget().objectName() == 'loadMoreHost'), None)
    assert button is not None, '有更早历史时必须提供加载入口'
    view._load_more_messages(button)
    QTest.qWait(350)


def _anchor(view):
    viewport = view.scroll.viewport()
    for row, bubble in _rows(view):
        top = row.mapTo(viewport, QPoint(0, 0)).y()
        if top + row.height() > 0:
            return row, bubble, top
    raise AssertionError('滚动视口内没有消息')


@pytest.mark.parametrize('count', [*range(32), 60, 200])
def test_initial_history_contains_exact_latest_batch(chat, count):
    messages = _seed(chat, count)
    assert _contents(chat) == [message.content for message in messages[-30:]]
    hosts = [chat.msg_layout.itemAt(i).widget() for i in range(chat.msg_layout.count())]
    hosts = [w for w in hosts if w is not None and w.objectName() == 'loadMoreHost']
    assert len(hosts) == int(count > 30)
    if hosts:
        assert str(count - 30) in hosts[0].findChild(QPushButton).text()


def test_loading_all_history_preserves_order_and_date_boundaries(chat):
    messages = _seed(chat, 91)
    while len(_rows(chat)) < len(messages):
        _load_more(chat)
    assert _contents(chat) == [message.content for message in messages]

    # 跨零点时必须在新日期的第一条前有日期线，而非把旧日期线留在批次中央。
    separators_before = {}
    pending = []
    for index in range(chat.msg_layout.count()):
        widget = chat.msg_layout.itemAt(index).widget()
        if widget is None:
            continue
        if widget.objectName() == 'timeSepHost':
            pending.append(widget.findChild(QLabel, 'timeSepLabel').text())
            continue
        bubble = next((w for w in widget.findChildren(QWidget)
                       if hasattr(w, '_msg_content')), None)
        if bubble is not None:
            separators_before[bubble._msg_content] = pending
            pending = []
    assert len(separators_before[messages[0].content]) == 1
    assert len(separators_before[messages[20].content]) == 1
    assert '2026-01-01' in separators_before[messages[0].content][0]
    assert '2026-01-02' in separators_before[messages[20].content][0]


def test_identical_message_text_is_not_deduplicated(chat):
    messages = _seed(chat, 60, duplicate=True)
    _load_more(chat)
    assert _contents(chat) == [message.content for message in messages]
    assert len({id(bubble) for _, bubble in _rows(chat)}) == 60


def test_historical_silence_is_hidden_on_load_pagination_and_sync(chat):
    messages = _seed(chat, 42)
    session = chat.chat_manager.current_session
    # 分别放进首屏/分页，并保留一个用户亲自发送的同字面正文。
    messages[1] = ChatMessage('assistant', '[已读不回]')
    messages[-1] = ChatMessage('assistant', '内部占位', metadata={'silence': True})
    messages[-2] = ChatMessage('user', '[已读不回]')
    chat.clear_messages()
    chat.load_messages()
    _load_more(chat)
    expected = [msg.content for i, msg in enumerate(messages) if i not in (1, len(messages) - 1)]
    assert _contents(chat) == expected
    remote = ChatSession(session.id, session.title, session.persona_id, messages=[
        *messages, ChatMessage('assistant', '其他渠道静默', metadata={'silence': True}),
        ChatMessage('assistant', '已实际发送'),
    ])
    assert chat.chat_manager.storage.save_session(remote, incremental=False)
    chat.sync_if_needed()
    assert _contents(chat) == expected + ['已实际发送']


def test_loading_older_messages_preserves_visible_anchor(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    assert bar.maximum() > 500
    bar.setValue(bar.maximum() // 2)
    row, bubble, before = _anchor(chat)
    _load_more(chat)
    # 保留原控件也验证了加载历史不会销毁当前阅读/选中文字的行。
    assert any(current is bubble for _, current in _rows(chat))
    after = row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y()
    assert abs(after - before) <= 2


def test_incoming_reply_does_not_pull_reader_to_bottom(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    row, _, before = _anchor(chat)
    chat.display_ai_response('新回复，不应打断正在阅读的历史。')
    QTest.qWait(400)
    assert bar.value() < bar.maximum() - 50
    assert abs(row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y() - before) <= 2


def test_incoming_reply_follows_when_already_at_bottom(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    chat.display_ai_response('读者本来就在底部，新增内容应保持可见。' * 8)
    QTest.qWait(400)
    assert abs(bar.maximum() - bar.value()) <= 2


def test_explicit_user_send_still_follows_bottom(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    chat.input_field.setPlainText('主动发送的新消息。')
    chat._send()
    submission = chat._pending_submission
    assert submission is not None
    message = ChatMessage('user', submission.text,
                          metadata={'submission_id': submission.id})
    committed, _ = chat.chat_manager.storage.commit_user_message(
        chat.chat_manager.current_session, message, submission.id)
    chat.submission_saved(submission, committed)
    QTest.qWait(400)
    assert abs(bar.maximum() - bar.value()) <= 2


def test_theme_switch_keeps_expanded_history_selection_and_draft(chat):
    # 实际主窗主题入口，宿主只保留该方法所需属性，避免启动后台服务。
    from src.gui.main_window import MainWindow
    from src.gui import styles
    from src.gui.chat_widgets import AiBubble

    messages = _seed(chat, 60, settle=650)
    _load_more(chat)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    row, _, before = _anchor(chat)
    old_bubbles = [bubble for _, bubble in _rows(chat)]
    selected = next(bubble for bubble in old_bubbles if isinstance(bubble, AiBubble))
    cursor = selected.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    selected.setTextCursor(cursor)
    expected_selection = cursor.selectedText()
    chat.input_field.setPlainText('未发送的草稿\n第二行保持原样。')
    QTest.qWait(40)
    before = row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y()
    host = SimpleNamespace(
        config_manager=chat.config_manager, chat_view=chat,
        _apply_window_base=lambda: None, _refresh_theme_surfaces=lambda: None)

    for mode in ('light', 'dark'):
        chat.config_manager.set('ui.theme', mode)
        MainWindow.apply_theme(host)
        QTest.qWait(350)
        assert _contents(chat) == [message.content for message in messages]
        assert [bubble for _, bubble in _rows(chat)] == old_bubbles
        assert selected.textCursor().selectedText() == expected_selection
        assert chat.input_field.toPlainText() == '未发送的草稿\n第二行保持原样。'
        assert abs(row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y() - before) <= 2
        assert styles.resolved_tokens()['text_primary'] in chat.msg_container.styleSheet()


def test_old_deferred_scroll_cannot_move_new_session(chat):
    _seed(chat, 60, settle=650)
    # 安排旧会话强制到底回调，在它运行前同步打开另一个有历史的会话。
    chat._add_message('user', '旧会话刚发送。', '银狼', force_scroll=True)
    _seed(chat, 60, settle=30, session_id='another-session')
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    row, _, before = _anchor(chat)
    QTest.qWait(700)
    assert bar.value() < bar.maximum() - 50
    assert abs(row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y() - before) <= 2


def test_reader_scrolling_away_cancels_pending_auto_follow(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    chat.display_ai_response('新回复之后，用户立即上滚查看旧内容。' * 8)
    bar.setValue(bar.maximum() // 3)
    row, _, before = _anchor(chat)
    QTest.qWait(400)
    assert bar.value() < bar.maximum() - 50
    assert abs(row.mapTo(chat.scroll.viewport(), QPoint(0, 0)).y() - before) <= 2


def test_open_history_starts_at_latest_message(chat):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    assert bar.maximum() > 500
    assert abs(bar.maximum() - bar.value()) <= 2


@pytest.mark.parametrize('kind', ['external_user', 'system_note', 'milestone'])
def test_incoming_content_preserves_reading_and_offers_jump(chat, kind):
    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    row, _, before = _anchor(chat)
    if kind == 'external_user':
        chat._add_message('user', '从其他端同步的新消息。', '银狼')
    elif kind == 'system_note':
        chat.add_system_note('离线系统回执。')
    else:
        chat._add_milestone_notification({'name': '离线里程碑', 'desc': '已完成'})
    QTest.qWait(350)
    assert bar.value() < bar.maximum() - 50
    assert abs(row.mapTo(chat.scroll.viewport(), QPoint()).y() - before) <= 2
    assert chat.new_reply_btn.isVisible()
    chat.new_reply_btn.click()
    QTest.qWait(100)
    assert abs(bar.maximum() - bar.value()) <= 2
    assert not chat.new_reply_btn.isVisible()


def test_theme_switch_retains_transient_notices_and_jump_hint(chat):
    from src.gui import styles

    _seed(chat, 60, settle=650)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    chat.add_system_note('保留这条临时回执。')
    chat._add_milestone_notification({'name': '里程碑', 'desc': '保留'})
    QTest.qWait(100)
    note = chat.findChild(QLabel, 'systemNote')
    milestone = chat.findChild(QWidget, 'milestoneCard')
    styles.set_theme_mode('light')
    chat.refresh_theme()
    chat.refresh_message_theme()
    QTest.qWait(100)
    assert chat.findChild(QLabel, 'systemNote') is note
    assert chat.findChild(QWidget, 'milestoneCard') is milestone
    assert '保留这条临时回执' in note.text()
    assert chat.new_reply_btn.isVisible()


def test_history_switch_cannot_override_readers_new_scroll(chat, monkeypatch):
    from src.gui.history_panel import HistoryPanelMixin

    _seed(chat, 60, settle=650)
    target = ChatSession('target', '目标会话', '银狼',
                         messages=list(chat.chat_manager.current_session.messages))
    assert chat.chat_manager.storage.save_session(target)
    chat.chat_manager.persona_manager = SimpleNamespace(get_persona_names=lambda: ['银狼'])
    chat.chat_manager._cfg = chat.config_manager
    monkeypatch.setattr(chat.chat_manager.storage, 'load_session', lambda _: target)
    host = SimpleNamespace(chat_manager=chat.chat_manager, chat_view=chat,
                           _update_persona_ui=lambda _: None,
                           _hide_history=lambda: None)
    HistoryPanelMixin._on_history_item_clicked(host, SimpleNamespace(data=lambda _: 'target'))
    QTest.qWait(20)
    bar = chat.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 3)
    row, _, before = _anchor(chat)
    QTest.qWait(700)
    assert chat.chat_manager.current_session is target
    assert abs(row.mapTo(chat.scroll.viewport(), QPoint()).y() - before) <= 2


def test_loading_history_rejoins_continuous_message_group(chat):
    messages = _seed(chat, 60)
    for message in messages:
        message.role = 'assistant'
    chat.clear_messages()
    chat.load_messages()
    QTest.qWait(150)
    boundary = _rows(chat)[0][0]
    assert boundary._chat_avatar.isVisible()
    _load_more(chat)
    assert not boundary._chat_avatar.isVisible()
    assert not boundary._chat_timestamp.isVisible()
    assert _rows(chat)[0][0]._chat_avatar.isVisible()


@pytest.mark.parametrize("enabled", [True, False])
def test_history_batch_restores_paint_and_retries_cleanly(chat, monkeypatch, enabled):
    chat.scroll.setUpdatesEnabled(enabled)
    original = chat._add_message
    seen = []

    def fail_second(*args, **kwargs):
        seen.append(chat.scroll.updatesEnabled())
        if len(seen) == 2:
            raise RuntimeError("synthetic render failure")
        return original(*args, **kwargs)

    monkeypatch.setattr(chat, "_add_message", fail_second)
    with pytest.raises(RuntimeError, match="synthetic render failure"):
        _seed(chat, 32)
    assert seen == [False, False]
    assert chat.scroll.updatesEnabled() is enabled
    assert not chat._messages_loaded and not _rows(chat)
    monkeypatch.setattr(chat, "_add_message", original)
    chat.load_messages()
    assert len(_rows(chat)) == 30
    assert chat.scroll.updatesEnabled() is enabled
    chat.scroll.setUpdatesEnabled(True)
    QTest.qWait(150)
    assert len(chat.findChildren(QPushButton, "loadMoreBtn")) == 1
    _load_more(chat)
    assert len(_rows(chat)) == 32


def test_history_batch_one_reflow_and_synthetic_image(chat, monkeypatch, tmp_path):
    from PyQt6.QtGui import QPixmap
    image = QPixmap(34, 22)
    image.fill()
    path = tmp_path / "synthetic.png"
    assert image.save(str(path))
    monkeypatch.setattr("src.services.sticker_service.parse_stickers",
                        lambda content, *a: (content, [str(path)]))
    chat.resize(540, 600)
    chat.show()
    QTest.qWait(120)
    seen = []
    original = chat._reflow_bubbles

    def reflow():
        seen.append(chat.chat_manager.current_session.id)
        original()

    monkeypatch.setattr(chat, "_reflow_bubbles", reflow)
    _seed(chat, 10, settle=750)
    assert seen == ["history"]
    assert len(chat.findChildren(QLabel, "chatStickerLabel")) == 5
    cap = max(220, min(560, chat.scroll.viewport().width() - 140))
    assert all(b.width() <= cap for _, b in _rows(chat))
    assert chat._is_near_bottom()


@pytest.mark.parametrize("persona", ["银狼", "流萤"])
def test_history_only_rebuilds_persona_ui_for_different_persona(chat, persona):
    from src.gui.history_panel import HistoryPanelMixin

    _seed(chat, 3)
    cm = chat.chat_manager
    cm.persona_manager = SimpleNamespace(get_persona_names=lambda: ["银狼", "流萤"])
    cm._cfg = chat.config_manager
    assert cm.storage.save_session(ChatSession("other", "另一段对话", persona))
    updated = []
    host = SimpleNamespace(chat_manager=cm, chat_view=chat, _header_persona="银狼",
                           _update_persona_ui=updated.append, _hide_history=lambda: None)
    HistoryPanelMixin._on_history_item_clicked(host, SimpleNamespace(data=lambda _: "other"))
    assert cm.current_session.id == "other"
    assert updated == ([] if persona == "银狼" else [persona])
