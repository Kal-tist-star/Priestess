# -*- coding: utf-8 -*-
"""普瑞赛斯打包自动化 —— `build.bat` 的可编程版（2026-10-24）。

## 为什么要重写

老的 `build.bat` 有五步（备份 → PyInstaller → 恢复 → 复制模型 → 验证），
但它有一个**默认就错**的地方：第 4 步把 `data/chats.db` 和
`config/settings.json` 一起打进发布包 —— 前者是真实聊天记录，后者含
DPAPI 加密的 API 密钥密文。于是"把 exe 拷给朋友试试"= 把自己的私聊发出去。

这里把「打谁的包」变成一个显式的开关：

  · 默认 → **干净包**：空 schema 的库 + 脱敏 settings.json（无任何密钥/token），
    新装用户首启自己建表；
  · `--with-user-data` → 老行为，但先打一段红色警告，并且**构建完成后仍会
    自检**，把"包里含 N 条真实消息"印在结论里。

## 备份为什么不用 copy2

P0 修复时的实测（`D:\\AI\\tmp\\wal_backup_test.py`）：WAL 模式下 `shutil.copy2`
拷在线库会丢尾部数据（1149 → 1144 条），必须用 `sqlite3.Connection.backup()`。
老 `build.bat` 用的正是 `copy /Y` —— 所以它的"备份"本身就是坏的。

## 用法

    python scripts/build.py                  # 干净包（默认）
    python scripts/build.py --with-user-data # 打自己的包自用
    python scripts/build.py --dry-run        # 只打印计划，不真跑
    python scripts/build.py --skip-models    # 不复制大模型（迭代时快很多）
    python scripts/build.py --clean          # 先删 build/ 与 dist/

退出码：0 成功；1 构建失败；2 自检不通过（例如该是空库却带了消息）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist" / "Puresis"
INTERNAL = DIST / "_internal"
STAGING = ROOT / "build" / "_staging"
BACKUPS = ROOT / "data" / "backups"
_PUBLIC_ASSETS = ("fonts", "avatars/dafeiyu.png", "pet/dafeiyu", "qq")
_PUBLIC_REFERENCES = ("voice.wav", "ref_2.wav", "ref_3.wav", "transcript.txt")

# 会被打成 datas 的大件。只影响 --skip-models，不影响正确性。
_MODEL_DIRS = (
    "data/vosk-model-small-cn-0.22",
    "data/faster-whisper-small",
    "data/faster-whisper-large-v3",
    "data/SenseVoiceSmall",
    "data/reference_audio",
    "tesseract",
)

# 脱敏 settings.json 时**必须清空**的字段。按"值像是凭证"归并，
# 不按名字猜 —— 名字会改名，`token`/`key`/`secret`/`password` 是通用形态。
_SECRET_HINTS = ("key", "token", "secret", "password", "cookie", "passwd")

# 另一类东西：不是凭证，但同样属于"这台机器上的那个人"——QQ 号。
# 2026-10-24 实测漏网：干净包里 `qq_bridge.owner_uin` 还是主人的真实号码，
# `self_uin` 也是。`_SECRET_HINTS` 永远认不出它（"uin" 里既没 key 也没
# token），于是"脱敏"看起来全绿、实际把人家 QQ 号打进了要发给别人的包。
_IDENTITY_HINTS = ("uin",)


def say(msg=""):
    print(msg, flush=True)


def step(n, total, msg):
    say(f"\n[{n}/{total}] {msg}")


# ─── 数据备份 ───────────────────────────────────────────────────────────

def _connect(path, **kw):
    """`sqlite3.connect` 的正确用法：**用完一定关**。

    ⚠️ `with sqlite3.connect(...) as conn:` **不关连接** —— 它只是给事务用的
    上下文管理器，退出时 commit/rollback，Connection 对象照样活着，句柄没放。
    实测后果（2026-10-24）：`--clean` 里删掉 build/ 之后要重建 staging，而
    staging 的 chats.db 还被当前进程占着 ⇒
    `PermissionError: [WinError 32] 另一个程序正在使用此文件`，整个构建 0.6 秒
    就退出。同一份代码在"不 --clean、文件已存在"的路径上反而不炸，所以这个
    bug 只在第一次干净构建时露头。

    统一走 `contextlib.closing`：退出即 close。
    """
    return closing(sqlite3.connect(path, **kw))


def backup_db(src: Path, dst: Path) -> int:
    """用 sqlite3 的在线备份 API 拷库 —— WAL 模式下 copy2 会丢尾部数据。

    返回备份出来的消息条数（拿不到 -1）。
    """
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dst.resolve():
        raise ValueError("备份不能写回源库")
    with tempfile.TemporaryDirectory(dir=dst.parent) as folder:
        snapshot = Path(folder) / "snapshot.db"
        with _connect(src.resolve().as_uri() + "?mode=ro", uri=True) as origin, _connect(snapshot) as target:
            origin.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("数据库完整性校验失败")
            count = target.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        os.replace(snapshot, dst)
    return count


def _count_messages(db: Path) -> int:
    try:
        with _connect(f"file:{db}?mode=ro", uri=True) as conn:
            return conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    except sqlite3.Error:
        return -1


# ─── 干净的用户数据（staging）───────────────────────────────────────────

def _scrub_secrets(node):
    """递归清空看起来是凭证的字段，其余原样（保留用户的界面偏好）。"""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                out[k] = _scrub_secrets(v)
            elif str(k) != "game_mode_hotkey" and any(h in str(k).lower() for h in _SECRET_HINTS):
                out[k] = ""
            else:
                out[k] = v
        return out
    if isinstance(node, list):
        return [_scrub_secrets(v) for v in node]
    return node


def _scrub_identity(data):
    """把"这台机器上那个人"的痕迹从配置里拿掉。**在 `_scrub_secrets` 之后调。**

    两类东西：
      1. `*uin*` 字段（`self_uin` / `owner_uin`）= 真实 QQ 号；
      2. `qq_bridge.enabled` —— 干净包里必须**关掉**。

    为什么第 2 条不是"顺手"而是必须：
    用户在 m02013 那台机器上 QQ 桥是开着的，配置原样带进包里以后，
    买家/朋友双击 exe，程序会去连**他自己** 127.0.0.1:6700 上的 NapCat。
    而 `src/services/qq_bridge.py:114-122` 的 `validate()` 在 enabled 且
    没 token、没 owner_uin 时**抛 ValueError**，这个异常被
    `src/gui/background_wiring.py:32` 的 try/except 吞掉 —— 表现为"QQ 莫名其妙
    不工作，日志里也看不出为什么"。关掉它，对方要开再自己填。

    `validate()` 里那句话本身就是结论：「`owner_uin` 是唯一能让 trust_tier=0
    的号，不能从消息内容推断」—— 它既然不能推断，就更不该被我们打包送人。
    """
    if not isinstance(data, dict):
        return data
    for key, value in list(data.items()):
        if isinstance(value, dict):
            data[key] = _scrub_identity(value)
        elif any(h in str(key).lower() for h in _IDENTITY_HINTS) and value:
            data[key] = ""
    bridge = data.get("qq_bridge")
    if isinstance(bridge, dict):
        bridge["enabled"] = False
    return data


def _scrub_tools(data):
    """干净包不携带**本机的电脑操作授权**。

    授权是"这台机器上的主人点过同意"，不是产品默认。原样打包出去，
    对方一开箱她就有了读写文件/跑命令的权限 —— 那是把主人的一次性授权
    变成了产品的默认授权。`computer` 组与 `allow_destructive` 一并清掉。
    """
    if not isinstance(data, dict):
        return data
    tools = data.get("tools")
    if not isinstance(tools, dict):
        tools = {}
    groups = tools.get("groups")
    if not isinstance(groups, list):
        groups = ["qq", "memory", "web"]
    tools.update({
        "schema": 1,
        "groups": [g for g in groups if str(g).strip().lower() != "computer"],
        "allow_destructive": False,
        "granted_at": "",
        "granted_by": "",
        "reason": "",
    })
    data["tools"] = tools
    return data


def make_staging(roots: dict) -> dict:
    """生成干净的用户数据副本。返回 {"db": Path, "settings": Path, "personas": Path}。"""
    STAGING.mkdir(parents=True, exist_ok=True)

    # 1) 空 schema 的库：让 StorageService 在**临时目录**建一份，再用 sqlite3
    #    在线备份搬到 staging 里。
    #    这样表结构与本次源码**完全一致**，不会因为手写 DDL 而漂。
    #
    #    为什么不在 staging 里直接建、事后再删 -wal/-shm：
    #    `StorageService` 把连接挂在 `threading.local()` 上、没有 close() 接口，
    #    进程内它一直持有 chats.db-wal，Windows 上 unlink 会直接
    #    `PermissionError: [WinError 32] 另一个程序正在使用此文件`（实测炸过）。
    #    备份 API 写出来的是**单文件**，天然没有 -wal 残留。
    empty_db = STAGING / "chats.db"
    if empty_db.exists():
        empty_db.unlink()
    sys.path.insert(0, str(ROOT))
    from src.services.storage_service import StorageService

    tmpdir = tempfile.mkdtemp(prefix="puresis_staging_")
    try:
        seed = Path(tmpdir) / "seed.db"
        StorageService(db_path=str(seed))
        with _connect(str(seed)) as src_conn, _connect(str(empty_db)) as dst_conn:
            src_conn.backup(dst_conn)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    # 2) 脱敏 settings.json
    cfg_src = ROOT / "config" / "settings.json"
    cfg_dst = STAGING / "settings.json"
    from src.models.config import AppConfig
    data = AppConfig().to_dict()
    # 干净包首次启动由用户自行开启游戏模式与屏幕、音频监听。
    data["chat"]["game_mode_enabled"] = False
    data["chat"]["default_persona"] = "大肥鱼"
    data["voice"]["gpt_sovits_enabled"] = True
    if cfg_src.exists():
        prefs = json.loads(cfg_src.read_text(encoding="utf-8")).get("ui", {})
        if prefs.get("theme") in ("light", "dark", "auto"):
            data["ui"]["theme"] = prefs["theme"]
        if type(prefs.get("font_size")) is int:
            data["ui"]["font_size"] = prefs["font_size"]
    data["qq_bridge"] = dict(enabled=False, self_uin="", owner_uin="", token="")
    data["qq_bridges"] = []
    data.pop("state", None)
    data = _scrub_tools(_scrub_identity(_scrub_secrets(data)))
    cfg_dst.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    roots["settings_scrubbed"] = True

    # 3) personas.json —— 用户自定义角色。默认**不带**（那是用户资产），
    #    只有显式 --with-user-data 时才用原件。这里留一个空对象占位。
    personas = STAGING / "personas.json"
    personas.write_text("{}", encoding="utf-8")

    return {"db": empty_db, "settings": cfg_dst, "personas": personas}


def stage_public_content():
    """Construct the public catalog and assets from an explicit allowlist."""
    from pprint import pformat
    from PIL import Image
    from config.default_personas import DEFAULT_PERSONAS, PERSONA_DETAILS
    from config.persona_language_skills import PERSONA_LANGUAGE_SKILLS

    public = STAGING / "public"
    config = public / "config"
    config.mkdir(parents=True, exist_ok=True)
    catalog = [persona for persona in DEFAULT_PERSONAS if persona["name"] == "大肥鱼"]
    (config / "default_personas.py").write_text(
        f"DEFAULT_PERSONAS = {pformat(catalog)}\n"
        f"PERSONA_DETAILS = {pformat({'dafeiyu': PERSONA_DETAILS['dafeiyu']})}\n", encoding="utf-8")
    language = (ROOT / "config/persona_language_skills.py").read_text(encoding="utf-8")
    functions = language[language.index("def get_language_skill("):]
    functions = functions.replace("get(persona_name, SILVER_WOLF_LANG)", "get(persona_name, {})")
    (config / "persona_language_skills.py").write_text(
        f"PERSONA_LANGUAGE_SKILLS = {pformat({'大肥鱼': PERSONA_LANGUAGE_SKILLS['大肥鱼']})}\n\n"
        + functions, encoding="utf-8")

    for name in _PUBLIC_ASSETS:
        source, target = ROOT / "assets" / name, public / "assets" / name
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    with Image.open(public / "assets/avatars/dafeiyu.png") as avatar:
        avatar.save(public / "assets/icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    reference = public / "data/reference_audio/catbar"
    reference.mkdir(parents=True, exist_ok=True)
    for name in _PUBLIC_REFERENCES:
        shutil.copy2(ROOT / "data/reference_audio/catbar" / name, reference / name)


def copy_public_voice(install: Path):
    """Copy the GPT-SoVITS runtime and the files used by the CatBar model."""
    target = DIST / "voice/gpt-sovits"
    required = (
        "runtime", "api_v2.py", "config.py", "LICENSE", "GPT_SoVITS",
        "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large",
        "GPT_SoVITS/pretrained_models/chinese-hubert-base",
        "GPT_SoVITS/pretrained_models/fast_langdetect",
        "GPT_SoVITS/pretrained_models/sv", "tools/i18n", "tools/logger.py",
        "tools/audio_sr.py", "tools/AP_BWE_main",
        "GPT_weights_v2ProPlus/catbar_kid_v5-e12.ckpt",
        "SoVITS_weights_v2ProPlus/catbar_kid_v5_e8_s272.pth",
    )
    missing = [name for name in required if not (install / name).exists()]
    if missing or not (install / "runtime/python.exe").is_file():
        raise FileNotFoundError(f"GPT-SoVITS 缺少语音运行文件：{', '.join(missing) or 'runtime/python.exe'}")
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".git", "*.log")
    for name in required:
        source, destination = install / name, target / name
        if source.is_dir():
            if name == "GPT_SoVITS":
                excluded = shutil.ignore_patterns("__pycache__", "*.pyc", "pretrained_models", "*.log")
                shutil.copytree(source, destination, dirs_exist_ok=True, ignore=excluded)
            else:
                shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    configure_public_voice_cpu(target / "api_v2.py")


def configure_public_voice_cpu(api_path: Path):
    """Use serial decoding and retry premature stops in the bundled CPU worker."""
    source = api_path.read_text(encoding="utf-8")
    start = '    streaming_mode = req.get("streaming_mode", False)\n'
    decode = "            sr, audio_data = next(tts_generator)\n"
    if source.count(start) != 1 or source.count(decode) != 1:
        raise ValueError("此 GPT-SoVITS 版本的语音请求入口与发布版不兼容")
    cpu_mode = '    if str(tts_config.device) == "cpu":\n        req["parallel_infer"] = False\n'
    retry = (
        '            if str(tts_config.device) == "cpu" and req.get("seed", -1) == -1:\n'
        '                text_length = sum(c.isalnum() for c in req["text"])\n'
        '                minimum = min(1.8, text_length * 0.09) if text_length >= 7 else 0\n'
        '                for _ in range(2):\n'
        '                    if len(audio_data) >= sr * minimum:\n'
        '                        break\n'
        '                    tts_generator.close()\n'
        '                    tts_generator = tts_pipeline.run(dict(req, seed=-1))\n'
        '                    rate, sample = next(tts_generator)\n'
        '                    if len(sample) / rate > len(audio_data) / sr:\n'
        '                        sr, audio_data = rate, sample\n'
    )
    original = source
    if cpu_mode not in source:
        source = source.replace(start, cpu_mode + start, 1)
    if retry not in source:
        source = source.replace(decode, decode + retry, 1)
    if source != original:
        compile(source, str(api_path), "exec")
        api_path.write_text(source, encoding="utf-8")


# ─── 构建 ───────────────────────────────────────────────────────────────

def _pyinstaller_cmd() -> list:
    """优先用当前解释器的 PyInstaller 模块（不依赖 PATH 里的 pyinstaller）。"""
    return [sys.executable, "-m", "PyInstaller", "Puresis.spec", "--noconfirm",
            "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "build")]


def run_build(env: dict) -> int:
    cmd = _pyinstaller_cmd()
    env = dict(env)
    if not env.get("NUMBA_CACHE_DIR"):
        cache = ROOT / "build" / "numba-cache"
        cache.mkdir(parents=True, exist_ok=True)
        env["NUMBA_CACHE_DIR"] = str(cache)
    say("  " + " ".join(cmd))
    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env)
    say(f"  PyInstaller 退出码 {proc.returncode} · {time.monotonic() - t0:.1f}s")
    return proc.returncode


# ─── 构建后处理与自检 ───────────────────────────────────────────────────

def copy_runtime_extras(skip_models: bool, *, public=False):
    """把 exe 旁需要的东西补上（PyInstaller 把它们放进了 _internal）。"""
    (DIST / "data").mkdir(parents=True, exist_ok=True)
    (DIST / "config").mkdir(parents=True, exist_ok=True)
    (DIST / "data" / "memories").mkdir(parents=True, exist_ok=True)

    if skip_models:
        say("  -- skip-models：跳过模型资源")
        return

    for rel in _MODEL_DIRS:
        if public and rel == "data/reference_audio":
            continue
        src = ROOT / rel
        if not src.is_dir():
            say(f"  -- {rel} 不存在，跳过")
            continue
        # 大模型留在 _internal（只读引用），tesseract 例外：走 exe 旁
        if rel.startswith("tesseract"):
            dst = DIST / "tesseract"
        else:
            dst = INTERNAL / "data" / Path(rel).name
        if dst.exists():
            say(f"  ok {rel}")
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst)
        say(f"  ok {rel}")

    # 脚本随包走（同步用）
    if (ROOT / "scripts").is_dir():
        target = DIST / "scripts"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(ROOT / "scripts", target,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        say("  ok scripts")


def find_ffmpeg():
    for cand in (shutil.which("ffmpeg"),
                 r"F:\ffmpeg-8.1-full_build\bin\ffmpeg.exe",
                 r"C:\ffmpeg\bin\ffmpeg.exe"):
        if cand and Path(cand).exists():
            return Path(cand)
    return None


def verify(with_user_data: bool, dist: Path = None, scan_secrets: bool = True) -> list:
    """构建后自检。返回问题列表（空 = 通过）。

    `dist` 可指定别处（测试用），默认就是真正的发布目录。
    `scan_secrets=False` 跳过 settings.json 扫描（测试里造一个最小 exe 时用）。
    """
    dist = dist or DIST
    internal = dist / "_internal"
    root = dist.parent.parent if dist.parent.name == "dist" else ROOT
    problems = []
    exe = dist / "Puresis.exe"
    if not exe.exists():
        problems.append(f"{exe} 不存在")
        return problems
    say(f"  exe {exe.stat().st_size / 1e6:.1f} MB · "
        f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(exe.stat().st_mtime))}")

    # 1) 包里的库：默认必须是空的（否则等于把私聊打进了发布包）
    for db in (internal / "data" / "chats.db", dist / "data" / "chats.db"):
        if not db.exists():
            continue
        n = _count_messages(db)
        if n < 0:
            continue                       # 空库/没建表，算干净
        if not with_user_data and n > 0:
            problems.append(
                f"{_rel(db, root)} 里有 {n} 条真实消息 —— "
                f"默认构建不该带用户数据（用 --with-user-data 才是自用包）")
        else:
            say(f"  db {_rel(db, root)}: {n} 条消息")

    if not scan_secrets:
        return problems

    # 2) 包里的 settings.json 不许留密钥
    for cfg in (internal / "config" / "settings.json", dist / "config" / "settings.json"):
        if not cfg.exists():
            continue
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
        except Exception as exc:
            problems.append(f"{_rel(cfg, root)} 不是合法 JSON: {exc}")
            continue
        if with_user_data:
            continue
        leaked = _leaked_secrets(data)
        if leaked:
            problems.append(
                f"{_rel(cfg, root)} 里仍有非空凭证字段: {leaked} —— "
                f"脱敏漏了")
        else:
            say(f"  cfg {_rel(cfg, root)}: 凭证字段已清空")

        # 3) 身份与开关：干净包里不许带这台机器的 QQ 号，qq_bridge 必须关着
        leaked_id = _leaked_identity(data)
        if leaked_id:
            problems.append(
                f"{_rel(cfg, root)} 里仍带着本机身份/开关: {leaked_id} —— "
                f"干净包不该把主人的 QQ 号与开启状态送给别人")
        else:
            say(f"  cfg {_rel(cfg, root)}: 本机身份字段已清空、qq_bridge 已关闭")

    return problems


def verify_public_content(dist: Path) -> list:
    from runpy import run_path

    root = dist / "_internal"
    catalog = root / "config/default_personas.py"
    if not catalog.is_file() or [item["name"] for item in run_path(str(catalog))["DEFAULT_PERSONAS"]] != ["大肥鱼"]:
        return ["公开包的预置角色必须只有大肥鱼"]
    expected = {
        "assets/avatars": {"dafeiyu.png"},
        "assets/pet": {"dafeiyu"},
        "data/reference_audio": {"catbar"},
        "data/reference_audio/catbar": set(_PUBLIC_REFERENCES),
    }
    problems = []
    for name, entries in expected.items():
        folder = root / name
        if not folder.is_dir() or {item.name for item in folder.iterdir()} != entries:
            problems.append(f"公开包资源与允许清单不一致：{name}")
    if any((root / "assets" / name).exists() for name in ("fish_room", "chibi", "stickers", "ark_models")):
        problems.append("公开包中仍有附加角色素材")
    if not (dist / "voice/gpt-sovits/runtime/python.exe").is_file():
        problems.append("公开包缺少大肥鱼语音运行时")
    return problems


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _leaked_secrets(node, prefix="") -> list:
    out = []
    if isinstance(node, dict):
        for k, v in node.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, (dict, list)):
                out.extend(_leaked_secrets(v, path))
            elif str(k) != "game_mode_hotkey" and any(h in str(k).lower() for h in _SECRET_HINTS) and str(v):
                out.append(path)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.extend(_leaked_secrets(v, f"{prefix}[{i}]"))
    return out


def _leaked_identity(data) -> list:
    """干净包里不许出现"这台机器上那个人"的东西。

    2026-10-24 加：`_leaked_secrets` 当年只扫凭证，于是干净包带着真实
    `owner_uin` / `self_uin` 与 `qq_bridge.enabled=true` 一路通过了自检 ——
    自检自己也是瞎的，这比没有自检更糟（它给了"我已经检查过了"的错觉）。
    """
    out = []
    if not isinstance(data, dict):
        return out
    for key, value in data.items():
        if isinstance(value, dict):
            out.extend(_leaked_identity(value))
        elif any(h in str(key).lower() for h in _IDENTITY_HINTS) and str(value):
            out.append(str(key))
    if data.get("qq_bridges"):
        out.append("qq_bridges")
    bridge = data.get("qq_bridge")
    if isinstance(bridge, dict) and bridge.get("enabled"):
        out.append("qq_bridge.enabled")
    return out


def report_size():
    total, files = 0, 0
    if DIST.exists():
        for p in DIST.rglob("*"):
            if p.is_file():
                total += p.stat().st_size
                files += 1
    say(f"  dist 合计 {total / 1024 / 1024:.1f} MB / {files} 个文件")


# ─── 主流程 ─────────────────────────────────────────────────────────────

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="普瑞赛斯打包（PyInstaller onedir）")
    ap.add_argument("--with-user-data", action="store_true",
                    help="把你自己的 chats.db / settings.json / personas.json 打进包（自用）")
    ap.add_argument("--skip-models", action="store_true", help="不复制大模型资源")
    ap.add_argument("--voice-runtime", type=Path,
                    help="公开包使用的 GPT-SoVITS 目录，默认查找项目旁的 GPT-SoVITS-1007-cu124")
    ap.add_argument("--clean", action="store_true", help="构建前删掉 build/ 与 dist/")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划")
    args = ap.parse_args(argv)

    say("=" * 60)
    say("  普瑞赛斯 Build")
    say("=" * 60)
    mode = "自用包（含用户数据）" if args.with_user_data else "干净包（推荐：不含任何用户数据）"
    say(f"  模式: {mode}")
    if args.dry_run:
        say("  dry-run：只打印计划，不做任何改动")

    # ── 1. 备份在线库（sqlite3 在线备份，不是 copy2）──
    step(1, 6, "备份当前数据")
    db = ROOT / "data" / "chats.db"
    if db.exists():
        if args.dry_run:
            say(f"  将用 sqlite3.backup() 备份 {db} → {BACKUPS / 'chats.db'}")
        else:
            try:
                n = backup_db(db, BACKUPS / "chats.db")
                say(f"  ok chats.db 已备份（{n} 条消息）→ data/backups/chats.db")
            except Exception as exc:
                say(f"  !! 备份失败: {exc} —— 中止，先别构建")
                return 1
        cfg = ROOT / "config" / "settings.json"
        if cfg.exists() and not args.dry_run:
            shutil.copy2(cfg, BACKUPS / "settings.json")
            say("  ok settings.json 已备份")
    else:
        say("  -- 没有 data/chats.db，跳过")

    # ── 2. 准备 staging（干净包用）──
    step(2, 6, "准备打包源")
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if args.with_user_data:
        say("  ⚠️  --with-user-data：你的聊天记录与角色资产会被打进发布包！")
        say("      只在自己机器上用，别把它发给别人。")
        env["PURESIS_USER_DATA"] = "1"
    else:
        if args.dry_run:
            say("  将生成 build/_staging/{chats.db(空), settings.json(脱敏)}")
        else:
            staged = make_staging({})
            say(f"  ok 空库 {staged['db']}")
            say(f"  ok 脱敏配置 {staged['settings']}")
        env["PURESIS_STAGING"] = str(STAGING)
        env.pop("PURESIS_USER_DATA", None)

    # ── 3. 清理 ──
    step(3, 6, "清理旧产物")
    if args.clean:
        for d in (ROOT / "build", ROOT / "dist"):
            if d.exists():
                say(f"  删除 {d}")
                if not args.dry_run:
                    shutil.rmtree(d, ignore_errors=True)
        if not args.dry_run:
            # --clean 会连 staging 一起删掉，重建一次
            if not args.with_user_data:
                make_staging({})
    else:
        say("  -- 未指定 --clean，PyInstaller 会增量覆盖")

    # ── 4. 构建 ──
    step(4, 6, "运行 PyInstaller")
    voice_runtime = args.voice_runtime or ROOT.parent / "GPT-SoVITS-1007-cu124"
    if args.dry_run:
        say("  " + " ".join(_pyinstaller_cmd()))
        code = 0
    else:
        if not args.with_user_data:
            if not (voice_runtime / "runtime/python.exe").is_file():
                say("  请用 --voice-runtime 指定包含 runtime/python.exe 的 GPT-SoVITS 目录")
                return 1
            stage_public_content()
        code = run_build(env)
    if code != 0:
        say(f"\n  !! 构建失败（退出码 {code}）")
        return 1

    # ── 5. 补齐运行时资源 ──
    step(5, 6, "补齐 exe 旁资源")
    if args.dry_run:
        say("  将复制模型资源与 scripts/（--skip-models 可跳过）")
        if not args.with_user_data:
            say("  将精选大肥鱼角色、桌宠和 CatBar 语音运行文件")
    else:
        copy_runtime_extras(args.skip_models, public=not args.with_user_data)
        if not args.with_user_data:
            copy_public_voice(voice_runtime)
        ff = find_ffmpeg()
        if ff:
            INTERNAL.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ff, INTERNAL / "ffmpeg.exe")
            say(f"  ok ffmpeg ← {ff}")
            probe = ff.with_name("ffprobe.exe")
            if not probe.is_file():
                installed_probe = shutil.which("ffprobe")
                probe = Path(installed_probe) if installed_probe else probe
            if probe.is_file():
                shutil.copy2(probe, INTERNAL / "ffprobe.exe")
                say(f"  ok ffprobe ← {probe}")
            else:
                say("  -- 没找到 ffprobe（QQ 和 B 站媒体读取需要此组件）")
        else:
            say("  -- 没找到 ffmpeg（语音播放/Voice 转换会降级）")

    # ── 6. 自检 ──
    step(6, 6, "构建后自检")
    if args.dry_run:
        say("  （dry-run 跳过）")
        say("\n计划打印完毕。")
        return 0

    problems = verify(args.with_user_data)
    if not args.with_user_data:
        problems.extend(verify_public_content(DIST))
    report_size()
    if problems:
        say("\n  ❌ 自检不通过:")
        for p in problems:
            say(f"     · {p}")
        return 2

    say("\n" + "=" * 60)
    say(f"  构建完成 · {mode}")
    say(f"  EXE: {DIST / 'Puresis.exe'}")
    say("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
