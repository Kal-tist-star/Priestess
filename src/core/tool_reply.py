# -*- coding: utf-8 -*-
"""共享对话的生成入口：统一工具上下文与纯文本降级。

工具配置或执行异常可降级；已进入纯文本传输后的失败交给共享流程处理，
取消和中断不重新发起已经开始的文本请求。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def tool_contact_id(cm, persona) -> str:
    """这次生成是在"跟谁说话"——工具要拿它决定记给谁、能不能改。

    桌面端没有 contact_id，用 `owner:<人设>`；QQ 侧会话的 contact_id 由
    `switch_persona(persona, contact_id=...)` 写进会话，这里原样取出来。
    取错的后果很具体：QQ 上别人说的"我生日是三月"，会被记到主人名下。
    """
    meta = getattr(getattr(cm, "current_session", None), "metadata", None) or {}
    if isinstance(meta, dict):
        cid = str(meta.get("contact_id") or "").strip()
        if cid:
            return cid
    return f"owner:{getattr(persona, 'name', '') or ''}"


def is_qq_view(cm) -> bool:
    """这个 ChatManager 视图是不是 QQ 侧那一份。

    判据只有一条：联系人是不是主人自己。QQ 侧的会话一定带真实 contact_id，
    桌面端回退到 `owner:`。不靠实例身份判断 —— QQ 侧那个实例是 `QqResponder`
    惰性建的，测试里还会被替身换掉，查身份会漏。
    """
    meta = getattr(getattr(cm, "current_session", None), "metadata", None) or {}
    if not isinstance(meta, dict):
        return False
    return bool(str(meta.get("contact_id") or "").strip())


def _session_meta(cm) -> dict:
    meta = getattr(getattr(cm, "current_session", None), "metadata", None) or {}
    return meta if isinstance(meta, dict) else {}


def context_flags(cm) -> tuple:
    """(is_owner, is_group) —— owner_only 工具的可见性判据。

    * 桌面端没有 contact_id → 主人。
    * `owner:<persona>` → 主人私聊。
    * `qq:group:<gid>` → 群；只有 speaker tier=0（主人本人在群里）才算主人，
      但 is_group=True 仍会让 owner_only 工具消失。
    * `qq:<uin>` → 其他人的私聊，不是主人。
    """
    meta = _session_meta(cm)
    cid = str(meta.get("contact_id") or "")
    speaker = getattr(cm, "_current_speaker_meta", None) or {}
    is_group = bool(meta.get("group_id")) or cid.startswith("qq:group:")
    if not cid:
        return True, False
    if cid.startswith("owner:"):
        return True, False
    if is_group:
        try:
            tier = int(speaker.get("trust_tier"))
        except (TypeError, ValueError):
            tier = 2
        return tier == 0, True
    return False, False


async def plain_reply(cm, persona_copy, api_messages, *, generation=None) -> str:
    """老路径，一字不改。工具层关掉时、以及任何异常兜底时都用它。"""
    if generation is not None:
        return await generation.chat(cm.api_client, api_messages, persona_copy,
                                     is_game_mode=cm.is_game_mode)
    return await cm.api_client.chat(
        messages=api_messages,
        persona=persona_copy,
        is_game_mode=cm.is_game_mode,
    )


async def reply_with_tools(cm, persona_copy, api_messages, *, generation=None, tool_state=None) -> str:
    """主对话的生成口。返回她要说的话（永远非空，除非模型自己给了空串）。"""
    try:
        from ..tools import spec as tools_spec
    except Exception as exc:                  # noqa: BLE001 - 缺模块也要能聊
        logger.warning("工具层不可用，走纯文本: %s", exc)
        return await plain_reply(cm, persona_copy, api_messages, generation=generation)

    if not tools_spec.tools_enabled():
        return await plain_reply(cm, persona_copy, api_messages, generation=generation)

    plain_started = False
    try:
        from .tool_loop import chat_with_tools, summarize_trace
        from ..services.persona_self import PersonaSelf

        registry = tools_spec.build_registry()
        is_owner, is_group = context_flags(cm)
        # 形象同步器跟桥一起挂在 ChatManager 上（core_host / background_wiring
        # 里挂的）。工具改完本地 PersonaSelf 后要能立刻推 QQ；没挂上时
        # builtin_qq 会如实说"同步器没接上"，本地改动仍由 30 秒 tick 兜底。
        #
        # 2026-11-03 多开：**按当前角色选号**。她说"我换个头像"，改的是
        # `persona_copy.name` 那个角色的本地形象，推也应该推到**她自己
        # 那个 QQ 号**。只挂主桥的话，大肥鱼换头像会推到银狼号上 ——
        # 是那种"看着成功、其实推错了人"的故障，比报错难发现得多。
        from ..services.qq_bridge import select_bridge, select_sync
        _bridges = getattr(cm, "qq_bridges", None) or None
        _bridge = (select_bridge(_bridges, persona_copy.name)
                   if _bridges else getattr(cm, "qq_bridge", None))
        _syncs = getattr(cm, "qq_profile_syncs", None) or None
        _profile_sync = (select_sync(_syncs, _bridges, persona_copy.name)
                         if (_syncs and _bridges)
                         else getattr(cm, "qq_profile_sync", None))
        ctx = tools_spec.ToolContext(
            persona_name=persona_copy.name,
            contact_id=tool_contact_id(cm, persona_copy),
            session=getattr(cm, "current_session", None),
            chat_manager=cm,
            bridge=_bridge,
            persona_self=PersonaSelf(persona_copy.name),
            is_owner=is_owner,
            is_group=is_group,
            extras={
                "storage": getattr(cm, "storage", None),
                "profile_sync": _profile_sync,
                "reply_tool_state": tool_state,
                # 只有桌面主窗会挂这个回调；QQ/core 没有，confirm 级任务
                # 在那边创建会 fail closed。
                "future_task_policy_confirm": getattr(
                    cm, "future_task_policy_confirm", None),
            },
        )
        scene = "game" if cm.is_game_mode else "base"
        if generation is not None and generation.is_call_mode:
            scene = "call"
        # 入口：桌面主对话与 QQ 侧回复是两个不同的落点（QQ 侧没有 chat_view、
        # 也没有主人确认弹窗），工具表要能区分开。
        entry = "qq" if is_qq_view(cm) else "chat"
        async def fallback(messages):
            nonlocal plain_started
            plain_started = True
            return await plain_reply(cm, persona_copy, messages, generation=generation)

        text, trace = await chat_with_tools(
            cm.api_client, api_messages, persona_copy, registry, ctx,
            scene=scene, entry=entry,
            plain_fallback=fallback,
        )
    except Exception as exc:                  # noqa: BLE001 - 工具层塌了不能拖累聊天
        from .reply_generation import ReplyStreamInterrupted
        from .reply_scope import check_reply_cancelled
        check_reply_cancelled()
        if isinstance(exc, ReplyStreamInterrupted) or plain_started:
            raise
        if tool_state is not None:
            tool_state["uncertain"] = True
        logger.warning("工具循环失败，退回纯文本: %s", exc, exc_info=True)
        return await plain_reply(cm, persona_copy, api_messages, generation=generation)

    if trace:
        if tool_state is not None:
            tool_state["used"] = True
        logger.info("本轮工具: %s", summarize_trace(trace))

    # 她只调了工具、一句正文都没给 —— 主人那边会是空白，这是不可接受的
    text = (text or "").strip()
    return text if text else await plain_reply(cm, persona_copy, api_messages, generation=generation)
