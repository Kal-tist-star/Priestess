# -*- coding: utf-8 -*-
"""游戏知识库联网刷新 + 她在观战 门禁(G1-G5)"""
import json
import types
from datetime import datetime, timedelta

import pytest

from src.services.game_service import (
    build_game_context, knowledge_is_stale, load_game_knowledge,
    refresh_game_knowledge, _knowledge_path, load_game_base, save_game_base,
)
from src.services.proactive_system import ProactiveSystem
from src.services.screen_service import ScreenService


def test_g1_knowledge_roundtrip_and_expiry(tmp_path, monkeypatch):
    """缓存 round-trip + 7 天过期判定"""
    monkeypatch.setattr(
        "src.services.game_service._knowledge_path",
        lambda g: tmp_path / "k.json")
    # 无缓存 → stale + load 空
    assert knowledge_is_stale("三角洲行动", now=datetime(2026, 9, 22)) is True
    assert load_game_knowledge("三角洲行动", now=datetime(2026, 9, 22)) == ""
    # refresh(monkeypatch search_web) → 写缓存
    # patch 目标 = 源模块(refresh 内是函数级 from-import, game_service 属性不可达)
    monkeypatch.setattr(
        "src.services.search_service.search_web",
        lambda q, max_results=5: "搜索结果：\n• 三角洲行动新赛季「破晓」上线\n  新增干员与地图",)
    content = refresh_game_knowledge("三角洲行动")
    assert "破晓" in content
    # 基准取自写盘时的真实时间戳 —— 别用硬编码日期
    written = json.loads((tmp_path / "k.json").read_text(encoding="utf-8"))
    now = datetime.fromisoformat(written["updated_at"])
    assert knowledge_is_stale("三角洲行动", now=now) is False
    assert "破晓" in load_game_knowledge("三角洲行动", now=now)
    # 7 天后过期
    assert knowledge_is_stale("三角洲行动", now=now + timedelta(days=8)) is True
    assert load_game_knowledge("三角洲行动", now=now + timedelta(days=8)) == ""
    # 损坏文件 → stale
    (tmp_path / "k.json").write_text("{broken", encoding="utf-8")
    assert knowledge_is_stale("三角洲行动", now=now) is True


def test_g2_game_event_consumption():
    """她在观战: pending 事件 → 模板插话 → 队列清空 → 60s 冷却"""
    screen = ScreenService.__new__(ScreenService)
    screen.is_running = False
    screen.game_active = True
    screen.last_ocr_text = ""
    screen.matched_keywords = []
    screen.current_game = "deltaforce_beacon"
    screen.battle_status = "active"
    now = datetime(2026, 9, 22, 20, 0, 0)
    screen.pending_events = [{"type": "combat_start", "ts": now.timestamp()}]
    pro = ProactiveSystem.__new__(ProactiveSystem)
    pro._persona = "银狼"
    pro._screen = screen
    pro._last_game_event = None
    result = ProactiveSystem._check_game_event(pro, now)
    assert result is not None
    assert result["type"] == "游戏事件" and result["priority"] == 0.9
    assert result["content"], "模板内容非空"
    assert screen.pending_events == [result["game_event"]]
    pro._last_game_event = now  # 已送达后进入独立冷却
    # 冷却 60s: 再有事件也不触发
    screen.pending_events = [{"type": "combat_end", "ts": now.timestamp() + 30}]
    assert ProactiveSystem._check_game_event(pro, now + timedelta(seconds=30)) is None
    assert screen.pending_events  # 候选检查不会消费事件
    # 冷却过后恢复(重新放事件 —— 冷却期按设计已清空)
    screen.pending_events = [{"type": "combat_end", "ts": now.timestamp() + 61}]
    assert ProactiveSystem._check_game_event(pro, now + timedelta(seconds=61)) is not None


def test_g3_game_event_guards():
    """守卫: 无 screen / 游戏不活跃 / 队列空 → None"""
    pro = ProactiveSystem.__new__(ProactiveSystem)
    pro._persona = "银狼"
    pro._last_game_event = None
    now = datetime(2026, 9, 22, 20, 0, 0)
    # 无 screen
    pro._screen = None
    assert ProactiveSystem._check_game_event(pro, now) is None
    # 游戏不活跃
    screen = ScreenService.__new__(ScreenService)
    screen.game_active = False
    screen.pending_events = [{"type": "combat_start", "ts": 0}]
    pro._screen = screen
    assert ProactiveSystem._check_game_event(pro, now) is None
    # 队列空
    screen.game_active = True
    screen.pending_events = []
    assert ProactiveSystem._check_game_event(pro, now) is None


def test_g4_battle_event_detection():
    """感知层: battle 翻转 / 撤离词新出现 / 失败词 → 事件"""
    svc = ScreenService.__new__(ScreenService)
    svc.pending_events = []
    svc.battle_status = "idle"
    svc.matched_keywords = []
    svc.last_ocr_text = ""
    # idle → active
    svc.battle_status = "active"
    svc._detect_battle_events("idle", set())
    assert [e["type"] for e in svc.pending_events] == ["combat_start"]
    # 撤离词新出现
    svc.matched_keywords = ["撤离"]
    svc.last_ocr_text = "撤离点 200m"
    svc._detect_battle_events("active", set())
    assert any(e["type"] == "extraction_available" for e in svc.pending_events)
    # 失败词
    svc.last_ocr_text = "任务失败"
    svc._detect_battle_events("active", {"撤离"})
    assert any(e["type"] == "mission_fail" for e in svc.pending_events)
    assert len(svc.pending_events) <= 3, "cap 3"


def test_g5_knowledge_injection_in_context():
    """build_game_context 注入版本情报段; 空则略过"""
    ctx = build_game_context(
        "三角洲行动（烽火模式）", ["击杀"], [], "",
        knowledge="新赛季「破晓」上线，新增干员与地图")
    assert "最新版本情报" in ctx and "破晓" in ctx
    ctx2 = build_game_context("三角洲行动（烽火模式）", [], [], "", knowledge="")
    assert "最新版本情报" not in ctx2


def test_g6_game_base_externalized(tmp_path, monkeypatch):
    """背景指令外置(A 方案): 有文件用之, 无文件通用 fallback 不绑三角洲"""
    monkeypatch.setattr(
        "src.services.game_service._knowledge_path",
        lambda g: tmp_path / ("".join(c for c in g if c.isalnum()) + ".json"))
    # 无配置 → 通用 fallback
    base = load_game_base("VALORANT")
    assert "VALORANT" in base and "三角洲" not in base
    # 写入专属 → 生效
    save_game_base("VALORANT", "爆破模式，攻守互换，经济系统重要。")
    base = load_game_base("VALORANT")
    assert "爆破模式" in base
    ctx = build_game_context("VALORANT", [])
    assert "爆破模式" in ctx, "build 应使用 base 配置"
