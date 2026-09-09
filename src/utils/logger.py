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
