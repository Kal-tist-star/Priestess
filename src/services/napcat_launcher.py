"""Local QQ launcher shared by the desktop and Windows sign-in."""
import json
import os
import secrets
import socket
import subprocess
import tempfile
from pathlib import Path, PureWindowsPath

from ..utils.path_utils import project_root
from ..utils.state_lock import state_lock

_SIDECAR_DIR = Path(r"D:\AI\napcat\shell-dafeiyu")
_SIDECAR_TASK = "PuresisNapCatDafeiyu"
_SIDECAR_BAT = "start-dafeiyu-qq.bat"
QQ_BARE_NOTICE = "检测到普通 QQ，退出该进程后可以重试连接。"
QQ_UNKNOWN_NOTICE = "找到 QQ 进程，但 Windows 未允许检查它是否加载 NapCat。"
_LAUNCHERS = ("launcher-user.bat", "launcher-win10-user.bat", "launcher.bat")
_NODE_LAUNCHER = "napcat.bat"


def _standalone_root(folder: Path) -> Path | None:
    root = folder.parent if folder.name.casefold() == "napcat" and (folder / "napcat.mjs").is_file() else folder
    files = ("node.exe", "index.js", _NODE_LAUNCHER, "napcat/napcat.mjs")
    return root if all((root / name).is_file() for name in files) else None


def is_napcat_directory(folder: Path) -> bool:
    return ((folder / "napcat.mjs").is_file() or (folder / "config" / "webui.json").is_file()
            or _standalone_root(folder) is not None)


def napcat_account_row(config, persona):
    for row in config.get("qq_bridges", []) or []:
        if isinstance(row, dict) and persona == (row.get("persona") or row.get("bridge_id")):
            return row
    base = config.get("qq_bridge", {}) or {}
    return base if base.get("persona") == persona else {}


def resolve_napcat(row, persona_name, *, sidecar_dir):
    """Resolve both the QR source and launcher from the same account settings."""
    script = Path(row["launcher"]) if row.get("launcher") else None
    folder = Path(row["napcat_dir"]) if row.get("napcat_dir") else None
    if folder is None and script is not None:
        folder = script.parent
    if folder is None and persona_name == "大肥鱼" and row.get("launcher_task") in (None, "", _SIDECAR_TASK):
        candidates = [project_root() / "NapCat"]
        if local := os.environ.get("LOCALAPPDATA"):
            candidates.append(Path(local) / "Programs" / "NapCat")
        folder = next((candidate for candidate in candidates if is_napcat_directory(candidate)), None)
        if folder is None and sidecar_dir.is_dir():
            folder = sidecar_dir
    standalone = _standalone_root(folder) if folder is not None else None
    if standalone is not None:
        folder = standalone / "napcat"
        if script is None and not row.get("launcher_task"):
            script = standalone / _NODE_LAUNCHER
    if script is None and folder is not None:
        if folder == sidecar_dir and row.get("launcher_task") in (None, "", _SIDECAR_TASK):
            script = folder / _SIDECAR_BAT
        elif not row.get("launcher_task"):
            script = next((folder / name for name in _LAUNCHERS if (folder / name).is_file()), None)
    return folder, script


def configure_local_onebot(folder, persona, uin, port, token):
    """Add or update Puresis's loopback client in a selected NapCat instance."""
    if not is_napcat_directory(folder):
        raise ValueError("请选择包含 napcat.mjs 或 config/webui.json 的 NapCat 实例目录")
    if not uin.isascii() or not uin.isdecimal() or not 1 <= port <= 65535 or not token:
        raise ValueError("请先填写有效的机器人 QQ 号、端口和 Token")
    root = _standalone_root(folder)
    config_dir = (root / "napcat" if root is not None else folder) / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / f"onebot11_{uin}.json"
    name = f"Puresis · {persona}"
    url = f"ws://127.0.0.1:{port}"
    with state_lock(path):
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            config = {}
        clients = config.setdefault("network", {}).setdefault("websocketClients", [])
        if not isinstance(clients, list) or any(not isinstance(item, dict) for item in clients):
            raise ValueError("NapCat 的 WebSocket 客户端配置格式不受支持")
        connection = next((item for item in clients if item.get("name") == name), None)
        if connection is None:
            # 采用用户已有的同端口回环客户端，以免连接同一座桥两次。
            connection = next((item for item in clients if item.get("url", "").rstrip("/") == url), None)
        if connection is None:
            connection = {"name": name, "reportSelfMessage": False,
                          "reconnectInterval": 3000, "heartInterval": 30000, "debug": False}
            clients.append(connection)
        connection.update(enable=True, url=url, token=token, messagePostFormat="array")
        staged = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                             delete=False) as stream:
                staged = Path(stream.name)
                json.dump(config, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            staged.replace(path)
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)


def scan_qq_process() -> str:
    """Inspect live QQ processes and distinguish unverified ones from plain QQ."""
    try:
        import psutil
    except Exception:  # noqa: BLE001 —— 没装 psutil 就退回只看进程名
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq QQ.exe", "/NH"],
                capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return "unknown" if "qq.exe" in (out.stdout or "").lower() else "none"
        except Exception:  # noqa: BLE001
            return "none"
    found_bare = False
    found_unknown = False
    for proc in psutil.process_iter(["pid", "name"]):
        if (proc.info.get("name") or "").lower() != "qq.exe":
            continue
        try:
            if not proc.is_running():
                continue
            modules = proc.memory_maps()
            if not proc.is_running():
                continue
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            found_unknown = True
            continue
        if any(PureWindowsPath(mm.path or "").name.lower() == "napcatwinboothook.dll" for mm in modules):
            return "hooked"
        found_bare = True
    if found_unknown:
        return "unknown"
    return "bare" if found_bare else "none"

def _standalone_running(executable: Path) -> bool:
    import psutil

    expected = os.path.normcase(str(executable.resolve()))
    return any(os.path.normcase(process.info.get("exe") or "") == expected
               for process in psutil.process_iter(["exe"]))


def _launch_standalone(root: Path, folder: Path) -> None:
    root, folder = root.resolve(), folder.resolve()
    exe = root / "node.exe"
    config = folder / "config" / "webui.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    with state_lock(config):
        if _standalone_running(exe):
            return
        if not config.exists():
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                port = listener.getsockname()[1]
            config.write_text(json.dumps({"host": "127.0.0.1", "port": port,
                                          "token": secrets.token_urlsafe(24), "autoLoginAccount": ""}),
                              encoding="utf-8")
        logs = folder / "logs"
        logs.mkdir(exist_ok=True)
        profile = folder / "qq-data"
        profile.mkdir(exist_ok=True)
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith("NAPCAT_")}
        env.update(NAPCAT_WORKDIR=str(folder), NAPCAT_QQ_DATA_DIR=str(profile))
        with (logs / "puresis-launcher.log").open("wb") as log:
            subprocess.Popen([str(exe), str(root / "index.js")], cwd=root, env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def launch_qq(row, persona_name, *, sidecar_dir, scan, status):
    """Start the account's configured launcher with a hidden window."""
    task = row.get("launcher_task")
    folder, script = resolve_napcat(row, persona_name, sidecar_dir=sidecar_dir)
    if folder is not None and script == folder.parent / _NODE_LAUNCHER and _standalone_root(folder):
        try:
            _launch_standalone(folder.parent, folder)
        except (OSError, subprocess.SubprocessError) as exc:
            status(f"启动 NapCat 独立版失败：{exc}")
            return False
        return True
    # The bundled shortcut pauses interactively. Use the hidden launcher.
    operation = "open"
    if script and script.name.lower() == _SIDECAR_BAT and script.parent == sidecar_dir:
        script = sidecar_dir / "launcher-dafeiyu.bat"
        operation = "runas"
    if not script and not task:
        if folder is not None and not is_napcat_directory(folder):
            status("找不到已选的 NapCat 实例，请重新选择目录")
            return False
        return True  # externally managed instance
    state = scan()
    if state == "hooked":
        return True
    if state == "bare":
        status(QQ_BARE_NOTICE)
        return False
    if state == "unknown":
        status(QQ_UNKNOWN_NOTICE)
        return False
    try:
        if script:
            if not script.is_file():
                raise FileNotFoundError(script)
            os.startfile(str(script), operation, cwd=str(script.parent), show_cmd=0)
        elif task:
            subprocess.run(["schtasks", "/run", "/tn", task], check=True, timeout=8,
                           capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        status(f"启动 QQ 失败：{exc}")
        return False


def launch_at_sign_in(log):
    if os.name != "nt":
        return
    from ..models.config import ConfigManager
    from .qq_bridge import bridge_settings_list
    try:
        cfg = ConfigManager()
        from .bridge_control import BridgeControl
        from .storage_service import StorageService
        disabled = BridgeControl(StorageService()).disabled_personas()
        settings_list = bridge_settings_list(cfg)
    except Exception:
        log.exception("读取 NapCat 自启配置失败")
        return
    for settings in settings_list:
        if not settings.enabled or settings.persona in disabled:
            continue
        try:
            settings.validate()
            row = napcat_account_row(cfg, settings.persona)
            launch_qq(row, settings.persona, sidecar_dir=_SIDECAR_DIR,
                      scan=scan_qq_process, status=log.warning)
        except Exception:
            log.exception("登录时自动启动角色 %s 的 NapCat 失败", settings.persona)
