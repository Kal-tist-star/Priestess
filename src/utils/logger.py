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
from logging.handlers import RotatingFileHandler
from pathlib import Path


_initialized = False


def _setup_root_logger():
    """初始化根日志器（只执行一次）"""
    global _initialized
    if _initialized:
        return
    _initialized = True

    from ..utils.path_utils import project_root
    log_dir = project_root() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "puresis.log"

    root = logging.getLogger("puresis")
    root.setLevel(logging.DEBUG)

    # 文件 handler — 滚动日志 5MB × 5
    fh = RotatingFileHandler(
        str(log_file), maxBytes=5 * 1024 * 1024, backupCount=5,
        encoding="utf-8"
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(
        '[%(asctime)s] %(name)s %(levelname)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    ))
    root.addHandler(fh)

    # 控制台 handler — INFO 级别
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(
        '[%(levelname)s] %(name)s: %(message)s'
    ))
    root.addHandler(ch)

    # 捕获未处理异常
    def excepthook(exc_type, exc_value, exc_tb):
        root.error("未捕获的异常", exc_info=(exc_type, exc_value, exc_tb))
    sys.excepthook = excepthook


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
