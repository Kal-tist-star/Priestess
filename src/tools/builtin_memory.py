# -*- coding: utf-8 -*-
""""记住这件事" — 记忆组工具（2026-10-27）

只有一个工具，克制是故意的。**读**记忆不需要工具 —— 每轮对话 `PromptBuilder`
已经把相关记忆按预算装配进上下文了，再加一个 `recall` 只会让她多调一次相同
的东西，白白烧一拍。

缺的恰恰是**写**：现有的写入全是"事后抽取"（`fact_extractor` 从对话里猜什么
值得记），主人明确说「你记住，我下周三开始不吃辣」时，能不能记下来取决于那
个抽取器认不认得出。工具让她当面就记。

与 `wishlist` / `reminders` 的关系
----------------------------------
- 愿望是**她的**（她想要什么）。
- 提醒是**到点要响的**。
- 这里记的是**关于主人的事实**（偏好 / 习惯 / 忌讳），不带时刻，靠检索命中。

所以三者落不同表、走不同检索，不合并。
"""

from __future__ import annotations

import logging
from typing import Any, Dict

from .spec import DANGER_CONFIRM, GROUP_MEMORY, ToolContext, ToolResult, ToolSpec

logger = logging.getLogger(__name__)

_MAX_FACT = 120
_CATEGORIES = ("人名", "地名", "爱好", "偏好", "事件", "习惯", "食物",
               "娱乐", "健康", "学习", "工作", "感情", "科技", "日常")


async def _remember(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    fact = str(args.get("fact") or "").strip()
    if not fact:
        return ToolResult.fail("要记什么？把这句话说完整")
    if len(fact) > _MAX_FACT:
        return ToolResult.fail(f"太长了（{len(fact)} 字）。用一句话说清，{_MAX_FACT} 字以内")

    storage = ctx.get("storage") or getattr(ctx.chat_manager, "storage", None)
    if storage is None:
        return ToolResult.fail("记忆库没接上（装配层没给 storage），这次记不了")

    category = str(args.get("category") or "").strip()
    if category and category not in _CATEGORIES:
        category = ""

    from ..services.keyword_extractor import extract_keywords, determine_category
    try:
        kw = extract_keywords(fact) or {}
    except Exception:            # 抽取器不该让记事实这件事失败
        logger.debug("关键词抽取失败，退化为无关键词记忆", exc_info=True)
        kw = {}
    keywords = list(kw.get("keywords") or [])
    topics = list(kw.get("topics") or [])
    entities = {k: list(v) for k, v in (kw.get("entities") or {}).items()}
    if not category and entities:
        try:
            category = determine_category(
                {k: set(v) for k, v in entities.items()}, set(topics))
        except Exception:
            logger.debug("分类推断失败，落到 日常", exc_info=True)

    # 归属：这条"关于谁"由入口决定，不由内容推断 —— 与 inbox.contact_id 同源。
    owner_id = None
    if ctx.contact_id:
        owner_id = ctx.contact_id

    try:
        storage.save_memory(
            persona_id=ctx.persona_name,
            user_msg=fact,
            ai_msg="",
            keywords=keywords,
            topics=topics,
            category=category or "日常",
            significance=0.8,      # 当面说的「你记住」，比事后抽取的猜想要重
            entities=entities or None,
            owner_id=owner_id,
        )
    except Exception as exc:
        logger.warning("写记忆失败: %s", exc)
        return ToolResult.fail(f"没记上：{exc}")

    logger.info("工具写记忆: [%s] %s", ctx.persona_name, fact[:40])
    return ToolResult.done(f"记住了：{fact}")


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="remember_about_me",
        description=(
            "把主人明确要你记住的事写进长期记忆（偏好、习惯、忌讳、计划）。"
            "只在他明确说「记住」「别忘」或者给出一个长期设定时用；"
            "闲聊不用记，会自动进对话记忆。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "fact": {"type": "string",
                         "description": "要记住的那句话，主语是主人，例如「下周三开始不吃辣」"},
                "category": {"type": "string", "enum": list(_CATEGORIES),
                             "description": "分类，拿不准给 日常"},
            },
            "required": ["fact"],
        },
        handler=_remember,
        danger=DANGER_CONFIRM,
        group=GROUP_MEMORY,
    ))
