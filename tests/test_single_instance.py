# -*- coding: utf-8 -*-
"""单实例锁门禁（2026-10-24）。

锁逻辑是从 `main.py::main_async` 抽出来的（`src/utils/single_instance.py`）。
抽之前的原实现**零测试**，而它错起来全是静默的 —— 这份测试专门钉住两条
曾经真实存在的 bug：

1. 退出时遍历全部候选路径 unlink，把别的实例的锁一起删掉 = 单实例失效；
2. 只用 PID 判活，Windows 复用 PID 后新实例永远起不来。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from src.utils import single_instance as si
from src.utils.single_instance import (
    InstanceLock,
    LOCK_NAME,
    default_candidates,
)


@pytest.fixture()
def roots(tmp_path):
    """三个候选路径，全部在 tmp 下，互不干扰。"""
    return [tmp_path / "a" / LOCK_NAME,
            tmp_path / "b" / LOCK_NAME,
            tmp_path / "c" / LOCK_NAME]


# ── 基本语义 ─────────────────────────────────────────────────────

def test_first_instance_takes_first_candidate(roots):
    lock = InstanceLock(roots)
    assert lock.acquire() is True
    assert lock.acquired == roots[0]
    assert lock.degraded is False
    assert lock.other_running is False
    assert roots[0].exists()
    # 锁文件里至少有 PID
    assert str(os.getpid()) == roots[0].read_text().split()[0]
    lock.release()


def test_second_instance_refuses_while_first_alive(roots):
    first = InstanceLock(roots)
    assert first.acquire() is True

    second = InstanceLock(roots)
    assert second.acquire() is False
    assert second.other_running is True
    assert second.acquired is None
    first.release()


def test_release_only_removes_its_own_lock(roots):
    """BUG 1 回归：退出不能删别人的锁。

    构造：A 拿候选[0]，B 因为 [0] 被占只能拿候选[1]。A 退出时如果遍历全部
    候选删，就会连 B 的锁一起删掉，第三个实例于是又能起来。
    """
    a = InstanceLock(roots)
    assert a.acquire() is True
    assert a.acquired == roots[0]

    # 真实的第二实例：A 占着候选[0]，B 的候选列表里没有[0]（例如工作目录不同），
    # 于是 B 合法地拿到了候选[1]。两个实例各持一把锁。
    b = InstanceLock([roots[1]])
    assert b.acquire() is True
    assert b.acquired == roots[1]

    a.release()
    assert not roots[0].exists()
    assert roots[1].exists(), "A 退出时把别人的锁删了 —— 单实例会失效"
    b.release()


def test_release_is_idempotent(roots):
    lock = InstanceLock(roots)
    lock.acquire()
    lock.release()
    lock.release()            # 第二次不该炸
    assert not roots[0].exists()


def test_release_does_not_remove_lock_taken_over_by_others(roots):
    """锁文件里的 PID 已经不是自己 → 说明被别人接管了，不该动。"""
    lock = InstanceLock(roots)
    lock.acquire()
    roots[0].write_text("999999 0.000", encoding="utf-8")
    lock.release()
    assert roots[0].exists()
    roots[0].unlink()


# ── 僵尸锁 ───────────────────────────────────────────────────────

def test_dead_pid_lock_is_reclaimed(roots):
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    # 999999 基本不可能存在；不依赖平台的话把它当死进程即可
    roots[0].write_text("999999", encoding="utf-8")
    lock = InstanceLock(roots)
    assert lock.acquire() is True
    assert lock.acquired == roots[0]
    assert lock.acquired.read_text().split()[0] == str(os.getpid())
    lock.release()


def test_empty_lock_file_is_reclaimed(roots):
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    roots[0].write_text("", encoding="utf-8")
    lock = InstanceLock(roots)
    assert lock.acquire() is True
    assert lock.acquired == roots[0]
    lock.release()


def test_garbage_lock_file_is_reclaimed(roots):
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    roots[0].write_text("not-a-pid", encoding="utf-8")
    lock = InstanceLock(roots)
    assert lock.acquire() is True
    lock.release()


def test_pid_reuse_is_detected_by_start_time(roots, monkeypatch):
    """BUG 2 回归：PID 活着但创建时间对不上 = 僵尸锁，必须能收回。

    原实现只看 `OpenProcess` 成功与否，PID 被别家进程复用了就永远起不来。
    """
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    # 记一个活进程 PID，但把创建时间写成明显不符的值
    roots[0].write_text(f"{os.getpid()} 1.000", encoding="utf-8")
    monkeypatch.setattr(si, "_alive", lambda pid: True)
    monkeypatch.setattr(si, "_process_start_time", lambda pid: 999999.0)

    lock = InstanceLock(roots)
    assert lock.acquire() is True, "PID 被复用时应该能收回僵尸锁"
    assert lock.acquired == roots[0]
    lock.release()


def test_matching_start_time_still_counts_as_alive(roots, monkeypatch):
    """反向：创建时间对得上就必须真拦下，不能一律当僵尸。"""
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    roots[0].write_text(f"{os.getpid()} 1000.000", encoding="utf-8")
    monkeypatch.setattr(si, "_alive", lambda pid: True)
    monkeypatch.setattr(si, "_process_start_time", lambda pid: 1000.5)

    lock = InstanceLock(roots)
    assert lock.acquire() is False
    assert lock.other_running is True


def test_legacy_lock_without_stamp_is_trusted(roots, monkeypatch):
    """老格式（只有 PID）没有创建时间可比 —— 保守认为活着，别乱删。"""
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    roots[0].write_text(f"{os.getpid()}", encoding="utf-8")
    monkeypatch.setattr(si, "_alive", lambda pid: True)

    lock = InstanceLock(roots)
    assert lock.acquire() is False


def test_unknown_start_time_counts_as_alive(roots, monkeypatch):
    """拿不到创建时间（权限不足）时保守认为活着。"""
    roots[0].parent.mkdir(parents=True, exist_ok=True)
    roots[0].write_text(f"{os.getpid()} 123.000", encoding="utf-8")
    monkeypatch.setattr(si, "_alive", lambda pid: True)
    monkeypatch.setattr(si, "_process_start_time", lambda pid: None)

    lock = InstanceLock(roots)
    assert lock.acquire() is False


# ── 候选降级 ─────────────────────────────────────────────────────

def test_falls_through_to_next_candidate_when_unwritable(tmp_path, monkeypatch):
    """第一个候选不可写 → 换下一个，不能当场打死。"""
    blocked = tmp_path / "blocked" / LOCK_NAME
    good = tmp_path / "good" / LOCK_NAME
    lock = InstanceLock([blocked, good])

    real_mkdir = Path.mkdir

    def fake_mkdir(self, *a, **kw):
        if self == blocked.parent:
            raise PermissionError(13, "denied")
        return real_mkdir(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", fake_mkdir)
    assert lock.acquire() is True
    assert lock.acquired == good
    assert lock.degraded is False
    lock.release()


def test_all_candidates_unusable_degrades_but_allows_start(tmp_path, monkeypatch):
    """全都不可写 → 放行。单实例只是体贴，不该有权力让程序开不了。"""
    def boom(self, *a, **kw):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(Path, "mkdir", boom)
    lock = InstanceLock([tmp_path / "x" / LOCK_NAME])
    assert lock.acquire() is True
    assert lock.degraded is True
    assert lock.acquired is None
    lock.release()            # 没拿到任何锁也不该炸


def test_busy_stops_at_first_busy_candidate(roots):
    """第一个候选被活进程占着 → 直接判 False，不该继续找下一个。

    继续找下一个的话，两个实例会各持一个候选、都以为自己唯一。
    """
    first = InstanceLock(roots)
    first.acquire()

    second = InstanceLock(roots)
    assert second.acquire() is False
    assert not roots[1].exists(), "被占时不该去试后面的候选"
    first.release()


# ── 上下文管理器 / 候选生成 ──────────────────────────────────────

def test_context_manager_releases_on_exit(roots):
    with InstanceLock(roots) as lock:
        assert lock.acquired == roots[0]
        assert roots[0].exists()
    assert not roots[0].exists()


def test_default_candidates_has_app_root_first(tmp_path):
    cands = default_candidates(tmp_path)
    assert cands[0] == tmp_path / LOCK_NAME
    assert len(cands) >= 2, "必须有兜底路径，应用根经常不可写"
    assert len(set(cands)) == len(cands), "候选不该重复"


def test_acquire_single_instance_returns_lock(tmp_path):
    lock = si.acquire_single_instance(tmp_path)
    try:
        assert isinstance(lock, InstanceLock)
        assert lock.acquired is not None
    finally:
        lock.release()
