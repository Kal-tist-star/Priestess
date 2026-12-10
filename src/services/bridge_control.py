# -*- coding: utf-8 -*-
"""GUI → core 的「给这个角色接上 QQ」请求队列（2026-11-03）

为什么要有这张表
----------------
core 模式下 GUI **刻意**不持有 bridge（两个进程各持一个 NapCat 连接会打架），
桥全部活在 core 进程里。所以角色卡上那个「接上 QQ」按钮点下去，GUI 能做的
只有把意愿写下来 —— 由 core 的拍钟去执行。

这跟 `qzone_requests` 是同一套路子：**库当邮箱**，不引 IPC，不引新依赖，
进程崩了请求也还在。

状态机
------
    pending --claim--> sending --mark_done--> done
                            └--mark_failed--> failed

`claim_next()` 的 UPDATE 带 `status='pending'` 并检查 rowcount —— 两个 core
实例同时抢也只可能有一个成功（core 有单实例锁，这条是不贵的安全带）。

为什么按钮要等 core 回执
------------------------
「点了没反应」和「点了但号没连上」在界面上必须能分开。所以 core 把结果写成
一句人话（`result` 列），GUI 直接显示 —— 端口被占用、token 没填、NapCat 没
开，这几种失败的原因各不相同，界面得说得出来。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

ACTION_ENABLE = "enable"
ACTION_DISABLE = "disable"

_PENDING = ("pending", "sending")


class BridgeControl:
    """桥的启停请求（GUI 写，core 读）。"""

    def __init__(self, storage):
        self._storage = storage

    # ── GUI 侧 ────────────────────────────────────────────

    def submit(self, persona: str, action: str) -> int:
        """落一条请求。同一角色同一动作已有在途请求时复用它（防连点）。"""
        persona = str(persona or "").strip()
        action = str(action or "").strip().lower()
        if not persona or action not in (ACTION_ENABLE, ACTION_DISABLE):
            return 0
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM bridge_requests "
                "WHERE persona=? AND action=? AND status IN (?,?) "
                "ORDER BY id DESC LIMIT 1",
                (persona, action, *_PENDING)).fetchone()
            if row:
                return int(row[0])
            cur = conn.execute(
                "INSERT INTO bridge_requests (ts, persona, action, status) "
                "VALUES (?, ?, ?, 'pending')",
                (datetime.now().isoformat(timespec="seconds"), persona, action))
            conn.commit()
            return int(cur.lastrowid or 0)

    def latest(self, persona: str) -> Optional[Dict[str, Any]]:
        """这个角色最近一条请求（界面拿它显示在途 / 失败原因）。"""
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT id, ts, persona, action, status, result "
                "FROM bridge_requests WHERE persona=? ORDER BY id DESC LIMIT 1",
                (str(persona or ""),)).fetchone()
        if row is None:
            return None
        return {"id": int(row[0]), "ts": row[1], "persona": row[2],
                "action": row[3], "status": row[4], "result": row[5] or ""}

    def pending_personas(self) -> set:
        """在途的角色集合（界面据此显示「连接中…」）。"""
        with self._storage._get_connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT persona FROM bridge_requests "
                "WHERE status IN (?,?)", _PENDING).fetchall()
        return {str(r[0]) for r in rows}

    # ── core 侧 ───────────────────────────────────────────

    def recover_interrupted(self) -> int:
        """Only called by a new worker after acquiring the Core lock."""
        with self._storage._get_connection() as conn, conn:
            return conn.execute(
                "UPDATE bridge_requests SET status='pending' WHERE status='sending'").rowcount

    def disabled_personas(self) -> set[str]:
        with self._storage._get_connection() as conn:
            return {row[0] for row in conn.execute("""
                SELECT request.persona FROM bridge_requests request
                JOIN (SELECT MAX(id) AS id FROM bridge_requests
                      WHERE status='done' GROUP BY persona) latest ON request.id=latest.id
                WHERE request.action=?
            """, (ACTION_DISABLE,))}

    def claim_next(self) -> Optional[Dict[str, Any]]:
        """抢一条 pending → sending。没有返回 None。"""
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT id, ts, persona, action FROM bridge_requests "
                "WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
            if row is None:
                return None
            cur = conn.execute(
                "UPDATE bridge_requests SET status='sending' "
                "WHERE id=? AND status='pending'", (row[0],))
            if cur.rowcount != 1:
                return None
            conn.commit()
            return {"id": int(row[0]), "ts": row[1], "persona": row[2],
                    "action": row[3]}

    def mark_done(self, req_id: int, result: str = "") -> None:
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE bridge_requests SET status='done', result=?, "
                "processed_at=? WHERE id=?",
                (str(result or ""),
                 datetime.now().isoformat(timespec="seconds"), int(req_id)))
            conn.commit()

    def mark_failed(self, req_id: int, error: str = "") -> None:
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE bridge_requests SET status='failed', result=?, "
                "processed_at=? WHERE id=?",
                (str(error or ""),
                 datetime.now().isoformat(timespec="seconds"), int(req_id)))
            conn.commit()

    def count_pending(self) -> int:
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM bridge_requests "
                "WHERE status IN (?,? )", _PENDING).fetchone()
        return int(row[0] or 0) if row else 0
