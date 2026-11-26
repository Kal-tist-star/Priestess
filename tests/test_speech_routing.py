"""语音路由与回退链测试（假引擎, 不出网不发声）"""
import os
import sys
import threading
import time

import pytest
from PyQt6.QtCore import QObject, pyqtSignal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.services.speech_synthesis import SpeechSynthesisMixin


class FakePlayer:
    def __init__(self):
        self.played = []

    def play_file(self, path, blocking=True, *, on_started=None):
        self.played.append(path)
        if on_started is not None:
            on_started()
        return True

    def reset_stop(self):
        pass

    def stop(self):
        pass


class FakeEngine:
    """可配置成败的假引擎: fail_times 控制前 N 句返回 None"""

    def __init__(self, tmp_dir, fail_all=False):
        self.tmp_dir = tmp_dir
        self.calls = []
        self.fail_all = fail_all

    def supports(self, persona):
        return True

    def is_ready(self):
        return True

    def synthesize(self, text, persona=None):
        self.calls.append(text)
        if self.fail_all:
            return None
        path = os.path.join(self.tmp_dir, f"fake_{len(self.calls)}_{int(time.time()*1000)}.wav")
        with open(path, "wb") as f:
            f.write(b"RIFF" + b"\x00" * 200)
        return path


class Harness(QObject, SpeechSynthesisMixin):
    speaking_status = pyqtSignal(bool)
    preview_finished = pyqtSignal(str)

    def __init__(self, tmp_dir):
        super().__init__()
        self._lock = threading.Lock()
        self.is_speaking = False
        self._stop_event = threading.Event()
        self._player = FakePlayer()
        self._temp_dir = str(tmp_dir)
        self._last_janitor = time.time()  # 跳过缓存清理, 避免动真实目录
        self.errors = []
        self.edge_called = []
        self._gpt_sovits_service = None
        self._cosyvoice_service = None

    def _emit_error(self, msg):
        self.errors.append(msg)

    def _speak_edge(self, text, persona_name=None):
        self.edge_called.append(text)


@pytest.fixture()
def harness(tmp_path):
    return Harness(tmp_path)


def test_gpt_preferred_for_supported_persona(harness, tmp_path):
    gpt = FakeEngine(str(tmp_path))
    harness._gpt_sovits_service = gpt
    harness._speak_sync("你好。第二句。", "银狼")
    assert len(gpt.calls) == 2
    assert len(harness._player.played) == 2
    assert not harness.edge_called
    assert harness.is_speaking is False


def test_gpt_failure_falls_back_to_cosyvoice(harness, tmp_path):
    harness._gpt_sovits_service = FakeEngine(str(tmp_path), fail_all=True)
    cosy = FakeEngine(str(tmp_path))
    harness._cosyvoice_service = cosy
    harness._speak_sync("第一句。第二句。", "银狼")
    assert harness._gpt_sovits_service.calls  # GPT 试过
    assert len(cosy.calls) == 2                # CosyVoice 接手
    assert len(harness._player.played) == 2
    assert not harness.edge_called


def test_all_engines_down_warns_once_and_uses_edge(harness, tmp_path):
    harness._gpt_sovits_service = FakeEngine(str(tmp_path), fail_all=True)
    harness._cosyvoice_service = FakeEngine(str(tmp_path), fail_all=True)
    harness._speak_sync("第一句。第二句。", "银狼")
    harness._speak_sync("再来一句。", "银狼")
    assert harness.edge_called                       # 回退到边缘 TTS
    assert sum("未启动" in e for e in harness.errors) == 1  # 只提示一次
    assert harness.is_speaking is False


def test_played_files_are_cleaned(harness, tmp_path):
    gpt = FakeEngine(str(tmp_path))
    harness._gpt_sovits_service = gpt
    harness._speak_sync("只有一句。", "银狼")
    leftover = [f for f in os.listdir(str(tmp_path)) if f.startswith("fake_")]
    assert leftover == []  # 播完即删


def test_stop_before_play_skips_everything(harness, tmp_path):
    harness._gpt_sovits_service = FakeEngine(str(tmp_path))
    harness._stop_event.set()
    harness._speak_sync("第一句。第二句。", "银狼")
    assert harness._player.played == []
    assert harness.is_speaking is False


def test_unsupported_persona_skips_gpt(harness, tmp_path):
    class NoSupport(FakeEngine):
        def supports(self, persona):
            return False

    gpt = NoSupport(str(tmp_path))
    harness._gpt_sovits_service = gpt
    cosy = FakeEngine(str(tmp_path))
    harness._cosyvoice_service = cosy
    harness._speak_sync("一句话。", "流萤")
    assert gpt.calls == []
    assert len(cosy.calls) == 1


def test_gpt_service_defaults():
    from src.services.gpt_sovits_service import GptSovitsService
    s = GptSovitsService()
    assert s.supports("银狼") is True
    assert s.supports("流萤") is False


@pytest.mark.parametrize("stream", [False, True])
def test_gpt_setting_skips_backend_in_both_modes(harness, tmp_path, stream):
    gpt = FakeEngine(str(tmp_path))
    gpt.is_ready = lambda: pytest.fail("关闭后仍然探测 GPT-SoVITS")
    cosy = FakeEngine(str(tmp_path))
    harness.set_gpt_sovits_service(gpt)
    harness.set_cosyvoice_service(cosy)
    harness.set_gpt_sovits_enabled(False)
    if stream:
        import queue
        harness._stream_persona = "银狼"
        harness._stream_q = queue.Queue()
        harness.speak_stream_sentence("试听。")
        harness.speak_stream_end()
        harness._stream_worker()
    else:
        harness._speak_sync("试听。", "银狼")
    assert gpt.calls == []
    assert cosy.calls == ["试听。"]


@pytest.mark.parametrize("persona", ["银狼", "大肥鱼"])
@pytest.mark.parametrize("available", [False, True])
def test_preview_reports_actual_engine_and_fallback(harness, tmp_path, persona, available):
    gpt = FakeEngine(str(tmp_path))
    gpt.is_ready = lambda: available
    cosy = FakeEngine(str(tmp_path))
    harness.set_gpt_sovits_service(gpt)
    harness.set_gpt_sovits_enabled(True)
    harness.set_cosyvoice_service(cosy)
    reports = []
    harness.preview_finished.connect(reports.append)
    harness._speak_sync("试听。", persona, preview=True)
    assert len(harness._player.played) == 1
    assert len(reports) == 1
    assert reports[0] == ("试听引擎：GPT-SoVITS" if available
                          else "试听引擎：CosyVoice。GPT-SoVITS 服务不可达")


def test_preview_does_not_report_success_when_no_audio_plays(harness):
    reports = []
    harness.preview_finished.connect(reports.append)
    harness._speak_sync("试听。", "银狼", preview=True)
    assert reports[0].startswith("试听失败，未播放语音")

def test_gpt_first_audio_logged_when_player_starts(harness, tmp_path, monkeypatch):
    from src.services import speech_synthesis

    harness.set_gpt_sovits_service(FakeEngine(tmp_path))
    messages = []
    monkeypatch.setattr(speech_synthesis.logger, "info", lambda msg, *args: messages.append(msg % args))
    shared_timer = harness._first_audio_timer("大肥鱼")
    harness._speak_routed("今天过得怎么样？", "大肥鱼", on_started=shared_timer)
    harness._speak_routed("要不要说说看。", "大肥鱼", on_started=shared_timer)
    assert len(harness._player.played) == 2
    assert len(messages) == 1 and "首次提交音频设备：角色=大肥鱼" in messages[0]
