"""一次生成的任务上下文，与 GUI 当前选择分离。

后台子任务继承上下文，摘要/记忆/出站仍归原会话。流式每次推进时绑定，
yield 前解除，防止把生成上下文泄漏到 GUI 消费者。
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
import inspect
import asyncio

_active = ContextVar("puresis_reply_scope", default=None)


def check_reply_cancelled():
    """第三方吞掉 CancelledError 后，也不能把已停止的结果继续提交。"""
    task = asyncio.current_task()
    if task and task.cancelling():
        raise asyncio.CancelledError


@dataclass(frozen=True)
class ReplyScope:
    session: object
    contact_id: str | None
    speaker: dict | None
    game_mode: bool


def _scope(owner):
    active = _active.get()
    return active[1] if active is not None and active[0] is owner else None


def capture_reply_scope(owner):
    speaker = getattr(owner, "_current_speaker_meta", None)
    return ReplyScope(owner.current_session,
                      getattr(owner, "_current_contact_id", None),
                      dict(speaker) if isinstance(speaker, dict) else None,
                      owner.is_game_mode)


@contextmanager
def bind_reply_scope(owner, scope):
    token = _active.set((owner, scope))
    try:
        yield
    finally:
        _active.reset(token)


def bound_reply(method):
    if inspect.isasyncgenfunction(method):
        @wraps(method)
        async def stream(self, *args, **kwargs):
            scope = kwargs.pop("_reply_scope", None) or capture_reply_scope(self)
            iterator = method(self, *args, **kwargs)
            try:
                while True:
                    try:
                        with bind_reply_scope(self, scope):
                            part = await anext(iterator)
                    except StopAsyncIteration:
                        break
                    yield part
            finally:
                with bind_reply_scope(self, scope):
                    await iterator.aclose()
        return stream

    @wraps(method)
    async def reply(self, *args, **kwargs):
        scope = kwargs.pop("_reply_scope", None) or capture_reply_scope(self)
        with bind_reply_scope(self, scope):
            return await method(self, *args, **kwargs)
    return reply


class ReplyScopeMixin:
    @property
    def current_session(self):
        scope = _scope(self)
        return scope.session if scope else getattr(self, "_selected_session", None)

    @current_session.setter
    def current_session(self, value):
        self._selected_session = value

    @property
    def _current_contact_id(self):
        scope = _scope(self)
        return scope.contact_id if scope else getattr(self, "_selected_contact_id", None)

    @_current_contact_id.setter
    def _current_contact_id(self, value):
        self._selected_contact_id = value

    @property
    def _current_speaker_meta(self):
        scope = _scope(self)
        return scope.speaker if scope else getattr(self, "_selected_speaker", None)

    @_current_speaker_meta.setter
    def _current_speaker_meta(self, value):
        self._selected_speaker = value

    @property
    def is_game_mode(self):
        scope = _scope(self)
        return scope.game_mode if scope else getattr(self, "_selected_game_mode", False)

    @is_game_mode.setter
    def is_game_mode(self, value):
        self._selected_game_mode = value
