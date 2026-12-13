# -*- coding: utf-8 -*-
""""记住这件事" — 记忆组工具（2026-10-27；2026-10-28 补 search_memory）

**写**只有 `remember_about_me`：现有的写入全是"事后抽取"（fact_extractor
从对话里猜什么值得记），主人明确说「你记住，我下周三开始不吃辣」时，能不
能记下来取决于那个抽取器认不认得出。工具让她当面就记。

**读**为什么 2026-10-28 又加了个 `search_memory`（推翻本文件最初"读不需要
工具"的判断）：注入每轮给的是「主人这句话的相关记忆 top5」——查询词是
**主人的话**。她自己在对话里想翻「上次他说的那个游戏叫什么来着」时，查询
词是**她的问题**，注入永远给不了这个。区别不在数据（同一个库、同一个检索
器），在**谁发起**：注入是被动想起，工具是主动伸手。仍然克制：不给
browse/全列表，只给 search；结果摘要化，不把原文整段塞回去烧 token。

与 `wishlist` / `reminders` 的关系
----------------------------------
- 愿望是**她的**（她想要什么）。
- 提醒是**到点要响的**。
- 这里记的是**关于主人的事实**（偏好 / 习惯 / 忌讳），不带时刻，靠检索命中。

所以三者落不同表、走不同检索，不合并。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict

from .spec import DANGER_CONFIRM, DANGER_SAFE, GROUP_MEMORY, ToolContext, ToolResult, ToolSpec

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
    from ..services.write_gate import WriteGate
    session_meta = getattr(ctx.session, "metadata", None) or {}
    owner_id = ctx.contact_id or session_meta.get("contact_id")
    if not owner_id:
        if ctx.is_group or ctx.is_owner is False:
            return ToolResult.fail("没有明确的联系人，这次没有写入记忆。")
        owner_id = f"owner:{ctx.persona_name}"
    inserted, reason, rid = WriteGate(storage).admit_memory(dict(
        persona_id=ctx.persona_name, user_msg=fact, ai_msg="",
        keywords=keywords, topics=topics, category=category or "日常",
        entities=entities or None,
    ), owner_id, source="remember")
    if not inserted and not (rid is not None and reason in ("duplicate", "merged")):
        if reason in ("daily_cap", "monthly_cap"):
            return ToolResult.fail("记忆配额已满，这次没能记下。")
        return ToolResult.fail("这次没有写入记忆，请稍后再试。")

    return ToolResult.done(f"记住了：{fact}")


def _search_owner_id(ctx: ToolContext):
    """检索归属过滤：与注入（prompt_builder）**同一把尺子**。

    主人路径不传（桌面/主人私聊看全部，与 P1 之前逐字节相同）；别人的
    私聊/群聊只看"关于谁"的——owner_id 必须进 SQL 层，不是拿回来再筛
    （FTS 截断后前置过滤会出现"突然什么都想不起来"）。
    """
    try:
        cc = ctx.chat_manager._current_contact_context(ctx.persona_name)
    except Exception:
        return None
    if cc is not None and not cc.is_owner:
        return cc.owner_id
    return None


def _fmt_hit(r: dict, now) -> str:
    """一条记忆 → 一行人话（与注入段 format_related_memories 同一形状，只短一点）。

    保持 retriever 的相关性排序不重排（分数已含时间衰减，重排会破坏 RRF 语义）。
    """
    from ..utils.relative_time import relative_time_cn
    emo = f"（{r['emotion']}）" if r.get("emotion") and r["emotion"] != "中性" else ""
    cat = f"[{r['category']}]" if r.get("category") and r["category"] != "日常" else ""
    when = relative_time_cn(r.get("timestamp", ""), now=now)
    return (f"- {cat}（{when}）他曾经说：「{(r.get('user_msg') or '')[:60]}」{emo}"
            f"，你回：「{(r.get('ai_msg') or '')[:60]}」")


async def _search(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = str(args.get("query") or "").strip()
    if len(query) < 2:
        return ToolResult.fail("想查什么？说具体点，比如「他上次说的那个游戏」")

    storage = ctx.get("storage") or getattr(ctx.chat_manager, "storage", None)
    if storage is None:
        return ToolResult.fail("记忆库没接上（装配层没给 storage），这次查不了")

    try:
        limit = max(1, min(int(args.get("limit") or 5), 8))
    except (TypeError, ValueError):
        limit = 5

    from ..services.memory_retriever import HybridMemoryRetriever
    from datetime import datetime
    retriever = HybridMemoryRetriever(
        use_semantic=os.environ.get("PURESIS_SEMANTIC", "0") == "1")
    try:
        hits = retriever.retrieve(query, ctx.persona_name, storage,
                                  limit=limit,
                                  owner_id=_search_owner_id(ctx))
    except Exception as exc:
        logger.warning("search_memory 检索失败: %s", exc)
        return ToolResult.fail(f"记忆库暂时翻不动：{exc}")

    if not hits:
        return ToolResult.done("没翻到相关的记忆。",
                               audit_text="memory_search=0")
    lines = [_fmt_hit(h, datetime.now()) for h in hits]
    return ToolResult.done(
        "翻到了，按印象深浅排的：\n" + "\n".join(lines),
        audit_text=f"memory_search={len(lines)}")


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
    reg.register(ToolSpec(
        name="search_memory",
        description=(
            "主动翻你自己的长期记忆——「他上次说的那个游戏叫什么来着」"
            "「他之前是不是提过怕狗」这类你想起一半的事。和对话里自动想起"
            "的不是一回事：这是你自己伸手去查。查不到就直说没查到，别编。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "想查的事，用具体的词，例如「怕狗」「那个游戏」"},
                "limit": {"type": "integer",
                          "description": "最多翻几条（默认 5，最多 8）"},
            },
            "required": ["query"],
        },
        handler=_search,
        danger=DANGER_SAFE,
        group=GROUP_MEMORY,
    ))
