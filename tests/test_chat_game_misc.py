"""chat_manager 拆分批 3 配对探针：C7/C8/C9（游戏回退 / 屏幕监听 / 杂项）。

见 docs/superpowers/plans/2026-10-03-chatmanager-split.md 批 3。
这批方法从 chat_manager.py 搬进 src/core/chat_parts/game_misc.py；
本文件在拆前就绿（直接打 ChatManager 上的方法），拆后必须原样绿。
"""

from types import SimpleNamespace

from src.core.chat_manager import ChatManager


def _cm(**attrs):
    cm = ChatManager.__new__(ChatManager)
    for k, v in attrs.items():
        setattr(cm, k, v)
    return cm


# ── C7 游戏上下文回退 ────────────────────────────────────────────────────

def test_game_context_fallback_minimal():
    out = _cm()._build_game_context_fallback("空洞骑士", [], [])
    assert out == "\n【游戏实时信息】\n你正在陪伴玩家游玩空洞骑士。\n请根据以上游戏信息自然地融入对话。保持回应简洁口语化。"


def test_game_context_fallback_keywords_capped_eight():
    kws = [f"k{i}" for i in range(12)]
    out = _cm()._build_game_context_fallback("G", kws, [])
    assert "画面关键字：k0、k1、k2、k3、k4、k5、k6、k7。" in out
    assert "k8" not in out


def test_game_context_fallback_speeches_capped_five():
    speeches = [f"s{i}" for i in range(8)]
    out = _cm()._build_game_context_fallback("G", [], speeches)
    assert "  - s3" in out and "  - s7" in out
    assert "  - s2" not in out


# ── C8 屏幕监听 / 队友语音 ───────────────────────────────────────────────

def test_on_teammate_speech_trims_to_20():
    cm = _cm(_teammate_speech_buffer=[])
    for i in range(25):
        cm._on_teammate_speech(f"t{i}  ")
    assert len(cm._teammate_speech_buffer) == 20
    assert cm._teammate_speech_buffer[0] == "t5"
    assert cm._teammate_speech_buffer[-1] == "t24"


def test_add_teammate_speech_ignores_blank():
    cm = _cm(_teammate_speech_buffer=[])
    cm.add_teammate_speech("  ")
    cm.add_teammate_speech(None)
    assert cm._teammate_speech_buffer == []
    cm.add_teammate_speech(" 打好点 ")
    assert cm._teammate_speech_buffer == ["打好点"]


def test_get_game_screen_summary_without_service():
    assert _cm(screen_service=None).get_game_screen_summary() == ""


def test_get_game_screen_summary_swallows_exception():
    class Boom:
        def get_game_summary(self):
            raise RuntimeError("boom")
    assert _cm(screen_service=Boom()).get_game_screen_summary() == ""


def test_get_game_screen_summary_forwards():
    cm = _cm(screen_service=SimpleNamespace(get_game_summary=lambda: "小地图在左上"))
    assert cm.get_game_screen_summary() == "小地图在左上"


def test_init_screen_service_returns_true_when_present():
    assert _cm(screen_service=object()).init_screen_service() is True


def test_stop_screen_monitoring_calls_both():
    calls = []
    cm = _cm(
        screen_service=SimpleNamespace(stop_monitoring=lambda: calls.append("screen")),
        _voice_loopback=SimpleNamespace(stop=lambda: calls.append("voice")),
    )
    cm.stop_screen_monitoring()
    assert calls == ["screen", "voice"]


# ── 游戏模式 / 辅助 ──────────────────────────────────────────────────────

def test_toggle_game_mode_flips():
    cm = _cm(is_game_mode=False)
    assert cm.toggle_game_mode() is True
    assert cm.toggle_game_mode() is False


def test_ensure_session_delegates():
    called = []
    cm = _cm(current_session=None, ensure_initial_session=lambda: called.append(1))
    cm._ensure_session()
    assert called == [1]
    cm2 = _cm(current_session=object(), ensure_initial_session=lambda: called.append(2))
    cm2._ensure_session()
    assert called == [1]


def test_storage_forwarders():
    seen = {}
    def _stats(sid):
        seen["stats"] = sid
        return {"n": 1}
    def _export(sid, fmt):
        seen["export"] = (sid, fmt)
        return "path.json"
    def _list(limit):
        seen["list"] = limit
        return [{"id": "p1"}]
    cm = _cm(storage=SimpleNamespace(
        get_session_stats=_stats, export_session=_export, list_sessions=_list,
    ))
    assert cm.get_session_stats("s1") == {"n": 1}
    assert cm.export_session("s1", "md") == "path.json"
    assert cm.get_all_persona_sessions() == [{"id": "p1"}]
    assert seen == {"stats": "s1", "export": ("s1", "md"), "list": 100}
