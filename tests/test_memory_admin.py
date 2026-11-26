# -*- coding: utf-8 -*-
"""记忆管理服务 门禁(G1-G6)"""
import json

import pytest

from src.services.memory_admin import MemoryAdminService, category_label
from src.services.storage_service import StorageService
from src.services.fact_extractor import FACT_AI_MSG


@pytest.fixture
def admin(tmp_path):
    return MemoryAdminService(root=tmp_path)


def _seed_facts(admin, persona, msgs):
    """经真实 StorageService 落库（tmp db 由 admin._root 决定）"""
    storage = StorageService(db_path=str(admin._root / "db.sqlite"))
    for m in msgs:
        storage.save_memory(
            persona_id=persona, user_msg=m, ai_msg=FACT_AI_MSG,
            keywords=["测试"], topics=[], category="日常", emotion="",
            significance=0.6, entities={})


def test_g1_empty_categories(admin):
    for cat in ("facts", "core", "life", "insights"):
        assert admin.list_category("银狼", cat) == [], cat
    assert admin.list_category("银狼", "未知类别") == []


def test_g2_facts_crud(admin):
    _seed_facts(admin, "银狼", ["用户对芒果过敏", "用户在学吉他"])
    rows = admin.list_facts("银狼")
    assert len(rows) == 2 and all(FACT_AI_MSG for _ in [1])
    # 单删（只删自己的角色 + FACT 标记行）
    ok, _ = admin.delete_fact("银狼", rows[0]["id"])
    assert ok and len(admin.list_facts("银狼")) == 1
    # 非法 id
    assert admin.delete_entry("银狼", "facts", "not-a-number")[0] is False
    # 清空
    ok, detail = admin.clear_category("银狼", "facts")
    assert ok and "1" in detail and admin.list_facts("银狼") == []


def test_g3_core_crud(admin):
    # 预置 core_blocks.json
    p = admin._root / "memories" / "银狼_core_blocks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "persona": "银狼",
        "blocks": {"human": ["他对芒果过敏", "他住在杭州"], "self": ["关系升温"]},
    }, ensure_ascii=False), encoding="utf-8")
    rows = admin.list_core("银狼")
    assert len(rows) == 3 and rows[0]["id"] == "human:0"
    # 删一条（block:idx 语义）
    ok, _ = admin.delete_entry("银狼", "core", "human:0")
    assert ok
    left = [r["text"] for r in admin.list_core("银狼")]
    assert left == ["他住在杭州", "关系升温"]
    # 越界拒
    assert admin.delete_entry("银狼", "core", "human:99")[0] is False
    # 清空
    ok, _ = admin.clear_category("银狼", "core")
    assert ok and admin.list_core("银狼") == []


def test_g4_life_crud(admin):
    p = admin._root / "memories" / "银狼_life.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"recent": ["片段A", "片段B"], "last_activity": "x",
                             "last_sim": "2026-09-21T10:00:00"}, ensure_ascii=False),
                 encoding="utf-8")
    rows = admin.list_life("银狼")
    assert len(rows) == 2
    ok, _ = admin.delete_entry("银狼", "life", "0")
    assert ok
    assert [r["text"] for r in admin.list_life("银狼")] == ["片段B"]
    ok, _ = admin.clear_category("银狼", "life")
    assert ok and admin.list_life("银狼") == []


def test_g5_insights_crud(tmp_path, monkeypatch):
    """insights 走 MemoryService —— root 注入必须隔离真实 data/memories"""
    admin = MemoryAdminService(root=tmp_path)
    svc = admin._insights_svc()
    assert str(tmp_path) in str(svc._dir), "insights 目录必须被重定向到 tmp"
    svc.add_ai_insight("银狼", "[自省] 测试洞察一")
    svc.add_ai_insight("银狼", "[自省] 测试洞察二")
    rows = admin.list_insights("银狼")
    assert len(rows) == 2
    ok, _ = admin.delete_entry("银狼", "insights", "0")
    assert ok and len(admin.list_insights("银狼")) == 1
    ok, detail = admin.clear_category("银狼", "insights")
    assert ok and admin.list_insights("银狼") == []
    # 真实数据零污染复检
    real = project_root_real() / "data" / "memories" / "银狼.json"
    if real.exists():
        d = json.loads(real.read_text(encoding="utf-8"))
        assert all("测试洞察" not in i.get("text", "")
                   for i in d.get("ai_insights", []))


def project_root_real():
    from src.utils.path_utils import project_root
    return project_root()


def test_g6_category_labels():
    assert category_label("facts") == "事实记忆"
    assert category_label("core") == "认知块"
    assert category_label("life") == "生活片段"
    assert category_label("insights") == "反思洞察"
    assert category_label("xx") == "xx"


def test_default_admin_manages_real_producer_files(tmp_path, monkeypatch):
    from src.services.core_memory import CoreMemoryBlocks
    from src.services.life_simulator import LifeSimulator
    monkeypatch.setattr("src.utils.path_utils.data_root", lambda: tmp_path)
    core = CoreMemoryBlocks("测试")
    core.apply_and_save([{"op": "append", "block": "human", "text": "用户事实"}])
    life = LifeSimulator("测试")
    life.apply("在窗边读书", "读书")
    life.apply("出门散步", "散步")
    admin = MemoryAdminService()
    assert admin.list_core("测试")[0]["text"] == "用户事实"
    assert [r["text"] for r in admin.list_life("测试")] == ["在窗边读书", "出门散步"]
    assert admin.delete_life_entry("测试", 0)[0]
    fresh = LifeSimulator("测试").data
    assert [e["text"] for e in fresh["events"]] == ["出门散步"]
    assert fresh["recent"] == ["出门散步"]
    assert admin.clear_core("测试")[0]
    assert CoreMemoryBlocks("测试").blocks == {"human": [], "self": []}
    assert admin.clear_life("测试")[0]
    assert LifeSimulator("测试").get_life_text() == ""
    assert not (tmp_path / "data").exists()


def test_admin_reports_failed_persistence(tmp_path, monkeypatch):
    admin = MemoryAdminService(root=tmp_path)
    monkeypatch.setattr("src.services.core_memory.CoreMemoryBlocks.save", lambda *a: False)
    assert not admin.clear_core("测试")[0]
    monkeypatch.setattr("src.services.life_simulator.LifeSimulator._write", lambda *a: False)
    assert not admin.clear_life("测试")[0]
