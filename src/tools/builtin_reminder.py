# -*- coding: utf-8 -*-
"""她能自己记事了 —— 提醒工具（2026-10-27）

`reminders.py` 那套是「她说完了，后台猜这句话里有没有托付」。它有个结构性
弱点：**判断发生在事后**，而且靠一次抽取把"提醒"从闲聊里认出来。认出错了
没人知道，认漏了主人也不会当场发现 —— 得等到该响的时候没响。

工具层补的是另一条路：她**当面就记**。主人说「六点提醒我吃饭」，她在回复
之前先调 `remind_me_at`，成败立刻反映在她那句话里（"记下了" / "这个时间我
记不住"）。两条路并存不冲突 —— 后台那条留作兜底（她这次没想起来调工具时
仍然能记住），工具这条是主路。

三个设计点
----------
1. **时间解析在工具层，不在模型侧**。模型给 "18:00"、"明天 8:00"、
   "2026-10-27 18:00" 都可能，全会落到这里。解析不出来的时间**宁可拒**，
   也不猜一个 —— 猜出来的时刻在台账里是一颗不会响的哑弹。
2. **创建者要记下来**（`by`）。群聊里谁都能让她设提醒，撤销时就得能问一句
   "这条是你建的吗"。没有这一列，A 能撤掉 B 的提醒而系统毫无记录。
3. **周期提醒走同一张台账**（`repeat` / `weekdays`）。不另开表：它和一次性
   提醒在"到点说一句话"这一步完全同构，分成两张表只会让 `run_due` 写两遍。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .spec import (
    DANGER_CONFIRM,
    GROUP_MEMORY,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

_REPEATS = ("none", "daily", "weekly", "monthly")
_MAX_WHAT = 40
_MAX_AHEAD_DAYS = 400        # 周期提醒要能记一年以上；一次性仍按 reminders 的 30 天
_ONCE_MAX_AHEAD_DAYS = 30

_SLOT = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_DATE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def parse_when(raw: Any, now: datetime) -> Optional[datetime]:
    """把模型给的"什么时候"解析成 datetime；解析不出来返回 None。

    接受的写法（按优先级）：
        "2026-10-27 18:00" / "2026-10-27T18:00"
        "18:00"           今天这个点；已经过了就顺延到明天
        "明天 8:00" / "后天 8:00" / "今天 18:00"
    """
    text = str(raw or "").strip()
    if not text:
        return None

    day: Optional[datetime] = None
    date_m = _DATE.search(text)
    if date_m:
        try:
            day = datetime(int(date_m.group(1)), int(date_m.group(2)),
                           int(date_m.group(3)))
        except ValueError:
            return None
    else:
        if "后天" in text:
            day = now + timedelta(days=2)
        elif "明天" in text or "明早" in text:
            day = now + timedelta(days=1)
        elif "今天" in text or "今晚" in text:
            day = now

    slot_m = _SLOT.search(text)
    hour = minute = None
    if slot_m:
        hour, minute = int(slot_m.group(1)), int(slot_m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        # "晚上八点" 这类中文数字没法可靠转；只在 0-11 且文本里有"晚/下午"时补 12
        if hour < 12 and any(w in text for w in ("晚", "下午", "傍")):
            hour += 12

    if day is None and hour is None:
        return None
    if day is None:
        day = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day < now:
            day = day + timedelta(days=1)
        return day
    if hour is None:
        return day.replace(hour=9, minute=0, second=0, microsecond=0)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _owner_ok(entry: Dict[str, Any], ctx: ToolContext) -> bool:
    """这条能不能由当前说话人撤。

    没有 `by` 的条目（旧数据、后台判定建的）一律放行 —— 那些都是主人自用
    时代留下的，卡住它们只会让"撤不掉"变成新 bug。有 `by` 才比对。
    """
    by = str(entry.get("by") or "")
    if not by:
        return True
    return by == str(ctx.contact_id or "")


async def _remind(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    from ..services import reminders as rm

    persona = ctx.persona_name
    if not persona:
        return ToolResult.fail("不知道该记在谁名下（装配层没给 persona_name）")

    what = str(args.get("what") or "").strip()
    if not what:
        return ToolResult.fail("要提醒什么？把「做什么」说清楚再来一次")
    if len(what) > _MAX_WHAT:
        return ToolResult.fail(f"事情写太长了（{len(what)} 字）。压到 {_MAX_WHAT} 字以内")

    now = datetime.now()
    at = parse_when(args.get("at"), now)
    if at is None:
        return ToolResult.fail(
            "这个时间我解析不出来。给个具体时刻，比如「2026-10-27 18:00」「18:00」「明天 8:00」")

    repeat = str(args.get("repeat") or "none").strip().lower()
    if repeat not in _REPEATS:
        return ToolResult.fail(f"repeat 只能是 {'/'.join(_REPEATS)}")

    weekdays = [int(d) for d in (args.get("weekdays") or [])
                if str(d).strip().isdigit() and 1 <= int(d) <= 7]
    if repeat == "weekly" and not weekdays:
        weekdays = [at.isoweekday()]

    limit_days = _MAX_AHEAD_DAYS if repeat != "none" else _ONCE_MAX_AHEAD_DAYS
    if at < now - timedelta(seconds=60):
        return ToolResult.fail(f"{at:%Y-%m-%d %H:%M} 已经过去了，我没法提醒一件过去的事")
    if at > now + timedelta(days=limit_days):
        return ToolResult.fail(f"{at:%Y-%m-%d %H:%M} 太远了（最多 {limit_days} 天内）")

    items = rm.load(persona)
    # 同一件事同一时刻重复建 = 两次响。先查重，别让她在对话里把提醒建两遍。
    for old in items:
        if (old.get("status") == rm.STATUS_WAITING
                and str(old.get("what") or "") == what
                and str(old.get("at") or "") == at.strftime("%Y-%m-%d %H:%M")):
            return ToolResult.done(
                f"这条已经在记着了（{old.get('at')}｜{what}），不用再建一次",
                id=old.get("id"), duplicate=True)

    entry = rm._new_entry({"at": at, "what": what}, now, "",
                          by=ctx.contact_id, repeat=("" if repeat == "none" else repeat),
                          weekdays=weekdays)
    items.append(entry)
    existing = [r for r in items if r.get("status") == rm.STATUS_WAITING]
    if repeat == "none" and len(existing) > rm._CAP:
        return ToolResult.fail(
            f"手上待提醒的事已经 {len(existing)} 条了（上限 {rm._CAP}），先撤掉几条再记")
    rm._save(persona, items)
    logger.info("工具建提醒: [%s] %s => %s", persona, at.strftime("%Y-%m-%d %H:%M"), what)

    when = at.strftime("%Y-%m-%d %H:%M")
    cycle = "" if repeat == "none" else f"，{'每' + {'daily': '天', 'weekly': '周', 'monthly': '月'}[repeat]}"
    return ToolResult.done(f"记下了：{when}{cycle} —— {what}", id=entry["id"], at=when)


async def _list(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    from ..services import reminders as rm

    items = [r for r in rm.load(ctx.persona_name)
             if r.get("status") == rm.STATUS_WAITING]
    if not items:
        return ToolResult.done("手上没有待提醒的事", count=0)
    items.sort(key=lambda r: str(r.get("at") or ""))
    lines = []
    for r in items[:20]:
        repeat = str(r.get("repeat") or "")
        tag = f"（每{'天' if repeat == 'daily' else '周' if repeat == 'weekly' else '月'}）" if repeat else ""
        lines.append(f"- {r.get('at')}{tag}｜{r.get('what')}｜id={r.get('id')}")
    more = f"\n（还有 {len(items) - 20} 条）" if len(items) > 20 else ""
    return ToolResult.done("待提醒：\n" + "\n".join(lines) + more, count=len(items))


async def _cancel(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    from ..services import reminders as rm

    rid = str(args.get("id") or "").strip()
    what = str(args.get("what") or "").strip()
    if not rid and not what:
        return ToolResult.fail("要撤哪一条？给 id 或者事情的关键词")

    items = rm.load(ctx.persona_name)
    hits: List[Dict[str, Any]] = []
    for r in items:
        if r.get("status") != rm.STATUS_WAITING:
            continue
        if rid:
            if str(r.get("id") or "") == rid:
                hits = [r]
                break
        elif what and what in str(r.get("what") or ""):
            hits.append(r)

    if not hits:
        return ToolResult.fail(
            f"没找到这条待提醒（{'id=' + rid if rid else '关键词「' + what + '」'}）。"
            "先用 list_my_reminders 看一眼手上有什么")

    denied = [r for r in hits if not _owner_ok(r, ctx)]
    if denied and len(denied) == len(hits):
        by = str(denied[0].get("by") or "")
        return ToolResult.fail(f"这条是 {by} 让我记的，得他自己撤")

    changed = 0
    for r in hits:
        if r in denied:
            continue
        r["status"] = rm.STATUS_CANCELLED
        r["note"] = "主人让撤的" if not ctx.contact_id else f"{ctx.contact_id} 让撤的"
        changed += 1
    if changed:
        rm._save(ctx.persona_name, items)
    return ToolResult.done(f"撤掉了 {changed} 条", changed=changed)


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="remind_me_at",
        description=(
            "给主人设一个到点提醒。主人说「几点提醒我做什么」时，先调这个把事记下来，"
            "再在回复里说已经记好。也能设周期提醒（每天/每周/每月）。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "what": {"type": "string", "description": "要提醒的具体事情（不超过 40 字）"},
                "at": {"type": "string",
                       "description": "什么时候提醒，例如「2026-10-27 18:00」「18:00」「明天 8:00」"},
                "repeat": {"type": "string", "enum": list(_REPEATS),
                           "description": "周期：none 只提醒一次，daily 每天，weekly 每周，monthly 每月"},
                "weekdays": {"type": "array", "items": {"type": "integer"},
                             "description": "repeat=weekly 时用，1=周一 … 7=周日；不填就用 at 那天的星期"},
            },
            "required": ["what", "at"],
        },
        handler=_remind,
        danger=DANGER_CONFIRM,
        group=GROUP_MEMORY,
    ))
    reg.register(ToolSpec(
        name="list_my_reminders",
        description="看看手上还有哪些没到点的提醒。主人问「我还有什么要做的」时用。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_list,
        danger=DANGER_CONFIRM,
        group=GROUP_MEMORY,
    ))
    reg.register(ToolSpec(
        name="cancel_reminder",
        description="撤掉一条还没响的提醒。给 id 或者事情的关键词。",
        parameters={
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "条目的 id（list_my_reminders 能看到）"},
                "what": {"type": "string", "description": "事情关键词，按包含匹配"},
            },
            "required": [],
        },
        handler=_cancel,
        danger=DANGER_CONFIRM,
        group=GROUP_MEMORY,
    ))
