"""ComfyUI —— 让她能真的出图/出视频。

为什么单独成模块而不是让她用 `computer_python` 现拼：

  · `/prompt` 要的是 **API 格式**（`{node_id: {class_type, inputs}}`），而工作流
    文件里存的是 **UI 格式**（`nodes/links`）。两者的字段名、顺序、控件值位置
    全不一样，每次现转必错。
  · 一次视频任务 300~400 秒，远超任何一次工具调用的合理等待窗口，必须做成
    "提交 → 拿 job_id → 再查"，而不是同步等。
  · 服务本身启动要 3~5 分钟（这台机器有 139 个自定义节点），得有个地方负责
    "没起就起，起好了再干活"。

所以这里封三层：`comfy_status`（看一眼）、`comfy_run`（提交并等）、
`comfy_result`（长任务回执）。工作流模板指向 ComfyUI 自己的 workflows 目录，
不复制一份到项目里 —— 用户改模板，她立刻用上新的。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..utils.path_utils import data_root
from .spec import (
    DANGER_CONFIRM,
    DANGER_SAFE,
    GROUP_COMPUTER,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

# ── 落点 ──────────────────────────────────────────────────────
_DEFAULT_ROOT = r"D:\AI\02_AI引擎\ComfyUI发布版_1.3.5\ComfyUI_发布版_1.3.5"
# 一次视频任务的上限。H3 五秒档实测 330~410s，30 秒档更长；留足余量。
_MAX_WAIT = 900.0
_WAIT_DEFAULT = 480.0
# 服务启动（139 个自定义节点）实测 3~5 分钟，冷启动偶尔更久。
_BOOT_TIMEOUT = 900.0        # 冷启动硬上限（139 个自定义节点，实测 >6 分钟）
_BOOT_WAIT_DEFAULT = 180.0   # 默认等多久就回去说话，剩下的交给 comfy_status
_QUEUE_POLL = 3.0


def comfy_root() -> Path:
    raw = (os.environ.get("PURESIS_COMFY_ROOT") or "").strip()
    return Path(raw) if raw else Path(_DEFAULT_ROOT)


def comfy_port() -> int:
    raw = (os.environ.get("PURESIS_COMFY_PORT") or "").strip()
    try:
        return int(raw) if raw else 1080
    except ValueError:
        return 1080


def base_url() -> str:
    return f"http://127.0.0.1:{comfy_port()}"


def workflow_dir() -> Path:
    return comfy_root() / "user" / "default" / "workflows"


def output_dir() -> Path:
    """成品落在哪。

    默认**不用** `comfy_root()/output`：这台机器 `D:\\AI` 那棵树带着继承来的
    `Everyone:(DENY)(DC)` ACL 条目，ComfyUI 存视频直接 `[Errno 13] Permission
    denied`（2026-11-02 实测：节点全跑完，300 多秒白烧在最后一步）。改落到 data
    自己的目录，可写、也好找。要放回别处用 `PURESIS_COMFY_OUTPUT` 覆盖。
    """
    env = os.environ.get("PURESIS_COMFY_OUTPUT")
    if env:
        return Path(env)
    path = data_root() / "comfy_output"
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return path
    except OSError:
        return Path(tempfile.gettempdir()) / "puresis_comfy_output"


def _jobs_root() -> Path:
    root = data_root() / "comfy_jobs"
    root.mkdir(parents=True, exist_ok=True)
    return root


# ── HTTP ──────────────────────────────────────────────────────
def _get(path: str, timeout: float = 8.0) -> Any:
    url = base_url() + path
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _post(path: str, payload: Any, timeout: float = 20.0) -> Any:
    url = base_url() + path
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def server_up(timeout: float = 3.0) -> bool:
    try:
        _get("/system_stats", timeout=timeout)
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _spawn() -> Optional[str]:
    """把 ComfyUI 起在后台。返回错误信息，成功返回 None。"""
    root = comfy_root()
    python = root / ".ext" / "python.exe"
    main_py = root / "main.py"
    if not main_py.is_file():
        return f"找不到 ComfyUI：{main_py} 不存在（用 PURESIS_COMFY_ROOT 指过去）"
    if not python.is_file():
        python = Path(sys.executable)

    env = dict(os.environ)
    env.setdefault("TORCHDYNAMO_DISABLE", "1")
    env.setdefault("CUDA_MODULE_LOADING", "LAZY")
    env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

    log_dir = data_root() / "comfy_jobs"
    log_dir.mkdir(parents=True, exist_ok=True)

    # **TEMP 必须换到可写目录，否则 ComfyUI 永远起不来**（2026-11-02 实测）：
    # 内置节点 `nodes_trellis2.py -> numba.enable_caching()` 会走 tempfile 建缓存
    # 目录；这台机器的 `%TEMP%` 落在被 ACL 拒写的用户目录 → `_mkstemp_inner`
    # 在 `_get_candidate_names()` 里一直重试，**主线程空转、CPU 跑满、端口永不
    # 打开**，而且日志只停在 "No OpenGL_accelerate"，看起来像 GPU 初始化卡死。
    # 连 `--disable-all-custom-nodes` 都救不了 —— 它卡在 init_builtin_extra_nodes。
    tmp_dir = log_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(tmp_dir)
    env["TMP"] = str(tmp_dir)
    env["TMPDIR"] = str(tmp_dir)
    # numba 的 `ensure_cache_path()` 也用 `TemporaryFile(dir=...)`，默认落
    # `site-packages/numba/__pycache__`（同一条 ACL 拒写）→ 同样空转。只设
    # TEMP 不够，得单独指个缓存目录。
    numba_dir = log_dir / "numba_cache"
    numba_dir.mkdir(parents=True, exist_ok=True)
    env["NUMBA_CACHE_DIR"] = str(numba_dir)
    out = (log_dir / "server.out.log").open("w", encoding="utf-8", errors="replace")
    err = (log_dir / "server.err.log").open("w", encoding="utf-8", errors="replace")

    out_dir = output_dir()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    argv = [
        str(python), "-s", "main.py",
        "--listen", "127.0.0.1",
        "--port", str(comfy_port()),
        "--lowvram", "--force-fp16",
        "--preview-method", "none",
        "--disable-smart-memory", "--disable-comfy-compiler",
        # 同上：`D:\\AI` 那棵树的 ACL 让服务端写不了自己的 output，
        # SaveVideo 会在最后一步抛 `av.error.PermissionError: [Errno 13]`。
        "--output-directory", str(out_dir),
        "--temp-directory", str(tmp_dir),
    ]
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
    try:
        subprocess.Popen(  # noqa: S603 - 参数全来自本模块常量
            argv, cwd=str(root), env=env, stdout=out, stderr=err,
            stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True,
        )
    except OSError as exc:
        return f"起不来：{exc}"
    return None


async def _wait_up(timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if await asyncio.to_thread(server_up):
            return True
        await asyncio.sleep(2.0)
    return False


# ── UI 格式 → API 格式 ────────────────────────────────────────
def _object_info() -> Dict[str, Any]:
    return _get("/object_info", timeout=30.0)


def _widget_names(
    class_type: str, info: Dict[str, Any]
) -> Tuple[List[str], List[str], set]:
    """按 object_info 声明的顺序，列出这会成为控件的输入名。

    返回 `(所需输入名顺序, 会多占一个控件的输入名, 只占位不入参的名字)`：
    - `extra`：seed 类输入后面跟着的 `control_after_generate` 控件，它不写进
      inputs，但要多占 widgets_values 的一位。
    - 第三个集合：`BDGROUP` —— ComfyUI 的**输入分组**伪类型。它在 UI 上是一个
      折叠标题（"采样设置"/"高级采样 Advanced"/"性能 Performance"），
      **在 widgets_values 里占一格**，但服务端不认识这个键，写进 inputs 会报
      `invalid_input_type`。漏了它后面整条链都会错位（实测：scheduler 的
      'simple' 被喂给了 shift_audio）。
    """
    spec = info.get(class_type) or {}
    names: List[str] = []
    extra: List[str] = []
    groups: set = set()
    for group in ("required", "optional"):
        for name, decl in (spec.get("input", {}).get(group, {}) or {}).items():
            if not isinstance(decl, (list, tuple)) or not decl:
                continue
            kind = decl[0]
            if isinstance(kind, list):  # 下拉选项
                names.append(name)
            elif isinstance(kind, str) and kind.startswith("COMFY_"):
                # 新版动态控件（SaveVideo 的 format/codec 是 `COMFY_DYNAMICCOMBO_V3`，
                # 值形如 "auto"）。不认它们，SaveVideo 就缺 format 直接报
                # `missing 1 required positional argument: 'format'`。
                names.append(name)
            elif kind in ("INT", "FLOAT", "STRING", "BOOLEAN"):
                names.append(name)
                opts = decl[1] if len(decl) > 1 and isinstance(decl[1], dict) else {}
                if opts.get("control_after_generate"):
                    extra.append(name)
            elif kind == "BDGROUP":
                names.append(name)
                groups.add(name)
            # 其余（IMAGE/LATENT 等）是连线，不进 widgets
    return names, extra, groups


def ui_to_api(ui: Dict[str, Any], object_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把工作流文件（nodes/links）翻成 `/prompt` 要的形状。

    只看节点的 `widgets_values` 与连线；不做子图展开 —— 这套模板没有子图，
    真遇到子图会少字段，提交时服务端会明确报出缺哪个输入，比猜强。
    """
    object_info = object_info or _object_info()
    nodes = {n["id"]: n for n in ui.get("nodes", [])}
    api: Dict[str, Any] = {}

    for nid, node in nodes.items():
        ctype = node.get("type")
        # 注释/路由这类**前端独有的**节点不参与执行。`MarkdownNote` 是 H3 稳定档
        # 里那种带标题的说明框（"MiniMax H3 Director · t2v"写的就在它上面），
        # 漏了它服务端会报 `missing_node_type` 并把整份工作流打回。
        if not ctype or ctype in ("Note", "MarkdownNote", "Reroute", "PrimitiveNode"):
            continue
        names, extra, groups = _widget_names(ctype, object_info)
        linked = {
            inp.get("name"): inp.get("link")
            for inp in (node.get("inputs") or [])
            if inp.get("link") is not None
        }
        widget_values = list(node.get("widgets_values") or [])
        inputs: Dict[str, Any] = {}

        # 1) 连线的输入：转成 [源节点id, 槽位]
        for name, link_id in linked.items():
            link = next((l for l in ui.get("links", []) if l[0] == link_id), None)
            if link:
                inputs[name] = [str(link[1]), link[2]]

        # 2) 控件值：按顺序对号入座，跳过已被连线占用的名字
        pos = 0
        for name in names:
            if name in inputs:
                continue
            if pos >= len(widget_values):
                break
            # BDGROUP 也要写进 inputs —— 实测服务端把它当**必填组配置**，
            # 少了报 `required_input_missing: bd_grp_sample`；它的值就是那个
            # 标题字符串（"采样设置"）。要的是"占对位置"，不是"别写"。
            inputs[name] = widget_values[pos]
            pos += 1
            if name in extra:
                pos += 1  # control_after_generate 那一格

        api[str(nid)] = {"class_type": ctype, "inputs": inputs,
                         "_meta": {"title": node.get("title") or ctype}}
    return api


def load_workflow(name: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """按名字找模板文件（递归搜 workflows 目录，接受不带 .json 的名字）。"""
    root = workflow_dir()
    if not root.is_dir():
        return None, f"找不到工作流目录：{root}"
    want = name if name.lower().endswith(".json") else name + ".json"
    hit = next((p for p in sorted(root.rglob("*.json")) if p.name == want), None)
    if hit is None:
        near = [p.stem for p in sorted(root.rglob("*.json"))][:12]
        return None, f"没有叫「{name}」的工作流。目录里最近的有：{'、'.join(near)}"
    try:
        return json.loads(hit.read_text(encoding="utf-8")), ""
    except (OSError, ValueError) as exc:
        return None, f"工作流读不出来：{exc}"


# ── job 记账 ──────────────────────────────────────────────────
def _state_path(job_id: str) -> Path:
    return _jobs_root() / f"{job_id}.json"


def _write_state(job_id: str, **kw: Any) -> None:
    cur = _read_state(job_id) or {}
    cur.update(kw)
    _state_path(job_id).write_text(
        json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _read_state(job_id: str) -> Optional[Dict[str, Any]]:
    p = _state_path(job_id)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _collect_outputs(history: Dict[str, Any], prompt_id: str) -> List[Dict[str, Any]]:
    entry = (history or {}).get(prompt_id) or {}
    files: List[Dict[str, Any]] = []
    for _node_id, out in (entry.get("outputs") or {}).items():
        for key in ("gifs", "videos", "images", "audio", "files"):
            for item in out.get(key) or []:
                if not isinstance(item, dict) or not item.get("filename"):
                    continue
                name = item["filename"]
                sub = item.get("subfolder") or ""
                files.append({
                    "kind": key,
                    "filename": name,
                    "subfolder": sub,
                    "path": str(output_dir() / sub / name),
                    "url": f"{base_url()}/view?filename={name}"
                           f"&subfolder={sub}&type={item.get('type', 'output')}",
                })
    return files


async def _await_prompt(prompt_id: str, wait_s: float) -> Dict[str, Any]:
    deadline = time.time() + wait_s
    while time.time() < deadline:
        try:
            hist = await asyncio.to_thread(_get, f"/history/{prompt_id}", 15.0)
        except (urllib.error.URLError, OSError, ValueError):
            hist = {}
        if prompt_id in hist:
            entry = hist[prompt_id]
            status = (entry.get("status") or {}).get("status_str", "done")
            return {
                "done": True,
                "status": status,
                "files": _collect_outputs(hist, prompt_id),
                "error": ((entry.get("status") or {}).get("messages") or [])[-1:],
            }
        await asyncio.sleep(_QUEUE_POLL)
    return {"done": False}


# ── 工具 ──────────────────────────────────────────────────────
async def _workflows(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    """列出可用的工作流模板名（递归、按子目录分组、不带 .json）。"""
    root = workflow_dir()
    if not root.is_dir():
        return ToolResult.fail(f"找不到工作流目录：{root}")
    groups: Dict[str, List[str]] = {}
    for path in sorted(root.rglob("*.json")):
        rel = path.relative_to(root)
        group = str(rel.parent).replace("\\", "/")
        groups.setdefault("" if group == "." else group, []).append(path.stem)
    if not groups:
        return ToolResult.done(f"{root} 里一个工作流都没有。", **{"count": 0})

    total = sum(len(v) for v in groups.values())
    lines = [f"有 {total} 个模板："]
    for group, names in groups.items():
        if group:
            lines.append(f"\n【{group}】")
        for name in names:
            lines.append(f"  · {name}")
    lines.append("\n用 comfy_run 时把名字原样填进 workflow 就行。")
    return ToolResult.done("\n".join(lines), **{"count": total, "groups": groups})


async def _status(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    if not await asyncio.to_thread(server_up):
        return ToolResult.done(
            f"ComfyUI 没在跑（{base_url()}）。要我起的话说一声，冷启动大概 3~5 分钟。",
            **{"running": False, "url": base_url()},
        )
    try:
        stats = await asyncio.to_thread(_get, "/system_stats")
        queue = await asyncio.to_thread(_get, "/queue")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return ToolResult.fail(f"连上了但读不到状态：{exc}")
    dev = (stats.get("devices") or [{}])[0]
    vram_total = round((dev.get("vram_total") or 0) / 1024 ** 3, 1)
    vram_free = round((dev.get("vram_free") or 0) / 1024 ** 3, 1)
    running = len(queue.get("queue_running") or [])
    pending = len(queue.get("queue_pending") or [])
    return ToolResult.done(
        f"ComfyUI 在跑（{dev.get('name') or 'GPU'}），显存 {vram_free}/{vram_total}GB，"
        f"队列 {running} 跑着 / {pending} 等着。",
        **{"running": True, "vram_free_gb": vram_free, "running_jobs": running,
              "pending_jobs": pending, "url": base_url()},
    )


async def _start(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    if await asyncio.to_thread(server_up):
        return ToolResult.done("已经在跑了，不用再起。", **{"running": True})
    err = _spawn()
    if err:
        return ToolResult.fail(err)
    wait_s = float(args.get("timeout_s") or _BOOT_WAIT_DEFAULT)
    ok = await _wait_up(min(wait_s, _BOOT_TIMEOUT))
    if not ok:
        log = _jobs_root() / "server.err.log"
        tail = ""
        try:
            tail = log.read_text(encoding="utf-8", errors="replace")[-400:].strip()
        except OSError:
            pass
        # **不是失败**：进程还在，只是没到能应答的时候。这台机器 139 个自定义
        # 节点，冷启动实测 6 分钟还没开端口，所以默认只等 3 分钟就回去说话，
        # 让主人过会儿用 comfy_status 看 —— 干等 15 分钟对一次对话太长。
        return ToolResult.done(
            f"进程起来了，但 {int(wait_s)} 秒还没开端口（139 个自定义节点，"
            f"冷启动本来就慢）。它还在后台跑，过几分钟用 comfy_status 看；"
            f"日志尾：{tail or '空'}",
            **{"running": False, "booting": True},
        )
    return ToolResult.done("ComfyUI 起来了。", **{"running": True})


def _rewrite_timeline_prompt(raw: str, prompt_text: str) -> Optional[str]:
    """把 `timeline_data` 里的提示词换成用户给的。

    H3 Director 的执行期提示词在 `global.prompt`（顶层 JSON），段级的
    `segments[i].prompt` 为空时继承 global。返回 None 表示没改动。
    """
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    changed = False
    glob = data.get("global")
    if isinstance(glob, dict) and "prompt" in glob:
        glob["prompt"] = prompt_text
        changed = True
    # 段级：只动"空着的"，有自己分镜词的段保留（多段片子里那是作者意图）。
    for seg in data.get("segments") or []:
        if isinstance(seg, dict) and not str(seg.get("prompt") or "").strip():
            seg["prompt"] = prompt_text
            changed = True
    if not changed:
        return None
    return json.dumps(data, ensure_ascii=False)


async def _run(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    workflow = str(args.get("workflow") or "").strip()
    if not workflow:
        return ToolResult.fail("要用哪个工作流？填 workflow（比如「H3稳定_5秒_通用」）")
    prompt_text = str(args.get("prompt") or "").strip()

    if not await asyncio.to_thread(server_up):
        return ToolResult.fail(
            "ComfyUI 没在跑。先让我起它（comfy_start），或者你自己开着。"
        )

    ui, why = load_workflow(workflow)
    if ui is None:
        return ToolResult.fail(why)

    try:
        info = await asyncio.to_thread(_object_info)
        api = await asyncio.to_thread(ui_to_api, ui, info)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return ToolResult.fail(f"工作流转换失败：{exc}")

    # 把用户给的一句话塞进正向提示词输入。
    # 名字按"越像提示词越先"排：H3 工作流的提示词长在 `global_prompt` 上，
    # 不是 CLIPTextEncode 的 `text`；只认 text/prompt/positive 会漏掉它。
    _PROMPT_KEYS = ("global_prompt", "positive_prompt", "prompt", "positive", "text")
    _PLACEHOLDERS = {"", "positive", "prompt", "text", "positive prompt"}
    injected = 0
    if prompt_text:
        for node in api.values():
            inputs = node.get("inputs") or {}
            for key in _PROMPT_KEYS:
                val = inputs.get(key)
                if isinstance(val, str) and val.strip().lower() in _PLACEHOLDERS:
                    inputs[key] = prompt_text
                    injected += 1
        if injected == 0:
            # 全是真内容（模板自带的例句）→ 覆盖"最像提示词"的那一条。
            # **千万别退化成"第一条纯文本"**：那会把 unet_name / lora_name
            # 这类权重文件名换成提示词，提交上去必然加载失败。
            best = None
            for node in api.values():
                for key, val in (node.get("inputs") or {}).items():
                    if not isinstance(val, str):
                        continue
                    low = key.lower()
                    if "prompt" not in low and low != "text":
                        continue
                    if val.lower().endswith((".safetensors", ".pt", ".pth", ".ckpt", ".bin")):
                        continue
                    score = 2 if "prompt" in low else 1
                    if best is None or score > best[0]:
                        best = (score, node, key)
            if best is not None:
                _, node, key = best
                node["inputs"][key] = prompt_text
                injected += 1

    # **真正的提示词藏在 timeline_data 里**（2026-11-02 实测）：
    # MiniMaxH3Director 的 `global_prompt` 只是 UI 上那个镜像输入框，
    # 执行时读的是 `timeline_data` JSON 里的 `global.prompt`。只改前者，
    # 出片还是模板自带的例句（我第一次跑出来的就是"黄昏天台背影"）。
    for node in api.values():
        for key, val in list((node.get("inputs") or {}).items()):
            if not isinstance(val, str) or not val.lstrip().startswith("{"):
                continue
            if '"segments"' not in val and '"global"' not in val:
                continue
            new_val = _rewrite_timeline_prompt(val, prompt_text)
            if new_val is not None:
                node["inputs"][key] = new_val
                injected += 1

    job_id = "comfy-" + uuid.uuid4().hex[:10]
    client_id = uuid.uuid4().hex
    try:
        resp = await asyncio.to_thread(
            _post, "/prompt", {"prompt": api, "client_id": client_id}
        )
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:600]
        except OSError:
            pass
        return ToolResult.fail(f"ComfyUI 拒了这份工作流：{detail or exc}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return ToolResult.fail(f"提交失败：{exc}")

    prompt_id = resp.get("prompt_id")
    if not prompt_id:
        return ToolResult.fail(f"提交后没拿到 prompt_id：{resp}")

    _write_state(job_id, status="running", prompt_id=prompt_id, workflow=workflow,
                 prompt=prompt_text, started_at=time.time(), node_count=len(api))

    wait_s = float(args.get("wait_s") or _WAIT_DEFAULT)
    wait_s = max(10.0, min(wait_s, _MAX_WAIT))
    result = await _await_prompt(prompt_id, wait_s)
    if not result.get("done"):
        return ToolResult.done(
            f"提交了，还没跑完（job_id={job_id}）。视频任务通常要 5~7 分钟，"
            f"过一会儿用 comfy_result 查。",
            **{"job_id": job_id, "prompt_id": prompt_id, "status": "running"},
        )

    files = result.get("files") or []
    if result.get("status") == "error" or not files:
        _write_state(job_id, status="failed", error=str(result.get("error"))[:400])
        return ToolResult.fail(
            f"跑失败了（job_id={job_id}）。{result.get('error') or '没有任何产物'}"
        )

    _write_state(job_id, status="done", files=files, finished_at=time.time())
    first = files[0]
    return ToolResult.done(
        f"出好了：{first['path']}（{len(files)} 个文件，workflow={workflow}）",
        **{"job_id": job_id, "prompt_id": prompt_id, "files": files},
    )


async def _result(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    job_id = str(args.get("job_id") or "").strip()
    st = _read_state(job_id)
    if not st:
        return ToolResult.fail(f"没这条记录：{job_id}")
    prompt_id = st.get("prompt_id")
    if st.get("status") == "done":
        files = st.get("files") or []
        return ToolResult.done(
            f"早就出好了：{files[0]['path'] if files else '（没有文件）'}",
            **{"job_id": job_id, "status": "done", "files": files},
        )
    try:
        hist = await asyncio.to_thread(_get, f"/history/{prompt_id}", 15.0)
    except (urllib.error.URLError, OSError, ValueError):
        hist = {}
    if prompt_id in hist:
        files = _collect_outputs(hist, prompt_id)
        if files:
            _write_state(job_id, status="done", files=files, finished_at=time.time())
            return ToolResult.done(
                f"跑完了：{files[0]['path']}",
                **{"job_id": job_id, "status": "done", "files": files},
            )
        _write_state(job_id, status="failed")
        return ToolResult.fail(f"跑完了但没有产物（job_id={job_id}）")
    elapsed = int(time.time() - float(st.get("started_at") or time.time()))
    return ToolResult.done(
        f"还在跑（{elapsed} 秒了，job_id={job_id}）。",
        **{"job_id": job_id, "status": "running", "elapsed_s": elapsed},
    )


async def _free(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    if not await asyncio.to_thread(server_up):
        return ToolResult.done("本来就没在跑。", **{"running": False})
    try:
        await asyncio.to_thread(_post, "/free", {"unload_models": True, "free_memory": True})
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return ToolResult.fail(f"释放失败：{exc}")
    return ToolResult.done("显存已经放了。", **{"freed": True})


def register_into(reg: ToolRegistry) -> None:
    reg.register(ToolSpec(
        name="comfy_status",
        description="看一眼 ComfyUI 在不在跑：显存多少、队列里有没有活。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_status,
        danger=DANGER_SAFE,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=30.0,
    ))
    reg.register(ToolSpec(
        name="comfy_start",
        description="把 ComfyUI 起起来。冷启动要 3~5 分钟，等一下它自己会报好了。",
        parameters={
            "type": "object",
            "properties": {
                "timeout_s": {"type": "number",
                              "description": "最多等多久（秒），默认 360"},
            },
            "required": [],
        },
        handler=_start,
        danger=DANGER_CONFIRM,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=_BOOT_TIMEOUT + 60.0,
    ))
    reg.register(ToolSpec(
        name="comfy_run",
        description=(
            "跑一个 ComfyUI 工作流（出图/出视频）。workflow 填模板名，"
            "比如「H3稳定_5秒_通用」；prompt 填你想要的内容描述。"
            "视频要 5~7 分钟，超过等待时间会给 job_id，之后用 comfy_result 查。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "workflow": {"type": "string", "description": "工作流模板名（不用带 .json）"},
                "prompt": {"type": "string", "description": "画面/内容描述"},
                "wait_s": {"type": "number", "description": "最多等多久（秒），默认 480"},
            },
            "required": ["workflow"],
        },
        handler=_run,
        danger=DANGER_CONFIRM,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=_MAX_WAIT + 60.0,
    ))
    reg.register(ToolSpec(
        name="comfy_workflows",
        description=(
            "看看有哪些工作流模板能用（出图/短剧/长视频/连贯的那种都在里面）。"
            "不确定 comfy_run 的 workflow 填什么，就先调这个。"
        ),
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_workflows,
        danger=DANGER_SAFE,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=30.0,
    ))
    reg.register(ToolSpec(
        name="comfy_result",
        description="查一个 ComfyUI 任务的进度：跑完给文件路径，没跑完给等了多久。",
        parameters={
            "type": "object",
            "properties": {"job_id": {"type": "string", "description": "comfy_run 给的 job_id"}},
            "required": ["job_id"],
        },
        handler=_result,
        danger=DANGER_SAFE,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=60.0,
    ))
    reg.register(ToolSpec(
        name="comfy_free",
        description="让 ComfyUI 把显存放掉（不关服务）。",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_free,
        danger=DANGER_CONFIRM,
        group=GROUP_COMPUTER,
        owner_only=True,
        timeout=60.0,
    ))
