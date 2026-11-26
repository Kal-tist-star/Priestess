# -*- coding: utf-8 -*-
"""她能把活交给 dsh —— 外部 agent 工具（2026-11-02）

为什么要有这个
--------------
她已经有 `computer_shell`，理论上一条命令就能 `dsh --profile headless "..."`。
那为什么还单开一层？因为裸 shell 拿回来的是一坨字符串：中间跑了哪些命令、
卡在哪一步、有没有真的改文件，全都看不见。用户要的"操作 dsh"不是"能敲出这
行命令"，是**她能知道自己派出去的活做到哪了，并且能回来说清楚**。

所以这里的每一项都是围绕"可回述"设计的：
- `--json` 事件流按行落盘，`tool_call` 抽出来单独记 —— 那就是她的 HUD；
- 跑不完不杀掉，转成"还在跑"的句柄，配 `dsh_result` 再查；
- 每个 run 一个目录，任务原文 / cwd / 输出都在，事后可复现。

三个硬边界（不能指望闸门替我们守）
----------------------------------
1. **cwd 只能在 `data/dsh_workspace/` 之下**。dsh 的 workspace 就是它的 cwd，
   给了 `D:\\` 她就能改整个盘，而这个工具在 QQ 侧是免确认放行的（见
   `spec._danger_gate`：没有 `tool_confirm` 回调时 confirm 档直接过）。
2. **profile 写死 headless**。web/sdk/acp 那些会开端口、会挂后台，一个聊天
   窗口里不该出现第二种生命周期。
3. **同进程内只许一个活动 run**。两次跑同一个 workspace 会互相踩文件，而
   "她同时改两处"这种事没有一条日志能说清。

为什么用文件重定向而不是管道
----------------------------
`asyncio.wait_for(proc.communicate(), t)` 超时取消时会把管道关掉，子进程再写
stdout 就吃 SIGPIPE —— 于是"超时"变成"把活掐死"，而用户要的恰恰是让它跑完。
重定向之后再取消就只是不再等，进程照跑。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.path_utils import data_root
from .spec import (
    DANGER_CONFIRM,
    GROUP_COMPUTER,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

#: 任务原文上限。超过这个长度的不是"让她跑个活"，是让她照抄一段文档。
_MAX_TASK = 2000
#: 默认等多久（秒），以及任何调用方都不许超过的上限。
_WAIT_DEFAULT = 120.0
_WAIT_MAX = 300.0
#: 回给模型看的命令条数上限。全量在台账里，这里只给最近的。
_SHOWN_COMMANDS = 8
#: 超过这个时长还没有退出码，就当作"不知道"（应用可能中途被关过）。
_STALE_AFTER = 1800.0

#: 本进程内最多一个活动 run 的闸。
_ACTIVE: Optional[str] = None

#: dsh CLI 的常见安装位置。环境变量优先 —— 用户可能装在别的盘。
_DSH_ENV = "PURESIS_DSH_BIN"
_NODE_ENV = "PURESIS_NODE"
_DSH_GUESSES = (
    Path(r"F:\dsh\resources\app\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js"),
    Path(r"C:\Program Files\DeepSeek Harness\resources\app\dsh"
         r"\node_modules\@deepseek-ai\dsh\lib\bin.js"),
)
_NODE_GUESSES = (
    Path(r"F:\StudyTools\node.exe"),
    Path(r"C:\Program Files\nodejs\node.exe"),
)


# ------------------------------------------------------------------ 定位
def _find_dsh() -> Optional[Path]:
    raw = str(os.environ.get(_DSH_ENV) or "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_file() else None
    for p in _DSH_GUESSES:
        if p.is_file():
            return p
    return None


def _find_node() -> Optional[Path]:
    raw = str(os.environ.get(_NODE_ENV) or "").strip()
    if raw:
        p = Path(raw)
        if p.is_file():
            return p
    which = shutil.which("node")
    if which:
        return Path(which)
    for p in _NODE_GUESSES:
        if p.is_file():
            return p
    return None


# ------------------------------------------------------------------ 落点
def runs_root() -> Path:
    """每次 run 一个子目录。放 data 下，跟数据库同一层，备份时一并带走。"""
    root = data_root() / "dsh_runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def workspace_root() -> Path:
    """她能碰的根。**只在这里面**。"""
    root = data_root() / "dsh_workspace"
    root.mkdir(parents=True, exist_ok=True)
    return root


def dsh_home() -> Path:
    """`DSH_HOME` 指向这里。

    CLI 默认用 `~/.dsh`，而那个目录在"应用以别的身份起子进程"时是不可写的
    （本机实测 `EPERM: mkdir 'C:\\Users\\panda\\.dsh\\profiles\\headless'`）。
    落到 data 下就不会随身份变。
    """
    root = data_root() / "dsh_home"
    root.mkdir(parents=True, exist_ok=True)
    return root


# headless 档自带两处"和桌面端不一样"的设置，两处都得在 patch 里掰回来：
#
# 1. 它把 credentials / authorization / deepseek-account 三件套 `disabled: true`
#    了（"一次任务只认启动环境变量"），于是 `~/.dsh/.credentials.yaml` 里的
#    登录态读不到。
# 2. 它的默认模型是 `deepseek-official` 那条路由 —— 那条要 `DEEPSEEK_API_KEY`。
#    桌面端用的是 `deepseek-account`（登录态），两个 provider 不是一回事。
#
# 只做第 1 步仍然报 `MISSING_CREDENTIAL: ... provider route "deepseek-official"`，
# 因为路由根本没走到账号上。
_HEADLESS_PATCH = """\
# 普瑞塞斯生成：让 headless 档用桌面端的登录态
- id: credentials
  disabled: false
- id: authorization
  disabled: false
- id: deepseek-account
  disabled: false
- id: agent-default-model
  config:
    provider: deepseek-account
    model: deepseek-flash
    reasoningEffort: high
"""


def _ensure_headless_profile(home: Path) -> None:
    """备好 headless 档的凭据通路：patch 文件 + 借用桌面端登录态。

    幂等：patch 每次覆写（内容固定），凭据**每次覆盖同步**（浏览器会话的
    token 会轮换，复制一次就过期，跑到第二天报 AUTH 失败最难查）。
    落点是项目 data 目录，和它自己的聊天记录同级 —— 都是本机数据，
    不额外往外散。
    """
    prof = home / "profiles" / "headless"
    prof.mkdir(parents=True, exist_ok=True)
    (prof / "cordis.patch.yml").write_text(_HEADLESS_PATCH, encoding="utf-8")

    src = Path.home() / ".dsh" / ".credentials.yaml"
    dst = home / ".credentials.yaml"
    try:
        if src.is_file():
            data = src.read_bytes()
            if not dst.is_file() or dst.read_bytes() != data:
                dst.write_bytes(data)
                try:
                    dst.chmod(0o600)
                except OSError:
                    pass
    except OSError as exc:  # noqa: BLE001 - 读不到就让它按无 key 报错
        logger.warning("同步 dsh 凭据失败: %s", exc)


def _resolve_cwd(raw: Any) -> tuple:
    """把调用方给的 cwd 收进 workspace。返回 (路径, 拒绝原因)。"""
    base = workspace_root().resolve()
    text = str(raw or "").strip()
    if not text:
        return base, ""
    p = Path(os.path.expanduser(text))
    if not p.is_absolute():
        p = base / p
    try:
        p = p.resolve()
    except OSError as exc:
        return base, f"这个路径我解析不了（{exc}）"
    if p != base and base not in p.parents:
        return base, (
            f"只能在 {base} 里干活，{p} 在外面。要动别的目录，先让主人把东西放进来。")
    if not p.exists():
        return base, f"{p} 不存在"
    if not p.is_dir():
        return base, f"{p} 不是目录"
    return p, ""


# ------------------------------------------------------------------ 事件
def _scan(stream: Path) -> Dict[str, Any]:
    """读一份 `--json` 事件流，抽出她要回述的东西。

    容忍坏行：CLI 在插件加载失败时会往 stdout 写非 JSON 的诊断，那时候
    更该看到的是那句诊断，而不是"解析失败"。
    """
    out: Dict[str, Any] = {
        "session": "", "final": "", "commands": [], "texts": [],
        "error": "", "bad_lines": 0, "exit_code": None,
    }
    if not stream.is_file():
        return out
    try:
        raw = stream.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        out["error"] = f"读不到输出文件（{exc}）"
        return out
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            out["bad_lines"] += 1
            continue
        if not isinstance(ev, dict):
            continue
        kind = str(ev.get("type") or "")
        if kind == "session":
            out["session"] = str(ev.get("sessionId") or ev.get("session_id") or "")
        elif kind == "final":
            out["final"] = str(ev.get("text") or ev.get("answer") or "")
        elif kind == "text":
            body = str(ev.get("text") or "").strip()
            if body:
                out["texts"].append(body)
        elif kind == "error":
            out["error"] = str(ev.get("message") or ev.get("code") or "")
        elif kind == "tool_call":
            name = str(ev.get("name") or ev.get("tool") or "?")
            args = ev.get("args") or ev.get("arguments") or ""
            brief = args if isinstance(args, str) else json.dumps(
                args, ensure_ascii=False, default=str)
            out["commands"].append(f"{name} {brief[:160]}".strip())
        elif kind == "__exit__":
            out["exit_code"] = int(ev.get("code") or 0)
    return out


def _state_path(run_id: str) -> Path:
    return runs_root() / run_id / "state.json"


def _stream_path(run_id: str) -> Path:
    return runs_root() / run_id / "events.jsonl"


def _err_path(run_id: str) -> Path:
    return runs_root() / run_id / "stderr.txt"


def _read_state(run_id: str) -> Dict[str, Any]:
    p = _state_path(run_id)
    if not p.is_file():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_state(run_id: str, **patch: Any) -> Dict[str, Any]:
    state = _read_state(run_id)
    state.update(patch)
    p = _state_path(run_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("dsh 状态写不进去: %s", exc)
    return state


# ------------------------------------------------------------------ 回收
async def _reap(run_id: str, proc, fout, ferr) -> None:
    """进程退出后补写退出码。

    单独一个 task，是因为主调用可能在 `wait_s` 到点后就回去说话了 ——
    那时候进程还在跑，总得有人在它落地时把账记上。
    """
    global _ACTIVE
    try:
        code = await proc.wait()
    except Exception as exc:  # noqa: BLE001 - 回收失败不该带崩事件循环
        logger.warning("dsh run %s 回收失败: %s", run_id, exc)
        code = -1
    finally:
        for f in (fout, ferr):
            try:
                f.close()
            except OSError:
                pass
        try:
            with _stream_path(run_id).open("a", encoding="utf-8") as fp:
                fp.write(json.dumps({"type": "__exit__", "code": int(code)},
                                    ensure_ascii=False) + "\n")
        except OSError:
            pass
        _finish(run_id, int(code))
        # 这里必须放开闸：主调用超时返回时故意留了 `_ACTIVE`，靠的就是
        # 进程落地这一刻来解锁。漏掉这一步 = 之后每次 dsh_run 都被告知
        # "上一个还在跑"，而那个"上一个"早就死了。
        if _ACTIVE == run_id:
            _ACTIVE = None


def _finish(run_id: str, code: int) -> None:
    info = _scan(_stream_path(run_id))
    err = ""
    try:
        if _err_path(run_id).is_file():
            err = _err_path(run_id).read_text(encoding="utf-8", errors="replace")
    except OSError:
        err = ""
    _write_state(
        run_id,
        status="done" if code == 0 else "failed",
        exit_code=code,
        final=info["final"],
        commands=info["commands"][-_SHOWN_COMMANDS:],
        session=info["session"],
        error=info["error"],
        stderr_tail=err.strip()[-600:],
        ended_at=time.time(),
    )


def _brief(state: Dict[str, Any], run_id: str, waited: float) -> str:
    """给模型看的那段话。它决定她下一步怎么跟主人说。"""
    status = str(state.get("status") or "running")
    final = str(state.get("final") or "").strip()
    cmds = state.get("commands") or []
    tail = str(state.get("stderr_tail") or "").strip()

    head = {"done": "跑完了", "failed": "跑失败了"}.get(status, "还没跑完")
    bits: List[str] = []
    if final:
        bits.append(final[:800])
    if cmds:
        bits.append("中间跑了：" + "；".join(str(c) for c in cmds[-_SHOWN_COMMANDS:]))
    if status == "failed" and tail:
        bits.append("stderr 尾部：" + tail[-300:])
    if status == "running":
        bits.append(f"等了 {int(waited)} 秒还没结束，run_id={run_id}。"
                    "先把这件事告诉主人，过一会儿用 dsh_result 查一次。")
    body = "\n".join(bits) if bits else "（没有输出）"
    return f"{head}（run_id={run_id}）。\n{body}"


# ------------------------------------------------------------------ 工具
async def _run(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    global _ACTIVE

    task = str(args.get("task") or "").strip()
    if not task:
        return ToolResult.fail("要它做什么？把任务写进 task")
    if len(task) > _MAX_TASK:
        return ToolResult.fail(f"任务太长了（{len(task)} 字），压到 {_MAX_TASK} 字以内")

    node = _find_node()
    if node is None:
        return ToolResult.fail(
            "本机没找到 node。设 PURESIS_NODE 指向 node.exe，或把 node 加进 PATH。")
    dsh = _find_dsh()
    if dsh is None:
        return ToolResult.fail(
            f"本机没找到 dsh 的 bin.js。设 {_DSH_ENV} 指过去（例如 "
            r"F:\dsh\resources\app\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js）")

    cwd, why = _resolve_cwd(args.get("cwd"))
    if why:
        return ToolResult.fail(why)

    if _ACTIVE:
        return ToolResult.fail(
            f"上一个任务还在跑（run_id={_ACTIVE}），同时开两个会互相踩文件。"
            "等它回来，或者先用 dsh_result 看它到哪了。")

    try:
        wait_s = float(args.get("wait_s") or _WAIT_DEFAULT)
    except (TypeError, ValueError):
        wait_s = _WAIT_DEFAULT
    wait_s = max(10.0, min(_WAIT_MAX, wait_s))

    session_id = str(args.get("session_id") or "").strip()
    run_id = "run-" + uuid.uuid4().hex[:12]
    run_dir = runs_root() / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    argv = [str(node), str(dsh), "--profile", "headless", "--json"]
    if session_id:
        argv += ["--session-id", session_id]
    argv.append(task)

    env = dict(os.environ)
    home = dsh_home()
    _ensure_headless_profile(home)
    env["DSH_HOME"] = str(home)
    env.setdefault("PYTHONIOENCODING", "utf-8")

    _write_state(run_id, status="running", task=task, cwd=str(cwd),
                 session_in=session_id, started_at=time.time(), pid=0)

    fout = _stream_path(run_id).open("w", encoding="utf-8", errors="replace")
    ferr = _err_path(run_id).open("w", encoding="utf-8", errors="replace")
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(cwd), env=env,
            stdout=fout, stderr=ferr,
            stdin=asyncio.subprocess.DEVNULL,
        )
    except Exception as exc:  # noqa: BLE001 - 起不来要让她能原样转述
        fout.close()
        ferr.close()
        _write_state(run_id, status="failed", exit_code=-1,
                     error=f"{type(exc).__name__}: {exc}", ended_at=time.time())
        return ToolResult.fail(f"dsh 起不来：{type(exc).__name__}: {exc}")

    _write_state(run_id, pid=int(proc.pid or 0))
    _ACTIVE = run_id
    asyncio.create_task(_reap(run_id, proc, fout, ferr))

    try:
        await asyncio.wait_for(asyncio.shield(proc.wait()), timeout=wait_s)
    except asyncio.TimeoutError:
        pass
    finally:
        if proc.returncode is not None:
            _ACTIVE = None

    state = _read_state(run_id)
    if state.get("status") == "running" and proc.returncode is None:
        # 让它继续跑：不清 _ACTIVE，等 _reap 落地时再放开。
        return ToolResult.done(
            _brief(state, run_id, wait_s),
            audit_text=f"dsh 派出未完成 {run_id}",
            run_id=run_id, status="running",
        )

    _ACTIVE = None
    state = _read_state(run_id)
    ok = str(state.get("status")) == "done"
    text = _brief(state, run_id, wait_s)
    return (ToolResult.done if ok else ToolResult.fail)(
        text, audit_text=f"dsh {state.get('status')} {run_id}",
        run_id=run_id, status=state.get("status"),
        exit_code=state.get("exit_code"),
    )


async def _result(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    run_id = str(args.get("run_id") or "").strip()
    if not run_id:
        return ToolResult.fail("给我 run_id。上一条 dsh_run 的结果里有。")
    if not _state_path(run_id).is_file():
        return ToolResult.fail(f"没有 {run_id} 这个 run。可能 id 抄错了，或者它已经被清掉。")

    state = _read_state(run_id)
    status = str(state.get("status") or "")
    if status == "running":
        ago = time.time() - float(state.get("started_at") or 0)
        if ago > _STALE_AFTER:
            _write_state(run_id, status="unknown",
                         error="超过 30 分钟没有退出码，可能程序中途被关过")
            state = _read_state(run_id)
            status = "unknown"
        else:
            # 进程还活着，但这次调用不阻塞：给她一句话就够。
            info = _scan(_stream_path(run_id))
            cmds = info["commands"][-_SHOWN_COMMANDS:]
            tail = "；".join(cmds) if cmds else "（还没开始动手）"
            return ToolResult.done(
                f"还在跑（已经 {int(ago)} 秒）。目前跑了：{tail}",
                audit_text=f"dsh 查询 running {run_id}",
                run_id=run_id, status="running")

    ok = status == "done"
    return (ToolResult.done if ok else ToolResult.fail)(
        _brief(state, run_id, 0.0),
        audit_text=f"dsh 查询 {status} {run_id}",
        run_id=run_id, status=status, exit_code=state.get("exit_code"))


def register_into(reg: ToolRegistry) -> None:
    reg.register(ToolSpec(
        name="dsh_run",
        description=(
            "把一件「要有手才能做」的活派给本机的 dsh 跑：跑测试、改代码、查仓库、"
            "整理文件。它会自己开一个 workspace、自己决定用哪些命令，你只需要把"
            "任务说清楚。跑得快就直接告诉你结果；跑不完给你一个 run_id，过一会儿"
            "用 dsh_result 再查。**派活之前先跟主人说一声你要做什么**。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string",
                         "description": "要 dsh 做的事，像给同事写一张任务卡（2000 字以内）"},
                "cwd": {"type": "string",
                        "description": "在哪个子目录里干活；不填就是 workspace 根。"
                                       "只接受 workspace 内的相对路径"},
                "session_id": {"type": "string",
                               "description": "沿用某次 dsh 会话（要同一个目录）。不填就是新会话"},
                "wait_s": {"type": "number",
                           "description": "最多等多少秒，默认 120，最大 300。到点没跑完就交回 run_id"},
            },
            "required": ["task"],
        },
        handler=_run,
        danger=DANGER_CONFIRM,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=_WAIT_MAX + 60.0,
    ))
    reg.register(ToolSpec(
        name="dsh_result",
        description="查一次派出去的 dsh 任务现在怎么样了。给 dsh_run 返回的 run_id。",
        parameters={
            "type": "object",
            "properties": {
                "run_id": {"type": "string", "description": "dsh_run 返回的 run_id"},
            },
            "required": ["run_id"],
        },
        handler=_result,
        danger=DANGER_CONFIRM,
        group=GROUP_COMPUTER,
        owner_only=True,
    ))
