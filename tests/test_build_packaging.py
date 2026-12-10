# -*- coding: utf-8 -*-
"""打包自动化门禁（2026-10-24）：这一批缺陷只在"构建出来的包"里出现，开发树跑
`pytest` 永远照不到 —— 而后果是**用户私聊与 API 密钥随发布包外流**。

实测的事故（不是推测）：
  · `dist/Puresis/_internal/data/chats.db` 835584 B，里含 **926 条 messages /
    164 条 memories** 的真实对话；
  · `dist/Puresis/_internal/config/settings.json` 里 `api.deepseek_api_key`
    是非空密文；
  · 主动作祟的是老 `build.bat:39-46` 的 `copy /Y "data\\chats.db" "dist\\..."`。

所以这里钉四件事：
  1. spec 默认**不**打用户数据（要打必须显式 `PURESIS_USER_DATA=1`）；
  2. 脱敏函数真的清空凭证、但保留界面偏好（别把配置清成空壳）；
  3. 备份走 `sqlite3.backup()` 而不是 `copy2`（WAL 会丢尾部数据）；
  4. 构建后的自检能把"包里带了真实消息/密钥"判成问题 —— 判据本身也要被测，
     否则它就是一段不会红的装饰代码。
"""

import json
import sqlite3
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "Puresis.spec"
BUILD_PY = ROOT / "scripts" / "build.py"
BUILD_BAT = ROOT / "build.bat"

# scripts/ 不是包，直接按路径 import
sys.path.insert(0, str(ROOT / "scripts"))
import build  # noqa: E402


# ── 1. spec：默认不带用户数据 ─────────────────────────────────────────

def test_spec_defaults_to_no_user_data():
    """spec 的 datas 列表里不许再硬编码用户的 chats.db / settings.json

    只扫 `datas=[` 到 `_user_data_datas()` 之间那一块 —— 开头 `_cfg_src = _join(...)`
    那几行是**显式开关/staging 分支**里的取值逻辑（合法），不是 datas 条目。
    """
    src = SPEC.read_text(encoding="utf-8")
    start = src.index("datas=[")
    end = src.index("_user_data_datas()", start)
    block = src[start:end]
    offenders = [ln for ln in block.splitlines()
                 if ("chats.db" in ln or "settings.json" in ln)
                 and not ln.strip().startswith("#")]
    assert offenders == [], (
        "Puresis.spec 的 datas 里仍硬编码用户数据，发布包会带私聊：\n"
        + "\n".join(offenders)
    )


def test_spec_reads_explicit_opt_in_and_staging():
    """两个环境变量必须都被 spec 读到 —— 少一个就退化成"什么都不打"或"什么都打" """
    src = SPEC.read_text(encoding="utf-8")
    assert 'PURESIS_USER_DATA' in src, "spec 没有显式开关，自用包就打不了"
    assert 'PURESIS_STAGING' in src, "spec 没有 staging 入口，干净包就带不上脱敏配置"
    assert "_user_data_datas" in src, "datas 必须经 _user_data_datas() 决定，别再逐条硬写"


# ── 2. 脱敏 ───────────────────────────────────────────────────────────

def test_scrub_secrets_clears_credentials_but_keeps_preferences():
    """凭证清空、偏好保留 —— 两者都要，只做一半都是错

    只清空 -> 新装用户打开就是白板，连字号都被重置；
    只保留 -> 密钥跟着发出去。
    """
    cfg = {
        "api": {
            "provider": "deepseek",
            "deepseek_api_key": "sk-AAAA",
            "openai_api_key": "",
            "base_url": "https://api.deepseek.com",
        },
        "qq_bridge": {"token": "puresis-8sSm", "enabled": True},
        "ui": {"theme": "dark", "font_size": 14},
        "advanced": {"proxy_password": "hunter2"},
    }
    out = build._scrub_secrets(cfg)

    assert out["api"]["deepseek_api_key"] == ""
    assert out["qq_bridge"]["token"] == ""
    assert out["advanced"]["proxy_password"] == ""
    # 非凭证字段一个都不许被动
    assert out["api"]["provider"] == "deepseek"
    assert out["api"]["base_url"] == "https://api.deepseek.com"
    assert out["qq_bridge"]["enabled"] is True
    assert out["ui"] == {"theme": "dark", "font_size": 14}
    # 不许原地改调用方传进来的对象
    assert cfg["api"]["deepseek_api_key"] == "sk-AAAA"


def test_leaked_secrets_reports_nested_paths():
    """自检要能说出**具体哪个字段**漏了，否则报"有密钥"没法修"""
    cfg = {"api": {"deepseek_api_key": "sk-x", "openai_api_key": ""},
           "qq_bridge": {"token": "t0k"}}
    leaked = build._leaked_secrets(cfg)
    assert "api.deepseek_api_key" in leaked
    assert "qq_bridge.token" in leaked
    assert not any("openai" in p for p in leaked), "空值不算泄露"


# ── 3. staging ────────────────────────────────────────────────────────

def test_make_staging_builds_empty_db_and_scrubbed_settings(tmp_path, monkeypatch):
    """干净包的数据源：0 条消息 + 无凭证 + 无本机会话 id"""
    monkeypatch.setattr(build, "STAGING", tmp_path / "_staging")
    out = build.make_staging({})

    assert out["db"].exists(), "空库没生成"
    assert build._count_messages(out["db"]) == 0, "空库里有消息 —— 等于把私聊打进包"

    data = json.loads(out["settings"].read_text(encoding="utf-8"))
    assert build._leaked_secrets(data) == [], f"脱敏后仍有凭证：{build._leaked_secrets(data)}"
    assert "last_session_id" not in (data.get("state") or {}), (
        "state.last_session_id 会泄露本机上次用的会话"
    )
    # 身份字段也必须干净（2026-10-24 实测漏网：干净包里带着真实 QQ 号）
    assert build._leaked_identity(data) == [], (
        f"脱敏后仍带本机身份/开关：{build._leaked_identity(data)}"
    )
    # 偏好还在（新装用户不至于拿到白板）
    assert data.get("ui"), "settings 的 ui 段被清空了 —— 脱敏只该动凭证字段"
    assert data["chat"]["game_mode_enabled"] is False
    assert data["chat"]["default_persona"] == "大肥鱼"
    assert data["voice"]["gpt_sovits_enabled"] is True
    assert out["personas"].read_text(encoding="utf-8").strip() == "{}"


# ── 3b. 身份泄露：QQ 号与 qq_bridge 开关 ─────────────────────────────
#
# 由来（2026-10-24）：第一版 `_scrub_secrets` 只认 key/token/secret，
# 于是干净包的 settings.json 里 `qq_bridge.owner_uin` 还是主人的真实号码、
# `self_uin` 也在，而且 `enabled: true`。自检 `_leaked_secrets` 同样只扫
# 凭证 ⇒ **打包与自检一起瞎**，全绿通过了。

def test_clean_package_has_no_real_qq_number(tmp_path, monkeypatch):
    """干净包里不许出现真实 QQ 号 —— 那是"这台机器上的那个人"

    变异：把 `data = _scrub_identity(data)` 那行删掉 ⇒ 本条红。
    """
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "STAGING", tmp_path / "build" / "_staging")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text(json.dumps({
        "api": {"deepseek_api_key": "sk-real"},
        "qq_bridge": {"enabled": True, "self_uin": "3901285918",
                      "owner_uin": "172379699", "token": "t0k"},
        "ui": {"theme": "dark"},
    }, ensure_ascii=False), encoding="utf-8")

    staged = build.make_staging({})
    data = json.loads(Path(staged["settings"]).read_text(encoding="utf-8"))

    assert data["qq_bridge"]["self_uin"] == "", "干净包里带着她的 QQ 号"
    assert data["qq_bridge"]["owner_uin"] == "", "干净包里带着主人的 QQ 号"
    assert data["qq_bridge"]["token"] == ""
    assert data["api"]["deepseek_api_key"] == ""
    # 偏好原样保留
    assert data["ui"]["theme"] == "dark"


def test_clean_package_disables_qq_bridge(tmp_path, monkeypatch):
    """`qq_bridge.enabled` 在干净包里必须关掉

    不是洁癖：对方机器上开着桥却没有 token/owner_uin，
    `src/services/qq_bridge.py:114-122` 的 `validate()` 会抛 ValueError，
    被 `src/gui/background_wiring.py:32` 吞掉 —— "QQ 就是不工作，日志也看不出"。
    """
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "STAGING", tmp_path / "build" / "_staging")
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.json").write_text(json.dumps({
        "qq_bridge": {"enabled": True, "owner_uin": "172379699"},
    }), encoding="utf-8")

    staged = build.make_staging({})
    data = json.loads(Path(staged["settings"]).read_text(encoding="utf-8"))
    assert data["qq_bridge"]["enabled"] is False


def test_verify_catches_leaked_qq_number(tmp_path, monkeypatch):
    """构建后自检必须能抓到"包里带着真实 QQ 号"。

    自检自己也要被测 —— 否则它只是一段不会红的装饰代码，还会给人
    "我已经检查过了"的错觉。变异：`_leaked_identity` 恒返回 [] ⇒ 本条红。
    """
    dist = tmp_path / "dist" / "Puresis"
    internal = dist / "_internal"
    (internal / "data").mkdir(parents=True)
    (internal / "config").mkdir(parents=True)
    (dist / "Puresis.exe").write_bytes(b"MZ")
    (internal / "config" / "settings.json").write_text(json.dumps({
        "qq_bridge": {"enabled": True, "owner_uin": "172379699"},
    }), encoding="utf-8")

    problems = build.verify(False, dist=dist)

    assert problems, "自检没抓到包里的真实 QQ 号"
    joined = "\n".join(problems)
    assert "owner_uin" in joined
    assert "qq_bridge.enabled" in joined


def test_make_staging_leaves_no_wal_side_files(tmp_path, monkeypatch):
    """staging 里的库必须是单文件

    起过的 `StorageService` 会把连接挂在 `threading.local()` 上、没有 close()，
    WAL 文件在进程内一直被锁着 —— 于是"先建库再删 -wal"这条路
    Windows 上直接 `PermissionError: [WinError 32]`（实测炸过一次）。
    现在的做法是先在临时目录建、再用备份 API 搬过来。这条钉住"搬完没有残留"。
    """
    monkeypatch.setattr(build, "STAGING", tmp_path / "_staging")
    build.make_staging({})
    names = sorted(p.name for p in (tmp_path / "_staging").iterdir())
    assert names == ["chats.db", "personas.json", "settings.json"], names


# ── 4. 备份：必须用 sqlite 在线备份 ───────────────────────────────────

def test_backup_db_uses_online_backup_api():
    """静态：`backup_db` 里不许出现 copy2 —— WAL 下它必然丢尾部数据

    实测（`D:\\AI\\tmp\\wal_backup_test.py`）：在线库 1149 条，copy2 出来 1144 条。
    这条只查函数体，因为动态那条测不出"实现方式"（两者都能拷出文件）。
    """
    src = BUILD_PY.read_text(encoding="utf-8")
    body = src[src.index("def backup_db("):]
    body = body[:body.index("\ndef ")]
    assert ".backup(" in body, "backup_db 没用 sqlite3 的在线备份 API"
    assert "shutil.copy2" not in body, (
        "backup_db 里出现了 copy2 —— WAL 模式下会丢尾部数据，改用 Connection.backup()"
    )


def test_backup_db_copies_wal_data(tmp_path):
    """动态：连接还开着（WAL 里有未合并数据）时，备份必须拿到全部行

    这是 copy2 会输的那一场：它只拷主库，`-wal` 里的新行全丢。
    """
    src_db = tmp_path / "live.db"
    conn = sqlite3.connect(str(src_db))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany("INSERT INTO messages (body) VALUES (?)",
                     [("hi",), ("there",), ("x",)] * 5)
    conn.commit()
    # 故意不 close：数据还在 -wal 里
    try:
        n = build.backup_db(src_db, tmp_path / "backup.db")
    finally:
        conn.close()
    assert n == 15, f"备份只拿到 {n} 条，应为 15（copy2 会丢这里的行）"
    assert build._count_messages(tmp_path / "backup.db") == 15


def test_count_messages_returns_minus_one_for_missing_db(tmp_path):
    """拿不到就算 -1，让自检把"没库"和"空库"分开 —— 别把 -1 当成 0 说"干净" """
    assert build._count_messages(tmp_path / "nope.db") == -1


# ── 5. 构建后自检本身要能红 ──────────────────────────────────────────

def _fake_package(tmp_path, messages=0, secret=False):
    """在 tmp 里摊一个最小 dist/Puresis。"""
    dist = tmp_path / "dist" / "Puresis"
    internal = dist / "_internal"
    (internal / "data").mkdir(parents=True)
    (internal / "config").mkdir(parents=True)
    (dist / "Puresis.exe").write_bytes(b"MZ")

    db = internal / "data" / "chats.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT)")
    conn.executemany("INSERT INTO messages (body) VALUES (?)",
                     [("真实私聊",)] * messages)
    conn.commit()
    conn.close()

    cfg = {"api": {"deepseek_api_key": "sk-LEAK" if secret else ""},
           "ui": {"theme": "dark"}}
    (internal / "config" / "settings.json").write_text(
        json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return dist


def test_verify_flags_real_messages_in_default_build(tmp_path):
    """默认构建里只要有 1 条真实消息，自检就必须报问题（退出码 2 的来源）"""
    dist = _fake_package(tmp_path, messages=3)
    problems = build.verify(False, dist=dist)
    assert problems, "包里带着 3 条真实消息，自检却放行了"
    assert any("真实消息" in p for p in problems), problems


def test_verify_allows_messages_when_user_data_explicitly_requested(tmp_path):
    """`--with-user-data` 是**显式**自用，此时带消息是预期行为，不该报错"""
    dist = _fake_package(tmp_path, messages=3)
    assert build.verify(True, dist=dist) == []


def test_verify_flags_unscrubbed_secret(tmp_path):
    """脱敏漏了某个字段 -> 自检要指名道姓"""
    dist = _fake_package(tmp_path, messages=0, secret=True)
    problems = build.verify(False, dist=dist)
    assert any("api.deepseek_api_key" in p for p in problems), problems


def test_verify_passes_for_clean_package(tmp_path):
    """干净包（空库 + 凭证清空）必须一路绿 —— 否则自检会变成天天被无视的红灯"""
    dist = _fake_package(tmp_path, messages=0)
    assert build.verify(False, dist=dist) == []


# ── 6. 入口：build.bat 别再自己拷数据 ────────────────────────────────

def test_build_bat_delegates_to_build_py():
    """build.bat 只做入口，真正的逻辑在 scripts/build.py

    直接测"它还会不会拷 chats.db"—— 那行就是当年泄露私聊的元凶。
    """
    src = BUILD_BAT.read_text(encoding="utf-8", errors="replace")
    assert "scripts\\build.py" in src, "build.bat 没有转调 scripts/build.py"
    assert 'dist\\Puresis\\data\\chats.db"' not in src.replace("/", "\\"), (
        "build.bat 仍在往发布目录拷 chats.db"
    )
    assert 'copy /Y "data\\chats.db"' not in src, (
        "build.bat 仍在用 copy /Y 备份在线库（WAL 丢数据）"
    )


def test_importing_build_does_not_run_a_build():
    """`import build` 必须只定义函数 —— 门禁自己也 import 它"""
    assert isinstance(build, types.ModuleType)
    assert callable(build.main)
    assert callable(build.make_staging)
    assert callable(build.verify)


def test_dry_run_changes_nothing(tmp_path, monkeypatch):
    """--dry-run 只打印计划：不许建 staging、不许动 dist、退出码 0"""
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "DIST", tmp_path / "dist" / "Puresis")
    monkeypatch.setattr(build, "INTERNAL", tmp_path / "dist" / "Puresis" / "_internal")
    monkeypatch.setattr(build, "STAGING", tmp_path / "build" / "_staging")
    monkeypatch.setattr(build, "BACKUPS", tmp_path / "data" / "backups")

    rc = build.main(["--dry-run"])

    assert rc == 0
    assert not (tmp_path / "build").exists(), "dry-run 建了 build/"
    assert not (tmp_path / "dist").exists(), "dry-run 建了 dist/"
    assert not (tmp_path / "data").exists(), "dry-run 建了 data/"


# ══ 数据库句柄必须真的关掉 ═══════════════════════════════════════════
#
# 由来（2026-10-24，第一次真跑 --clean 构建时 0.6 秒就退出）：
# `with sqlite3.connect(...) as conn:` **不关连接** —— 它只是事务的上下文
# 管理器，退出时 commit/rollback，Connection 照样活着、文件句柄没放。
# 于是 `--clean` 删掉 build/ 之后又要重建 staging，而 staging 的 chats.db
# 还握在当前进程手里 ⇒
#   `PermissionError: [WinError 32] 另一个程序正在使用此文件: '...\build\_staging\chats.db'`
#
# 走"不 --clean、文件已存在"的老路径反而不炸（不 unlink），所以这个 bug
# 只在第一次干净构建时露头 —— 正是那种"平时都对，第一次用就死"的坑。


def test_make_staging_can_run_twice(tmp_path, monkeypatch):
    """连做两次 staging（= --clean 之后的重建）不许 WinError 32。

    变异：把 `_connect()` 换回 `sqlite3.connect()`（with 但不 close）⇒
    本条红，报 `PermissionError: [WinError 32] 另一个程序正在使用此文件`。
    """
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "STAGING", tmp_path / "build" / "_staging")
    (tmp_path / "config").mkdir()

    build.make_staging({})
    build.make_staging({})          # 旧实现会在这里炸

    assert (tmp_path / "build" / "_staging" / "chats.db").exists()


def test_staging_db_handle_is_released(tmp_path, monkeypatch):
    """staging 的库建完就没人占着 —— 能删掉就说明句柄放了。

    变异：`_connect()` 换成裸 `sqlite3.connect()` 且不 close ⇒ 本条红。
    """
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "STAGING", tmp_path / "build" / "_staging")
    (tmp_path / "config").mkdir()

    staged = build.make_staging({})
    assert Path(staged["db"]).exists()
    Path(staged["db"]).unlink()     # Windows 上被占用就是 PermissionError
    assert not Path(staged["db"]).exists()


def test_backup_db_releases_its_handles(tmp_path):
    """备份完源库和目标库都要能立刻删掉。"""
    src = tmp_path / "chats.db"
    src_conn = sqlite3.connect(str(src))
    src_conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY)")
    src_conn.execute("INSERT INTO messages DEFAULT VALUES")
    src_conn.commit()
    src_conn.close()

    dst = tmp_path / "backup.db"
    assert build.backup_db(src, dst) == 1
    dst.unlink()                    # 被占用就 PermissionError
    src.unlink()
    assert not dst.exists()


# ── 7. hiddenimports 覆盖 core 常驻链（2026-10-28）────────────────────
#
# 由来（2026-10-28）：`Puresis.exe --core` 从 main.py 顶部函数内
# `import puresis_core` 转入；提醒链从 src/core/chat_parts/post_reply_fanout.py
# 的函数内 `from ...services import reminders` 进来。两处都是 inline import，
# modulegraph 现在跟得到 —— 所以真实风险不是"一定扫不到"，而是**没有回归
# 保护**：哪天有人把 import 挪进 importlib.import_module / 字符串表，包会
# 在无人察觉的情况下丢掉整条功能链（不报错，只是提醒不响）。dist/ 下
# `_stale_1024_no_corehost` 就是这条缺口上一次咬人的现场。

CORE_CHAIN_MODULES = (
    "puresis_core",
    "src.services.core_host",
    "src.services.reminders",
    "src.services.future_tasks",
    "src.services.permissions",
    "src.services.skills",
    "src.services.proactive_peers",
    "src.services.qzone_requests",
    "src.tools.builtin_reminder",
    "src.tools.builtin_future_task",
    "src.tools.builtin_skills",
    "src.tools.builtin_qzone",
)


def _spec_hiddenimports_block():
    """spec 里 hiddenimports=[ ... ] 那一段文本。

    文本断言，不 AST 解析 —— spec 是可执行 Python（顶层跑 glob/环境变量
    分支），拿 ast 锁它的结构太脆，意图也模糊。
    """
    src = SPEC.read_text(encoding="utf-8")
    start = src.index("hiddenimports=[")
    end = src.index("],", start)
    return src[start:end]


def test_hiddenimports_cover_core_chain():
    """core 常驻链每个模块必须显式出现在 hiddenimports 段落里。

    变异：从 Puresis.spec 的 hiddenimports 删掉任一条 ⇒ 本条红。
    """
    block = _spec_hiddenimports_block()
    missing = [m for m in CORE_CHAIN_MODULES if f"'{m}'" not in block]
    assert missing == [], (
        f"Puresis.spec 的 hiddenimports 丢了 {missing} —— "
        "core 链/提醒链可能从包里静默消失"
    )


def test_clean_package_drops_all_multi_bridge_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "STAGING", tmp_path / "_staging")
    config = tmp_path / "config"
    config.mkdir()
    raw = {"qq_bridges": [{"owner_uin": "synthetic-owner", "enabled": True}]}
    (config / "settings.json").write_text(json.dumps(raw), encoding="utf-8")
    assert build._leaked_identity(raw)
    packaged = json.loads(build.make_staging({})["settings"].read_text(encoding="utf-8"))
    assert packaged["qq_bridges"] == [] and not build._leaked_identity(packaged)
