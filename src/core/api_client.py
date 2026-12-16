"""API客户端 — 支持 Claude / OpenAI / DeepSeek 三家 API"""

import asyncio
import random
import threading
import time
from typing import List
from enum import Enum
from ..models.config import THINKING_POLICY, THINKING_EFFORT_BY_SCENE
from ..models.persona import Persona
from ..services.behavior_profile import profile_for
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

# 推理模型（思考模式下 temperature / penalty 会被拒或被忽略）前缀
_REASONING_MODEL_PREFIXES = ("gpt-5", "o1", "o3", "o4")

# Claude 的 output_config.effort 合法五档。场景表里若给了不在这五档里的值
# （例如以后加了自定义档位），回落到 high 而不是把非法值发出去撞 400。
_CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")


def _is_reasoning_model(model: str) -> bool:
    m = (model or "").lower()
    return any(m.startswith(p) for p in _REASONING_MODEL_PREFIXES)


def _is_async_openai(client) -> bool:
    """这个客户端是不是 openai 的原生异步客户端。

    为什么要判断：`_stream_openai_real` 既可能拿到 `AsyncOpenAI`（生产路径），
    也可能拿到同步 `OpenAI` 或测试替身（SimpleNamespace）。前者直接 `async for`，
    后者没有原生的异步迭代，只能走线程桥兜底。
    """
    import openai
    return isinstance(client, openai.AsyncOpenAI)


def _is_async_anthropic(client) -> bool:
    import anthropic
    return isinstance(client, anthropic.AsyncAnthropic)



def resolve_thinking_mode(scene: str, configured: str = "auto") -> bool:
    """把「场景 + 配置」解析成本次调用是否开思考。

    configured 取值："auto" 查 THINKING_POLICY；"enabled"/"disabled" 强制覆盖。
    未知 configured 值一律按 auto 处理——配置是用户手改的，不能因此把主链路弄挂。
    """
    if configured == "enabled":
        return True
    if configured == "disabled":
        return False
    return THINKING_POLICY.get(scene, THINKING_POLICY["base"]) == "enabled"



class ToolCallReq:
    """模型请求调用的一次工具。`error` 非空表示参数没能解析。"""

    __slots__ = ("id", "name", "arguments", "error", "raw_arguments")

    def __init__(self, id: str = "", name: str = "", arguments: dict = None,
                 error: str = "", raw_arguments: str = ""):
        self.id = id
        self.name = name
        self.arguments = arguments or {}
        self.error = error
        self.raw_arguments = raw_arguments

    def __repr__(self) -> str:      # 只给日志看，别把整个参数表刷进日志
        return f"ToolCallReq({self.name}, err={bool(self.error)})"


class ToolReply:
    """一次带工具的回复：正文 + 她想调的工具。"""

    __slots__ = ("text", "tool_calls", "unsupported")

    def __init__(self, text: str = "", tool_calls: List["ToolCallReq"] = None,
                 unsupported: str = ""):
        self.text = text
        self.tool_calls = tool_calls or []
        #: 非空 = 这家 provider 不支持工具，调用方应当退回纯文本路径
        self.unsupported = unsupported

    def __repr__(self) -> str:
        return (f"ToolReply(text={len(self.text)}ch, "
                f"calls={[c.name for c in self.tool_calls]}, "
                f"unsupported={self.unsupported!r})")


def _with_system(persona, messages):
    """人设放在首位，保留历史摘要、早报等附加 system 上下文。

    只去掉与人设完全相同的重复项，不修改调用方的列表。
    """
    sys_text = getattr(persona, "system_prompt", "") or ""
    if not sys_text:
        return list(messages)
    return ([{"role": "system", "content": sys_text}]
            + [m for m in messages
               if not (m.get("role") == "system" and m.get("content") == sys_text)])


def _system_context(base_prompt, messages):
    """不接受 system 消息的适配器，将附加上下文并入独立 system 参数。"""
    parts = [base_prompt] if base_prompt else []
    parts.extend(m["content"] for m in messages
                 if m.get("role") == "system" and m.get("content")
                 and m["content"] != base_prompt)
    return parts


class APIClient:
    """API 客户端"""

    def __init__(self, config_manager, *, defer_clients=False):
        self.config_manager = config_manager
        self.claude_client = None
        self.openai_client = None
        self.deepseek_client = None
        self._semaphore = asyncio.Semaphore(3)  # 最多 3 个并发请求
        self._client_lock = threading.RLock()
        self._clients_pending = True
        if not defer_clients:
            self._initialize_clients()

    def _ensure_clients(self):
        # 首条消息与后台健康检查可能来自不同的事件循环。
        with self._client_lock:
            if self._clients_pending:
                self._initialize_clients()

    def _initialize_clients(self):
        with self._client_lock:
            self._clients_pending = True
            self.claude_client = self.openai_client = self.deepseek_client = None
            cfg = self.config_manager.config
            claude_key = self.config_manager.get_api_key("claude")
            if claude_key:
                try:
                    import anthropic
                    kw = {"api_key": claude_key}
                    if cfg.claude_base_url:
                        kw["base_url"] = cfg.claude_base_url
                    self.claude_client = anthropic.AsyncAnthropic(**kw)
                except Exception as e:
                    logger.warning(f"初始化Claude客户端失败: {e}")

            openai_key = self.config_manager.get_api_key("openai")
            if openai_key:
                try:
                    import openai
                    kw = {
                        "api_key": openai_key,
                        "timeout": cfg.request_timeout,
                        "max_retries": cfg.max_retries,
                    }
                    if cfg.openai_base_url:
                        kw["base_url"] = cfg.openai_base_url
                    self.openai_client = openai.AsyncOpenAI(**kw)
                except Exception as e:
                    logger.warning(f"初始化OpenAI客户端失败: {e}")

            deepseek_key = self.config_manager.get_api_key("deepseek")
            if deepseek_key:
                self._init_deepseek(deepseek_key)
            self._clients_pending = False

    def _init_deepseek(self, api_key: str):
        """DeepSeek 走 OpenAI 兼容端点。

        为什么不试 `import deepseek`：PyPI 上的 `deepseek` 包全站只有 1.0.0 一个版本，
        不是深度求索官方 SDK（官方只提供 OpenAI / Anthropic 两种兼容端点）。
        旧代码先 try 它、失败才回落到 OpenAI 兼容 —— 一旦有人手装了那个包，
        就会静默切换到一条没人验证过的实现路径上。所以干脆只留一条路。
        """
        cfg = self.config_manager.config
        kw = {
            "api_key": api_key,
            "base_url": cfg.deepseek_base_url or "https://api.deepseek.com",
            "timeout": cfg.request_timeout,
            "max_retries": cfg.max_retries,
        }
        try:
            import openai
            self.deepseek_client = openai.AsyncOpenAI(**kw)
            logger.info("使用OpenAI兼容方式连接DeepSeek")
        except Exception as e:
            logger.warning(f"初始化DeepSeek客户端失败: {e}")

    async def initialize_async(self, provider=None):
        if not getattr(self, "_clients_pending", False):
            return
        if provider == APIProvider.LOCAL or (
                provider is None and self.config_manager.config.default_provider == "local"):
            return
        await asyncio.to_thread(self._ensure_clients)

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
        if provider == APIProvider.LOCAL:
            # 显式本地模式在首次请求时准备，不能因尚未加载而静默改发云端。
            return provider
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
                          is_game_mode=False, is_call_mode=False, scene=None):
        await self.initialize_async(provider)
        if provider is None:
            provider = self._resolve_provider()

        max_tokens = persona.get_max_tokens_for_mode(
            is_game_mode=is_game_mode, is_call_mode=is_call_mode
        )
        if scene is None:
            scene = "call" if is_call_mode else ("game" if is_game_mode else "base")

        # 情绪/体力决定这一轮说多少。只在 base 场景生效 —— 通话和游戏要的是
        # 反应速度，把首字延迟加到实时语音里就是故障。
        profile = profile_for(persona, max_tokens)
        if scene == "base":
            max_tokens = profile.max_tokens
            if profile.first_token_delay > 0:
                await asyncio.sleep(profile.first_token_delay)

        try:
            async for sentence in self._stream_sentences(messages, persona, max_tokens,
                                                          provider, scene):
                yield sentence
        except Exception as e:
            raise Exception(f"API调用失败: {str(e)}") from e

    async def _stream_sentences(self, messages, persona, max_tokens, provider, scene="base"):
        buf = ""
        total_chars = 0
        async for delta in self._stream_raw(messages, persona, max_tokens, provider, scene):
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

    async def _stream_raw(self, messages, persona, max_tokens, provider, scene="base"):
        if provider == APIProvider.LOCAL:
            async for text in self._stream_local_real(messages, persona, max_tokens):
                yield text
        elif provider == APIProvider.CLAUDE and self.claude_client:
            async for text in self._stream_claude_real(
                messages, persona, max_tokens,
                thinking=resolve_thinking_mode(scene, self._thinking_config()),
                scene=scene,
            ):
                yield text
        elif provider in (APIProvider.OPENAI, APIProvider.DEEPSEEK) and (
            self.openai_client if provider == APIProvider.OPENAI else self.deepseek_client
        ):
            client = self.openai_client if provider == APIProvider.OPENAI else self.deepseek_client
            model = (self.config_manager.config.openai_model if provider == APIProvider.OPENAI
                     else self.config_manager.config.deepseek_model)
            oai_msgs = _with_system(persona, messages)

            async for text in self._stream_openai_real(
                client, model, oai_msgs, max_tokens, persona,
                thinking=resolve_thinking_mode(scene, self._thinking_config()),
                is_deepseek=(provider == APIProvider.DEEPSEEK),
                scene=scene,
            ):
                yield text
        else:
            raise ValueError(f"API提供商 {provider} 不可用于流式")

    def _thinking_config(self) -> str:
        getter = getattr(self.config_manager, "config", None)
        return getattr(getter, "thinking_mode", "auto") if getter is not None else "auto"

    def _thinking_effort(self, scene: str) -> str:
        """本次调用的思考强度。

        优先级：用户显式配置（thinking_effort != "auto"）> 场景表（P2-5）。
        场景表的意义在于同一个进程里跑着三种预算完全不同的调用：主对话 8192、
        通话 2000、压缩 200 —— 全局一个 "high" 会让短调用白烧钱。
        """
        cfg = getattr(self, "config_manager", None)
        configured = getattr(getattr(cfg, "config", None), "thinking_effort", None)
        if configured and configured != "auto":
            return configured
        return THINKING_EFFORT_BY_SCENE.get(scene, THINKING_EFFORT_BY_SCENE["base"])

    def _thinking_kwargs(self, model: str, thinking: bool, is_deepseek: bool,
                         scene: str = "base") -> dict:
        """构造「思考模式」相关请求参数。

        为什么单独抽出来：三家（Claude / OpenAI / DeepSeek）对思考的开关方式完全不同，
        而 DeepSeek 的开关**只能**走 extra_body（直接当关键字参数传是无效的），
        这条规则藏在文档里，写错不会报错、只会静默地一直开思考。
        """
        if is_deepseek:
            # DeepSeek 兼容 OpenAI 格式：thinking 必须走 extra_body
            kwargs = {"extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}}}
            if thinking:
                # DeepSeek 的 reasoning_effort 只认 low/high/max；
                # xhigh 之类是 Claude 的档位，这里按表取，不会越界。
                kwargs["reasoning_effort"] = self._thinking_effort(scene)
            return kwargs

        if _is_reasoning_model(model):
            # gpt-5 / o 系列：思考是内建的，用 reasoning_effort 调档，不能关
            return {"reasoning_effort": self._thinking_effort(scene) if thinking else "low"}
        return {}

    async def _stream_openai_real(self, client, model, oai_msgs, max_tokens, persona,
                                  thinking=None, is_deepseek=False, scene="base"):
        """真正的流式：优先用 SDK 的原生异步流，必要时回落线程桥

        thinking:
            None  = 老行为（按模型自动判断：推理模型跳过采样参数）
            True  = 开思考 —— **不下发** temperature/presence_penalty/frequency_penalty，
                    因为思考模式下它们不报错也不生效，下发只会制造"以为在调"的假象
            False = 关思考 —— 采样参数照常下发

        为什么还留着线程桥：`AsyncOpenAI` 才有 `async for`；测试替身与同步
        `OpenAI` 都没有，而它们大量出现在既有用例里。生产路径（`_init_deepseek`
        / `_initialize_clients` 造的都是 AsyncOpenAI）走的是上面那条分支。
        """
        # 采样参数：思考模式 / 推理模型下会被忽略甚至报错，一律不下发
        sampling_off = (thinking is True) or (thinking is None and _is_reasoning_model(model))
        extra = (self._thinking_kwargs(model, bool(thinking), is_deepseek, scene)
                 if thinking is not None else {})

        kwargs = dict(model=model, max_tokens=max_tokens,
                      messages=oai_msgs, stream=True, timeout=30.0)
        if not sampling_off:
            kwargs["temperature"] = persona.temperature
            kwargs["presence_penalty"] = getattr(persona, 'presence_penalty', 0.4)
            kwargs["frequency_penalty"] = getattr(persona, 'frequency_penalty', 0.3)
        kwargs.update(extra)

        if _is_async_openai(client):
            # 原生异步：没有线程、没有队列、没有 call_soon_threadsafe
            stream = await client.chat.completions.create(**kwargs)
            try:
                async for chunk in stream:
                    if chunk.choices:
                        c = getattr(chunk.choices[0].delta, "content", None)
                        if c:
                            yield c
            except Exception as e:
                logger.error(f"[API] Stream error: {e}")
                raise
            finally:
                await stream.close()
            return

        # ── 兜底：同步客户端 / 测试替身 ──
        import threading
        loop = asyncio.get_running_loop()
        q = asyncio.Queue()

        def _put(item):
            # asyncio.Queue 非线程安全，须经事件循环线程投递
            loop.call_soon_threadsafe(q.put_nowait, item)

        def _producer():
            try:
                stream = client.chat.completions.create(**kwargs)
                for chunk in stream:
                    if chunk.choices:
                        delta = chunk.choices[0].delta
                        c = getattr(delta, "content", None)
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
        from ..services.local_model_runtime import ensure_local_model
        q = await ensure_local_model(self.config_manager)
        async for sentence in q.chat_stream(
            messages=[{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
            system_prompt="\n\n".join(_system_context(
                persona.get_system_prompt(is_local=True), messages)),
            max_tokens=max_tokens,
            temperature=persona.temperature,
        ):
            yield sentence

    def _claude_kwargs(self, thinking: bool, scene: str = "base") -> dict:
        """构造 Claude 请求的思考参数。

        ⚠️ **anthropic 1.x 彻底移除了 `temperature`**：`messages.create` / `messages.stream`
        的签名里已经没有这个参数（旧代码传它直接 TypeError）。这不是弃用警告，是硬删除。
        所以 Claude 分支**不再下发任何采样参数** —— 人设温度在 Claude 侧没有对应旋钮了，
        风格只能靠 system prompt 承载。

        思考强度不走 `thinking.budget_tokens`（那要求 >=1024 且 <max_tokens，
        我们的短档位会撞穿），改走 `output_config.effort`（P2-5）。
        """
        if not thinking:
            return {"thinking": {"type": "disabled"}}

        # adaptive 比 enabled+budget_tokens 稳：后者要求 budget >= 1024 且 < max_tokens，
        # 而我们的 max_tokens 在通话/游戏档只有 1000-2000，边界很容易撞穿。
        kw = {"thinking": {"type": "adaptive"}}
        effort = self._thinking_effort(scene)
        if effort not in _CLAUDE_EFFORTS:
            # 场景表里写的是通用档位（如 max），Claude 五档里有就近的就不传非法值
            effort = "high"
        kw["output_config"] = {"effort": effort}
        return kw

    def _claude_system(self, persona, messages=()):
        """把 system 包成带 cache_control 的块（P2-3 prompt cache）。

        人设 system prompt 每轮**逐字节相同**，正是缓存最划算的对象：命中后
        这部分输入按 0.1× 计费，且首 token 延迟也会降。anthropic 1.x 的
        `system` 接受 `Union[str, Iterable[TextBlockParam]]`，块里可挂
        `cache_control={"type": "ephemeral"}`。

        DeepSeek 侧不这么做：它的上下文缓存是**服务端自动**的（无需 cache_control，
        也没有这个字段），传了反而可能被拒。
        """
        text = getattr(persona, "system_prompt", "") or ""
        blocks = [{
            "type": "text",
            "text": text,
            "cache_control": {"type": "ephemeral"},
        }] if text else []
        # 变化的摘要放在缓存人设之后，保留上下文且不改变缓存前缀。
        blocks.extend({"type": "text", "text": part}
                      for part in _system_context("", messages) if part != text)
        return blocks or ""

    async def _stream_claude_real(self, messages, persona, max_tokens, thinking=None,
                                  scene="base"):
        """真正的流式：优先用 anthropic 原生异步流，必要时回落线程桥"""
        claude_msgs = [m for m in messages if m["role"] != "system"]
        if thinking is None:
            thinking = resolve_thinking_mode("base", self._thinking_config())
        extra = self._claude_kwargs(bool(thinking), scene)
        kw = dict(
            model=self.config_manager.config.claude_model,
            max_tokens=max_tokens,
            system=self._claude_system(persona, messages), messages=claude_msgs,
            **extra,
        )

        if _is_async_anthropic(self.claude_client):
            # 原生异步：AsyncMessageStreamManager 也是 async with
            try:
                async with self.claude_client.messages.stream(**kw) as stream:
                    async for text in stream.text_stream:
                        yield text
            except Exception as e:
                logger.error(f"[API] Claude stream error: {e}")
                raise
            return

        # ── 兜底：同步客户端 / 测试替身 ──
        import threading
        loop = asyncio.get_running_loop()
        q = asyncio.Queue()

        def _put(item):
            loop.call_soon_threadsafe(q.put_nowait, item)

        def _producer():
            try:
                with self.claude_client.messages.stream(**kw) as stream:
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

    async def chat(self, messages, persona, provider=None, is_game_mode=False, scene=None) -> str:
        async with self._semaphore:
            return await self._chat_inner(messages, persona, provider, is_game_mode, scene)

    async def _chat_inner(self, messages, persona, provider, is_game_mode, scene=None) -> str:
        await self.initialize_async(provider)
        if provider is None:
            provider = self._resolve_provider()
        if scene is None:
            scene = "game" if is_game_mode else "base"

        max_tokens = persona.get_max_tokens_for_mode(is_game_mode)
        if scene == "base":
            # 与 chat_stream 同一套口径：状态决定说多少。非流式没有"首字延迟"
            # 这回事（一次返回完），所以这里只取 max_tokens。
            max_tokens = profile_for(persona, max_tokens).max_tokens
        max_retries = self.config_manager.config.max_retries
        timeout = self.config_manager.config.request_timeout or 30
        thinking = resolve_thinking_mode(scene, self._thinking_config())

        last_error = None
        for attempt in range(max_retries):
            try:
                if provider == APIProvider.LOCAL:
                    coro = self._chat_with_local(messages, persona, max_tokens)
                elif provider == APIProvider.CLAUDE and self.claude_client:
                    coro = self._chat_with_claude(messages, persona, max_tokens, thinking, scene)
                elif provider == APIProvider.OPENAI and self.openai_client:
                    coro = self._chat_with_openai(messages, persona, max_tokens, thinking, scene)
                elif provider == APIProvider.DEEPSEEK and self.deepseek_client:
                    coro = self._chat_with_deepseek(messages, persona, max_tokens, thinking, scene)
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

    # ================================================================
    # 工具调用（2026-10-27）
    # ================================================================

    def tool_calling_supported(self, provider=None) -> bool:
        """当前 provider 是否支持 `chat_tools`。后台任务用它做预检。"""
        if provider is None:
            if getattr(self, "_clients_pending", False):
                return self.config_manager.config.default_provider in ("deepseek", "openai")
            try:
                provider = self._resolve_provider()
            except Exception:
                return False
        return provider in (APIProvider.DEEPSEEK, APIProvider.OPENAI)

    async def chat_tools(self, messages, persona, tools,
                         *, provider=None, scene: str = "extract",
                         max_tokens: int = None, tool_choice: str = "auto") -> "ToolReply":
        """一次带工具表的对话调用，返回正文 + 她请求调用的工具。

        **为什么不复用 `chat()`**：`chat()` 的契约是"返回一段字符串"，全仓几十
        处调用都建立在这个假设上。工具模式要拿 `message.tool_calls`、要保留
        assistant 回合的原始形状好回灌，返回类型根本不同 —— 塞进 `chat()` 会让
        所有老调用点都要判类型。所以新开一个方法，老路径一个字不动。

        工具表用 OpenAI 的 function calling 形状（`src.tools.ToolSpec.to_openai`
        产出的就是），DeepSeek / OpenAI / Ollama 都吃这一套。
        """
        await self.initialize_async(provider)
        if provider is None:
            provider = self._resolve_provider()

        if provider not in (APIProvider.DEEPSEEK, APIProvider.OPENAI):
            # Claude 的 tool_use 是另一套 content block 形状；LOCAL 走的是 llama.cpp /
            # 本地推理，没有稳定的 function calling 通道。这一版先明确说"这家不支持"
            # —— 半做成的功能只在某些 provider 上灵，是最难查的一类 bug。
            return ToolReply(text="", tool_calls=[],
                             unsupported=f"{provider.value} 暂不支持工具调用")

        client = {APIProvider.DEEPSEEK: self.deepseek_client,
                  APIProvider.OPENAI: self.openai_client}.get(provider)
        if client is None:
            return ToolReply(text="", tool_calls=[],
                             unsupported=f"{provider.value} 客户端没初始化")

        model = self._model_for(provider)
        thinking = resolve_thinking_mode(scene, self._thinking_config())
        max_retries = self.config_manager.config.max_retries
        timeout = self.config_manager.config.request_timeout or 60

        kwargs: dict = {
            "model": model,
            "messages": _with_system(persona, messages),
            "tools": tools,
            "tool_choice": tool_choice,
            "max_tokens": max_tokens or persona.get_max_tokens_for_mode(False),
        }
        if not thinking:
            kwargs["temperature"] = getattr(persona, "temperature", 0.7)
            kwargs["presence_penalty"] = getattr(persona, "presence_penalty", 0.4)
            kwargs["frequency_penalty"] = getattr(persona, "frequency_penalty", 0.3)
        kwargs.update(self._thinking_kwargs(model, bool(thinking),
                                            provider == APIProvider.DEEPSEEK, scene))

        last_error = None
        # 2026-10-29：QQ 侧「发了消息不回复、日志里一片空白」排查过一轮 ——
        # py-spy 显示事件循环空闲、没有任何协程在等 socket，说明请求早就
        # 结束/失败了，只是**没有一行日志**能看出来它跑过。工具回路是
        # 唯一一条"失败可能返回空正文却不抛异常"的路径，所以这里把
        # 请求/返回/超时三处都打出来（INFO 级，量很小：每轮对话一条）。
        logger.info("chat_tools 请求 model=%s tools=%d msgs=%d max_tokens=%s timeout=%ss scene=%s",
                    model, len(tools or []), len(kwargs["messages"]),
                    kwargs.get("max_tokens"), timeout, scene)
        _t0 = time.monotonic()
        for attempt in range(max_retries):
            try:
                if _is_async_openai(client):
                    resp = await asyncio.wait_for(
                        client.chat.completions.create(**kwargs), timeout=timeout)
                else:
                    loop = asyncio.get_running_loop()
                    resp = await asyncio.wait_for(
                        loop.run_in_executor(
                            None, lambda: client.chat.completions.create(**kwargs)),
                        timeout=timeout)
                reply = self._parse_tool_reply(resp)
                logger.info("chat_tools 返回 %.1fs 正文=%d字 tool_calls=%d",
                            time.monotonic() - _t0, len(reply.text or ""),
                            len(reply.tool_calls or []))
                return reply
            except asyncio.TimeoutError:
                last_error = Exception(f"API 请求超时（{timeout}秒）")
                logger.warning("chat_tools 超时（%ss，第 %d/%d 次）",
                               timeout, attempt + 1, max_retries)
                if attempt < max_retries - 1:
                    await asyncio.sleep(2 ** attempt + 0.5)
            except Exception as exc:      # noqa: BLE001 - 重试判定在下面
                last_error = exc
                logger.warning("chat_tools 异常（第 %d/%d 次）: %r",
                               attempt + 1, max_retries, exc)
                if not self._is_retryable(exc) or attempt >= max_retries - 1:
                    raise Exception(f"工具调用失败: {exc}") from exc
                await asyncio.sleep((2 ** attempt) + random.uniform(0, 1))

        raise Exception(f"工具调用失败: {last_error}")

    def _model_for(self, provider: "APIProvider") -> str:
        cfg = self.config_manager.config
        return {APIProvider.DEEPSEEK: cfg.deepseek_model,
                APIProvider.OPENAI: cfg.openai_model,
                APIProvider.CLAUDE: cfg.claude_model}.get(provider, "")

    @staticmethod
    def _parse_tool_reply(resp) -> "ToolReply":
        """把 SDK 返回的 message 摊平成正文 + 工具请求。

        `arguments` 是模型给的 JSON 字符串，**可能不是合法 JSON**（少引号、多逗号、
        直接截断）。这里不抛异常 —— 抛了会让整个回复失败，而她其实只是想把一个
        参数写歪了。解析失败就留空 dict + 把原文塞进 `error`，让工具层拒一次、
        模型下一轮自己改。
        """
        import json
        msg = resp.choices[0].message
        text = getattr(msg, "content", "") or ""
        calls: List[ToolCallReq] = []
        for raw in (getattr(msg, "tool_calls", None) or []):
            fn = getattr(raw, "function", None)
            name = getattr(fn, "name", "") or ""
            args_text = getattr(fn, "arguments", "") or "{}"
            args, error = {}, ""
            if isinstance(args_text, dict):
                args = args_text
            else:
                try:
                    parsed = json.loads(args_text)
                    args = parsed if isinstance(parsed, dict) else {}
                    if not isinstance(parsed, dict):
                        error = f"arguments 不是对象：{args_text[:80]}"
                except Exception as exc:
                    error = f"arguments 解析失败（{exc}）：{str(args_text)[:80]}"
            calls.append(ToolCallReq(id=str(getattr(raw, "id", "") or ""),
                                     name=name, arguments=args,
                                     error=error, raw_arguments=str(args_text)))
        return ToolReply(text=text, tool_calls=calls)

    async def _chat_with_claude(self, messages, persona, max_tokens, thinking=None,
                                scene="base") -> str:
        claude_msgs = [{"role": m["role"], "content": m["content"]}
                       for m in messages if m["role"] != "system"]
        if thinking is None:
            thinking = resolve_thinking_mode("base", self._thinking_config())
        extra = self._claude_kwargs(bool(thinking), scene)
        # anthropic 1.x 已删除 temperature（硬删除，不是弃用）
        kw = dict(
            model=self.config_manager.config.claude_model,
            max_tokens=max_tokens,
            system=self._claude_system(persona, messages), messages=claude_msgs,
            **extra,
        )

        if _is_async_anthropic(self.claude_client):
            resp = await self.claude_client.messages.create(**kw)
            return resp.content[0].text

        def _sync():
            resp = self.claude_client.messages.create(**kw)
            return resp.content[0].text

        return await asyncio.get_running_loop().run_in_executor(None, _sync)

    async def _chat_with_openai(self, messages, persona, max_tokens, thinking=None,
                                scene="base") -> str:
        model = self.config_manager.config.openai_model
        oai_msgs = _with_system(persona, messages)
        sampling_off = (thinking is True) or (thinking is None and _is_reasoning_model(model))
        extra = (self._thinking_kwargs(model, bool(thinking), False, scene)
                 if thinking is not None else {})

        kwargs = dict(model=model, max_tokens=max_tokens, messages=oai_msgs)
        if not sampling_off:
            kwargs["temperature"] = persona.temperature
            kwargs["presence_penalty"] = getattr(persona, 'presence_penalty', 0.4)
            kwargs["frequency_penalty"] = getattr(persona, 'frequency_penalty', 0.3)
        kwargs.update(extra)

        if _is_async_openai(self.openai_client):
            resp = await self.openai_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content

        def _sync():
            resp = self.openai_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content

        return await asyncio.get_running_loop().run_in_executor(None, _sync)


    async def _chat_with_local(self, messages, persona, max_tokens) -> str:
        """本地模型非流式推理"""
        from ..services.local_model_runtime import ensure_local_model
        q = await ensure_local_model(self.config_manager)
        return await q.chat(
            messages=[{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"],
            system_prompt="\n\n".join(_system_context(
                persona.get_system_prompt(is_local=True), messages)),
            max_tokens=max_tokens,
            temperature=persona.temperature,
        )

    async def _chat_with_deepseek(self, messages, persona, max_tokens, thinking=None,
                                  scene="base") -> str:
        model = self.config_manager.config.deepseek_model
        dk_msgs = _with_system(persona, messages)

        if thinking is None:
            thinking = resolve_thinking_mode("base", self._thinking_config())
        # 思考模式下这三项不报错也不生效，下发只会让人以为在调
        sampling_off = bool(thinking)
        extra = self._thinking_kwargs(model, bool(thinking), True, scene)

        kwargs = dict(model=model, max_tokens=max_tokens, messages=dk_msgs)
        if not sampling_off:
            kwargs["temperature"] = persona.temperature
            kwargs["presence_penalty"] = getattr(persona, 'presence_penalty', 0.4)
            kwargs["frequency_penalty"] = getattr(persona, 'frequency_penalty', 0.3)
        kwargs.update(extra)

        if _is_async_openai(self.deepseek_client):
            resp = await self.deepseek_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content

        def _sync():
            resp = self.deepseek_client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content

        return await asyncio.get_running_loop().run_in_executor(None, _sync)

    # ================================================================
    # 工具方法
    # ================================================================

    async def chat_compact(self, messages: list, persona, provider=None) -> str:
        """紧凑API调用 — 用于非用户面生成（内心独白、自我反思等）

        使用更低的token上限(200)，不加入游戏模式上下文。
        失败时返回空字符串（优雅降级）。

        **必须关思考**：实测 200 token 预算下，思考模式的 reasoning 独占 274 字符、
        正文只剩 21 字符 —— 等于这次调用完全白跑。所以 scene="compact" 在
        THINKING_POLICY 里固定为 disabled。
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
                is_game_mode=False,
                scene="compact",
            )
        except Exception:
            return ""

    async def test_connection(self, provider: APIProvider) -> bool:
        """连通性自检。

        ⚠️ 这里的 5 token 上限不是随手写的，而是**曾经能过、现在过不了**：
        思考模式默认开启时，5 token 全被 reasoning 吃掉，`finish_reason=length`
        且 content 为空 —— 旧实现判"不抛异常"就返回 True，等于这个自检永远绿灯。
        所以：给足 64 token + 显式关思考 + 要求返回非空文本。
        """
        try:
            test_persona = Persona(
                name="test", description="test",
                system_prompt="Reply with just 'OK'.", temperature=0.0, max_tokens=64,
            )
            text = await self.chat(
                [{"role": "user", "content": "Hi"}], test_persona, provider, scene="test"
            )
            ok = bool((text or "").strip())
            if not ok:
                logger.warning(f"[API] 连通性自检拿到空回复 (provider={provider.value})")
            return ok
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
            if claude_key:
                import anthropic
                kw = {"api_key": claude_key}
                if self.config_manager.config.claude_base_url:
                    kw["base_url"] = self.config_manager.config.claude_base_url
                self.claude_client = anthropic.AsyncAnthropic(**kw)
            else:
                self.claude_client = None

        if openai_key is not None:
            self.config_manager.set_api_key("openai", openai_key)
            if openai_key:
                import openai
                kw = {"api_key": openai_key}
                if self.config_manager.config.openai_base_url:
                    kw["base_url"] = self.config_manager.config.openai_base_url
                self.openai_client = openai.AsyncOpenAI(**kw)
            else:
                self.openai_client = None


        if deepseek_key is not None:
            self.config_manager.set_api_key("deepseek", deepseek_key)
            if deepseek_key:
                self._init_deepseek(deepseek_key)
            else:
                self.deepseek_client = None

        self.config_manager.save_config()
