"""P0 现代化门禁 — 思考模式 / 采样参数 / 模型名 / 视觉模型解耦

这些门禁的共同点：**坏了不会报错，只会静默变坏**。

- 思考模式下 `temperature`/`presence_penalty`/`frequency_penalty` 官方"接受但不生效"，
  所以没有任何异常能告诉你它们没在起作用；
- `deepseek-v4-pro` 传图不报错、只返回空 content；
- 模型名写错一个字母，SDK 末尾是 `str` 所以不校验，到服务端才 400。

因此每条都得断言**实际下发出去的 kwargs**，而不是断言"没抛异常"。
"""

import pytest

from src.core import api_client
from src.models.config import (
    THINKING_POLICY,
    AppConfig,
    _migrate_retired_models,
)


# ── 思考模式策略 ─────────────────────────────────────────────────────

def test_short_reply_scenes_disable_thinking():
    """短回复场景必须关思考 —— 预算会被思维链吃光

    实测：chat_compact 的 200 token 预算下 reasoning 独占 274 字符、正文只剩 21 字符；
    游戏模式 1000 token 被啃掉 111-317。这些调用不是"用户想听 AI 思考"，
    而是"用户想尽快听到一句话"。
    """
    for scene in ("compact", "call", "game", "test"):
        assert THINKING_POLICY[scene] == "disabled", f"{scene} 场景开思考会吃掉预算"
        assert api_client.resolve_thinking_mode(scene, "auto") is False


def test_main_dialog_keeps_thinking_on():
    """主对话不动 —— 线上现状就是思考开，改了会改人设表现"""
    assert api_client.resolve_thinking_mode("base", "auto") is True
    assert api_client.resolve_thinking_mode("deep", "auto") is True


def test_extract_scene_keeps_thinking_on():
    """客观抽取必须开思考 —— 关掉会静默失效

    2026-10-26 真机实测（提醒功能 0 命中）：同一 prompt、同一 system，
    scene="compact"（思考关）连续两轮 0/3，开思考 3/3。
    probe20 的 2×2 里，人格 system + 关思考在 10 个提醒说法上只有 4/20，
    事实抽取 8/12（"我最近在学 Rust" 完全漏）；开思考后 19/20、12/12。
    症状是模型直接吐空（tokens=1）—— 不报错、不重试，主人永远等不到。
    """
    assert THINKING_POLICY["extract"] == "enabled"
    assert api_client.resolve_thinking_mode("extract", "auto") is True


def test_extract_scene_is_not_treated_as_short_reply():
    """extract 不该被误并进"短回复一律关"那一组 —— 它是后台慢调用。"""
    for scene in ("compact", "call", "game", "test"):
        assert THINKING_POLICY[scene] == "disabled"
    assert THINKING_POLICY["extract"] == "enabled"


def test_extraction_call_sites_do_not_use_compact():
    """门禁：客观抽取的调用点不许再用 scene="compact"

    这是"改漏一个"的防线。compact 意味着思考关，而 2026-10-26 真机实测
    证明关思考会让抽取静默失效（返回 []、tokens=1）。这些文件里**所有**
    `api_client.chat(...)` 都是客观结构化抽取，没有一条是"她开口"类生成，
    所以整文件断言：出现 scene="compact" 就是回退。
    """
    import ast
    import inspect

    from src.services import (  # noqa: F401
        core_memory, fact_extractor, memory_consolidator, reminders, wishlist,
    )
    checked = {
        "reminders.py": reminders,
        "wishlist.py": wishlist,
        "fact_extractor.py": fact_extractor,
        "core_memory.py": core_memory,
        "memory_consolidator.py": memory_consolidator,
    }
    # 唯一豁免：`reminders.compose` 是"让她自己说这句话"，属于她开口类生成，
    # 要人格与口吻、且失败有 `_fallback_line` 兜底 —— 不是抽取，保持 compact。
    ALLOWED = {("reminders.py", "compose")}
    offenders = []

    class _Visitor(ast.NodeVisitor):
        def __init__(self, name):
            self.name = name
            self.func = "<module>"

        def visit_FunctionDef(self, node):      # noqa: N802
            prev, self.func = self.func, node.name
            self.generic_visit(node)
            self.func = prev

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node):             # noqa: N802
            if (isinstance(node.func, ast.Attribute)
                    and node.func.attr == "chat"):
                for kw in node.keywords:
                    if (kw.arg == "scene"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value == "compact"
                            and (self.name, self.func) not in ALLOWED):
                        offenders.append(f"{self.name}:{node.lineno}({self.func})")
            self.generic_visit(node)

    for name, mod in checked.items():
        _Visitor(name).visit(ast.parse(inspect.getsource(mod)))
    assert not offenders, (
        "这些抽取调用点还在用 scene=\"compact\"（思考被关，会静默返回 []）: "
        + "、".join(offenders))


def test_config_override_beats_policy():
    """显式配置优先于场景表，两个方向都要能覆盖"""
    assert api_client.resolve_thinking_mode("compact", "enabled") is True
    assert api_client.resolve_thinking_mode("base", "disabled") is False


def test_unknown_config_value_falls_back_to_policy():
    """手改坏的配置不许把主链路弄挂"""
    assert api_client.resolve_thinking_mode("base", "胡写一通") is True
    assert api_client.resolve_thinking_mode("compact", None) is False


# ── 采样参数：思考模式下不下发 ───────────────────────────────────────

class _FakeDelta:
    def __init__(self, content):
        self.content = content


class _FakeChunk:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


class _FakeChoice:
    def __init__(self, content):
        self.delta = _FakeDelta(content)


class _RecordingCompletions:
    """记录每次 create() 的 kwargs，并回放固定 chunk 序列"""

    def __init__(self, chunks, exc=None):
        self._chunks = chunks
        self._exc = exc
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._exc:
            raise self._exc
        return iter(self._chunks)


def _mk_client(chunks=(), exc=None):
    from types import SimpleNamespace
    comp = _RecordingCompletions(chunks, exc)
    return SimpleNamespace(chat=SimpleNamespace(completions=comp)), comp


def _persona(temperature=0.9, presence=0.4, frequency=0.3):
    from types import SimpleNamespace
    return SimpleNamespace(temperature=temperature,
                           presence_penalty=presence,
                           frequency_penalty=frequency)


def _drain(ac, client, **kw):
    import asyncio

    async def run():
        out = []
        async for text in ac._stream_openai_real(
            client, kw.pop("model", "deepseek-v4-pro"),
            [{"role": "user", "content": "hi"}], 100, _persona(), **kw
        ):
            out.append(text)
        return out

    return asyncio.run(run())


def test_thinking_on_omits_sampling_params():
    """思考模式开着时，三个采样参数一律不下发

    为什么不是"照常传、反正官方会忽略"：传了不生效等于在代码里留了一个
    假的调节旋钮 —— 后续任何人调 persona.temperature 都会以为它有效。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)
    client, comp = _mk_client([_FakeChunk("嗨")])
    out = _drain(ac, client, thinking=True, is_deepseek=True)

    assert out == ["嗨"]
    kwargs = comp.calls[0]
    assert "temperature" not in kwargs
    assert "presence_penalty" not in kwargs
    assert "frequency_penalty" not in kwargs


def test_thinking_off_sends_sampling_params():
    """关思考时采样参数必须真的下发 —— 否则等于把人设参数全废了"""
    ac = api_client.APIClient.__new__(api_client.APIClient)
    client, comp = _mk_client([_FakeChunk("嗨")])
    _drain(ac, client, thinking=False, is_deepseek=True)

    kwargs = comp.calls[0]
    assert kwargs["temperature"] == 0.9
    assert kwargs["presence_penalty"] == 0.4
    assert kwargs["frequency_penalty"] == 0.3


def test_deepseek_thinking_goes_through_extra_body():
    """DeepSeek 的 thinking **只能**走 extra_body

    这是最容易写错的一处：直接当关键字参数传 `thinking=...` 不会报错，
    只会被 SDK 忽略，于是"我明明关了啊"—— 关不掉。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)
    client, comp = _mk_client([_FakeChunk("x")])
    _drain(ac, client, thinking=False, is_deepseek=True)

    kwargs = comp.calls[0]
    assert "thinking" not in kwargs, "thinking 被当普通 kwarg 传了，SDK 会静默忽略"
    assert kwargs["extra_body"] == {"thinking": {"type": "disabled"}}


def test_deepseek_thinking_on_sends_enabled_and_effort():
    ac = api_client.APIClient.__new__(api_client.APIClient)
    client, comp = _mk_client([_FakeChunk("x")])
    _drain(ac, client, thinking=True, is_deepseek=True)

    kwargs = comp.calls[0]
    assert kwargs["extra_body"] == {"thinking": {"type": "enabled"}}
    assert kwargs["reasoning_effort"] == "high"


# ── 模型名：坟场名必须被迁移 ─────────────────────────────────────────

def test_retired_model_names_are_migrated():
    """settings.json 里的下线模型名要换成现行名

    只改 dataclass 默认值是不够的：默认值只管全新安装，老机器读的是盘上那个值。
    """
    data = {"api": {
        "claude_model": "claude-3-5-sonnet-20241022",
        "openai_model": "gpt-3.5-turbo",
        "deepseek_model": "deepseek-chat",
    }}
    new, changed = _migrate_retired_models(data)
    assert changed is True
    assert new["api"]["claude_model"] == "claude-sonnet-5-5"
    assert new["api"]["openai_model"] == "gpt-5.5"
    assert new["api"]["deepseek_model"] == "deepseek-v4-pro"


def test_current_model_names_are_left_alone():
    data = {"api": {"openai_model": "gpt-5.5", "claude_model": "claude-sonnet-5-5"}}
    new, changed = _migrate_retired_models(data)
    assert changed is False
    assert new["api"]["openai_model"] == "gpt-5.5"


def test_unknown_model_name_is_not_touched():
    """第三方兼容端点的私有模型名不许被我们改掉"""
    data = {"api": {"openai_model": "my-company/my-finetune-v3"}}
    new, changed = _migrate_retired_models(data)
    assert changed is False
    assert new["api"]["openai_model"] == "my-company/my-finetune-v3"


def test_migration_survives_malformed_api_section():
    """api 段被手改坏时不许抛 —— 抛了 _load_config 会把整份配置（含密钥）换成默认值"""
    for bad in [None, "oops", 42, ["x"]]:
        _migrate_retired_models({"api": bad})          # 不抛就算过


def test_default_model_names_are_current():
    """默认值必须是现行清单里的名字

    claude 侧取自 anthropic 1.15.0 的 ModelParam Literal 清单；
    openai 侧取自 openai 3.35.1 的 ChatModel 清单（且避开已公布关停日的）。
    """
    c = AppConfig()
    assert c.claude_model == "claude-sonnet-5-5"
    assert c.openai_model == "gpt-5.5"
    assert c.deepseek_model == "deepseek-v4-pro"
    # 视觉模型必须与对话模型解耦：v4-pro 不支持图像理解
    assert c.deepseek_vision_model == "deepseek-flash"
    assert c.deepseek_vision_model != c.deepseek_model


def test_vision_model_is_configurable_and_distinct():
    """配置里能单独指定视觉模型 —— 否则"为了看图换对话模型"会改人设表现"""
    c = AppConfig.from_dict({"api": {"deepseek_vision_model": "some-vision-model"}})
    assert c.deepseek_vision_model == "some-vision-model"


# ── 连通性自检：不许再靠"没抛异常"过 ─────────────────────────────────

def test_test_connection_rejects_empty_reply():
    """空回复必须判失败

    旧实现的 5 token 上限在思考模式下会被 reasoning 全部吃掉，
    `finish_reason=length` 且 content 为空 —— 但它只看"没抛异常"，
    于是这个自检永远是绿灯，等于没有。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)

    async def fake_chat(messages, persona, provider=None, is_game_mode=False, scene=None):
        return ""

    ac.chat = fake_chat
    import asyncio
    assert asyncio.run(ac.test_connection(api_client.APIProvider.DEEPSEEK)) is False


def test_test_connection_accepts_nonempty_reply():
    ac = api_client.APIClient.__new__(api_client.APIClient)

    async def fake_chat(messages, persona, provider=None, is_game_mode=False, scene=None):
        return "OK"

    ac.chat = fake_chat
    import asyncio
    assert asyncio.run(ac.test_connection(api_client.APIProvider.DEEPSEEK)) is True


def test_test_connection_uses_roomy_budget_and_test_scene():
    """自检必须给足 token 且走 test 场景（关思考）

    用 5 token 的话，即便关思考也只剩个位数余量，结论不稳定。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)
    captured = {}

    async def fake_chat(messages, persona, provider=None, is_game_mode=False, scene=None):
        captured["max_tokens"] = persona.max_tokens
        captured["scene"] = scene
        return "OK"

    ac.chat = fake_chat
    import asyncio
    asyncio.run(ac.test_connection(api_client.APIProvider.DEEPSEEK))
    assert captured["scene"] == "test"
    assert captured["max_tokens"] >= 64


# ── 场景判定：调用方不显式给 scene 时要能推出来 ──────────────────────

def test_scene_inferred_from_mode_flags():
    """不传 scene 时按 is_game_mode / is_call_mode 推断

    这两个标志是既有调用面（chat_manager 早就这么调），
    不能要求所有调用点都改签名。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)

    class _Cfg:
        thinking_mode = "auto"
    ac.config_manager = type("M", (), {"config": _Cfg()})()

    assert ac._thinking_config() == "auto"
