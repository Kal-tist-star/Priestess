# -*- coding: utf-8 -*-
"""游戏模式 门禁（批次 10 体检修复: 英文画面游戏上下文恒空）"""
import types

from src.services.screen_service import ScreenService
from src.services.game_service import build_game_context, classify_scene


def test_g1_english_keywords_recognized():
    """英文画面(VALORANT/CS2)关键词可命中场景分类"""
    assert "交战中" in classify_scene(["enemy", "kill"])
    assert "搜刮物资" in classify_scene(["loot", "ammo"])
    assert "撤离阶段" in classify_scene(["extract", "retreat"])
    assert "团队行动" in classify_scene(["cover", "push"])
    assert classify_scene(["unknown gibberish"]) == ["探索中"]


def test_g2_scene_keywords_have_english():
    kws = ScreenService.SCENE_KEYWORDS
    english = [k for k in kws if k.isascii()]
    assert len(english) >= 15, f"英文关键词应≥15, 实际 {len(english)}"
    assert "enemy" in english and "extract" in english


def test_g3_detect_game_backfills_name(monkeypatch):
    """非三角洲游戏命中进程表时 current_game 必须回填(原 bug: 恒 unknown)"""
    svc = ScreenService.__new__(ScreenService)
    svc.is_running = False
    svc.game_active = False
    svc.last_ocr_text = ""
    svc.matched_keywords = []
    svc.current_game = "unknown"
    svc.battle_status = "idle"

    fake_psutil = types.SimpleNamespace()
    fake_psutil.process_iter = lambda fields: iter([
        types.SimpleNamespace(info={"name": "valorant.exe"}),
    ])
    import sys
    monkeypatch.setitem(sys.modules, "psutil", fake_psutil)
    # pyautogui 窗口检测投无匹配标题(走 psutil 兜底路径)
    fake_pyautogui = types.SimpleNamespace()
    fake_pyautogui.getActiveWindowTitle = lambda: "记事本"
    monkeypatch.setitem(sys.modules, "pyautogui", fake_pyautogui)

    assert svc._detect_game() is True
    assert svc.current_game == "VALORANT", \
        f"进程名应回填 current_game, 实际 {svc.current_game}"


def test_g4_build_context_fallback_not_empty(admin_cm):
    """关键词/队友发言全空 + 游戏活跃 → 返回基础陪伴语境(不再整段为空)"""
    cm, _ = admin_cm
    ctx = cm._build_game_context()
    assert ctx, "游戏活跃时上下文不得为空"
    assert "当前正在玩" in ctx


def test_g5_build_context_full_path(admin_cm):
    """有关键词时走 game_service 完整路径(烽火模式背景注入)"""
    cm, screen = admin_cm
    screen.matched_keywords = ["敌人", "开火"]
    screen.battle_status = "active"
    ctx = cm._build_game_context()
    assert "画面场景判断" in ctx or "交战中" in ctx
    # 背景指令已外置(base 文件可编辑) —— 不再断言具体游戏文案,
    # 只断言行为指令段在场
    assert "保持简洁" in ctx


import pytest


@pytest.fixture
def admin_cm():
    """真 ChatManager + 可控 ScreenService(mock 状态, 不启动监控线程)"""
    from src.core.chat_manager import ChatManager
    from src.models.config import ConfigManager
    from src.models.persona import PersonaManager
    cm = ChatManager(types.SimpleNamespace(), PersonaManager(), ConfigManager())
    cm.new_session_for_current_persona()
    screen = ScreenService.__new__(ScreenService)
    screen.is_running = False
    screen.game_active = True          # 模拟游戏进行中
    screen.last_ocr_text = ""
    screen.matched_keywords = []       # 关键词空 → 触发兜底分支
    screen.current_game = "VALORANT"
    screen.battle_status = "idle"
    cm.screen_service = screen
    cm.is_game_mode = True
    return cm, screen
