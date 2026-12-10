"""Supervise the detached core and register optional Windows sign-in startup."""

import os
import subprocess
import sys
import time
from pathlib import Path

from ..utils.single_instance import acquire_single_instance

ROLE = "core-supervisor"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_ENTRY = "PuresisCore"


def core_command(root, *, quiet=False, worker=False):
    python = Path(sys.executable)
    if getattr(sys, "frozen", False):
        command = [str(python), "--core"]
    else:
        if quiet and os.name == "nt" and python.with_name("pythonw.exe").is_file():
            python = python.with_name("pythonw.exe")
        command = [str(python), str(Path(root) / "puresis_core.py")]
    if worker:
        command.append("--core-worker")
    return command


def supervise(root, log, *, at_sign_in=False):
    lock = acquire_single_instance(root, role=ROLE)
    if not lock.acquired:
        return 0
    delay = 1
    child = None
    try:
        if at_sign_in:
            from threading import Thread
            from .napcat_launcher import launch_at_sign_in
            Thread(target=launch_at_sign_in, args=(log,), daemon=True).start()
        while True:
            since = time.monotonic()
            try:
                child = subprocess.Popen(core_command(root, worker=True), cwd=str(root),
                                         stdin=subprocess.DEVNULL,
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                log.info("Core 工作进程已启动 pid=%s", child.pid)
                code = child.wait()
                child = None
            except OSError as exc:
                log.error("Core 工作进程启动失败：%s", exc)
                code = 1
            if code == 0:
                return 0
            if time.monotonic() - since >= 120:
                delay = 1
            log.warning("Core 异常退出（%s），%s 秒后重启", code, delay)
            time.sleep(delay)
            delay = min(delay * 2, 60)
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            if child is not None and child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            log.warning("未能在 5 秒内结束 Core 工作进程")
        finally:
            lock.release()


def startup_status(root):
    if os.name != "nt":
        return False
    import winreg

    expected = subprocess.list2cmdline([*core_command(root, quiet=True), "--autostart"])
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _ENTRY)
        return value == expected
    except FileNotFoundError:
        return False


def set_startup(root, enabled):
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            command = subprocess.list2cmdline([*core_command(root, quiet=True), "--autostart"])
            winreg.SetValueEx(key, _ENTRY, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, _ENTRY)
            except FileNotFoundError:
                pass
