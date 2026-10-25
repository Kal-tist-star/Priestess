"""GPT-SoVITS 语音服务 — 客户端

通过 HTTP 调用 D:\\普瑞塞斯\\GPT-SoVITS-1007-cu124\\api_v2.py（端口 9881，需单独启动）。
银狼使用 few-shot 微调权重（729 条语音训练）；大肥鱼使用 v2 底模零样本克隆
（2026-10-25：参考音频切自训练素材桌宠视频的口癖配音——社区角色没有官方
音色，视频配音是唯一声源）。权重是服务端全局状态，按所合成的人设热切换
（微调权重以 ASCII 路径 D:/sw_ft 存放，底模用服务端相对路径——服务端对
URL 中的中文路径解码会乱码）。

参考音频在 data/reference_audio/<角色> 目录（与 CosyVoice 共用）。
"""

import os
import threading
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
                               "http://127.0.0.1:9881")
_REFERENCE_DIR = data_root() / "reference_audio"

# 本机服务禁走系统代理（批次体检 2026-09-21: HTTP_PROXY 指向本机代理且 NO_PROXY
# 为空, 代理把「上游拒绝」包装成 502 —— is_ready 曾误判在线, 合成第一跳必失败）
_SESSION = requests.Session()
_SESSION.trust_env = False

# 只有银狼训练了 few-shot 微调权重；零样本人设（大肥鱼）走 v2 底模 + 参考音频
_FT_PERSONAS = {"银狼"}

# ── 游戏 ↔ 聊天 场景的 TTS device 自动切换（2026-09-22 用户拍板）──
# 服务端目录同样走配置链，默认按「仓库父目录」推导（GPT-SoVITS 与 ai_chat_companion 平级）。
_SOVITS_DIR = get_configured_str(
    "gpt_sovits_dir", "GPT_SOVITS_DIR",
    str(project_root().parent / "GPT-SoVITS-1007-cu124")).rstrip("\\/")
_TTS_RUNTIME_PY = _SOVITS_DIR + r"\runtime\python.exe"
_TTS_YAML_CPU = "GPT_SoVITS/configs/tts_infer_silverwolf.yaml"
_TTS_YAML_GPU = "GPT_SoVITS/configs/tts_infer_silverwolf_gpu.yaml"
_CREATE_NO_WINDOW = 0x08000000


def find_api_v2_pid():
    """找正在跑的 GPT-SoVITS api_v2 进程（cmdline 匹配；排除自身）"""
    try:
        import psutil
        me = os.getpid()
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                if proc.info["pid"] == me:
                    continue
                cl = proc.info["cmdline"] or []
                if any(isinstance(c, str) and "api_v2.py" in c for c in cl):
                    return proc.info["pid"]
            except Exception:
                continue
    except Exception:
        pass
    return None


def switch_tts_device(use_gpu: bool) -> bool:
    """按场景重启 GPT-SoVITS 到对应 device（游戏模式联动）。

    游戏开 → CPU 配置（显存全让给游戏）；游戏关 → GPU 配置（合成 2-5s→0.5-1s）。
    服务没在跑 → False 不动作（用户下次手动启动时自选 yaml）。
    重启期 10-30s 语音自动回退 edge-tts（调用方回退链已保证）。
    """
    if os.environ.get("PURESIS_TTS_AUTO_SWITCH", "1") != "1":
        return False
    pid = find_api_v2_pid()
    if pid is None:
        return False
    import subprocess
    import time as _t
    try:
        import psutil
        proc = psutil.Process(pid)
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        _t.sleep(1.0)  # 端口释放
    except Exception:
        pass
    yaml_rel = _TTS_YAML_GPU if use_gpu else _TTS_YAML_CPU
    try:
        subprocess.Popen(
            [_TTS_RUNTIME_PY, "api_v2.py", "-a", "127.0.0.1", "-p", "9881",
             "-c", yaml_rel],
            cwd=_SOVITS_DIR,
            creationflags=_CREATE_NO_WINDOW,
        )
        logger.info("TTS 已切换到 %s 配置并重启", "GPU" if use_gpu else "CPU")
        return True
    except Exception as e:
        logger.warning("TTS 重启失败: %s", e)
        return False

_FT_GPT_WEIGHTS = f"{_FT_DIR}/silver_wolf-e4.ckpt"
_FT_SOVITS_WEIGHTS = f"{_FT_DIR}/silver_wolf_e8_s1480.pth"

# 零样本底模（v2 预训练）。服务端以自身 cwd 解析**相对路径**（api_v2 文档示例
# 即相对路径），既避开「URL 中文路径解码乱码」也不用在盘根拷权重。
# 与银狼微调权重同为 v2 架构，同一服务进程内可按人设互相热切换。
_BASE_GPT_WEIGHTS = ("GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/"
                     "s1bert25hz-5kh-longer-epoch=12-step=369668.ckpt")
_BASE_SOVITS_WEIGHTS = "GPT_SoVITS/pretrained_models/gsv-v2final-pretrained/s2G2333k.pth"


def _weights_for(persona: str):
    """人设 → (gpt 权重, sovits 权重)。

    微调人设用 D:/sw_ft 的绝对 ASCII 路径；零样本人设用 v2 底模。银狼的
    微调权重文件缺失时回退底模（与旧行为一致：零样本也照常出声）。
    """
    if persona in _FT_PERSONAS and os.path.exists(_FT_GPT_WEIGHTS) \
            and os.path.exists(_FT_SOVITS_WEIGHTS):
        return _FT_GPT_WEIGHTS, _FT_SOVITS_WEIGHTS
    return _BASE_GPT_WEIGHTS, _BASE_SOVITS_WEIGHTS


# 参考组合（主参考 + 辅参考 + 参考目录）：dir = data/reference_audio/<dir>。
# 银狼 = few-shot 微调权重（试听定稿）；大肥鱼 = 曼波音零样本（2026-10-26，
# 「お祭りマンボ」干声参考）。prompt_lang 按人设取，缺省 zh——跨语种
# 参考不改这个键，GPT-SoVITS 会拿中文音素对齐日语参考，克隆直接废掉。
_PERSONA_REFS = {
    "银狼": {
        "dir": "silver_wolf",
        "primary": "voice.wav",
        "aux": ["ref_2.wav", "ref_3.wav", "ref_4.wav"],
        "prompt_txt": "transcript.txt",
    },
    "大肥鱼": {
        "dir": "dafeiyu",
        # 曼波音（2026-10-26 用户拍板）：参考=「お祭りマンボ」干声(UVR5 分离)，
        # 日语参考 × 中文输出 = GPT-SoVITS v2 跨语种零样本
        "prompt_lang": "ja",
        "primary": "voice.wav",
        "aux": ["ref_2.wav", "ref_3.wav", "ref_4.wav"],
        "prompt_txt": "transcript.txt",
    },
}


class GptSovitsService(QObject):
    """GPT-SoVITS 语音服务（HTTP 客户端）"""

    _warmed = False  # P2 预热: 类级标志(进程内一次)

    error_occurred = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._weights_persona = None   # 当前服务端已加载哪个人设的权重
        self._swap_lock = threading.Lock()

    def supports(self, persona_name: str) -> bool:
        """该人设是否配置了参考音频（微调或零样本）。

        权重策略（微调/底模）由 `_weights_for` 决定，这里只回答「有没有
        她的声音可合成」——微调人设看 _FT_PERSONAS，零样本人设看 _PERSONA_REFS。
        """
        return persona_name in _PERSONA_REFS

    def is_ready(self) -> bool:
        """探活: 必须 200 才算在线(502 是代理包装的「上游拒绝」, 不是在线)"""
        try:
            r = _SESSION.get(f"{_API_BASE}/tts", timeout=(2, 5))
            ready = r.status_code == 200
            if ready:
                self._maybe_warmup()
            return ready
        except Exception:
            return False

    def _maybe_warmup(self):
        """P2 冷启动预热: 服务首次探活成功后后台合成一句废文本 —— 消化首次
        推理的 lazy init(计算图/缓存), 用户第一条语音不再额外慢 2-5s。
        进程内只跑一次; 合成失败静默(不影响后续正常合成)。
        类级标志(非实例属性) —— 裸实例(__new__ 绕过 __init__)下 sip 不允许设实例属性。"""
        if type(self)._warmed:
            return
        type(self)._warmed = True

        def _warm():
            try:
                import time as _t
                t0 = _t.time()
                self.synthesize('预热。', '银狼')
                logger.info(f'TTS 预热完成 ({_t.time()-t0:.1f}s)')
            except Exception:
                pass

        threading.Thread(target=_warm, daemon=True).start()

    def _ensure_weights(self, persona: str) -> bool:
        """热切换到该人设的权重（幂等）；失败返回 False（调用方回退 edge-tts）

        权重是服务端**全局**状态：合成银狼前要她的微调权重，合成大肥鱼前
        要切回零样本底模——否则零样本参考音频会带出银狼的微调味。任何人设
        合成失败都会清掉 `_weights_persona`，下次重新校验切换（服务重启后
        权重会回到 yaml 里的默认值，同样靠这步自动纠正）。
        """
        with self._swap_lock:
            if self._weights_persona == persona:
                return True
            gpt_w, vits_w = _weights_for(persona)
            try:
                for endpoint, path in (
                    ("set_gpt_weights", gpt_w),
                    ("set_sovits_weights", vits_w),
                ):
                    r = _SESSION.get(
                        f"{_API_BASE}/{endpoint}", params={"weights_path": path},
                        timeout=(3, 120),
                    )
                    if "success" not in r.text:
                        logger.warning(f"{endpoint} 失败: {r.text[:120]}")
                        return False
                self._weights_persona = persona
                return True
            except Exception as e:
                logger.warning(f"加载权重失败({persona}): {e}")
                return False

    def synthesize(self, text: str, persona_name: str = None) -> str:
        """合成语音，返回 WAV 文件路径；失败返回 None"""
        cfg = _PERSONA_REFS.get(persona_name)
        if cfg is None:
            return None
        if not self._ensure_weights(persona_name):
            return None
        ref_dir = _REFERENCE_DIR / cfg["dir"]
        prompt_txt = (ref_dir / cfg["prompt_txt"]).read_text(encoding="utf-8-sig").strip()
        payload = {
            "text": text,
            "text_lang": "zh",
            "ref_audio_path": str(ref_dir / cfg["primary"]),
            "aux_ref_audio_paths": [str(ref_dir / a) for a in cfg["aux"]],
            "prompt_text": prompt_txt,
            "prompt_lang": cfg.get("prompt_lang", "zh"),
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
            # connect 超时 3s(服务不在即快速失败), read 超时放宽到 180s(CPU 长句推理)
            resp = _SESSION.post(f"{_API_BASE}/tts", json=payload, timeout=(3, 180))
            if resp.status_code == 200 and len(resp.content) > 100:
                out_dir = cache_root() / "gpt_sovits"
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = str(out_dir / f"gs_{os.urandom(4).hex()}.wav")
                with open(out_path, "wb") as f:
                    f.write(resp.content)
                return out_path
            self.error_occurred.emit(f"GPT-SoVITS 合成失败: HTTP {resp.status_code}")
        except Exception as e:
            self.error_occurred.emit(f"GPT-SoVITS 合成失败: {e}")
        # 失败 → 权重状态存疑(可能服务刚重启回默认权重), 下次重新校验切换
        self._weights_persona = None
        return None


# ── QQ 桥用的模块级入口（不依赖 QObject / 信号）──────────────────────
# `QqResponder` 跑在服务层，手里没有 main_window 那条 QObject 图；直接 new
# 一个 GptSovitsService 在无 QApplication 的进程里会让 pyqtSignal 告警。
# 把 HTTP 逻辑抽成模块级函数，和实例方法共用同一套权重切换与请求参数：
# 两边读的是同一份 `_FT_DIR` / `_API_BASE` / `_PERSONA_REFS`，不会漂。

_weights_persona_global = None
_ft_global_lock = threading.Lock()


def _ensure_ft_global(persona: str = "银狼") -> bool:
    """模块级版的 `_ensure_weights`（幂等，失败返回 False）。"""
    global _weights_persona_global
    with _ft_global_lock:
        if _weights_persona_global == persona:
            return True
        gpt_w, vits_w = _weights_for(persona)
        try:
            for endpoint, path in (
                ("set_gpt_weights", gpt_w),
                ("set_sovits_weights", vits_w),
            ):
                r = _SESSION.get(
                    f"{_API_BASE}/{endpoint}", params={"weights_path": path},
                    timeout=(3, 120),
                )
                if "success" not in r.text:
                    logger.warning("%s 失败: %s", endpoint, r.text[:120])
                    return False
            _weights_persona_global = persona
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("加载权重失败(%s): %s", persona, e)
            return False


def is_available() -> bool:
    """GPT-SoVITS 服务在不在线（探活，不抛）。

    探 `/docs`（FastAPI 自带，200 = 服务活着）：`GET /tts` 不是有效路由，
    回了 500 —— 之前用它探活会让语音永远发不出去（2026-10-23 真机踩到）。
    """
    try:
        return _SESSION.get(f"{_API_BASE}/docs", timeout=(2, 5)).status_code == 200
    except Exception:  # noqa: BLE001
        return False


def synthesize_text(text: str, persona_name: str = None) -> Optional[str]:
    """合成一段语音，返回 wav 路径；失败/不支持该人设返回 None。

    调用方（QQ 桥）负责在 None 时回退文字。这里**不抛**：一条语音没合成
    出来，不该把整轮回复也带崩。
    """
    cfg = _PERSONA_REFS.get(persona_name)
    if cfg is None:
        return None
    if not _ensure_ft_global(persona_name):
        return None
    ref_dir = _REFERENCE_DIR / cfg["dir"]
    try:
        prompt_txt = (ref_dir / cfg["prompt_txt"]).read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    payload = {
        "text": text,
        "text_lang": "zh",
        "ref_audio_path": str(ref_dir / cfg["primary"]),
        "aux_ref_audio_paths": [str(ref_dir / a) for a in cfg["aux"]],
        "prompt_text": prompt_txt,
        "prompt_lang": cfg.get("prompt_lang", "zh"),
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
        resp = _SESSION.post(f"{_API_BASE}/tts", json=payload, timeout=(3, 180))
        if resp.status_code == 200 and len(resp.content) > 100:
            out_dir = cache_root() / "gpt_sovits"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = str(out_dir / f"gs_{os.urandom(4).hex()}.wav")
            with open(out_path, "wb") as f:
                f.write(resp.content)
            return out_path
        logger.warning("GPT-SoVITS 合成失败: HTTP %s", resp.status_code)
    except Exception as e:  # noqa: BLE001
        logger.warning("GPT-SoVITS 合成失败: %s", e)
    # 失败 → 权重状态存疑（服务可能刚重启回默认权重），下次重新校验切换
    global _weights_persona_global
    _weights_persona_global = None
    return None
