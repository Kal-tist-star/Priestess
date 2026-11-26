"""原子 JSON 落盘 —— 先写 .tmp，flush + fsync，再 os.replace 换名。

为什么需要
----------
JSON 状态文件（mood / episodes / proactive / memory）原本是直接
``open(path, "w")`` 覆盖写的。进程在写一半时崩掉、断电、或被任务管理器杀掉，
留下的就是一个被截断的 JSON。下次启动 ``json.load`` 抛异常，代码里普遍是
``except Exception: pass``，于是整段状态静默退回默认值 —— 外部看到的现象是
"她突然不记得昨天聊过什么"，而日志里一个字都没有。

``os.replace`` 在同一卷上是原子的（Windows 走 MoveFileEx/ReplaceFile），
所以目标文件永远是"旧的完整内容"或"新的完整内容"，不存在半个。

全仓唯一的正确实现原本是 ``life_simulator._save()``（tmp + os.replace），
本模块把它抽出来给其余四处复用，并补上它缺的 flush + fsync。
"""

import json
import os
import time
from pathlib import Path
from typing import Any, Union

__all__ = ["save_json_atomic", "load_json_or"]


def _replace_with_retry(source, destination):
    """Windows 扫描器等短暂占用文件时有限重试，最终失败仍抛出。"""
    for attempt in range(5):
        try:
            os.replace(source, destination)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == 4:
                raise
            time.sleep(.01 * (2 ** attempt))


def save_json_atomic(
    path: Union[str, Path],
    data: Any,
    *,
    indent: int = 2,
    ensure_ascii: bool = False,
) -> None:
    """原子写 JSON 文件。

    失败时清理 tmp 并重新抛出，由调用方决定是否吞掉 —— 本模块不替调用方
    决定"写失败算不算严重"。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=ensure_ascii, indent=indent)
            f.flush()
            # fsync 保证内核缓冲落盘；少了它，"断电"场景下 tmp 仍可能是空的，
            # 而 os.replace 只保证改名原子，不保证内容已持久化。
            os.fsync(f.fileno())
        _replace_with_retry(tmp, path)
    except BaseException:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def load_json_or(path: Union[str, Path], default: Any) -> Any:
    """读 JSON，文件不存在或内容损坏时返回 ``default``。

    仅用于"读不到就用默认值"语义明确的调用点；不要把需要区分
    "文件不存在"和"文件损坏"的地方也接进来。
    """
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default
