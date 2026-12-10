# -*- coding: utf-8 -*-
"""群资料查询（2026-12-10）

只做**读**：群名、人数、谁在群里、谁是管理。禁言/踢人/改群名片这些
写给别的批 —— 它们是不可逆操作，要单独的权限设计与确认流，不能顺手
塞进一个「看看群里有几个人」的工具里。

三个容易答错的地方钉在这里：

1. **群号不猜**。`contact_id` 是 `qq:group:456:789`，只有第二段是
   `group` 时第三段才是群号。私聊里调这个工具不是"猜一个群"，是直接说
   这里没有群。
2. **bridge 可能是 None**。GUI 里没连 NapCat 时工具表照样在，但这工具
   必须说"桥没连上"，而不是装作查到了空群。
3. **成员列表可能很长**。默认只给 30 个，并且按 群主→管理→成员 排序，
   别让一个 500 人群把工具返回撑爆。

隐私口径：群成员昵称只在**当前群**的上下文里念，不进长期记忆
（那是 `remember_about_me` 的边界，这里不碰）。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .spec import DANGER_SAFE, GROUP_QQ, ToolContext, ToolResult, ToolSpec

_ROLE_ORDER = {"owner": 0, "admin": 1, "member": 2}
_ROLE_CN = {"owner": "群主", "admin": "管理员", "member": "成员"}


def _group_id(ctx: ToolContext) -> str:
    parts = str(ctx.contact_id or "").split(":")
    if len(parts) >= 3 and parts[0] == "qq" and parts[1] == "group":
        return parts[2].strip()
    return ""


def _display(member: Dict[str, Any]) -> str:
    card = str(member.get("card") or "").strip()
    nick = str(member.get("nickname") or "").strip()
    return card or nick or str(member.get("user_id", "?"))


async def _group_info(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    gid = _group_id(ctx)
    if not gid:
        return ToolResult.fail("这不是群聊，群资料只能在群里问。")
    bridge = ctx.bridge
    if bridge is None or not hasattr(bridge, "call_action"):
        return ToolResult.fail("QQ 桥没连上，现在看不到群资料。")
    action = str(args.get("action") or "summary").strip().lower()

    if action == "summary":
        try:
            info = await bridge.call_action("get_group_info", {"group_id": int(gid)},
                                            timeout=10.0)
        except Exception as exc:                    # noqa: BLE001
            return ToolResult.fail(f"拿不到群资料（{exc}），可能没权限。")
        if not isinstance(info, dict):
            return ToolResult.fail("群资料格式不对，先不猜了。")
        name = info.get("group_name") or gid
        cur = info.get("member_count")
        cap = info.get("max_member_count")
        line = f"群 {name}（{gid}）"
        if cur is not None:
            line += f"，{cur} 人" + (f" / 上限 {cap}" if cap else "")
        return ToolResult.done(line, audit_text="group_info summary")

    if action in ("members", "list"):
        try:
            rows = await bridge.call_action("get_group_member_list",
                                            {"group_id": int(gid)}, timeout=15.0)
        except Exception as exc:                    # noqa: BLE001
            return ToolResult.fail(f"拿不到成员列表（{exc}），可能没权限。")
        if not isinstance(rows, list) or not rows:
            return ToolResult.fail("成员列表是空的，这不正常，先不猜。")
        try:
            limit = max(1, min(100, int(args.get("limit") or 30)))
        except (TypeError, ValueError):
            limit = 30
        members: List[Dict[str, Any]] = [m for m in rows if isinstance(m, dict)]
        members.sort(key=lambda m: (_ROLE_ORDER.get(str(m.get("role")), 9),
                                    str(m.get("nickname") or "")))
        heads = [m for m in members if str(m.get("role")) in ("owner", "admin")]
        lines = [f"群 {gid} 共 {len(members)} 人"
                 + (f"，{len(heads)} 个管理" if heads else "") + "："]
        for m in members[:limit]:
            role = _ROLE_CN.get(str(m.get("role")), "")
            lines.append(f"  {_display(m)}" + (f"（{role}）" if role else ""))
        if len(members) > limit:
            lines.append(f"  …… 还有 {len(members) - limit} 人没列")
        return ToolResult.done("\n".join(lines), audit_text=f"group_info members {len(members)}")

    if action in ("admins", "admin"):
        try:
            rows = await bridge.call_action("get_group_member_list",
                                            {"group_id": int(gid)}, timeout=15.0)
        except Exception as exc:                    # noqa: BLE001
            return ToolResult.fail(f"拿不到成员列表（{exc}）。")
        heads = [m for m in (rows or [])
                 if isinstance(m, dict) and str(m.get("role")) in ("owner", "admin")]
        if not heads:
            return ToolResult.done("这个群没有群主/管理员信息。", audit_text="group_info admins 0")
        heads.sort(key=lambda m: _ROLE_ORDER.get(str(m.get("role")), 9))
        return ToolResult.done(
            "、".join(f"{_display(m)}（{_ROLE_CN.get(str(m.get('role')), '')}）" for m in heads),
            audit_text=f"group_info admins {len(heads)}")

    return ToolResult.fail("action 只能是 summary / members / admins。")


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="group_info",
        description="查当前群的资料：群名人数、成员列表、谁是群主和管理员。"
        "主人问「这个群多少人」「群主是谁」时用。**只读**，不能禁言/踢人/改名片。",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "members", "admins"],
                           "description": "summary 群名人数 / members 成员列表 / admins 只要管理"},
                "limit": {"type": "integer",
                          "description": "members 最多列几个，默认 30，上限 100"},
            },
            "required": ["action"],
        },
        handler=_group_info, danger=DANGER_SAFE, group=GROUP_QQ,
    ))
