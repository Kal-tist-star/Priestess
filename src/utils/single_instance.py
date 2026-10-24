# -*- coding: utf-8 -*-
"""单实例锁（2026-10-24 从 main.py 抽出并修两处真 bug）。

## 为什么要抽出来

这段逻辑原本内联在 `main.py::main_async` 里，**一行测试都没有** —— 而它
恰好是"错了就静默"的那类：锁写不进去就放行、PID 解析失败就删锁重试。
抽成模块以后 `tests/test_single_instance.py` 能把每条分支都钉住。

## 修的 bug（原实现实测）

1. **退出时删掉别人的锁**。原 `_cleanup_lock()` 遍历**全部候选路径**
   逐个 `unlink`，而不是只删自己真正拿到的那个。两个实例各持不同候选
   （A 拿到项目根、B 拿到 LOCALAPPDATA）时，A 退出会把 B 的锁也删掉；于是
   第三个实例启动时看到"没锁"，也跟着起来 —— 单实例失效，三个进程写同一个
   SQLite。现在只删 `acquired`。

2. **PID 复用导致假"已在运行"**。原逻辑只看 `OpenProcess(PID)` 是否成功。
   Windows 的 PID 会被复用：上一个 Puresis 崩掉后 PID 被别家进程拿去，
   新实例就永远起不来，而且没有任何提示。现在额外比对进程的
   **创建时间**（锁文件里记下来），对不上就认为旧锁是僵尸。

3. **锁文件内容不是原子写入**。`os.write(fd, pid)` 后立刻 close，另一方
   可能读到空文件；空内容 → `int()` 抛异常 → 走"当僵尸删掉"分支，恰好
   掩盖问题。现在写 `pid 创建时间`，读的时候容忍空/半截内容。

## 设计上**故意**保留的取舍

拿不到锁（目录不可写）时**放行**。单实例只是体贴，不该有权力让程序开不了 ——
本机实战：`D:\\普瑞塞斯` 整个子树对低完整性令牌 Permission denied，
旧实现没 catch `PermissionError`，窗口都建不出来。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Optional

LOCK_NAME = "instance.lock"


def _lock_name(role: str) -> str:
    """锁文件名按角色区分（批次 2a）。

    gui 用旧名 `instance.lock`（兼容已部署机器上正持有的锁）；core 用
    `instance-core.lock`。**两个角色必须能同时活**：GUI 开着、core 常驻
    是常态，一把锁会把对方顶掉。
    """
    return LOCK_NAME if role == "gui" else f"instance-{role}.lock"


def default_candidates(app_root: Path, role: str = "gui") -> List[Path]:
    """候选锁路径，按优先级：应用根 → 用户目录 → 临时目录。

    应用根排第一（同机用同一个 exe 时最直观），但**经常不可写** ——
    打包到 Program Files、只读盘、低完整性令牌跑高完整性目录都会拒。
    所以后面必须有两个兜底。
    """
    name = _lock_name(role)
    out = [Path(app_root) / name]
    for env in ("LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(env)
        if value:
            out.append(Path(value) / "Puresis" / name)
    import tempfile
    try:
        out.append(Path(tempfile.gettempdir()) / "Puresis" / name)
    except Exception:
        pass
    return out


def is_role_running(app_root: Path, role: str = "core") -> bool:
    """这个角色现在有没有活着的持有者（批次 2a：GUI 拉起 core 前问一句）。

    只读不抢：扫该角色的全部候选路径，任何一个锁的持有进程还活着即真。
    与 InstanceLock._holder_alive 同一套僵尸判定（PID 活 + 创建时间对上）。
    """
    lock = InstanceLock(default_candidates(app_root, role))
    return any(lock._holder_alive(p) for p in lock.candidates)


def _process_start_time(pid: int) -> Optional[float]:
    """进程创建时间（Windows）。拿不到返回 None。

    只用 PID 判活会误判：Windows 会复用 PID，崩掉的 Puresis 的号被别人
    拿去之后，新实例就永远起不来且没有任何提示（实测过一次，只能手动删锁）。
    创建时间对不上 ⇒ 旧锁是僵尸。
    """
    if pid <= 0:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return None
        try:
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            if not kernel32.GetProcessTimes(
                    handle, ctypes.byref(created), ctypes.byref(exited),
                    ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return (created.dwHighDateTime << 32 | created.dwLowDateTime) / 1e7
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def _alive(pid: int) -> bool:
    """PID 是否**还活着**（不限权限查询）。"""
    if pid <= 0:
        return False
    try:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            # 已退出但句柄还在的话，退出码有效 —— 这里只判"能开且没退出"
            code = ctypes.c_ulong(0)
            if ctypes.windll.kernel32.GetExitCodeProcess(
                    handle, ctypes.byref(code)):
                return code.value == 259      # STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        # ctypes 不可用（非 Windows / 沙箱）时退回最朴素的存在性判断
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False


def _read_stamp(path: Path):
    """读锁文件 → (pid, 创建时间)。任何异常都返回 (0, None)（当僵尸）。"""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return 0, None
    if not text:
        return 0, None
    parts = text.split()
    try:
        pid = int(parts[0])
    except (ValueError, IndexError):
        return 0, None
    stamp = None
    if len(parts) > 1:
        try:
            stamp = float(parts[1])
        except ValueError:
            stamp = None
    return pid, stamp


class InstanceLock:
    """拿一个锁；拿不到就记住原因。

    `acquired` 是**真正拿到的那个路径** —— 退出时只删它。这是修掉的 bug 1：
    原实现遍历全部候选路径删，会把别的实例的锁一并删掉。
    """

    def __init__(self, candidates: List[Path]):
        self.candidates = [Path(c) for c in candidates]
        self.acquired: Optional[Path] = None
        # 全都不让写时为 True —— 放行，程序能开比"锁唯一"重要
        self.degraded = False
        self.other_running = False

    # ── 拿 ────────────────────────────────────────────────

    def acquire(self) -> bool:
        """True = 可以继续启动。False = 已经有实例在跑。"""
        for path in self.candidates:
            state = self._try_one(path)
            if state == "got":
                self.acquired = path
                return True
            if state == "busy":
                self.other_running = True
                return False
            # "unusable" → 换下一个候选
        # 一个都写不进去：放行但记下来（degraded）
        self.degraded = True
        return True

    def _try_one(self, path: Path) -> str:
        """返回 'got' / 'busy' / 'unusable'。"""
        for _ in range(3):
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                return "unusable"
            try:
                fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
            except FileExistsError:
                if self._holder_alive(path):
                    return "busy"
                # 僵尸锁：持锁进程已死（或 PID 被复用）→ 删掉重试
                try:
                    path.unlink()
                except OSError:
                    return "unusable"
                time.sleep(0.05)
                continue
            except OSError:
                return "unusable"
            self._write_stamp(fd)
            return "got"
        return "busy"        # 三轮都被抢先 —— 当别人拿着

    def _holder_alive(self, path: Path) -> bool:
        pid, stamp = _read_stamp(path)
        if pid <= 0 or not _alive(pid):
            return False
        if stamp is None:
            return True              # 老格式（只有 PID）：信它活着
        actual = _process_start_time(pid)
        if actual is None:
            return True              # 拿不到创建时间就保守认为活着
        # 容差 2 秒：两次取时间的精度不同（秒 vs 100ns）
        return abs(actual - stamp) <= 2.0

    def _write_stamp(self, fd: int):
        """写 `pid 创建时间`。对空/半截内容的读取已在 `_read_stamp` 兜住。"""
        stamp = _process_start_time(os.getpid())
        body = f"{os.getpid()} {stamp:.3f}" if stamp else f"{os.getpid()}"
        try:
            os.write(fd, body.encode("utf-8"))
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass

    # ── 放 ────────────────────────────────────────────────

    def release(self):
        """只删**自己拿到的那个**。删别人的锁 = 单实例失效。"""
        path = self.acquired
        self.acquired = None
        if path is None:
            return
        try:
            pid, _ = _read_stamp(path)
            if pid and pid != os.getpid():
                return               # 已被别人接管，别动
            path.unlink()
        except OSError:
            pass

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


def acquire_single_instance(app_root: Path, role: str = "gui") -> InstanceLock:
    """唯一调用口。返回的锁对象要一直活着（atexit 里 release）。

    role（批次 2a）："gui"（默认，旧锁名）或 "core"（instance-core.lock）。
    GUI 与 core 是**两个角色两把锁**，同时活是常态。
    """
    lock = InstanceLock(default_candidates(app_root, role))
    lock.acquire()
    return lock
