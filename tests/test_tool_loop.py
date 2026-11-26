# -*- coding: utf-8 -*-
"""工具循环门禁（2026-10-27）

她第一次有了"先看一眼、再决定"的能力 —— 一轮对话里可以调不止一次工具。
本文件钉死循环的六条边界，每条都能被一次"看起来无害"的简化改红：

变异方式（应让对应条变红）:
  G-T1: 去掉步数上限 —— 模型在"我还想再查一下"里打转，主人一个字都看不到
  G-T2: 同名同参重复调用也照跑 —— 同一个提醒被建两遍
  G-T3: 参数坏掉时抛异常 —— 整轮回复消失，而不是让她自己改
  G-T4: 工具跑完没正文时直接交空白 —— 主人那边是一片空
  G-T5: 不支持工具的 provider 不降级 —— 聊天整个失败
  G-T6: 就地修改调用方的 messages —— 重试路径把整段工具对话又发一遍
  G-T7: 未知工具名不回可用列表 —— 模型只会把同一个错名字再喊一次
"""

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.core import tool_loop as loop
from src.tools.spec import ToolContext, ToolRegistry, ToolSpec, ToolResult

PROJECT = Path(__file__).resolve().parents[1]


def _run(coro):
    import asyncio
    return asyncio.run(coro)


def _call(name="remind_me_at", args=None, cid="c1", raw=None, error=""):
    """造一个她发起的工具调用。"""
    return SimpleNamespace(id=cid, name=name, arguments=args or {},
                           raw_arguments=raw or "{}", error=error)


def _reply(text="", calls=None, unsupported=""):
    return SimpleNamespace(text=text, tool_calls=list(calls or []),
                           unsupported=unsupported)


class _FakeApi:
    def __init__(self, replies, plain="兜底文本"):
        self.replies = list(replies)
        self.plain_answer = plain
        self.tool_calls_log = []
        self.plain_calls = []

    async def chat_tools(self, messages, persona, tools, **kw):
        self.tool_calls_log.append([dict(m) for m in messages])
        if not self.replies:
            return _reply("")
        return self.replies.pop(0)

    async def chat(self, messages, persona, **kw):
        self.plain_calls.append([dict(m) for m in messages])
        return self.plain_answer


def _registry(*names, ran=None):
    """造一个只含指定工具的表。handler 被调时往 ran 里记名字。"""
    reg = ToolRegistry()
    for name in names:
        async def handler(args, ctx, _n=name):
            if ran is not None:
                ran.append((_n, dict(args)))
            return ToolResult.done(f"{_n} 做完了")
        reg.register(ToolSpec(
            name=name,
            description="测试用的工具，说明写够了十二个字以上",
            parameters={"type": "object", "properties": {
                "what": {"type": "string", "description": "做什么事"}},
                "required": ["what"]},
            handler=handler,
            entries=("chat", "qq"),
        ))
    return reg


_CTX = ToolContext(persona_name="大肥鱼", contact_id="owner:大肥鱼")


def test_loop_returns_text_when_she_calls_nothing():
    """没有工具调用就是一次普通对话 —— 别为了走循环多花一次请求。"""
    api = _FakeApi([_reply("今天也在陪你。")])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "在吗"}], object(), _registry("remind_me_at"), _CTX))
    assert text == "今天也在陪你。"
    assert trace == []
    assert len(api.tool_calls_log) == 1


def test_loop_runs_two_rounds_see_then_act():
    """看 → 做 → 汇报。这是工具层存在的唯一理由。"""
    ran = []
    api = _FakeApi([
        _reply("", [_call(args={"what": "看看有没有"})]),
        _reply("", [_call(args={"what": "吃饭"}, cid="c2")]),
        _reply("好，六点我喊你。"),
    ])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "六点提醒我吃饭"}], object(),
        _registry("remind_me_at", ran=ran), _CTX))

    assert text == "好，六点我喊你。"
    assert ran == [("remind_me_at", {"what": "看看有没有"}),
                   ("remind_me_at", {"what": "吃饭"})]
    assert [t["ok"] for t in trace] == [True, True]
    # 第 2、3 拍都要看见上一轮的工具结果，否则模型是在盲调
    assert api.tool_calls_log[1][-1]["role"] == "tool"
    assert "做完了" in api.tool_calls_log[1][-1]["content"]


def test_loop_does_not_rerun_same_call():
    """G-T2：同名同参第二次不再执行 —— 同一条提醒不能被建两遍。"""
    ran = []
    dup = _call(args={"what": "吃饭"})
    api = _FakeApi([
        _reply("", [dup]),
        _reply("", [_call(args={"what": "吃饭"}, cid="c2")]),
        _reply("记好了。"),
    ])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "六点提醒我吃饭"}], object(),
        _registry("remind_me_at", ran=ran), _CTX))

    assert text == "记好了。"
    assert len(ran) == 1, "同样的调用跑了两次 —— 重复的提醒会真的响两次"
    assert trace[1]["ok"] is False and trace[1]["reason"] == "repeated"


def test_loop_caps_steps():
    """G-T1：她一直想调工具，也最多跑 MAX_STEPS 拍。"""
    ran = []
    replies = [_reply("", [_call(args={"what": f"第{i}件"}, cid=f"c{i}")]) for i in range(10)]
    replies.append(_reply("说完了。"))
    api = _FakeApi(replies)
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "一直做"}], object(),
        _registry("remind_me_at", ran=ran), _CTX, max_steps=3))

    assert len(ran) == 3, "步数上限失效 —— 她会一直调下去"
    assert len(api.tool_calls_log) == 3, "上限之外又多问了一次模型"
    # 没拿到正文时要补一次，不能交空白
    assert text == "兜底文本"


def test_loop_bad_json_args_goes_back_to_her():
    """G-T3：参数不是合法 JSON —— 不执行、不抛，回一句话让她自己改。"""
    ran = []
    api = _FakeApi([
        _reply("", [_call(args=None, raw="{bad json", error="Expecting property name")]),
        _reply("抱歉，我重说一次。"),
    ])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "六点提醒我"}], object(),
        _registry("remind_me_at", ran=ran), _CTX))

    assert text == "抱歉，我重说一次。"
    assert ran == [], "参数坏了还执行 —— 拿不到 what 也会建出一条空提醒"
    assert trace[0]["ok"] is False and trace[0]["reason"] == "bad_args"
    assert "参数没能解析" in api.tool_calls_log[1][-1]["content"]


def test_loop_unknown_tool_lists_available():
    """G-T7：她喊了个不存在的工具名 —— 告诉她有哪些，别让她再喊一次。"""
    api = _FakeApi([
        _reply("", [_call(name="send_email", args={"what": "x"})]),
        _reply("那我换一个。"),
    ])
    text, _ = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "发个邮件"}], object(),
        _registry("remind_me_at"), _CTX))

    said = api.tool_calls_log[1][-1]["content"]
    assert "remind_me_at" in said, "没告诉她有哪些工具可用"


def test_loop_unsupported_falls_back_to_plain_chat():
    """G-T5：provider 不支持工具调用 → 聊天照常，只是没有工具。"""
    api = _FakeApi([_reply("", unsupported="local 暂不支持工具调用")])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "在吗"}], object(),
        _registry("remind_me_at"), _CTX))

    assert text == "兜底文本"
    assert trace == []
    assert len(api.plain_calls) == 1


def test_loop_with_empty_registry_is_single_plain_call():
    """没开任何工具组时，一次多余的工具往返都不该发生。"""
    api = _FakeApi([])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "在吗"}], object(), ToolRegistry(), _CTX))

    assert text == "兜底文本"
    assert api.tool_calls_log == []
    assert len(api.plain_calls) == 1


def test_loop_asks_for_a_sentence_when_she_says_nothing():
    """G-T4：工具跑完她一句话没说 —— 再要一句，别交空白。"""
    ran = []
    api = _FakeApi([_reply("", [_call(args={"what": "吃饭"})])], plain="六点我喊你。")
    text, _ = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "六点提醒我吃饭"}], object(),
        _registry("remind_me_at", ran=ran), _CTX))

    assert text == "六点我喊你。"
    assert len(api.plain_calls) == 1
    # 补这一句时要带着工具结果，否则她不知道自己办成没办成
    assert api.plain_calls[0][-1]["role"] == "tool"


def test_loop_does_not_mutate_caller_messages():
    """G-T6：调用方的 messages 不能被就地改 —— 重试路径会再发一遍工具对话。"""
    original = [{"role": "user", "content": "六点提醒我吃饭"}]
    snapshot = [dict(m) for m in original]
    api = _FakeApi([
        _reply("", [_call(args={"what": "吃饭"})]),
        _reply("好。"),
    ])
    _run(loop.chat_with_tools(api, original, object(),
                             _registry("remind_me_at"), _CTX))

    assert original == snapshot


# ── 接线：写了没人调等于没写 ────────────────────────────────


def test_wiring_chat_manager_routes_main_reply_through_tools():
    """主对话必须真的走工具循环。抽了模块却没人调，是最容易发生的漏。"""
    cm_src = (PROJECT / "src" / "core" / "chat_manager.py").read_text(encoding="utf-8")
    tree = ast.parse(cm_src)

    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call)
             and isinstance(n.func, ast.Name)
             and n.func.id == "reply_with_tools"]
    assert calls, "主对话没有调用 reply_with_tools —— 工具层是死代码"
    assert "from .tool_reply import reply_with_tools" in cm_src

    tr_src = (PROJECT / "src" / "core" / "tool_reply.py").read_text(encoding="utf-8")
    assert "async def reply_with_tools" in tr_src
    assert "async def plain_reply" in tr_src, "没有纯文本兜底路径"


def test_wiring_tool_loop_is_reachable_without_tools_installed():
    """工具层任何一步塌了都要退回纯文本，而不是让聊天 500。"""
    src = (PROJECT / "src" / "core" / "tool_reply.py").read_text(encoding="utf-8")
    body = src.split("async def reply_with_tools")[1]
    assert body.count("plain_reply") >= 3, (
        "兜底分支不够 —— 至少缺模块 / 工具没开 / 执行炸了三种都要退")


# ── C. 形象同步接线（2026-10-27）──────────────────────────────
# 工具改完本地 PersonaSelf 后要能立刻推 QQ；这条链断在 ToolContext 就没用。

def test_c1_reply_with_tools_passes_bridge_and_profile_sync(monkeypatch):
    from src.core import tool_reply
    from src.core import tool_loop as loop_mod

    class _FakeSync:
        pass

    class _FakeBridge:
        pass

    fake_bridge = _FakeBridge()
    fake_sync = _FakeSync()
    cm = SimpleNamespace(
        current_session=SimpleNamespace(metadata={"contact_id": "qq:172379699"}),
        is_game_mode=False,
        storage=object(),
        qq_bridge=fake_bridge,
        qq_profile_sync=fake_sync,
        api_client=object(),
    )
    persona = SimpleNamespace(name="银狼")
    captured = {}

    async def _fake_chat_with_tools(api, messages, persona_copy, registry, ctx, **kw):
        captured["ctx"] = ctx
        return "好的", []

    monkeypatch.delenv("PURESIS_TOOLS", raising=False)
    monkeypatch.setattr(loop_mod, "chat_with_tools", _fake_chat_with_tools)
    text = _run(tool_reply.reply_with_tools(
        cm, persona, [{"role": "user", "content": "换个签名"}]))
    assert text == "好的"
    ctx = captured["ctx"]
    assert ctx.bridge is fake_bridge, "工具上下文没拿到 bridge"
    assert ctx.get("profile_sync") is fake_sync, "工具上下文没拿到 profile_sync"
    assert ctx.persona_self.persona == "银狼"


def test_c2_core_host_attaches_sync_to_chat_manager():
    import inspect
    from src.services import core_host as ch
    src = inspect.getsource(ch.build_core_stack)
    assert "chat_manager.qq_bridge = bridge" in src, \
        "core 没把真 bridge 挂到 ChatManager"
    assert "chat_manager.qq_profile_sync = stack.profile_sync" in src, \
        "core 没把真 profile_sync 挂到 ChatManager"
    # 2026-11-03：单桥装配抽进了 `_wire_one_bridge`（角色卡上的「接上 QQ」要在
    # 运行期给新桥配同一套东西，不能两份逻辑）。断言跟着搬过去 —— 钉的仍是
    # "同步器要递给 QQ 侧那个独立 ChatManager"，不是"哪一行写在哪个函数里"。
    wire = inspect.getsource(ch._wire_one_bridge)
    assert "attach_profile_sync" in wire, \
        "core 没把同步器带给 QQ 侧独立 ChatManager"


def test_c3_gui_attaches_sync_to_chat_manager():
    import inspect
    from src.gui import background_wiring as bw
    src = inspect.getsource(bw.BackgroundWiringMixin._auto_start_qq_bridge)
    assert "self.chat_manager.qq_bridge = bridge" in src, \
        "GUI 没把真 bridge 挂到 ChatManager"
    assert "self.chat_manager.qq_profile_sync = self._qq_profile_sync" in src, \
        "GUI 没把真 profile_sync 挂到 ChatManager"
    assert "attach_profile_sync" in src, \
        "GUI 没把同步器带给 QQ 侧独立 ChatManager"


def test_c4_change_signature_pushes_immediately():
    from src.tools import builtin_qq

    class _Store:
        def set_longnick(self, text, reason=""):
            return {"text": text}

    class _Sync:
        def __init__(self):
            self.calls = 0

        async def sync_once(self):
            self.calls += 1
            return {"ok": True, "pushed": ["longnick"]}

    sync = _Sync()
    ctx = ToolContext(persona_name="银狼", persona_self=_Store(),
                      extras={"profile_sync": sync})
    res = _run(builtin_qq._change_signature(
        {"text": "今天也在打排位", "reason": "想写"}, ctx))
    assert res.ok is True
    assert sync.calls == 1, "工具改完签名没有立刻推 profile_sync"
    assert "已推到 QQ" in res.text


def test_c5_qq_responder_attaches_sync_to_existing_cm():
    """QQ 侧是独立 ChatManager，core 的挂载到不了它 —— 必须单独递过去。"""
    from src.services.qq_responder import QqResponder

    class _CM:
        pass

    cm = _CM()
    r = QqResponder(SimpleNamespace(), chat_manager=cm)
    bridge, sync = object(), object()
    r.attach_profile_sync(bridge, sync)
    assert cm.qq_bridge is bridge
    assert cm.qq_profile_sync is sync


def test_c6_qq_responder_lazy_cm_gets_sync(monkeypatch):
    """ChatManager 惰性创建：创建那一刻也要把已递过来的同步器挂上。"""
    import src.core.chat_manager as cm_mod
    from src.services.qq_responder import QqResponder

    class _CM:
        pass

    created = {}

    def _fake_cm(**kw):
        created["cm"] = _CM()
        return created["cm"]

    monkeypatch.setattr(cm_mod, "ChatManager", _fake_cm)
    monkeypatch.setattr("src.core.api_client.APIClient", lambda cfg: object())
    monkeypatch.setattr("src.models.config.ConfigManager", lambda: object())
    monkeypatch.setattr("src.models.persona.PersonaManager", lambda: object())

    r = QqResponder(SimpleNamespace())
    bridge, sync = object(), object()
    r.attach_profile_sync(bridge, sync)
    cm = r._ensure_cm()
    assert cm.qq_bridge is bridge
    assert cm.qq_profile_sync is sync


# ── 卡住的工具不许拖死整轮（2026-10-28）──────────────────────


def test_hung_tool_does_not_stall_the_round():
    """G-T8：一个不返回的工具必须被掐断，然后她接着说下一句。

    此前这里是裸 `await execute(...)`：工具不返回，`chat_with_tools` 就永远不
    返回，调用方（桌面那条回复路径）连超时都等不到 —— 主人看到的是"她不理我"，
    日志里一个字都没有。
    """
    import asyncio

    async def _hang(args, ctx):
        await asyncio.sleep(30)
        return ToolResult.done("不该走到这里")

    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="hung_tool",
        description="测试用的卡死工具，说明写够了十二个字以上",
        parameters={"type": "object", "properties": {
            "what": {"type": "string", "description": "做什么事"}},
            "required": ["what"]},
        handler=_hang,
        timeout=0.05,
        entries=("chat", "qq"),
    ))

    api = _FakeApi([
        _reply("我先查一下。", [_call("hung_tool", {"what": "查"}, cid="c1")]),
        _reply("没查到，那件事没办成。", []),
    ])
    text, trace = _run(loop.chat_with_tools(
        api, [{"role": "user", "content": "帮我查个东西"}], object(), reg, _CTX))

    assert text == "没查到，那件事没办成。", "工具卡死之后她没能接着说"
    assert trace[-1]["reason"] == "timeout", "轨迹里没标出超时，事后查不出来"
    assert loop.summarize_trace(trace).endswith("hung_tool✗timeout")


# ── G-T8：工具回路必须带人设 system（F-009 根因，2026-10-29）───────────
#
# 事故：`chat_with_tools` 把 `chat_manager.api_messages` 交给 `chat_tools()`，
# 那份列表只有 user/assistant，而 `chat_tools` 早先把它**原样**当 messages 发出去
# —— 人设、记忆、风格约束一条都没进模型。表现是她一调工具就退回通用助手腔
# （「您好，请问有什么可以帮您」式开场 + markdown 列表，句长四五十字），而同一轮
# 的纯文本路径（`_chat_with_deepseek` 自己拼 system）完全正常。
#
# 藏了整整一轮才找到：`build()` 出的 prompt 是对的（`build_style_tail` 门禁钉着），
# 它只是没被这条路径用上。所以这里钉的不是「措辞够不够硬」，是**发没发出去**。
from src.core.api_client import APIProvider  # noqa: E402
from src.core.api_client import APIClient, _with_system  # noqa: E402


def _persona(prompt="你是普瑞塞斯。", temperature=0.8):
    return SimpleNamespace(system_prompt=prompt, temperature=temperature)


def test_with_system_prepends_persona_prompt():
    msgs = [{"role": "user", "content": "在吗"}]
    out = _with_system(_persona(), msgs)
    assert out[0] == {"role": "system", "content": "你是普瑞塞斯。"}
    assert out[1:] == msgs


def test_with_system_does_not_mutate_caller_list():
    """调用方的列表后面还要拿去做重试、落库，不能被动。"""
    msgs = [{"role": "user", "content": "在吗"}]
    _with_system(_persona(), msgs)
    assert msgs == [{"role": "user", "content": "在吗"}]


def test_with_system_preserves_additional_system_context():
    """人设在首位，历史摘要和早报必须一并送入工具回路。"""
    msgs = [{"role": "system", "content": "[每日早报]"}, {"role": "user", "content": "早"}]
    out = _with_system(_persona(), msgs)
    assert [m["role"] for m in out] == ["system", "system", "user"]
    assert out[0]["content"] == "你是普瑞塞斯。"
    assert out[1]["content"] == "[每日早报]"
    assert out[2]["content"] == "早"


def test_with_system_without_prompt_keeps_messages():
    msgs = [{"role": "user", "content": "在吗"}]
    assert _with_system(_persona(prompt=""), msgs) == msgs


def _api_with_box(box):
    """造一个只够跑 chat_tools 的 APIClient 替身（不触发 __init__ 建真连接）。

    `create` 必须是同步函数：`_is_async_openai()` 只认真正的
    `openai.AsyncOpenAI`，替身走的是 `run_in_executor` 线程桥。
    """
    class _Completions:
        def create(self, **kw):
            box["kw"] = kw
            return SimpleNamespace(choices=[SimpleNamespace(
                message=SimpleNamespace(content="嗯。", tool_calls=None))])

    api = APIClient.__new__(APIClient)
    api.config_manager = SimpleNamespace(config=SimpleNamespace(
        max_retries=1, request_timeout=5,
        deepseek_model="deepseek-chat", openai_model="gpt-4o",
        claude_model="claude-3-5-sonnet",
        thinking_mode="disabled", thinking_effort="auto"))
    api.deepseek_client = SimpleNamespace(chat=SimpleNamespace(completions=_Completions()))
    api.openai_client = None
    api.claude_client = None
    return api


def test_chat_tools_sends_system_first():
    box = {}
    api = _api_with_box(box)
    reply = _run(api.chat_tools(
        [{"role": "user", "content": "在吗"}],
        _persona("你是普瑞塞斯。说话别用列表。"),
        [], provider=APIProvider.DEEPSEEK, max_tokens=16))
    assert reply.text == "嗯。"
    sent = box["kw"]["messages"]
    assert sent[0] == {"role": "system", "content": "你是普瑞塞斯。说话别用列表。"}
    assert sent[1] == {"role": "user", "content": "在吗"}


def test_chat_tools_without_persona_prompt_sends_no_empty_system():
    box = {}
    api = _api_with_box(box)
    _run(api.chat_tools(
        [{"role": "user", "content": "在吗"}], _persona(""),
        [], provider=APIProvider.DEEPSEEK, max_tokens=16))
    assert box["kw"]["messages"][0]["role"] == "user"


def test_chat_tools_keeps_tool_roundtrip_shape():
    """补 system 不能把 assistant.tool_calls / tool 消息的形状弄坏。"""
    box = {}
    api = _api_with_box(box)
    history = [
        {"role": "user", "content": "现在几点"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function",
             "function": {"name": "get_time", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "10:00"},
    ]
    _run(api.chat_tools(history, _persona(), [],
                        provider=APIProvider.DEEPSEEK, max_tokens=16))
    sent = box["kw"]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool"]
    assert sent[2]["tool_calls"][0]["id"] == "c1"
    assert sent[3]["tool_call_id"] == "c1"
