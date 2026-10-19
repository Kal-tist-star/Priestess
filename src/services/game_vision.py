# -*- coding: utf-8 -*-
"""游戏画面视觉理解（批次 10 A 方案：她真正看见画面）

管线: 观战事件触发 → 截屏 → Qwen2.5-VL-3B GGUF → 中文战况描述 →
注入下一轮对话上下文。

性能契约（2026-09-22 用户拍板 A 全功能时的承诺）:
· 默认零 GPU —— `n_gpu_layers` 默认 0, 全程 CPU 推理, 游戏显存不受影响;
  想让 VLM 上卡就配 `paths.game_vision_gpu_layers`(或 env
  `PURESIS_GAME_VISION_GPU_LAYERS`) —— 与游戏本体抢显存的事交给用户权衡;
· 事件触发式 —— 仅战况突变时推理一次, 60s 冷却兜底;
· 线程让核 —— n_threads=4(i7-12650H 10 核 16 线程), 推理期间留核给游戏;
· 推理阻塞监控线程 5-15s 可接受(事件已捕获, OCR 晚几轮无碍)。

降级链: 模型文件缺失 → available False → 事件短评退回模板(上一版行为);
开关 PURESIS_GAME_VISION(默认 1)。
"""
import base64
import io
import os
import threading
import time

from ..utils.logger import get_logger
from ..utils.path_utils import get_configured_int, get_configured_str, project_root

logger = get_logger(__name__)

# 模型目录默认值按项目根推导，不写死盘符：
# ai_chat_companion 的仓库根是 <仓库父目录>/ai_chat_companion，VLM 权重放在
# 父目录的 models/ 下（体积大、不进 git）。换机/换盘时只要保持这个相对布局即可，
# 或用 settings.json paths.game_vision_model_dir 覆盖。
_MODEL_DIR_DEFAULT = str(project_root().parent / "models" / "qwen2.5-vl-3b-gguf")
_MAIN_GGUF = "Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf"
MMPROJ_GGUF = "mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf"
_N_THREADS = 4          # 线程让核: 给游戏留主核
_PROMPT = (
    "这是三角洲行动烽火模式的游戏截图。用不超过60个字的中文描述当前战况："
    "看见的关键元素（人数/物资/撤离点/危险提示/界面文字）。只描述看见的，"
    "看不清就说画面不清晰，不要编造。"
)


class GameVisionService:
    """单例视觉理解服务（懒加载, 推理串行锁）"""

    _lock = threading.Lock()
    _instance = None

    @classmethod
    def instance(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self):
        d = get_configured_str("game_vision_model_dir", None, _MODEL_DIR_DEFAULT)
        self._main_path = os.path.join(d, _MAIN_GGUF)
        self._mmproj_path = os.path.join(d, MMPROJ_GGUF)
        self._llm = None
        self._load_lock = threading.Lock()
        self.last_description = ""   # 最近一次画面描述(消费端: build_game_context)
        self.last_ts = 0.0

    # ── 可用性 ──
    def available(self) -> bool:
        """模型文件在位且开关开启 —— 决定事件短评走视觉增强还是模板"""
        if os.environ.get("PURESIS_GAME_VISION", "1") != "1":
            return False
        return (os.path.isfile(self._main_path)
                and os.path.isfile(self._mmproj_path))

    def is_loaded(self) -> bool:
        return self._llm is not None

    # ── 生命周期 ──
    def _ensure_loaded(self):
        if self._llm is not None:
            return True
        with self._load_lock:
            if self._llm is not None:
                return True
            try:
                from llama_cpp import Llama
                from llama_cpp.llama_chat_format import Qwen25VLChatHandler
                t0 = time.time()
                handler = Qwen25VLChatHandler(clip_model_path=self._mmproj_path)
                # n_gpu_layers: CUDA 版 llama-cpp 才认; CPU 版传了也无害(被忽略)。
                # 默认 0 是保守值 —— 游戏时显存要和游戏本体共存, 用户可在
                # settings.json 用 paths.game_vision_gpu_layers 放开。
                layers = get_configured_int(
                    "game_vision_gpu_layers", "PURESIS_GAME_VISION_GPU_LAYERS", 0)
                self._llm = Llama(
                    model_path=self._main_path,
                    chat_handler=handler,
                    n_ctx=2048,
                    n_threads=_N_THREADS,
                    n_gpu_layers=layers,
                    verbose=False,
                )
                logger.info(f"视觉模型加载完成 ({time.time()-t0:.1f}s)")
                return True
            except Exception as e:
                logger.warning(f"视觉模型加载失败: {e}")
                return False

    def warmup(self):
        """后台预热(线程调用) —— 加载 2-10s, 避免首次事件卡监控循环"""
        if not self.available():
            return False
        return self._ensure_loaded()

    def unload(self):
        """释放内存(退出游戏模式时可调)"""
        with self._load_lock:
            self._llm = None

    # ── 推理 ──
    def analyze(self, screenshot) -> str:
        """PIL 截图 → 中文战况描述(阻塞 5-15s, 仅监控后台线程调用)"""
        if not self.available() or not self._ensure_loaded():
            return ""
        try:
            # 缩到 512px 宽(小 VLM 的甜点分辨率, 省 token 提速)
            w, h = screenshot.size
            scale = 512 / w
            small = screenshot.resize((512, max(1, int(h * scale))))
            buf = io.BytesIO()
            small.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")

            out = self._llm.create_chat_completion(messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    {"type": "text", "text": _PROMPT},
                ],
            }], max_tokens=120, temperature=0.3)
            text = (out["choices"][0]["message"]["content"] or "").strip()
            if text:
                self.last_description = text
                self.last_ts = time.time()
            return text
        except Exception as e:
            logger.warning(f"视觉分析失败: {e}")
            return ""
