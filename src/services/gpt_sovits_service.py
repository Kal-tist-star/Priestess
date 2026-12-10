"""同一 GPT-SoVITS 实例的桌面与 QQ 合成入口。"""

import os
import threading
import time
from typing import Optional

import requests
from PyQt6.QtCore import QObject, pyqtSignal

from ..utils.logger import get_logger
from ..utils.path_utils import cache_root, data_root, get_configured_str, project_root

logger = get_logger(__name__)

# 微调权重目录（必须是 ASCII 路径 — 服务端 URL 参数中文会乱码）。
# 覆盖链: settings.json paths.gpt_sovits_ft_dir > 环境变量 GPT_SOVITS_FT_DIR >
# 默认值（权重放在当前项目盘符根下的 sw_ft，全 ASCII）。如目录下权重缺失则回退零样本权重。
_FT_DIR = get_configured_str(
    "gpt_sovits_ft_dir", "GPT_SOVITS_FT_DIR",
    str(project_root().anchor) + "sw_ft").rstrip("/")
_API_BASE = get_configured_str("gpt_sovits_api_base", "GPT_SOVITS_API_BASE",
                               "http://127.0.0.1:9881").rstrip("/")
_REFERENCE_DIR = data_root() / "reference_audio"

# 本机服务禁走系统代理（批次体检 2026-09-21: HTTP_PROXY 指向本机代理且 NO_PROXY
# 为空, 代理把「上游拒绝」包装成 502 —— is_ready 曾误判在线, 合成第一跳必失败）
_SESSION = requests.Session()
_SESSION.trust_env = False

# ── 游戏 ↔ 聊天 场景的 TTS device 自动切换（2026-09-22 用户拍板）──
# 服务端目录同样走配置链，默认按「仓库父目录」推导（GPT-SoVITS 与 ai_chat_companion 平级）。
_SOVITS_DIR = get_configured_str(
    "gpt_sovits_dir", "GPT_SOVITS_DIR",
    str(project_root() / "voice" / "gpt-sovits"
        if (project_root() / "voice" / "gpt-sovits" / "api_v2.py").is_file()
        else project_root().parent / "GPT-SoVITS-1007-cu124")).rstrip("\\/")

_managed_runtime = None


def switch_tts_device(use_gpu: bool) -> bool:
    """游戏模式只切换本应用托管的进程；Qt 信号可从后台线程发送。"""
    runtime = _managed_runtime
    if runtime is None or os.environ.get("PURESIS_TTS_AUTO_SWITCH", "1") != "1":
        return False
    runtime.device_requested.emit(use_gpu)
    return True


_FT_GPT_WEIGHTS = f"{_FT_DIR}/silver_wolf-e4.ckpt"
_FT_SOVITS_WEIGHTS = f"{_FT_DIR}/silver_wolf_e8_s1480.pth"

# 大肥鱼（2026-11-18 用户指定）：语音改用「葡萄桃 catbar」的微调权重。
# 注意 catbar 训的是 v2ProPlus（SoVITS 164.8MB），与银狼的 v2（81MB）不同架构，
# 服务端靠 init_vits_weights 里的 update_version() 热切换，两者不能混载。
_FT_GPT_CATBAR = f"{_FT_DIR}/catbar_kid_v5-e12.ckpt"
_FT_SOVITS_CATBAR = f"{_FT_DIR}/catbar_kid_v5_e8_s272.pth"
_CATBAR_REL = ("GPT_weights_v2ProPlus/catbar_kid_v5-e12.ckpt",
               "SoVITS_weights_v2ProPlus/catbar_kid_v5_e8_s272.pth")

# 零样本底模（v2 预训练）。服务端以自身 cwd 解析**相对路径**（api_v2 文档示例
# 即相对路径），既避开「URL 中文路径解码乱码」也不用在盘根拷权重。
# 与银狼微调权重同为 v2 架构，同一服务进程内可按人设互相热切换。
_BASE_GPT_WEIGHTS = ("GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/"
                     "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt")
_BASE_SOVITS_WEIGHTS = "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2G2333k.pth"


def _weights_for(persona: str):
    """葡萄桃缺少微调权重时明确失败，不拿通用底模冒充。"""
    from pathlib import Path

    if persona == "大肥鱼":
        weights = (_FT_GPT_CATBAR, _FT_SOVITS_CATBAR)
        if all(os.path.isfile(path) for path in weights):
            return weights
        # 分发目录和本机工坊均可直接使用，无需额外复制到盘根。
        if all((Path(_SOVITS_DIR) / path).is_file() for path in _CATBAR_REL):
            return _CATBAR_REL
        return None
    if persona == "银狼":
        weights = (_FT_GPT_WEIGHTS, _FT_SOVITS_WEIGHTS)
        if all(os.path.isfile(path) for path in weights):
            return weights
    return _BASE_GPT_WEIGHTS, _BASE_SOVITS_WEIGHTS


# 参考组合（主参考 + 辅参考 + 参考目录）：dir = data/reference_audio/<dir>。
# 银狼 = few-shot 微调权重（试听定稿）；大肥鱼 2026-11-18 起改用「葡萄桃 catbar」
# 的 v2ProPlus 微调权重 + 中文参考（原「お祭りマンボ」日语曼波音参考及权重
# 已备份到 data/reference_audio/dafeiyu_bak_20261118/）。prompt_lang 必须与
# 参考音频语种一致——拿中文音素对齐日语参考，克隆直接废掉。
_PERSONA_REFS = {
    "银狼": {
        "dir": "silver_wolf",
        "primary": "voice.wav",
        "aux": ["ref_2.wav", "ref_3.wav", "ref_4.wav"],
        "prompt_txt": "transcript.txt",
    },
    "大肥鱼": {
        "dir": "catbar",
        "prompt_lang": "zh",
        "primary": "voice.wav",
        # 辅参考只用 2 条**未做 EQ 的**原始切片。2026-11-18 实测：主参考是
        # +12@6k/+8@10k 的增强版已经够亮，辅参考再叠增强版会把 3-12k 从
        # 1.19% 抬到 5.6%（真人 1.35%），听感变"齿音重、发尖"。
        "aux": ["ref_2.wav", "ref_3.wav"],
        "prompt_txt": "transcript.txt",
        # v2ProPlus 微调权重不吃零样本的保守参数（top_k=5/temp=1.0 会念半句就
        # 断）。2026-11-18 用 tts.py 定稿参数实测：25 字 5.0s、101 字 21.7s，
        # 峰值 0.58-0.61 正常。cut2 = 按句累积 50 字，规避 cut5 丢段 bug。
        "split": "cut2",
        "top_k": 40,
        "top_p": 0.9,
        "temperature": 0.7,
    },
}


# The service stores one mutable set of weights. Hold the lock through inference
# so a second caller cannot switch voices between weight loading and /tts.
_inference_lock = threading.Lock()
_runtime_identity = (object(), None)
_boot_checked = None
_active_weights = None


def mark_runtime_changed(boot_weights=None):
    """Called on the GUI thread; never waits for an in-flight synthesis."""
    global _runtime_identity
    epoch = object()
    _runtime_identity = (epoch, boot_weights if not _inference_lock.locked() else None)
    return epoch


def _load_weights(weights, epoch):
    global _active_weights
    if _active_weights == (epoch, weights):
        return
    _active_weights = None
    gpt_w, vits_w = weights
    for endpoint, path in (("set_sovits_weights", vits_w), ("set_gpt_weights", gpt_w)):
        if epoch is not _runtime_identity[0]:
            raise RuntimeError("语音服务已重启")
        response = _SESSION.get(f"{_API_BASE}/{endpoint}", params={"weights_path": path},
                                timeout=(3, 120))
        response.raise_for_status()
        if response.json().get("message") != "success":
            raise RuntimeError(f"{endpoint} 未确认加载")
    _active_weights = (epoch, weights)


def _synthesize(text, persona, cfg, *, expected_epoch=None, gentle=False):
    global _active_weights, _boot_checked
    weights = _weights_for(persona)
    if not weights:
        raise RuntimeError(f"{persona} 的 GPT-SoVITS 微调权重不完整")
    ref = _REFERENCE_DIR / cfg["dir"]
    primary = ref / cfg["primary"]
    aux = [ref / name for name in cfg["aux"]]
    if not all(path.is_file() for path in [primary, *aux]):
        raise RuntimeError(f"{persona} 的 GPT-SoVITS 参考音频不完整")
    from .mood_engine import MoodEngine
    mood = MoodEngine(persona)
    speed = round(1.0 + 0.12 * max(-1.0, min(1.0, mood.valence)), 2)
    if gentle:
        speed = min(speed, 0.92)
    payload = {
        "text": text, "text_lang": "zh", "ref_audio_path": str(primary),
        "aux_ref_audio_paths": [str(path) for path in aux],
        "prompt_text": (ref / cfg["prompt_txt"]).read_text(encoding="utf-8-sig").strip(),
        "prompt_lang": cfg.get("prompt_lang", "zh"),
        "text_split_method": cfg.get("split", "cut5"),
        "media_type": "wav", "parallel_infer": True, "batch_size": 1,
        "speed_factor": speed, "seed": -1,
        "top_k": cfg.get("top_k", 5), "top_p": cfg.get("top_p", 1.0),
        "temperature": cfg.get("temperature", 1.0),
        "repetition_penalty": cfg.get("repetition_penalty", 1.35),
    }
    started = time.perf_counter()
    with _inference_lock:
        epoch, boot_weights = _runtime_identity
        if expected_epoch is not None and epoch is not expected_epoch:
            return None
        try:
            use_boot = boot_weights == weights and _boot_checked is not epoch
            _boot_checked = epoch
            if use_boot:
                _active_weights = (epoch, weights)
            else:
                _load_weights(weights, epoch)
            if epoch is not _runtime_identity[0]:
                raise RuntimeError("语音服务已重启")
            response = _SESSION.post(f"{_API_BASE}/tts", json=payload, timeout=(3, 180))
            response.raise_for_status()
            data = response.content
            if len(data) <= 100 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
                raise RuntimeError("服务未返回有效 WAV")
            if epoch is not _runtime_identity[0]:
                raise RuntimeError("语音服务已重启")
        except Exception:
            _active_weights = None
            raise
    out_dir = cache_root() / "gpt_sovits"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"gs_{os.urandom(8).hex()}.wav"
    out_path.write_bytes(data)
    logger.info("GPT-SoVITS WAV 就绪：角色=%s 耗时=%.0fms", persona,
                (time.perf_counter() - started) * 1000)
    return str(out_path)


class GptSovitsService(QObject):
    """桌面客户端，与 QQ 共用同一套音色和推理锁。"""

    error_occurred = pyqtSignal(str)

    def supports(self, persona_name: str) -> bool:
        return persona_name in _PERSONA_REFS

    def is_ready(self) -> bool:
        return is_available()

    def synthesize(self, text: str, persona_name: str = None) -> Optional[str]:
        cfg = _PERSONA_REFS.get(persona_name)
        if cfg is not None:
            try:
                return _synthesize(text, persona_name, cfg)
            except Exception as exc:
                self.error_occurred.emit(f"GPT-SoVITS 合成失败: {exc}")
        return None


def is_available() -> bool:
    """只读探活，不切权重或合成。"""
    runtime = _managed_runtime
    if runtime is not None and runtime.starting:
        return False
    try:
        online = _SESSION.get(f"{_API_BASE}/docs", timeout=(0.4, 0.8)).status_code == 200
    except requests.RequestException:
        online = False
    if not online and (runtime is None or not runtime.owns_process):
        mark_runtime_changed()
    return online


def warmup(persona, epoch):
    """Preload only the appropriate managed child, without playing any audio."""
    try:
        return _synthesize("你好，今天也很高兴见到你。", persona, _PERSONA_REFS[persona],
                           expected_epoch=epoch)
    except Exception as exc:
        logger.warning("GPT-SoVITS 预热失败: %s", exc)
        return None


def synthesize_text(text: str, persona_name: str = None, *, gentle=False) -> Optional[str]:
    """QQ 桥入口；失败时保留文字回退。"""
    cfg = _PERSONA_REFS.get(persona_name)
    if cfg is not None:
        try:
            return _synthesize(text, persona_name, cfg, gentle=True) if gentle else _synthesize(text, persona_name, cfg)
        except Exception as exc:
            logger.warning("GPT-SoVITS 合成失败: %s", exc)
    return None
