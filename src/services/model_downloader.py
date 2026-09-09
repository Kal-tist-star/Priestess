"""模型下载器 - ModelScope 优先，HuggingFace 备用，支持断点续传"""

import os
from ..utils.logger import get_logger
logger = get_logger(__name__)
import hashlib
import time
from pathlib import Path
from typing import Callable, Optional
from dataclasses import dataclass
from ..utils.path_utils import project_root


@dataclass
class ModelInfo:
    name: str
    filename: str
    path: str
    size_bytes: int
    size_display: str


class ModelDownloader:
    """GGUF 模型下载器"""
    
    # 预设模型列表
    PRESET_MODELS = {
        "Qwen2.5 7B Instruct Q4_K_M": {
            "modelscope": "https://modelscope.cn/models/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/master/qwen2.5-7b-instruct-q4_k_m.gguf",
            "huggingface": "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m.gguf",
            "filename": "qwen2.5-7b-instruct-q4_k_m.gguf",
            "size": 4_700_000_000,  # ~4.7GB
        },
    }
    
    def __init__(self):
        self._models_dir = project_root() / "data" / "models"
        self._models_dir.mkdir(parents=True, exist_ok=True)
        self._cancel_requested = False
    
    def get_downloaded_models(self) -> list[ModelInfo]:
        """扫描已下载的模型"""
        models = []
        for f in self._models_dir.glob("*.gguf"):
            size = f.stat().st_size
            if size > 100_000_000:  # 至少 100MB
                models.append(ModelInfo(
                    name=f.stem,
                    filename=f.name,
                    path=str(f),
                    size_bytes=size,
                    size_display=self._format_size(size),
                ))
        return models
    
    def has_any_model(self) -> bool:
        return len(self.get_downloaded_models()) > 0
    
    def get_latest_model_path(self) -> Optional[str]:
        models = self.get_downloaded_models()
        if models:
            return models[0].path
        return None
    
    def cancel(self):
        self._cancel_requested = True
    
    def download(
        self,
        model_key: str,
        on_progress: Callable[[int, int, float, str], None] = None,
    ) -> str:
        """下载模型，返回文件路径。失败抛异常。
        
        on_progress(downloaded_bytes, total_bytes, speed_mbps, status_text)
        """
        if model_key not in self.PRESET_MODELS:
            raise ValueError(f"未知模型: {model_key}")
        
        model = self.PRESET_MODELS[model_key]
        dest = self._models_dir / model["filename"]
        tmp = self._models_dir / (model["filename"] + ".part")
        
        self._cancel_requested = False
        
        # 检查是否已下载完整
        if dest.exists() and dest.stat().st_size > 100_000_000:
            return str(dest)
        
        # 尝试 ModelScope 下载
        try:
            return self._do_download(
                model["modelscope"], dest, tmp, model["size"],
                on_progress, "ModelScope"
            )
        except Exception as e:
            if self._cancel_requested:
                raise RuntimeError("下载已取消")
            logger.warning(f"ModelScope 失败: {e}，尝试 HuggingFace...")
        
        # 回退 HuggingFace
        return self._do_download(
            model["huggingface"], dest, tmp, model["size"],
            on_progress, "HuggingFace"
        )
    
    def _do_download(self, url, dest, tmp, total_size, on_progress, source_name):
        import requests
        
        headers = {}
        start_byte = 0
        
        # 断点续传：检测临时文件
        if tmp.exists():
            start_byte = tmp.stat().st_size
            headers["Range"] = f"bytes={start_byte}-"
            if on_progress:
                on_progress(start_byte, total_size, 0, f"从 {source_name} 续传...")
        
        response = requests.get(url, headers=headers, stream=True, timeout=30)
        
        if response.status_code not in (200, 206):
            raise RuntimeError(f"下载失败: HTTP {response.status_code}")
        
        mode = "ab" if start_byte > 0 else "wb"
        downloaded = start_byte
        start_time = time.time()
        last_report = time.time()
        
        total = total_size
        if "Content-Length" in response.headers:
            total = start_byte + int(response.headers["Content-Length"])
        
        with open(tmp, mode) as f:
            for chunk in response.iter_content(chunk_size=8192):
                if self._cancel_requested:
                    f.close()
                    # 保留 .part 文件用于续传
                    raise RuntimeError("下载已取消")
                
                if chunk:
                    f.write(chunk)
                    downloaded += len(chunk)
                    
                    # 每秒报告一次进度
                    now = time.time()
                    if on_progress and now - last_report >= 1.0:
                        elapsed = now - start_time
                        speed = (downloaded - start_byte) / (1024 * 1024) / max(elapsed, 0.1)
                        status = f"下载中 ({source_name})... {self._format_size(downloaded)}/{self._format_size(total)}"
                        on_progress(downloaded, total, speed, status)
                        last_report = now
        
        # 下载完成，重命名 .part → .gguf
        if tmp.exists():
            tmp.rename(dest)
        
        if on_progress:
            on_progress(total, total, 0, "下载完成")
        
        return str(dest)
    
    def delete_partial(self, model_key: str):
        """删除未完成的下载"""
        model = self.PRESET_MODELS.get(model_key)
        if model:
            tmp = self._models_dir / (model["filename"] + ".part")
            if tmp.exists():
                tmp.unlink()
    
    def has_partial_download(self, model_key: str) -> bool:
        """检查是否有中断的下载"""
        model = self.PRESET_MODELS.get(model_key)
        if model:
            tmp = self._models_dir / (model["filename"] + ".part")
            return tmp.exists()
        return False
    
    @staticmethod
    def _format_size(size_bytes: int) -> str:
        if size_bytes >= 1024**3:
            return f"{size_bytes / 1024**3:.1f} GB"
        elif size_bytes >= 1024**2:
            return f"{size_bytes / 1024**2:.1f} MB"
        else:
            return f"{size_bytes / 1024:.1f} KB"
