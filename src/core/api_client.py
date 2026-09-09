"""API客户端 — 支持 Claude / OpenAI / DeepSeek 三家 API"""

import asyncio
import random
from typing import Dict, List, Optional, Any
from enum import Enum
import anthropic
import openai
from ..models.persona import Persona
from ..utils.logger import get_logger

logger = get_logger(__name__)


class APIProvider(Enum):
    CLAUDE = "claude"
    OPENAI = "openai"
    DEEPSEEK = "deepseek"
    LOCAL = "local"


PROVIDER_MAP = {
    "claude": APIProvider.CLAUDE, "openai": APIProvider.OPENAI,
    "deepseek": APIProvider.DEEPSEEK, "local": APIProvider.LOCAL,
}
# 英语句子终结符（不依赖换行符）
_SENTENCE_ENDS = ("。", "！", "？", ". ", "! ", "? ", ".\n", "!\n", "?\n", "\n\n")


class APIClient:
    """API 客户端"""

    def __init__(self, config_manager):
        self.config_manager = config_manager
        self.claude_client = None
        self.openai_client = None
        self.deepseek_client = None
        self._semaphore = asyncio.Semaphore(3)  # 最多 3 个并发请求
        self._initialize_clients()

    def _initialize_clients(self):
        claude_key = self.config_manager.get_api_key("claude")
        if claude_key:
            try:
                self.claude_client = anthropic.Anthropic(api_key=claude_key)
            except Exception as e:
                logger.warning(f"初始化Claude客户端失败: {e}")

        openai_key = self.config_manager.get_api_key("openai")
        if openai_key:
            try:
                self.openai_client = openai.OpenAI(
                    api_key=openai_key,
                    timeout=self.config_manager.config.request_timeout,
                    max_retries=self.config_manager.config.max_retries,
                )
            except Exception as e:
                logger.warning(f"初始化OpenAI客户端失败: {e}")

        deepseek_key = self.config_manager.get_api_key("deepseek")
        if deepseek_key:
            self._init_deepseek(deepseek_key)

    def _init_deepseek(self, api_key: str):
        try:
            import deepseek
            self.deepseek_client = deepseek.DeepSeek(api_key=api_key)
            logger.info("使用DeepSeek官方SDK")
        except ImportError:
            self.deepseek_client = openai.OpenAI(
                api_key=api_key, base_url="https://api.deepseek.com",
                timeout=self.config_manager.config.request_timeout,
                max_retries=self.config_manager.config.max_retries,
            )
            logger.info("使用OpenAI兼容方式连接DeepSeek")
        except Exception as e:
            logger.warning(f"初始化DeepSeek客户端失败: {e}")

    async def initialize_async(self):
        pass

    def is_available(self, provider: APIProvider) -> bool:
        if provider == APIProvider.CLAUDE:
            return self.claude_client is not None
        elif provider == APIProvider.OPENAI:
            return self.openai_client is not None
        elif provider == APIProvider.DEEPSEEK:
            return self.deepseek_client is not None
        elif provider == APIProvider.LOCAL:
            try:
                from .local_llm_queue import LocalLLMQueue
                q = LocalLLMQueue.get_instance_sync()
                return q is not None and q.is_loaded()
            except Exception:
                return False
        return False

    def _resolve_provider(self) -> APIProvider:
        """统一的 provider 选择 + 可用性回退"""
        name = self.config_manager.config.default_provider
        provider = PROVIDER_MAP.get(name, APIProvider.DEEPSEEK)
        if not self.is_available(provider):
            available = self.get_available_providers()
            if available:
                fallback = available[0]
                logger.info(f"默认提供商 {name} 未配置，自动切换至 {fallback.value}")
                return fallback
            raise ValueError("未配置任何可用的 API 提供商，请在设置中添加 API 密钥")
        return provider

    # ================================================================
    # 流式聊天（通话模式）
    # ================================================================

    async def chat_stream(self, messages, persona, provider=None,
                          is_game_mode=False, is_call_mode=False):
        if provider is None:
            provider = self._resolve_provider()

        max_tokens = persona.get_max_tokens_for_mode(
            is_game_mode=is_game_mode, is_call_mode=is_call_mode
        )

        try:
            async for sentence in self._stream_sentences(messages, persona, max_tokens, provider):
                yield sentence
        except Exception as e:
            raise Exception(f"API调用失败: {str(e)}") from e

    async def _stream_sentences(self, messages, persona, max_tokens, provider):
        buf = ""
        total_chars = 0
        async for delta in self._stream_raw(messages, persona, max_tokens, provider):
            buf += delta
            total_chars += len(delta)
            while True:
                found = False
                for sep in _SENTENCE_ENDS:
                    idx = buf.find(sep)
                    if idx != -1:
                        sentence = buf[:idx + len(sep)].strip()
                        buf = buf[idx + len(sep):]
                        if sentence and len(sentence) > 1:
                            yield sentence
                        found = True
                        break
                if not found:
                    break
        remaining = buf.strip()
        logger.debug(f"[API] Stream done: {total_chars} total chars, remaining='{remaining[:60]}'")
        if remaining:
            yield remaining
        else:
            logger.warning("[API] No content in response!")

    async def _stream_raw(self, messages, persona, max_tokens, provider):
        if provider == APIProvider.LOCAL:
            async for text in self._stream_local_real(messages, persona, max_tokens):
                yield text
        elif provider == APIProvider.CLAUDE and self.claude_client:
            async for text in self._stream_claude_real(messages, persona, max_tokens):
                yield text
        elif provider in (APIProvider.OPENAI, APIProvider.DEEPSEEK) and (
            self.openai_client if provider == APIProvider.OPENAI else self.deepseek_client
        ):
            client = self.openai_client if provider == APIProvider.OPENAI else self.deepseek_client
            model = (self.config_manager.config.openai_model if provider == APIProvider.OPENAI
                     else self.config_manager.config.deepseek_model)
            oai_msgs = [{"role": "system", "content": persona.system_prompt}]
            oai_msgs.extend([m for m in messages if m["role"] != "system"])

            async for text in self._stream_openai_real(
                client, model, oai_msgs, max_tokens, persona
            ):
                yield text
        else:
            raise ValueError(f"API提供商 {provider} 不可用于流式")

    async def _stream_openai_real(self, client, model, oai_msgs, max_tokens, persona):
        """真正的流式：逐 chunk 通过 asyncio.Queue 从线程传入事件循环"""
        import threading
        loop = asyncio.get_running_loop()
        q = asyncio.Queue()

        def _put(item):
            # asyncio.Queue 非线程安全，须经事件循环线程投递
            loop.call_soon_threadsafe(q.put_nowait, item)

        def _producer():
            try:
                stream = client.chat.completions.create(
                    model=model, max_tokens=max_tokens,
                    temperature=persona.temperature, messages=oai_msgs, stream=True,
                    timeout=30.0,
                    presence_penalty=getattr(persona, 'presence_penalty', 0.4),
                    frequency_penalty=getattr(persona, 'frequency_penalty', 0.3),
                )
                for chunk in stream:
                    if chunk.choices:
                        c = chunk.choices[0].delta.content
                        if c:
                            _put(c)
            except Exception as e:
                logger.error(f"[API] Stream error: {e}")
                _put(e)
            finally:
                _put(None)

        threading.Thread(target=_producer, daemon=True).start()

        while True:
            text = await q.get()
            if text is None:
                break
            if isinstance(text, Exception):
                raise text
            yield text


    async def _stream_local_real(self, messages, persona, max_tokens):
        """本地模型流式推理"""
        from .local_llm_queue import LocalLLMQueue
        q = LocalLLMQueue.get_instance_sync()
        if q is None:
            raise RuntimeError("本地模型未初始化")
        async for sentence in q.chat_stream(
            messages=[{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
            system_prompt=persona.get_system_prompt(is_local=True),
            max_tokens=max_tokens,
            temperature=persona.temperature,
        ):
            yield sentence

    async def _stream_claude_real(self, messages, persona, max_tokens):
        """真正的流式：Claude SDK 逐 chunk 输出"""
        import threading
        loop = asyncio.get_running_loop()
        q = asyncio.Queue()
        claude_msgs = [m for m in messages if m["role"] != "system"]

        def _put(item):
            loop.call_soon_threadsafe(q.put_nowait, item)

        def _producer():
            try:
                with self.claude_client.messages.stream(
                    model=self.config_manager.config.claude_model,
                    max_tokens=max_tokens, temperature=persona.temperature,
                    system=persona.system_prompt, messages=claude_msgs,
                ) as stream:
                    for text in stream.text_stream:
                        _put(text)
            except Exception as e:
                _put(e)
            finally:
                _put(None)

        threading.Thread(target=_producer, daemon=True).start()

        while True:
            text = await q.get()
            if text is None:
                break
            if isinstance(text, Exception):
                raise text
            yield text

    # ================================================================
    # 非流式聊天
    # ================================================================

    # 可重试的 HTTP 状态码
    _RETRYABLE_STATUS = {429, 500, 502, 503, 504}

    def _is_retryable(self, error: Exception) -> bool:
        """判断错误是否值得重试"""
        err_str = str(error).lower()
        # 网络超时、连接错误
        if any(k in err_str for k in ["timeout", "connection", "timed out", "reset"]):
            return True
        # 速率限制
        if "429" in err_str or "rate" in err_str:
            return True
        # 服务端错误
        if any(k in err_str for k in ["500", "502", "503", "504"]):
            return True
        # 认证错误不重试
        if any(k in err_str for k in ["401", "403", "invalid api key", "unauthorized"]):
            return False
        # 参数错误不重试
        if "400" in err_str or "param" in err_str:
            return False
        return True

    async def chat(self, messages, persona, provider=None, is_game_mode=False) -> str:
        async with self._semaphore:
            return await self._chat_inner(messages, persona, provider, is_game_mode)

    async def _chat_inner(self, messages, persona, provider, is_game_mode) -> str:
        if provider is None:
            provider = self._resolve_provider()

        max_tokens = persona.get_max_tokens_for_mode(is_game_mode)
        max_retries = self.config_manager.config.max_retries
        timeout = self.config_manager.config.request_timeout or 30

        last_error = None
        for attempt in range(max_retries):
            try:
                if provider == APIProvider.LOCAL:
                    coro = self._chat_with_local(messages, persona, max_tokens)
                elif provider == APIProvider.CLAUDE and self.claude_client:
                    coro = self._chat_with_claude(messages, persona, max_tokens)
                elif provider == APIProvider.OPENAI and self.openai_client:
                    coro = self._chat_with_openai(messages, persona, max_tokens)
                elif provider == APIProvider.DEEPSEEK and self.deepseek_client:
                    coro = self._chat_with_deepseek(messages, persona, max_tokens)
                else:
                    raise ValueError(f"API提供商 {provider} 不可用")

                return await asyncio.wait_for(coro, timeout=timeout)

            except asyncio.TimeoutError:
                last_error = Exception(f"API 请求超时（{timeout}秒）")
                logger.warning(f"[API] 请求超时 (尝试 {attempt + 1}/{max_retries})")
                if attempt < max_retries - 1:
                    await asyncio.sleep(2 ** attempt + 0.5)
            except Exception as e:
                last_error = e
                if not self._is_retryable(e) or attempt >= max_retries - 1:
                    raise Exception(f"API调用失败: {str(e)}") from e
                # 指数退避 + 随机抖动
                delay = (2 ** attempt) + random.uniform(0, 1)
                logger.warning(f"[API] 调用失败 (尝试 {attempt + 1}/{max_retries}): {e}, {delay:.1f}秒后重试")
                await asyncio.sleep(delay)

        raise Exception(f"API调用失败: {str(last_error)}") from last_error

    async def _chat_with_claude(self, messages, persona, max_tokens) -> str:
        loop = asyncio.get_event_loop()
        claude_msgs = [{"role": m["role"], "content": m["content"]}
                       for m in messages if m["role"] != "system"]

        def _sync():
            resp = self.claude_client.messages.create(
                model=self.config_manager.config.claude_model,
                max_tokens=max_tokens, temperature=persona.temperature,
                system=persona.system_prompt, messages=claude_msgs,
            )
            return resp.content[0].text

        return await loop.run_in_executor(None, _sync)

    async def _chat_with_openai(self, messages, persona, max_tokens) -> str:
        loop = asyncio.get_event_loop()
        oai_msgs = [{"role": "system", "content": persona.system_prompt}]
        oai_msgs.extend(messages)

        def _sync():
            resp = self.openai_client.chat.completions.create(
                model=self.config_manager.config.openai_model,
                max_tokens=max_tokens, temperature=persona.temperature,
                messages=oai_msgs,
                presence_penalty=getattr(persona, 'presence_penalty', 0.4),
                frequency_penalty=getattr(persona, 'frequency_penalty', 0.3),
            )
            return resp.choices[0].message.content

        return await loop.run_in_executor(None, _sync)


    async def _chat_with_local(self, messages, persona, max_tokens) -> str:
        """本地模型非流式推理"""
        from .local_llm_queue import LocalLLMQueue
        q = LocalLLMQueue.get_instance_sync()
        if q is None:
            raise RuntimeError("本地模型未初始化")
        return await q.chat(
            messages=[{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
            system_prompt=persona.get_system_prompt(is_local=True),
            max_tokens=max_tokens,
            temperature=persona.temperature,
        )

    async def _chat_with_deepseek(self, messages, persona, max_tokens) -> str:
        loop = asyncio.get_event_loop()
        dk_msgs = [{"role": "system", "content": persona.system_prompt}]
        dk_msgs.extend(messages)

        def _sync():
            resp = self.deepseek_client.chat.completions.create(
                model=self.config_manager.config.deepseek_model,
                max_tokens=max_tokens, temperature=persona.temperature,
                messages=dk_msgs,
                presence_penalty=getattr(persona, 'presence_penalty', 0.4),
                frequency_penalty=getattr(persona, 'frequency_penalty', 0.3),
            )
            return resp.choices[0].message.content

        return await loop.run_in_executor(None, _sync)

    # ================================================================
    # 工具方法
    # ================================================================

    async def chat_compact(self, messages: list, persona, provider=None) -> str:
        """紧凑API调用 — 用于非用户面生成（内心独白、自我反思等）

        使用更低的token上限(200)，不加入游戏模式上下文。
        失败时返回空字符串（优雅降级）。
        """
        import copy
        compact_persona = copy.copy(persona)
        compact_persona.temperature = 0.4  # 低温度确保准确
        compact_persona.max_tokens = 200
        compact_persona.game_mode_max_tokens = 200
        try:
            return await self.chat(
                messages=messages,
                persona=compact_persona,
                is_game_mode=False
            )
        except Exception:
            return ""

    async def test_connection(self, provider: APIProvider) -> bool:
        try:
            test_persona = Persona(
                name="test", description="test",
                system_prompt="Reply with just 'OK'.", temperature=0.0, max_tokens=5,
            )
            await self.chat([{"role": "user", "content": "Hi"}], test_persona, provider)
            return True
        except Exception:
            return False

    def get_available_providers(self) -> List[APIProvider]:
        providers = []
        if self.claude_client:
            providers.append(APIProvider.CLAUDE)
        if self.openai_client:
            providers.append(APIProvider.OPENAI)
        if self.deepseek_client:
            providers.append(APIProvider.DEEPSEEK)
        return providers

    def update_api_keys(self, claude_key=None, openai_key=None, deepseek_key=None):
        if claude_key is not None:
            self.config_manager.set_api_key("claude", claude_key)
            self.claude_client = anthropic.Anthropic(api_key=claude_key) if claude_key else None

        if openai_key is not None:
            self.config_manager.set_api_key("openai", openai_key)
            self.openai_client = openai.OpenAI(api_key=openai_key) if openai_key else None

        if deepseek_key is not None:
            self.config_manager.set_api_key("deepseek", deepseek_key)
            if deepseek_key:
                self._init_deepseek(deepseek_key)
            else:
                self.deepseek_client = None

        self.config_manager.save_config()
