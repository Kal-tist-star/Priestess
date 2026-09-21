"""CosyVoice 2 零样本语音克隆服务 — 客户端

通过 HTTP 调用 scripts/cosyvoice_server.py（需单独启动）。
参考音频放在 data/reference_audio/<角色目录>/voice.wav + transcript.txt。
"""

import os

import requests
from PyQt5.QtCore import QObject, pyqtSignal

from ..utils.logger import get_logger
from ..utils.path_utils import project_root

logger = get_logger(__name__)

_API_BASE = "http://127.0.0.1:9885"
_REFERENCE_DIR = project_root() / "data" / "reference_audio"

# 人设名 -> 参考音频目录名
_PERSONA_DIRS = {
    "银狼": "silver_wolf",
    "流萤": "flare",
    "凯尔希": "kelsier",
    "普瑞赛斯": "puresis",
}


class CosyVoiceService(QObject):
    """CosyVoice 语音克隆服务（HTTP 客户端）"""

    error_occurred = pyqtSignal(str)

    # 本机服务禁走系统代理(同 gpt_sovits_service: 代理会把「上游拒绝」包成 502)
    _SESSION = requests.Session()
    _SESSION.trust_env = False

    def is_ready(self) -> bool:
        try:
            r = self._SESSION.get(f"{_API_BASE}/health", timeout=1)
            return r.status_code == 200
        except Exception:
            return False

    def get_reference_audio(self, persona_name: str):
        """返回 (参考音频路径, 参考文本)；缺参考音频返回 (None, None)"""
        subdir = _PERSONA_DIRS.get(persona_name, persona_name)
        d = _REFERENCE_DIR / subdir
        wav = d / "voice.wav"
        txt = d / "transcript.txt"
        if wav.exists() and txt.exists():
            return str(wav), txt.read_text(encoding="utf-8").strip()
        return None, None

    def synthesize(self, text: str, persona_name: str = None) -> str:
        """合成语音，返回 WAV 文件路径；失败返回 None"""
        prompt_wav, prompt_text = self.get_reference_audio(persona_name)
        if not prompt_wav:
            self.error_occurred.emit(f"缺少 {persona_name} 的参考音频，请放到 {_REFERENCE_DIR}")
            return None
        try:
            # connect 3s 快速失败; read 放宽(模型冷启动首次加载可达数分钟)
            resp = self._SESSION.post(
                f"{_API_BASE}/synthesize",
                json={"text": text, "prompt_text": prompt_text, "prompt_wav": prompt_wav},
                timeout=(3, 300),
            )
            if resp.status_code == 200 and len(resp.content) > 100:
                out_dir = project_root() / "cache" / "cosyvoice"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = str(out_dir / f"cv_{os.urandom(4).hex()}.wav")
                with open(out_path, "wb") as f:
                    f.write(resp.content)
                return out_path
        except Exception as e:
            self.error_occurred.emit(f"CosyVoice 合成失败: {e}")
        return None
