"""共享对话流程的流式传输与输出事件；业务提交仍由 ChatManager 执行。"""
import asyncio
from contextlib import suppress
from dataclasses import dataclass, replace
import re

from .reply_scope import capture_reply_scope, check_reply_cancelled
from ..utils.text_cleaner import extract_pet_emotion


class ReplyStreamInterrupted(RuntimeError):
    def __init__(self, text):
        super().__init__("流式回复中断")
        self.text = text
        self.message = None


class ReplySaveError(OSError):
    """正文未写入数据库，不得发布为已完成或继续执行回复后处理。"""


@dataclass(frozen=True)
class ReplyEvent:
    kind: str
    text: str = ""
    message: object = None
    error: Exception | None = None


class ReplyGeneration:
    """只改变文本传输方式，工具、记忆及保存不在此处另写一套。"""

    def __init__(self, publish, *, is_call_mode=False):
        self.publish = publish
        self.is_call_mode = is_call_mode
        self.spoken = False
        self._pending = ""

    def sentence(self, text, *, final=False):
        # 标签可能跨片段，闭合前保留，避免把半个情绪/搜索指令念出来。
        self._pending += text
        ready = self._pending
        for opening, closing in (("[", "]"), ("【", "】"), ("［", "］")):
            start = ready.rfind(opening)
            if start > ready.rfind(closing):
                ready, self._pending = ready[:start], ready[start:]
                break
        else:
            self._pending = ""
        if final:
            self._pending = ""
        ready, _ = extract_pet_emotion(ready)
        ready = re.sub(r"\[搜索[：:][^\]]*\]", "", ready)
        if ready.strip() and not ready.lstrip().startswith("["):
            self.spoken = True
            self.publish(ReplyEvent("sentence", text=ready))

    async def chat(self, api_client, messages, persona, *, is_game_mode):
        parts = []
        try:
            async for text in api_client.chat_stream(
                    messages=messages, persona=persona,
                    is_game_mode=is_game_mode, is_call_mode=self.is_call_mode):
                check_reply_cancelled()
                parts.append(text)
                self.sentence(text)
            check_reply_cancelled()
        except Exception as error:
            check_reply_cancelled()
            if parts:
                raise ReplyStreamInterrupted("".join(parts)) from error
            raise
        self.sentence("", final=True)
        return "".join(parts)


async def reply_events(manager, *, is_call_mode=False, is_game_mode=None):
    """生产任务只执行一次共享流程；消费中断时取消并等待该任务。"""
    queue = asyncio.Queue()
    generation = ReplyGeneration(queue.put_nowait, is_call_mode=is_call_mode)
    scope = capture_reply_scope(manager)
    if is_game_mode is not None:
        scope = replace(scope, game_mode=bool(is_game_mode))
    end = object()

    async def produce():
        try:
            message = await manager.get_ai_response(_generation=generation, _reply_scope=scope)
            check_reply_cancelled()
            if message and not (message.metadata or {}).get("is_error"):
                # 工具接口按回合返回，正式提交后再把正文交给朗读。
                if not generation.spoken and not (message.metadata or {}).get("silence"):
                    generation.sentence(message.content, final=True)
            queue.put_nowait(ReplyEvent("completed", message=message))
        except ReplyStreamInterrupted as error:
            queue.put_nowait(ReplyEvent("partial", message=error.message, error=error))
        except Exception as error:
            queue.put_nowait(ReplyEvent("error", error=error))
        finally:
            queue.put_nowait(end)

    task = asyncio.create_task(produce())
    try:
        while True:
            event = await queue.get()
            if event is end:
                break
            if event.kind == "error":
                raise event.error
            yield event
    finally:
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await task
