"""Read the foreground video app of an explicitly selected Android device."""
import asyncio
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

APPS = {"tv.danmaku.bili": "B站", "com.ss.android.ugc.aweme": "抖音"}


def _adb(binary, args, *, as_bytes=False):
    executable = binary or shutil.which("adb")
    if not executable:
        raise ValueError("请选择 Android platform-tools 或模拟器自带的 adb.exe")
    result = subprocess.run([executable, *args], capture_output=True, timeout=15,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError("ADB 未连接，请检查模拟器和设备授权")
    return result.stdout if as_bytes else result.stdout.decode("utf-8", errors="replace")


def devices(binary):
    return [m.group(1) for m in re.finditer(r"^(\S+)\s+device\s*$", _adb(binary, ["devices"]), re.M)]


def _selected_device(options):
    serial = options.get("serial")
    if not serial:
        raise ValueError("请先在角色见闻中选择专用模拟器")
    binary = options.get("adb")
    def run(*args):
        return _adb(binary, ["-s", serial, *args])
    focus = run("shell", "dumpsys", "window", "windows")
    matched = re.search(r"mCurrentFocus=.*?\s([\w.]+)/", focus)
    package = matched.group(1) if matched else ""
    if package not in APPS:
        raise ValueError("请先在专用模拟器中打开 B 站或抖音视频页")
    return run, package


def read_feed(options, *, next_item=False):
    run, package = _selected_device(options)
    if next_item:
        dims = re.findall(r"(\d+)x(\d+)", run("shell", "wm", "size"))
        if not dims:
            raise ValueError("无法读取屏幕尺寸")
        w, h = map(int, dims[-1])
        run("shell", "input", "swipe", str(w//2), str(h*3//4), str(w//2), str(h//4), "450")
    xml = run("exec-out", "uiautomator", "dump", "/dev/tty")
    start, end = xml.find("<hierarchy"), xml.rfind("</hierarchy>")
    if start < 0 or end < 0:
        raise ValueError("此页面没有可读的界面文本")
    nodes = ET.fromstring(xml[start:end+12]).iter("node")
    lines = []
    for node in nodes:
        if node.get("package") != package or node.get("password") == "true":
            continue
        for key in ("text", "content-desc"):
            value = (node.get(key) or "").strip()
            if value and value not in lines:
                lines.append(value[:180])
    if not lines:
        raise ValueError("此页面没有可读的应用文字")
    return APPS[package] + " · 当前屏幕文字\n" + "\n".join(lines[:40])


def snapshot(options):
    _selected_device(options)
    data = _adb(options.get("adb"), ["-s", options["serial"], "exec-out", "screencap", "-p"],
                as_bytes=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > 16 * 1024 * 1024:
        raise ValueError("模拟器未返回可显示的截图")
    return data


async def phone_tool(args, ctx):
    from ..tools.spec import ToolResult
    if not ctx.owner_ok():
        return ToolResult.fail("模拟器仅向主人开放")
    cfg = getattr(ctx.chat_manager, "config_manager", None)
    phones = cfg.get("content_intake.phones", {}) if cfg else {}
    options = (phones or {}).get(ctx.persona_name)
    if not options or options.get("persona") != ctx.persona_name:
        return ToolResult.fail("当前角色没有绑定模拟器")
    try:
        result = await asyncio.to_thread(read_feed, options, next_item=args.get("next_item") is True)
    except (OSError, ValueError, subprocess.TimeoutExpired, ET.ParseError) as exc:
        return ToolResult.fail(str(exc))
    return ToolResult.done(result, audit_text="读取模拟器视频页")
