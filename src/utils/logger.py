"""统一日志系统 — 替代散落各处的 print()

用法：
    from ..utils.logger import get_logger
    logger = get_logger(__name__)
    logger.info("启动完成")
    logger.debug("调试信息")
    logger.warning("警告")
    logger.error("错误")
"""

import logging
import os
import sys
import tempfile
from logging.handlers import RotatingFileHandler
from pathlib import Path


_initialized = False

# 文件日志实际落在哪（诊断用；None = 本轮连临时目录都没开出来）
_active_log_path = None


def active_log_path():
    """返回当前生效的日志文件路径（没开出来返回 None）

    打包版里日志目录可能不可写（低权限跑 `Program Files` 下的产物、
    或高完整性构建出来的 `_internal/`），此时会降级到临时目录 ——
    运维排查要能知道"日志到底写哪儿去了"。
    """
    return _active_log_path


def _candidate_log_dirs():
    """按优先级给出可尝试的日志目录

    1. `path_utils.log_dir()` —— 已经做过"真写一个探针文件"的可写性探测，
       开发模式和可写部署下就是项目根的 `logs/`，不可写时自动回落到
       `%LOCALAPPDATA%\\Puresis\\logs` 或临时目录
    2. 系统临时目录下的 `puresis-logs/`（连 log_dir 的回落都失败时的最后一站）

    **每一个候选都必须自己扛住异常**。`tempfile.gettempdir()` 在没有任何
    可写临时目录的机器上会抛 `FileNotFoundError`（不是返回路径），而它在
    生成器里被 yield 出去时，调用方的 `try` 已经不在作用域了 —— 会直接
    穿透成 import 期崩溃。2026-10-20 实测栽过这一下。
    """
    from ..utils.path_utils import log_dir
    try:
        yield log_dir()
    except Exception:                     # noqa: BLE001 —— 拿不到就跳过这个候选
        pass
    try:
        yield Path(tempfile.gettempdir()) / "puresis-logs"
    except Exception:                     # noqa: BLE001 —— 没临时目录就别给这个候选
        return


def _open_file_handler():
    """尽力开一个滚动文件日志；开不出来就返回 (None, None)

    **绝不能抛异常**：本函数在 `get_logger()` 里、也就是在模块 import 期被调用
    一次（`logger = get_logger(__name__)` 满仓都是）。import 期抛错等于整个程序
    起不来，而且栈顶停在 logger 自己身上，现场看着像"日志坏了"而不是"目录权限"。
    2026-10-20 实测：打包版 `Puresis.exe` 低权限启动必死在这行
    `RotatingFileHandler(...)` 的 `PermissionError`，窗口都没建。
    """
    global _active_log_path
    last_err = None
    for d in _candidate_log_dirs():
        try:
            d.mkdir(parents=True, exist_ok=True)
            path = d / "puresis.log"
            # 先真开一次：目录存在 ≠ 可写（只读挂载、高完整性 `_internal` 都这样）
            fh = RotatingFileHandler(
                str(path), maxBytes=5 * 1024 * 1024, backupCount=5,
                encoding="utf-8"
            )
            _active_log_path = str(path)
            return fh, path
        except (OSError, ValueError) as e:      # PermissionError 是 OSError 子类
            last_err = e
            continue
    _active_log_path = None
    return None, last_err


def _setup_root_logger():
    """初始化根日志器（只执行一次）"""
    global _initialized
    if _initialized:
        return
    _initialized = True

    root = logging.getLogger("puresis")
    root.setLevel(logging.DEBUG)

    # 文件 handler — 滚动日志 5MB × 5，开不出来就退化成"只有控制台"
    fh, _info = _open_file_handler()
    if fh is not None:
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter(
            '[%(asctime)s] %(name)s %(levelname)s: %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        ))
        root.addHandler(fh)

    # 控制台 handler — INFO 级别
    # `console=False` 的打包 exe 里 sys.stdout / sys.stderr 都是 **None**，
    # 挂一个 stream=None 的 handler 会在每条日志上抛 AttributeError 再被
    # logging 的内部 handleError 吞掉（日志静默丢失），所以先探一下。
    stream = sys.stdout or sys.stderr
    if stream is not None:
        ch = logging.StreamHandler(stream)
        ch.setLevel(logging.INFO)
        ch.setFormatter(logging.Formatter(
            '[%(levelname)s] %(name)s: %(message)s'
        ))
        root.addHandler(ch)

    # 一个 handler 都没有时（无控制台 + 目录不可写）别让记录变哑弹：
    # 挂 NullHandler 只是让 logging 不再抱怨，诊断信息靠 active_log_path() 查。
    if not root.handlers:
        root.addHandler(logging.NullHandler())

    # 捕获未处理异常
    def excepthook(exc_type, exc_value, exc_tb):
        root.error("未捕获的异常", exc_info=(exc_type, exc_value, exc_tb))
    sys.excepthook = excepthook

    # 把 `src.*` 这棵子树也接到 handler 上（2026-10-24 修）
    #
    # 本仓有两套模块名：走 `get_logger(__name__)` 的会变成 `puresis.xxx`，
    # 而直接 `logging.getLogger(__name__)` 的拿到的是 `src.gui.background_wiring`
    # 这种真名 —— 后者不在 `puresis` 这棵树下，**一条 INFO 都进不了文件**
    # （文件 handler 只挂在 `puresis` 上，root 是空的）。实测因此静默的模块
    # 一度有 15 个，恰好覆盖 QQ 桥 / 发件 / outbox / 写入闸门这一整条最需要
    # 排障的链路。
    #
    # 修法选在源头（给 `src` 挂同一个 handler）而不是逐个改模块：
    # ① 模块自己怎么取名都不会再丢日志；② 不用去动 15 个文件的 import。
    # `src` 的 level 必须是 DEBUG —— 它的默认 level 是 WARNING，会把子 logger
    # 的 INFO **先在祖先这层过滤掉**（不是 handler 那层，改 handler level 没用）。
    src_root = logging.getLogger("src")
    src_root.setLevel(logging.DEBUG)
    # **不要**关掉 propagate：root 上没有 app 的 handler（app 的 handler 只挂在
    # `puresis` / `src` 两棵树上），冒泡到 root 不会再写一遍；而一旦关掉，
    # 所有挂在 root 上的捕获（pytest 的 caplog、将来的崩溃上报）就看不见
    # `src.*` 的日志了 —— 2026-10-24 实测：关掉后 test_design_tokens 里
    # 那条 `set_persona_accent` 的 caplog 断言立刻变红。
    # 两棵树的 propagate 都保持默认 True；重复写由 test_logger_tree_wiring 的
    # G4（同一条记录只落盘一次）盯着。
    for _h in root.handlers:
        src_root.addHandler(_h)


# ── crash.log(T8) ────────────────────────────────────────────────────────────
# 与上面 logs/puresis.log 的 5MB×5 **刻意不同**: crash.log 只留一份 `.1`。
# 它是"用户报障前最后一次运行"的现场快照, 不是审计流水 —— 留五份只会让人
# 不知道该看哪份(main.py 的 excepthook 原先是 `open(..., "a")`, 自 2026-06-03
# 起没轮转过, 实测 2,315,326 字节 / 7893 条)。
CRASH_LOG_MAX_BYTES = 2 * 1024 * 1024


def rotate_crash_log(path, max_bytes=CRASH_LOG_MAX_BYTES):
    """按大小轮转一次: 到阈值就把当前那份改名 `<path>.1`(**覆盖**上一份)

    返回"这一趟真轮转了没有" —— 让调用方能区分"没到阈值"和"轮转失败"。
    **不抛异常**: 这条路只在未捕获异常里走, 日志自己再炸一次就没意义了。
    """
    try:
        if os.path.getsize(path) < max_bytes:
            return False
        os.replace(path, str(path) + ".1")
        return True
    except OSError:
        return False


def write_crash_log(app_dir, exc_type, exc_value, exc_tb,
                    max_bytes=CRASH_LOG_MAX_BYTES):
    """把一条未捕获异常落到 `<app_dir>/crash.log`, **写之前先轮转**

    格式与 main.py 里原来那句逐字一致(crash.log 已有的 7893 条就是这个格式,
    conftest.py 的 P3C-9 更正按它做过比对, 别顺手改)。
    """
    import datetime
    import traceback
    path = os.path.join(str(app_dir), "crash.log")
    rotate_crash_log(path, max_bytes)
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now()}] 未捕获的异常:\n")
            traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
            f.write("\n")
    except Exception:
        pass


def get_logger(name: str) -> logging.Logger:
    """获取子日志器

    Args:
        name: 模块名，通常传 __name__

    Returns:
        logging.Logger 实例
    """
    _setup_root_logger()
    # 去掉公共前缀，缩短日志名
    short_name = name.replace("src.", "").replace("src/", "")
    return logging.getLogger(f"puresis.{short_name}")
