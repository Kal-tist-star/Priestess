"""语音服务 - 语音输入输出"""

import os
from ..utils.logger import get_logger
from .speech_synthesis import SpeechSynthesisMixin
logger = get_logger(__name__)
import sys
import time
import json
import threading
from pathlib import Path

# 预导入 edge_tts，避免首次 TTS 请求时 import 卡顿
try:
    import edge_tts
except ImportError:
    edge_tts = None

# 共享 VOSK 模型缓存（避免 VoiceService 和 AudioRoutingService 各加载一份）
_shared_vosk_model = None
_shared_vosk_lock = threading.Lock()


def get_shared_vosk_model():
    """返回缓存的 VOSK 模型实例，供多个服务共享（避免 84MB 双份加载）"""
    global _shared_vosk_model
    with _shared_vosk_lock:
        return _shared_vosk_model


def _set_shared_vosk_model(model):
    global _shared_vosk_model
    with _shared_vosk_lock:
        _shared_vosk_model = model
import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal
from .audio_player import AudioPlayer
from ..utils.path_utils import cache_root, find_python, project_root

# 所有模型路径统一使用应用根目录的绝对路径，避免 CWD 不同导致找不到模型
_BASE = project_root()

# EXE 打包模式下，数据可能在 _internal/ 子目录
def _data_dir(path: str) -> Path:
    """返回数据目录路径，兼容 EXE 打包和开发模式

    优先级: <exe 旁或项目根>/path > <_internal>/path。
    main.py 的 setup_environment 打包时**刻意不复制**那几个大模型目录
    （SenseVoice 896MB + whisper 464MB + vosk 65MB），它们只存在于
    `_internal/`，所以这里的回落是**唯一**能找到它们的路径 —— 别删。
    """
    d = _BASE / path
    if d.is_dir():
        return d
    # EXE 模式：尝试 _internal/ 子目录
    if getattr(sys, 'frozen', False):
        internal = _BASE / "_internal" / path
        if internal.is_dir():
            return internal
    return d

# VOSK 模型路径（优先大模型提高识别率，不可用时回退小模型）
_VOSK_LARGE_SRC = _data_dir("data/vosk-model-cn-0.22")
_VOSK_SMALL_SRC = _data_dir("data/vosk-model-small-cn-0.22")
_VOSK_MODEL_SRC = None  # 运行时确定：大模型优先
_VOSK_MODEL_DIR = None

# Whisper small 模型路径
_WHISPER_MODEL_SRC = _data_dir("data/faster-whisper-small")
_WHISPER_MODEL_DIR = None

# Whisper large-v3 模型路径（GPU 用户推荐）
# 优先检查 data/ 下，再检查 huggingface_cache/（旧版下载路径）
_WHISPER_LARGE_SRC = _data_dir("data/faster-whisper-large-v3")
_WHISPER_LARGE_HF = _data_dir("data/huggingface_cache/keepitsimple/faster-whisper-large-v3")
_WHISPER_LARGE_DIR = None

# SenseVoice 模型路径（阿里达摩院，专为中文优化，~200MB 从 ModelScope 下载）
_SENSEVOICE_MODEL_SRC = _data_dir("data/SenseVoiceSmall")


def _find_large_model():
    """查找 large-v3 模型目录，检查 model.bin 大小确保完整"""
    for candidate in [_WHISPER_LARGE_SRC, _WHISPER_LARGE_HF]:
        p = str(candidate)
        if os.path.isdir(p):
            mb = os.path.join(p, "model.bin")
            try:
                if os.path.getsize(mb) > 100 * 1024 * 1024:  # >100MB 才认为是完整模型
                    return p
            except OSError:
                pass
    return None


def _normalize_audio(audio: np.ndarray, target_rms: float = 2000) -> np.ndarray:
    """音频归一化：将 RMS 缩放到目标值，提高识别准确率

    仅在输入为 float 类型时做归一化；int16 输入直接原样返回，
    避免逐块归一化导致的 int16 溢出和语音包络破坏。
    """
    if audio.dtype == np.int16:
        return audio
    current_rms = np.sqrt(np.mean(audio.astype(np.float64) ** 2))
    if current_rms < 1:
        return audio
    gain = min(target_rms / current_rms, 10.0)
    result = np.clip(audio.astype(np.float64) * gain, -1.0, 1.0).astype(audio.dtype)
    return result


def _apply_mic_boost(audio: np.ndarray, noise_rms: float, target_snr: float = 15.0) -> np.ndarray:
    """麦克风增益：根据噪声基底自动提升音量，确保语音信号足够强

    - 计算当前 RMS，如果太低则放大到目标 SNR 水平
    - 安全裁剪防止削波失真
    - 仅处理 int16 输入（麦克风原始数据）
    """
    if audio.dtype != np.int16:
        return audio
    current_rms = np.sqrt(np.mean(audio.astype(np.float64) ** 2))
    if current_rms < 10:
        return audio  # 几乎是静音，保持不变
    target_rms = noise_rms * target_snr
    if current_rms >= target_rms * 0.8:
        return audio  # 已经足够响亮
    gain = min(target_rms / max(current_rms, 1), 8.0)
    boosted = np.clip(audio.astype(np.float64) * gain, -32768, 32767).astype(np.int16)
    return boosted


def _calibrate_noise_floor(stream, chunk: int, rate: int, duration: float = 0.5) -> float:
    """测量环境噪声 RMS 作为静音检测基线"""
    import pyaudio as pa
    chunks_to_read = max(1, int(rate / chunk * duration))
    rms_values = []
    for _ in range(chunks_to_read):
        try:
            data = stream.read(chunk, exception_on_overflow=False)
            audio = np.frombuffer(data, dtype=np.int16).astype(np.float64)
            rms = np.sqrt(np.mean(audio ** 2))
            rms_values.append(rms)
        except Exception:
            pass
    if not rms_values:
        return 100.0
    return float(np.mean(rms_values))


def _model_needs_update(src: str, dst: str) -> bool:
    """检查源目录是否比目标更新（避免每次启动都复制模型）"""
    try:
        src_time = os.path.getmtime(src)
        dst_time = os.path.getmtime(dst)
        return src_time > dst_time + 1  # 1秒容差
    except Exception:
        return True  # 目标不存在或无法读取 → 需要复制


class VoiceService(SpeechSynthesisMixin, QObject):
    """语音服务：语音识别 (STT) + 语音合成 (TTS)

    - STT: VOSK 离线识别（通话模式）→ Google Web Speech API（回退）
    - TTS: edge-tts 异步合成 → pygame 播放
    主线程只接收信号，杜绝 UI 卡死。
    """

    text_recognized = pyqtSignal(str)
    partial_text = pyqtSignal(str)  # 实时部分识别结果
    recording_status = pyqtSignal(bool)
    speaking_status = pyqtSignal(bool)
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._recording_active = False
        self.is_speaking = False
        self._recording_thread = None

        # STT — VOSK
        self._vosk_model = None
        self._vosk_ready = False

        # STT — Whisper（更高精度）
        self._whisper_model = None

        # STT — Silero VAD（神经网络语音活动检测，替代 RMS 静音检测）
        self._vad_model = None

        # STT — Google
        self._google_ready = False

        # TTS — 单次会话共享一个临时目录
        self._temp_dir = None
        self._stop_event = threading.Event()
        self._init_temp_dir()
        self._player = AudioPlayer()
        # 游戏语音路由
        self._routing_service = None

    def _init_temp_dir(self):
        """创建本次会话的TTS临时目录（放在程序 cache/ 下，不放C盘）"""
        _cache = cache_root() / "tts"
        _cache.mkdir(parents=True, exist_ok=True)
        # 清理上次残留
        import shutil as _su
        for old in _cache.iterdir():
            try:
                if old.is_dir():
                    _su.rmtree(old, ignore_errors=True)
                else:
                    old.unlink()
            except Exception:
                pass
        self._temp_dir = str(_cache)

    # =========================================================
    # 语音识别 (STT) — 通话模式
    # =========================================================

    def start_recording(self, call_mode=False):
        """开始录音
        call_mode=False: 🎤 模式，持续录直到 stop_recording()
        call_mode=True:  📞 模式，逐句识别后自动停止
        """
        with self._lock:
            if self._recording_active:
                return
            self._recording_active = True

        self.recording_status.emit(True)

        self._recording_thread = threading.Thread(
            target=self._record_sync, args=(call_mode,), daemon=True
        )
        self._recording_thread.start()

    def stop_recording(self):
        """停止录音：再次点击🎤退出通话模式，触发识别"""
        with self._lock:
            self._recording_active = False
        # 不立即 emit recording_status(False)，等线程结束信号

    # ---------------------------------------------------------
    # VOSK 离线识别（通话模式）
    # ---------------------------------------------------------

    def _ensure_vosk(self) -> bool:
        """初始化 VOSK 模型（大模型优先 → 小模型回退，自动处理中文路径）"""
        if self._vosk_ready:
            return True
        try:
            global _VOSK_MODEL_SRC, _VOSK_MODEL_DIR
            if _VOSK_MODEL_DIR is None:
                # 优先选大模型（识别率高），不可用时回退小模型
                src = None
                for candidate in [_VOSK_LARGE_SRC, _VOSK_SMALL_SRC]:
                    c_str = str(candidate)
                    logger.info(f"Checking VOSK: {c_str} exists={os.path.isdir(c_str)}")
                    if os.path.isdir(c_str) and any(candidate.iterdir()):
                        src = c_str
                        logger.info(f"VOSK using: {candidate.name}")
                        break
                if src is None:
                    logger.info("VOSK model not found")
                    self._emit_error("VOSK 语音模型未找到，请检查模型文件")
                    return False
                _VOSK_MODEL_SRC = Path(src)

                # VOSK 原生代码不支持中文路径 → 复制到 cache 目录
                if any(ord(c) > 127 for c in src):
                    import shutil
                    dst = os.path.join(str(cache_root()), "vosk-model")
                    if not os.path.isdir(dst) or _model_needs_update(src, dst):
                        shutil.rmtree(dst, ignore_errors=True)
                        shutil.copytree(src, dst)
                    _VOSK_MODEL_DIR = Path(dst)
                else:
                    _VOSK_MODEL_DIR = _VOSK_MODEL_SRC

            model_dir = str(_VOSK_MODEL_DIR)
            if not os.path.isdir(model_dir) or not any(Path(model_dir).iterdir()):
                return False

            from vosk import Model
            self._vosk_model = Model(model_dir)
            _set_shared_vosk_model(self._vosk_model)
            self._vosk_ready = True
            logger.info(f"VOSK loaded OK ({model_dir})")
            return True
        except Exception as e:
            logger.info(f"VOSK init failed: {e}")
            return False

    def _ensure_vad(self) -> bool:
        """加载 Silero VAD 模型（~1.5MB），用于神经网络语音活动检测

        优先从本地缓存加载 JIT 模型，其次尝试 torch.hub（GitHub），
        均失败则回退 RMS。
        """
        if self._vad_model is not None:
            return True
        try:
            import torch

            # 方案1：检查本地缓存的 JIT 文件（避免网络下载）
            import os as _os
            local_jit = _os.path.join(
                str(cache_root()), "silero_vad.jit"
            )
            if _os.path.exists(local_jit):
                self._vad_model = torch.jit.load(local_jit)
                logger.info("Silero VAD loaded from local cache")
                return True

            # 方案2：torch.hub 下载（需要 GitHub 访问）
            self._vad_model, _ = torch.hub.load(
                repo_or_dir='snakers4/silero-vad',
                model='silero_vad',
                force_reload=False,
                onnx=False,
                trust_repo=True,
            )
            # 缓存 JIT 文件供下次启动使用
            try:
                import shutil as _su
                hub_dir = _os.path.expanduser(
                    "~/.cache/torch/hub/snakers4_silero-vad_master"
                )
                src_jit = _os.path.join(hub_dir, "files", "silero_vad.jit")
                if _os.path.exists(src_jit):
                    _os.makedirs(_os.path.dirname(local_jit), exist_ok=True)
                    _su.copy2(src_jit, local_jit)
            except Exception:
                pass
            return True
        except Exception as e:
            logger.info(f"Silero VAD load failed: {e}")
            return False

    def _ensure_whisper(self) -> bool:
        """初始化 Whisper 模型——GPU 优先 large-v3，CPU 回退 small"""
        if self._whisper_model is not None:
            return True
        try:
            import torch
            gpu_available = torch.cuda.is_available()
            logger.info(f"CUDA available: {gpu_available}")
        except Exception as e:
            logger.info(f"torch import failed: {e}")
            gpu_available = False

        # 选择模型目录和配置
        if gpu_available:
            large_path = _find_large_model()
            logger.info(f"large_path: {large_path}")
            model_src = Path(large_path) if large_path else _WHISPER_MODEL_SRC
            device = 'cuda'
            compute_type = 'float16'
            desc = 'large-v3 (GPU)' if large_path else 'small (GPU)'
        else:
            model_src = _WHISPER_MODEL_SRC
            device = 'cpu'
            compute_type = 'int8_float32'
            desc = 'small (CPU)'

        try:
            global _WHISPER_MODEL_DIR, _WHISPER_LARGE_DIR
            src = str(model_src)
            logger.info(f"Loading Whisper from: {src}")
            logger.info(f"  dir exists: {os.path.isdir(src)}")
            if not os.path.isdir(src):
                return False
            # 中文路径处理（缓存副本，放在程序 cache/ 下）
            if any(ord(c) > 127 for c in src):
                import shutil as _su
                dst = os.path.join(str(cache_root()), "whisper-model")
                if not os.path.isdir(dst) or _model_needs_update(src, dst):
                    _su.rmtree(dst, ignore_errors=True)
                    _su.copytree(src, dst)
                cache_dir = dst
            else:
                cache_dir = src

            if not os.path.isdir(cache_dir):
                logger.info(f"  cache_dir missing: {cache_dir}")
                return False

            _fw = __import__('faster_whisper', fromlist=['WhisperModel'])
            logger.info(f"  device={device}, compute_type={compute_type}")
            self._whisper_model = _fw.WhisperModel(
                cache_dir, device=device, compute_type=compute_type,
                cpu_threads=4, num_workers=1
            )
            logger.info(f"Whisper {desc} loaded OK")
            return True
        except Exception as e:
            logger.info(f"Whisper init failed: {e}")
            # GPU 模式下失败，回退 CPU + small
            if gpu_available:
                try:
                    import shutil as _su
                    src = str(_WHISPER_MODEL_SRC)
                    if not os.path.isdir(src):
                        return False
                    if any(ord(c) > 127 for c in src):
                        dst = os.path.join(str(cache_root()), "whisper-model")
                        if not os.path.isdir(dst) or _model_needs_update(src, dst):
                            _su.rmtree(dst, ignore_errors=True)
                            _su.copytree(src, dst)
                        src = dst
                    _fw = __import__('faster_whisper', fromlist=['WhisperModel'])
                    self._whisper_model = _fw.WhisperModel(
                        src, device='cpu', compute_type='int8_float32',
                        cpu_threads=4, num_workers=1
                    )
                    logger.info("Whisper small (CPU fallback) loaded OK")
                    return True
                except Exception as e2:
                    logger.info(f"Whisper CPU fallback also failed: {e2}")
            return False

    def _record_vosk_utterance(self) -> str:
        """VOSK 逐句识别：自适应静音检测 + 麦克风增益 + 末尾补帧"""
        import pyaudio as pa
        from vosk import KaldiRecognizer

        logger.info("VOSK 开始录音...")

        CHUNK = 2000
        RATE = 16000
        SILENCE_SEC = 0.9
        MIN_SPEECH_SEC = 0.5
        SPEECH_HANGOVER = 3

        rec = KaldiRecognizer(self._vosk_model, RATE)
        rec.SetWords(True)
        try:
            p = pa.PyAudio()
            stream = p.open(format=pa.paInt16, channels=1, rate=RATE,
                            input=True, frames_per_buffer=CHUNK)
        except Exception:
            return ""

        noise_rms = _calibrate_noise_floor(stream, CHUNK, RATE, duration=0.8)
        silence_threshold = max(noise_rms * 2.0, 70.0)
        logger.debug(f"VOSK 噪声={noise_rms:.0f}, 阈值={silence_threshold:.0f}")

        result_text = ""
        silence_chunks = 0
        hangover = 0
        silence_target = int(RATE / CHUNK * SILENCE_SEC)
        frames_count = 0
        speech_started = False
        start_time = time.time()

        try:
            while self._is_recording():
                data = stream.read(CHUNK, exception_on_overflow=False)
                # 麦克风增益
                audio_chunk = np.frombuffer(data, dtype=np.int16)
                audio_chunk = _apply_mic_boost(audio_chunk, noise_rms, target_snr=10.0)
                data = audio_chunk.tobytes()
                frames_count += 1

                rms = np.sqrt(np.mean(audio_chunk.astype(np.float64) ** 2))

                if rec.AcceptWaveform(data):
                    result = json.loads(rec.Result())
                    text = result.get("text", "")
                    if text:
                        result_text += text + " "
                        speech_started = True
                    self.partial_text.emit(result_text.strip())
                else:
                    partial = json.loads(rec.PartialResult())
                    ptext = partial.get("partial", "")
                    if ptext:
                        speech_started = True
                        self.partial_text.emit((result_text + " " + ptext).strip())

                if speech_started and rms < silence_threshold:
                    if hangover > 0:
                        hangover -= 1
                    else:
                        silence_chunks += 1
                else:
                    silence_chunks = 0
                    hangover = SPEECH_HANGOVER

                if speech_started and frames_count > int(RATE / CHUNK * MIN_SPEECH_SEC) and silence_chunks >= silence_target:
                    break
                if time.time() - start_time > 15:
                    break
        finally:
            stream.stop_stream()
            stream.close()
            p.terminate()

        final = json.loads(rec.FinalResult())
        final_text = final.get("text", "")
        if final_text:
            result_text += final_text
        print(f"[VOSK] Result: '{result_text.strip()}'")
        return result_text.strip()

    def _record_vosk_continuous(self) -> str:
        """VOSK 持续录音：实时发射部分识别结果，直到 stop_recording()"""
        import pyaudio as pa
        from vosk import KaldiRecognizer

        CHUNK = 2000
        RATE = 16000
        SAFETY_TIMEOUT = 120

        rec = KaldiRecognizer(self._vosk_model, RATE)
        rec.SetWords(True)
        p = pa.PyAudio()

        stream = p.open(format=pa.paInt16, channels=1, rate=RATE,
                        input=True, frames_per_buffer=CHUNK)

        # 校准环境噪声基线
        noise_rms = _calibrate_noise_floor(stream, CHUNK, RATE, duration=0.3)

        result_text = ""
        last_partial = ""
        start = time.time()

        try:
            while self._is_recording() and (time.time() - start) < SAFETY_TIMEOUT:
                data = stream.read(CHUNK, exception_on_overflow=False)

                if rec.AcceptWaveform(data):
                    result = json.loads(rec.Result())
                    text = result.get("text", "")
                    if text:
                        result_text += text + " "
                        # 发射部分结果，用户可实时看到
                        try:
                            self.partial_text.emit(result_text.strip())
                        except Exception:
                            pass
                else:
                    # 发射未完成的中间结果
                    partial = json.loads(rec.PartialResult())
                    ptext = partial.get("partial", "")
                    if ptext and ptext != last_partial:
                        last_partial = ptext
                        try:
                            display = (result_text + " " + ptext).strip()
                            self.partial_text.emit(display)
                        except Exception:
                            pass
        finally:
            stream.stop_stream()
            stream.close()
            p.terminate()

        final = json.loads(rec.FinalResult())
        final_text = final.get("text", "")
        if final_text:
            result_text += final_text

        return result_text.strip()

    def _record_whisper_utterance(self) -> str:
        """Whisper 单句识别：Silero VAD + 麦克风增益 + 预加重 + VAD 过滤转录"""
        import pyaudio as pa
        import torch

        CHUNK = 512   # Silero VAD 原生帧大小（32ms @ 16kHz）
        RATE = 16000
        FORMAT = pa.paInt16
        CHANNELS = 1
        SILENCE_SEC = 1.0         # 停顿时长（稍长避免句中停顿误切）
        MIN_SPEECH_SEC = 0.2      # 最短有效语音（降低以捕获短句）
        MAX_UTTERANCE_SEC = 20    # 单句上限
        SPEECH_HANGOVER = 8       # 语音结束后保留帧数（防止尾音截断）

        logger.info("Whisper 打开麦克风...")
        p = pa.PyAudio()
        try:
            stream = p.open(format=FORMAT, channels=CHANNELS, rate=RATE,
                            input=True, frames_per_buffer=CHUNK)
        except Exception as e:
            logger.error(f"麦克风打开失败: {e}")
            p.terminate()
            return ""

        logger.info("麦克风就绪，校准噪声...")
        frames = []
        silence_frames = 0
        hangover_counter = 0
        silence_target = int(RATE / CHUNK * SILENCE_SEC)
        min_speech_frames = int(RATE / CHUNK * MIN_SPEECH_SEC)
        speech_started = False
        start_time = time.time()
        vad_ok = self._ensure_vad()

        # 校准：采集 1.0s 环境噪声（比之前 0.8s 更充分）
        noise_rms = 100.0
        noise_samples = []
        calib_frames = int(RATE / CHUNK * 1.0)
        for _ in range(calib_frames):
            try:
                d = stream.read(CHUNK, exception_on_overflow=False)
                frames.append(d)
                noise_samples.append(np.sqrt(np.mean(
                    np.frombuffer(d, dtype=np.int16).astype(np.float64) ** 2
                )))
            except Exception:
                pass
        if noise_samples:
            noise_rms = float(np.mean(noise_samples))
            logger.debug(f"噪声基线: {noise_rms:.0f} RMS")

        # VAD 阈值：Silero 用 0.35（比之前 0.45 更灵敏），RMS 回退用 1.8x noise
        vad_threshold = 0.35
        rms_threshold = max(noise_rms * 1.8, 60.0)
        print(f"[WhisperRec] VAD={'Silero' if vad_ok else 'RMS'}, "
              f"vad_thresh={vad_threshold}, rms_thresh={rms_threshold:.0f}")

        chunk_count = calib_frames
        try:
            while self._is_recording():
                data = stream.read(CHUNK, exception_on_overflow=False)
                frames.append(data)
                chunk_count += 1

                if vad_ok:
                    audio_f32 = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
                    t = torch.from_numpy(audio_f32)
                    with torch.no_grad():
                        prob = self._vad_model(t, RATE).item()
                    is_speech = prob > vad_threshold
                else:
                    rms = np.sqrt(np.mean(
                        np.frombuffer(data, dtype=np.int16).astype(np.float64) ** 2
                    ))
                    is_speech = rms > rms_threshold

                if is_speech:
                    if not speech_started:
                        print(f"[WhisperRec] Speech detected at chunk {chunk_count} "
                              f"(prob={prob:.2f})" if vad_ok else f"(rms={rms:.0f})")
                    speech_started = True
                    silence_frames = 0
                    hangover_counter = SPEECH_HANGOVER
                elif speech_started:
                    if hangover_counter > 0:
                        hangover_counter -= 1
                    else:
                        silence_frames += 1

                if speech_started and len(frames) >= min_speech_frames and silence_frames >= silence_target:
                    # 再多收几帧确保尾音完整
                    for _ in range(4):
                        try:
                            d = stream.read(CHUNK, exception_on_overflow=False)
                            frames.append(d)
                        except Exception:
                            pass
                    print(f"[WhisperRec] Silence detected, stopping ({len(frames)} frames)")
                    break

                if time.time() - start_time > MAX_UTTERANCE_SEC:
                    logger.info("最大语音时长已到")
                    break
        finally:
            stream.stop_stream()
            stream.close()
            p.terminate()

        # 去掉校准帧
        speech_frames = frames[calib_frames:]
        print(f"[WhisperRec] Speech frames: {len(speech_frames)} (calib: {calib_frames}), "
              f"speech_started={speech_started}")
        if len(speech_frames) < min_speech_frames:
            logger.debug("语音帧太少，跳过")
            return ""

        # 拼接 → int16 → 麦克风增益 → float32 → 预加重
        raw = np.frombuffer(b''.join(speech_frames), dtype=np.int16)
        # 麦克风增益：如果语音太弱则放大
        raw = _apply_mic_boost(raw, noise_rms, target_snr=12.0)
        raw = raw.astype(np.float32) / 32768.0
        # 去直流分量
        raw = raw - np.mean(raw)
        # 预加重（增强高频辅音，提升中文声母识别率）
        raw = np.append(raw[0], raw[1:] - 0.97 * raw[:-1])
        # 归一化防止削波
        peak = np.max(np.abs(raw))
        if peak > 0.005:
            raw = raw / peak * 0.95

        print(f"[WhisperRec] Transcribing {len(raw) / RATE:.1f}s audio...")

        try:
            segments, _ = self._whisper_model.transcribe(
                raw,
                beam_size=5,
                best_of=5,
                temperature=0.0,
                vad_filter=True,
                vad_parameters=dict(
                    threshold=0.5,
                    min_speech_duration_ms=200,
                    min_silence_duration_ms=300,
                ),
                without_timestamps=True,
                condition_on_previous_text=False,
            )
            text = ' '.join(seg.text for seg in segments)
            print(f"[WhisperRec] Result: '{text}'")
            return text.strip()
        except Exception as e:
            logger.error(f"[WhisperRec] Transcription failed: {e}")
            return ""

    # ---------------------------------------------------------
    # SenseVoice 离线识别（阿里达摩院，中文专优）
    # ---------------------------------------------------------

    def _ensure_sensevoice(self) -> bool:
        """初始化 SenseVoice 模型（比 Whisper small 更准确，比 VOSK 效果好得多）"""
        if hasattr(self, '_sensevoice_model') and self._sensevoice_model is not None:
            return True
        model_dir = str(_SENSEVOICE_MODEL_SRC)
        if not os.path.isdir(model_dir) or not os.path.exists(
            os.path.join(model_dir, 'model.pt')
        ):
            return False
        try:
            from funasr import AutoModel
            self._sensevoice_model = AutoModel(
                model=model_dir,
                disable_pbar=True,
                device='cpu',
            )
            logger.info("SenseVoice 已加载")
            return True
        except Exception as e:
            logger.error(f"SenseVoice 初始化失败: {e}")
            return False

    def _record_sensevoice_utterance(self) -> str:
        """SenseVoice 单句识别：录制 → 麦克风增益 → 转录（阿里达摩院中文专优）"""
        import pyaudio as pa

        CHUNK = 2000          # 更小 chunk 提高 VAD 响应速度
        RATE = 16000
        SILENCE_SEC = 1.0     # 与 Whisper 一致
        MIN_SPEECH_SEC = 0.2
        MAX_UTTERANCE_SEC = 20
        SPEECH_HANGOVER = 5   # 语音结束后保留帧数

        p = pa.PyAudio()
        try:
            stream = p.open(format=pa.paInt16, channels=1, rate=RATE,
                            input=True, frames_per_buffer=CHUNK)
        except Exception as e:
            logger.error(f'[SenseVoice] Mic open failed: {e}')
            p.terminate()
            return ''

        # 校准噪声基线（1.0s，更充分）
        noise_rms = _calibrate_noise_floor(stream, CHUNK, RATE, duration=1.0)
        silence_threshold = max(noise_rms * 1.8, 60.0)
        silence_target = int(RATE / CHUNK * SILENCE_SEC)
        min_speech_chunks = int(RATE / CHUNK * MIN_SPEECH_SEC)
        print(f'[SenseVoice] Noise={noise_rms:.0f}, threshold={silence_threshold:.0f}')

        frames = []
        silence_chunks = 0
        hangover = 0
        speech_started = False
        start_time = time.time()

        try:
            while self._is_recording():
                data = stream.read(CHUNK, exception_on_overflow=False)
                frames.append(data)
                rms = np.sqrt(np.mean(
                    np.frombuffer(data, dtype=np.int16).astype(np.float64) ** 2
                ))
                is_speech = rms > silence_threshold

                if is_speech:
                    speech_started = True
                    silence_chunks = 0
                    hangover = SPEECH_HANGOVER
                elif speech_started:
                    if hangover > 0:
                        hangover -= 1
                    else:
                        silence_chunks += 1

                if speech_started and len(frames) >= min_speech_chunks and silence_chunks >= silence_target:
                    # 多收几帧确保尾音完整
                    for _ in range(3):
                        try:
                            d = stream.read(CHUNK, exception_on_overflow=False)
                            frames.append(d)
                        except Exception:
                            pass
                    break
                if time.time() - start_time > MAX_UTTERANCE_SEC:
                    break
        finally:
            stream.stop_stream()
            stream.close()
            p.terminate()

        if len(frames) < min_speech_chunks:
            return ''

        audio = np.frombuffer(b''.join(frames), dtype=np.int16)
        # 最短时长检查：至少 0.3s 有效语音
        if len(audio) < RATE * 0.3:
            print(f'[SenseVoice] Too short ({len(audio)/RATE:.1f}s), skipping')
            return ''
        # 麦克风增益
        audio = _apply_mic_boost(audio, noise_rms, target_snr=12.0)
        audio_f32 = audio.astype(np.float32) / 32768.0
        # 去直流
        audio_f32 = audio_f32 - np.mean(audio_f32)

        print(f'[SenseVoice] Transcribing {len(audio_f32) / RATE:.1f}s audio...')

        try:
            result = self._sensevoice_model.generate(
                audio_f32,
                language='zh',
                use_itn=True,
            )
            if result and len(result) > 0:
                text = result[0].get('text', '')
                if '>' in text:
                    text = text.rsplit('>', 1)[-1] if text.startswith('<') else text
                print(f'[SenseVoice] Result: "{text}"')
                return text.strip()
        except Exception as e:
            logger.error(f'[SenseVoice] Transcription failed: {e}')

        return ''

    # ---------------------------------------------------------
    # Google Web Speech 在线回退
    # ---------------------------------------------------------

    def _ensure_google_stt(self):
        """初始化 speech_recognition（每次新建 Microphone 避免状态冲突）"""
        try:
            import speech_recognition as sr
            self._recognizer = sr.Recognizer()
            mic = sr.Microphone()
            # 用独立实例做噪声校准，不缓存 mic 对象
            with mic as source:
                self._recognizer.adjust_for_ambient_noise(source, duration=0.5)
            return mic
        except Exception as e:
            self._emit_error(f"语音识别初始化失败: {e}")
            return None

    # ---------------------------------------------------------
    # 统一录音入口
    # ---------------------------------------------------------

    def _record_sync(self, call_mode=False):
        """录音与识别（后台线程）
        call_mode=True: 逐句识别后立即返回（通话模式）
        """

        # 提前导入避免 except 块中 NameError
        try:
            import speech_recognition as sr
            _sr_available = True
        except ImportError:
            sr = None
            _sr_available = False

        result_text = None
        offline_available = False
        try:
            if call_mode:
                # 通话模式 STT 链路：SenseVoice（中文专优）→ Whisper → VOSK
                logger.info("通话模式开始")
                if self._ensure_sensevoice():
                    logger.info("SenseVoice 就绪，监听中...")
                    offline_available = True
                    result_text = self._record_sensevoice_utterance()
                    if result_text:
                        print(f"[Voice] SenseVoice OK: '{result_text}'")
                        self.text_recognized.emit(result_text)
                        return
                    print("[Voice] SenseVoice empty, trying Whisper...")
                else:
                    print("[Voice] SenseVoice unavailable, trying Whisper...")

                if self._ensure_whisper():
                    logger.info("Whisper 就绪，监听中...")
                    offline_available = True
                    result_text = self._record_whisper_utterance()
                    if result_text:
                        print(f"[Voice] Whisper OK: '{result_text}'")
                        self.text_recognized.emit(result_text)
                        return
                    print("[Voice] Whisper empty, trying VOSK...")
                else:
                    print("[Voice] Whisper unavailable, trying VOSK...")

                if self._ensure_vosk():
                    logger.info("VOSK 就绪，监听中...")
                    offline_available = True
                    result_text = self._record_vosk_utterance()
                    if result_text:
                        print(f"[Voice] VOSK OK: '{result_text}'")
                        self.text_recognized.emit(result_text)
                        return
                    print("[Voice] VOSK empty")
                else:
                    print("[Voice] VOSK unavailable")

                logger.warning("所有语音引擎均无结果")

                # 离线模型可用但未检测到语音 → 静默返回，通话模式会自动重启录音
                if offline_available:
                    return
            else:
                # 🎤 模式：用 VOSK 持续录音
                if self._ensure_vosk():
                    offline_available = True
                    result_text = self._record_vosk_continuous()
                    if result_text:
                        self.text_recognized.emit(result_text)
                        return

            # 离线模型都不可用 → 回退 Google（国内大概率被墙）
            if not offline_available and _sr_available:
                mic = self._ensure_google_stt()
                if mic is None:
                    self._emit_error("未检测到麦克风，请检查麦克风权限")
                    return

                with mic as source:
                    self._recognizer.adjust_for_ambient_noise(source, duration=0.3)
                    audio = self._recognizer.listen(
                        source, timeout=15, phrase_time_limit=20
                    )

                if not self._is_recording():
                    return

                try:
                    result_text = self._recognizer.recognize_google(
                        audio, language="zh-CN"
                    )
                except sr.UnknownValueError:
                    self._emit_error("无法识别语音内容，请重试")
                    return
                except sr.RequestError as e:
                    self._emit_error(f"语音识别网络不通（Google 国内不可用）: {e}")
                    return
            elif not offline_available:
                self._emit_error("未检测到语音识别引擎，请检查模型文件")
                return

        except Exception as e:
            if _sr_available and isinstance(e, sr.WaitTimeoutError):
                self._emit_error("未检测到语音，请靠近麦克风后重试")
            else:
                self._emit_error(f"录音失败: {e}")
                import traceback
                traceback.print_exc()
        finally:
            with self._lock:
                self._recording_active = False
            self.recording_status.emit(False)

        if result_text and result_text.strip():
            self.text_recognized.emit(result_text.strip())

    # =========================================================
    # 语音合成 (TTS) — edge-tts + pygame
    # =========================================================

    def download_whisper_model(self) -> bool:
        """后台下载 Whisper small 模型（~466MB，从 ModelScope 国内镜像），通话模式需要"""
        import urllib.request
        try:
            dst = str(_WHISPER_MODEL_SRC)
            if os.path.isdir(dst) and os.path.exists(os.path.join(dst, "model.bin")):
                return True
            os.makedirs(dst, exist_ok=True)
            base = "https://www.modelscope.cn/api/v1/models/pengzhendong/faster-whisper-small/repo?Revision=master&FilePath="
            self._emit_error("正在下载高精度语音模型（~466MB），仅首次需要…")
            for fname in ["config.json", "tokenizer.json", "vocabulary.txt", "model.bin"]:
                local = os.path.join(dst, fname)
                if not os.path.exists(local):
                    urllib.request.urlretrieve(base + fname, local)
            self._emit_error("高精度语音模型就绪")
            return True
        except Exception as e:
            self._emit_error(f"语音模型下载失败，通话将使用 VOSK 回退")
            return False

    def download_whisper_large_model(self) -> bool:
        """后台下载 Whisper large-v3 模型（~3GB），GPU 用户推荐"""
        try:
            dst = str(_WHISPER_LARGE_SRC)
            if _find_large_model() is not None:
                return True  # 已存在（可能在 HF 缓存或其他路径）
            os.makedirs(dst, exist_ok=True)
            self._emit_error("正在下载高精度语音模型 large-v3（~3GB），仅首次需要…")

            # 使用 huggingface_hub 国内镜像下载
            try:
                from huggingface_hub import snapshot_download
            except ImportError:
                self._emit_error("缺少 huggingface_hub，请执行 pip install huggingface_hub")
                return False

            os.environ.setdefault('HF_ENDPOINT', 'https://hf-mirror.com')
            cache_dir = snapshot_download(
                'keepitsimple/faster-whisper-large-v3',
                local_dir=dst,
                local_dir_use_symlinks=False,
                resume_download=True,
            )
            self._emit_error("高精度语音模型 large-v3 就绪")
            return True
        except Exception as e:
            self._emit_error(f"large-v3 模型下载失败，将使用 small 回退: {e}")
            return False

    def preload_rvc(self):
        """应用启动时预加载引擎（后台静默）"""
        import threading
        # RVC 服务器暂时禁用
        # threading.Thread(target=self._ensure_rvc_server, daemon=True).start()
        threading.Thread(target=self._ensure_vad, daemon=True).start()
        threading.Thread(target=self._ensure_sensevoice, daemon=True).start()
        threading.Thread(target=self._ensure_whisper, daemon=True).start()
        # VOSK 预加载（EXE 模式关键引擎）
        threading.Thread(target=self._ensure_vosk, daemon=True).start()
        # 判断是否有 GPU，有则后台下载 large-v3
        try:
            import torch
            if torch.cuda.is_available():
                if _find_large_model() is None:
                    threading.Thread(target=self.download_whisper_large_model, daemon=True).start()
            elif not os.path.isdir(str(_WHISPER_MODEL_SRC)):
                threading.Thread(target=self.download_whisper_model, daemon=True).start()
        except Exception:
            if not os.path.isdir(str(_WHISPER_MODEL_SRC)):
                threading.Thread(target=self.download_whisper_model, daemon=True).start()

    def _ensure_rvc_server(self):
        """启动 RVC 常驻服务器（如果未运行）"""
        if hasattr(self, "_rvc_process") and self._rvc_process is not None:
            if self._rvc_process.poll() is None:
                return

        import subprocess, sys
        rvc_script = str(project_root() / "scripts" / "rvc_server.py")

        python_exe = self._find_python()

        popen_kwargs = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        # 后台启动，首次加载需要几秒
        self._rvc_process = subprocess.Popen(
            [python_exe, rvc_script, "-p", "9870", "-d", "cuda"],
            **popen_kwargs,
        )
        # 不阻塞等待，后台启动


    @staticmethod
    def _find_python() -> str:
        from ..utils.path_utils import find_python
        return find_python()

    @staticmethod
    def _find_exe(name: str) -> str | None:
        """查找可执行文件（搜索：EXE内部目录 → PATH → 常见位置）"""
        import shutil as _shutil
        # 1) EXE 打包模式：_internal 目录（便携部署，优先级最高）
        if getattr(sys, 'frozen', False):
            internal = os.path.join(os.path.dirname(sys.executable), '_internal')
            candidate = os.path.join(internal, f'{name}.exe')
            if os.path.exists(candidate):
                return candidate
        # 2) PATH 环境变量
        found = _shutil.which(name)
        if found:
            return found
        # 3) 常见安装位置
        if sys.platform == 'win32':
            common_dirs = [
                f'C:/ffmpeg/bin/{name}.exe',
                f'C:/Program Files/{name}/{name}.exe',
                f'C:/Program Files (x86)/{name}/{name}.exe',
            ]
            for p in common_dirs:
                if os.path.exists(p):
                    return p
        return None

    def _get_voice_params(self, persona_name: str = None):
        """获取人设对应的 edge-tts 语音参数"""
        if not persona_name:
            return "zh-CN-XiaoxiaoNeural", "+0%", "+0Hz"

        try:
            from config.default_personas import PERSONA_DETAILS

            persona_map = {
                "普瑞赛斯": "puresis",
                "凯尔希": "kelsier",
                "银狼": "silver_wolf",
                "流萤": "flare",
            }
            key = persona_map.get(persona_name)
            if key and key in PERSONA_DETAILS:
                v = PERSONA_DETAILS[key].get("voice", {})
                return (
                    v.get("edge_tts_voice", "zh-CN-XiaoxiaoNeural"),
                    v.get("edge_tts_rate", "+0%"),
                    v.get("edge_tts_pitch", "+0Hz"),
                )
        except Exception:
            pass

        try:
            if not hasattr(self, '_persona_manager'):
                from src.models.persona import PersonaManager
                self._persona_manager = PersonaManager()
            persona = self._persona_manager.get_persona(persona_name)
            if persona:
                return persona.voice_name, persona.voice_rate, persona.voice_pitch
        except Exception:
            pass

        return "zh-CN-XiaoxiaoNeural", "+0%", "+0Hz"

    # =========================================================
    # 生命周期
    # =========================================================

    def cleanup(self):
        """应用关闭时清理临时文件和进程"""
        with self._lock:
            self._recording_active = False
        if hasattr(self, "_rvc_process") and self._rvc_process:
            try:
                self._rvc_process.terminate()
                self._rvc_process.wait(timeout=5)
            except Exception:
                pass
        if self._temp_dir and os.path.exists(self._temp_dir):
            try:
                import shutil as _su
                _su.rmtree(self._temp_dir, ignore_errors=True)
            except Exception:
                pass
            self._temp_dir = None

    # =========================================================
    # 工具方法
    # =========================================================

    def _is_recording(self) -> bool:
        with self._lock:
            return self._recording_active

    def _emit_error(self, msg: str):
        try:
            self.error_occurred.emit(msg)
        except Exception:
            pass

    @property
    def is_recording(self) -> bool:
        """公开访问录音状态（通话模式使用）"""
        return self._recording_active

    @property
    def recognizer(self):
        return None  # 不再暴露 recognizer
