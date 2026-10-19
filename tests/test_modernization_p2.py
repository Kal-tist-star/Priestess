"""P2 门禁 — 思考强度分级 / 模型名与端点可配

P2 与 P0/P1 的区别：P0 是"配置写错了也不报错"，P1 是"升级即 TypeError"，
P2 是**新加的能力必须真的接上线**。所以这里的断言分两类：

1. 分级表本身（纯数据，改错了没有运行时反馈）；
2. 从设置面板到 SDK 客户端的**整条链路**——UI 控件绑了哪个配置键、
   改了配置键会不会重建客户端。这类断链在 Qt 里完全不报错，
   只表现为"我改了设置但没生效，得重启"。
"""

import asyncio

import pytest

from src.core import api_client
from src.models.config import THINKING_EFFORT_BY_SCENE, THINKING_POLICY


# ── P2-5: 思考强度按场景分级 ─────────────────────────────────────────

def test_effort_table_covers_every_scene_in_the_policy():
    """分档表必须覆盖策略表的每个场景

    漏一个键不会报错，`_thinking_effort` 会静默回落到 base 档 ——
    于是一个本该 low 的短调用悄悄烧 high 的钱。
    """
    missing = set(THINKING_POLICY) - set(THINKING_EFFORT_BY_SCENE)
    assert not missing, f"这些场景没有强度分档: {sorted(missing)}"


def test_effort_values_are_legal_for_both_providers():
    """档位必须是两家都认的并集内的值

    Claude 认 low/medium/high/xhigh/max；DeepSeek 只认 low/high/max。
    取交集最安全（low/high/max），写别的会在其中一家被静默映射或拒掉。
    """
    common = {"low", "high", "max"}
    bad = {s: e for s, e in THINKING_EFFORT_BY_SCENE.items() if e not in common}
    assert not bad, f"这些档位不是两家共有的: {bad}"


def test_main_dialog_effort_is_at_least_as_high_as_gaming():
    """主对话的思考强度不该低于游戏/通话档

    反过来（短调用 high、主对话 low）说明表填错了 —— 这类错没有运行时症状，
    只会让用户觉得"聊得越深越笨"。
    """
    order = {"low": 0, "medium": 1, "high": 2, "xhigh": 3, "max": 4}
    base = order[THINKING_EFFORT_BY_SCENE["base"]]
    for scene in ("game", "call", "compact"):
        assert order[THINKING_EFFORT_BY_SCENE[scene]] <= base


def _mk_with_effort(configured):
    ac = api_client.APIClient.__new__(api_client.APIClient)
    cfg = type("C", (), {})()
    cfg.thinking_effort = configured
    ac.config_manager = type("M", (), {"config": cfg})()
    return ac


def test_configured_effort_overrides_the_scene_table():
    """用户显式配置优先于场景表

    场景表是"没意见时的默认"，用户填了就按用户的来 —— 否则设置项是摆设。
    """
    ac = _mk_with_effort("low")
    assert ac._thinking_effort("deep") == "low"


def test_auto_effort_falls_back_to_the_scene_table():
    ac = _mk_with_effort("auto")
    assert ac._thinking_effort("deep") == THINKING_EFFORT_BY_SCENE["deep"]
    assert ac._thinking_effort("game") == THINKING_EFFORT_BY_SCENE["game"]


def test_effort_is_read_defensively_on_a_stub_client():
    """测试用 `__new__` 造桩时没有 config_manager，不能因此抛异常

    本仓大量用例走这条路（见 tests/test_modernization_p0.py 的 _mk_client）。
    """
    ac = api_client.APIClient.__new__(api_client.APIClient)
    assert ac._thinking_effort("base") == THINKING_EFFORT_BY_SCENE["base"]


def test_deepseek_receives_the_scene_effort_not_a_global_one():
    """端到端：deep 场景下的 DeepSeek 请求要带 deep 档的 effort

    只断言表里写了没有用 —— 必须断言**发出去的 kwargs**。
    """
    ac = _mk_with_effort("auto")

    class _Comp:
        def __init__(self):
            self.calls = []

        def create(self, **kw):
            self.calls.append(kw)
            from types import SimpleNamespace
            chunk = SimpleNamespace(choices=[SimpleNamespace(
                delta=SimpleNamespace(content="x"))])
            return iter([chunk])

    comp = _Comp()
    client = type("Cli", (), {"chat": type("Chat", (), {
        "completions": comp})()})()

    async def run():
        out = []
        async for t in ac._stream_openai_real(
            client, "deepseek-v4-pro",
            [{"role": "user", "content": "hi"}], 256,
            type("P", (), {"temperature": 0.9, "presence_penalty": 0.4,
                           "frequency_penalty": 0.3})(),
            thinking=True, is_deepseek=True, scene="deep",
        ):
            out.append(t)
        return out

    asyncio.run(run())
    assert comp.calls[0]["reasoning_effort"] == THINKING_EFFORT_BY_SCENE["deep"]


# ── P2-1 / P2-2: 模型名与端点从设置面板一路走到客户端 ────────────────

def test_settings_panel_binds_every_new_api_field():
    """设置面板必须为每个新配置项绑定一个保存动作

    控件画出来了但没连 `_save_setting`，用户敲完回车什么也不会发生 ——
    这是 Qt 里最典型的"看起来能用其实没接线"。
    """
    from pathlib import Path

    src = (Path(__file__).resolve().parent.parent
           / "src" / "gui" / "settings_panel.py").read_text(encoding="utf-8")
    for key in ("api.claude_model", "api.openai_model", "api.deepseek_model",
                "api.deepseek_vision_model", "api.claude_base_url",
                "api.openai_base_url", "api.deepseek_base_url",
                "api.thinking_mode", "api.thinking_effort"):
        assert f'"{key}"' in src, f"设置面板没有绑定 {key}"


def test_config_roundtrip_keeps_the_new_api_fields():
    """新字段必须进 to_dict/from_dict

    本仓已有类级门禁强制"每个字段都要往返"，这条只是把范围钉在 P2 新增项上，
    免得有人为了绕过门禁把它们标成 dataclass 之外的东西。
    """
    from src.models.config import AppConfig

    cfg = AppConfig()
    cfg.claude_model = "claude-sonnet-5-5"
    cfg.openai_base_url = "https://example.invalid/v1"
    cfg.deepseek_vision_model = "deepseek-flash"

    back = AppConfig.from_dict(cfg.to_dict())
    assert back.claude_model == "claude-sonnet-5-5"
    assert back.openai_base_url == "https://example.invalid/v1"
    assert back.deepseek_vision_model == "deepseek-flash"


def test_api_field_change_rebuilds_the_clients():
    """改了 api.* 必须重建 SDK 客户端

    三家客户端都是在 APIClient.__init__ 里按配置快照构造的。设置面板只写
    settings.json 的话，改了模型名要重启才生效 —— 用户会以为设置项坏了。
    """
    import inspect

    from src.gui import main_window

    src = inspect.getsource(main_window.MainWindow._on_config_changed)
    assert 'key_path.startswith("api.")' in src, "api.* 变更没有重建客户端的入口"
    assert "_initialize_clients" in src
