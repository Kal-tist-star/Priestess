"""硬件检测模块 - 自动检测 GPU/CPU/RAM 并推荐推理参数"""

import os
from dataclasses import dataclass

@dataclass
class HardwareInfo:
    gpu_brand: str          # "NVIDIA" | "AMD" | "None"
    gpu_name: str           # GPU 型号名称
    vram_total_gb: float    # 显存总量 (GB)
    vram_free_gb: float     # 可用显存 (GB)
    cpu_physical_cores: int # CPU 物理核心数
    cpu_logical_cores: int  # CPU 逻辑核心数
    ram_total_gb: float     # 系统内存 (GB)
    
    # 推荐推理参数
    n_gpu_layers: int       # 放到 GPU 的层数
    n_threads: int          # CPU 推理线程数
    n_ctx: int              # 上下文长度 (tokens)
    
    @property
    def has_gpu(self) -> bool:
        return self.gpu_brand != "None" and self.vram_total_gb > 0


def detect() -> HardwareInfo:
    """检测硬件并返回推荐配置"""
    gpu_brand = "None"
    gpu_name = "Unknown"
    vram_total = 0.0
    vram_free = 0.0
    
    # GPU 检测：尝试 torch.cuda
    try:
        import torch
        if torch.cuda.is_available():
            gpu_brand = "NVIDIA"
            gpu_name = torch.cuda.get_device_name(0)
            # 注意属性名是 total_memory（不是 total_mem）：写错会抛 AttributeError
            # 被下面的 except 吞掉，于是整条 torch 探测路径永远失效、只能靠
            # nvidia-smi 兜底 —— 且兜底拿不到 memory_allocated，可用显存会虚高。
            props = torch.cuda.get_device_properties(0)
            vram_total = getattr(props, "total_memory",
                                 getattr(props, "total_mem", 0)) / (1024**3)
            try:
                free_bytes, total_bytes = torch.cuda.mem_get_info(0)
                vram_free = free_bytes / (1024**3)
            except Exception:
                vram_free = vram_total - torch.cuda.memory_allocated(0) / (1024**3)
    except Exception:
        pass
    
    # GPU 检测回退：nvidia-smi
    if gpu_brand == "None":
        try:
            import subprocess
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5
            )
            if result.returncode == 0 and result.stdout.strip():
                parts = result.stdout.strip().split(",")
                if len(parts) >= 3:
                    gpu_brand = "NVIDIA"
                    gpu_name = parts[0].strip()
                    vram_total = float(parts[1].strip()) / 1024.0
                    vram_free = float(parts[2].strip()) / 1024.0
        except Exception:
            pass
    
    # CPU 检测
    cpu_physical = os.cpu_count() or 4
    cpu_logical = cpu_physical
    try:
        import psutil
        cpu_physical = psutil.cpu_count(logical=False)
        cpu_logical = psutil.cpu_count(logical=True)
    except Exception:
        pass
    
    # RAM 检测
    ram_total = 8.0
    try:
        import psutil
        ram_total = psutil.virtual_memory().total / (1024**3)
    except Exception:
        pass
    
    # 推荐参数
    if vram_total >= 6:
        n_gpu_layers = 33
    elif vram_total >= 4:
        n_gpu_layers = 24
    elif vram_total > 0:
        n_gpu_layers = 16
    else:
        n_gpu_layers = 0
    
    n_threads = max(2, cpu_physical - 2)
    n_ctx = 32768
    
    return HardwareInfo(
        gpu_brand=gpu_brand,
        gpu_name=gpu_name,
        vram_total_gb=round(vram_total, 1),
        vram_free_gb=round(vram_free, 1),
        cpu_physical_cores=cpu_physical,
        cpu_logical_cores=cpu_logical,
        ram_total_gb=round(ram_total, 1),
        n_gpu_layers=n_gpu_layers,
        n_threads=n_threads,
        n_ctx=n_ctx,
    )
