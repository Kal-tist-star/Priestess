# -*- coding: utf-8 -*-
"""工具循环 —— 让她在一轮对话里"边说边做"（2026-10-27）

一次带工具的对话长这样：

    第 1 拍  她：先调 remind_me_at(what="吃饭", at="18:00")
    第 2 拍  工具：记下了：2026-10-27 18:00 —— 吃饭
    第 3 拍  她：好，六点我喊你。

不循环的话她只能调一次工具就结束 —— 那意味着"先看看再决定"这类事做不了
（先 `list_my_reminders` 看有没有重复，再决定建不建）。所以这里是个真的多拍
循环，而不是单发。

四条护栏（都是踩出来的，不是想出来的）
--------------------------------------
1. **步数上限**。`MAX_STEPS=4`。到顶时**不再调模型**，直接把已有的文本交出去 ——
   继续循环只会让她在"我还想再查一下"里打转，而主人在那头一个字都看不到。
2. **同名同参连续重复**。模型偶尔会陷进"调一次没看结果、再调一次"。第 2 次
   同样的调用就不再执行，直接回一句"刚才已经做过这件事了，结果在上一轮"。
   这比让它失败更有效：失败会诱使它再试一次。
3. **参数解析失败**不入循环 —— 直接作为工具消息回给它"你的参数不是合法 JSON"，
   让它下一拍自己改。把这种情况当异常抛出会让整轮回复消失。
4. **provider 不支持**就静默退回纯文本路径。功能降级不该连带聊天失败。

与 `reminders.py` / `wishlist.py` 那些后置抽取器的关系
--------------------------------------------------
它们是**兜底**：她这次没想起来调工具时，抽取器仍然能从话里认出来。工具层是
主路，因为主路有反馈（成功/失败都会回给她），兜底没有。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Tuple

from ..tools import spec as tools_spec

logger = logging.getLogger(__name__)

# 私聊（含桌面）里没有意义的群专属工具。留着不是"万一有用"：实测 2026-12-10
# 私聊第一轮模型就去调 `read_group_history`，拿到 fail 再重新组织语言 ——
# 白烧一轮上下文。工具自己的护栏仍然保留（群外被误调时照样 fail closed）。
_PRIVATE_SESSION_EXCLUDES = frozenset({"read_group_history"})

#: 一次对话最多几拍工具往返。4 拍够"看一眼 → 决定 → 做 → 汇报"，再多就是在绕。
MAX_STEPS = 4


class ToolUnsupportedError(RuntimeError):
    """provider 不支持工具调用，而调用方要求必须走工具。

    后台任务不能像聊天那样静默退回纯文本 —— 那会把"没做事"伪装成"做完了"。
    """


def _assistant_message(text: str, calls) -> Dict[str, Any]:
    """把她的这一拍还原成 OpenAI 的 assistant 消息（含 tool_calls 原样）。"""
    return {
        "role": "assistant",
        "content": text or None,
        "tool_calls": [
            {
                "id": c.id or f"call_{i}",
                "type": "function",
                "function": {"name": c.name, "arguments": c.raw_arguments or "{}"},
            }
            for i, c in enumerate(calls)
        ],
    }


def _sig(call) -> str:
    """判重的指纹：名字 + 归一化后的参数。"""
    try:
        return call.name + "|" + json.dumps(call.arguments, sort_keys=True, ensure_ascii=False)
    except Exception:            # noqa: BLE001 - 参数里可能有不可序列化的东西
        return call.name + "|" + repr(call.arguments)


async def chat_with_tools(
    api_client,
    messages: List[Dict[str, Any]],
    persona,
    registry: "tools_spec.ToolRegistry",
    ctx: "tools_spec.ToolContext",
    *,
    scene: str = "extract",
    entry: str = "chat",
    max_steps: int = MAX_STEPS,
    groups=None,
    allowed_dangers=None,
    allow_plain_fallback: bool = True,
    exclude_tools=None,
    plain_fallback=None,
) -> Tuple[str, List[Dict[str, Any]]]:
    """带工具的一次对话。返回 ``(最终文本, 工具轨迹)``。

    `messages` 不会被就地修改 —— 调用方（chat_manager）后面还要拿它重试和落库，
    被工具消息污染了会让重试路径把整段工具对话又发一遍。
    """
    work = [dict(m) for m in messages]
    trace: List[Dict[str, Any]] = []

    async def plain(context):
        if plain_fallback is not None:
            return await plain_fallback(context)
        return await api_client.chat(messages=context, persona=persona, scene=scene)

    # 低频工具按这句话的意图裁剪（2026-12-10）：qq 组 43 件全量注入要
    # 7445 token，其中 36 件只在主人明说时才该出现。没命中触发词就只给
    # 高频那批，把省下的预算还给历史对话与记忆段。
    #
    # 私聊里再补一刀：群专属工具物理没有意义。`_group_history` 自己有
    # 「不在群里」的护栏，但那要等模型调一次、吃一个 fail 才知道 ——
    # 实测私聊第一轮就撞上 `read_group_history✗`，白烧一轮。
    from ..tools.intent import last_user_text, low_freq_excludes
    _exclude = set(low_freq_excludes(last_user_text(messages)))
    if not ctx.is_group:
        _exclude |= _PRIVATE_SESSION_EXCLUDES
    specs = registry.subset(groups=groups, entry=entry,
                            owner_only_ok=ctx.owner_ok(),
                            allowed_dangers=allowed_dangers,
                            exclude=_exclude)
    if not specs:
        text = await plain(messages)
        return text, trace

    schemas = [s.to_openai_schema() for s in specs]
    seen: Dict[str, int] = {}

    for step in range(max_steps):
        reply = await api_client.chat_tools(work, persona, schemas, scene=scene)

        if reply.unsupported:
            # 聊天路径可以退回纯文本；后台任务不允许（否则"没做事"会被
            # 当成"做完了"）。调用方用 allow_plain_fallback=False 强制报错。
            if not allow_plain_fallback:
                raise ToolUnsupportedError(str(reply.unsupported))
            logger.info("工具调用被降级（%s），走纯文本路径", reply.unsupported)
            text = await plain(messages)
            return text, trace

        if not reply.tool_calls:
            # 说了正文就交正文；**只调了工具却一句话没说**，主人那边会是空白 ——
            # 掉到下面的收尾逻辑再要一句，不能在这里就把空串交出去。
            if (reply.text or "").strip() or not trace:
                return reply.text, trace
            break

        work.append(_assistant_message(reply.text, reply.tool_calls))

        for call in reply.tool_calls:
            spec = registry.get(call.name) if call.name else None
            if spec is None:
                work.append({
                    "role": "tool",
                    "tool_call_id": call.id or "",
                    "content": f"没有叫 {call.name!r} 的工具。可用的有："
                               + "、".join(s.name for s in specs),
                })
                trace.append({"tool": call.name, "ok": False, "reason": "unknown_tool"})
                continue

            if call.error:
                # 参数不是合法 JSON：回给它自己改，不当异常抛。
                work.append({"role": "tool", "tool_call_id": call.id or "",
                             "content": f"参数没能解析：{call.error}。按 schema 重新给一次。"})
                trace.append({"tool": call.name, "ok": False, "reason": "bad_args"})
                continue

            sig = _sig(call)
            if seen.get(sig):
                work.append({
                    "role": "tool", "tool_call_id": call.id or "",
                    "content": ("刚才已经调过同样的参数了，结果在上一条工具消息里。"
                                "别重复调用，看结果接着说。"),
                })
                trace.append({"tool": call.name, "ok": False, "reason": "repeated"})
                continue
            seen[sig] = 1

            result = await tools_spec.execute(spec, call.arguments, ctx)
            work.append({"role": "tool", "tool_call_id": call.id or "",
                         "content": result.to_message_content()})
            item = {"tool": call.name, "ok": result.ok, "args": call.arguments}
            if not result.ok and result.data.get("timeout"):
                # 超时单独标出来：`summarize_trace` 会显示成 `工具名✗timeout`，
                # 一眼能分辨"她卡住了"和"工具报错"。
                item["reason"] = "timeout"
            trace.append(item)

    # 步数用尽：把最后一拍她说过的话交出去（可能为空，调用方按空处理）
    logger.info("工具循环达到上限 %d 拍，收尾", max_steps)
    last = ""
    for msg in reversed(work):
        if msg.get("role") == "assistant" and (msg.get("content") or "").strip():
            last = msg["content"]
            break
    if last.strip():
        return last, trace

    # 工具都跑完了，她一句正文都没说 —— 主人那边会是空白。用已完整的上下文
    # 再要一句总结（不带工具表，逼她说话）。
    try:
        text = await plain(work)
        return (text or ""), trace
    except Exception as exc:      # noqa: BLE001 - 收尾失败也不能让整轮消失
        from .reply_generation import ReplyStreamInterrupted
        if isinstance(exc, ReplyStreamInterrupted):
            raise
        logger.warning("工具后补正文失败: %s", exc)
        return last, trace


def summarize_trace(trace: List[Dict[str, Any]]) -> str:
    """给日志/调试用的一句话轨迹。"""
    if not trace:
        return ""
    bits = []
    for item in trace:
        mark = "✓" if item.get("ok") else f"✗{item.get('reason') or ''}"
        bits.append(f"{item.get('tool')}{mark}")
    return " → ".join(bits)
