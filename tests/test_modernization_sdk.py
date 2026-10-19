"""SDK 大版本门禁 — anthropic 1.x / openai 3.x

这一批的坑和 P0 不同：P0 是「传了不生效」，这一批是「传了直接 TypeError」。

`anthropic` 0.x → 1.x 是一次**硬删除**：`messages.create` / `messages.stream`
的签名里再也没有 `temperature`（实测 1.15.0 的 create 只有 24 个参数，
且 `'temperature' in signature.parameters` 为 False）。项目旧代码每一处
Claude 调用都传了它，升级即全线 TypeError。

所以门禁断言的是**实际下发的 kwargs 里没有 temperature**，
而不是"某段源码里没有 temperature 这个词"——后者被注释/日志轻易绕过。
"""

import asyncio
import inspect

import pytest

from src.core import api_client


# ── 真实 SDK 的事实：先钉住"上游确实删了" ─────────────────────────────

def test_installed_anthropic_has_no_temperature_param():
    """把上游事实钉成门禁。

    如果将来 anthropic 又把 temperature 加回来，这条会红 ——
    那正是我们需要的信号：不能再靠"删掉 temperature"来兼容，得重新评估。
    """
    from anthropic.resources.messages.messages import Messages

    sig = inspect.signature(Messages.create)
    assert "temperature" not in sig.parameters, (
        "anthropic 又把 temperature 加回来了？请重新评估 _claude_kwargs 的注释与实现"
    )


def test_installed_sdk_majors():
    """锁大版本号：跨大版本时本文件所有假设都要重新核对一遍。"""
    import anthropic
    import openai

    assert anthropic.__version__.split(".")[0] == "1"
    assert openai.__version__.split(".")[0] == "3"


# ── Claude 分支：不许下发 temperature ────────────────────────────────

class _FakeStream:
    def __init__(self, texts):
        self._texts = list(texts)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    @property
    def text_stream(self):
        return iter(self._texts)


class _RecordingMessages:
    def __init__(self, texts=(), reply="好的"):
        self._texts = texts
        self._reply = reply
        self.create_calls = []
        self.stream_calls = []

    def stream(self, **kwargs):
        self.stream_calls.append(kwargs)
        return _FakeStream(self._texts)

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        from types import SimpleNamespace
        return SimpleNamespace(content=[SimpleNamespace(text=self._reply)])


def _mk_claude(texts=(), reply="好的"):
    from types import SimpleNamespace
    msgs = _RecordingMessages(texts, reply)
    ac = api_client.APIClient.__new__(api_client.APIClient)
    ac.claude_client = SimpleNamespace(messages=msgs)
    ac.config_manager = SimpleNamespace(
        config=SimpleNamespace(claude_model="claude-sonnet-5-5", thinking_mode="auto")
    )
    return ac, msgs


def _persona():
    from types import SimpleNamespace
    return SimpleNamespace(system_prompt="你是普瑞赛斯", temperature=0.9,
                           presence_penalty=0.4, frequency_penalty=0.3)


def _drain_stream(ac):
    async def run():
        out = []
        async for t in ac._stream_claude_real(
            [{"role": "user", "content": "hi"}], _persona(), 100, thinking=False
        ):
            out.append(t)
        return out

    return asyncio.run(run())


def test_claude_stream_does_not_send_temperature():
    """anthropic 1.x 传 temperature 直接 TypeError —— 这是升级后最容易炸的一处"""
    ac, msgs = _mk_claude(texts=["你", "好"])
    out = _drain_stream(ac)

    assert "".join(out) == "你好"
    assert msgs.stream_calls, "根本没发请求"
    kwargs = msgs.stream_calls[0]
    for banned in ("temperature", "top_p", "top_k"):
        assert banned not in kwargs, f"Claude 分支下发了 {banned}，anthropic 1.x 会 TypeError"


def test_claude_create_does_not_send_temperature():
    ac, msgs = _mk_claude(reply="晚安")
    text = asyncio.run(ac._chat_with_claude(
        [{"role": "user", "content": "hi"}], _persona(), 100, thinking=False
    ))

    assert text == "晚安"
    kwargs = msgs.create_calls[0]
    for banned in ("temperature", "top_p", "top_k"):
        assert banned not in kwargs, f"Claude 分支下发了 {banned}，anthropic 1.x 会 TypeError"


def test_claude_thinking_uses_adaptive_not_budget():
    """thinking 必须用 adaptive

    `enabled` + `budget_tokens` 要求 1024 <= budget < max_tokens，
    而通话/游戏档的 max_tokens 只有 1000-2000，边界一撞就 400。
    adaptive 没有这个约束，且上游已在告警说 enabled 是旧写法。
    """
    ac, msgs = _mk_claude(reply="嗯")
    asyncio.run(ac._chat_with_claude(
        [{"role": "user", "content": "hi"}], _persona(), 2000, thinking=True
    ))

    thinking = msgs.create_calls[0]["thinking"]
    assert thinking["type"] == "adaptive"
    assert "budget_tokens" not in thinking


def test_claude_thinking_off_is_explicit():
    """关思考要显式 disabled —— 不传的话服务端默认按模型自带的行为走，不可控"""
    ac, msgs = _mk_claude(reply="嗯")
    asyncio.run(ac._chat_with_claude(
        [{"role": "user", "content": "hi"}], _persona(), 1000, thinking=False
    ))

    assert msgs.create_calls[0]["thinking"] == {"type": "disabled"}


# ── DeepSeek 分支：不许再试非官方 `deepseek` 包 ──────────────────────

def test_deepseek_init_never_imports_pypi_deepseek_package():
    """PyPI 的 `deepseek` 只有 1.0.0 一个版本，不是官方 SDK。

    旧代码先 try import 它、失败才回落 OpenAI 兼容 —— 谁手装了这个包，
    主链路就会静默切到一条没人验证过的实现上。

    只查 AST 的 import 节点，不查源码文本：docstring 里写着「为什么不 import deepseek」
    这句话本身会被字符串匹配误判成"存在 import"。
    """
    import ast
    import src.core.api_client as mod

    tree = ast.parse(inspect.getsource(mod))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    assert "deepseek" not in imported, "又去 import 非官方 deepseek 包了"


def test_deepseek_init_builds_openai_compatible_client():
    ac = api_client.APIClient.__new__(api_client.APIClient)
    ac.config_manager = type("M", (), {
        "config": type("C", (), {
            "deepseek_base_url": "https://api.deepseek.com",
            "request_timeout": 30,
            "max_retries": 2,
        })()
    })()

    ac._init_deepseek("sk-fake")
    assert ac.deepseek_client is not None
    # 必须是**异步**客户端：A3 把线程桥换成了 SDK 原生 async。
    # 退回同步 OpenAI 不会报错，但流式与非流式会悄悄走回线程池兜底分支。
    assert type(ac.deepseek_client).__name__ == "AsyncOpenAI"
    assert str(ac.deepseek_client.base_url).startswith("https://api.deepseek.com")


# ── 依赖声明：不许再要求装没人 import 的包 ───────────────────────────

def test_requirements_do_not_declare_dead_packages():
    """requirements 里声明的包必须是真被 import 的。

    - `deepseek`：非官方包，代码已改为只走 OpenAI 兼容端点；
    - `duckduckgo-search`：已改名 ddgs，且项目实际用 `search_service.py` 抓 Bing。

    留着它们会让全新安装装一堆死依赖，还会诱导后来者去 import。
    """
    from pathlib import Path

    req = Path(__file__).resolve().parent.parent / "requirements.txt"
    text = req.read_text(encoding="utf-8")
    active = [ln.strip() for ln in text.splitlines()
              if ln.strip() and not ln.strip().startswith("#")]

    assert not any(ln.startswith("deepseek") for ln in active), \
        "requirements.txt 仍在要求安装非官方 deepseek 包"
    assert not any(ln.startswith("duckduckgo") for ln in active), \
        "requirements.txt 仍在要求安装 duckduckgo-search"


def test_requirements_pin_new_sdk_majors():
    from pathlib import Path

    req = Path(__file__).resolve().parent.parent / "requirements.txt"
    text = req.read_text(encoding="utf-8")
    assert "anthropic>=1.15.0" in text
    assert "openai>=3.35.0" in text


# ── P2-3: prompt cache 必须真的挂上去 ────────────────────────────────

def test_claude_system_is_a_cached_block():
    """人设 system prompt 每轮逐字节相同，是缓存最划算的对象。

    anthropic 1.x 的 `system` 接受 `Union[str, Iterable[TextBlockParam]]`，
    块里挂 `cache_control={"type": "ephemeral"}` 才建缓存断点。只传裸字符串
    不会报错、但也不会命中缓存 —— 属于"以为在用其实没用"的静默失败，
    所以这里断的是实际下发的形状，不是源码里有没有 cache_control 字样。
    """
    ac, msgs = _mk_claude(reply="嗯")
    asyncio.run(ac._chat_with_claude(
        [{"role": "user", "content": "hi"}], _persona(), 1000, thinking=False
    ))

    system = msgs.create_calls[0]["system"]
    assert isinstance(system, list), "system 还是裸字符串，缓存断点没建"
    assert len(system) == 1
    block = system[0]
    assert block["type"] == "text"
    assert block["text"] == _persona().system_prompt
    assert block["cache_control"] == {"type": "ephemeral"}


def test_claude_stream_system_is_a_cached_block_too():
    """流式与非流式是两条独立代码路径，缓存断点两边都要有。"""
    ac, msgs = _mk_claude(texts=["你", "好"])
    _drain_stream(ac)

    system = msgs.stream_calls[0]["system"]
    assert isinstance(system, list)
    assert system[0]["cache_control"] == {"type": "ephemeral"}


def test_claude_system_falls_back_to_str_when_persona_prompt_is_empty():
    """空 system 不能包成空块 —— 上游会以 400 拒掉空 text 块。"""
    ac, _ = _mk_claude(reply="嗯")
    persona = _persona()
    persona.system_prompt = ""

    assert ac._claude_system(persona) == ""
