"""桌面精确会话恢复与导航失败边界，使用临时配置/数据库。"""
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest
import test_chat_glass as rendering_tests

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatMessage, ChatSession
from src.models.config import ConfigManager
from src.services.storage_service import StorageService

qapp = rendering_tests.qapp


@pytest.fixture
def manager(tmp_path):
    cfg = ConfigManager(str(tmp_path / 'settings.json'))
    cm = ChatManager(None, NS(get_persona_names=lambda: ['银狼', '流萤']),
                     config_manager=cfg, storage=StorageService(str(tmp_path / 'chat.db')))
    cm.config_manager = cfg
    yield cm
    connection = getattr(cm.storage._local, 'conn', None)
    if connection is not None:
        connection.close()


def session(cm, key, *, persona='银狼', minutes=0, count=0, contact=None):
    stamp = datetime(2026, 1, 1) + timedelta(minutes=minutes)
    value = ChatSession(key, key, persona, created_at=stamp, updated_at=stamp,
                        metadata={'contact_id': contact} if contact else {})
    value.messages = [ChatMessage('user', str(i), stamp) for i in range(count)]
    assert cm.storage.save_session(value)
    return value


def test_restart_restores_exact_short_conversation(manager):
    chosen = session(manager, 'short', count=1)
    session(manager, 'long', count=80, minutes=50)
    manager.select_desktop_session(chosen)
    # 重建运行时，不能让每个人设的内存缓存代替真正的磁盘恢复。
    restarted = ChatManager(None, manager.persona_manager,
                            ConfigManager(manager.config_manager.config_path), manager.storage)
    restarted.ensure_initial_session()
    assert restarted.current_session.id == 'short'
    assert len(restarted.current_session.messages) == 1


@pytest.mark.parametrize('invalid', ['deleted', 'invalid_role', 'external'])
def test_invalid_saved_target_falls_back_to_recent_desktop(manager, invalid):
    session(manager, 'long', count=80)
    session(manager, 'recent', count=1, minutes=5)
    session(manager, 'qq', contact='qq:1', minutes=80)
    if invalid == 'invalid_role':
        session(manager, invalid, persona='已删除角色', minutes=100)
    elif invalid == 'external':
        session(manager, invalid, contact='qq:2', minutes=100)
    manager.config_manager.config.last_session_id = invalid
    manager.config_manager.config.last_persona = '银狼'
    manager.ensure_initial_session()
    assert manager.current_session.id == 'recent'
    assert manager.config_manager.config.last_session_id == 'recent'


def test_navigation_records_target_before_normal_exit(manager):
    chosen = session(manager, 'chosen')
    manager.select_desktop_session(chosen)
    disk = ConfigManager(manager.config_manager.config_path)
    assert disk.config.last_session_id == 'chosen'
    assert disk.config.last_persona == '银狼'


def test_switch_back_remembers_role_selection_during_run(manager):
    selected = session(manager, 'selected')
    session(manager, 'newer', minutes=30)
    session(manager, 'firefly', persona='流萤')
    manager.select_desktop_session(selected)
    manager.switch_desktop_persona('流萤')
    manager.switch_desktop_persona('银狼')
    assert manager.current_session.id == 'selected'


def test_saved_target_clears_external_contact_context(manager):
    chosen = session(manager, 'chosen')
    manager._current_contact_id = 'qq:1'
    manager._current_speaker_meta = {'sender_id': 'qq:1'}
    manager.select_desktop_session(chosen)
    assert manager._current_contact_id is None
    assert manager._current_speaker_meta is None


def test_failed_current_save_keeps_selection(manager, monkeypatch):
    old = session(manager, 'old')
    manager.select_desktop_session(old)
    monkeypatch.setattr(manager.storage, 'save_session', lambda _: False)
    with pytest.raises(OSError):
        manager.switch_desktop_persona('流萤')
    assert manager.current_session is old
    with pytest.raises(OSError):
        manager.new_desktop_session()
    assert manager.current_session is old


def test_failed_selection_config_write_keeps_previous_target(manager, monkeypatch):
    old = session(manager, 'old')
    other = session(manager, 'other', persona='流萤')
    manager.select_desktop_session(old)
    monkeypatch.setattr(manager.config_manager, 'save_config', MagicMock(side_effect=OSError('disk')))
    with pytest.raises(OSError):
        manager.select_desktop_session(other)
    assert manager.current_session is old
    assert manager.config_manager.config.last_session_id == 'old'
    assert manager.config_manager.config.last_persona == '银狼'


def test_new_session_is_saved_and_is_restart_target(manager):
    manager.select_desktop_session(session(manager, 'old'))
    new = manager.new_desktop_session()
    assert new.id != 'old'
    assert manager.storage.load_session(new.id) is not None
    restarted = ChatManager(None, manager.persona_manager,
                            ConfigManager(manager.config_manager.config_path), manager.storage)
    restarted.ensure_initial_session()
    assert restarted.current_session.id == new.id


def test_navigation_blocks_when_draft_flush_fails(monkeypatch):
    from src.gui.desktop_session_ui import prepare_navigation, Toast
    monkeypatch.setattr(Toast, 'error', MagicMock())
    host = NS(chat_view=NS(flush_draft=lambda: False), chat_manager=MagicMock())
    assert not prepare_navigation(host)
    host.chat_manager._save_desktop_current.assert_not_called()
    Toast.error.assert_called_once()


def test_exit_waits_for_input_transaction(monkeypatch):
    from src.gui.desktop_session_ui import finish_exit, Toast
    monkeypatch.setattr(Toast, 'warning', MagicMock())
    host = NS(_reply_request=NS(saving=True), chat_view=MagicMock(), chat_manager=MagicMock())
    assert not finish_exit(host)
    host.chat_view.flush_draft.assert_not_called()
    Toast.warning.assert_called_once()


def test_exit_failure_does_not_stop_services(monkeypatch):
    from src.gui.desktop_session_ui import finish_exit, Toast
    monkeypatch.setattr(Toast, 'error', MagicMock())
    host = NS(chat_view=NS(flush_draft=lambda: False), chat_manager=MagicMock(),
              _wechat_ctrl=MagicMock())
    assert not finish_exit(host)
    host._wechat_ctrl.stop.assert_not_called()


def test_pet_bubble_default_font_uses_pixel_units():
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtGui import QFontMetrics
    from src.gui.pet_bubble import PetBubble
    app = QApplication.instance() or QApplication([])
    bubble = PetBubble()
    assert bubble._font.pixelSize() > 0
    assert bubble._font.pointSizeF() < 0
    bubble.say('这是桌宠的一句话。')
    assert bubble.height() >= QFontMetrics(bubble._font).height() + 2 * bubble.PAD_Y
    assert not bubble.grab().isNull()
    bubble.hide()
    bubble._hide_timer.stop()
    bubble._anim.stop()
    bubble.deleteLater()
    app.processEvents()


def history_host(manager, monkeypatch):
    from PyQt6.QtWidgets import QWidget, QMessageBox
    from src.gui import history_panel
    host = QWidget()
    host.chat_manager = manager
    host.chat_view = MagicMock()
    host.chat_view.flush_draft.return_value = True
    host._refresh_history_list = MagicMock()
    for name in ('error', 'warning', 'success'):
        monkeypatch.setattr(history_panel.Toast, name, MagicMock())
    monkeypatch.setattr(QMessageBox, 'exec', lambda _: QMessageBox.StandardButton.Yes)
    return host


@pytest.mark.parametrize('operation', ['delete', 'clear'])
@pytest.mark.parametrize('state', ['saving', 'running', 'cancelling'])
def test_history_mutation_waits_for_target_request(manager, qapp, monkeypatch, operation, state):
    from src.gui.history_panel import HistoryPanelMixin, Toast
    target = session(manager, 'active', count=2)
    manager.select_desktop_session(target)
    host = history_host(manager, monkeypatch)
    task = NS(done=lambda: False)
    host._reply_request = NS(session_id=target.id, task=task, state=state, saving=state == 'saving')
    if operation == 'delete':
        HistoryPanelMixin._delete_session(host, target.id, None)
    else:
        HistoryPanelMixin._clear_all_messages(host)
    assert len(manager.storage.load_session(target.id).messages) == 2
    assert len(target.messages) == 2
    host.chat_view.forget_session_input.assert_not_called()
    Toast.warning.assert_called_once()
    host.deleteLater()


def test_delete_other_session_during_active_request_is_allowed(manager, qapp, monkeypatch):
    from src.gui.history_panel import HistoryPanelMixin
    active = session(manager, 'active', count=1)
    other = session(manager, 'other', count=2)
    manager.select_desktop_session(active)
    host = history_host(manager, monkeypatch)
    host._reply_request = NS(session_id=active.id, task=NS(done=lambda: False))
    HistoryPanelMixin._delete_session(host, other.id, None)
    assert manager.storage.load_session(other.id) is None
    assert len(manager.storage.load_session(active.id).messages) == 1
    host.chat_view.forget_session_input.assert_called_once_with(other.id, deleted=True)
    host.deleteLater()


def test_completed_request_session_can_be_deleted_without_recreation(manager, qapp, monkeypatch):
    from src.gui.history_panel import HistoryPanelMixin
    target = session(manager, 'finished', count=2)
    manager.select_desktop_session(target)
    host = history_host(manager, monkeypatch)
    host._reply_request = NS(session_id=target.id, task=NS(done=lambda: True))
    HistoryPanelMixin._delete_session(host, target.id, None)
    assert manager.storage.load_session(target.id) is None
    assert manager.current_session.id != target.id
    host.chat_view.forget_session_input.assert_called_once_with(target.id, deleted=True)
    host.deleteLater()


def test_clear_history_persists_and_keeps_unsent_draft(manager, qapp, monkeypatch):
    from src.gui.history_panel import HistoryPanelMixin
    target = session(manager, 'clear', count=2)
    manager.select_desktop_session(target)
    assert manager.storage.save_draft(target.id, '还未发送的文字', 'draft')
    host = history_host(manager, monkeypatch)
    HistoryPanelMixin._clear_all_messages(host)
    assert manager.storage.load_session(target.id).messages == []
    assert target.messages == []
    assert manager.storage.load_draft(target.id) == '还未发送的文字'
    host.chat_view.forget_session_input.assert_called_once_with(target.id)
    host.deleteLater()


def test_clear_history_write_failure_preserves_database_and_view(manager, qapp, monkeypatch):
    from src.gui.history_panel import HistoryPanelMixin, Toast
    target = session(manager, 'clear-failure', count=2)
    manager.select_desktop_session(target)
    host = history_host(manager, monkeypatch)
    save = manager.storage.save_session
    monkeypatch.setattr(manager.storage, 'save_session',
                        lambda value, incremental=True: save(value) if incremental else False)
    HistoryPanelMixin._clear_all_messages(host)
    assert len(manager.storage.load_session(target.id).messages) == 2
    assert len(target.messages) == 2
    host.chat_view.clear_messages.assert_not_called()
    Toast.error.assert_called_once()
    host.deleteLater()


def test_history_rechecks_request_after_confirmation(manager, qapp, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    from src.gui.history_panel import HistoryPanelMixin, Toast
    target = session(manager, 'modal', count=2)
    manager.select_desktop_session(target)
    host = history_host(manager, monkeypatch)
    def confirm(_):
        host._reply_request = NS(session_id=target.id, task=NS(done=lambda: False))
        return QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, 'exec', confirm)
    HistoryPanelMixin._delete_session(host, target.id, None)
    assert len(manager.storage.load_session(target.id).messages) == 2
    Toast.warning.assert_called_once()
    host.deleteLater()
