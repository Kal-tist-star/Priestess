"""会话草稿与输入提交确认；保存结果不能覆盖后来编辑的内容。"""
from dataclasses import dataclass
from uuid import uuid4

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QPushButton


@dataclass(frozen=True)
class InputSubmission:
    id: str
    session_id: str
    text: str
    image: str | None
    revision: str


class ChatComposerMixin:
    def _init_composer(self):
        self._draft_session_id = None
        self._draft_revision = uuid4().hex
        self._draft_cache = {}
        self._draft_dirty = False
        self._draft_loading = False
        self._draft_read_failed = False
        self._pending_submission = None
        self._failed_inputs = {}
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(400)
        self._draft_timer.timeout.connect(self.flush_draft)
        self.composer_notice = QPushButton()
        self.composer_notice.setObjectName('GlassSecondaryBtn')
        self.composer_notice.clicked.connect(self._retry_draft)
        self.layout().insertWidget(self.layout().count() - 1, self.composer_notice)
        self.composer_notice.hide()
        self.input_field.textChanged.connect(self._draft_edited)

    def _composer_error(self, text):
        self.composer_notice.setText(text)
        self.composer_notice.show()

    def _draft_edited(self):
        if self._draft_loading:
            return
        self._draft_revision = uuid4().hex
        self._draft_dirty = True
        self._cache_draft()
        self._draft_timer.start()

    def _cache_draft(self):
        if self._draft_session_id and not self._draft_read_failed:
            self._draft_cache[self._draft_session_id] = dict(
                text=self.input_field.toPlainText(), revision=self._draft_revision,
                image=self._pending_image, dirty=self._draft_dirty)

    def flush_draft(self):
        self._draft_timer.stop()
        if self._draft_read_failed:
            return False
        if not self._draft_dirty or not self._draft_session_id:
            return True
        self._cache_draft()
        try:
            ok = self.chat_manager.storage.save_draft(
                self._draft_session_id, self.input_field.toPlainText(), self._draft_revision)
        except Exception:
            ok = False
        if not ok:
            self._composer_error('草稿未保存 · 点击重试，当前文字仍保留')
            return False
        self._draft_dirty = False
        self._cache_draft()
        if self._draft_session_id in self._failed_inputs:
            self._composer_error('有未保存的输入 · 点击重试，当前草稿保留')
        else:
            self.composer_notice.hide()
        return True

    def _retry_draft(self):
        failed = self._failed_inputs.get(self._draft_session_id)
        if failed and not getattr(self, '_reply_pending', False):
            self._dispatch_submission(failed)
        elif self._draft_read_failed:
            self.sync_draft_session(retry=True)
        else:
            self.flush_draft()
        self.input_field.setFocus()

    def sync_draft_session(self, *, retry=False):
        session = self.chat_manager.current_session
        sid = session.id if session else None
        if sid == self._draft_session_id and not retry:
            return
        previous = self._draft_session_id
        if previous and not retry:
            self.flush_draft()
            self._cache_draft()
        carry = self.input_field.toPlainText() if previous is None else ''
        carry_image = self._pending_image if previous is None else None
        self._draft_session_id = sid
        self._draft_read_failed = False
        record = self._draft_cache.get(sid)
        if record is None:
            try:
                record = self.chat_manager.storage.load_draft_record(sid) if sid else None
            except Exception:
                self._draft_read_failed = True
                record = None
        record = record or dict(text=carry, revision=uuid4().hex, dirty=bool(carry), image=carry_image)
        self._draft_loading = True
        try:
            self.input_field.setPlainText(record['text'])
            self._pending_image = record.get('image')
        finally:
            self._draft_loading = False
        self._draft_revision = record['revision']
        self._draft_dirty = record.get('dirty', False)
        self.input_field.setReadOnly(self._draft_read_failed)
        if self._draft_read_failed:
            self._composer_error('草稿读取失败 · 点击重试')
        else:
            self.composer_notice.hide()
            if sid in self._failed_inputs:
                self._composer_error('有未保存的输入 · 点击重试，当前草稿保留')
        if self._draft_dirty:
            self._draft_timer.start()

    def pending_submission(self):
        return self._pending_submission

    def forget_session_input(self, session_id, *, deleted=False):
        """历史删除/清空后撤掉旧输入重试；清空记录仍保留未发送草稿。"""
        self._failed_inputs.pop(session_id, None)
        if deleted:
            self._draft_cache.pop(session_id, None)
            if self._draft_session_id == session_id:
                self._draft_timer.stop()
                self._draft_loading = True
                try:
                    self.input_field.clear()
                    self._pending_image = None
                finally:
                    self._draft_loading = False
                self._draft_session_id = None
                self._draft_revision = uuid4().hex
                self._draft_dirty = False
                self._draft_read_failed = False
                self.input_field.setReadOnly(False)
        if self._draft_session_id in (None, session_id):
            self.composer_notice.hide()

    def _send_input(self):
        if getattr(self, '_reply_pending', False):
            return
        if self._draft_read_failed:
            self._composer_error('请先重试读取草稿，避免覆盖原输入')
            return
        raw = self.input_field.toPlainText()
        if not raw.strip() and not self._pending_image:
            return
        if len(raw) > 2000:
            self._composer_error('消息超过 2000 字，请缩短后发送；原文已保留')
            return
        try:
            self.chat_manager._ensure_session()
            self.sync_draft_session()
            session = self.chat_manager.current_session
            if session is None:
                raise RuntimeError('no session')
        except Exception:
            self._composer_error('会话未能保存，请重试；原文已保留')
            return
        if self._draft_read_failed:
            return
        raw = self.input_field.toPlainText()
        # 发送可能发生在 400ms 防抖之前；先保住文字，提交成功再按版本删除。
        if not self.flush_draft():
            return
        submission = InputSubmission(self._draft_revision, session.id, raw,
                                     self._pending_image, self._draft_revision)
        self._dispatch_submission(submission)

    def _dispatch_submission(self, submission):
        self._pending_submission = submission
        self.set_reply_state('saving')
        self.composer_notice.hide()
        if submission.image:
            self.image_sent.emit(submission.text.strip(), submission.image)
        else:
            self.message_sent.emit(submission.text.strip())

    def submission_saved(self, submission, message):
        self._failed_inputs.pop(submission.session_id, None)
        record = self._draft_cache.get(submission.session_id)
        if record and record['revision'] == submission.revision:
            self._draft_cache.pop(submission.session_id, None)
        current = self.chat_manager.current_session
        if current and current.id == submission.session_id:
            # 会话重载可能已显示数据库里的这条消息；按提交编号识别，不按文本去重。
            if not any(getattr(row, '_submission_id', None) == submission.id
                       for row in self._history_rows()):
                self._add_message('user', message.content, current.persona_id,
                                  message.timestamp, force_scroll=True)
                self._history_rows()[-1]._submission_id = submission.id
            if self._draft_revision == submission.revision:
                self._draft_timer.stop()
                self._draft_loading = True
                try:
                    self.input_field.clear()
                    self._pending_image = None
                finally:
                    self._draft_loading = False
                self._draft_revision = uuid4().hex
                self._draft_dirty = False
                self._cache_draft()
            if self._pending_image in (None, submission.image):
                self._pending_image = None
                from PyQt6.QtGui import QIcon
                from .icons import IconProvider
                self.image_btn.setIcon(QIcon(IconProvider.instance(20)._get('attach', False)))
                self.image_btn.setToolTip('发送图片')
                self._cache_draft()
            self.composer_notice.hide()
        if self._pending_submission is submission:
            self._pending_submission = None

    def submission_failed(self, submission, reason):
        self._failed_inputs[submission.session_id] = submission
        if self._draft_session_id == submission.session_id:
            self._composer_error(reason + ' · 点击重试，当前草稿保留')
        if self._pending_submission is submission:
            self._pending_submission = None
