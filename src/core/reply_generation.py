"""共享对话流程的流式传输与输出事件；业务提交仍由 ChatManager 执行。"""
import asyncio
from contextlib import suppress
from dataclasses import dataclass, replace
import re

from .reply_scope import capture_reply_scope, check_reply_cancelled
from ..services.de_ai_processor import DeAIPostProcessor, MAX_REPLY_CHARS
from ..services.sticker_service import strip_sticker_tags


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
        self._spoken = ""

    def _speak(self, body: str):
        # 流式预读过的前缀不重复发。搜索补答可能是独立的第二段正文。
        tail = body.removeprefix(self._spoken)
        if tail.strip() and not tail.lstrip().startswith("["):
            self.publish(ReplyEvent("sentence", text=tail))
            self._spoken = body

    def finish(self, body: str):
        # 入库时已去掉情绪标记。搜索请求、表情包和残缺标签不交给语音。
        body = strip_sticker_tags(body)
        body = re.sub(r"\[搜索[：:][^\]]*\]", "", body)
        body = re.sub(r"[\[【［][^\]】］]*$", "", body)
        self._speak(body)

    async def chat(self, api_client, messages, persona, *, is_game_mode):
        parts = []
        preview = ""
        try:
            async for text in api_client.chat_stream(
                    messages=messages, persona=persona,
                    is_game_mode=is_game_mode, is_call_mode=self.is_call_mode):
                check_reply_cancelled()
                parts.append(text)
                if preview is not None:
                    preview = (preview + text).lstrip()
                    if DeAIPostProcessor.can_speak_early(preview):
                        self._speak(preview)
                    elif len(preview) > MAX_REPLY_CHARS // 2:
                        preview = None
            check_reply_cancelled()
        except Exception as error:
            check_reply_cancelled()
            if parts:
                raise ReplyStreamInterrupted("".join(parts)) from error
            raise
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
                if not (message.metadata or {}).get("silence"):
                    generation.finish(message.content)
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
