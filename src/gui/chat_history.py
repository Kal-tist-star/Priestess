"""聊天展示状态：以现有消息行作为阅读锚，不改变存储与生成流程。"""
from PyQt6.QtCore import QPoint, QTimer
from PyQt6 import sip
from ..models.chat_message import is_silent_reply


class ChatHistoryMixin:
    @staticmethod
    def _visible_history_messages(session):
        return [m for m in session.messages
                if m.role in ('user', 'assistant') and not is_silent_reply(m)]

    def _history_rows(self):
        return [self.msg_layout.itemAt(i).widget()
                for i in range(self.msg_layout.count())
                if hasattr(self.msg_layout.itemAt(i).widget(), '_chat_time')]

    def _view_scope(self):
        session = self.chat_manager.current_session
        return (self._view_generation, id(session))

    def _scroll_changed(self, value):
        if not self._setting_scroll:
            self._scroll_revision += 1
        if self.scroll.verticalScrollBar().maximum() - value <= 50:
            self.new_reply_btn.hide()

    def _set_scroll_value(self, value):
        self._setting_scroll = True
        try:
            self.scroll.verticalScrollBar().setValue(value)
        finally:
            self._setting_scroll = False

    def _is_near_bottom(self):
        bar = self.scroll.verticalScrollBar()
        return bar.maximum() - bar.value() <= 50

    def _schedule_scroll_to_bottom(self):
        self._defer_scroll(lambda: self._set_scroll_value(
            self.scroll.verticalScrollBar().maximum()))

    def _follow_incoming_content(self, was_at_bottom):
        if was_at_bottom:
            self._schedule_scroll_to_bottom()
        else:
            self.new_reply_btn.show()

    def _capture_reading_position(self):
        sb = self.scroll.verticalScrollBar()
        viewport = self.scroll.viewport()
        for row in self._history_rows():
            y = row.mapTo(viewport, QPoint()).y()
            if y + row.height() > 0:
                return (row, y, sb.value(), sb.maximum() - sb.value() <= 50)
        return (None, 0, sb.value(), sb.maximum() - sb.value() <= 50)

    def _defer_scroll(self, action):
        """布局完成后执行；换会话、清空或用户滚动后旧回调作废。"""
        scope, revision = self._view_scope(), self._scroll_revision

        def settle():
            if sip.isdeleted(self) or scope != self._view_scope():
                return
            if revision != self._scroll_revision:
                return
            action()

        # 第二次校准处理 QTextDocument 延后的高度更新，不抢用户新操作。
        QTimer.singleShot(0, settle)
        QTimer.singleShot(80, settle)

    def _restore_reading_position(self, anchor, *, follow_bottom=False):
        row, y, old_value, was_bottom = anchor

        def restore():
            if follow_bottom and was_bottom:
                self._set_scroll_value(self.scroll.verticalScrollBar().maximum())
            elif row is not None and not sip.isdeleted(row):
                offset = row.mapTo(self.scroll.viewport(), QPoint()).y() - y
                self._set_scroll_value(self.scroll.verticalScrollBar().value() + offset)
            else:
                self._set_scroll_value(old_value)

        self._defer_scroll(restore)

    def _normalize_history_groups(self):
        """前插后重算日期/五分钟分隔和连续分组，保留消息行身份。"""
        rows = self._history_rows()
        for i in reversed(range(self.msg_layout.count())):
            widget = self.msg_layout.itemAt(i).widget()
            if widget is not None and widget.objectName() == 'timeSepHost':
                self.msg_layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
        last_time = last_role = last_sep = None
        for row in rows:
            stamp, role = row._chat_time, row._chat_role
            needs_sep = (last_time is None or stamp.date() != last_time.date()
                         or (last_sep is not None and (stamp - last_sep).total_seconds() > 300))
            continuation = (not needs_sep and role == last_role and last_time is not None
                            and 0 <= (stamp - last_time).total_seconds() < 120)
            if needs_sep:
                sep = self._add_time_separator(stamp)
                self.msg_layout.removeWidget(sep)
                self.msg_layout.insertWidget(self.msg_layout.indexOf(row), sep)
                last_sep = stamp
            row._chat_avatar.setVisible(not continuation)
            row._chat_timestamp.setVisible(not continuation)
            vm = 2 if continuation else 6
            row.layout().setContentsMargins(24, vm, 24, vm)
            if not continuation:
                last_sep = stamp
            last_time, last_role = stamp, role
        self._last_msg_time, self._last_msg_role = last_time, last_role
        self._last_sep_time = last_sep

    def refresh_message_theme(self):
        from .chat_message_theme import refresh_message_theme
        anchor = self._capture_reading_position()
        refresh_message_theme(self)
        self._reflow_bubbles()
        self._restore_reading_position(anchor, follow_bottom=True)

    def _load_earlier_messages(self, button_widget):
        session = self.chat_manager.current_session
        if not session or self._oldest_rendered_idx <= 0:
            return
        # 已从布局移除的旧按钮（快速连点）不能再加载一批。
        if self.msg_layout.indexOf(button_widget) < 0:
            return
        anchor = self._capture_reading_position()
        self._scroll_revision += 1  # 取消本批之前尚未执行的跟随滚动。
        all_msgs = self._visible_history_messages(session)
        end = self._oldest_rendered_idx
        start = max(0, end - 30)
        self.msg_layout.removeWidget(button_widget)
        button_widget.hide()
        button_widget.deleteLater()
        for msg in reversed(all_msgs[start:end]):
            self._add_message_at_top(msg.role, msg.content, session.persona_id, msg.timestamp)
        self._oldest_rendered_idx = start
        self._normalize_history_groups()
        if start:
            self._add_load_more_button(start)
        self._restore_reading_position(anchor)
