"""音频路由服务 — 游戏语音聊天集成

功能：
  1. AI 语音 → VB-Cable → Discord 麦克风 → 队友听到 AI
  2. WASAPI 回环捕获 → 队友语音识别 → 喂给 AI 上下文

使用方法：
  - 装 VB-Cable 驱动后自动检测设备
  - 进入「游戏通话」模式后自动启用路由
"""

import os
from ..utils.logger import get_logger
logger = get_logger(__name__)
import sys
import json
import time
import threading
import numpy as np
from pathlib import Path
from PyQt5.QtCore import QObject, pyqtSignal


class AudioRoutingService(QObject):
    """音频路由：AI ↔ 游戏语音聊天"""

    teammate_text_ready = pyqtSignal(str)  # 队友语音识别结果
    loopback_error = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._enabled = False              # 是否启用路由
        self._vb_cable_playback_id = None   # VB-Cable 播放设备(0 out, >0 in → 我们往里写)
        self._vb_cable_capture_id = None    # VB-Cable 录音设备(>0 out, 0 in → Discord 读)
        self._loopback_device_id = None     # WASAPI 回环捕获设备
        self._loopback_stream = None
        self._loopback_thread = None
        self._stop_loopback = threading.Event()
        self._lock = threading.Lock()

        # VOSK 模型（识别队友语音）
        self._vosk_model = None
        self._vosk_ready = False
        self._vosk_lock = threading.Lock()

        # 检测设备
        self._detect_devices()

    # ---------------------------------------------------------
    # 设备检测
    # ---------------------------------------------------------

    def _detect_devices(self):
        """自动查找 VB-Cable 和音频回环设备

        回环设备检测优先级：
          1. WASAPI 输出设备（作为输入打开 → 系统自动启用 loopback）
          2. WDM-KS 中的 Stereo Mix / 立体声混音
          3. VB-Audio Cable Output 作为回环（需用户将游戏音频路由到 VB-Cable Input）
        """
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            hostapis = sd.query_hostapis()

            # 先建立 hostapi 名称索引
            wasapi_idx = wdmks_idx = None
            for i, api in enumerate(hostapis):
                name_lower = api['name'].lower()
                if 'wasapi' in name_lower:
                    wasapi_idx = i
                elif 'wdm-ks' in name_lower:
                    wdmks_idx = i

            for i, dev in enumerate(devices):
                name = dev['name']
                name_lower = name.lower()

                # VB-Cable 播放端：我们把 AI 音频写进去（输出通道 > 0）
                # 兼容多种命名: "CABLE Input" / "Output (VB-Audio Point)" / "VB-Audio Point"
                if dev['max_output_channels'] > 0 and (
                    'cable input' in name_lower
                    or ('vb-audio' in name_lower and 'cable output' not in name_lower)
                ):
                    if self._vb_cable_playback_id is None:
                        self._vb_cable_playback_id = i

                # VB-Cable 录音端：Discord 从这里读麦克风（输入通道 > 0）
                if dev['max_input_channels'] > 0 and (
                    'cable output' in name_lower
                    or ('vb-audio' in name_lower and 'input' in name_lower)
                ):
                    if self._vb_cable_capture_id is None:
                        self._vb_cable_capture_id = i

                # --- 回环设备检测 ---
                api_idx = dev['hostapi']

                # 优先级1：WASAPI 输出设备 → 以输入方式打开即为 loopback
                if api_idx == wasapi_idx and dev['max_output_channels'] > 0:
                    if self._loopback_device_id is None:
                        if self._test_loopback_input(i, dev):
                            self._loopback_device_id = i

                # 优先级2：WDM-KS 立体声混音 / Stereo Mix
                if self._loopback_device_id is None and api_idx == wdmks_idx:
                    is_loopback_keyword = any(kw in name_lower for kw in (
                        'stereo mix', 'wave out mix', 'what u hear',
                        'loopback', '立体声混音',
                    ))
                    if is_loopback_keyword and dev['max_input_channels'] > 0:
                        self._loopback_device_id = i

            # 优先级3：如果以上都没找到，回退到 VB-Cable Output 作为回环
            # （用户需将游戏/Discord 音频输出到 VB-Cable Input 才能被捕获）
            if self._loopback_device_id is None and self._vb_cable_capture_id is not None:
                self._loopback_device_id = self._vb_cable_capture_id

        except Exception:
            pass

    @staticmethod
    def _test_loopback_input(device_id, dev):
        """测试是否能以输入模式打开一个输出设备（WASAPI loopback 的关键）"""
        try:
            import sounddevice as sd
            # 短暂打开测试stream，成功后立即关闭
            sr = int(dev.get('default_samplerate', 48000))
            for ch in [2, 1, dev.get('max_output_channels', 2)]:
                try:
                    stream = sd.InputStream(
                        device=device_id, channels=ch, samplerate=sr,
                        blocksize=1024, dtype='float32',
                    )
                    stream.close()
                    return True
                except Exception:
                    continue
            return False
        except Exception:
            return False

    @property
    def vb_cable_available(self) -> bool:
        """VB-Cable 是否已安装"""
        return self._vb_cable_playback_id is not None

    def get_device_list(self) -> list:
        """获取可用输出设备列表（供设置界面选择）"""
        try:
            import sounddevice as sd
            devices = sd.query_devices()
            return [
                {"id": i, "name": dev['name'], "channels": dev['max_output_channels']}
                for i, dev in enumerate(devices)
                if dev['max_output_channels'] > 0 and 'mme' in dev['hostapi']
            ]
        except Exception:
            return []

    # ---------------------------------------------------------
    # AI 语音 → VB-Cable 路由
    # ---------------------------------------------------------

    def route_audio_to_game(self, wav_path: str):
        """将 AI 语音播放到 VB-Cable，让队友听到（后台线程）"""
        if not self._enabled or self._vb_cable_playback_id is None:
            return

        try:
            import soundfile as sf
            import sounddevice as sd

            data, sr = sf.read(wav_path)
            # 转单声道
            if len(data.shape) > 1:
                data = np.mean(data, axis=1)

            sd.play(data, sr, device=self._vb_cable_playback_id, blocking=True)
        except Exception as e:
            logger.warning(f"VB-Cable 路由失败: {e}")

    @property
    def loopback_available(self) -> bool:
        """回环捕获是否可用"""
        return self._loopback_device_id is not None

    # ---------------------------------------------------------
    # 回环捕获（听队友说话）
    # ---------------------------------------------------------

    def start_loopback(self):
        """开始捕获系统音频输出（队友在 Discord 里的声音）"""
        if self._loopback_thread and self._loopback_thread.is_alive():
            return
        if self._loopback_device_id is None:
            self.loopback_error.emit("未检测到回环设备，队友语音捕获不可用。"
                                     "请安装 VB-Cable 或启用立体声混音。")
            return
        # 在启动音频流之前预加载 VOSK 模型，避免在实时回调中阻塞
        self._ensure_vosk()
        self._stop_loopback.clear()
        self._loopback_thread = threading.Thread(
            target=self._loopback_worker, daemon=True
        )
        self._loopback_thread.start()

    def stop_loopback(self):
        """停止系统音频捕获"""
        self._stop_loopback.set()
        if self._loopback_thread:
            self._loopback_thread.join(timeout=2)
            self._loopback_thread = None

    def _loopback_worker(self):
        """后台：捕获系统音频输出（队友语音）→ 累积缓冲 → VOSK 识别"""
        import sounddevice as sd

        loopback_id = self._loopback_device_id
        if loopback_id is None:
            self.loopback_error.emit("未找到回环设备，队友语音捕获不可用")
            return

        try:
            dev = sd.query_devices()[loopback_id]
            # 使用设备原生采样率（避免采样率不匹配报错）
            RATE = int(dev.get('default_samplerate', 44100))
            VOSK_RATE = 16000
            CHUNK = int(RATE * 0.125)  # 125ms 块，减少延迟
            channels = min(dev['max_input_channels'], 2)
            logger.info(f"回环捕获: device={loopback_id}, "
                  f"name={dev['name']}, rate={RATE}, ch={channels}")

            buffer = np.zeros(0, dtype=np.float32)
            pending = []          # 待识别队列：(audio, rate)
            pending_lock = threading.Lock()
            resample_ratio = VOSK_RATE / RATE

            def callback(indata, frames, time_info, status):
                nonlocal buffer
                if status:
                    return
                mono = np.mean(indata, axis=1) if indata.ndim > 1 else indata
                rms = np.sqrt(np.mean(mono ** 2))
                if rms > 0.005:  # 有声音
                    buffer = np.concatenate([buffer, mono])
                    if len(buffer) > RATE * 15:
                        with pending_lock:
                            pending.append((buffer[:int(RATE * 10)].copy(), RATE))
                        buffer = buffer[int(RATE * 5):]
                else:
                    if len(buffer) > RATE * 1.0:
                        with pending_lock:
                            pending.append((buffer.copy(), RATE))
                    buffer = np.zeros(0, dtype=np.float32)

            with sd.InputStream(
                samplerate=RATE,
                device=loopback_id,
                channels=channels,
                blocksize=CHUNK,
                callback=callback,
                dtype='float32',
            ):
                logger.info("回环捕获已启动")
                while not self._stop_loopback.is_set():
                    time.sleep(0.5)
                    items = []
                    with pending_lock:
                        if pending:
                            items = list(pending)
                            pending.clear()
                    for audio_chunk, chunk_rate in items:
                        # 重采样到 VOSK 需要的 16kHz
                        if chunk_rate != VOSK_RATE:
                            try:
                                import scipy.signal
                                target_len = int(len(audio_chunk) * VOSK_RATE / chunk_rate)
                                audio_chunk = scipy.signal.resample(audio_chunk, target_len)
                            except ImportError:
                                # 简易线性重采样回退
                                indices = np.linspace(
                                    0, len(audio_chunk) - 1,
                                    int(len(audio_chunk) * VOSK_RATE / chunk_rate)
                                ).astype(np.int32)
                                audio_chunk = audio_chunk[indices]
                        text = self._recognize_speech(audio_chunk, VOSK_RATE)
                        if text:
                            self.teammate_text_ready.emit(text)

        except Exception as e:
            logger.warning(f"回环捕获异常: {e}")
            self.loopback_error.emit(f"回环捕获失败: {e}")

    # ---------------------------------------------------------
    # 队友语音识别（VOSK）
    # ---------------------------------------------------------

    def _ensure_vosk(self) -> bool:
        """初始化 VOSK 模型——优先复用 VoiceService 的共享实例"""
        with self._vosk_lock:
            if self._vosk_ready:
                return True
            try:
                # 尝试获取 VoiceService 已加载的共享模型（避免双份 42MB 内存）
                from ..services.voice_service import get_shared_vosk_model
                shared = get_shared_vosk_model()
                if shared is not None:
                    self._vosk_model = shared
                    self._vosk_ready = True
                    return True

                # 共享模型尚未加载，自行加载
                from ..utils.path_utils import project_root
                _base = project_root()
                model_dir_src = _base / "data" / "vosk-model-small-cn-0.22"

                src_str = str(model_dir_src)
                if any(ord(c) > 127 for c in src_str):
                    import shutil
                    dst = os.path.join(str(_base / "cache" / "vosk-model-routing"))
                    if not os.path.isdir(dst) or not any(Path(dst).iterdir()):
                        shutil.rmtree(dst, ignore_errors=True)
                        shutil.copytree(src_str, dst)
                    model_dir = Path(dst)
                else:
                    model_dir = model_dir_src

                if not model_dir.exists() or not any(model_dir.iterdir()):
                    return False

                from vosk import Model
                from ..services.voice_service import _set_shared_vosk_model
                self._vosk_model = Model(str(model_dir))
                _set_shared_vosk_model(self._vosk_model)  # 写入共享缓存
                self._vosk_ready = True
                return True
            except Exception:
                return False

    def _recognize_speech(self, audio: np.ndarray, rate: int) -> str:
        """用 VOSK 识别一段语音"""
        if not self._ensure_vosk():
            return ""

        try:
            from vosk import KaldiRecognizer
            rec = KaldiRecognizer(self._vosk_model, rate)

            # float32 [-1, 1] → int16
            audio_int16 = (audio * 32767).astype(np.int16)
            if rec.AcceptWaveform(audio_int16.tobytes()):
                result = json.loads(rec.Result())
                return result.get("text", "")
            else:
                result = json.loads(rec.FinalResult())
                return result.get("text", "")
        except Exception:
            return ""

    # ---------------------------------------------------------
    # 开关
    # ---------------------------------------------------------

    def enable(self, enabled: bool):
        """启用/停用游戏语音路由"""
        self._enabled = enabled
        if not enabled:
            self.stop_loopback()
            try:
                import sounddevice as sd
                sd.stop()
            except Exception:
                pass
        else:
            # 启用时自动启动回环捕获（如果可用）
            if self.loopback_available:
                self.start_loopback()
            else:
                logger.info("回环捕获不可用，仅启用 AI→游戏 语音路由")

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    # ---------------------------------------------------------
    # 清理
    # ---------------------------------------------------------

    def cleanup(self):
        self.enable(False)
