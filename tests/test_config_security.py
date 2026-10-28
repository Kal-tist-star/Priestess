"""配置与本地同步服务的安全门禁。

2026-10-28 起本文件同时管 `scripts/sync_server.py` 与 `scripts/sync_client.py`：
fast 档名额已满（`scripts/ci.py` 的 FAST 是 112 项，`test_ci_tiers.py` 卡 `<= 112`），
新增的同步门禁并进这里，不另开文件。

覆盖的行为（都是能实测到的，不是"规则写了什么"）：
  · GET /memories/../secret 穿透 —— 真起一份 HTTP 服务，按原始路径发请求
  · 中文文件名的 percent-encoding 必须能取到（改前裸 self.path，中文记忆永远 404）
  · 响应里不许出现 `Access-Control-Allow-Origin: *`
  · /health 不许吐 data_dir 绝对路径（带本机用户名）
  · pull 覆盖前必须留档，且远端给垃圾时本地一个字节都不动
"""

import http.client
import importlib.util
import json
import os
import sqlite3
import sys
import threading
from pathlib import Path
from urllib.parse import quote

import pytest

from src.models import config as config_module

ROOT = Path(__file__).resolve().parent.parent


def _load(mod_name: str, rel: str):
    """按路径加载 scripts/ 下的脚本 —— 它们不在包内，没有 __init__.py。

    `PURESIS_SCRIPT_ROOT` 可以把查找根指到别处的 scripts 副本：变异自检
    （`D:\AI\mutate_check.py`）靠它把脚本改坏再跑，不用动工作区里的真文件。
    """
    base = Path(os.environ.get("PURESIS_SCRIPT_ROOT") or ROOT)
    spec = importlib.util.spec_from_file_location(mod_name, base / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def sync_server():
    return _load("sync_server_under_test", "scripts/sync_server.py")


@pytest.fixture(scope="module")
def sync_client():
    return _load("sync_client_under_test", "scripts/sync_client.py")


@pytest.fixture
def live_server(sync_server, tmp_path, monkeypatch):
    """真起一份服务，绑随机端口。返回 (data_dir, memories_dir, port)。"""
    mem = tmp_path / "memories"
    mem.mkdir()
    monkeypatch.setattr(sync_server, "MEMORIES_DIR", mem, raising=False)
    monkeypatch.setattr(sync_server, "DATA_DIR", tmp_path, raising=False)
    monkeypatch.setattr(sync_server, "CHATS_DB", tmp_path / "chats.db", raising=False)

    httpd = sync_server.ThreadingHTTPServer(("127.0.0.1", 0), sync_server.SyncHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(
        # poll_interval 默认 0.5s，shutdown() 要等它醒来；这文件有 7 个用例起服务，
        # 不改就是 3.5s 纯等待。
        target=lambda: httpd.serve_forever(poll_interval=0.05), daemon=True)
    thread.start()
    try:
        yield tmp_path, mem, port
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _raw_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    """按原始路径发请求。http.client 的 putrequest 不做 ../ 规范化 —— 浏览器会。

    这一点很关键：curl 默认也会规范化，所以复现这个洞必须加 --path-as-is；
    而任何非浏览器的客户端（恶意程序）想发什么就发什么。
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("GET", path)
        conn.endheaders()
        resp = conn.getresponse()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, headers, resp.read()
    finally:
        conn.close()


# ── DPAPI / 环境变量（改前就有） ────────────────────────────────────────────

@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI 仅支持 Windows")
def test_dpapi_roundtrip():
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    enc = m._encrypt("sk-test-secret")
    assert enc and enc != "sk-test-secret"
    assert m._decrypt(enc) == "sk-test-secret"


def test_encrypt_empty_passthrough():
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    assert m._encrypt("") == ""
    assert m._decrypt("") == ""


def test_env_var_priority(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-from-env")
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    m.config = config_module.AppConfig(deepseek_api_key="sk-from-config")
    assert m.get_api_key("deepseek") == "sk-from-env"


# ── sync_server：路径穿越 ──────────────────────────────────────────────────

def test_sync_server_rejects_path_traversal(live_server):
    """改前实测：GET /memories/../../config/settings.json 返回 200 + DPAPI 密钥 blob。"""
    root, _mem, port = live_server
    (root / "secret.txt").write_text("TOPSECRET-DPAPI-BLOB", encoding="utf-8")
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "settings.json").write_text(
        '{"api": {"deepseek_api_key": "AQAAANCMnd8BFdERjHoAwE"}}', encoding="utf-8")

    for path in (
        "/memories/../secret.txt",
        "/memories/../../config/settings.json",
        "/memories/..%2fsecret.txt",          # 编码后的分隔符，解码后含 `/` 即拒
        "/memories/%2e%2e%2fsecret.txt",
        "/memories/....//secret.txt",
        "/memories/",                          # 空名
        "/memories/.env",                      # 前导点
    ):
        status, _headers, body = _raw_get(port, path)
        assert status == 404, f"{path} 没被拦住: {status} {body[:120]!r}"
        assert b"TOPSECRET" not in body, f"{path} 泄了文件内容"
        assert b"AQAAANCMnd8" not in body, f"{path} 泄了 DPAPI blob"


def test_sync_server_serves_legal_memory(live_server):
    """合法请求必须还能用 —— 否则"全拒"也能让上面那条门禁变绿。"""
    _root, mem, port = live_server
    (mem / "普瑞赛斯_relationship.json").write_text(
        '{"intimacy": 100}', encoding="utf-8")

    status, headers, body = _raw_get(
        port, "/memories/" + quote("普瑞赛斯_relationship.json"))
    assert status == 200, f"中文文件名取不到（percent-encoding 没解码？）: {status}"
    assert b"intimacy" in body
    assert headers.get("content-type") == "application/octet-stream"


def test_sync_server_rejects_non_json_memory(live_server):
    """记忆同步只收 *.json：不然写文件侧能落任意扩展名。"""
    _root, mem, port = live_server
    (mem / "evil.py").write_text("import os", encoding="utf-8")
    status, _headers, _body = _raw_get(port, "/memories/evil.py")
    assert status == 404


def test_sync_server_rejects_symlink_escape(live_server):
    """形态层挡不住链接：`evil.json` 不含分隔符、以 .json 结尾，完全合法。

    逃逸只能靠 resolve() 之后跟 MEMORIES_DIR 比对来发现 —— 这条钉的就是那一步。
    Windows 建符号链接要 SeCreateSymbolicLinkPrivilege（非管理员 winerr 1314），
    拿不到就 skip：宁可不测，也不写一条永远绿的空壳。
    """
    root, mem, port = live_server
    outside = root / "outside.json"
    outside.write_text('{"leak": "DPAPI-blob"}', encoding="utf-8")
    link = mem / "evil.json"
    try:
        os.symlink(outside, link)
    except OSError as e:
        pytest.skip(f"建符号链接需要特权（winerr={getattr(e, 'winerror', None)}）")

    status, _headers, body = _raw_get(port, "/memories/evil.json")
    assert status == 404, "符号链接把 memories 外的文件放出来了"
    assert b"DPAPI-blob" not in body


# ── sync_server：信息泄露与 CORS ───────────────────────────────────────────

def test_sync_server_health_hides_data_dir(live_server):
    _root, _mem, port = live_server
    status, _headers, body = _raw_get(port, "/health")
    assert status == 200
    assert json.loads(body)["ok"] is True
    assert b"data_dir" not in body, "又把本机绝对路径吐出来了（带用户名）"


def test_sync_server_no_wildcard_cors(live_server):
    """改前 _ok() 与 do_OPTIONS() 都发 Access-Control-Allow-Origin: *！"""
    _root, _mem, port = live_server
    status, headers, _body = _raw_get(port, "/health")
    assert status == 200
    assert "access-control-allow-origin" not in headers, (
        f"CORS 又全开了: {headers.get('access-control-allow-origin')}")


def test_sync_server_unknown_path_does_not_echo_input(live_server):
    """404 回显 self.path 是反射面。"""
    _root, _mem, port = live_server
    status, _headers, body = _raw_get(port, "/nope-<script>alert(1)</script>")
    assert status == 404
    assert b"<script>" not in body


# ── sync_client：校验与留档 ────────────────────────────────────────────────

def _make_db(path: Path, value: str) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE messages(x)")
        con.execute("INSERT INTO messages VALUES(?)", (value,))
        con.commit()
    finally:
        con.close()


def _read_one(path: Path) -> str:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return con.execute("SELECT x FROM messages").fetchone()[0]
    finally:
        con.close()


def test_verify_blob_accepts_good_db(sync_client, tmp_path):
    db = tmp_path / "good.db"
    _make_db(db, "hi")
    assert sync_client._verify_blob("chats.db", db) is None


def test_verify_blob_rejects_garbage(sync_client, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"not a database" * 64)
    assert sync_client._verify_blob("chats.db", bad) is not None


def test_verify_blob_rejects_empty_db(sync_client, tmp_path):
    """空库能过 integrity_check，覆盖上去等于清空聊天记录。"""
    empty = tmp_path / "empty.db"
    con = sqlite3.connect(empty)
    con.close()
    problem = sync_client._verify_blob("chats.db", empty)
    assert problem is not None and "空" in problem


def test_verify_blob_checks_json(sync_client, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    assert sync_client._verify_blob("memories/bad.json", bad) is not None
    good = tmp_path / "good.json"
    good.write_text('{"intimacy": 100}', encoding="utf-8")
    assert sync_client._verify_blob("memories/good.json", good) is None


def test_verify_blob_rejects_unknown_type(sync_client, tmp_path):
    """类型按 remote_path 判。pull 暂存名是 `x.db.incoming`，按后缀判会 fall
    through 到"通过" —— 这条钉住那个回归。"""
    f = tmp_path / "x.incoming"
    f.write_bytes(b"anything")
    assert sync_client._verify_blob("chats.db", f) is not None
    assert sync_client._verify_blob("weird.bin", f) is not None


class _Resp:
    def __init__(self, status_code: int, content: bytes = b""):
        self.status_code = status_code
        self.content = content


def _wire_pull(sync_client, monkeypatch, tmp_path, payload: bytes):
    """把 sync_client 的路径全指向 tmp_path，并把远端固定成 payload。"""
    data = tmp_path / "data"
    mem = data / "memories"
    mem.mkdir(parents=True)
    local_db = data / "chats.db"
    monkeypatch.setattr(sync_client, "DATA_DIR", data)
    monkeypatch.setattr(sync_client, "MEMORIES_DIR", mem)
    monkeypatch.setattr(sync_client, "CHATS_DB", local_db)
    monkeypatch.setattr(sync_client, "BACKUP_DIR", data / "backups")
    monkeypatch.setattr(sync_client.requests, "get",
                        lambda url, timeout=30: _Resp(200, payload))
    return data, mem, local_db


def test_pull_keeps_pre_pull_backup(sync_client, monkeypatch, tmp_path):
    """改前 :59 是无条件 tmp.replace()，注释说"备份 → 写入"但代码里没备份。"""
    fresh = tmp_path / "fresh.db"
    _make_db(fresh, "new")
    payload = fresh.read_bytes()

    data, _mem, local_db = _wire_pull(sync_client, monkeypatch, tmp_path, payload)
    _make_db(local_db, "old")

    assert sync_client.pull("127.0.0.1", 8765) is True

    backups = list((data / "backups").glob("chats.db.pre-pull-*"))
    assert backups, "覆盖前没有留档 —— 覆盖就是不可逆的"
    assert _read_one(backups[0]) == "old", "留档里不是覆盖前的内容"
    assert _read_one(local_db) == "new", "新数据没上去"


def test_pull_refuses_corrupt_remote(sync_client, monkeypatch, tmp_path):
    """远端给垃圾时必须原地不动，且不留垃圾留档。"""
    data, _mem, local_db = _wire_pull(
        sync_client, monkeypatch, tmp_path, b"not a database" * 128)
    _make_db(local_db, "old")

    assert sync_client.pull("127.0.0.1", 8765) is False

    assert _read_one(local_db) == "old", "本地库被写坏了"
    assert not list((data / "backups").glob("chats.db.pre-pull-*")), "不该有留档"
    assert not (data / "chats.db.incoming").exists(), "临时文件没清"


def test_pull_skips_remote_404(sync_client, monkeypatch, tmp_path):
    """服务器上不存在的文件要跳过，不能当成失败。"""
    data = tmp_path / "data"
    mem = data / "memories"
    mem.mkdir(parents=True)
    local_db = data / "chats.db"
    _make_db(local_db, "old")
    monkeypatch.setattr(sync_client, "DATA_DIR", data)
    monkeypatch.setattr(sync_client, "MEMORIES_DIR", mem)
    monkeypatch.setattr(sync_client, "CHATS_DB", local_db)
    monkeypatch.setattr(sync_client, "BACKUP_DIR", data / "backups")
    monkeypatch.setattr(sync_client.requests, "get",
                        lambda url, timeout=30: _Resp(404))

    assert sync_client.pull("127.0.0.1", 8765) is True
    assert _read_one(local_db) == "old"
