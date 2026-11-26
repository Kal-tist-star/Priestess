"""只在实际加载本地推理时准备 Windows 的可选 DLL。"""
import os
from pathlib import Path
import sys
import threading

_lock = threading.Lock()
_prepared = False
_directories = []


def prepare_local_dlls():
    global _prepared
    if os.name != "nt" or getattr(sys, "frozen", False):
        return
    with _lock:
        if _prepared:
            return
        import ctypes
        for entry in sys.path:
            directory = Path(entry) / "torch" / "lib"
            if not directory.is_dir():
                continue
            _directories.append(os.add_dll_directory(str(directory)))
            for name in ("c10.dll", "torch_cpu.dll", "torch.dll"):
                path = directory / name
                if path.exists():
                    try:
                        ctypes.CDLL(str(path))
                    except OSError:
                        pass
            break
        _prepared = True
