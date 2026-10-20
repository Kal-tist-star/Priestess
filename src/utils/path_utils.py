"""统一路径与运行时工具——消除各模块中分散的重复逻辑"""

import os
import subprocess
import sys
from pathlib import Path


def project_root() -> Path:
    """返回项目根目录（兼容开发模式和 PyInstaller 打包模式）

    所有模块应通过此函数获取项目根路径，避免各自使用不同深度的
    dirname/parents 导致路径错误。

    **打包模式下返回 exe 所在目录，不是 `_internal/`。**
    `_internal` 是 PyInstaller 的只读资源区（`sys._MEIPASS`），而且经常压根
    不可写：它由构建进程创建，低/中完整性进程往里写会被 no-write-up 挡掉。
    曾经这里返回 `_MEIPASS`，于是 `logger.py` 把日志往 `_internal/logs` 写、
    `main.py` 却往 exe 旁建 `logs` —— **两套根**，且前一套直接 PermissionError
    打死整个启动（2026-10-20 实测）。main.py 的 setup_environment 会把
    config/data/assets 复制/硬链到 exe 旁，所以从这里读资源也是通的。
    确实需要读打包内的原始资源时用 `bundle_root()`。
    """
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    # path_utils.py 位于 src/utils/ 下，parents[2] = 项目根
    return Path(__file__).resolve().parents[2]


def bundle_root() -> Path:
    """返回打包内置的只读资源根（开发模式等同 project_root）

    打包模式下是 `sys._MEIPASS`（PyInstaller 6.x 的 `_internal/`）；
    没有该属性时回落 exe 旁。**只读用，别往里写东西。**
    """
    if getattr(sys, 'frozen', False):
        meipass = getattr(sys, '_MEIPASS', None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return project_root()


def _is_writable(d: Path) -> bool:
    """真写一个探测文件来判断可写（ACL 说可写不等于真可写）"""
    try:
        d.mkdir(parents=True, exist_ok=True)
        probe = d / f".w_{os.getpid()}_{id(d)}.tmp"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


_warned_roots = set()


def _writable_root(kind: str) -> Path:
    """返回一个**真能写**的目录，用于 `data/` `logs/` `cache/` 这类运行时落点

    为什么要单独一个函数而不直接用 `project_root()`：
    项目根/应用根是"程序装在哪"，它**不保证可写** —— 装进
    `C:\\Program Files`、只读盘、U 盘、或用低完整性令牌跑高完整性构建出来的
    目录（本机 2026-10-20 实测 `D:\\普瑞塞斯` 整个子树对低 IL 都是拒绝访问），
    都会让 `sqlite3` / `json.dump` / `RotatingFileHandler` 在**启动期**抛异常。

    顺序：<应用根>/<kind>（开发模式与可写部署保持原行为，数据就跟程序放一起）
        → %LOCALAPPDATA%/Puresis/<kind>（标准用户数据位置）
        → %APPDATA%/Puresis/<kind>
        → <临时目录>/Puresis/<kind>
        → 都不行就退回 <应用根>/<kind>（让调用方拿到原路径去失败，
          至少错误信息指向用户以为的位置）

    结果**不缓存**：测试里会 monkeypatch `project_root`，缓存会让那次替换失效。
    探测本身很便宜（写一个 1 字节文件），而调用方基本都是单例构造期。
    """
    import logging
    primary = project_root() / kind
    if _is_writable(primary):
        return primary

    for env in ("LOCALAPPDATA", "APPDATA"):
        val = os.environ.get(env)
        if not val:
            continue
        cand = Path(val) / "Puresis" / kind
        if _is_writable(cand):
            if kind not in _warned_roots:
                _warned_roots.add(kind)
                logging.getLogger("puresis.path").warning(
                    "应用根不可写, %s 回落到 %s", kind, cand)
            return cand

    try:
        import tempfile
        cand = Path(tempfile.gettempdir()) / "Puresis" / kind
        if _is_writable(cand):
            if kind not in _warned_roots:
                _warned_roots.add(kind)
                logging.getLogger("puresis.path").warning(
                    "应用根/用户目录均不可写, %s 回落到临时目录 %s（重启可能丢失）", kind, cand)
            return cand
    except Exception:
        pass

    return primary


def data_root() -> Path:
    """运行时数据落点（数据库 / 记忆 JSON / 缓存），保证可写"""
    return _writable_root("data")


def log_dir() -> Path:
    """日志落点，保证可写"""
    return _writable_root("logs")


def cache_root() -> Path:
    """临时产物落点（TTS / 模型缓存），保证可写"""
    return _writable_root("cache")


def ensure_usable_tempdir() -> str:
    """确保 `tempfile` 能找到可用临时目录，返回最终生效的目录（可能为 ""）

    `tempfile.gettempdir()` 在**一个可写临时目录都没有**的机器上不是返回空串，
    而是直接抛 `FileNotFoundError: No usable temporary directory found`。
    这个调用散布在 torch / PyQt / logging / 各种库的初始化链里 —— 等于程序
    在 import 期就死，而且栈顶是别人家的库，看不出是"临时目录"的问题。

    2026-10-20 实测：低完整性令牌跑打包产物时，`%LOCALAPPDATA%\\Temp` 与
    `C:\\WINDOWS\\Temp` 全被拒写，`dist/Puresis/Puresis.exe` 弹出
    "Failed to execute script 'main' ... No usable temporary directory found"，
    主窗口都没建。绿色部署（整个目录拷到 U 盘 / 只读盘）同样会踩到。

    做法：先探一次 `gettempdir()`，不通就在第一个可写位置建 `Puresis/temp`
    并钉住 `tempfile.tempdir` 与 `TEMP`/`TMP`。**任何失败都不抛** ——
    实在没有临时目录也只能放行，至少别在入口处自己把程序打死。

    本函数只依赖标准库，所以 `main.py` 可以在 import 三方包**之前**调用它。
    """
    import tempfile
    try:
        return tempfile.gettempdir()
    except Exception:
        pass

    candidates = []
    try:
        if getattr(sys, 'frozen', False):
            candidates.append(Path(sys.executable).resolve().parent)
        else:
            candidates.append(Path(__file__).resolve().parents[2])
    except Exception:
        pass
    for env in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"):
        val = os.environ.get(env)
        if val:
            candidates.append(Path(val))
    candidates.append(Path(os.environ.get("SystemRoot", r"C:\Windows")))

    for base in candidates:
        try:
            d = base / "Puresis" / "temp"
            d.mkdir(parents=True, exist_ok=True)
            probe = d / f".w_{os.getpid()}.tmp"
            probe.write_text("x", encoding="utf-8")
            probe.unlink()
        except Exception:              # noqa: BLE001 —— 这个候选不行就换下一个
            continue
        os.environ["TEMP"] = str(d)
        os.environ["TMP"] = str(d)
        tempfile.tempdir = str(d)
        return str(d)
    return ""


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
