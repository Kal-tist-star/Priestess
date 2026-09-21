# -*- coding: utf-8 -*-
"""队友语音识别 门禁(G1-G5)"""
import array
import queue
import types

import pytest

from src.services import voice_loopback as vl
from src.services.voice_loopback import (
    VoiceLoopbackService, _has_words, _rms, list_loopback_devices,
)


def _make_pcm(ms: int, rate: int = 16000, amp: int = 3000) -> bytes:
    """响亮正弦帧(可过能量门)"""
    import math
    n = int(rate * ms / 1000)
    return array.array("h", [int(amp * math.sin(i / 8)) for i in range(n)]).tobytes()


def _quiet_pcm(ms: int, rate: int = 16000) -> bytes:
    return b"\x00\x00" * int(rate * ms / 1000)


def _svc(on_text=None, whisper_model=None):
    return VoiceLoopbackService(on_text=on_text or (lambda t: None),
                                whisper_model=whisper_model)


def test_g1_devices_empty_without_pyaudiowpatch(monkeypatch):
    monkeypatch.setattr(vl, "_HAS_PW", False)
    assert list_loopback_devices() == []


def test_g2_start_degrades_gracefully(monkeypatch):
    """PyAudioWPatch 缺失 → start False + 不运行(降级契约)"""
    monkeypatch.setattr(vl, "_HAS_PW", False)
    svc = _svc()
    assert svc.start() is False
    assert svc.is_running is False


def test_g3_transcribe_pipeline(tmp_path, monkeypatch):
    """转写链: 段落队列 → mock whisper → 过滤 → on_text 回调"""
    got = []
    svc = _svc(on_text=got.append)  # 不注入共享模型 → 走 _own_model(FakeModel)

    class FakeModel:
        def transcribe(self, audio, language=None, beam_size=1, vad_filter=True):
            class Seg:
                text = "你们打大龙小心点"
            return iter([Seg()]), None

    svc._own_model = FakeModel()
    # 直调单段转写(循环体抽出后的纯入口; 队列调度由 G5 侧覆盖)
    svc._transcribe_one(_make_pcm(1500), 16000, 1, 1.0)
    assert got == ["你们打大龙小心点"], got
    assert svc.stats["recognized"] == 1


def test_g4_short_and_noise_filtered():
    """纯标点/音符误识别被过滤"""
    assert _has_words("。。。") is False
    assert _has_words("♪♪") is False
    assert _has_words("打龙") is True


def test_g5_queue_overflow_drops_oldest():
    """队列满丢最旧段(实时性优先), 不阻塞采集"""
    svc = _svc()
    svc.is_running = True
    for i in range(25):  # 队列容量 20 → 溢出 5 段
        svc._enqueue_segment(_make_pcm(900), 16000, 1, 1.0)
    assert svc.stats["segments"] == 25
    assert svc.stats["dropped"] == 5
    assert svc._seg_queue.qsize() == 20


def test_g6_rms_gate():
    """能量门: 响亮帧过门, 静音帧不过"""
    assert _rms(_make_pcm(100, amp=3000)) > vl._RMS_GATE
    assert _rms(_quiet_pcm(100)) < vl._RMS_GATE
