# -*- coding: utf-8 -*-
"""定时任务工具 —— 到点让她真的去做一件事（2026-10-27）

和 `remind_me_at` 的区别写在 description 里：提醒只是到点说一句话；这个
会唤醒她、允许用 safe 工具（或按任务显式开 confirm），结果发桌面/主人 QQ。

所有工具 owner-only。`allow_confirm_tools=True` 必须有桌面确认回调
（`ctx.extras["future_task_policy_confirm"]`）；QQ 上没有这个回调，所以只能
建 safe-only 任务。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from ..utils.schedule_time import parse_when
from .spec import (
    DANGER_CONFIRM,
    DANGER_SAFE,
    GROUP_MEMORY,
    ToolContext,
    ToolResult,
    ToolSpec,
)

_REPEATS = ("none", "daily", "weekly", "monthly")


def _svc(ctx: ToolContext):
    cm = ctx.chat_manager
    storage = getattr(cm, "storage", None) if cm is not None else None
    if storage is None:
        return None
    from ..services.future_tasks import FutureTasks
    return FutureTasks(storage)


def _policy_ok(ctx: ToolContext) -> bool:
    hook = ctx.get("future_task_policy_confirm")
    if not callable(hook):
        return False
    try:
        return bool(hook())
    except Exception:
        return False


async def _create(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    svc = _svc(ctx)
    if svc is None:
        return ToolResult.fail("建不了：拿不到任务台账（装配层没给 storage）")
    if not ctx.owner_ok():
        return ToolResult.fail("定时任务只能在主人私聊/桌面里建")

    instruction = str(args.get("instruction") or "").strip()
    title = str(args.get("title") or "").strip() or instruction[:20]
    at_raw = str(args.get("at") or "").strip()
    repeat = str(args.get("repeat") or "none").strip().lower()
    weekdays = args.get("weekdays") or []
    allow_confirm = bool(args.get("allow_confirm_tools"))
    if allow_confirm and not _policy_ok(ctx):
        return ToolResult.fail(
            "这个任务要开 confirm 级工具，需要主人在桌面确认；"
            "QQ 上只能建只用 safe 工具的任务。")

    now = datetime.now()
    at = parse_when(at_raw, now)
    if at is None:
        return ToolResult.fail(
            "时间解析不出来。给具体时刻，例如「2026-10-28 08:00」「明天 8:00」「18:00」")
    try:
        got = svc.create(
            ctx.persona_name, title, instruction, at,
            repeat=repeat, weekdays=[int(x) for x in weekdays
                                     if str(x).strip().isdigit()],
            allow_confirm_tools=allow_confirm, now=now)
    except ValueError as exc:
        return ToolResult.fail(f"没建成：{exc}")

    if got.get("duplicate"):
        return ToolResult.done(
            f"这条已经排着了（{got['run_at']}｜{got['title']}），不用再建。",
            audit_text=f"future_task_dup={got['id']}")
    tail = "，允许 confirm 工具" if allow_confirm else "，只用 safe 工具"
    return ToolResult.done(
        f"排好了：{got['run_at']}（{repeat}{tail}）。到点我会真的去做，结果发给你。",
        audit_text=f"future_task_create={got['id']} at={got['run_at']}",
        task_id=got["id"])


async def _list(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    svc = _svc(ctx)
    if svc is None:
        return ToolResult.fail("看不到：拿不到任务台账")
    include = bool(args.get("include_finished"))
    limit = int(args.get("limit") or 20)
    rows = svc.list_for(ctx.persona_name, include_finished=include,
                        limit=max(1, min(limit, 50)))
    if not rows:
        return ToolResult.done("手上没有定时任务。", audit_text="future_tasks=0")
    lines = []
    for t in rows:
        runs = svc.runs_for(t["id"], limit=1)
        last = ""
        if runs:
            r = runs[0]
            last = (r.get("output") or r.get("error") or "")[:40]
        lines.append(f"- {t['id']}｜{t['run_at']}｜{t['title']}｜"
                     f"{t['schedule_kind']}｜{t['status']}"
                     + (f"｜上次：{last}" if last else ""))
    return ToolResult.done("定时任务：\n" + "\n".join(lines),
                           audit_text=f"future_tasks={len(rows)}")


async def _cancel(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    svc = _svc(ctx)
    if svc is None:
        return ToolResult.fail("撤不了：拿不到任务台账")
    task_id = str(args.get("id") or "").strip()
    if not task_id:
        return ToolResult.fail("要撤哪条？给 id（future_task_list 能看到）")
    if svc.cancel(task_id, ctx.persona_name):
        return ToolResult.done(f"撤掉了 {task_id}。", audit_text=f"future_task_cancel={task_id}")
    task = svc.get(task_id)
    if task is None:
        return ToolResult.fail(f"没找到任务 {task_id}")
    return ToolResult.fail(f"{task_id} 现在是 {task['status']}，不是 waiting，撤不了")


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="future_task_create",
        description=(
            "让未来的某个时刻，你真的去做一件事（不是只说一句提醒）：到点会带着你的"
            "工具去执行 instruction，再把结果发给主人。主人说「明天八点查一下…」"
            "「每周一整理…」时用它；只是到点喊一声用 remind_me_at。"
        ),
        parameters={"type": "object", "properties": {
            "instruction": {"type": "string",
                            "description": "到点要做的事（5-2000 字，写清目标和完成标准）"},
            "at": {"type": "string",
                   "description": "什么时候执行，例如「2026-10-28 08:00」「明天 8:00」「18:00」"},
            "title": {"type": "string", "description": "任务标题（可选，≤60 字）"},
            "repeat": {"type": "string", "enum": list(_REPEATS),
                       "description": "none 一次 / daily 每天 / weekly 每周 / monthly 每月"},
            "weekdays": {"type": "array", "items": {"type": "integer"},
                         "description": "weekly 时用，1=周一…7=周日"},
            "allow_confirm_tools": {"type": "boolean",
                                    "description": "允许使用 confirm 级工具（需桌面确认；destructive 永远不许）"},
        }, "required": ["instruction", "at"]},
        handler=_create, danger=DANGER_CONFIRM, group=GROUP_MEMORY,
        entries=("chat", "qq"), owner_only=True))
    reg.register(ToolSpec(
        name="future_task_list",
        description="看看手上还有哪些定时任务、下次什么时候、上次结果是什么。",
        parameters={"type": "object", "properties": {
            "include_finished": {"type": "boolean",
                                 "description": "是否包含已完成/失败/取消的任务"},
            "limit": {"type": "integer", "description": "最多几条（默认 20）"},
        }, "required": []},
        handler=_list, danger=DANGER_SAFE, group=GROUP_MEMORY,
        entries=("chat", "qq"), owner_only=True))
    reg.register(ToolSpec(
        name="future_task_cancel",
        description="撤掉一条还没执行的定时任务（给 id）。主人说「那个定时任务取消掉」时用；正在执行/已完成的不撤。",
        parameters={"type": "object", "properties": {
            "id": {"type": "string", "description": "任务 id（future_task_list 能看到）"},
        }, "required": ["id"]},
        handler=_cancel, danger=DANGER_CONFIRM, group=GROUP_MEMORY,
        entries=("chat", "qq"), owner_only=True))
