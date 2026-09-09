"""云端同步服务 — 内嵌到 wechat_bot.py 进程中

提供 HTTP 接口让桌面端拉取/推送数据。
只监听 127.0.0.1，通过 SSH 隧道安全访问。

接口:
  GET  /health              → {"ok": true, "persona": "银狼"}
  GET  /chats.db            → 下载 SQLite 聊天数据库
  POST /chats.db            → 上传覆盖（body = 文件内容）
  GET  /memories/<name>     → 下载指定人设的记忆 JSON
  POST /memories/<name>     → 上传记忆 JSON

启动方式:
  python scripts/sync_server.py --port 8765
  # 或在 wechat_bot.py 中调用 run_sync_server()
"""

import json
import os
import sys
import shutil
import logging
from pathlib import Path
from http.server import HTTPServer, BaseHTTPRequestHandler

log = logging.getLogger("SyncServer")

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MEMORIES_DIR = DATA_DIR / "memories"
CHATS_DB = DATA_DIR / "chats.db"


class SyncHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        log.debug(fmt % args)

    def _ok(self, data=None):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data or {"ok": True}).encode())

    def _err(self, code, msg):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": msg}).encode())

    def _send_file(self, path: Path):
        if not path.exists():
            return self._err(404, f"文件不存在: {path.name}")
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(path.stat().st_size))
        self.end_headers()
        with open(path, "rb") as f:
            shutil.copyfileobj(f, self.wfile)

    def _recv_file(self, path: Path):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return self._err(400, "空文件")
        # 先写临时文件，成功后再替换
        tmp = path.with_suffix(path.suffix + ".tmp")
        try:
            with open(tmp, "wb") as f:
                f.write(self.rfile.read(length))
            tmp.replace(path)
            self._ok({"saved": path.name, "size": length})
        except Exception as e:
            tmp.unlink(missing_ok=True)
            self._err(500, str(e))

    def do_GET(self):
        if self.path == "/health":
            return self._ok({"ok": True, "data_dir": str(DATA_DIR)})
        elif self.path == "/chats.db":
            return self._send_file(CHATS_DB)
        elif self.path.startswith("/memories/"):
            name = self.path.split("/memories/", 1)[1].strip()
            if not name:
                return self._err(400, "缺少文件名")
            return self._send_file(MEMORIES_DIR / name)
        else:
            return self._err(404, f"未知路径: {self.path}")

    def do_POST(self):
        if self.path == "/chats.db":
            return self._recv_file(CHATS_DB)
        elif self.path.startswith("/memories/"):
            name = self.path.split("/memories/", 1)[1].strip()
            if not name:
                return self._err(400, "缺少文件名")
            MEMORIES_DIR.mkdir(parents=True, exist_ok=True)
            return self._recv_file(MEMORIES_DIR / name)
        else:
            return self._err(404, f"未知路径: {self.path}")

    # CORS preflight
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def run_sync_server(port: int = 8765):
    """启动同步 HTTP 服务（阻塞，需要在线程中运行）"""
    server = HTTPServer(("127.0.0.1", port), SyncHandler)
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
