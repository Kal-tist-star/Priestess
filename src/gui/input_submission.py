"""桌面输入先提交，主线程确认后才进入模型与语音流程。"""
import asyncio

from .chat_composer import InputSubmission
from .toast import Toast
from ..core.reply_scope import bind_reply_scope, capture_reply_scope
from ..services.storage_input import UserMessageSaveError


class InputSubmissionMixin:
    def _composer_submission(self):
        getter = getattr(self.chat_view, 'pending_submission', None)
        item = getter() if getter else None
        return item if isinstance(item, InputSubmission) else None

    async def _persist_input(self, text, reply_scope=None, submission=None, image=None):
        scope = reply_scope or capture_reply_scope(self.chat_manager)
        session = scope.session
        request = getattr(self, '_reply_request', None)
        owned = request and request.task is asyncio.current_task()
        if owned:
            request.saving = True
        cancelled = False
        try:
            if session is None:
                raise UserMessageSaveError('会话未能建立')
            if submission and submission.session_id != session.id:
                raise UserMessageSaveError('输入与会话不匹配')
            with bind_reply_scope(self.chat_manager, scope):
                message = self.chat_manager.prepare_user_message(
                    text, submission_id=submission.id if submission else None)
            if image:
                message.metadata['image_base64'] = image
            work = asyncio.create_task(asyncio.to_thread(
                self.chat_manager.storage.commit_user_message,
                session, message, message.metadata['submission_id']))
            # 停止不能取消已进入 SQLite 的线程。等待明确提交/回滚，再停止生成。
            while True:
                try:
                    committed, inserted = await asyncio.shield(work)
                    break
                except asyncio.CancelledError:
                    cancelled = True
            with bind_reply_scope(self.chat_manager, scope):
                committed = self.chat_manager.accept_user_message(session, committed, inserted)
            if submission:
                self.chat_view.submission_saved(submission, committed)
        except Exception as error:
            if submission:
                self.chat_view.submission_failed(submission, '输入保存失败')
            else:
                Toast.error(self, '输入保存失败，尚未开始生成')
            raise UserMessageSaveError('输入未能保存') from error
        finally:
            if owned:
                request.saving = False
        if cancelled:
            raise asyncio.CancelledError
        if owned:
            self.chat_view.set_reply_state('running')
        return session, committed
