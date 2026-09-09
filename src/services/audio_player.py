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
            # 尝试常见位置
            for p in ['C:/ffmpeg/bin/ffmpeg.exe',
                      'F:/ffmpeg-8.1-full_build/bin/ffmpeg.exe',
                      'D:/ffmpeg/bin/ffmpeg.exe']:
                if os.path.exists(p):
                    self._ffmpeg = p
                    break
        if not self._ffmpeg:
            return False

        self._inited = True
        return True

    def play_file(self, filepath: str, blocking: bool = True) -> bool:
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
        raw, _ = proc.communicate(timeout=30)
        if proc.returncode != 0 or len(raw) < 100:
            return False

        data = np.frombuffer(raw, dtype=np.float32).copy()
        if len(data) == 0:
            return False

        self._stop_flag = False
        self._playing = True

        try:
            with self._play_lock:
                self._sd.stop()
                self._sd.play(data, 24000)
            if blocking:
                try:
                    self._sd.wait()
                except Exception:
                    pass
                if self._stop_flag:
                    return False
                return True
            return True
        except Exception:
            return False
        finally:
            self._playing = False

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
