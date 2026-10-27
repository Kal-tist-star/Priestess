# -*- coding: utf-8 -*-
"""发说说 —— 她在对话里也能自己开一条（2026-10-27）

背景：`qzone_publisher` 现在会在有生活事件/强情绪时自己问"要不要发"；
但她在聊天里突然想发（"今天这事值得纪念"）时，也得有个当场入口。这个工具
就是那个入口：正文她自己写，工具只负责过物理闸（3 条/天、60 分钟间隔）
和发送。

为什么 owner_only
----------------
说说是**对所有人广播**。群里的任何人、或者别人的私聊，都不该能让她的
QQ 空间多一条。只在主人本人、且不在群里时可见/可执行（`ToolSpec.owner_only`）。

core 模式
---------
GUI 在 core 模式下没有 bridge（`background_wiring` 会清空）。这时工具把请求
写进 `qzone_requests`，由 core 的 30 秒拍钟用真正的 bridge 发；工具只回
"排上了"，不谎称已发。core 没跑时请求会在下次启动后处理。
"""

from __future__ import annotations

from typing import Any, Dict

from .spec import (
    DANGER_CONFIRM,
    GROUP_QQ,
    ToolContext,
    ToolResult,
    ToolSpec,
)

_MAX_TEXT = 120

_REASON_TEXT = {
    "disabled": "说说功能现在是关着的（settings.qzone.enabled=false）",
    "not_connected": "QQ 现在没连上，空间发不了",
    "daily_cap": "今天已经发满 3 条了，明天再说",
    "interval": "距离上一条不到 60 分钟，先缓缓",
    "empty": "正文是空的",
    "send_failed": "发送失败了",
}


def _space_persona(ctx: ToolContext) -> str:
    """这条说说属于哪个 QQ 号（= bridge.settings.persona）。

    桌面端可能正在跟普瑞塞斯聊天，而 QQ 号是银狼的；用桌面当前人设写银狼的
    空间会串味。core 模式 GUI 没有 bridge，但配置里仍有 qq_bridge.persona。
    """
    cm = ctx.chat_manager
    try:
        cfg = cm._get_config() if cm is not None and hasattr(cm, "_get_config") else {}
        name = (cfg.get("qq_bridge", {}) or {}).get("persona")
        if name:
            return str(name)
    except Exception:
        pass
    return ctx.persona_name


def _publisher(ctx: ToolContext):
    from ..services.qzone_publisher import QzonePublisher, qzone_options

    cm = ctx.chat_manager
    if cm is None:
        return None
    try:
        cfg = cm._get_config().get("qzone", {}) if hasattr(cm, "_get_config") else {}
    except Exception:
        cfg = {}
    return QzonePublisher(cm, _space_persona(ctx), ctx.bridge,
                          **qzone_options(cfg))


def _queue(ctx: ToolContext, text: str, reason: str) -> ToolResult:
    cm = ctx.chat_manager
    storage = getattr(cm, "storage", None) if cm is not None else None
    if storage is None:
        return ToolResult.fail("发不了：没有本地队列（拿不到 storage）")
    from ..services.qzone_requests import QzoneRequests
    req_id = QzoneRequests(storage).submit(_space_persona(ctx), text)
    if not req_id:
        return ToolResult.fail("排队失败：正文是空的")
    tail = f"（理由：{reason}）" if reason else ""
    return ToolResult.done(
        f"排上了，核心会在 30 秒内用 QQ 号发出去{tail}。"
        f"如果 core 没在跑，它下次启动时会发。",
        request_id=req_id, queued=True)


async def _post(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    text = str(args.get("text") or "").strip()
    if not text:
        return ToolResult.fail("正文不能空 —— 想说什么就写什么")
    if len(text) > _MAX_TEXT:
        return ToolResult.fail(
            f"太长了（{len(text)} 字）。QQ 空间一条最多 {_MAX_TEXT} 字，压短一点再发")
    reason = str(args.get("reason") or "").strip()

    pub = _publisher(ctx)
    if pub is None:
        return ToolResult.fail("发不了：拿不到人设/配置（装配层没给 chat_manager）")

    # 桥连着就当场发；没连上就走 core 队列（GUI core 模式的正常路径）
    if int(getattr(ctx.bridge, "connections", 0) or 0) <= 0:
        return _queue(ctx, text, reason or "QQ 未连接")

    result = await pub.publish_text(text, source="tool", trigger="tool",
                                    reason=reason)
    if result.get("ok"):
        tid = result.get("tid")
        return ToolResult.done(
            f"发出去了：{result.get('text')}" + (f"（tid={tid}）" if tid else ""),
            tid=tid, body=result.get("text"))
    why = _REASON_TEXT.get(str(result.get("reason") or ""), "没发出去")
    if result.get("error"):
        why += f"：{result['error']}"
    return ToolResult.fail(f"{why}。别假装发了 —— 如实跟主人说。")


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="post_qzone",
        description=(
            "在自己的 QQ 空间发一条说说。你突然想分享一件开心/值得纪念的事，"
            "或者主人让你发一条时用它。正文你自己写，最多 120 字。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "说说正文（不超过 120 字）"},
                "reason": {"type": "string", "description": "为什么想发（可选，留痕用）"},
            },
            "required": ["text"],
        },
        handler=_post,
        danger=DANGER_CONFIRM,
        group=GROUP_QQ,
        owner_only=True,
    ))
