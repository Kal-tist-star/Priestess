# -*- coding: utf-8 -*-
"""报障回路(A+C) —— crash.log 启动摘要 + 每日简报接入

把报障从「用户记得说」变成「程序自己说」。管线:
  write_crash_log(已有, T8 轮转) → 启动时 `digest_last_session()` 只读
  「上次会话」(按 `[session start]` 边界定界) → `mark_session_start()`
  写新边界 → count>0 则 Toast + digest 落档 `logs/crash_digest.md`
  → 每日简报读档(仅当 digest 是今天写的, 防陈年旧账复读)。

⚠️ **铁律: 本模块只活在启动路径这个安全区。** excepthook 保持纯记录
一字不动 —— 在异常路径里做复杂解析 = 在着火的房子里点蜡烛。

边界(如实登记):
· 只解析当前 crash.log —— 轮转出去的 `.1` 不追(会话跨轮转的极端情况按截断处理);
· 升级后首次启动没有标记 ⇒ 返回 None 静默跳过(无法定界, 不硬来);
· 聚合键 = 异常类型 + 最深仓内帧(file:line) —— traceback 格式是 P3C-9
  校验过的规整格式, **别改 write_crash_log 的输出**, 改了这里就瞎。
"""
import datetime
import os
import re

from .path_utils import project_root

CRASH_MARK = "[session start]"

_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')


def _crash_log_path(app_dir):
    return os.path.join(str(app_dir), "crash.log")


def _digest_path(app_dir=None):
    base = project_root() if app_dir is None else app_dir
    return os.path.join(str(base), "logs", "crash_digest.md")


def mark_session_start(app_dir):
    """往 crash.log 追加会话边界(写前先轮转, 与 write_crash_log 同口径); 永不抛"""
    from .logger import rotate_crash_log
    try:
        rotate_crash_log(_crash_log_path(app_dir))
        with open(_crash_log_path(app_dir), "a", encoding="utf-8") as f:
            f.write(f"[{datetime.datetime.now()}] {CRASH_MARK}\n")
    except OSError:
        pass


def _parse_entries(text):
    """按 "[ts] 未捕获的异常:" 头拆条 → [(ts, body_lines)]"""
    entries = []
    cur = None
    for line in text.splitlines():
        if line.startswith("[") and "未捕获的异常:" in line:
            if cur is not None:
                entries.append(cur)
            cur = (line[1:line.index("]")], [])
        elif cur is not None:
            cur[1].append(line)
    if cur is not None:
        entries.append(cur)
    return entries


def _aggregate(body_lines):
    """一条 traceback 的 body → 聚合键 "异常类型 @ 仓内最深帧 file:line"

    仓内帧 = 路径含 /src/ 或 /scripts/ 或是 main.py; 没有就退最末帧。
    """
    exc_type = ""
    frames = []
    for ln in body_lines:
        ln = ln.strip()
        m = _FRAME_RE.match(ln)
        if m:
            frames.append(m.groups())
        elif ln and not ln.startswith("Traceback") and ":" in ln:
            exc_type = ln.split(":")[0].strip()
    key_frame = None
    for path, lineno, _func in reversed(frames):
        norm = path.replace("\\", "/")
        if "/src/" in norm or "/scripts/" in norm or norm.endswith("main.py"):
            key_frame = f"{norm.split('/')[-1]}:{lineno}"
            break
    if key_frame is None and frames:
        path, lineno, _func = frames[-1]
        key_frame = f"{os.path.basename(path)}:{lineno}"
    t = exc_type or "Unknown"
    return f"{t} @ {key_frame}" if key_frame else t


def digest_last_session(app_dir):
    """解析「上次会话」的未捕获异常 → None(无标记/读不了) 或
    {"count": N, "groups": [(键, 条数)...] 按条数降序}

    只认**最后一个** [session start] 之后的窗口 —— 没有标记(升级后首启)
    返回 None, 这是**登记的静默边界**, 不是 bug。
    """
    try:
        with open(_crash_log_path(app_dir), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    idx = text.rfind(CRASH_MARK)
    if idx < 0:
        return None
    nl = text.find("\n", idx)
    window = text[nl + 1:] if nl >= 0 else ""
    groups = {}
    total = 0
    for _ts, body in _parse_entries(window):
        key = _aggregate(body)
        groups[key] = groups.get(key, 0) + 1
        total += 1
    ranked = sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
    return {"count": total, "groups": ranked}


def render_toast_text(digest):
    """→ None(干净/无账) 或一句话: 「上次会话 N 条内部异常, Top: 键 ×数(等 X 类)」"""
    if not digest or not digest.get("count"):
        return None
    n = digest["count"]
    top_key, top_n = digest["groups"][0]
    text = f"上次会话 {n} 条内部异常, Top: {top_key} ×{top_n}"
    if len(digest["groups"]) > 1:
        text += f" 等 {len(digest['groups'])} 类"
    return text


def write_digest_file(app_dir, digest):
    """把摘要落到 logs/crash_digest.md 的**单一文件**(覆盖写, 不堆积)"""
    path = _digest_path(app_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = [f"# crash digest — {datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
             f"上次会话共 {digest['count']} 条未捕获异常:", ""]
    for key, n in digest["groups"]:
        lines.append(f"- {key} ×{n}")
    lines += ["", "(由启动路径生成; 原始现场见 crash.log 本体)"]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def read_digest_brief_line(app_dir=None, today=None):
    """每日简报用的一行摘要 → None(没档/不是今天写的)

    **只认今天写的 digest** —— 防陈年旧账天天复读(mtime 即鲜度戳)。
    """
    today = today or datetime.date.today()
    try:
        path = _digest_path(app_dir)
        if datetime.date.fromtimestamp(os.path.getmtime(path)) != today:
            return None
        with open(path, encoding="utf-8") as f:
            for ln in f:
                if ln.startswith("- "):
                    return f"对了——上次启动我记到了内部异常（{ln[2:].strip()}），已经写在日志里了"
    except OSError:
        return None
    return None


def startup_crash_brief(app_dir):
    """启动序: **先读旧账, 再写新边界** —— 顺序反了就永远读到 0(有门禁钉着)。

    count>0 时顺手把 digest 落档; 返回 digest(None = 无标记/干净/读不了)。
    """
    digest = digest_last_session(app_dir)
    mark_session_start(app_dir)
    if digest and digest.get("count"):
        try:
            write_digest_file(app_dir, digest)
        except OSError:
            pass
    return digest
