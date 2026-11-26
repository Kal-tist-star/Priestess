"""真实摘要生产者到提供商请求边界，所有客户端只用记录器。"""
import asyncio
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from src.core import api_client
from src.core.api_client import APIClient, APIProvider
from src.models.chat_message import ChatMessage, ChatSession
from src.models.persona import Persona
from src.services.summary_service import SummaryService


class Stream:
    def __init__(self):
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if getattr(self, "sent", False):
            raise StopAsyncIteration
        self.sent = True
        return NS(choices=[NS(delta=NS(content="收到。"))])

    async def close(self):
        self.closed = True


def make_api(monkeypatch):
    calls = []
    stream = Stream()

    async def create(**kwargs):
        calls.append(kwargs)
        if kwargs.get("stream"):
            return stream
        return NS(choices=[NS(message=NS(content="收到。", tool_calls=[]))],
                  content=[NS(text="收到。")])

    class ClaudeStream:
        async def __aenter__(self):
            self.text_stream = texts()
            return self

        async def __aexit__(self, *args):
            pass

    async def texts():
        yield "收到。"

    def claude_stream(**kwargs):
        calls.append(kwargs)
        return ClaudeStream()

    async def local_chat(**kwargs):
        calls.append(kwargs)
        return "收到。"

    async def local_stream(**kwargs):
        calls.append(kwargs)
        yield "收到。"

    client = NS(chat=NS(completions=NS(create=create)),
                messages=NS(create=create, stream=claude_stream))
    api = APIClient.__new__(APIClient)
    api._semaphore = asyncio.Semaphore(2)
    api.openai_client = api.deepseek_client = api.claude_client = client
    api.config_manager = NS(config=NS(openai_model="test", deepseek_model="test",
        claude_model="test", thinking_mode="off", max_retries=1, request_timeout=2))
    monkeypatch.setattr(api_client, "_is_async_openai", lambda _: True)
    monkeypatch.setattr(api_client, "_is_async_anthropic", lambda _: True)
    monkeypatch.setattr("src.core.local_llm_queue.LocalLLMQueue.get_instance_sync",
                        lambda: NS(chat=local_chat, chat_stream=local_stream, is_loaded=lambda: True))
    return api, calls, stream


@pytest.mark.parametrize("provider", list(APIProvider))
@pytest.mark.parametrize("mode", ["chat", "stream", "tools"])
def test_summary_reaches_provider_request(monkeypatch, provider, mode):
    if mode == "tools" and provider not in (APIProvider.OPENAI, APIProvider.DEEPSEEK):
        pytest.skip("提供商没有工具接口")
    api, calls, stream = make_api(monkeypatch)
    persona = Persona(name="测试", description="测试", system_prompt="完整人设", local_system_prompt="本地人设")
    session = ChatSession(id="context", title="摘要测试", persona_id=persona.name)
    session.add_message(ChatMessage(role="user", content="不应重复发送的旧正文"))
    session.add_message(ChatMessage(role="assistant", content="旧答复"))
    session.add_message(ChatMessage(role="user", content="继续刚才的话题"))
    session.metadata = {"summary_text": "用户计划周五去青岛", "summary_offset": 2}
    messages = SummaryService.build_messages_with_summary(session)
    messages.insert(1, {"role": "system", "content": "[每日早报]今天有雨"})
    before = deepcopy(messages)

    async def run():
        if mode == "stream":
            assert "".join([text async for text in api.chat_stream(
                messages, persona, provider, scene="extract")]) == "收到。"
        elif mode == "tools":
            assert (await api.chat_tools(messages, persona, [], provider=provider)).text == "收到。"
        else:
            assert await api.chat(messages, persona, provider, scene="extract") == "收到。"

    asyncio.run(run())
    assert messages == before
    assert len(calls) == 1
    request = calls[0]
    if provider == APIProvider.CLAUDE:
        blocks = request["system"]
        assert blocks[0]["cache_control"] == {"type": "ephemeral"}
        assert all("cache_control" not in block for block in blocks[1:])
        context = "\n".join(block["text"] for block in blocks)
    elif provider == APIProvider.LOCAL:
        context = request["system_prompt"]
    else:
        context = "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")
    assert "用户计划周五去青岛" in context
    assert "[每日早报]今天有雨" in context
    assert context.count("本地人设" if provider == APIProvider.LOCAL else "完整人设") == 1
    assert [m["content"] for m in request["messages"] if m["role"] == "user"] == ["继续刚才的话题"]
    if provider in (APIProvider.OPENAI, APIProvider.DEEPSEEK) and mode == "stream":
        assert stream.closed


def test_duplicate_persona_is_not_sent_twice():
    messages = [{"role": "system", "content": "人设"},
                {"role": "system", "content": "摘要"}, {"role": "user", "content": "继续"}]
    result = api_client._with_system(NS(system_prompt="人设"), messages)
    assert [m["content"] for m in result] == ["人设", "摘要", "继续"]


def test_native_openai_stream_is_closed_on_cancel(monkeypatch):
    api, _, _ = make_api(monkeypatch)
    async def run():
        entered = asyncio.Event()
        class BlockedStream(Stream):
            async def __anext__(self):
                entered.set()
                await asyncio.Future()
        blocked = BlockedStream()
        async def create(**kwargs):
            return blocked
        api.openai_client.chat.completions.create = create
        async def consume():
            async for _ in api._stream_openai_real(api.openai_client, "test", [], 100, NS(temperature=.7)):
                pass
        task = asyncio.create_task(consume())
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert blocked.closed
    asyncio.run(run())
