"""桌面端数据同步脚本

从云端服务器拉取/推送 chats.db 和 memory 文件。

用法:
  python scripts/sync_client.py pull          # 从服务器下载
  python scripts/sync_client.py push          # 上传本地数据到服务器
  python scripts/sync_client.py pull --port 8765 --host 127.0.0.1

前置条件:
  SSH 端口转发已建立:
  ssh -N -L 8765:127.0.0.1:8765 user@your-server-ip

拉取仅自动追加兼容快照中的新记录，冲突文件保存在 data/backups。
"""

import sys
import hashlib
import json
import sqlite3
import time
import logging
import argparse
import tempfile
from uuid import uuid4
from pathlib import Path, PureWindowsPath
from urllib.parse import quote

import requests

log = logging.getLogger("SyncClient")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.utils.path_utils import data_root
from src.services.sync_snapshot import (
    append_snapshot, export_snapshot, install_memory_snapshot, install_new_snapshot, keep_conflict,
)
from src.utils.atomic_json import load_json_or, save_json_atomic
from src.utils.state_lock import state_lock

DATA_DIR = data_root()
MEMORIES_DIR = DATA_DIR / "memories"
CHATS_DB = DATA_DIR / "chats.db"
BACKUP_DIR = DATA_DIR / "backups"

# 覆盖前留档保留几份（按 mtime，超出的删最旧）
KEEP_BACKUPS = 5


def _files_to_sync() -> list[tuple[str, Path]]:
    """远端路径 → 本地路径。每次调用重建，拿到的是当前的 memories 列表。"""
    files: list[tuple[str, Path]] = [("chats.db", CHATS_DB)]
    if MEMORIES_DIR.exists():
        for mf in sorted(MEMORIES_DIR.glob("*.json")):
            files.append((f"memories/{mf.name}", mf))
    return files


def _url(host: str, port: int, path: str) -> str:
    return f"http://{host}:{port}/" + quote(path.lstrip("/"))


def _pull_files(host, port):
    files = dict(_files_to_sync())
    response = requests.get(_url(host, port, "memories"), timeout=30)
    if response.status_code == 404:  # 旧版服务仅支持逐文件读取
        return files
    response.raise_for_status()
    names = response.json()
    if not isinstance(names, list):
        raise ValueError("无效的远端记忆文件清单")
    root = MEMORIES_DIR.resolve()
    for name in names:
        if (not isinstance(name, str) or not name.endswith(".json") or name.startswith(".")
                or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)
                or PureWindowsPath(name).is_reserved()):
            raise ValueError("清单含有不受支持的文件名")
        local = root / name
        if local.resolve().parent != root or local.is_symlink():
            raise ValueError("记忆文件超出本地同步范围")
        files[f"memories/{name}"] = local
    return files


def _verify_blob(remote_path: str, path: Path) -> str | None:
    """校验刚下载的文件。返回错误描述；None 表示通过。

    这里必须**能在替换之前**判断内容是否可用 —— 换完才发现有问题就晚了。
    """
    # 按 remote_path 判类型，不按 path.suffix —— pull 时 path 是下载暂存的
    # `chats.db.incoming`，suffix 是 ".incoming"，两边都进不去，函数会一路
    # fall through 到 return None，等于"校验通过"。这个洞由
    # test_pull_refuses_corrupt_remote 抓出来的。
    if remote_path.endswith(".db"):
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except sqlite3.Error as e:
            return f"不是可读的 SQLite 文件: {e}"
        try:
            row = con.execute("PRAGMA integrity_check").fetchone()
            if not row or row[0] != "ok":
                return f"integrity_check = {row[0] if row else 'None'}"
            tables = {r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            if not tables:
                return "库是空的（没有任何表），拒绝覆盖本地库"
        except sqlite3.Error as e:
            return f"校验查询失败: {e}"
        finally:
            con.close()
        return None

    if remote_path.endswith(".json"):
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return f"不是合法 JSON: {e}"
        return None

    return f"未知类型，拒绝覆盖: {remote_path}"


def _prune_backups(keep: int = KEEP_BACKUPS) -> None:
    """每个原始文件只留最近 keep 份留档。"""
    if not BACKUP_DIR.exists():
        return
    groups: dict[str, list[Path]] = {}
    for f in BACKUP_DIR.glob("*.pre-pull-*"):
        groups.setdefault(f.name.split(".pre-pull-")[0], []).append(f)
    for files in groups.values():
        for old in sorted(files, key=lambda p: p.stat().st_mtime)[:-keep]:
            old.unlink(missing_ok=True)


def _baseline_file(url):
    key = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return DATA_DIR / "sync-state" / (key + ".json")


def pull(host: str, port: int) -> bool:
    """拉取数据库和记忆，独立处理每个文件，保留分叉。"""
    ok = True
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEMORIES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex

    try:
        files = _pull_files(host, port)
    except (OSError, ValueError) as exc:
        log.warning("读取远端文件清单失败 %s", exc)
        return False

    for remote_path, local_path in files.items():
        staging = local_path.with_suffix(local_path.suffix + "." + stamp + ".incoming")
        try:
            url = _url(host, port, remote_path)
            baseline = _baseline_file(url)
            base = load_json_or(baseline, None) if remote_path.endswith(".json") else None
            resp = requests.get(url, timeout=30)
            if resp.status_code == 404:
                log.debug(f"  - {remote_path} (服务器不存在)")
                continue
            if resp.status_code != 200:
                log.warning(f"  ✗ {remote_path} HTTP {resp.status_code}")
                ok = False
                continue

            staging.parent.mkdir(parents=True, exist_ok=True)
            staging.write_bytes(resp.content)

            problem = _verify_blob(remote_path, staging)
            if problem:
                log.error(f"  ✗ {remote_path} 校验失败（{problem}），本地未改动")
                staging.unlink(missing_ok=True)
                ok = False
                continue

            if remote_path.endswith(".json"):
                with state_lock(baseline):
                    if load_json_or(baseline, None) != base:
                        log.info("并发同步已更新基线，忽略旧请求 %s", remote_path)
                        staging.unlink(missing_ok=True)
                        continue
                    elif install_memory_snapshot(local_path, staging, BACKUP_DIR, base, pulling=True):
                        save_json_atomic(baseline, hashlib.sha256(resp.content).hexdigest())
                    else:
                        ok = False
                        continue
            elif not local_path.exists():
                install_new_snapshot(staging, local_path)
            elif remote_path.endswith(".db"):
                if not append_snapshot(local_path, staging, BACKUP_DIR):
                    keep_conflict(staging, local_path, BACKUP_DIR)
                    ok = False
                    continue
            staging.unlink(missing_ok=True)
            log.info(f"  ✓ {remote_path} ({len(resp.content) / 1024:.1f} KB)")

        except requests.ConnectionError:
            staging.unlink(missing_ok=True)
            log.error(f"无法连接服务器 {host}:{port}，请确保 SSH 隧道已建立")
            return False
        except Exception as e:
            staging.unlink(missing_ok=True)
            log.warning(f"  ✗ {remote_path}: {e}")
            ok = False

    _prune_backups()
    if ok:
        log.info("拉取完成")
    return ok


def push(host: str, port: int) -> bool:
    """上传本地所有数据文件到服务器。"""
    ok = True
    for remote_path, local_path in _files_to_sync():
        if not local_path.exists():
            continue
        # 上传前先自检：别把自己都读不动的东西推上去覆盖远端
        problem = _verify_blob(remote_path, local_path)
        if problem:
            log.error(f"  ✗ {remote_path} 本地文件有问题（{problem}），跳过上传")
            ok = False
            continue
        try:
            url = _url(host, port, remote_path)
            with tempfile.TemporaryDirectory() as tmp:
                if remote_path.endswith(".json"):
                    baseline = _baseline_file(url)
                    with state_lock(baseline):
                        blob = local_path.read_bytes()
                        base = load_json_or(baseline, "")
                        resp = requests.post(url, data=blob, headers={"X-Sync-Base": base}, timeout=30)
                        if resp.status_code == 200:
                            save_json_atomic(baseline, hashlib.sha256(blob).hexdigest())
                else:
                    upload = Path(tmp) / "upload.db"
                    export_snapshot(local_path, upload)
                    with open(upload, "rb") as f:
                        resp = requests.post(url, data=f, timeout=30)
            if resp.status_code == 200:
                log.info(f"  ✓ {remote_path}")
            else:
                log.warning(f"  ✗ {remote_path} HTTP {resp.status_code}")
                ok = False
        except requests.ConnectionError:
            log.error(f"无法连接服务器 {host}:{port}，请确保 SSH 隧道已建立")
            return False
        except Exception as e:
            log.warning(f"  ✗ {remote_path}: {e}")
            ok = False

    if ok:
        log.info("推送完成")
    return ok


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
    )

    p = argparse.ArgumentParser(description="普瑞赛斯数据同步")
    p.add_argument("action", choices=["pull", "push"], help="拉取或推送")
    p.add_argument("--host", default="127.0.0.1", help="服务器地址")
    p.add_argument("--port", type=int, default=8765, help="服务器端口")
    args = p.parse_args()

    action = {"pull": "拉取(服务器→本地)", "push": "推送(本地→服务器)"}
    log.info(f"开始{action[args.action]}...")

    if args.action == "pull":
        success = pull(args.host, args.port)
    else:
        success = push(args.host, args.port)

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
