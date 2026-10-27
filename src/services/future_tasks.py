# -*- coding: utf-8 -*-
"""定时任务 —— 到点让她真的去做一件事（2026-10-27）

和提醒的分工：

* 提醒 = 到点说一句话（≤40 字，不调工具）；
* 定时任务 = 到点唤醒她，给一段 instruction，允许用 safe 工具（或按任务
  显式开 confirm），最后把结果发回桌面/主人 QQ。

存储用 SQLite（`future_tasks` / `future_task_runs`），因为要跨 GUI/core
claim、要 lease、要运行历史和投递标记。claim 用 `BEGIN IMMEDIATE` + 条件
UPDATE；同一 `(task_id, scheduled_for)` 只会有一行 run。
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from ..utils.schedule_time import STAMP, next_occurrence, parse_stamp

logger = logging.getLogger(__name__)

STATUS_WAITING = "waiting"
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"
STATUS_FAILED = "failed"

RUN_QUEUED = "queued"
RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_FAILED = "failed"
RUN_SKIPPED = "skipped"
RUN_CANCELLED = "cancelled"

_KINDS = ("once", "daily", "weekly", "monthly")
_MAX_ACTIVE = 20
_MAX_AHEAD_DAYS = 365
_MIN_LEAD_SEC = 60
_MAX_INSTR = 2000
_MAX_TITLE = 60
_LEASE_SEC = 240
_MAX_ATTEMPTS = 3


def _now_stamp(now: Optional[datetime] = None) -> str:
    return (now or datetime.now()).strftime(STAMP)


def _json_load(raw, default):
    try:
        value = json.loads(raw or "")
        return value if isinstance(value, type(default)) else default
    except Exception:
        return default


def _row(row) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


class FutureTasks:
    def __init__(self, storage):
        self._storage = storage

    # ── 创建/查询/取消 ──────────────────────────────────────

    def create(self, persona: str, title: str, instruction: str,
               at: datetime, *, repeat: str = "none",
               weekdays: Sequence[int] = (), allow_confirm_tools: bool = False,
               now: Optional[datetime] = None) -> Dict[str, Any]:
        now = now or datetime.now()
        persona = str(persona or "").strip()
        title = str(title or "").strip()
        instruction = str(instruction or "").strip()
        kind = (repeat or "none").strip().lower()
        if kind == "none":
            kind = "once"
        if not persona:
            raise ValueError("缺少 persona")
        if not title or len(title) > _MAX_TITLE:
            raise ValueError(f"标题要 1-{_MAX_TITLE} 字")
        if len(instruction) < 5 or len(instruction) > _MAX_INSTR:
            raise ValueError(f"任务内容要 5-{_MAX_INSTR} 字")
        if kind not in _KINDS:
            raise ValueError(f"repeat 只能是 {'/'.join(_KINDS)}")
        if at < now + timedelta(seconds=_MIN_LEAD_SEC):
            raise ValueError("时间太近：至少提前 1 分钟")
        if at > now + timedelta(days=_MAX_AHEAD_DAYS):
            raise ValueError(f"时间太远（最多 {_MAX_AHEAD_DAYS} 天）")
        wd = sorted({int(d) for d in (weekdays or []) if 1 <= int(d) <= 7})
        if kind == "weekly" and not wd:
            wd = [at.isoweekday()]
        run_at = at.strftime(STAMP)
        with self._storage._get_connection() as conn:
            active = conn.execute(
                "SELECT COUNT(*) FROM future_tasks WHERE persona=? AND status=?",
                (persona, STATUS_WAITING)).fetchone()[0]
            if int(active) >= _MAX_ACTIVE:
                raise ValueError(f"待执行任务已经 {active} 条（上限 {_MAX_ACTIVE}）")
            dup = conn.execute(
                "SELECT * FROM future_tasks WHERE persona=? AND instruction=? "
                "AND run_at=? AND schedule_kind=? AND status=? LIMIT 1",
                (persona, instruction, run_at, kind, STATUS_WAITING)).fetchone()
            if dup:
                return {**_row(dup), "duplicate": True}
            task_id = f"ft-{now:%Y%m%d%H%M}-{uuid.uuid4().hex[:4]}"
            stamp = now.strftime(STAMP)
            conn.execute("""
                INSERT INTO future_tasks
                    (id, persona, title, instruction, schedule_kind, run_at,
                     weekdays, status, allow_confirm_tools, catch_up,
                     created_at, updated_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'run_once', ?, ?, '{}')
            """, (task_id, persona, title, instruction, kind, run_at,
                  json.dumps(wd, ensure_ascii=False), STATUS_WAITING,
                  1 if allow_confirm_tools else 0, stamp, stamp))
            conn.commit()
            return {**_row(conn.execute(
                "SELECT * FROM future_tasks WHERE id=?", (task_id,)).fetchone()),
                "duplicate": False}

    def get(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._storage._get_connection() as conn:
            row = conn.execute("SELECT * FROM future_tasks WHERE id=?",
                               (str(task_id),)).fetchone()
        return _row(row) if row else None

    def list_for(self, persona: str, include_finished: bool = False,
                 limit: int = 20) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM future_tasks WHERE persona=?"
        params: List[Any] = [persona]
        if not include_finished:
            sql += " AND status=?"
            params.append(STATUS_WAITING)
        sql += " ORDER BY run_at, id LIMIT ?"
        params.append(max(1, int(limit)))
        with self._storage._get_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [_row(r) for r in rows]

    def cancel(self, task_id: str, persona: str) -> bool:
        with self._storage._get_connection() as conn:
            cur = conn.execute(
                "UPDATE future_tasks SET status=?, updated_at=? "
                "WHERE id=? AND persona=? AND status=?",
                (STATUS_CANCELLED, _now_stamp(), task_id, persona, STATUS_WAITING))
            if cur.rowcount == 1:
                conn.execute(
                    "UPDATE future_task_runs SET status=?, finished_at=? "
                    "WHERE task_id=? AND status IN (?,?)",
                    (RUN_CANCELLED, _now_stamp(), task_id, RUN_QUEUED, RUN_SKIPPED))
            conn.commit()
            return cur.rowcount == 1

    # ── 到点物化 / claim ────────────────────────────────────

    def materialize_due(self, now: Optional[datetime] = None,
                        limit: int = 20) -> List[int]:
        """把到点的 waiting 任务变成 queued run。返回新建的 run id。"""
        now = now or datetime.now()
        stamp = now.strftime(STAMP)
        out: List[int] = []
        with self._storage._get_connection() as conn:
            rows = conn.execute(
                "SELECT id, run_at, schedule_kind, weekdays FROM future_tasks "
                "WHERE status=? AND run_at<=? ORDER BY run_at LIMIT ?",
                (STATUS_WAITING, stamp, max(1, int(limit)))).fetchall()
            for row in rows:
                cur = conn.execute("""
                    INSERT OR IGNORE INTO future_task_runs
                        (task_id, scheduled_for, status, trigger, created_at)
                    VALUES (?, ?, ?, 'schedule', ?)
                """, (row["id"], row["run_at"], RUN_QUEUED, stamp))
                if cur.rowcount == 1 and cur.lastrowid:
                    out.append(int(cur.lastrowid))
            conn.commit()
        return out

    def claim_due(self, worker: str, now: Optional[datetime] = None
                  ) -> Optional[Dict[str, Any]]:
        """抢一条 queued run → running。返回 task+run 合并 dict。"""
        now = now or datetime.now()
        stamp = now.strftime(STAMP)
        lease = (now + timedelta(seconds=_LEASE_SEC)).strftime(STAMP)
        with self._storage._get_connection() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("""
                    SELECT r.id AS run_id, r.task_id, r.scheduled_for, r.attempt,
                           t.*
                    FROM future_task_runs r
                    JOIN future_tasks t ON t.id = r.task_id
                    WHERE r.status=? AND t.status=?
                    ORDER BY r.scheduled_for, r.id LIMIT 1
                """, (RUN_QUEUED, STATUS_WAITING)).fetchone()
                if row is None:
                    conn.commit()
                    return None
                cur = conn.execute("""
                    UPDATE future_task_runs
                    SET status=?, worker=?, lease_until=?, started_at=?,
                        attempt=attempt+1
                    WHERE id=? AND status=?
                """, (RUN_RUNNING, worker, lease, stamp, row["run_id"], RUN_QUEUED))
                if cur.rowcount != 1:
                    conn.rollback()
                    return None
                conn.commit()
                got = _row(row)
                got["run_id"] = int(row["run_id"])
                got["attempt"] = int(row["attempt"]) + 1
                return got
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise

    def recover_stale(self, now: Optional[datetime] = None) -> int:
        """lease 过期的 running：attempt < max 回 queued；否则 run/task 失败。"""
        now = now or datetime.now()
        stamp = now.strftime(STAMP)
        n = 0
        with self._storage._get_connection() as conn:
            rows = conn.execute("""
                SELECT r.id, r.task_id, r.attempt, t.schedule_kind
                FROM future_task_runs r JOIN future_tasks t ON t.id=r.task_id
                WHERE r.status=? AND r.lease_until IS NOT NULL AND r.lease_until<?
            """, (RUN_RUNNING, stamp)).fetchall()
            for row in rows:
                if int(row["attempt"]) < _MAX_ATTEMPTS:
                    conn.execute("""
                        UPDATE future_task_runs
                        SET status=?, worker=NULL, lease_until=NULL
                        WHERE id=? AND status=?
                    """, (RUN_QUEUED, row["id"], RUN_RUNNING))
                else:
                    conn.execute("""
                        UPDATE future_task_runs SET status=?, finished_at=?
                        WHERE id=? AND status=?
                    """, (RUN_FAILED, stamp, row["id"], RUN_RUNNING))
                    conn.execute("""
                        UPDATE future_tasks SET status=?, last_error=?, updated_at=?
                        WHERE id=?
                    """, (STATUS_FAILED, "lease expired", stamp, row["task_id"]))
                n += 1
            conn.commit()
        return n

    # ── 结束 ────────────────────────────────────────────────

    def finish_success(self, run_id: int, task_id: str, worker: str,
                       output: str, trace: list,
                       now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        now = now or datetime.now()
        stamp = now.strftime(STAMP)
        with self._storage._get_connection() as conn:
            cur = conn.execute("""
                UPDATE future_task_runs SET status=?, finished_at=?, output=?,
                    trace=?, error=''
                WHERE id=? AND status=? AND worker=?
            """, (RUN_SUCCEEDED, stamp, str(output or "")[:4000],
                  json.dumps(trace or [], ensure_ascii=False)[:20000],
                  run_id, RUN_RUNNING, worker))
            if cur.rowcount != 1:
                conn.commit()
                return None
            task = conn.execute("SELECT * FROM future_tasks WHERE id=?",
                                (task_id,)).fetchone()
            if task is None:
                conn.commit()
                return None
            kind = str(task["schedule_kind"])
            if kind == "once":
                conn.execute("""
                    UPDATE future_tasks SET status=?, run_count=run_count+1,
                        last_run_at=?, last_error='', updated_at=?
                    WHERE id=?
                """, (STATUS_COMPLETED, stamp, stamp, task_id))
            else:
                at = parse_stamp(task["run_at"]) or now
                wd = _json_load(task["weekdays"], [])
                nxt = next_occurrence(at, kind, wd)
                while nxt is not None and nxt <= now:
                    nxt = next_occurrence(nxt, kind, wd)
                if nxt is None:
                    conn.execute("""
                        UPDATE future_tasks SET status=?, run_count=run_count+1,
                            last_run_at=?, last_error='', updated_at=?
                        WHERE id=?
                    """, (STATUS_COMPLETED, stamp, stamp, task_id))
                else:
                    conn.execute("""
                        UPDATE future_tasks SET status=?, run_at=?, run_count=run_count+1,
                            last_run_at=?, last_error='', updated_at=?
                        WHERE id=?
                    """, (STATUS_WAITING, nxt.strftime(STAMP), stamp, stamp, task_id))
            conn.commit()
            return self.get(task_id)

    def finish_failure(self, run_id: int, task_id: str, worker: str,
                       error: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        now = now or datetime.now()
        stamp = now.strftime(STAMP)
        with self._storage._get_connection() as conn:
            cur = conn.execute("""
                UPDATE future_task_runs SET status=?, finished_at=?, error=?
                WHERE id=? AND status=? AND worker=?
            """, (RUN_FAILED, stamp, str(error or "")[:2000], run_id,
                  RUN_RUNNING, worker))
            if cur.rowcount != 1:
                conn.commit()
                return None
            task = conn.execute("SELECT * FROM future_tasks WHERE id=?",
                                (task_id,)).fetchone()
            if task is None:
                conn.commit()
                return None
            kind = str(task["schedule_kind"])
            if kind == "once":
                conn.execute("""
                    UPDATE future_tasks SET status=?, last_error=?, updated_at=?
                    WHERE id=?
                """, (STATUS_FAILED, str(error or "")[:500], stamp, task_id))
            else:
                at = parse_stamp(task["run_at"]) or now
                wd = _json_load(task["weekdays"], [])
                nxt = next_occurrence(at, kind, wd)
                while nxt is not None and nxt <= now:
                    nxt = next_occurrence(nxt, kind, wd)
                conn.execute("""
                    UPDATE future_tasks SET status=?, run_at=?, last_error=?,
                        updated_at=? WHERE id=?
                """, (STATUS_WAITING,
                      (nxt or (now + timedelta(days=1))).strftime(STAMP),
                      str(error or "")[:500], stamp, task_id))
            conn.commit()
            return self.get(task_id)

    # ── 投递标记 ────────────────────────────────────────────

    def pending_desktop(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._storage._get_connection() as conn:
            rows = conn.execute("""
                SELECT r.*, t.persona, t.title
                FROM future_task_runs r JOIN future_tasks t ON t.id=r.task_id
                WHERE r.status IN (?,?) AND r.desktop_delivered_at IS NULL
                ORDER BY r.id LIMIT ?
            """, (RUN_SUCCEEDED, RUN_FAILED, max(1, int(limit)))).fetchall()
        return [_row(r) for r in rows]

    def mark_desktop_delivered(self, run_id: int) -> None:
        with self._storage._get_connection() as conn:
            conn.execute("UPDATE future_task_runs SET desktop_delivered_at=? "
                         "WHERE id=?", (_now_stamp(), int(run_id)))
            conn.commit()

    def pending_qq(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._storage._get_connection() as conn:
            rows = conn.execute("""
                SELECT r.*, t.persona, t.title
                FROM future_task_runs r JOIN future_tasks t ON t.id=r.task_id
                WHERE r.status IN (?,?) AND r.qq_delivered_at IS NULL
                ORDER BY r.id LIMIT ?
            """, (RUN_SUCCEEDED, RUN_FAILED, max(1, int(limit)))).fetchall()
        return [_row(r) for r in rows]

    def mark_qq_delivered(self, run_id: int) -> None:
        with self._storage._get_connection() as conn:
            conn.execute("UPDATE future_task_runs SET qq_delivered_at=? "
                         "WHERE id=?", (_now_stamp(), int(run_id)))
            conn.commit()

    def runs_for(self, task_id: str, limit: int = 3) -> List[Dict[str, Any]]:
        with self._storage._get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM future_task_runs WHERE task_id=? AND status IN (?,?) "
                "ORDER BY id DESC LIMIT ?",
                (task_id, RUN_SUCCEEDED, RUN_FAILED,
                 max(1, int(limit)))).fetchall()
        return [_row(r) for r in rows]


# ── 执行器（到点她真的去做）────────────────────────────────

def build_task_prompt(task: Dict[str, Any],
                      now: Optional[datetime] = None) -> str:
    """给她事实，不给她台词（与 reminders.build_speak_prompt 同一口径）。

    只给：这是定时任务不是聊天、原定几点、现在几点、迟到多久、任务原文。
    怎么做、做多少、怎么汇报，由她自己决定。
    """
    now = now or datetime.now()
    at = parse_stamp(task.get("scheduled_for") or task.get("run_at")) or now
    late_s = max(0.0, (now - at).total_seconds())
    lines = [
        f"（这是一个定时任务，不是聊天。你之前答应主人："
        f"{at.strftime(STAMP)} 做下面这件事"
        + (f"，现在已经迟到约 {int(late_s // 60)} 分钟。" if late_s >= 60 else "。") + "）",
    ]
    title = str(task.get("title") or "").strip()
    instruction = str(task.get("instruction") or "").strip()
    if title and title != instruction[:len(title)]:
        lines.append(f"任务名：{title}")
    lines.append(instruction)
    lines.append(
        "手边工具够就直接做；做完给一两句汇报（这段话会原样发给主人）。"
        "做不了就直说卡在哪，不要编造没发生的事。"
    )
    return "\n".join(lines)


def format_run(run: Dict[str, Any]) -> str:
    """把一次运行结果打包成发给主人的一条消息。

    这是投递信封，不是她的话——她的产出在 `output` 里原样带上；包一层
    【定时任务】头是为了让主人知道这不是聊天里冒出来的。
    """
    ok = str(run.get("status") or "") == RUN_SUCCEEDED
    label = "定时任务·做完了" if ok else "定时任务·没做成"
    body = str(run.get("output") or "").strip()
    if not ok and not body:
        body = str(run.get("error") or "").strip()
    title = str(run.get("title") or "").strip()
    head = f"【{label}｜{title}】" if title else f"【{label}】"
    return f"{head}\n{body[:800]}" if body else head


async def run_due(storage, executor: Callable[[Dict[str, Any]],
                                              Awaitable[Tuple[str, list]]],
                  *, now: Optional[datetime] = None, limit: int = 3,
                  worker: str = "") -> List[Dict[str, Any]]:
    """到点的任务真的去做（本批缺的最后一根线）。

    `executor(task) -> (汇报文本, 工具轨迹)` 由调用方装配：core 与 GUI
    回退模式各自接自己的工具循环（G-R4 出口归调用方的同款纪律——本模块
    不 import 任何模型/工具层，测试用假执行器）。两个进程同时拍钟时
    `claim_due` 的 BEGIN IMMEDIATE 保证一条 run 只有一个执行方，抢不到的
    什么都不做，下一拍再见。

    执行异常（含 provider 不支持工具）→ `finish_failure`：run 标失败、
    任务按周期推进或落 failed。**不许静默吞掉**——后台任务把"没做成"
    伪装成"没这回事"，主人就永远等不到那句"没做成"。
    """
    now = now or datetime.now()
    ft = storage if isinstance(storage, FutureTasks) else FutureTasks(storage)
    try:
        ft.recover_stale(now)
        ft.materialize_due(now)
    except Exception as exc:  # noqa: BLE001 —— 排程坏了不炸拍钟
        logger.warning("future_tasks: 排程失败: %s", exc)
        return []
    wid = worker or f"ft-{os.getpid()}"
    done: List[Dict[str, Any]] = []
    for _ in range(max(1, int(limit))):
        try:
            task = ft.claim_due(wid, now=now)
        except Exception as exc:  # noqa: BLE001
            logger.warning("future_tasks: 抢任务失败: %s", exc)
            break
        if not task:
            break
        try:
            text, trace = await executor(task)
            if not str(text or "").strip():
                raise ValueError("执行完没有产出")
            ft.finish_success(task["run_id"], task["id"], wid,
                              str(text), list(trace or []), now=now)
            done.append({**task, "output": str(text)[:4000]})
            logger.info("future_tasks: [%s] 任务「%s」执行完成",
                        task.get("persona"), task.get("title"))
        except Exception as exc:  # noqa: BLE001 —— 一条失败不拖其余
            logger.warning("future_tasks: [%s] 任务「%s」执行失败: %s",
                           task.get("persona"), task.get("title"), exc)
            try:
                ft.finish_failure(task["run_id"], task["id"], wid,
                                  str(exc), now=now)
            except Exception:  # noqa: BLE001
                pass
    return done
