"""情绪与身体面板 v4（横版 760×396 定稿）的守门测试。

两个职责：
① 钉住定稿 —— §9.1 C 四件事（头像 / 那句话主视觉 / 六轴雷达 / 横版三列）落在
   `src/gui/emotion_panel.py` 顶部一组模块常量上，任何一个被"顺手调一调"
   都必须红（§5.1-3：每个新面板至少一条"把关键视觉常量改坏必须红"的变异）；
② 钉住数据面 —— refresh 把五个来源都收进 data，服务缺了要防御性画完不炸。

绘制细节（发丝线 alpha、光晕半径）不测 —— 它们改了只要还像那张定稿就算过。
"""

import pytest

from PyQt6.QtWidgets import QApplication

from src.gui import emotion_panel as ep
from src.services.behavior_profile import BehaviorProfile


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# ── 假件：refresh 的五个来源各一只，数值抄设计稿（panel_v4.html）────────

class _FakeMood:
    mood = "calm"


class _FakeHomeo:
    def state(self):
        return {"energy": 0.35, "social": 0.22, "novelty": 0.10, "fatigue": 0.62}

    def needs(self):
        return {"energy", "novelty"}

    def describe_for_prompt(self):
        return "你现在很累，反应会慢半拍，不想多费脑子。（另外能量也不足）"


class _FakeCore:
    class _D:
        curiosity = 0.72
        self_assertion = 0.41
        trust_seeking = 0.35
        independence = 0.58
        playfulness = 0.66
        protectiveness = 0.28

    _drives = _D()

    def _refresh(self):
        pass


class _FakePersona:
    def get_max_tokens_for_mode(self, stream):
        return 8192


class _FakeManager:
    class _PM:
        get_persona = staticmethod(lambda name: _FakePersona())

    persona_manager = _PM()

    def _get_mood_engine(self, name):
        return _FakeMood()

    def _get_homeostasis(self, name):
        return _FakeHomeo()

    def _get_personality_core(self, name):
        return _FakeCore()

    def _get_behavior_profile(self, name, base):
        return BehaviorProfile(max_tokens=4645, first_token_delay=0.91,
                               length_hint="简短", warmth=0.5,
                               proactive_bias=0.37)


class _FakeHost:
    chat_manager = _FakeManager()


def _grab(panel):
    img = panel._canvas.grab().toImage()
    assert not img.isNull()
    assert img.width() >= ep.PANEL_W and img.height() >= ep.PANEL_H
    return img


def _diff_pixels(a, b) -> int:
    """抽样数一数两张图有多少个采样点颜色不同（QImage 支持 ==，但逐点更直观）。"""
    assert a.size() == b.size(), "两张图尺寸不同，没法比"
    n = 0
    for x in range(0, a.width(), 4):
        for y in range(0, a.height(), 4):
            if a.pixelColor(x, y) != b.pixelColor(x, y):
                n += 1
    return n


# ── ① 定稿门禁 ──────────────────────────────────────────────────────────

def test_v4_layout_constants_match_the_approved_design():
    """横版定稿的骨架常数 + 三个定稿色 —— 动任何一个之前先过用户（§9.1 C）。"""
    assert (ep.PANEL_W, ep.PANEL_H) == (760, 396), "v4 是横版 760×396"
    assert ep.HEAD_H == 43
    assert ep.WHO_W == 178
    assert ep.AVATAR_D == 88
    assert (ep.VITAL_D, ep.VITAL_R, ep.VITAL_STROKE) == (68, 29.5, 5.0)
    assert ep.TRACK_H == 7.0
    assert (ep.RADAR_BOX_W, ep.RADAR_R, ep.RADAR_LABEL_R) == (176, 50.0, 64.0)
    # 设计稿定稿色（不走令牌的三个，理由见模块 docstring）
    assert ep._SAYS_INK == "#cbd4e2"
    assert ep._FATIGUE_GRAY == "#8b93a3", "疲劳是'欠着的债'，中性灰不是蓝"
    assert ep._LIVE_GREEN == "#3fbf7f"


def test_radar_axes_carry_the_six_drive_keys_in_canvas_order():
    """雷达六轴的数据键顺序 = 驱力键顺序，短名一一对齐 —— 错位就是假数据。"""
    assert [k for k, _ in ep._DRIVE_LABELS] == [
        "curiosity", "self_assertion", "trust_seeking",
        "independence", "playfulness", "protectiveness"]
    assert ep._RADAR_LABELS == ("好奇", "主张", "求信", "独立", "玩心", "保护")
    assert len(ep._RADAR_LABELS) == len(ep._DRIVE_LABELS) == 6


def test_setpoints_come_from_the_service_not_a_local_copy():
    """设定点刻度线必须取稳态层常量 —— 面板里抄一份迟早漂成假的。"""
    assert ep._SETPOINTS is ep._Homeostasis.SETPOINTS


# ── ② 变异用例（§5.1-3：改坏必须能被看见）───────────────────────────────

def test_fatigue_gray_is_load_bearing(qapp, monkeypatch):
    """把疲劳灰改坏再画一遍 —— 像素必须变，证明这个常量真的上了屏。"""
    panel = ep.EmotionPanel(_FakeHost())
    try:
        before = _grab(panel)
        monkeypatch.setattr(ep, "_FATIGUE_GRAY", "#ff0000")
        panel._canvas.update()
        after = _grab(panel)
        assert _diff_pixels(before, after) > 10, \
            "改了 _FATIGUE_GRAY 画面没变 —— 疲劳条没用它（比如写死了色值）"
    finally:
        panel.deleteLater()


def test_radar_radius_is_load_bearing(qapp, monkeypatch):
    """雷达半径改坏必须看得见 —— 六轴形状是这个面板的"新鲜感"本体。"""
    panel = ep.EmotionPanel(_FakeHost())
    try:
        before = _grab(panel)
        monkeypatch.setattr(ep, "RADAR_R", 30.0)
        panel._canvas.update()
        after = _grab(panel)
        assert _diff_pixels(before, after) > 10, \
            "改了 RADAR_R 画面没变 —— 雷达没用模块常量（半径被写死在某处）"
    finally:
        panel.deleteLater()


# ── ③ 数据面 ────────────────────────────────────────────────────────────

def test_refresh_collects_all_five_sources(qapp):
    panel = ep.EmotionPanel(_FakeHost())
    try:
        d = panel._canvas._data
        assert d["mood"] == "calm"
        assert d["homeo"]["fatigue"] == 0.62
        assert d["need_text"].startswith("你现在很累")
        assert d["drives"]["curiosity"] == 0.72
        assert d["profile"].max_tokens == 4645
        assert d["base_tokens"] == 8192
        # vitality = 0.64 + 0.50×0.35(能量) - 0.40×0.62(疲劳) ≈ 0.567
        assert abs(d["vitality"] - 0.567) < 0.01
        assert d["problems"] == []
        assert d["cog"] == (20, None), "假 host 没有心跳定时器，按兜底 20s 画"
    finally:
        panel.deleteLater()


def test_missing_services_render_defensively(qapp):
    """五个来源全挂：问题清单要非空，画面照常出 —— 不能白板更不能炸。"""
    class _DeadHost:
        chat_manager = None

    panel = ep.EmotionPanel(_DeadHost())
    try:
        d = panel._canvas._data
        assert d["problems"], "来源全挂时问题清单不该是空的"
        img = _grab(panel)
        samples = [img.pixelColor(x, y)
                   for x in range(0, img.width(), 24)
                   for y in range(0, img.height(), 24)]
        assert max(c.lightness() for c in samples) > 100, "全黑 = 什么都没画"
    finally:
        panel.deleteLater()


def test_paint_renders_the_approved_composition(qapp):
    """真画一遍：底色暗、有亮像素（大数/活力环/那句话），尺寸是定稿尺寸。"""
    panel = ep.EmotionPanel(_FakeHost())
    try:
        assert panel._canvas.width() == ep.PANEL_W
        assert panel._canvas.height() == ep.PANEL_H
        img = _grab(panel)
        samples = [img.pixelColor(x, y)
                   for x in range(0, img.width(), 16)
                   for y in range(0, img.height(), 16)]
        avg = sum(c.lightness() for c in samples) / len(samples)
        assert avg < 80, f"底色不够暗: {avg:.1f}"
        assert max(c.lightness() for c in samples) > 140, "亮元素一个都没画出来"
    finally:
        panel.deleteLater()


# ── ④ 文案小工具 ────────────────────────────────────────────────────────

def test_say_text_strips_parens_and_closes_the_sentence():
    """prompt 尾缀"（另外能量也不足）"上屏要去括号、补句号（设计稿口径）。"""
    assert ep._say_text(
        "你现在很累，反应会慢半拍，不想多费脑子。（另外能量也不足）"
    ) == "你现在很累，反应会慢半拍，不想多费脑子。另外能量也不足。"
    assert ep._say_text("已经很完整了。") == "已经很完整了。"


def test_emphasis_bolds_only_the_middle_clause():
    segs = ep._emphasis_segments("你现在很累，反应会慢半拍，不想多费脑子。另外能量也不足。")
    assert segs == [
        ("你现在很累，", False),
        ("反应会慢半拍", True),
        ("，不想多费脑子。另外能量也不足。", False)]
    # 两段式（能量/社交模板）没有"后果半句"，整句平排不加粗
    assert ep._emphasis_segments("你现在有点没精神，说话会更短、更懒。") == [
        ("你现在有点没精神，说话会更短、更懒。", False)]


def test_heartbeat_text():
    assert ep._heartbeat_text(20, 4) == "认知心跳 20s · 上次 4 秒前"
    assert ep._heartbeat_text(20, None) == "认知心跳 20s"
