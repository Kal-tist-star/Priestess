"""桌面端数据同步脚本

从云端服务器拉取/推送 chats.db 和 memory 文件。

用法:
  python scripts/sync_client.py pull          # 从服务器下载，覆盖本地
  python scripts/sync_client.py push          # 上传本地数据到服务器
  python scripts/sync_client.py pull --port 8765 --host 127.0.0.1

前置条件:
  SSH 端口转发已建立:
  ssh -N -L 8765:127.0.0.1:8765 user@your-server-ip
"""

import sys
import os
import json
import logging
import argparse
from pathlib import Path

import requests

log = logging.getLogger("SyncClient")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
MEMORIES_DIR = DATA_DIR / "memories"
CHATS_DB = DATA_DIR / "chats.db"

FILES_TO_SYNC = [
    ("chats.db", CHATS_DB),
]
# 加上所有 memory JSON
if MEMORIES_DIR.exists():
    for mf in MEMORIES_DIR.glob("*.json"):
        FILES_TO_SYNC.append((f"memories/{mf.name}", mf))


def _url(host: str, port: int, path: str) -> str:
    return f"http://{host}:{port}/{path.lstrip('/')}"


def pull(host: str, port: int):
    """从服务器下载所有数据文件，覆盖本地"""
    ok = True
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEMORIES_DIR.mkdir(parents=True, exist_ok=True)

    for remote_path, local_path in FILES_TO_SYNC:
        try:
            url = _url(host, port, remote_path)
            resp = requests.get(url, timeout=30)
            if resp.status_code == 200:
                # 备份 → 写入
                tmp = local_path.with_suffix(local_path.suffix + ".tmp")
                with open(tmp, "wb") as f:
                    f.write(resp.content)
                tmp.replace(local_path)
                size_kb = len(resp.content) / 1024
                log.info(f"  ✓ {remote_path} ({size_kb:.1f} KB)")
            elif resp.status_code == 404:
                log.debug(f"  - {remote_path} (服务器不存在)")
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
        log.info("拉取完成")
    return ok


def push(host: str, port: int):
    """上传本地所有数据文件到服务器"""
    ok = True
    for remote_path, local_path in FILES_TO_SYNC:
        if not local_path.exists():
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
