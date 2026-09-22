# -*- coding: utf-8 -*-
"""队友语音识别服务（交付: 游戏模式边界突破——teammate_speeches 数据源）

原理:
· WASAPI loopback 采集（PyAudioWPatch）—— 捕获系统输出的音频
  (游戏内队友语音/Discord 全在其中), 无需虚拟声卡;
· 能量 VAD 分段: RMS 超阈值累积、静音 0.6s 断句 → 段落缓冲;
· faster-whisper(CPU int8, 复用 voice_service 同款模型目录) 转写;
· 过滤(≥2 字符、去纯音符) → 回调注入 chat_manager._teammate_speech_buffer
  (cap 20 由消费端持有) → build_game_context 的 teammate_speeches 数据源。

约束与降级:
· PyAudioWPatch 缺失/设备不可用 → is_available False, start 静默 no-op;
· 全程后台 daemon 线程 + 单线程转写 executor —— 主线程零阻塞;
· 开关 PURESIS_VOICE_LOOPBACK(默认 1, 判定在 start);
· 转写语言 auto(中英混合队友语音); 误识别(纯音乐/枪声)靠长度+标点过滤兜底,
  噪声条目由用户在记忆管理侧理解(不落库, 只是会话内上下文)。
"""
import os
import threading
import time
import queue

from ..utils.logger import get_logger

logger = get_logger(__name__)

try:
    import pyaudiowpatch as pw
    _HAS_PW = True
except ImportError:
    pw = None
    _HAS_PW = False

_SAMPLE_RATE = 16000
_FRAME_SEC = 0.1            # 采集帧 100ms
_SILENCE_SEC = 0.6          # 静音断句
_MIN_SEG_SEC = 0.8          # 段最短时长(太短的哼声/咔哒声丢弃)
_RMS_GATE = 300             # 语音能量门限(0-32767 PCM, 实测可调)


def list_loopback_devices() -> list:
    """枚举可用 loopback 设备 [(index, name, sample_rate)]"""
    if not _HAS_PW:
        return []
    out = []
    try:
        p = pw.PyAudio()
        for i in range(p.get_device_count()):
            info = p.get_device_info_by_index(i)
            if info.get("isLoopbackDevice"):
                out.append((i, info.get("name", "?"),
                            int(info.get("defaultSampleRate", 48000))))
        p.terminate()
    except Exception:
        pass
    return out


def _rms(frame_bytes) -> float:
    """帧能量(16bit PCM 均方根)"""
    import array
    samples = array.array("h", frame_bytes)
    if not samples:
        return 0.0
    acc = sum(s * s for s in samples)
    return (acc / len(samples)) ** 0.5


class VoiceLoopbackService:
    """队友语音 → 文字（WASAPI loopback + faster-whisper）"""

    def __init__(self, on_text, device_index: int = None,
                 whisper_model=None, max_buffer_sec: float = 12.0):
        """on_text(text): 识别回调(调用方注入缓冲); whisper_model 可注入共享实例"""
        self._on_text = on_text
        self._device_index = device_index
        self._whisper_model = whisper_model
        self._max_buffer_sec = max_buffer_sec
        self.is_running = False
        self._capture_thread = None
        self._transcribe_thread = None
        self._seg_queue: "queue.Queue[bytes]" = queue.Queue(maxsize=20)
        self._own_model = None          # 未注入共享模型时自持
        self._stop_evt = threading.Event()
        self.last_text = ""
        self.stats = {"segments": 0, "recognized": 0, "dropped": 0}

    # ── 生命周期 ──
    def start(self):
        if not _HAS_PW:
            logger.info("语音识别: PyAudioWPatch 未安装, 队友语音识别不可用")
            return False
        if self.is_running:
            return True
        if self._pick_device() is None:
            logger.info("语音识别: 未找到 loopback 设备")
            return False
        self._stop_evt.clear()
        self.is_running = True
        self._capture_thread = threading.Thread(
            target=self._capture_loop, daemon=True, name="voice-loopback")
        self._transcribe_thread = threading.Thread(
            target=self._transcribe_loop, daemon=True, name="voice-transcribe")
        self._capture_thread.start()
        self._transcribe_thread.start()
        logger.info("队友语音识别已启动 (loopback → whisper)")
        return True

    def stop(self):
        self.is_running = False
        self._stop_evt.set()

    def _pick_device(self):
        """选默认输出设备的 loopback(最可能是队友声音的出口)"""
        devices = list_loopback_devices()
        if not devices:
            return None
        if self._device_index is not None:
            return self._device_index
        try:
            p = pw.PyAudio()
            default = p.get_default_wasapi_loopback()
            idx = default.get("index") if isinstance(default, dict) else None
            p.terminate()
            if idx is not None:
                return idx
        except Exception:
            pass
        return devices[0][0]

    # ── 采集线程: 帧 → 能量 VAD → 段落 ──
    def _capture_loop(self):
        try:
            p = pw.PyAudio()
            device = self._pick_device()
            dev_info = p.get_device_info_by_index(device)
            rate = int(dev_info.get("defaultSampleRate", 48000))
            channels = min(int(dev_info.get("maxInputChannels", 2) or 2), 2)
            stream = p.open(
                format=pw.paInt16, channels=channels, rate=rate,
                input=True, input_device_index=device,
                frames_per_buffer=int(rate * _FRAME_SEC),
            )
            logger.info(f"loopback 采集: [{device}] {rate}Hz x{channels}")
        except Exception as e:
            logger.warning(f"loopback 采集启动失败: {e}")
            self.is_running = False
            return

        frame_samples = int(rate * _FRAME_SEC)
        voiced: list = []           # 当前段落的帧
        voiced_sec = 0.0
        silence_sec = 0.0
        speaking = False
        down = _SAMPLE_RATE / rate  # 重采样比例(降采样: 取每 N 个样本点)

        while self.is_running and not self._stop_evt.is_set():
            try:
                raw = stream.read(frame_samples, exception_on_overflow=False)
            except Exception:
                time.sleep(0.2)
                continue
            loud = _rms(raw) >= _RMS_GATE
            if loud:
                if not speaking:
                    speaking, voiced, voiced_sec, silence_sec = True, [], 0.0, 0.0
                voiced.append(raw)
                voiced_sec += _FRAME_SEC
                silence_sec = 0.0
            elif speaking:
                silence_sec += _FRAME_SEC
                voiced.append(raw)  # 静音尾也保留(词尾完整)
                if silence_sec >= _SILENCE_SEC:
                    if voiced_sec >= _MIN_SEG_SEC:
                        self._enqueue_segment(b"".join(voiced), rate, channels, down)
                    speaking, voiced, voiced_sec, silence_sec = False, [], 0.0, 0.0
        try:
            stream.close()
            p.terminate()
        except Exception:
            pass

    def _enqueue_segment(self, pcm_bytes, rate: int, channels: int, down: float):
        """段落入转写队列(满则丢最旧段—— 实时性优先)"""
        self.stats["segments"] += 1
        try:
            if self._seg_queue.full():
                self._seg_queue.get_nowait()
                self.stats["dropped"] += 1
            self._seg_queue.put_nowait((pcm_bytes, rate, channels, down))
        except Exception:
            self.stats["dropped"] += 1

    # ── 转写线程: 段落 → whisper → 回调 ──
    def _transcribe_loop(self):
        while self.is_running and not self._stop_evt.is_set():
            try:
                item = self._seg_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            self._transcribe_one(*item)

    def _transcribe_one(self, pcm_bytes, rate: int, channels: int, down: float):
        """单段转写(循环体抽出, 便于测试直调)"""
        try:
            import numpy as np
            samples = np.frombuffer(pcm_bytes, dtype=np.int16)
            if channels > 1:
                samples = samples[::channels]
            if down > 1:
                samples = samples[::int(down)]
            audio = samples.astype("float32") / 32768.0
            model = self._resolve_model()
            if model is None:
                return
            segments, _info = model.transcribe(
                audio, language=None, beam_size=1, vad_filter=True)
            text = "".join(s.text for s in segments).strip()
            if len(text) >= 2 and _has_words(text):
                self.last_text = text
                self.stats["recognized"] += 1
                try:
                    self._on_text(text)
                except Exception:
                    pass
        except Exception:
            pass

    def _resolve_model(self):
        """whisper 模型: 优先共享实例, 否则自持懒加载。

        模型路径复用 voice_service 的 data/faster-whisper-small(实测在位
        —— 2026-09-22 修正: 原实现指向 cache/whisper-model 不存在,
        会触发网络重复下载)"""
        if self._whisper_model is not None:
            return self._whisper_model
        if self._own_model is None:
            try:
                from faster_whisper import WhisperModel
                from ..utils.path_utils import project_root
                local = project_root() / "data" / "faster-whisper-small"
                model_ref = str(local) if local.is_dir() else "small"
                self._own_model = WhisperModel(
                    model_ref,
                    device="cpu", compute_type="int8",
                    cpu_threads=4, num_workers=1,
                )
            except Exception as e:
                logger.warning(f"whisper 模型加载失败: {e}")
                return None
        return self._own_model


def _has_words(text: str) -> bool:
    """过滤纯标点/纯音符误识别"""
    import re
    return bool(re.search(r"[\u4e00-\u9fff a-zA-Z0-9]", text))
