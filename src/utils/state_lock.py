"""JSON 状态读改写互斥：同进程线程锁 + 操作系统文件锁。

锁覆盖读取到替换文件的完整过程；进程退出后由系统释放，不删除锁文件。
同一线程可以重入，供 apply_and_save -> save 等调用共用。
"""
from contextlib import contextmanager
from functools import wraps
import os
from pathlib import Path
import threading
import time

_guard = threading.Lock()
_locks = {}
_held = threading.local()


def state_signature(path: Path) -> tuple[int, int, int]:
    """原子替换可能保留相同修改时间，同时比较文件标识和大小。"""
    stat = path.stat()
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


@contextmanager
def state_lock(path, timeout=10.0):
    raw = str(path)
    # sqlite 的 `:memory:`（以及 `file:` URI）没有真实文件可钉：resolve() 会把它
    # 拼成 `<cwd>\:memory:`，Windows 上 open 直接 OSError(22)（2026-11-12 实测：
    # ChatManager 用内存库时 StorageService 初始化全挂）。这类虚拟路径只保留
    # 进程内 RLock —— 它本来也不可能被另一个进程打开。
    virtual = raw.startswith(":memory:") or raw.startswith("file:")
    p = Path(raw)
    if not virtual:
        p = p.resolve()
    key = os.path.normcase(str(p))
    with _guard:
        lock = _locks.setdefault(key, threading.RLock())
    if not lock.acquire(timeout=timeout):
        raise TimeoutError(f"状态锁等待超时: {p.name}")
    held = getattr(_held, "paths", None)
    if held is None:
        held = _held.paths = set()
    try:
        if key in held:
            yield
            return
        if virtual:
            held.add(key)
            try:
                yield
            finally:
                held.remove(key)
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(str(p) + ".lock", "a+b") as fp:
            if os.fstat(fp.fileno()).st_size == 0:
                fp.write(b"0")
                fp.flush()
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fp.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"状态锁等待超时: {p.name}")
                    time.sleep(0.02)
            held.add(key)
            try:
                yield
            finally:
                held.remove(key)
                fp.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
    finally:
        lock.release()


def locked_state(method):
    """给拥有 _path 的状态服务的同步操作加锁。"""
    @wraps(method)
    def call(self, *args, **kwargs):
        path = getattr(self, "_path", None) or getattr(self, "_persistence_path", None)
        if path is None:
            return method(self, *args, **kwargs)
        with state_lock(path):
            return method(self, *args, **kwargs)
    return call
