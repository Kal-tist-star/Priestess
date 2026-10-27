# -*- coding: utf-8 -*-
"""主对话的生成口 —— 有工具就走工具循环，没有就走老路（2026-10-27）

**为什么单独一个模块**：这段逻辑要试错（工具不认识、参数坏了、provider 不支持）、
要兜底（任何一步塌了都退回纯文本）、要落轨迹。塞进 `chat_manager.send_message`
那条已经快一千五百行的主干里，只会让两边都更难读 —— 而且 chat_manager 上有
LOC 棘轮（只许下降），往里加行本身就是在欠债。

所以这里只做一件事：**给定一次对话的上下文，产出她要说的那句话**。
所有"聊天之外"的决定（用哪个模型、要不要带工具、工具炸了怎么办）都收在这。

失败语义是这一层最重要的约定
--------------------------
**任何异常都退回纯文本。** 聊天的可用性不能押在工具层上：一个工具的 schema 写错、
一个 provider 不支持 function calling、jsonschema 没装 —— 这些都不该让主人打不出字。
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


async def plain_reply(cm, persona_copy, api_messages) -> str:
    """老路径，一字不改。工具层关掉时、以及任何异常兜底时都用它。"""
    return await cm.api_client.chat(
        messages=api_messages,
        persona=persona_copy,
        is_game_mode=cm.is_game_mode,
    )


async def reply_with_tools(cm, persona_copy, api_messages) -> str:
    """主对话的生成口。返回她要说的话（永远非空，除非模型自己给了空串）。"""
    try:
        from ..tools import spec as tools_spec
    except Exception as exc:                  # noqa: BLE001 - 缺模块也要能聊
        logger.warning("工具层不可用，走纯文本: %s", exc)
        return await plain_reply(cm, persona_copy, api_messages)

    if not tools_spec.tools_enabled():
        return await plain_reply(cm, persona_copy, api_messages)

    try:
        from .tool_loop import chat_with_tools, summarize_trace
        from ..services.persona_self import PersonaSelf

        registry = tools_spec.build_registry()
        is_owner, is_group = context_flags(cm)
        # 形象同步器跟桥一起挂在 ChatManager 上（core_host / background_wiring
        # 里挂的）。工具改完本地 PersonaSelf 后要能立刻推 QQ；没挂上时
        # builtin_qq 会如实说"同步器没接上"，本地改动仍由 30 秒 tick 兜底。
        ctx = tools_spec.ToolContext(
            persona_name=persona_copy.name,
            contact_id=tool_contact_id(cm, persona_copy),
            session=getattr(cm, "current_session", None),
            chat_manager=cm,
            bridge=getattr(cm, "qq_bridge", None),
            persona_self=PersonaSelf(persona_copy.name),
            is_owner=is_owner,
            is_group=is_group,
            extras={
                "storage": getattr(cm, "storage", None),
                "profile_sync": getattr(cm, "qq_profile_sync", None),
                # 只有桌面主窗会挂这个回调；QQ/core 没有，confirm 级任务
                # 在那边创建会 fail closed。
                "future_task_policy_confirm": getattr(
                    cm, "future_task_policy_confirm", None),
            },
        )
        scene = "game" if cm.is_game_mode else "base"
        # 入口：桌面主对话与 QQ 侧回复是两个不同的落点（QQ 侧没有 chat_view、
        # 也没有主人确认弹窗），工具表要能区分开。
        entry = "qq" if is_qq_view(cm) else "chat"
        text, trace = await chat_with_tools(
            cm.api_client, api_messages, persona_copy, registry, ctx,
            scene=scene, entry=entry,
        )
    except Exception as exc:                  # noqa: BLE001 - 工具层塌了不能拖累聊天
        logger.warning("工具循环失败，退回纯文本: %s", exc, exc_info=True)
        return await plain_reply(cm, persona_copy, api_messages)

    if trace:
        logger.info("本轮工具: %s", summarize_trace(trace))

    # 她只调了工具、一句正文都没给 —— 主人那边会是空白，这是不可接受的
    text = (text or "").strip()
    return text if text else await plain_reply(cm, persona_copy, api_messages)
