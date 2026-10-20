"""本地 LLM 推理引擎 - llama-cpp-python 封装"""

import asyncio
from typing import AsyncGenerator, List, Dict, Optional
from pathlib import Path

# 尝试导入 llama-cpp，不可用时给出明确提示
#
# ⚠️ 这里必须抓 `Exception` 而不是只抓 `ImportError`：llama_cpp 的失败有两种形态,
#   而且第二种不是 ImportError 的子类 ——
#     ① 没装包          → ModuleNotFoundError（是 ImportError，会被旧写法接住）
#     ② 装了但 DLL 加载不起来 → **RuntimeError**（"Failed to load shared library
#        '...\llama_cpp\lib\llama.dll'"）。典型触发条件是 CUDA 轮子缺 cudart/cublas
#        （它们随 torch 装在 torch\lib，必须在那之前 add_dll_directory）。旧写法
#        漏掉这一类, 结果是「本地模型是可选功能, 却能让整个程序在 import 阶段就死」。
#   实测：不预加载 torch\lib 时 `from src.core import local_llm` 直接 RuntimeError
#   退出进程。改成宽捕获后, 任何入口 import 都安全, 失败原因留给用户点「加载模型」
#   时再报 —— 那才是它该出现的地方。
_LLAMA_IMPORT_ERROR = ""
try:
    from llama_cpp import Llama
    LLAMA_AVAILABLE = True
except Exception as _e:  # noqa: BLE001 —— 见上, 必须宽捕获
    Llama = None
    LLAMA_AVAILABLE = False
    _LLAMA_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"


# 常用模型的 chat template 映射
TEMPLATE_MAP = {
    "qwen": """{% for message in messages %}{% if message["role"] == "system" %}<|im_start|>system\n{{ message["content"] }}<|im_end|>\n{% elif message["role"] == "user" %}<|im_start|>user\n{{ message["content"] }}<|im_end|>\n{% elif message["role"] == "assistant" %}<|im_start|>assistant\n{{ message["content"] }}<|im_end|>\n{% endif %}{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}""",
    "llama": """{% for message in messages %}{% if message["role"] == "system" %}<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n{{ message["content"] }}<|eot_id|>{% elif message["role"] == "user" %}<|start_header_id|>user<|end_header_id|>\n\n{{ message["content"] }}<|eot_id|>{% elif message["role"] == "assistant" %}<|start_header_id|>assistant<|end_header_id|>\n\n{{ message["content"] }}<|eot_id|>{% endif %}{% endfor %}{% if add_generation_prompt %}<|start_header_id|>assistant<|end_header_id|>\n\n{% endif %}""",
    "chatml": """{% for message in messages %}{% if message["role"] == "system" %}<|im_start|>system\n{{ message["content"] }}<|im_end|>\n{% elif message["role"] == "user" %}<|im_start|>user\n{{ message["content"] }}<|im_end|>\n{% elif message["role"] == "assistant" %}<|im_start|>assistant\n{{ message["content"] }}<|im_end|>\n{% endif %}{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}""",
}

# 句子终结符，用于流式输出分割
SENTENCE_ENDS = ("。", "！", "？", "；", "，", ". ", "! ", "? ", "\n\n", "…")

class LocalLLM:
    """本地 LLM 推理封装"""
    
    def __init__(
        self,
        model_path: str,
        n_gpu_layers: int = 33,
        n_ctx: int = 32768,
        n_threads: int = 6,
        chat_template: Optional[str] = None,
    ):
        if not LLAMA_AVAILABLE:
            raise RuntimeError(
                "llama-cpp-python 不可用"
                + (f"（导入失败: {_LLAMA_IMPORT_ERROR}）" if _LLAMA_IMPORT_ERROR else "")
                + "。请运行: pip install llama-cpp-python==0.3.36 "
                  "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cu124"
            )
        if not Path(model_path).exists():
            raise FileNotFoundError(f"模型文件不存在: {model_path}")
        
        self.model_path = model_path
        self.n_ctx = n_ctx
        self._chat_template = chat_template
        
        self._llm = Llama(
            model_path=model_path,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )
        
        # 尝试从 GGUF 元数据检测 chat template
        if not self._chat_template:
            self._chat_template = self._detect_template()
        
        self._stop_requested = False
    
    def _detect_template(self) -> str:
        """从 GGUF 元数据或模型名推测 chat template"""
        model_name = Path(self.model_path).name.lower()
        if "qwen" in model_name:
            return TEMPLATE_MAP["qwen"]
        if "llama" in model_name:
            return TEMPLATE_MAP["llama"]
        # 默认 ChatML
        return TEMPLATE_MAP["chatml"]
    
    def _apply_template(self, messages: List[Dict], system_prompt: str = "") -> str:
        """将消息列表渲染为模型输入文本"""
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.extend(messages)
        
        try:
            # 优先使用 llama-cpp 内置的 apply_chat_template
            if hasattr(self._llm, "apply_chat_template"):
                return self._llm.apply_chat_template(
                    msgs, 
                    add_generation_prompt=True,
                    chat_template=self._chat_template,
                )
        except Exception:
            pass
        
        # 回退：手动拼接
        return self._simple_render(msgs)
    
    def _simple_render(self, messages: List[Dict]) -> str:
        """简单的手动模板渲染"""
        parts = []
        for msg in messages:
            role = msg["role"]
            content = msg["content"]
            if role == "system":
                parts.append(f"<|im_start|>system\n{content}<|im_end|>\n")
            elif role == "user":
                parts.append(f"<|im_start|>user\n{content}<|im_end|>\n")
            elif role == "assistant":
                parts.append(f"<|im_start|>assistant\n{content}<|im_end|>\n")
        parts.append("<|im_start|>assistant\n")
        return "".join(parts)
    
    async def chat(
        self,
        messages: List[Dict],
        system_prompt: str = "",
        max_tokens: int = 512,
        temperature: float = 0.7,
    ) -> str:
        """非流式推理"""
        self._stop_requested = False
        prompt = self._apply_template(messages, system_prompt)

        # 必须是 get_running_loop：Python 3.12 起 get_event_loop() 在没有运行中的
        # 事件循环时会 DeprecationWarning，3.14 直接抛 RuntimeError。async def 里
        # 一定有运行中的循环，用 get_running_loop 语义也更正确。
        loop = asyncio.get_running_loop()
        
        def _run():
            if self._stop_requested:
                return ""
            result = self._llm(
                prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                top_p=0.9,
                stop=["<|im_end|>", "<|endoftext|>"],
                echo=False,
            )
            return result["choices"][0]["text"]
        
        try:
            return await loop.run_in_executor(None, _run)
        except Exception as e:
            if self._stop_requested:
                return ""
            raise
    
    async def chat_stream(
        self,
        messages: List[Dict],
        system_prompt: str = "",
        max_tokens: int = 512,
        temperature: float = 0.7,
    ) -> AsyncGenerator[str, None]:
        """流式推理，逐句 yield"""
        self._stop_requested = False
        prompt = self._apply_template(messages, system_prompt)

        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        
        def _run():
            try:
                stream = self._llm(
                    prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    top_p=0.9,
                    stop=["<|im_end|>", "<|endoftext|>"],
                    echo=False,
                    stream=True,
                )
                buf = ""
                for chunk in stream:
                    if self._stop_requested:
                        break
                    text = chunk["choices"][0].get("text", "")
                    if not text:
                        continue
                    buf += text
                    # 逐句输出
                    while True:
                        found = False
                        for sep in SENTENCE_ENDS:
                            idx = buf.find(sep)
                            if idx != -1:
                                sentence = buf[:idx + len(sep)].strip()
                                buf = buf[idx + len(sep):]
                                if sentence and len(sentence) > 1:
                                    try:
                                        queue.put_nowait(sentence)
                                    except asyncio.QueueFull:
                                        pass
                                found = True
                                break
                        if not found:
                            break
                # 剩余内容
                remaining = buf.strip()
                if remaining:
                    try:
                        queue.put_nowait(remaining)
                    except asyncio.QueueFull:
                        pass
            except Exception as e:
                try:
                    queue.put_nowait(f"[ERROR: {e}]")
                except asyncio.QueueFull:
                    pass
            finally:
                try:
                    queue.put_nowait(None)  # 结束信号
                except asyncio.QueueFull:
                    pass
        
        loop.run_in_executor(None, _run)
        
        while True:
            text = await queue.get()
            if text is None:
                break
            yield text
    
    def stop(self):
        """请求停止当前推理"""
        self._stop_requested = True
    
    def unload(self):
        """卸载模型释放 VRAM"""
        if hasattr(self._llm, "_model"):
            del self._llm
            self._llm = None
    
    @property
    def is_loaded(self) -> bool:
        return self._llm is not None
