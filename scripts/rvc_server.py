"""RVC 常驻服务 —— 模型只加载一次，HTTP API 处理音色转换请求"""

import sys
import os
import io
import time
import uuid
import numpy as np

# 项目路径
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import argparse
import soundfile as sf
import scipy.signal as sp_sig

_RVC_INITED = False

def init_rvc():
    global _RVC_INITED
    if _RVC_INITED:
        return
    from src.services.rvc_service import load_model
    load_model()
    _RVC_INITED = True


def convert_bytes(audio_bytes: bytes, f0_shift: int = 0) -> bytes:
    """转换音频字节流，返回 WAV 字节"""
    from src.services.rvc_service import convert as _convert

    # 从 WAV 字节解码
    audio, sr = sf.read(io.BytesIO(audio_bytes))
    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    out, out_sr = _convert(audio.astype(np.float32), sr, f0_shift)

    # 编码为 WAV 字节
    buf = io.BytesIO()
    sf.write(buf, out, out_sr, format="WAV")
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-p", "--port", type=int, default=9870)
    parser.add_argument("-d", "--device", type=str, default="cuda")
    args = parser.parse_args()

    print(f"[RVC Server] Starting on port {args.port}...")
    init_rvc()
    print(f"[RVC Server] Ready.")

    # 简单 HTTP 服务
    from http.server import HTTPServer, BaseHTTPRequestHandler
    from urllib.parse import urlparse, parse_qs

    class RVCHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._respond(200, b"OK")
            else:
                self._respond(404, b"Not Found")

        def do_POST(self):
            parsed = urlparse(self.path)
            if parsed.path == "/convert":
                try:
                    content_len = int(self.headers.get("Content-Length", 0))
                    audio_in = self.rfile.read(content_len)
                    f0 = int(parse_qs(parsed.query).get("f0", ["0"])[0])

                    t0 = time.time()
                    audio_out = convert_bytes(audio_in, f0)
                    elapsed = time.time() - t0

                    self.send_response(200)
                    self.send_header("Content-Type", "audio/wav")
                    self.send_header("X-Process-Time", f"{elapsed:.2f}")
                    self.send_header("Content-Length", str(len(audio_out)))
                    self.end_headers()
                    self.wfile.write(audio_out)
                except Exception as e:
                    self._respond(500, str(e).encode())
            else:
                self._respond(404, b"Not Found")

        def _respond(self, code, body):
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass  # silence access logs

    server = HTTPServer(("127.0.0.1", args.port), RVCHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()


if __name__ == "__main__":
    main()
