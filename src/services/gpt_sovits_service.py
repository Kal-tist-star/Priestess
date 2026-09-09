"""GPT-SoVITS few-shot 语音服务 — 客户端

通过 HTTP 调用 D:\\普瑞塞斯\\GPT-SoVITS-1007-cu124\\api_v2.py（端口 9881，需单独启动）。
银狼使用 few-shot 微调权重（729 条语音训练）；服务端刚启动时加载的是预训练零样本权重，
首次合成前通过 /set_* 端点热切换到微调权重（权重以 ASCII 路径 D:/sw_ft 存放，
因服务端对 URL 中的中文路径解码会乱码）。

参考音频与 CosyVoice 共用 data/reference_audio/<角色> 目录。
"""

import os

import requests
from PyQt5.QtCore import QObject, pyqtSignal

from ..utils.logger import get_logger
from ..utils.path_utils import project_root

logger = get_logger(__name__)

_API_BASE = "http://127.0.0.1:9881"
_REFERENCE_DIR = project_root() / "data" / "reference_audio"

# 只有银狼训练了 few-shot 权重；其他角色走 CosyVoice
_FT_PERSONAS = {"银狼"}

# 微调权重（ASCII 路径 — 服务端 URL 参数中文会乱码，见 启动GPT-SoVITS服务.bat 的复制步骤）
_FT_GPT_WEIGHTS = "D:/sw_ft/silver_wolf-e4.ckpt"
_FT_SOVITS_WEIGHTS = "D:/sw_ft/silver_wolf_e8_s1480.pth"

# 银狼的参考组合（v1_multi_aux，试听定稿）：voice.wav 主参考 + 3 条辅参考
_PERSONA_REFS = {
    "银狼": {
        "primary": "voice.wav",
        "aux": ["ref_2.wav", "ref_3.wav", "ref_4.wav"],
        "prompt_txt": "transcript.txt",
    },
}


class GptSovitsService(QObject):
    """GPT-SoVITS 语音服务（HTTP 客户端）"""

    error_occurred = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ft_loaded = False

    def supports(self, persona_name: str) -> bool:
        """该人设是否配置了 few-shot 权重"""
        return persona_name in _FT_PERSONAS

    def is_ready(self) -> bool:
        try:
            requests.get(f"{_API_BASE}/tts", timeout=2)
            return True
        except Exception:
            return False

    def _ensure_finetuned(self) -> bool:
        """热切换到微调权重（幂等）；失败返回 False（调用方回退 CosyVoice）"""
        if self._ft_loaded:
            return True
        try:
            for endpoint, path in (
                ("set_gpt_weights", _FT_GPT_WEIGHTS),
                ("set_sovits_weights", _FT_SOVITS_WEIGHTS),
            ):
                r = requests.get(
                    f"{_API_BASE}/{endpoint}", params={"weights_path": path}, timeout=60,
                )
                if "success" not in r.text:
                    logger.warning(f"{endpoint} 失败: {r.text[:120]}")
                    return False
            self._ft_loaded = True
            return True
        except Exception as e:
            logger.warning(f"加载微调权重失败: {e}")
            return False

    def synthesize(self, text: str, persona_name: str = None) -> str:
        """合成语音，返回 WAV 文件路径；失败返回 None"""
        cfg = _PERSONA_REFS.get(persona_name)
        if cfg is None:
            return None
        if not self._ensure_finetuned():
            return None
        ref_dir = _REFERENCE_DIR / "silver_wolf"
        prompt_txt = (ref_dir / cfg["prompt_txt"]).read_text(encoding="utf-8-sig").strip()
        payload = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": str(ref_dir / cfg["primary"]),
            "aux_ref_audio_paths": [str(ref_dir / a) for a in cfg["aux"]],
            "prompt_text": prompt_txt,
            "prompt_lang": "zh",
            "text_split_method": "cut5",
            "media_type": "wav",
            "parallel_infer": True,
            "batch_size": 1,
            "speed_factor": 1.0,
            "seed": -1,
            "top_k": 5,
            "top_p": 1.0,
            "temperature": 1.0,
            "repetition_penalty": 1.35,
        }
        try:
            resp = requests.post(f"{_API_BASE}/tts", json=payload, timeout=120)
            if resp.status_code == 200 and len(resp.content) > 100:
                out_dir = project_root() / "cache" / "gpt_sovits"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = str(out_dir / f"gs_{os.urandom(4).hex()}.wav")
                with open(out_path, "wb") as f:
                    f.write(resp.content)
                return out_path
            self.error_occurred.emit(f"GPT-SoVITS 合成失败: HTTP {resp.status_code}")
        except Exception as e:
            self.error_occurred.emit(f"GPT-SoVITS 合成失败: {e}")
        return None
