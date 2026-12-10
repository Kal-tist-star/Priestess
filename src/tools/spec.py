# -*- coding: utf-8 -*-
"""工具规格与注册表 —— 她能动手做事的地基（2026-10-27）

为什么单独一层
--------------
此前全仓没有 tool calling：她的输出只被当文本解析（情绪标记 / 表情包 /
语音标记 / [搜索:关键词] 这类 inline 约定），没有任何一条路径把"我说的话"
变成"一次真实的动作"。结果是所有"她能自己去做"的能力（记提醒、换头像、
改签名、收表情包、翻文件）都得靠**写死的外部流程**驱动 —— 而外部流程
只能在她**没说话**的时候偷偷跑，她本人毫不知情。

这一层要解决的是：让她在一次对话里**自己决定**用哪个动作、给什么参数。

三条硬约束
----------
1. **schema 在注册时校验，不是调用时**。参数写错在这里就炸，不必等到
   某条分支真跑到才发现。这与 AstrBot `ToolSchema.validate_parameters`
   同一动机（读它的实现学来的，未复制代码）。
2. **规格是给模型看的**，所以 `description` 必须写"什么时候用"，而不是
   "这个函数干什么"。模型选错工具几乎全是描述写成了实现说明。
3. **调用要留痕**。`audit()` 每次落一行 JSONL：她什么时候、对谁、用了
   什么工具、参数是什么、成不成。没有这一行，事后回答不了"这文件是谁删的"。

参数 schema 用 JSON Schema（OpenAI function calling 的方言），校验交给
`jsonschema`。它现在是间接依赖，所以这里做成软依赖：没装就退化成
"只查必填字段在不在"——比完全不校验好，也不会因为少一个包就 import 即炸。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")

# 危险度决定"要不要先问主人"：
#   safe        只读或纯记账，直接执行
#   confirm     有副作用但可逆（改签名、建提醒）
#   destructive 不可逆或影响面大（跑命令、删文件、发消息给第三方）
DANGER_SAFE = "safe"
DANGER_CONFIRM = "confirm"
DANGER_DESTRUCTIVE = "destructive"
DANGERS = (DANGER_SAFE, DANGER_CONFIRM, DANGER_DESTRUCTIVE)

# 工具分组：`PURESIS_TOOLS` 用逗号分隔的组名控制开放范围。
# 默认 `qq`（她自身形象 + 提醒）+ `web`（上网搜/读，只读外网，与 B 站摄入
# 同一暴露级别）——
# computer 组要显式 `PURESIS_TOOLS=qq,computer` 或 `all` 才开，因为它能读写
# 整台机器，而默认值一旦是"全开"，任何一次模型抽风都是真实损失。
GROUP_QQ = "qq"
GROUP_MEMORY = "memory"
GROUP_COMPUTER = "computer"
GROUP_WEB = "web"

_DEFAULT_GROUPS = (GROUP_QQ, GROUP_MEMORY, GROUP_WEB)

#: 一个工具最多跑多久。**这是止血闸，不是性能优化**。
#:
#: 此前 `execute()` 里是裸 `await spec.handler(...)` —— 工具一旦卡住（网页不
#: 响应、外部进程不退出、bridge 那头没人接），整个工具循环就停在这一行，主人
#: 那边既没有回复也没有报错，只有"她不理我"。一轮对话凭空消失是最难查的故障，
#: 因为日志里什么都看不出来。
#:
#: 分组给值而不是一刀切：抓网页和起子进程的合理时限差一个数量级，用同一个数
#: 要么误杀正常工具、要么放过真卡死的。个别工具可以自己声明 `timeout=`。
GROUP_TIMEOUTS = {
    GROUP_MEMORY: 20.0,      # 本地 SQLite + 文件读写
    GROUP_QQ: 40.0,          # 走 QQ 侧 bridge，有网络往返
    GROUP_WEB: 45.0,         # 抓网页/搜索
    # computer 组必须盖住工具自己声明的上限（`computer.py:_MAX_TIMEOUT = 300`）：
    # 组兜底比它小的话，子进程按 300 秒在跑、`wait_for` 却先掐断 —— 日志写
    # "被掐断"，可进程还在后台跑完。她以为没做成，其实做成了，静默跑完比
    # 失败更难查。改 `_MAX_TIMEOUT` 时记得同步这行，有测试钉着。
    GROUP_COMPUTER: 320.0,
}

#: 没在 `GROUP_TIMEOUTS` 里登记的分组走这个数。
DEFAULT_TIMEOUT = 30.0

#: 进程内有效权限（由 `services.permissions` 从 settings.tools 写入）。
#: `None` = 没有配置来源，走环境变量/默认。环境变量仍然**优先于**这里。
_EFFECTIVE_GROUPS = None
_EFFECTIVE_ALLOW = None

_MIN_DESC_LEN = 12       # 描述太短的工具有等于没有：模型只能靠它选


@dataclass
class ToolResult:
    """一次工具调用的结果。

    `text` 是**回给模型看的那段话**，不是给主人看的 —— 它决定模型下一步
    怎么说。所以失败时也要写清楚"为什么没成、还能怎么试"，否则模型只会
    换个说法再撞一次同一堵墙。
    """

    ok: bool
    text: str
    data: Dict[str, Any] = field(default_factory=dict)
    #: 审计专用摘要。空 = 沿用 text。KB/群历史/技能正文/任务结果不能原样
    #: 写进 JSONL 台账，工具可以给一句"检索到 N 段"之类的摘要。
    audit_text: str = ""

    @classmethod
    def done(cls, text: str, audit_text: str = "", **data: Any) -> "ToolResult":
        return cls(True, str(text), dict(data), audit_text=str(audit_text or ""))

    @classmethod
    def fail(cls, text: str, audit_text: str = "", **data: Any) -> "ToolResult":
        return cls(False, str(text), dict(data), audit_text=str(audit_text or ""))

    def to_message_content(self) -> str:
        """序列化成 tool 角色消息的 content（OpenAI 要求是字符串）。"""
        return self.text if self.text else ("已完成" if self.ok else "失败")


@dataclass
class ToolContext:
    """执行一次工具调用时能拿到的东西。

    刻意做成"什么都可以是 None"：同一个工具会被 GUI（有 chat_manager、
    有配置文件）和 core 后台进程（有 bridge、没有 GUI）两边调用，任何
    一个字段都可能缺失。工具自己负责在缺料时说人话，而不是让装配方去猜。
    """

    persona_name: str = ""
    contact_id: str = ""
    session: Any = None
    chat_manager: Any = None
    settings: Any = None
    bridge: Any = None
    persona_self: Any = None
    extras: Dict[str, Any] = field(default_factory=dict)
    #: 这一轮是不是"主人本人"在说话。None = 从 contact_id 推断（保持老测试
    #: 与老调用点零改动）；QQ 群里的主人仍然 is_owner=True，但 is_group=True
    #: 会让 owner_only 工具不可见 —— 群里的输出会直接飞到别人屏幕上。
    is_owner: Optional[bool] = None
    is_group: bool = False
    #: 本轮允许的 danger 档位。None = 不额外限制（正常聊天）；后台任务用
    #: ("safe",) 或 ("safe","confirm")，destructive 永远不出现。
    allowed_dangers: Optional[tuple] = None

    def get(self, key: str, default: Any = None) -> Any:
        return self.extras.get(key, default)

    def owner_ok(self) -> bool:
        """owner_only 工具能不能出现在这一轮。桌面/主人私聊 = True；群 = False。"""
        owner = (bool(self.is_owner) if self.is_owner is not None
                 else str(self.contact_id or "").startswith("owner:"))
        group = bool(self.is_group) or str(self.contact_id or "").startswith("qq:group:")
        return owner and not group


Handler = Callable[[Dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolSpec:
    """一个工具的全部对外信息（模型看到的 + 执行器需要的）。"""

    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Handler
    danger: str = DANGER_SAFE
    group: str = GROUP_QQ
    # 哪些入口可以用它。`chat` = 桌面主对话；`qq` = QQ 回复链路。
    # 分开是因为两边能拿到的东西不同：QQ 侧没有 chat_view、也没有主人确认弹窗。
    entries: tuple = ("chat", "qq")
    #: 只在主人本人、且不在群里时出现/执行。computer 组和 post_qzone 用。
    owner_only: bool = False
    #: 单个工具的硬时限（秒）。0 = 按分组自动取（`GROUP_TIMEOUTS`）。个别工具
    #: 确实要跑很久时自己声明，别去改全局数 —— 那会把别的工具一起放宽。
    timeout: float = 0.0

    def validate(self) -> None:
        """注册时自检。写错的规格在这里就炸，绝不带进生产。

        这不是洁癖：工具 schema 一旦畸形，模型每次调用都会收到一条
        "invalid schema" 的 400，而那条 400 藏在一次正常对话后面，没人会去查。
        """
        if not _NAME_RE.match(self.name or ""):
            raise ValueError(
                f"工具名不合法: {self.name!r}（要小写字母开头、只含 a-z0-9_、2-48 字符）")
        if not isinstance(self.description, str) or len(self.description.strip()) < _MIN_DESC_LEN:
            raise ValueError(
                f"工具 {self.name} 的描述太短（<{_MIN_DESC_LEN} 字）：模型只能靠描述选工具")
        if self.danger not in DANGERS:
            raise ValueError(f"工具 {self.name} 的 danger={self.danger!r} 不在 {DANGERS}")
        if not callable(self.handler):
            raise ValueError(f"工具 {self.name} 的 handler 不可调用")
        if not (inspect.iscoroutinefunction(self.handler)
                or inspect.iscoroutinefunction(getattr(self.handler, "__call__", None))):
            raise ValueError(f"工具 {self.name} 的 handler 必须是 async（同步调用会卡住事件循环）")
        self._validate_parameters()

    def _validate_parameters(self) -> None:
        params = self.parameters
        if not isinstance(params, dict):
            raise ValueError(f"工具 {self.name} 的 parameters 必须是 dict")
        if params.get("type") != "object":
            raise ValueError(
                f"工具 {self.name} 的 parameters.type 必须是 'object'"
                f"（拿到的是 {params.get('type')!r}）")

        props = params.get("properties", {})
        if not isinstance(props, dict):
            raise ValueError(f"工具 {self.name} 的 properties 必须是 dict")

        required = params.get("required", [])
        if not isinstance(required, list):
            raise ValueError(f"工具 {self.name} 的 required 必须是 list")
        missing = [key for key in required if key not in props]
        if missing:
            raise ValueError(
                f"工具 {self.name} 的 required 里有未声明的参数: {missing}")

        # 每个参数都得有类型和说明。没有 description 的参数，模型只能猜 ——
        # 猜错的代价是一次失败调用 + 一轮白跑的往返。
        for key, spec in props.items():
            if not isinstance(spec, dict):
                raise ValueError(f"工具 {self.name} 的参数 {key} 必须是 dict")
            if "type" not in spec:
                raise ValueError(f"工具 {self.name} 的参数 {key} 缺 type")
            if not str(spec.get("description") or "").strip():
                raise ValueError(f"工具 {self.name} 的参数 {key} 缺 description")

        schema_errors = _schema_errors(params)
        if schema_errors:
            raise ValueError(
                f"工具 {self.name} 的 parameters 不是合法 JSON Schema: {schema_errors}")

    def to_openai_schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _schema_errors(schema: Dict[str, Any]) -> str:
    """用 jsonschema 校验 schema 本身；没装就返回空串（软依赖）。"""
    try:
        from jsonschema import Draft202012Validator  # type: ignore
    except Exception:  # noqa: BLE001 - 缺包不该让整个工具层不可用
        return ""
    try:
        Draft202012Validator.check_schema(schema)
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    return ""


def validate_args(spec: ToolSpec, args: Dict[str, Any]) -> Optional[str]:
    """校验一次调用的参数。返回 None 表示通过，否则返回给模型看的错误。

    错误文案要能直接改对：说清"哪个字段、期望什么、拿到什么"。
    模型看不到堆栈，只说"参数错误"它只会把同样的东西再发一遍。
    """
    if not isinstance(args, dict):
        return f"参数必须是对象，拿到的是 {type(args).__name__}"

    try:
        from jsonschema import Draft202012Validator  # type: ignore
    except Exception:  # noqa: BLE001
        missing = [k for k in spec.parameters.get("required", []) if k not in args]
        return f"缺少必填参数: {missing}" if missing else None

    validator = Draft202012Validator(spec.parameters)
    problems = sorted(validator.iter_errors(args), key=lambda e: list(e.path))
    if not problems:
        return None
    first = problems[0]
    where = ".".join(str(p) for p in first.path) or "(根)"
    return f"参数不合法（{where}）：{first.message}"


class ToolRegistry:
    """工具名 → 规格。刻意做成显式注册而不是扫描装饰器：

    扫描式注册（import 时自动登记）在测试里会串味——某个用例 import 了
    一个工具模块，另一个用例的注册表里就多出一个工具，两边看到的世界
    不一样。显式登记让"她有哪些工具"是一个能一眼读完的东西。
    """

    def __init__(self) -> None:
        self._specs: Dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> ToolSpec:
        spec.validate()
        if spec.name in self._specs:
            raise ValueError(f"工具名重复: {spec.name}")
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._specs.get(name)

    def names(self) -> List[str]:
        return sorted(self._specs)

    def specs(self) -> List[ToolSpec]:
        return [self._specs[n] for n in self.names()]

    def subset(self, *, groups: Iterable[str] = None,
               entry: Optional[str] = None,
               owner_only_ok: bool = True,
               allowed_dangers: Optional[Iterable[str]] = None,
               exclude: Optional[Iterable[str]] = None) -> List[ToolSpec]:
        """按分组 / 入口 / 主人限定裁一批工具出来。

        入口裁剪不是小事：给她一个"发 QQ 消息"的工具却在桌面聊天里用，
        等于绕过 outbox 的审核闸（`send_message` 最终也必须走 outbox）。
        `owner_only_ok=False` 时 owner_only 工具**从 schema 里消失**，不是
        被拒——模型看不见就不会去试，也省一轮失败往返。
        """
        allowed_groups = set(groups) if groups is not None else None
        allowed_dangers = set(allowed_dangers) if allowed_dangers is not None else None
        excluded = set(exclude or ())
        out: List[ToolSpec] = []
        for spec in self.specs():
            if spec.name in excluded:
                continue
            if allowed_groups is not None and spec.group not in allowed_groups:
                continue
            if entry is not None and entry not in spec.entries:
                continue
            if spec.owner_only and not owner_only_ok:
                continue
            if allowed_dangers is not None and spec.danger not in allowed_dangers:
                continue
            out.append(spec)
        return out

    def openai_schemas(self, *, groups: Iterable[str] = None,
                       entry: Optional[str] = None,
                       owner_only_ok: bool = True,
                       allowed_dangers: Optional[Iterable[str]] = None,
                       exclude: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        return [s.to_openai_schema()
                for s in self.subset(groups=groups, entry=entry,
                                     owner_only_ok=owner_only_ok,
                                     allowed_dangers=allowed_dangers,
                                     exclude=exclude)]


# ── 分组开关 ──────────────────────────────────────────────────


def enabled_groups() -> tuple:
    """她能看见哪些工具组。

    优先级：**显式 `PURESIS_TOOLS` > settings.tools（effective） > 默认**。
    `PURESIS_TOOLS` 语义：空 = 默认（qq+memory+web），`all` = 全开，
    `none` = 全关，否则按逗号分隔的组名。

    默认不含 computer 不是保守，是责任划分：computer 组能读写整台机器，
    它该是主人**亲手打开**的开关，而不是升级后自动多出来的权限。
    """
    env = os.environ.get("PURESIS_TOOLS")
    if env is not None:
        raw = env.strip().lower()
        if raw in ("", "1", "on", "true"):
            return _DEFAULT_GROUPS
        if raw in ("none", "0", "off", "false"):
            return ()
        if raw == "all":
            return (GROUP_QQ, GROUP_MEMORY, GROUP_COMPUTER, GROUP_WEB)
        return tuple(p.strip() for p in raw.split(",") if p.strip())
    if _EFFECTIVE_GROUPS is not None:
        return tuple(_EFFECTIVE_GROUPS)
    return _DEFAULT_GROUPS


def tools_enabled() -> bool:
    return bool(enabled_groups())


# ── 危险闸 ────────────────────────────────────────────────────


def _danger_gate(spec: "ToolSpec", ctx: "ToolContext") -> str:
    """危险工具的执行闸。返回空串 = 放行，否则返回给模型看的原因。

    **为什么必须有这一道**：`danger` 一开始只是个标签，`execute()` 从没读过它 ——
    也就是说 `computer_shell` 登记成 destructive 之后，照样能裸跑任意命令。
    标签不落到行为上，比没有标签更糟：它让人以为已经有防护了。

    三档：
      safe        永远放行。
      confirm     默认放行。这些都是**主人自己要求的动作**（建提醒、改签名、
                  记一条事实），可逆、且不做反而让她显得阳奉阴违。
      destructive 默认**拒绝**，直到主人明确打开 `PURESIS_TOOL_ALLOW`。
                  跑命令 / 写文件 / 执行代码，一次手滑就是真实损失，
                  而"升级后自动获得"是最不该发生的授权。

    `ctx.extras["tool_confirm"]` 可以挂一个回调（GUI 弹窗用）：给了就以它为准。
    回调只接收 ToolSpec，返回 bool。抛异常按"没同意"处理 —— 闸门坏了要关门。
    """
    if ctx.allowed_dangers is not None \
            and spec.danger not in set(ctx.allowed_dangers):
        return (f"{spec.name} 在当前上下文不可用（本轮只允许 "
                f"{'、'.join(sorted(set(ctx.allowed_dangers)))} 级工具）。"
                f"别换工具硬凑，直接说明这件事需要主人来。")

    if spec.danger == DANGER_SAFE:
        return ""

    hook = ctx.get("tool_confirm")
    if callable(hook):
        try:
            ok = hook(spec)
            if inspect.isawaitable(ok):
                # 这里不能 await（execute 只在外面等 handler），异步钩子按拒绝处理，
                # 免得"以为问过了其实没问"。
                logger.warning("tool_confirm 回调是异步的，按未确认处理")
                return f"{spec.name} 需要主人确认，但确认回调是异步的，没法在这里等。"
            if not bool(ok):
                return (f"主人这次没同意执行 {spec.name}。别绕路重试，"
                        f"直接告诉主人你没做，并说明你想做什么。")
            return ""
        except Exception as exc:  # noqa: BLE001 - 闸门抛错就关门
            logger.warning("tool_confirm 回调失败: %s", exc)
            return f"{spec.name} 的确认失败（{exc}），这次没执行。"

    env = os.environ.get("PURESIS_TOOL_ALLOW")
    if env is not None:
        raw = env.strip().lower()
        if raw in ("all", "1", "on", "true", "yes"):
            return ""
        if raw not in ("", "none", "0", "off", "false"):
            allowed = {p.strip() for p in raw.split(",") if p.strip()}
            if spec.danger in allowed or spec.group in allowed:
                return ""
    elif _EFFECTIVE_ALLOW:
        return ""

    if spec.danger == DANGER_DESTRUCTIVE:
        return (f"{spec.name} 会真的动主人的电脑，而主人还没打开允许开关。"
                f"别换个工具硬凑 —— 直接告诉主人：要在设置里打开「允许她操作电脑」"
                f"（环境变量 PURESIS_TOOL_ALLOW=all）之后才能做。")
    return ""


# ── 审计 ──────────────────────────────────────────────────────

_AUDIT_MAX_TEXT = 400

#: 审计落点覆盖。`None` = 生产默认（`data_root()/tools`）；测试 fixture 用
#: `set_audit_dir(tmp_path)` 钉到临时目录，防止用例把假工具写进用户真实台账。
_AUDIT_DIR: Optional[Path] = None


def set_audit_dir(path) -> None:
    """覆盖审计目录（传 None 恢复生产默认）。测试与脚本用。"""
    global _AUDIT_DIR
    _AUDIT_DIR = Path(path) if path is not None else None


def audit_dir() -> Path:
    """审计目录。显式环境变量 > `set_audit_dir()` > 生产默认。"""
    raw = (os.environ.get("PURESIS_AUDIT_DIR") or "").strip()
    if raw:
        return Path(raw)
    if _AUDIT_DIR is not None:
        return Path(_AUDIT_DIR)
    from ..utils.path_utils import data_root
    return data_root() / "tools"


def _audit_path() -> Path:
    return audit_dir() / "audit.jsonl"


def _clip(value: Any, limit: int = _AUDIT_MAX_TEXT) -> Any:
    """参数留痕但别把整份文件内容抄进日志。

    截断而不是脱敏：事后要能认出"这是哪次调用"，不需要看到全文。
    """
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + f"…(+{len(value) - limit})"
    if isinstance(value, dict):
        return {k: _clip(v, limit) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple)):
        return [_clip(v, limit) for v in list(value)[:40]]
    return value


def audit(record: Dict[str, Any]) -> None:
    """追加一行审计。**失败不抛**——审计写不进去不该让一次成功的动作变成失败。"""
    try:
        path = _audit_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.debug("工具审计写入失败（不影响调用）: %s", exc)


def resolve_timeout(spec: ToolSpec) -> float:
    """这个工具该等多久：自己声明 > 分组默认 > 兜底。

    显式 `timeout=` 优先，因为只有写那个工具的人知道它真要多久；全局数只
    用来兜住"没想过这件事"的工具。
    """
    if spec.timeout and spec.timeout > 0:
        return float(spec.timeout)
    return GROUP_TIMEOUTS.get(spec.group, DEFAULT_TIMEOUT)


async def _invoke(spec: ToolSpec, args: Dict[str, Any],
                  ctx: ToolContext) -> ToolResult:
    """跑 handler，把**工具自己**的异常在这里收掉。

    收在这里而不是外层，是为了让 `wait_for` 抛出的 `TimeoutError` 只可能来自
    "真的到点了" —— 否则 `socket.timeout` 之类也是 `TimeoutError`，日志里就分
    不清"她卡住了"和"对端服务器慢"，那是事后排查最要命的歧义。

    `CancelledError` 是 `BaseException` 的子类，不会被这里吞掉，所以外层取消
    仍然穿透得出去。
    """
    try:
        result = await spec.handler(dict(args or {}), ctx)
    except Exception as exc:  # noqa: BLE001 - 工具失败不该带崩整轮
        logger.warning("工具 %s 执行失败: %s", spec.name, exc, exc_info=True)
        return ToolResult.fail(f"{type(exc).__name__}: {exc}")
    if not isinstance(result, ToolResult):
        return ToolResult.done(str(result))
    return result


async def execute(spec: ToolSpec, args: Dict[str, Any],
                  ctx: ToolContext) -> ToolResult:
    """跑一个工具：校验参数 → 执行（带时限）→ 留痕。

    **异常在这里收口**：工具内部抛什么都不能把调用方（主对话）带崩 ——
    一次工具失败最多让这一轮回答少一个事实，不该让整条回复消失。

    **时限的真实边界**：`wait_for` 掐得断的是 await 点。如果 handler 自己在
    async 函数里跑了同步阻塞代码（`time.sleep`、`requests.get`、读一个大文件），
    它占着事件循环，这条闸给不了保证 —— 那种写法要在工具侧改成
    `asyncio.to_thread`，不能指望这里兜。`validate()` 已经拦掉"同步 handler"，
    但拦不住"async 外壳里塞同步 IO"。
    """
    started = time.time()
    if spec.owner_only and not ctx.owner_ok():
        blocked = (f"{spec.name} 只在主人本人的私聊/桌面里可用；"
                   f"群聊和其他人的私聊里不存在这个工具。")
    else:
        blocked = _danger_gate(spec, ctx)
    problem = validate_args(spec, dict(args or {}))
    if blocked:
        # 闸门先于参数校验：参数对不对都不该驱动一次危险动作。
        result = ToolResult.fail(blocked)
    elif problem:
        result = ToolResult.fail(problem)
    else:
        timeout = resolve_timeout(spec)
        try:
            result = await asyncio.wait_for(
                _invoke(spec, args, ctx), timeout=timeout)
        except (asyncio.TimeoutError, TimeoutError):
            # 到点了。工具没做完，但这一轮必须往前走 —— 回给模型的文案要
            # 说清"没办成"和"别再原样撞一次"，否则它只会再调一遍。
            logger.warning("工具 %s 超时（%.0fs）被掐断", spec.name, timeout)
            result = ToolResult.fail(
                f"{spec.name} 跑了 {timeout:.0f} 秒还没回来，已经掐断。这件事这一轮"
                f"没做成 —— 别原样再调一次，换个参数或换个办法；"
                f"实在不行就直接告诉主人没办成。",
                timeout=True,
            )
        except Exception as exc:  # noqa: BLE001 - 详见下方注释
            logger.warning("工具 %s 执行失败: %s", spec.name, exc, exc_info=True)
            result = ToolResult.fail(f"{type(exc).__name__}: {exc}")

    audit({
        "at": datetime.now().isoformat(timespec="seconds"),
        "persona": ctx.persona_name,
        "contact": ctx.contact_id,
        "tool": spec.name,
        "danger": spec.danger,
        "args": _clip(dict(args or {})),
        "ok": result.ok,
        # 超时和"工具自己报失败"在台账里必须分得开：前者是闸门替你止损（该
        # 调时限或改工具实现），后者是事情真做不成（该看工具逻辑）。混在一起
        # 的话，一次超时会被读成"工具有 bug"，方向就带偏了。
        "timeout": bool(result.data.get("timeout")),
        "ms": int((time.time() - started) * 1000),
        # 敏感结果（KB 段落/群历史/技能正文/任务结果）由工具给摘要；
        # 没给才退回正文前 200 字。
        "text": _clip(result.audit_text or result.text, 200),
        "future_task_id": str(ctx.get("future_task_id") or ""),
        "future_task_run_id": str(ctx.get("future_task_run_id") or ""),
    })
    return result


# ── 默认注册表 ────────────────────────────────────────────────


def build_registry() -> ToolRegistry:
    """装配全部内建工具。分组与入口在 spec 里写死，不在这里二次过滤。"""
    from . import (  # 延迟 import 防循环
        builtin_daily, builtin_fun, builtin_future_task, builtin_games,
        builtin_group, builtin_life, builtin_memory, builtin_qq,
        builtin_qzone, builtin_reminder, builtin_skills, builtin_web)

    reg = ToolRegistry()
    modules = [builtin_qq, builtin_group, builtin_qzone, builtin_memory,
               builtin_reminder, builtin_skills, builtin_future_task,
               builtin_web,
               # 手里有活：算数/换算/运势/塔罗/冷笑话/古诗这一批纯本地小工具。
               # 归 qq 组 —— 它们的全部价值都在群聊里现挂现用，私聊和
               # 未来任务里出现只会白占工具表预算。
               builtin_fun,
               # 小游戏：带跨轮状态的（猜数字/炸弹/接龙/wordle/21点）。
               # 状态按群隔离、30 分钟过期，进程重启即清空。
               builtin_games,
               # 生活琐事：引用/汇率/番茄钟/转盘。一次调用给一个确定结果，
               # 不碰主人的隐私存储，所以不归 memory 组。
               builtin_life,
               # 过日子：备忘/账本/生日/签到。和上面那组的区别是这四个
               # **要落盘、跨会话记着**；life 那四个是当场算完就完。
               builtin_daily]
    groups = enabled_groups()
    if GROUP_COMPUTER in groups:
        from . import builtin_comfy, builtin_dsh, computer
        modules.append(computer)
        # dsh 归 computer 组而不单开一组：它同样"能真的动这台机器"，
        # 分成两个开关只会让人以为关掉一个就等于关了手。
        modules.append(builtin_dsh)
        # ComfyUI 同理 —— 出图/出视频也是"动这台机器"（占的是显卡）。
        modules.append(builtin_comfy)
    for module in modules:
        module.register_into(reg)
    return reg


_REGISTRY: Optional[ToolRegistry] = None


def registry() -> ToolRegistry:
    """进程级单例。测试要干净的表就自己 `build_registry()`。"""
    global _REGISTRY
    if _REGISTRY is None:
        _REGISTRY = build_registry()
    return _REGISTRY
