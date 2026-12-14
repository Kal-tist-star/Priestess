# -*- coding: utf-8 -*-
"""定时任务台账门禁（2026-10-27/28）

FT-1  v6 迁移幂等 + 表存在
FT-2  创建校验 / 去重 / 列表 / 取消
FT-3  两个连接抢同一 run，只有一个成功
FT-4  lease 过期回收；旧 worker 不能 finish
FT-5  一次性完成/失败；重复任务推进下一次
FT-6  桌面/QQ 投递标记
FT-7  任务提示给事实不给台词；结果信封完成/失败各带各的
FT-8  run_due 执行成功收尾 + 周期推进；失败/空产出都算没做成
FT-9  两个 worker 同拍同任务，只有执行方算数（另一路空手）
FT-10 执行器双出口接线（core 拍钟 + QQ drain；GUI 桌面 drain + 回退执行）
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.services import future_tasks
from src.services.future_tasks import (
    FutureTasks,
    RUN_FAILED,
    RUN_QUEUED,
    RUN_RUNNING,
    RUN_SUCCEEDED,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_WAITING,
)
from src.services.storage_service import StorageService

NOW = datetime(2026, 10, 28, 12, 0)


def _tasks(tmp_path, name="chats.db"):
    st = StorageService(db_path=str(tmp_path / name))
    return st, FutureTasks(st)


def _create(ft, *, at=None, repeat="none", persona="银狼"):
    return ft.create(persona, "测试任务", "去查一下天气然后告诉我",
                     at or (NOW + timedelta(minutes=5)), repeat=repeat,
                     now=NOW)


def test_ft1_migration_idempotent(tmp_path):
    st, ft = _tasks(tmp_path)
    with st._get_connection() as conn:
        # 版本号跟着最新迁移走：A2a 的 input 表是 8，S1 的 kind 回填把
        # user_version 推到 9（storage_service._M1_KIND_VERSION）⇒ 使用账本再推到 10。
        # 断言的是「迁移链跑完后的最终版本」，不是某个历史中间值。
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 10
        names = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"future_tasks", "future_task_runs"} <= names
    # 重新打开不炸
    st2 = StorageService(db_path=str(tmp_path / "chats.db"))
    with st2._get_connection() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 10


def test_ft2_create_validate_duplicate_list_cancel(tmp_path):
    _, ft = _tasks(tmp_path)
    with pytest.raises(ValueError):
        _create(ft, at=NOW + timedelta(seconds=10))
    with pytest.raises(ValueError):
        ft.create("银狼", "", "instruction", NOW + timedelta(minutes=5), now=NOW)
    with pytest.raises(ValueError):
        ft.create("银狼", "标题", "x", NOW + timedelta(minutes=5), now=NOW)
    got = _create(ft)
    assert got["status"] == STATUS_WAITING and got["duplicate"] is False
    dup = _create(ft)
    assert dup["id"] == got["id"] and dup["duplicate"] is True
    assert [t["id"] for t in ft.list_for("银狼")] == [got["id"]]
    assert ft.cancel(got["id"], "银狼") is True
    assert ft.get(got["id"])["status"] == STATUS_CANCELLED
    assert ft.cancel(got["id"], "银狼") is False


def test_ft3_claim_is_exclusive(tmp_path):
    st, ft = _tasks(tmp_path)
    task = _create(ft)
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    other = FutureTasks(StorageService(db_path=str(tmp_path / "chats.db")))
    first = ft.claim_due("w1", now=NOW + timedelta(minutes=6))
    second = other.claim_due("w2", now=NOW + timedelta(minutes=6))
    assert first and first["task_id"] == task["id"]
    assert second is None
    with st._get_connection() as conn:
        row = conn.execute("SELECT status, worker FROM future_task_runs WHERE id=?",
                           (first["run_id"],)).fetchone()
    assert row["status"] == RUN_RUNNING and row["worker"] == "w1"


def test_ft4_stale_lease_recovered_and_old_worker_cannot_finish(tmp_path):
    _, ft = _tasks(tmp_path)
    task = _create(ft)
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    first = ft.claim_due("old", now=NOW + timedelta(minutes=6))
    assert ft.recover_stale(now=NOW + timedelta(minutes=20)) == 1
    second = ft.claim_due("new", now=NOW + timedelta(minutes=20))
    assert second and second["run_id"] == first["run_id"]
    assert ft.finish_success(first["run_id"], task["id"], "old",
                             "old", [], now=NOW + timedelta(minutes=21)) is None
    got = ft.finish_success(second["run_id"], task["id"], "new",
                            "new", [], now=NOW + timedelta(minutes=21))
    assert got and got["status"] == STATUS_COMPLETED


def test_ft5_once_and_repeat(tmp_path):
    _, ft = _tasks(tmp_path)
    once = _create(ft)
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    run = ft.claim_due("w", now=NOW + timedelta(minutes=6))
    done = ft.finish_success(run["run_id"], once["id"], "w", "ok", [],
                             now=NOW + timedelta(minutes=6))
    assert done["status"] == STATUS_COMPLETED

    daily = _create(ft, repeat="daily")
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    run = ft.claim_due("w", now=NOW + timedelta(minutes=6))
    nxt = ft.finish_success(run["run_id"], daily["id"], "w", "ok", [],
                            now=NOW + timedelta(minutes=6))
    assert nxt["status"] == STATUS_WAITING
    assert nxt["run_at"] == (NOW + timedelta(days=1, minutes=5)).strftime("%Y-%m-%d %H:%M")

    failed = _create(ft)
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    run = ft.claim_due("w", now=NOW + timedelta(minutes=6))
    bad = ft.finish_failure(run["run_id"], failed["id"], "w", "boom",
                            now=NOW + timedelta(minutes=6))
    assert bad["status"] == STATUS_FAILED and bad["last_error"] == "boom"


def test_ft6_delivery_markers(tmp_path):
    _, ft = _tasks(tmp_path)
    task = _create(ft)
    ft.materialize_due(now=NOW + timedelta(minutes=6))
    run = ft.claim_due("w", now=NOW + timedelta(minutes=6))
    ft.finish_success(run["run_id"], task["id"], "w", "结果", [],
                      now=NOW + timedelta(minutes=6))
    assert [r["id"] for r in ft.pending_desktop()] == [run["run_id"]]
    assert [r["id"] for r in ft.pending_qq()] == [run["run_id"]]
    ft.mark_desktop_delivered(run["run_id"])
    assert ft.pending_desktop() == []
    ft.mark_qq_delivered(run["run_id"])
    assert ft.pending_qq() == []


def test_ft7_prompt_gives_facts_not_script():
    task = {"title": "查天气", "instruction": "查一下北京今天天气然后汇报",
            "run_at": "2026-10-28 11:00", "scheduled_for": "2026-10-28 11:00",
            "persona": "银狼"}
    prompt = future_tasks.build_task_prompt(task, now=NOW)
    assert "查一下北京今天天气然后汇报" in prompt
    assert "2026-10-28 11:00" in prompt
    assert "定时任务" in prompt and "不是聊天" in prompt
    # 迟到必须讲出来（提醒的旧坑：迟到 17 小时也被说成"到点了"）
    late = future_tasks.build_task_prompt(
        {**task, "scheduled_for": "2026-10-28 09:00"}, now=NOW)
    assert "迟到" in late
    # 结果信封：成功带产出、失败带原因，头都不一样
    ok_msg = future_tasks.format_run(
        {"status": RUN_SUCCEEDED, "title": "查天气", "output": "晴，22 度"})
    assert "做完了" in ok_msg and "晴，22 度" in ok_msg
    bad_msg = future_tasks.format_run(
        {"status": RUN_FAILED, "title": "查天气", "error": "引擎全挂"})
    assert "没做成" in bad_msg and "引擎全挂" in bad_msg


def test_ft8_run_due_finishes_reschedules_and_marks_failures(tmp_path):
    st, ft = _tasks(tmp_path)

    async def _ok(t):
        return ("查到了：晴，22 度。", [{"tool": "web_search", "ok": True}])

    once = _create(ft)
    done = asyncio.run(future_tasks.run_due(
        st, _ok, now=NOW + timedelta(minutes=6), worker="w-core"))
    assert [d["id"] for d in done] == [once["id"]]
    assert ft.get(once["id"])["status"] == STATUS_COMPLETED
    runs = ft.runs_for(once["id"])
    assert runs[0]["status"] == RUN_SUCCEEDED
    assert runs[0]["output"] == "查到了：晴，22 度。"

    daily = _create(ft, repeat="daily")
    asyncio.run(future_tasks.run_due(st, _ok, now=NOW + timedelta(minutes=7)))
    got = ft.get(daily["id"])
    assert got["status"] == STATUS_WAITING
    assert got["run_at"] == (NOW + timedelta(days=1, minutes=5)).strftime(
        "%Y-%m-%d %H:%M")

    async def _bad(t):
        raise RuntimeError("provider 不支持工具")

    failed = _create(ft, at=NOW + timedelta(minutes=8))
    asyncio.run(future_tasks.run_due(st, _bad, now=NOW + timedelta(minutes=9)))
    bad = ft.get(failed["id"])
    assert bad["status"] == STATUS_FAILED and "provider" in bad["last_error"]

    async def _empty(t):
        return ("  ", [])

    empty = _create(ft, at=NOW + timedelta(minutes=10))
    asyncio.run(future_tasks.run_due(st, _empty, now=NOW + timedelta(minutes=11)))
    # 空产出 = 没做事。报成功会把"没做成"伪装成"做完了"。
    assert ft.get(empty["id"])["status"] == STATUS_FAILED


def test_ft9_run_due_claim_exclusive_across_workers(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    ft = FutureTasks(st)
    task = _create(ft)
    core_ran, gui_ran = [], []

    def _mk(box):
        async def _exec(t):
            box.append(t["id"])
            return ("ok", [])
        return _exec

    done_core = asyncio.run(future_tasks.run_due(
        st, _mk(core_ran), now=NOW + timedelta(minutes=6), worker="w-core"))
    done_gui = asyncio.run(future_tasks.run_due(
        st, _mk(gui_ran), now=NOW + timedelta(minutes=6), worker="w-gui"))
    assert [d["id"] for d in done_core] == [task["id"]]
    assert done_gui == [] and gui_ran == []


def test_ft10_executor_wired_on_both_exits():
    """执行器必须在两个出口真的接了拍钟——漏接线 = 任务永远不执行。"""
    root = Path(__file__).resolve().parents[1]
    core_src = (root / "src" / "services" / "core_host.py").read_text(
        encoding="utf-8")
    gui_src = (root / "src" / "gui" / "background_wiring.py").read_text(
        encoding="utf-8")
    # core：拍钟注册 + QQ 投递 drain（执行与 QQ 都归 core）
    assert "self.future_task_tick" in core_src
    assert "FUTURE_TASK_TICK_SEC" in core_src
    assert "pending_qq()" in core_src and "mark_qq_delivered" in core_src
    # 后台任务不许退纯文本（那是"没做事报成功"）
    assert "allow_plain_fallback=False" in core_src
    # GUI：桌面 drain + 回退执行 + core 活着时不抢
    assert "_flush_future_task_results" in gui_src
    assert "_run_future_tasks_if_owning" in gui_src
    assert "execute_future_task" in gui_src
    assert "core_running" in gui_src
    # 同一个 kill switch 管两个出口
    assert "PURESIS_FUTURE_TASK" in core_src and "PURESIS_FUTURE_TASK" in gui_src
