# -*- coding: utf-8 -*-
"""她自己的门面 —— 换头像 / 改签名 / 收表情包（2026-10-27）

这三件事此前全都有现成的实现，但**没有一个是她自己能触发的**：
`avatar_gate.approve` / `refresh_avatar_from_web` 从写出来那天起就没被调用过，
`persona_self.set_longnick` 只有测试在调，`sticker_sync.push` 挂在同步任务上
按目录扫。也就是说"她会自己换个头像"一直是个**没有入口的能力**。

这一层补的就是入口。要有意克制的地方：

* **不绕过 AvatarGate**。换头像仍然要过频率、尺寸、像不像她三道闸，工具只是
  把她的"想换"接上去；闸门拒了要如实告诉她"为什么没换成"，她才能在对话里
  解释而不是装作换过了。
* **不直接调 NapCat**。头像/签名改的是本地 `PersonaSelf`（它是"她长什么样"
  的唯一真相），再由 `QqProfileSync` 的快照比对推到 QQ。这里若直接 `call_action`，
  本地与 QQ 会立刻分叉，而分叉之后没有任何一层能判断谁对。
* **理由必须给**。`set_avatar` 本来就要求理由够长 —— 没有理由的换头像是随机的
  味道，正是这套人设系统一直在防的东西。

开关沿用 `PURESIS_TOOLS`（见 `spec.enabled_groups`）。QQ 未连接时仍然允许改本地，
只是如实回一句"等连上再同步"，不报错。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from .spec import (
    DANGER_CONFIRM,
    DANGER_SAFE,
    GROUP_QQ,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

# 理由长度的下限与 avatar_gate.MIN_REASON_LEN 同源：与其在这里另立一个数，
# 不如让它先过闸门、由闸门给出那条"理由太短"的话术。
_MIN_REASON = 4


def _self(ctx: ToolContext):
    """拿到她的 `PersonaSelf`。拿不到就说清楚缺什么。"""
    store = getattr(ctx, "persona_self", None)
    if store is None and ctx.chat_manager is not None:
        getter = getattr(ctx.chat_manager, "_get_persona_self", None)
        if callable(getter) and ctx.persona_name:
            try:
                store = getter(ctx.persona_name)
            except Exception as exc:  # noqa: BLE001
                logger.debug("取 PersonaSelf 失败: %s", exc)
    return store


def _sync(ctx: ToolContext):
    return ctx.get("profile_sync")


async def _push_profile(ctx: ToolContext, kinds: str = "形象") -> str:
    """改完本地后尽力推一次 QQ。推不动不算失败 —— 本地才是真相。"""
    sync = _sync(ctx)
    if sync is None:
        return "（本地已改；QQ 同步器没接上，下次连上会自动补）"
    try:
        result = await sync.sync_once()
    except Exception as exc:  # noqa: BLE001
        logger.info("形象同步失败（本地已改，稍后自动补）: %s", exc)
        return "（本地已改；这次推 QQ 没成功，下次连上会自动补）"
    if result.get("reason") == "not_connected":
        return "（本地已改；QQ 现在没连上，连上后会自动同步）"
    pushed = result.get("pushed") or []
    if pushed:
        return f"（{kinds}已推到 QQ）"
    return "（本地已改）"


# ── 工具实现 ──────────────────────────────────────────────────


async def _change_avatar(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    store = _self(ctx)
    if store is None:
        return ToolResult.fail("改不了：拿不到她的自我形象记录（装配层没传 persona_self）")

    reason = str(args.get("reason") or "").strip()
    if len(reason) < _MIN_REASON:
        return ToolResult.fail(
            "换头像必须说清为什么这么换（至少四个字）。先在回复里想清楚理由，再调一次。")

    image = str(args.get("image_path") or "").strip()
    if image:
        from ..services.avatar_gate import AvatarGate

        # approve() 会跑视觉确认（网络 + 模型），必须离开事件循环 ——
        # 否则一次换头像能把 QQ 桥/心跳一起卡住十几秒。
        verdict = await asyncio.to_thread(
            AvatarGate(store).approve, image, reason, "tool")
        if not verdict.get("ok"):
            stage = verdict.get("stage") or "?"
            why = verdict.get("reason") or "未通过"
            return ToolResult.fail(
                f"这张换不了（卡在 {stage}）：{why}。别假装换了 —— 如实告诉她。")
        tail = await _push_profile(ctx, "头像")
        return ToolResult.done(f"头像换成了 {image}。{tail}", avatar=verdict.get("avatar"))

    from ..services.avatar_gate import refresh_avatar_from_web

    name = ctx.persona_name or getattr(store, "persona", "")
    # refresh_avatar_from_web 是同步函数（搜图/下载/视觉确认全在里面），
    # 不能 await；丢进线程池，既修正 TypeError，也不阻塞事件循环。
    result = await asyncio.to_thread(
        refresh_avatar_from_web, store, name, reason)
    if not result.get("ok"):
        stage = result.get("stage") or "?"
        why = result.get("reason") or "没找到合适的图"
        return ToolResult.fail(f"没换成（{stage}）：{why}。别假装换了。")
    tail = await _push_profile(ctx, "头像")
    avatar = result.get("avatar") or {}
    return ToolResult.done(
        f"自己找了张图换上了：{avatar.get('current') or '（已更新）'}。{tail}",
        avatar=avatar)


async def _change_signature(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    store = _self(ctx)
    if store is None:
        return ToolResult.fail("改不了：拿不到她的自我形象记录（装配层没传 persona_self）")

    text = str(args.get("text") or "").strip()
    if not text:
        return ToolResult.fail("签名不能是空的 —— 说清楚你想写什么")
    if len(text) > 60:
        return ToolResult.fail(f"签名太长（{len(text)} 字，QQ 签名一般不超过 60 字），短一点再调")

    try:
        saved = store.set_longnick(text, reason=str(args.get("reason") or ""))
    except ValueError as exc:
        return ToolResult.fail(f"改不了：{exc}")
    tail = await _push_profile(ctx, "签名")
    return ToolResult.done(f"签名改成了「{saved.get('text')}」。{tail}", signature=saved)


async def _collect_stickers(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    tag = str(args.get("tag") or "").strip()
    if not tag:
        return ToolResult.fail("要说清收哪一类表情（tag）")

    bridge = ctx.bridge
    if bridge is None or not getattr(bridge, "connections", 0):
        return ToolResult.fail("QQ 没连上，收藏不了（收藏表情只能写进 QQ）")

    from ..services import sticker_service
    from ..services.sticker_sync import StickerSync

    files = sticker_service.get_sticker_files(tag, ctx.persona_name)
    if not files:
        # 失败时把**现有的分类**报给她：只说"没有这一类"，她下一轮还会猜同一个词。
        try:
            names = sorted(sticker_service._get_stickers_for_persona(ctx.persona_name))
        except Exception:  # noqa: BLE001
            names = []
        shown = "、".join(names[:12]) if names else "（本地图库里没读到分类）"
        return ToolResult.fail(f"本地没有「{tag}」这一类图。现有的有：{shown}")

    sync = StickerSync(bridge, ctx.persona_name)
    result = await sync.push(tag)
    if not result.get("ok") and not result.get("pushed"):
        why = result.get("reason") or (result.get("errors") or {})
        return ToolResult.fail(f"没收藏成功：{why}")
    pushed = result.get("pushed") or []
    return ToolResult.done(
        f"把「{tag}」下的 {len(pushed)} 张推去 QQ 收藏了。",
        pushed=pushed, errors=result.get("errors") or {})


async def _look(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    store = _self(ctx)
    if store is None:
        return ToolResult.fail("读不到她的自我形象记录（装配层没传 persona_self）")
    avatar = store.avatar or {}
    longnick = store.longnick or ""
    status = (store.status or {}).get("kind") or ""
    parts = []
    parts.append(f"头像：{avatar.get('current') or '（还没设）'}"
                 + (f"（{avatar.get('since')} 起）" if avatar.get("since") else ""))
    parts.append(f"签名：{longnick or '（空）'}")
    parts.append(f"在线状态：{status or '（未知）'}")
    return ToolResult.done("；".join(parts),
                           avatar=avatar, longnick=longnick, status=status)


# ── 群历史回看（2026-10-28）──────────────────────────────────

_GROUP_MAX = 50
_GROUP_LINE = 100


def _session_meta(cm) -> dict:
    meta = getattr(getattr(cm, "current_session", None), "metadata", None) or {}
    return meta if isinstance(meta, dict) else {}


async def _group_history(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    """翻**当前这个群**最近聊了什么。

    只读当前群一个会话——不是"所有群"，这是 ID-5 的纪律（群与群、群与
    私聊之间不互看）。contact_id 从会话元数据来（responder 切会话时写的），
    桌面/私聊里这个工具物理没有意义，直接告诉她。
    """
    cm = ctx.chat_manager
    storage = ctx.get("storage") or getattr(cm, "storage", None)
    if cm is None or storage is None:
        return ToolResult.fail("拿不到会话存储，这次翻不了")
    contact_id = str(_session_meta(cm).get("contact_id") or "")
    if not contact_id.startswith("qq:group:"):
        return ToolResult.fail("你现在不在群里（这是桌面或私聊）——"
                               "这个工具只在群聊里有意义")
    try:
        count = max(1, min(int(args.get("count") or 20), _GROUP_MAX))
    except (TypeError, ValueError):
        count = 20
    session = storage.load_latest_session_by_persona(
        ctx.persona_name, contact_id=contact_id)
    if session is None or not getattr(session, "messages", None):
        return ToolResult.done("这个群里还没有聊天记录。",
                               audit_text="group_history=0")
    from ..services.memory_feedback import clean_history
    rules = getattr(storage, "memory_rules", lambda *_: [])(ctx.persona_name, contact_id)
    history = clean_history(session.messages, rules, None, session.id) if rules else session.messages
    msgs = history[-count:]
    lines = []
    for m in msgs:
        meta = m.metadata if isinstance(m.metadata, dict) else {}
        if m.role == "assistant":
            who = "你"
        else:
            who = str(meta.get("sender_name") or meta.get("sender_id") or "有人")
        stamp = m.timestamp.strftime("%H:%M") if getattr(m, "timestamp", None) else ""
        lines.append(f"{stamp} {who}: {(m.content or '')[:_GROUP_LINE]}")
    body = "\n".join(lines)[:3500]
    return ToolResult.done(
        f"最近的消息（{len(lines)} 条）：\n{body}",
        audit_text=f"group_history={len(lines)}")


# ── 注册 ──────────────────────────────────────────────────────


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="change_my_avatar",
        description=(
            "换掉你自己的头像。想换的时候用它。给 image_path 就用指定图片，"
            "不给就自己上网找一张符合你这个人物的。必须给出换的理由（至少四个字）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "reason": {"type": "string", "description": "为什么想换（至少四个字，会留在历史里）"},
                "image_path": {"type": "string", "description": "本地图片路径；不填表示自己上网找"},
            },
            "required": ["reason"],
        },
        handler=_change_avatar,
        danger=DANGER_CONFIRM,
        group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="change_my_signature",
        description="改你自己的 QQ 个性签名。想写一句话在签名里的时候用它。",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "新的签名内容（不超过 60 字）"},
                "reason": {"type": "string", "description": "为什么改成这句（可选）"},
            },
            "required": ["text"],
        },
        handler=_change_signature,
        danger=DANGER_CONFIRM,
        group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="collect_stickers_to_qq",
        description=(
            "把你本地图库里某一类表情图收进 QQ 收藏表情。主人让你收藏表情、"
            "或者你自己觉得某类图好用的时候用它。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "tag": {"type": "string", "description": "表情分类，例如 happy / angry / sad / daily"},
            },
            "required": ["tag"],
        },
        handler=_collect_stickers,
        danger=DANGER_CONFIRM,
        group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="see_myself",
        description="看你现在长什么样（头像、签名、在线状态）。想知道自己当前形象时用。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_look,
        danger=DANGER_SAFE,
        group=GROUP_QQ,
    ))
    reg.register(ToolSpec(
        name="read_group_history",
        description=(
            "翻你**现在所在的这个群**最近聊了什么——想接话、看懂梗、"
            "确认谁说过什么的时候用。只看当前群，翻不了别的群和私聊。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "count": {"type": "integer",
                          "description": "翻最近几条（默认 20，最多 50）"},
            },
            "required": [],
        },
        handler=_group_history,
        danger=DANGER_SAFE,
        group=GROUP_QQ,
    ))
