"""云端同步服务

提供 HTTP 接口让桌面端拉取/推送数据。
只监听 127.0.0.1，通过 SSH 隧道安全访问。

接口:
  GET  /health              → {"ok": true}
  GET  /chats.db            → 下载 SQLite 聊天数据库
  POST /chats.db            → 上传兼容的新记录，冲突返回 409
  GET  /memories            → 可同步的记忆文件名列表
  GET  /memories/<name>     → 下载记忆 JSON（<name> 必须是 memories/ 下的直属 *.json）
  POST /memories/<name>     → 上传记忆 JSON（同上）

启动方式:
  python scripts/sync_server.py --port 8765

────────────────────────────────────────────────────────────────────────
2026-10-28 安全修复（改前实测可利用，证据见 docs 里 05-可迁移到普瑞赛斯.md）

  · 路径穿越：`GET /memories/../../config/settings.json` 曾返回 200 并吐回完整
    settings.json —— 其中 `deepseek_api_key` 是 DPAPI blob，而 DPAPI 的 user scope
    保护的是"当前用户下的任意进程"，不是"仅本应用"，所以拿到密文就能解出明文密钥。
    POST 侧同理可写任意文件（`/memories/../../src/services/x.py` → 下次启动执行）。
    现在文件名一律过 _safe_memory()。
  · CORS 全开：`Access-Control-Allow-Origin: *` 让浏览器页面可跨域读响应。
    本地专用服务不需要 CORS，该头已移除。
  · /health 曾回 data_dir 绝对路径，泄露本机用户名 —— 现在只回 ok。
  · HTTPServer 是单线程，一个慢请求卡死全部 —— 换 ThreadingHTTPServer。
"""

import json
import logging
import os
import sqlite3
import sys
import tempfile
from uuid import uuid4
from pathlib import Path
from urllib.parse import unquote
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

log = logging.getLogger("SyncServer")

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from src.services.sync_snapshot import (
    append_snapshot, export_snapshot, install_memory_snapshot, install_new_snapshot, keep_conflict,
)
from src.utils.path_utils import data_root

DATA_DIR = data_root()
MEMORIES_DIR = DATA_DIR / "memories"
CHATS_DB = DATA_DIR / "chats.db"


def _safe_memory(name: str) -> Path | None:
    """把 URL 里的文件名收敛到 MEMORIES_DIR 下的直属 *.json；不合法返回 None。

    三件事缺一不可：
      形态 —— 不收分隔符与前导点，只收 .json。挡掉 "..", "a/b", "\\x", ".env", "x.py"。
      收敛 —— resolve() 解开 .. 与符号链接之后，必须仍落在 MEMORIES_DIR 内。
      比对 —— 用 is_relative_to，不用 startswith（后者被 "subdir-evil" 与 "../.."
               两个经典形态骗过，而且 Windows 上还要处理分隔符差异）。
    """
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    if "\x00" in name:
        return None
    if not name.endswith(".json"):
        return None
    base = MEMORIES_DIR.resolve()
    target = (base / name).resolve()
    if not target.is_relative_to(base):
        return None
    return target


class SyncHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt % args)

    def _ok(self, data=None):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"ok": True} if data is None else data).encode())

    def _err(self, code, msg):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": msg}).encode())

    def _send_file(self, path: Path):
        if not path.exists():
            return self._err(404, f"文件不存在: {path.name}")
        if path == CHATS_DB:
            with tempfile.TemporaryDirectory() as folder:
                snapshot = Path(folder) / "snapshot.db"
                export_snapshot(path, snapshot)
                return self._stream_file(snapshot)
        return self._stream_file(path)

    def _stream_file(self, path):
        with open(path, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
            self.end_headers()
            while chunk := f.read(64 * 1024):
                self.wfile.write(chunk)

    def _recv_file(self, path: Path):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return self._err(400, "空文件")
        # 先写临时文件，成功后再替换
        tmp = path.with_suffix(path.suffix + "." + uuid4().hex + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(self.rfile.read(length))
            if tmp.stat().st_size != length:
                return self._err(400, "文件接收不完整")
            if path == CHATS_DB:
                from contextlib import closing
                with closing(sqlite3.connect(tmp.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                    if (db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or
                            not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone()):
                        return self._err(400, "数据库快照无效")
            else:
                json.loads(tmp.read_text(encoding="utf-8"))
            if path != CHATS_DB:
                if not install_memory_snapshot(path, tmp, DATA_DIR / "backups", self.headers.get("X-Sync-Base")):
                    return self._err(409, "记忆文件有分歧，两份均已保留")
            elif not path.exists():
                install_new_snapshot(tmp, path)
            elif path == CHATS_DB:
                if not append_snapshot(path, tmp, DATA_DIR / "backups"):
                    keep_conflict(tmp, path, DATA_DIR / "backups")
                    return self._err(409, "双方数据有分歧，远端与本地副本均已保留")
            self._ok({"saved": path.name, "size": length})
        except (sqlite3.DatabaseError, ValueError) as exc:
            self._err(400, str(exc))
        except OSError as exc:
            self._err(500, str(exc))
        finally:
            tmp.unlink(missing_ok=True)

    def _route(self) -> str:
        """取路径部分（忽略 query）并按 percent-encoding 解码。

        must 解码：中文文件名（如 `普瑞赛斯_relationship.json`）浏览器/客户端发的是
        percent-encoded，不解码就永远 404 —— 改前这里是裸 self.path，等于中文记忆
        根本同步不了。解码后仍然要过 _safe_memory：%2e%2e%2f 解出来就是 "../"，
        由形态检查（含 `/` 即拒）挡住。
        """
        return unquote(self.path.split("?", 1)[0])

    def do_GET(self):
        route = self._route()
        if route == "/health":
            # 不回 data_dir：绝对路径里带本机用户名
            return self._ok({"ok": True})
        if route == "/chats.db":
            return self._send_file(CHATS_DB)
        if route == "/memories":
            names = sorted(p.name for p in MEMORIES_DIR.glob("*.json")
                           if p.is_file() and not p.is_symlink() and _safe_memory(p.name))
            return self._ok(names)
        if route.startswith("/memories/"):
            target = _safe_memory(route.split("/memories/", 1)[1])
            # 非法名与不存在一律 404：不给攻击者"名字非法/文件不存在"的区分信号
            if target is None:
                return self._err(404, "文件不存在")
            return self._send_file(target)
        # 不回显 self.path：既是反射面，也没必要
        return self._err(404, "未知路径")

    def do_POST(self):
        route = self._route()
        if route == "/chats.db":
            return self._recv_file(CHATS_DB)
        if route.startswith("/memories/"):
            target = _safe_memory(route.split("/memories/", 1)[1])
            if target is None:
                return self._err(404, "文件不存在")
            return self._recv_file(target)
        return self._err(404, "未知路径")

    # CORS preflight：本地专用服务不需要跨域，只回 204，不发 Allow-Origin
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def run_sync_server(port: int = 8765):
    """启动同步 HTTP 服务（阻塞，需要在线程中运行）"""
    # ThreadingHTTPServer：单线程版会被一个慢请求（1.25 MB 的 chats.db）卡死全部
    server = ThreadingHTTPServer(("127.0.0.1", port), SyncHandler)
    server.daemon_threads = True
    log.info(f"Sync server listening on 127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    import argparse
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8765)
    args = p.parse_args()
    run_sync_server(args.port)
