"""统一音频播放器

使用 ffmpeg 解码 → sounddevice 播放，彻底避免 MP3 解码问题。
所有音频播放必须经过此单例。
"""

import threading
import time
import os
import subprocess
import sys
import numpy as np


class AudioPlayer:
    """线程安全的音频播放器（单例，ffmpeg 解码 + sounddevice 播放）"""

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    inst = super().__new__(cls)
                    inst._play_lock = threading.Lock()
                    inst._playing = False
                    inst._stop_flag = False
                    inst._inited = False
                    inst._sd = None
                    inst._ffmpeg = None
                    cls._instance = inst
        return cls._instance

    @classmethod
    def preload(cls):
        """主线程预初始化"""
        inst = cls()
        inst._ensure_init()

    def _ensure_init(self):
        if self._inited:
            return True
        try:
            import sounddevice as sd
            self._sd = sd
        except ImportError:
            return False

        # 找 ffmpeg
        import shutil
        self._ffmpeg = shutil.which('ffmpeg')
        if not self._ffmpeg:
            # 尝试常见位置 + 配置自定义位置 + 打包目录(EXE 同层与 _internal)
            from ..utils.path_utils import bundle_root, get_configured_str
            bundle_dir = str(bundle_root())
            exe_dir = os.path.dirname(sys.executable)
            candidates = ['C:/ffmpeg/bin/ffmpeg.exe',
                          'F:/ffmpeg-8.1-full_build/bin/ffmpeg.exe',
                          'D:/ffmpeg/bin/ffmpeg.exe']
            configured = get_configured_str("ffmpeg_path", "FFMPEG_PATH")
            if configured:
                candidates.insert(0, configured)
            if getattr(sys, 'frozen', False) and bundle_dir:
                # 打包内置的 ffmpeg（只读资源区）—— 走 bundle_root() 而不是裸
                # sys._MEIPASS，路径规则只留一处（见 path_utils 的两根说明）
                candidates.append(os.path.join(bundle_dir, 'ffmpeg.exe'))
            if exe_dir:
                candidates.append(os.path.join(exe_dir, 'ffmpeg.exe'))
            for p in candidates:
                if os.path.exists(p):
                    self._ffmpeg = p
                    break
        if not self._ffmpeg:
            return False

        self._inited = True
        return True

    def play_file(self, filepath: str, blocking: bool = True, *, on_started=None) -> bool:
        """播放音频文件（支持 MP3/WAV/OGG，ffmpeg 解码为原始 PCM）"""
        if not self._ensure_init() or not os.path.exists(filepath):
            return False

        popen_kwargs = dict(
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        if sys.platform == 'win32':
            popen_kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW

        proc = subprocess.Popen(
            [self._ffmpeg, '-y', '-i', filepath,
             '-ac', '1', '-ar', '24000', '-f', 'f32le',
             '-loglevel', 'error', 'pipe:1'],
            **popen_kwargs,
        )
        try:
            raw, _ = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            # 解码卡死: 杀进程, 避免线程挂起 + 调用方漏清理
            proc.kill()
            try:
                proc.communicate(timeout=5)
            except Exception:
                pass
            return False
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
            return False

        if proc.returncode != 0 or len(raw) < 100:
            return False

        data = np.frombuffer(raw, dtype=np.float32).copy()
        if len(data) == 0:
            return False

        # 解码期间收到停止请求 → 不播放
        if self._stop_flag:
            return False

        self._playing = True

        try:
            with self._play_lock:
                self._sd.stop()
                self._sd.play(data, 24000)
            if on_started is not None:
                on_started()
            if not blocking:
                return True
            # 带停止响应与超时的等待(原 _sd.wait() 无超时, 声卡异常会永久挂起)
            deadline = time.time() + len(data) / 24000 + 15
            while time.time() < deadline:
                if self._stop_flag:
                    self._sd.stop()
                    return False
                try:
                    stream = self._sd.get_stream()
                except Exception:
                    stream = None
                if stream is None or not getattr(stream, 'active', False):
                    break
                time.sleep(0.05)
            return not self._stop_flag
        except Exception:
            return False
        finally:
            self._playing = False

    def reset_stop(self):
        """清除停止标志(每次新的朗读开始前调用)"""
        self._stop_flag = False

    def stop(self):
        """停止播放（线程安全）"""
        self._stop_flag = True
        try:
            if self._inited and self._sd is not None:
                self._sd.stop()
        except Exception:
            pass
        self._playing = False

    def cleanup(self):
        self.stop()

    @property
    def is_playing(self) -> bool:
        return self._playing
