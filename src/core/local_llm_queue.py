"""本地 LLM 请求队列 - 桌面端与微信桥接共享单实例"""

from __future__ import annotations
import asyncio
from typing import Dict, List, Optional, AsyncGenerator, TYPE_CHECKING
if TYPE_CHECKING:
    from .local_llm import LocalLLM


class LocalLLMQueue:
    """单例请求队列，确保多个消费者共享一个 llama-cpp 实例"""
    
    _instance: Optional["LocalLLMQueue"] = None
    _lock = asyncio.Lock()
    
    def __init__(self):
        self._llm: Optional[LocalLLM] = None
        self._queue: asyncio.Queue = asyncio.Queue()
        self._processing = False
    
    @classmethod
    async def get_instance(cls) -> "LocalLLMQueue":
        if cls._instance is None:
            async with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance
    
    @classmethod
    def get_instance_sync(cls) -> Optional["LocalLLMQueue"]:
        """同步获取实例（仅在已初始化后使用）"""
        return cls._instance
    
    def is_loaded(self) -> bool:
        return self._llm is not None and self._llm.is_loaded
    
    def load_model(
        self,
        model_path: str,
        n_gpu_layers: int = 33,
        n_ctx: int = 32768,
        n_threads: int = 6,
        chat_template: Optional[str] = None,
    ):
        """加载模型（应在启动时调用一次）"""
        from ..utils.local_runtime import prepare_local_dlls
        prepare_local_dlls()
        from .local_llm import LocalLLM
        if self._llm is not None:
            self._llm.unload()
        self._llm = LocalLLM(
            model_path=model_path,
            n_gpu_layers=n_gpu_layers,
            n_ctx=n_ctx,
            n_threads=n_threads,
            chat_template=chat_template,
        )
    
    def unload_model(self):
        """卸载模型"""
        if self._llm is not None:
            self._llm.unload()
            self._llm = None
    
    async def chat(
        self,
        messages: List[Dict],
        system_prompt: str = "",
        max_tokens: int = 512,
        temperature: float = 0.7,
    ) -> str:
        """排队执行非流式推理"""
        if not self.is_loaded():
            raise RuntimeError("本地模型未加载")
        
        # 简单排队：直接调用（后续可扩展为真正的队列）
        return await self._llm.chat(
            messages=messages,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )
    
    async def chat_stream(
        self,
        messages: List[Dict],
        system_prompt: str = "",
        max_tokens: int = 512,
        temperature: float = 0.7,
    ) -> AsyncGenerator[str, None]:
        """排队执行流式推理"""
        if not self.is_loaded():
            raise RuntimeError("本地模型未加载")
        
        async for sentence in self._llm.chat_stream(
            messages=messages,
            system_prompt=system_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        ):
            yield sentence
    
    def stop(self):
        """停止当前推理"""
        if self._llm is not None:
            self._llm.stop()
    
    def warmup(self):
        """预热推理"""
        if self._llm is None:
            return
        try:
            prompt = self._llm._apply_template(
                [{"role": "user", "content": "hi"}], 
                "Reply with just OK."
            )
            self._llm._llm(prompt, max_tokens=3, temperature=0.0, echo=False)
        except Exception:
            pass  # 预热失败不影响启动
