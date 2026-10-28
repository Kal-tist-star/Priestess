"""桌面端数据同步脚本

从云端服务器拉取/推送 chats.db 和 memory 文件。

用法:
  python scripts/sync_client.py pull          # 从服务器下载
  python scripts/sync_client.py push          # 上传本地数据到服务器
  python scripts/sync_client.py pull --port 8765 --host 127.0.0.1

前置条件:
  SSH 端口转发已建立:
  ssh -N -L 8765:127.0.0.1:8765 user@your-server-ip

────────────────────────────────────────────────────────────────────────
2026-10-28 修「pull 会静默吃掉聊天记录」

  改前：`resp = requests.get(...)` 之后直接 `tmp.replace(local_path)` —— 无条件覆盖本地。
  注释里写着"备份 → 写入"，代码里没有备份。A 机聊完 50 条，B 机跑一次 pull 就没了，
  无提示、无回收站。而且 chats.db 是 WAL 库，整字节搬过来的可能是撕裂的事务状态。

  改后：下载 → 校验（db 走 integrity_check 且必须非空、json 必须能解析）→
        留档（db 用 sqlite3 的 backup API，不是 copy2；CLAUDE.md 记着 WAL 下 copy2
        实测丢 5/1149 条）→ 原子换名。任一步失败，本地文件一个字节都不动。

  仍未解决（另案）：多端并发修改的冲突检测。现在是"后写赢"，但至少每次覆盖都可回滚。
"""

import sys
import os
import json
import shutil
import sqlite3
import time
import logging
import argparse
from pathlib import Path

import requests

log = logging.getLogger("SyncClient")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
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
    return f"http://{host}:{port}/{path.lstrip('/')}"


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


def _backup_local(path: Path, stamp: str) -> Path:
    """覆盖前留档到 data/backups/，返回留档路径。

    sqlite 走 Connection.backup()（原子、WAL-safe），其它文件 copy2 即可。
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    bak = BACKUP_DIR / f"{path.name}.pre-pull-{stamp}"
    if path.suffix == ".db":
        src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            dst = sqlite3.connect(bak)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
    else:
        shutil.copy2(path, bak)
    return bak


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


def pull(host: str, port: int) -> bool:
    """从服务器下载数据文件：先校验、再留档、最后原子替换。"""
    ok = True
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEMORIES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    for remote_path, local_path in _files_to_sync():
        staging = local_path.with_suffix(local_path.suffix + ".incoming")
        try:
            resp = requests.get(_url(host, port, remote_path), timeout=30)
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

            if local_path.exists():
                bak = _backup_local(local_path, stamp)
                log.debug(f"  留档 {bak.name}")

            staging.replace(local_path)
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
            with open(local_path, "rb") as f:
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
