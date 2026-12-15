"""共享对话流程的流式传输与输出事件；业务提交仍由 ChatManager 执行。"""
import asyncio
import copy
import os
from math import ceil, log2
from contextlib import suppress
from dataclasses import dataclass, replace
import re

from .reply_scope import capture_reply_scope, check_reply_cancelled
from ..services.de_ai_processor import DeAIPostProcessor, MAX_REPLY_CHARS
from ..services.sticker_service import iter_sticker_tags, strip_sticker_tags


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

    @property
    def has_spoken(self):
        return bool(self._spoken)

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


def pacing_context(messages, user, intent):
    """只带走本会话最近三个用户间隔均值和意图，不在消息元数据复制原文。"""
    if re.search(r"详细|步骤|列一下|展开说", user or ""):
        intent = "ask"
    stamps = []
    rhythm = None
    for message in reversed(messages):
        if message.role == "user":
            stamps.append(message.timestamp)
            if len(stamps) == 4:
                try:
                    gaps = [(a - b).total_seconds() for a, b in zip(stamps, stamps[1:])]
                    if min(gaps) >= 0:
                        rhythm = sum(gaps) / 3
                except (TypeError, AttributeError):
                    pass
                break
    return {"rhythm": rhythm, "intent": intent}


def segment_plan(text, rhythm, intent):
    """返回展示气泡与各自的前置等待毫秒。正文仍按整条入库、朗读。"""
    single = [(text, 0)]
    if (len(text) <= 120 or intent == "ask" or os.getenv("PURESIS_TYPING") == "0"
            or re.search(r"```|~~~|^\s*[-*0-9]", text, re.M) or iter_sticker_tags(text)):
        return single
    try:
        from ..services.qq_sender import split_bubbles
        # 无显式分隔时尽量均分，避免 121 字硬切成 120 + 1。
        count = min(4, max(2, ceil(len(text) / 160)))
        bubbles = split_bubbles(text, max_chars=max(80, ceil(len(text) / count)))
        if len(bubbles) < 2:
            return single
        if len(bubbles) > 4:
            # 超多短行或超长正文：按原文位置分四组，组内换行、空格都保留。
            cuts = [0]
            for i in range(1, 4):
                mid = len(text) * i // 4
                radius = len(text) // 24
                candidates = [k + 1 for k in range(mid - radius, mid + radius)
                              if text[k] in "\n　。！？!?；;"]
                cuts.append(min(candidates, key=lambda k: abs(k - mid), default=mid))
            cuts.append(len(text))
            bubbles = [text[a:b].strip() for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]
        speed = .6 if rhythm is not None and 0 <= rhythm < 5 else 1
        plan = [(bubbles[0], 0)]
        remaining = 6000
        for i, piece in enumerate(bubbles[1:], 1):
            base = min(2500, max(600, 300 + 45 * len(bubbles[i - 1])))
            wait = min(remaining, round(base * (1 + .35 * log2(i + 1)) * speed))
            plan.append((piece, wait))
            remaining -= wait
        return plan
    except Exception:
        return single


_REPEAT_REQUEST = re.compile(
    r"复述|重复|原样|照抄|逐字|一字不|再.{0,5}(?:一遍|一次|遍|说说)|重说|纠正|更正|改成|说错|记错|不对|不是.{0,15}是")
_FACT = re.compile(r"\d|[零〇一二两三四五六七八九十百千万]+[年月日号点时分秒元块次天个]|(?:周|星期|礼拜)[一二三四五六日天]")
_RETRY_HINT = "换一个开头，不要复用上一句的前五个字"


async def review_repetition(cm, persona, messages, response, trace, *, detector, user,
                            processor, mood, generation, restricted, action_threshold=.8):
    """只评估未承诺的候选。已播、工具、搜索、复述、短答和事实更正保留首稿。"""
    from ..utils.text_cleaner import extract_pet_emotion
    from ..utils.perf_log import append_row
    from .tool_reply import plain_reply

    body = extract_pet_emotion(response)[0].strip()
    result = detector.check(body, record=False, action_threshold=action_threshold)
    if not isinstance(result, dict):
        return response
    trace["repetition_score"] = result["similarity"]
    trace["final_repetitive"] = result["is_repetitive"]
    if not result["is_repetitive"]:
        return response

    if (result["actionable"] and os.getenv("PURESIS_QUALITY_GATE") != "0"
            and not restricted and not (generation and generation.has_spoken)
            and len(re.sub(r"\W", "", body)) >= 8
            and not _REPEAT_REQUEST.search(user) and not _FACT.search(user + " " + body)
            and not iter_sticker_tags(body) and "```" not in body):
        trace["retry_count"] = 1
        try:
            check_reply_cancelled()
            retry = copy.copy(persona)
            retry.system_prompt += "\n" + _RETRY_HINT
            if cm._is_local:
                retry.local_system_prompt = retry.system_prompt
            context = cm._fit_context(messages, retry.system_prompt, retry)
            # 不复用流式发布器。二稿完整检查后，finish 才能把定稿交给语音。
            raw = await plain_reply(cm, retry, context)
            check_reply_cancelled()
            edits = {}
            candidate = processor.process(raw, persona=persona.name, mood=mood, trace=edits)
            clean = extract_pet_emotion(candidate)[0].strip()
            if (not clean or re.search(r"\[搜索[:：]", clean) or iter_sticker_tags(clean)):
                trace["retry_failed"] = True
            else:
                second = detector.check(clean, record=False, action_threshold=action_threshold)
                trace.update(edits, retry_score=second["similarity"],
                             final_repetitive=second["is_repetitive"],
                             retry_failed=second["actionable"])
                response = candidate
        except Exception:
            check_reply_cancelled()
            trace["retry_failed"] = True

    append_row("quality.jsonl", {
        "kind": "repetition", "score": result["similarity"],
        "opening": bool(result["opening_pattern"]), "retry_count": trace["retry_count"],
        "retry_failed": trace.get("retry_failed", False), "retry_score": trace.get("retry_score"),
    })
    return response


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
