#!/usr/bin/env python3

"""
普瑞赛斯 V2 - 主程序入口（本地模型驱动）
"""

# === 解决 Intel OpenMP 多副本冲突（ctranslate2 ↔ numpy）导致 segfault ===
import os as _os_env
_os_env.environ.setdefault('KMP_DUPLICATE_LIB_OK', 'TRUE')

# === 在所有 import 之前预加载 PyTorch DLL（开发模式，EXE 中 torch 被排除无需此步） ===
import os as _os0, sys as _sys0
if not getattr(_sys0, 'frozen', False):
    import ctypes as _ct
    for _sp in _sys0.path:
        _l = _os0.path.join(_sp, 'torch', 'lib')
        if _os0.path.isdir(_l):
            _os0.add_dll_directory(_l)
            for _dll in ['c10.dll', 'torch_cpu.dll', 'torch.dll']:
                _p = _os0.path.join(_l, _dll)
                if _os0.path.exists(_p):
                    try: _ct.CDLL(_p)
                    except Exception: pass
            break

import sys
import os
import asyncio
import tempfile
from pathlib import Path

# 必须在**任何**三方 import 之前：没有可写临时目录的机器上，
# `tempfile.gettempdir()` 会直接抛 FileNotFoundError，而 torch / PyQt /
# logging 的初始化链里到处都在调它 —— 程序会在 import 期就死，窗口都建不出来。
# 实现放在 path_utils（只依赖标准库），这里只负责尽早触发。
# 兜底：万一 path_utils 自己都 import 不了（比如被裁掉了），也不能让入口
# 抛 NameError —— 那就等于用一种崩溃换另一种崩溃。
try:
    from src.utils.path_utils import ensure_usable_tempdir as _ensure_usable_temp
except Exception:                                          # noqa: BLE001
    def _ensure_usable_temp():                             # type: ignore[misc]
        return ""

_ensure_usable_temp()

# === 钉死 qasync 选哪套 Qt 绑定 ===
# qasync 的探测顺序是 PyQt5 → PyQt6 → PySide2 → PySide6, 谁先 import 成功就用谁。
# 本仓已全量迁到 PyQt6, 但开发机上 PyQt5 还在(第三方包依赖), 不钉死的话
# 在 PyQt5 尚未被 import 的启动时序里可能抓到 PyQt5, 两套绑定共存会崩。
# 打包侧同一问题见 Puresis.spec 的 excludes(PyInstaller 见 hook-PyQt5 会直接中止构建)。
os.environ.setdefault("QT_API", "pyqt6")

from PyQt6.QtWidgets import QApplication
import qasync

from src.services.hardware_profile import detect as detect_hardware
from src.services.model_downloader import ModelDownloader
from src.core.local_llm_queue import LocalLLMQueue


def _app_root():
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent


def setup_environment():
    """设置环境"""
    _app_dir = str(_app_root())
    _debug_log = None
    try:
        _debug_log = open(os.path.join(_app_dir, "debug.log"), "w", encoding="utf-8")
        def dlog(msg):
            try:
                _debug_log.write(msg + "\n")
                _debug_log.flush()
            except Exception:
                pass
        dlog("Starting setup_environment")
        dlog(f"sys.frozen: {getattr(sys, 'frozen', False)}")
        dlog(f"sys.executable: {sys.executable}")
        dlog(f"CWD: {os.getcwd()}")
        dlog(f"APP_DIR: {_app_dir}")
    except Exception:
        dlog = lambda msg: None

    for _stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(_stream, 'reconfigure'):
                _stream.reconfigure(encoding='utf-8')
        except Exception:
            pass

    import shutil as _shutil
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        os.chdir(exe_dir)
        _internal_dir = os.path.join(exe_dir, '_internal')
        for _dir in ('config', 'data', 'assets'):
            _src = os.path.join(_internal_dir, _dir)
            _dst = os.path.join(exe_dir, _dir)
            if os.path.isdir(_src) and not os.path.isdir(_dst):
                try:
                    # **只搬小文件**：`data/` 里装着 SenseVoiceSmall(896MB)、
                    # faster-whisper-small(464MB)、vosk(65MB) —— 整目录 copytree
                    # 要复制 1.4GB、assets 还有 111MB，实测开机卡 30s+ 且白占一倍
                    # 磁盘（2026-10-20 实测 dist 膨胀到 4.4GB）。
                    # 大模型留在 `_internal/` 原处只读引用即可：voice_service 的
                    # `_data_dir()` 会在 exe 旁找不到时回落 `_internal/`。
                    _ignore = _shutil.ignore_patterns(
                        'SenseVoiceSmall', 'faster-whisper-small',
                        'faster-whisper-large-v3', 'vosk-model-*',
                        'huggingface_cache', 'models', 'cache',
                    )
                    _shutil.copytree(_src, _dst, dirs_exist_ok=True, ignore=_ignore)
                except Exception:
                    pass

    def excepthook(exc_type, exc_value, exc_tb):
        # 本钩子是**唯一**接得住虚函数异常的地方(P3C-9 终审实测更正):
        #   · 没装自定义 excepthook 的宿主(PyQt 默认钩子 —— 例如只 import
        #     `src.gui.*` 的最小复现 / 裸脚本)下, paintEvent / resizeEvent / 定时器
        #     回调里的未捕获异常 = Windows fatal exception, **exit 127、无 summary、
        #     静默死**;
        #   · 本钩子装上之后**能收到**它, 进程存活、这里落一条 traceback。
        #     crash.log 里 162 条 `radial_menu.py ... in paintEvent` 与下面这个写入
        #     格式逐字对应 —— 那正是用户报障前最后一次运行的现场。
        #   · 所以"excepthook 够不着虚函数异常"是**错的说法**, 别据此去给自绘件/
        #     定时器路径加 try/except 兜底; 真正要记的是"没装钩子的进程没人接得住"。
        # ✅ T8 已收口(2026-09-14): 写入前先按大小轮转 —— 口径与门禁在
        #    `src/utils/logger.write_crash_log` / `tests/test_crash_log_rotation.py`。
        #    换掉的是这里原来那句 `open(..., "a")`(无轮转, 实测 2,315,326 字节)。
        #    落点放 logger.py 而非这里: main.py 一 import 就 CDLL 预载 torch 的 DLL,
        #    拿它当被测量量的宿主太贵。格式逐字未动(见 conftest.py 的 P3C-9 更正)。
        try:
            from src.utils.logger import write_crash_log
            write_crash_log(_app_dir, exc_type, exc_value, exc_tb)
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    sys.excepthook = excepthook

    if _app_dir not in sys.path:
        sys.path.insert(0, _app_dir)

    for _dir in ("config", "data", "data/memories", "logs", "cache", "cache/tts", "cache/gptsovits"):
        os.makedirs(os.path.join(_app_dir, _dir), exist_ok=True)

    _dist_db = os.path.join(_app_dir, "data", "chats.db")
    if not getattr(sys, 'frozen', False):
        _src_data = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
        if os.path.isdir(_src_data) and (not os.path.exists(_dist_db) or os.path.getsize(_dist_db) < 1024):
            _src_db = os.path.join(_src_data, "chats.db")
            if os.path.exists(_src_db) and os.path.getsize(_src_db) >= 1024:
                try:
                    _shutil.copy2(_src_db, _dist_db)
                    _src_cfg = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "settings.json")
                    _dst_cfg = os.path.join(_app_dir, "config", "settings.json")
                    if os.path.exists(_src_cfg):
                        _shutil.copy2(_src_cfg, _dst_cfg)
                except Exception:
                    pass
    return dlog


async def main_async(dlog=None):
    """异步主函数"""
    if dlog:
        dlog("main_async: entering")

    # 检测硬件
    if dlog:
        dlog("main_async: detecting hardware...")
    hw = detect_hardware()
    if dlog:
        dlog(f"main_async: GPU={hw.gpu_brand}/{hw.gpu_name}, VRAM={hw.vram_total_gb}GB, CPU cores={hw.cpu_physical_cores}")

    # 检查并加载本地模型
    downloader = ModelDownloader()
    model_path = downloader.get_latest_model_path()
    if model_path:
        if dlog:
            dlog(f"main_async: loading model from {model_path}")
        try:
            queue = await LocalLLMQueue.get_instance()
            queue.load_model(
                model_path=model_path,
                n_gpu_layers=hw.n_gpu_layers,
                n_ctx=hw.n_ctx,
                n_threads=hw.n_threads,
            )
            if dlog:
                dlog("main_async: model loaded, warming up...")
            queue.warmup()
            if dlog:
                dlog("main_async: model ready")
        except Exception as e:
            if dlog:
                dlog(f"main_async: model load failed: {e}")

    if dlog:
        dlog("main_async: importing MainWindow...")
    from src.gui.main_window import MainWindow
    if dlog:
        dlog("main_async: MainWindow imported OK")

    app = QApplication(sys.argv)
    app.setApplicationName("普瑞赛斯")
    app.setApplicationDisplayName("普瑞赛斯")
    app.setOrganizationName("普瑞赛斯")

    # 单实例限制
    #
    # 锁文件落在应用根（exe 旁 / 项目根）。**但那个位置经常不可写**：
    #   · 打包产物放 `C:\Program Files`、只读盘、U 盘；
    #   · 低完整性令牌跑高完整性构建出来的目录（本机 2026-10-20 实测：
    #     `D:\普瑞塞斯` 整个子树对低 IL 都是 Permission denied）。
    # 旧实现只捕获 `FileExistsError`，`os.open` 抛 `PermissionError` 时直接穿透
    # 成未捕获异常 → `main()` 兜底 `sys.exit(1)` → **窗口都建不出来**。
    # 单实例只是"别开两份"的体贴，不该有权力把程序打死，所以：
    #   ① 拿不到锁（任何 OSError）→ 放行，并在日志里留一句；
    #   ② 主位置不可写 → 依次换到"用户数据目录 / 临时目录"再试。
    def _lock_candidates():
        yield _app_root() / "instance.lock"
        for _env in ("LOCALAPPDATA", "APPDATA"):
            _v = os.environ.get(_env)
            if _v:
                yield Path(_v) / "Puresis" / "instance.lock"
        try:
            import tempfile
            yield Path(tempfile.gettempdir()) / "Puresis" / "instance.lock"
        except Exception:
            pass

    import atexit as _atexit
    _lock_paths = []
    for _c in _lock_candidates():
        _lock_paths.append(str(_c))
    _LOCK_FILE = _lock_paths[0]

    def _cleanup_lock():
        for _p in _lock_paths:
            try:
                if os.path.exists(_p):
                    os.unlink(_p)
            except Exception:
                pass
    _atexit.register(_cleanup_lock)

    def _try_lock(path):
        """返回 True=拿到 / False=别的实例活着 / None=这个位置用不了"""
        import ctypes, time
        for _ in range(3):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                try:
                    with open(path) as f:
                        pid = int(f.read().strip())
                    h = ctypes.windll.kernel32.OpenProcess(0x0400, False, pid)
                    if h:
                        ctypes.windll.kernel32.CloseHandle(h)
                        return False
                except Exception:
                    pass
                try:
                    os.unlink(path)
                except Exception:
                    pass
                time.sleep(0.1)
                continue
            except OSError:
                return None          # 目录不可写 / 路径非法 —— 换下一个候选
            try:
                os.write(fd, str(os.getpid()).encode())
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
            return True
        return True

    def _first_instance():
        nonlocal _LOCK_FILE
        for _c in _lock_paths:
            _r = _try_lock(_c)
            if _r is False:
                return False
            if _r is True:
                _LOCK_FILE = _c
                return True
        return True              # 全都不让写 —— 放行，程序能开比"锁唯一"重要

    if not _first_instance():
        if dlog:
            dlog("main_async: another instance is running, exiting")
        sys.exit(0)
    if dlog:
        dlog(f"main_async: lock file at {_LOCK_FILE}")

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    if dlog:
        dlog("main_async: creating MainWindow instance...")
    window = MainWindow(hardware_info=hw)
    if dlog:
        dlog(f"main_async: MainWindow created OK")

    if dlog:
        dlog("main_async: calling window.show()...")
    window.show()

    # 语义记忆(批次 2): 模型缺失时自动回落纯词法
    os.environ.setdefault("PURESIS_SEMANTIC", "1")

    # BGE-M3 后台预热(批次 9 卡死修复): 30s 级模型加载挪出主线程 ——
    # 否则首次对话的语义检索会在 GUI 线程同步加载, 表现为「卡死」。
    try:
        from src.services.semantic_memory import warmup_model
        warmup_model()
    except Exception:
        pass  # 预热失败静默 —— 首轮检索自动降级纯词法

    # 报障回路(A): 上次会话的未捕获异常 → Toast(细节落 logs/crash_digest.md)。
    # 整段 try/except —— 启动路径永不被报障自身弄坏(钩子零风险铁律的延伸)。
    try:
        from src.gui.toast import Toast
        from src.utils.crash_digest import render_toast_text, startup_crash_brief
        _t = render_toast_text(startup_crash_brief(str(_app_root())))
        if _t:
            Toast.info(window, _t)
    except Exception:
        pass

    # 后台同步
    def _sync_pull_background():
        try:
            import subprocess
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "sync_client.py")
            subprocess.run(
                [sys.executable, script, "pull", "--host", "127.0.0.1", "--port", "8765"],
                capture_output=True, timeout=30,
            )
        except Exception:
            pass
    import threading
    threading.Thread(target=_sync_pull_background, daemon=True).start()

    if dlog:
        dlog("main_async: entering event loop...")
    with loop:
        loop.run_forever()


def main():
    """主函数"""
    try:
        _app_dir = str(_app_root())
    except Exception:
        _app_dir = os.getcwd()

    dlog = None
    try:
        dlog = setup_environment()
    except Exception:
        pass

    if dlog:
        dlog("main: setup_environment completed, calling main_async...")

    try:
        asyncio.run(main_async(dlog=dlog))
    except KeyboardInterrupt:
        if dlog:
            dlog("main: KeyboardInterrupt, exiting")
        sys.exit(0)
    except Exception as e:
        import traceback
        if dlog:
            try:
                dlog(f"main: 启动失败: {e}")
                dlog(traceback.format_exc())
            except Exception:
                pass
        try:
            with open(os.path.join(_app_dir, "error.log"), "w", encoding="utf-8") as f:
                f.write(f"启动失败: {e}\n")
                traceback.print_exc(file=f)
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
