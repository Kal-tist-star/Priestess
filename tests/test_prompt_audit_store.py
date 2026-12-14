# -*- coding: utf-8 -*-
"""prompt 装配台账 + 健康面板读数 门禁（批次 0-1）

为什么需要
----------
WARNING 只在裁剪发生时出现；"最近每一轮装配得健不健康"需要可事后查询：
健康面板读 data/cache/prompt_audit.json，排查"她昨天为什么像失忆"也读它。
台账是观测件 —— **坏了不许影响聊天**（record 吞异常），
**滚动裁剪**（只留最近 _CAP 条，它是"最近状态"不是审计日志）。

变异方式（应让对应条变红）:
  · 去掉 entries[-_CAP:] 的滚动裁剪 → test_cap 红
  · record 不落盘（只返回不写） → test_roundtrip 红
  · 健康检查对 dropped 不 WARN → test_health 红
"""

from datetime import datetime

import pytest

from src.services import prompt_audit_store
from src.services.health_service import HealthCheckService, OK, Report


@pytest.fixture()
def store_dir(tmp_path, monkeypatch):
    """台账写进 tmp；_DIR 是模块级缓存，注入并确保测试间不串。"""
    monkeypatch.setattr(prompt_audit_store, "_DIR", tmp_path)
    return tmp_path


def _audit(p0p1=3000, budget=4000, dropped=None, included=None):
    return {
        "sections": [("p1", "life")],
        "p0p1_tokens": p0p1,
        "effective_budget": budget,
        "total_tokens": p0p1,
        "included_p2": included or [],
        "dropped_p2": dropped or [],
    }


# ── 台账本体 ────────────────────────────────────────────────────────

def test_roundtrip_and_latest(store_dir):
    prompt_audit_store.record_prompt_audit("银狼", _audit(p0p1=3226))
    prompt_audit_store.record_prompt_audit(
        "凯尔希", _audit(dropped=[("game", 1205)]),
        now=datetime(2026, 10, 24, 12, 0, 0))

    latest = prompt_audit_store.latest()
    assert latest is not None
    assert latest["persona"] == "凯尔希"
    assert latest["dropped_p2"] == [{"name": "game", "tokens": 1205}]
    # 重新加载也是两条 —— 真的落了盘，不是内存里的
    assert len(prompt_audit_store.load_entries()) == 2


def test_cap_rolls_to_recent(store_dir, monkeypatch):
    """滚动上限：只留最近 _CAP 条，最老的先丢。"""
    monkeypatch.setattr(prompt_audit_store, "_CAP", 5)
    for i in range(8):
        prompt_audit_store.record_prompt_audit(
            "银狼", _audit(p0p1=i), now=datetime(2026, 10, 24, 0, 0, i))
    entries = prompt_audit_store.load_entries()
    assert len(entries) == 5, "台账超过上限必须滚动裁剪"
    assert [e["p0p1_tokens"] for e in entries] == [3, 4, 5, 6, 7], \
        "留下的必须是最新的那批"


def test_record_never_raises(store_dir, monkeypatch):
    """观测件红线：落盘路径炸了也不许把异常抛给聊天主链。"""
    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr(prompt_audit_store, "save_json_atomic", boom)
    entry = prompt_audit_store.record_prompt_audit("银狼", _audit())
    assert entry["persona"] == "银狼"  # 条目照常返回，异常被吞


# ── 健康面板读数 ────────────────────────────────────────────────────

def _run_prompt_check(store_dir):
    """只跑提示装配这一项 —— 全套 run() 会碰 QQ 探活/磁盘扫描，测试不付这个钱。"""
    svc = HealthCheckService()
    report = Report()
    svc._check_prompt_budget(report)
    assert report.items, "提示装配检查没有产出任何条目"
    return report.items[0]


def test_health_prompt_ok_when_all_present(store_dir):
    prompt_audit_store.record_prompt_audit("银狼", _audit(p0p1=3226, budget=4026))
    item = _run_prompt_check(store_dir)
    assert item.status == OK
    assert "3226" in str(item.detail) and "全部在场" in str(item.detail)


def test_health_prompt_warns_on_dropped(store_dir):
    prompt_audit_store.record_prompt_audit(
        "银狼", _audit(dropped=[("game", 1205)]))
    item = _run_prompt_check(store_dir)
    assert "没有到达模型" in str(item.detail) and "game" in str(item.detail)


def test_health_prompt_warns_when_no_record(store_dir):
    item = _run_prompt_check(store_dir)
    assert "尚无装配记录" in str(item.detail)


def test_turn_scoped_hits_and_zero_tokens(store_dir):
    """若按最后一条而非 turn_id 对账，交错回复会写错台账。"""
    for turn in ("A", "B"):
        prompt_audit_store.record_prompt_audit("角色", dict(
            _audit(p0p1=0), turn_id=turn, memory_injected_ids=[2, 3], memory_tokens=0))
    prompt_audit_store.record_memory_hits("角色", "A", [2])
    a, b = prompt_audit_store.load_entries()
    assert a["memory_share"] == 0
    assert a["memory_hit_ids"] == [2] and b["memory_hit_ids"] == []
