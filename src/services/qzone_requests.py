# -*- coding: utf-8 -*-
"""GUI(core 模式) → core 的发说说请求队列（2026-10-27）

唯一的跨进程交接：core 模式下 GUI 没有 bridge（这是刻意的，避免两个进程
各持一个 NapCat 连接），而 `post_qzone` 工具是她**在对话里**触发的。工具
只把请求写进 `qzone_requests`，core 的 30 秒拍钟取走、用真正的 bridge 发。

状态机
------
    pending --claim--> sending --mark_sent--> sent
                          └----mark_failed--> failed

`claim_next()` 的 UPDATE 带 `status='pending'` 条件并检查 rowcount —— 两个
core 实例同时抢也只可能有一个成功（虽然 core 有单实例锁，这条是不贵的安全带）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional


class QzoneRequests:
    def __init__(self, storage):
        self._storage = storage

    def submit(self, persona: str, text: str, source: str = "tool") -> int:
        """落一条 pending。同人设同正文已有 pending 时复用那条（防连点两下）。"""
        text = str(text or "").strip()
        if not text:
            return 0
        persona = str(persona or "")
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM qzone_requests "
                "WHERE persona=? AND text=? AND status IN ('pending','sending') "
                "ORDER BY id DESC LIMIT 1", (persona, text)).fetchone()
            if row:
                return int(row[0])
            cur = conn.execute(
                "INSERT INTO qzone_requests (ts, persona, text, source, status) "
                "VALUES (?, ?, ?, ?, 'pending')",
                (datetime.now().isoformat(timespec="seconds"),
                 persona, text, source or "tool"))
            conn.commit()
            return int(cur.lastrowid or 0)

    def claim_next(self, persona: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """抢一条 pending → sending。没有返回 None。"""
        where = "status='pending'"
        params: list = []
        if persona:
            where += " AND persona=?"
            params.append(str(persona))
        with self._storage._get_connection() as conn:
            row = conn.execute(
                f"SELECT id, ts, persona, text, source FROM qzone_requests "
                f"WHERE {where} ORDER BY id LIMIT 1", tuple(params)).fetchone()
            if row is None:
                return None
            cur = conn.execute(
                "UPDATE qzone_requests SET status='sending' "
                "WHERE id=? AND status='pending'", (row[0],))
            if cur.rowcount != 1:
                return None
            conn.commit()
            return {"id": int(row[0]), "ts": row[1], "persona": row[2],
                    "text": row[3], "source": row[4]}

    def mark_sent(self, req_id: int, tid=None) -> None:
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE qzone_requests SET status='sent', tid=?, "
                "processed_at=? WHERE id=?",
                (str(tid) if tid is not None else None,
                 datetime.now().isoformat(timespec="seconds"), int(req_id)))
            conn.commit()

    def mark_failed(self, req_id: int, error: str = "") -> None:
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE qzone_requests SET status='failed', error=?, "
                "processed_at=? WHERE id=?",
                (str(error or "")[:500],
                 datetime.now().isoformat(timespec="seconds"), int(req_id)))
            conn.commit()

    def recover_interrupted_sends(self) -> int:
        with self._storage._get_connection() as conn, conn:
            return conn.execute(
                "UPDATE qzone_requests SET status='failed', error=?, processed_at=? WHERE status='sending'",
                ("发布状态未知：Core 在发布时退出，请核对 QQ 空间",
                 datetime.now().isoformat(timespec="seconds"))).rowcount

    def count_pending(self, persona: Optional[str] = None) -> int:
        where = "status IN ('pending','sending')"
        params: list = []
        if persona:
            where += " AND persona=?"
            params.append(str(persona))
        with self._storage._get_connection() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM qzone_requests WHERE {where}",
                tuple(params)).fetchone()
        return int(row[0]) if row else 0
