# -*- coding: utf-8 -*-
"""游戏视觉理解 门禁(G1-G4)—— A 方案: 事件触发本地 VLM 看画面"""
import os
import types

import pytest

from src.services import game_vision as gv
from src.services.game_vision import GameVisionService
from src.services.game_service import build_game_context
from src.services.screen_service import ScreenService


def _svc():
    return GameVisionService.__new__(GameVisionService)  # 绕过单例


def test_g1_available_gates(monkeypatch):
    """开关 off / 模型文件缺失 → available False(降级回模板短评)"""
    svc = _svc()
    svc._main_path = "Z:/nope/main.gguf"
    svc._mmproj_path = "Z:/nope/mmproj.gguf"
    monkeypatch.setenv("PURESIS_GAME_VISION", "1")
    assert svc.available() is False
    monkeypatch.setenv("PURESIS_GAME_VISION", "0")
    # 文件即使存在, 开关关也 False
    svc._main_path = __file__
    svc._mmproj_path = __file__
    assert svc.available() is False


def test_g2_analyze_pipeline(monkeypatch):
    """截屏 → base64 → mock llm → 描述落 last_description; 异常返回空"""
    svc = _svc()
    monkeypatch.setenv("PURESIS_GAME_VISION", "1")
    svc._main_path = svc._mmproj_path = __file__  # available True

    class FakeLLM:
        def create_chat_completion(self, messages, max_tokens=None, temperature=None):
            # 校验消息含 base64 图像 + 文本
            content = messages[0]["content"]
            assert content[0]["type"] == "image_url"
            assert content[0]["image_url"]["url"].startswith("data:image/png;base64,")
            assert "战况" in content[1]["text"]
            return {"choices": [{"message": {"content": " 撤离阶段，两人正跑向撤离点。"}}]}

    svc._llm = FakeLLM()

    class FakeShot:
        size = (1920, 1080)
        def resize(self, size):
            return self
        def save(self, buf, format=None):
            buf.write(b"\x89PNG fake")

    assert svc.analyze(FakeShot()) == "撤离阶段，两人正跑向撤离点。"
    assert svc.last_description == "撤离阶段，两人正跑向撤离点。"

    # 异常 → 空串(永不弄坏感知链)
    class BoomLLM:
        def create_chat_completion(self, *a, **k):
            raise RuntimeError("boom")
    svc._llm = BoomLLM()
    assert svc.analyze(FakeShot()) == ""


def test_g3_event_triggers_vision_capture(monkeypatch):
    """战况事件 → 截屏 → VLM → last_vision_description 更新"""
    monkeypatch.setenv("PURESIS_GAME_VISION", "1")
    svc = ScreenService.__new__(ScreenService)
    svc.pending_events = []
    svc.battle_status = "active"
    svc.matched_keywords = []
    svc.last_ocr_text = ""
    svc.last_vision_description = ""

    fake_gvs = types.SimpleNamespace(
        available=lambda: True,
        analyze=lambda shot: "撤离点附近有三名敌人，画面显示弹药不足。")
    monkeypatch.setattr(gv.GameVisionService, "instance",
                        classmethod(lambda cls: fake_gvs))
    fake_pyautogui = types.SimpleNamespace(screenshot=lambda: "FAKE_SHOT")
    monkeypatch.setitem(__import__("sys").modules, "pyautogui", fake_pyautogui)

    svc._detect_battle_events("idle", set())  # idle→active 翻转触发
    assert svc.pending_events, "事件应推入"
    assert "三名敌人" in svc.last_vision_description


def test_g4_vision_injection_in_context():
    """build_game_context 注入【画面视觉理解】段; 空则略过"""
    ctx = build_game_context(
        "三角洲行动（烽火模式）", ["击杀"], [], "",
        vision="撤离点附近有三名敌人，弹药不足。")
    assert "画面视觉理解" in ctx and "三名敌人" in ctx
    ctx2 = build_game_context("三角洲行动（烽火模式）", [], [], "", vision="")
    assert "画面视觉理解" not in ctx2
