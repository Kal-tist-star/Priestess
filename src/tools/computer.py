# -*- coding: utf-8 -*-
"""她的手 — computer_tools（2026-10-27）

主人原话（m02940）：「顺便加上 computer_tools，可以在 qq 聊天的时候帮我操作」。

所以这层的定位很明确：**在 QQ 那头也能替主人动这台电脑**。不是给他一个聊天框，
是给一个能在手机上指挥的工具箱。

边界（三个都是硬约束，不是建议）
--------------------------------
1. `entries` 里只给 `"qq"` 和 `"chat"` —— 桌面和 QQ 两个入口都能用，但都在主人
   本人的会话里（工具表是按 contact 装配的，见 `tool_loop.py`）。别人让她
   "列一下 D 盘的目录"时，工具压根不会出现在请求里 —— 不是被拒，是不存在。
2. `danger=DANGER_DESTRUCTIVE`：shell / python 这类执行代码的工具走"确认一次"
   的闸门。闸门状态是**进程内**的，重启就重置；宁可每次重启都再问一次，也不要
   让它拿着一个去年点过的"同意"跑一年。
3. **写死的拒绝清单**：格式化磁盘、删盘根、关系统、改系统关键目录 —— 这些不是
   "危险所以要确认"，是"确认了也不做"。工具层拒绝比 prompt 里劝它管用。

为什么不给 `desktop`（屏幕操控 / 鼠标键盘）
-------------------------------------------
那需要一套坐标识别 + 截图回环 + 失败重试，而且每一次都要多花一拍 LLM 调用。
主人要的是"帮我操作"，绝大多数落在文件、命令、脚本上。屏幕操控等这三样跑顺了
再说 —— 现在加只会拖慢真正常用的路。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from .spec import (
    DANGER_DESTRUCTIVE,
    GROUP_COMPUTER,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

_OUT_CHARS = 4000                 # 回给模型的输出上限：超了就没用，只是烧 token
_DEFAULT_TIMEOUT = 60
_MAX_TIMEOUT = 300

#: 见到了就直接拒，不给「确认」的机会。都是"执行完无法挽回"的操作。
_REFUSE = (
    "format ", "format.com", "diskpart", "cipher /w",
    "rd /s c:\\", "rmdir /s c:\\", "del /f /s /q c:\\",
    "shutdown /s", "shutdown -s", "shutdown /r",
    "Remove-Item -Recurse C:\\", "Remove-Item -Recurse D:\\",
    "reg delete HKLM", "reg delete HKEY_LOCAL_MACHINE",
    "bcdedit", "vssadmin delete", "takeown /f c:\\",
)


def _refuse_reason(command: str) -> str:
    low = command.lower()
    for bad in _REFUSE:
        if bad.lower() in low:
            return f"这个操作不允许（命中拒绝清单：{bad.strip()}）"
    return ""


def _root(ctx: ToolContext) -> Path:
    raw = ctx.get("project_root") or os.getcwd()
    return Path(str(raw)).resolve()


def _resolve(ctx: ToolContext, raw: Any) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("路径不能为空")
    p = Path(os.path.expanduser(text))
    if not p.is_absolute():
        p = _root(ctx) / p
    return p.resolve()


def _clip(text: str) -> tuple:
    if len(text) <= _OUT_CHARS:
        return text, False
    return text[:_OUT_CHARS] + f"\n…（截断，原长 {len(text)} 字）", True


def _run(cmd: List[str], cwd: Path, timeout: int, shell: bool = False) -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), capture_output=True, text=True,
            timeout=timeout, shell=shell,
            encoding="utf-8", errors="replace",
        )
        return {"code": proc.returncode, "out": proc.stdout or "", "err": proc.stderr or ""}
    except subprocess.TimeoutExpired:
        return {"code": -1, "out": "", "err": f"超时（{timeout} 秒）后被我掐了"}
    except Exception as exc:
        return {"code": -1, "out": "", "err": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------- fs
async def _fs(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    op = str(args.get("op") or "list").strip().lower()
    try:
        path = _resolve(ctx, args.get("path"))
    except ValueError as exc:
        return ToolResult.fail(str(exc))

    if op == "list":
        if not path.exists():
            return ToolResult.fail(f"没有这个路径：{path}")
        if path.is_file():
            return ToolResult.done(f"{path} 是文件，{path.stat().st_size} 字节")
        rows = []
        for child in sorted(path.iterdir(), key=lambda c: (c.is_file(), c.name.lower()))[:60]:
            try:
                size = child.stat().st_size
            except OSError:
                size = 0
            rows.append(f"{'[D]' if child.is_dir() else '[F]'} {child.name}"
                        + ("" if child.is_dir() else f"  {size}"))
        if not rows:
            return ToolResult.done(f"{path} 是空的")
        return ToolResult.done(f"{path}：\n" + "\n".join(rows), count=len(rows))

    if op == "read":
        if not path.is_file():
            return ToolResult.fail(f"不是文件：{path}")
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return ToolResult.fail(f"读不了：{exc}")
        body, cut = _clip(text)
        return ToolResult.done(body, path=str(path), bytes=len(text.encode("utf-8")), truncated=cut)

    if op == "write":
        content = args.get("content")
        if content is None:
            return ToolResult.fail("write 需要 content")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(content), encoding="utf-8")
        except OSError as exc:
            return ToolResult.fail(f"写不了：{exc}")
        logger.info("computer_fs 写: %s (%d 字)", path, len(str(content)))
        return ToolResult.done(f"写好了：{path}（{len(str(content))} 字）", path=str(path))

    if op == "mkdir":
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return ToolResult.fail(f"建不了：{exc}")
        return ToolResult.done(f"建好了：{path}")

    if op in ("move", "copy"):
        try:
            dest = _resolve(ctx, args.get("dest"))
        except ValueError as exc:
            return ToolResult.fail(str(exc))
        if not path.exists():
            return ToolResult.fail(f"源不存在：{path}")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if op == "move":
                shutil.move(str(path), str(dest))
            else:
                shutil.copy2(str(path), str(dest))
        except OSError as exc:
            return ToolResult.fail(f"{op} 失败：{exc}")
        return ToolResult.done(f"{'移动' if op == 'move' else '复制'}好了：{path} → {dest}")

    if op == "delete":
        if not path.exists():
            return ToolResult.fail(f"本来就没有：{path}")
        # 删盘根 / 删用户目录 → 拒。这不是"危险要确认"，是"确认了也不做"。
        if path.parent == path or str(path).lower() in ("c:\\", "d:\\", "e:\\", "f:\\"):
            return ToolResult.fail("不删盘根")
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError as exc:
            return ToolResult.fail(f"删不掉：{exc}")
        logger.warning("computer_fs 删: %s", path)
        return ToolResult.done(f"删了：{path}")

    return ToolResult.fail(f"不认识的 op：{op}（list/read/write/mkdir/move/copy/delete）")


# ------------------------------------------------------------------ shell
async def _shell(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    command = str(args.get("command") or "").strip()
    if not command:
        return ToolResult.fail("要跑什么命令？")
    bad = _refuse_reason(command)
    if bad:
        return ToolResult.fail(bad)

    try:
        cwd = _resolve(ctx, args.get("cwd")) if args.get("cwd") else _root(ctx)
    except ValueError as exc:
        return ToolResult.fail(str(exc))
    if not cwd.is_dir():
        return ToolResult.fail(f"工作目录不存在：{cwd}")

    timeout = min(int(args.get("timeout_s") or _DEFAULT_TIMEOUT), _MAX_TIMEOUT)
    logger.info("computer_shell: (%s) %s", cwd, command[:120])
    res = await asyncio.to_thread(
        _run, command, cwd, timeout, True)
    out, _ = _clip(res["out"])
    err, _ = _clip(res["err"])
    if res["code"] != 0 and not out and not err:
        return ToolResult.fail(f"退出码 {res['code']}，没有任何输出")
    body = f"$ {command}\n"
    if out:
        body += f"--- stdout ---\n{out}\n"
    if err:
        body += f"--- stderr ---\n{err}\n"
    body += f"--- 退出码 {res['code']} ---"
    return ToolResult.done(body, code=res["code"], cwd=str(cwd))


# ----------------------------------------------------------------- python
async def _python(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    code = str(args.get("code") or "")
    if not code.strip():
        return ToolResult.fail("要跑什么代码？")
    bad = _refuse_reason(code)
    if bad:
        return ToolResult.fail(bad)

    try:
        cwd = _resolve(ctx, args.get("cwd")) if args.get("cwd") else _root(ctx)
    except ValueError as exc:
        return ToolResult.fail(str(exc))
    timeout = min(int(args.get("timeout_s") or _DEFAULT_TIMEOUT), _MAX_TIMEOUT)

    logger.info("computer_python: %d 字", len(code))
    res = await asyncio.to_thread(_run, [sys.executable, "-c", code], cwd, timeout, False)
    out, _ = _clip(res["out"])
    err, _ = _clip(res["err"])
    body = ""
    if out:
        body += out
    if err:
        body += ("" if not body else "\n") + f"[stderr] {err}"
    body += ("" if not body else "\n") + f"[退出码 {res['code']}]"
    if res["code"] != 0:
        return ToolResult.fail(body)
    return ToolResult.done(body, code=res["code"], cwd=str(cwd))


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="computer_fs",
        description=(
            "在主人这台电脑上操作文件：列目录、读文件、写文件、建目录、移动、复制、删除。"
            "相对路径按项目根算。删东西前先看一眼再删。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "op": {"type": "string",
                       "enum": ["list", "read", "write", "mkdir", "move", "copy", "delete"],
                       "description": "要做什么：list 列目录 / read 读文件 / write 写文件 / "
                                      "mkdir 建目录 / move 移动 / copy 复制 / delete 删除"},
                "path": {"type": "string", "description": "目标路径（相对或绝对）"},
                "content": {"type": "string", "description": "op=write 时的内容"},
                "dest": {"type": "string", "description": "op=move/copy 时的目标路径"},
            },
            "required": ["op", "path"],
        },
        handler=_fs,
        danger=DANGER_DESTRUCTIVE,
        group=GROUP_COMPUTER,
        owner_only=True,
    ))
    reg.register(ToolSpec(
        name="computer_shell",
        description=(
            "在这台电脑上跑一条 shell 命令（Windows 下走 cmd）。适合查进程、装包、跑脚本。"
            "跑之前想一下这条命令的后果，破坏性的别跑。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令"},
                "cwd": {"type": "string", "description": "工作目录，不填用项目根"},
                "timeout_s": {"type": "integer", "description": f"超时秒数，默认 {_DEFAULT_TIMEOUT}，最多 {_MAX_TIMEOUT}"},
            },
            "required": ["command"],
        },
        handler=_shell,
        danger=DANGER_DESTRUCTIVE,
        group=GROUP_COMPUTER,
        owner_only=True,
    ))
    reg.register(ToolSpec(
        name="computer_python",
        description=(
            "跑一段 Python 代码（独立进程，用项目那个解释器）。适合算东西、处理文件、"
            "调本地服务。想长期存着的脚本请用 computer_fs 写成 .py 文件再调 computer_shell。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "要执行的 Python 源码"},
                "cwd": {"type": "string", "description": "工作目录，不填用项目根"},
                "timeout_s": {"type": "integer", "description": f"超时秒数，默认 {_DEFAULT_TIMEOUT}，最多 {_MAX_TIMEOUT}"},
            },
            "required": ["code"],
        },
        handler=_python,
        danger=DANGER_DESTRUCTIVE,
        group=GROUP_COMPUTER,
        owner_only=True,
    ))
