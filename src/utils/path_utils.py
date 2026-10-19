"""统一路径与运行时工具——消除各模块中分散的重复逻辑"""

import os
import subprocess
import sys
from pathlib import Path


def project_root() -> Path:
    """返回项目根目录（兼容开发模式和 PyInstaller 打包模式）

    所有模块应通过此函数获取项目根路径，避免各自使用不同深度的
    dirname/parents 导致路径错误。
    """
    if getattr(sys, 'frozen', False):
        # PyInstaller 6.x: 打包资源在 sys._MEIPASS (dist/Puresis/_internal),
        # 旧版 5.x 则与 exe 同目录; 以实际含 data/ 的一侧为准
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass and (Path(meipass) / 'data').exists():
            return Path(meipass)
        return Path(sys.executable).parent
    # path_utils.py 位于 src/utils/ 下，parents[2] = 项目根
    return Path(__file__).resolve().parents[2]


def _run_kwargs():
    """返回静默 subprocess 参数（Windows 下隐藏控制台窗口）"""
    kw = {}
    if sys.platform == 'win32':
        kw['creationflags'] = subprocess.CREATE_NO_WINDOW
    return kw


def get_configured_str(key: str, env_key: str = None, default=None):
    """可配置字符串的统一覆盖链（交付验收 A2: 消除硬编码绝对路径）

    优先级: settings.json 的 paths[key] > 环境变量 env_key > default。
    settings.json 直读（不走 ConfigManager, 避免底层模块循环依赖）,
    读失败静默回落 —— 底层模块用零风险。
    """
    import json
    try:
        cfg = project_root() / "config" / "settings.json"
        if cfg.exists():
            with open(cfg, "r", encoding="utf-8") as f:
                data = json.load(f)
            val = (data.get("paths") or {}).get(key)
            if val:
                return val
    except Exception:
        pass
    if env_key:
        val = os.environ.get(env_key)
        if val:
            return val
    return default


def get_configured_int(key: str, env_key: str = None, default=0):
    """get_configured_str 的整数版（同一覆盖链，字符串非法值静默回落 default）"""
    raw = get_configured_str(key, env_key, None)
    if raw is None:
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def find_python() -> str:
    """查找系统 Python 解释器路径（兼容开发模式和打包后的 EXE）

    在开发模式下优先使用 PATH 中的 python 命令（避免全路径中的空格
    导致 multiprocessing 崩溃）。在 PyInstaller 打包模式下搜索常见
    安装位置。
    """
    # 开发模式：优先用 PATH 中的 python（避免空格路径问题）
    if not getattr(sys, 'frozen', False):
        try:
            r = subprocess.run(
                ["python", "--version"], capture_output=True, text=True,
                timeout=5, **_run_kwargs(),
            )
            if r.returncode == 0 and "Python" in (r.stdout + r.stderr):
                return "python"
        except Exception:
            pass
        return sys.executable

    # 打包模式：sys.executable 是 EXE 自身，需要搜索系统 Python
    candidates = ["python", "python3"]

    for ver in ["313", "312", "311", "310", "39", "38"]:
        candidates.append(f"C:/Program Files/Python{ver}/python.exe")
        candidates.append(f"C:/Python{ver}/python.exe")
        candidates.append(
            f"C:/Users/{os.getenv('USERNAME', '')}/"
            f"AppData/Local/Programs/Python/Python{ver}/python.exe"
        )
    candidates.append("py")

    for candidate in candidates:
        try:
            is_cmd = candidate in ("python", "python3", "py")
            args = [candidate, "--version"] if is_cmd else [candidate, "--version"]
            r = subprocess.run(args, capture_output=True, text=True,
                             timeout=5, **_run_kwargs())
            if r.returncode == 0 and "Python" in (r.stdout + r.stderr):
                if is_cmd:
                    where_r = subprocess.run(
                        ["where", candidate], capture_output=True,
                        text=True, timeout=5, **_run_kwargs(),
                    )
                    if where_r.returncode == 0:
                        return where_r.stdout.strip().split("\n")[0].strip()
                return candidate
        except Exception:
            continue

    return "python"
