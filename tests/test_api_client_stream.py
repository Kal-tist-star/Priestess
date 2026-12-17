import asyncio
from types import SimpleNamespace

import pytest

from src.core import api_client


@pytest.mark.fast
def test_stream_preserves_paragraphs_short_replies_and_spaces(monkeypatch):
    ac = api_client.APIClient.__new__(api_client.APIClient)
    raw = "嗯\n\n说没就没\n\n骂吧 我先听着。\nWait. OK! 好？"

    async def run(chunks):
        async def stream(*args):
            for chunk in chunks:
                yield chunk

        monkeypatch.setattr(ac, "_stream_raw", stream)
        return "".join([s async for s in ac._stream_sentences([], None, 100, None)])

    for cut in range(len(raw) + 1):
        assert asyncio.run(run([raw[:cut], raw[cut:]])) == raw
    assert asyncio.run(run(raw)) == raw


class _FakeChunk:
    def __init__(self, content):
        self.choices = [SimpleNamespace(delta=SimpleNamespace(content=content))]


class _FakeCompletions:
    def __init__(self, chunks):
        self._chunks = chunks
        self.create_kwargs = None

    def create(self, **kwargs):
        self.create_kwargs = kwargs
        return iter(self._chunks)


class _FakeClient:
    def __init__(self, chunks):
        self.chat = SimpleNamespace(completions=_FakeCompletions(chunks))


@pytest.mark.fast
def test_stream_openai_real_persona_and_chunks():
    chunks = [_FakeChunk("你好"), _FakeChunk("，"), _FakeChunk("世界")]
    client = _FakeClient(chunks)
    persona = SimpleNamespace(
        temperature=0.7, presence_penalty=0.5, frequency_penalty=0.3
    )
    ac = api_client.APIClient.__new__(api_client.APIClient)

    async def run():
        out = []
        async for text in ac._stream_openai_real(
            client, "test-model", [{"role": "user", "content": "hi"}], 100, persona
        ):
            out.append(text)
        return out

    result = asyncio.run(run())
    assert result == ["你好", "，", "世界"]
    # 修复前 persona 未传入会导致 NameError；此处验证 penalty 正确传递
    assert client.chat.completions.create_kwargs["temperature"] == 0.7
    assert client.chat.completions.create_kwargs["presence_penalty"] == 0.5
    assert client.chat.completions.create_kwargs["frequency_penalty"] == 0.3


@pytest.mark.fast
def test_stream_propagates_exception():
    class _Boom:
        def create(self, **kwargs):
            raise RuntimeError("API 挂了")

    client = SimpleNamespace(chat=SimpleNamespace(completions=_Boom()))
    persona = SimpleNamespace(
        temperature=0.7, presence_penalty=0.5, frequency_penalty=0.3
    )
    ac = api_client.APIClient.__new__(api_client.APIClient)

    async def run():
        async for _ in ac._stream_openai_real(
            client, "m", [{"role": "user", "content": "hi"}], 100, persona
        ):
            pass

    import pytest
    with pytest.raises(RuntimeError, match="API 挂了"):
        asyncio.run(run())
