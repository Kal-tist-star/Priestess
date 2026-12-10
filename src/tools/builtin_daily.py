# -*- coding: utf-8 -*-
"""过日子用的四个工具 —— 备忘、账本、生日、签到（2026-12-10）

这四个的共同点是**她得替你记着**，而"记着"最容易出的错不是崩溃，是
记成了别的东西：

- 主人说"明天买牛奶"，进了备忘，第二天问"我让你买什么来着"她得答得上来；
  这条被扔进 `memory`（记事实）或 `reminder`（到点提醒）都会失约 ——
  前者查不出来，后者不响就没了。
- 主人说"中午花了 30"，账本记的是**支出 30**，不是收入，也不能因为
  没写分类就当"其他"计入收入。
- 生日的 `02-29`：非闰年必须落到 `02-28`。四年才响一次等于没记。
- 签到重复点不加数 —— 但也不许报错。

所以每个工具的 description 都写清了「和隔壁那个的区别」，否则模型会在
`memo` / `remind` / `remember` 三个之间随机挑。
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict

from .spec import (
    DANGER_SAFE,
    GROUP_QQ,
    ToolContext,
    ToolResult,
    ToolSpec,
)
from ..services.life_store import LifeStore


def _store(ctx: ToolContext) -> LifeStore:
    # 测试用 `ctx.extras["life_root"]` 指到临时目录，生产走 data_root()/life。
    root = (ctx.extras or {}).get("life_root")
    return LifeStore(ctx.persona_name or "default", root)


def _money(v: float) -> str:
    return f"¥{v:,.2f}"


def _parse_day(raw: Any) -> str:
    """`2026-12-10` / `12-10` / 空 → 规范成 `YYYY-MM-DD` 或空串。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    try:
        if len(s) <= 5:
            s = f"{date.today().year}-{s}"
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


# ── 备忘 ────────────────────────────────────────────────────────────────


async def _memo(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "add").strip().lower()
    store = _store(ctx)

    if action == "add":
        text = str(args.get("text") or "").strip()
        if not text:
            return ToolResult.fail("要记什么？把事说一句就行。")
        due = _parse_day(args.get("due"))
        if str(args.get("due") or "").strip() and not due:
            return ToolResult.fail("日期看不懂，用 2026-12-15 这种写法，或者不填。")
        item = store.add("notes", {"text": text, "due": due, "done": False}, "n")
        tail = f"，到期 {due}" if due else ""
        return ToolResult.done(
            f"记下了：{text}{tail}（编号 {item['id']}）",
            audit_text=f"memo+{item['id']}", id=item["id"],
        )

    if action in ("list", "ls"):
        notes = [n for n in (store.load().get("notes") or []) if not n.get("deleted")]
        todo = [n for n in notes if not n.get("done")]
        done = [n for n in notes if n.get("done")]
        if not notes:
            return ToolResult.done("记的事都是空的。")
        lines = ["还没做的："] if todo else ["没有没做完的了。"]
        for n in todo[:15]:
            due = f"（到期 {n['due']}）" if n.get("due") else ""
            lines.append(f"  [{n['id']}] {n['text']}{due}")
        if len(todo) > 15:
            lines.append(f"  …… 还有 {len(todo) - 15} 条")
        if done:
            lines.append(f"已经做完 {len(done)} 条。")
        return ToolResult.done("\n".join(lines), audit_text=f"memo list {len(todo)}")

    if action in ("done", "finish"):
        ref = str(args.get("id") or args.get("text") or "").strip()
        hit = store.update("notes", ref, done=True)
        if hit is None:
            return ToolResult.fail(f"没找到「{ref}」这条，要不算了？")
        return ToolResult.done(f"「{hit['text']}」划掉了。", audit_text="memo done")

    if action in ("del", "delete"):
        ref = str(args.get("id") or args.get("text") or "").strip()
        hit = store.update("notes", ref, deleted=True)
        if hit is None:
            return ToolResult.fail(f"没找到「{ref}」这条。")
        return ToolResult.done(f"「{hit['text']}」删掉了。", audit_text="memo del",
                               text=hit["text"])

    return ToolResult.fail("action 只能是 add / list / done / del。")


# ── 账本 ────────────────────────────────────────────────────────────────


async def _ledger(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "add").strip().lower()
    store = _store(ctx)

    if action == "add":
        try:
            amount = float(args.get("amount"))
        except (TypeError, ValueError):
            return ToolResult.fail("花了多少？给个数字。")
        if amount <= 0:
            return ToolResult.fail("金额得大于零；花出去的钱记成正数就行，方向由 kind 决定。")
        if amount > 10_000_000:
            return ToolResult.fail("这个数太大了，确认一下是不是多打了个零。")
        kind = "income" if str(args.get("kind") or "").lower() in ("income", "收入", "进账") else "expense"
        day = _parse_day(args.get("date")) or date.today().isoformat()
        item = store.add("ledger", {
            "amount": round(amount, 2), "kind": kind,
            "category": str(args.get("category") or "其他").strip() or "其他",
            "note": str(args.get("note") or "").strip(), "date": day,
        }, "l")
        verb = "收入" if kind == "income" else "支出"
        return ToolResult.done(
            f"记上了：{day} {verb} {_money(item['amount'])}（{item['category']}）。",
            audit_text=f"ledger+{item['id']}", id=item["id"],
        )

    if action in ("summary", "total"):
        period = str(args.get("period") or "today").lower()
        today = date.today()
        if period in ("today", "今天"):
            since, label = today.isoformat(), "今天"
        elif period in ("month", "本月", "这个月"):
            since, label = today.strftime("%Y-%m"), "这个月"
        elif period in ("year", "今年"):
            since, label = today.strftime("%Y"), "今年"
        else:
            since, label = None, "全部"
        s = store.ledger_summary(since)
        if not s["count"]:
            return ToolResult.done(f"{label}还没有记账。", audit_text="ledger summary 0")
        lines = [f"{label}：支出 {_money(s['expense'])}，收入 {_money(s['income'])}，"
                 f"共 {s['count']} 笔。"]
        if s["cats"]:
            top = list(s["cats"].items())[:5]
            lines.append("花在：" + "、".join(f"{k} {_money(v)}" for k, v in top))
        return ToolResult.done("\n".join(lines), audit_text=f"ledger summary {s['count']}")

    if action in ("list", "ls"):
        rows = [r for r in (store.load().get("ledger") or []) if not r.get("deleted")]
        if not rows:
            return ToolResult.done("账本是空的。")
        lines = [f"最近 {min(len(rows), 10)} 笔："]
        for r in rows[-10:][::-1]:
            sign = "+" if r.get("kind") == "income" else "-"
            note = f" {r['note']}" if r.get("note") else ""
            lines.append(f"  {r.get('date','')} {sign}{_money(float(r.get('amount', 0)))}"
                         f" {r.get('category','')}{note}")
        return ToolResult.done("\n".join(lines), audit_text=f"ledger list {len(rows)}")

    if action in ("del", "delete"):
        ref = str(args.get("id") or "").strip()
        hit = store.update("ledger", ref, deleted=True)
        if hit is None:
            return ToolResult.fail("没找到这笔，给 id 更准。")
        return ToolResult.done(
            f"删掉一笔 {_money(float(hit.get('amount', 0)))}（{hit.get('category','')}）。",
            audit_text="ledger del")

    return ToolResult.fail("action 只能是 add / summary / list / del。")


# ── 生日 ────────────────────────────────────────────────────────────────


async def _birthday(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = str(args.get("action") or "add").strip().lower()
    store = _store(ctx)

    if action == "add":
        name = str(args.get("name") or "").strip()
        if not name:
            return ToolResult.fail("是谁的生日？")
        raw = str(args.get("date") or "").strip()
        import re
        m = re.match(r"^(?:(\d{4})-)?(\d{1,2})[-/月](\d{1,2})日?$", raw)
        if not m:
            return ToolResult.fail("日期写成 03-15 这样（月-日）。")
        mo, dd = int(m.group(2)), int(m.group(3))
        if not (1 <= mo <= 12 and 1 <= dd <= 31):
            return ToolResult.fail("月份或日期不对。")
        item = store.add("birthdays", {
            "name": name, "date": f"{mo:02d}-{dd:02d}",
            "note": str(args.get("note") or "").strip(),
        }, "b")
        return ToolResult.done(
            f"记住了：{name}的生日是 {item['date']}。",
            audit_text=f"birthday+{name}", id=item["id"],
        )

    if action in ("upcoming", "next"):
        try:
            days = int(args.get("days") or 30)
        except (TypeError, ValueError):
            days = 30
        days = max(1, min(366, days))
        rows = store.upcoming_birthdays(days)
        if not rows:
            return ToolResult.done(f"{days} 天内没有生日。", audit_text="birthday none")
        lines = []
        for r in rows:
            when = "就是今天" if r["in_days"] == 0 else f"还有 {r['in_days']} 天"
            note = f"（{r['note']}）" if r.get("note") else ""
            lines.append(f"  {r['name']} {r['date']} —— {when}{note}")
        return ToolResult.done("\n".join(lines), audit_text=f"birthday upcoming {len(rows)}",
                               items=rows)

    if action in ("list", "ls"):
        rows = [b for b in (store.load().get("birthdays") or []) if not b.get("deleted")]
        if not rows:
            return ToolResult.done("还没有记任何人的生日。")
        return ToolResult.done(
            "\n".join(f"  {b['name']} {b['date']}"
                      + (f"（{b['note']}）" if b.get("note") else "") for b in rows),
            audit_text=f"birthday list {len(rows)}")

    if action in ("del", "delete"):
        hit = store.update("birthdays", str(args.get("name") or ""), deleted=True)
        if hit is None:
            return ToolResult.fail("没找到这个人。")
        return ToolResult.done(f"删掉 {hit['name']} 的生日记录了。", audit_text="birthday del")

    return ToolResult.fail("action 只能是 add / upcoming / list / del。")


# ── 签到 ────────────────────────────────────────────────────────────────


async def _signin(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    store = _store(ctx)
    info = store.checkin()
    if not info["signed"]:
        return ToolResult.done(
            f"今天已经签过了，连续 {info['streak']} 天，一共 {info['total']} 天。",
            audit_text="signin dup", **info)
    return ToolResult.done(
        f"签到成功 —— 连续第 {info['streak']} 天，累计 {info['total']} 天。",
        audit_text=f"signin {info['streak']}", **info)


# ── 注册 ────────────────────────────────────────────────────────────────


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="memo",
        description="记一条**事**：待办、要买的东西、答应过谁什么。主人说「记一下…」"
        "「别忘了买…」「我让你办的那件事呢」时用。和隔壁的区别："
        "要**到点叫她**用 remind_me_at；要记**关于主人的事实/偏好**（他喜欢什么、"
        "在哪上班）用 remember_about_me。这里是清单。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "done", "del"],
                           "description": "add 记一条 / list 看还有啥没做 / done 划掉 / del 删掉"},
                "text": {"type": "string", "description": "add 时必填：要记的事"},
                "due": {"type": "string", "description": "可选，想哪天之前办完，2026-12-15"},
                "id": {"type": "string", "description": "done/del 时的编号（n1、n2…）"},
            },
            "required": ["action"],
        },
        handler=_memo, danger=DANGER_SAFE, group=GROUP_QQ,
    ))

    reg.register(ToolSpec(
        name="ledger",
        description="记钱。主人说「中午花了 35」「这月花了多少」「发工资了 8000」时用。"
        "金额一律记正数，是花还是赚看 kind。只记和问，不替主人算预算、不给理财建议。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "summary", "list", "del"],
                           "description": "add 记一笔 / summary 看合计 / list 看明细 / del 删"},
                "amount": {"type": "number", "description": "add 时必填：金额（正数）"},
                "kind": {"type": "string", "enum": ["expense", "income"],
                         "description": "支出还是收入，默认 expense"},
                "category": {"type": "string", "description": "分类：吃饭/交通/房租/工资…"},
                "note": {"type": "string", "description": "备注，比如「和谁吃」"},
                "date": {"type": "string", "description": "哪天的账，默认今天"},
                "period": {"type": "string", "enum": ["today", "month", "year", "all"],
                           "description": "summary 的区间，默认 today"},
                "id": {"type": "string", "description": "del 时的编号（l1…）"},
            },
            "required": ["action"],
        },
        handler=_ledger, danger=DANGER_SAFE, group=GROUP_QQ,
    ))

    reg.register(ToolSpec(
        name="birthday",
        description="记生日、查谁快过生日了。主人说「记一下小美 3 月 15 生日」"
        "「最近谁要过生日」时用。只记月和日，年份不重要。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "upcoming", "list", "del"],
                           "description": "add 记生日 / upcoming 看谁快过生日 / list 全看 / del 删"},
                "name": {"type": "string", "description": "add/del 时必填：谁"},
                "date": {"type": "string", "description": "add 时必填：03-15 这样"},
                "note": {"type": "string", "description": "可选备注（喜欢什么、别送什么）"},
                "days": {"type": "integer", "description": "upcoming 看未来几天，默认 30"},
            },
            "required": ["action"],
        },
        handler=_birthday, danger=DANGER_SAFE, group=GROUP_QQ,
    ))

    reg.register(ToolSpec(
        name="signin",
        description="每日签到，记连续天数。主人说「签到」「打卡」「我今天签了吗」时用。"
        "重复签不加数，直接告诉他今天已经签过了。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_signin, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
