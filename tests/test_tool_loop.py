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
