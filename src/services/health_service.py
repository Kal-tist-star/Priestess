# -*- coding: utf-8 -*-
"""健康自检（交付 2026-10-24）—— 把"程序到底哪儿没接上"变成一眼能看的清单。

为什么要有这个：这个仓里最贵的一类 bug 是**静默失效**。备份连挂五个月、
QQ 桥整条链的日志一条不落盘、"重新生成"发的是字面量 —— 它们没有一条
崩溃、门禁全绿照样坏。崩溃会喊，静默不会；能验的只有"主动去问一遍"。

三条设计约束（都是被现实验证过的）：

1. **不抛异常**。自检本身炸掉就等于没有自检，所以每一项单独 try，
   炸了就记成"检查失败: …"这一条，其余项继续跑。
2. **不阻塞 UI**。逐项跑在天光下可能要几秒（模型目录、数据库 integrity
   检查），GUI 侧必须放进后台线程，结果用信号回来。
3. **不动数据**。这里只读不写 —— 除了 `fix` 类动作，而那种必须由人点。

口径分三档：`ok` / `warn`（能跑但退化）/ `bad`（真坏了，等于功能没了）。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from ..utils.atomic_json import load_json_or
from ..utils.path_utils import data_root

OK = "ok"
WARN = "warn"
BAD = "bad"

# 三档的展示顺序：坏的在最上面，人能先看见要处理的
_SEVERITY_ORDER = {BAD: 0, WARN: 1, OK: 2}

# 端口探测的超时(秒)。详见 `_port_open()` 的注释 —— 这个值不是随便定的。
_PROBE_TIMEOUT = 0.25


def _port_open(host: str, port: int, timeout: float = _PROBE_TIMEOUT) -> bool:
    """本地端口有没有人在听。

    **为什么不用 `socket.create_connection`**：本机实测(2026-10-24, Win11)
    对 `127.0.0.1` 上一个没人听的端口, TCP 会先走 SYN 重试再回 RST, 所以
    `connect_ex` 要**整整耗满 timeout** 才返回 10035 —— 9881 和 6700 各一次，
    打开健康页就白等 1.2s(实测 0.619s + 0.602s)。而 psutil 直接读系统的监听
    表，0.001s 出结果。

    健康自检的第一条约束是"不阻塞"，一秒多的空等直接违背它。psutil 已经是
    运行期依赖(主窗口也在用)，所以优先走它；拿不到再退回 socket 探测。
    """
    if not host:
        return False
    try:
        import psutil
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status != psutil.CONN_LISTEN:
                continue
            laddr = getattr(conn, "laddr", None)
            if laddr is not None and laddr.port == int(port):
                return True
        return False
    except Exception:
        pass                    # psutil 不可用/被沙箱挡住 —— 退回下面的探测
    try:
        import socket
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except Exception:
        return False


@dataclass
class CheckItem:
    """一项检查结果。`detail` 给人看，`fix` 是可选的一键动作名（GUI 侧翻译）。"""

    key: str
    title: str
    status: str
    detail: str = ""
    fix: Optional[str] = None


#: 阻断级检查（批次 4）：这些项 BAD = 不满足"无人值守自动发"的前提。
#: database 坏=聊天不可用；backup 停摆=最静默的史册事故（挂过五个月）；
#: api_key 失效=生成全瘫。其余检查（模型/ffmpeg/qq/disk…）是 ADVISORY：
#: 降级体验但不危险。
BLOCKING_KEYS = frozenset({"db", "backup", "api"})


@dataclass
class Report:
    items: List[CheckItem] = field(default_factory=list)
    elapsed_ms: int = 0

    @property
    def blocking(self) -> List[CheckItem]:
        """阻断级 BAD 项。非空 = 自动放行（L1/L2）不该继续。"""
        return [i for i in self.items
                if i.status == BAD and i.key in BLOCKING_KEYS]

    def count(self, status: str) -> int:
        return sum(1 for i in self.items if i.status == status)

    def sorted_items(self) -> List[CheckItem]:
        """坏的在前，同档内保持注册顺序（表头那几项是常用的，别乱动）。"""
        return sorted(self.items, key=lambda i: _SEVERITY_ORDER.get(i.status, 9))

    def headline(self) -> str:
        return (f"❌ {self.count(BAD)} · ⚠️ {self.count(WARN)} · "
                f"✅ {self.count(OK)}  ·  {self.elapsed_ms} ms")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "items": [vars(i) for i in self.items],
            "elapsed_ms": self.elapsed_ms,
        }


class HealthCheckService:
    """跑一组检查。所有依赖都是可注入的，默认从真实配置取。"""

    def __init__(self, *, storage=None, outbox=None, root: Path = None,
                 settings: Dict[str, Any] = None):
        self._storage = storage
        self._outbox = outbox
        self._root = Path(root) if root is not None else None
        self._backup_root = self._root / "data" / "backups" if self._root is not None else None
        self._settings = settings
        # 注册顺序 = 展示顺序（同档内）
        self._checks: List[Callable[[Report], None]] = [
            self._check_database,
            self._check_backup,
            self._check_prompt_budget,
            self._check_outbox,
            self._check_logging,
            self._check_api_key,
            self._check_voice,
            self._check_models,
            self._check_ffmpeg,
            self._check_qq,
            self._check_qq_receive,
            self._check_disk,
        ]

    @property
    def storage(self):
        """给面板的「一键备份」用。公开属性而不是让人去摸 `_storage`。"""
        return self._storage

    @property
    def outbox(self):
        """给面板的「重新排队」用。"""
        return self._outbox

    # ── 跑 ──────────────────────────────────────────────────

    def run(self) -> Report:
        started = datetime.now()
        report = Report()
        for fn in self._checks:
            try:
                fn(report)
            except Exception as exc:  # noqa: BLE001 —— 自检自己绝不能炸
                report.items.append(CheckItem(
                    key=getattr(fn, "__name__", "unknown"),
                    title=getattr(fn, "__name__", "unknown"),
                    status=BAD,
                    detail=f"检查本身失败: {type(exc).__name__}: {exc}",
                ))
        report.elapsed_ms = int(
            (datetime.now() - started).total_seconds() * 1000)
        return report

    # ── 各项 ────────────────────────────────────────────────

    def _add(self, report, key, title, status, detail="", fix=None):
        report.items.append(CheckItem(key=key, title=title, status=status,
                                      detail=detail, fix=fix))

    def _check_database(self, report: Report):
        """库能不能读、表全不全、有没有被 WAL 卡住。"""
        if self._storage is None:
            self._add(report, "db", "数据库", WARN, "未接入存储服务")
            return
        info = self._storage.check_integrity()
        size_mb = info.get("size_mb") or 0
        if not info.get("ok"):
            self._add(report, "db", "数据库", BAD,
                      "；".join(info.get("issues") or ["完整性检查未通过"]),
                      fix="db_repair")
            return
        # 顺便报一下规模：库突然变空（比如误连了新库）要看得出来
        self._add(report, "db", "数据库", OK,
                  f"完整性通过 · {size_mb:.2f} MB · "
                  f"{len(info.get('tables') or [])} 张表")

    def _check_backup(self, report: Report):
        """自动备份是这仓里挂过最久的静默失效（五个月），必须盯。"""
        from ..utils.path_utils import data_root
        backup_dir = self._backup_root or data_root() / "backups"
        latest = backup_dir / "chats.db"
        if not latest.is_file():
            self._add(report, "backup", "自动备份", BAD,
                      "从未备份过（data/backups/chats.db 不存在）", fix="backup_now")
            return
        try:
            import sqlite3
            from contextlib import closing
            from .storage_service import StorageService
            with closing(sqlite3.connect(latest.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                StorageService._validate_snapshot(conn)
            age_days = (datetime.now()
                        - datetime.fromtimestamp(latest.stat().st_mtime)).days
        except (OSError, sqlite3.Error, ValueError):
            self._add(report, "backup", "自动备份", BAD, "数据库备份校验失败", fix="backup_now")
            return
        if age_days >= 14:
            self._add(report, "backup", "自动备份", BAD,
                      f"最新备份是 {age_days} 天前 —— 备份机制可能又停了",
                      fix="backup_now")
        elif age_days >= 7:
            self._add(report, "backup", "自动备份", WARN,
                      f"最新备份是 {age_days} 天前", fix="backup_now")
        else:
            size_kb = latest.stat().st_size / 1024
            self._add(report, "backup", "自动备份", OK,
                      f"{age_days} 天前 · {size_kb:.0f} KB")

    def _check_prompt_budget(self, report: Report):
        """最近一轮系统提示装配：P0+P1 多大、配饰有没有被裁（批次 0-1）。

        读 data/cache/prompt_audit.json（PromptBuilder 每轮滚动记录，
        见 services/prompt_audit_store.py）。有裁剪不算 BAD —— 裁剪是
        设计内行为且 builder 已打 WARNING；但面板必须让人看见
        "哪一段这一轮没有到达模型"（2026-10-24 银狼记忆事故的教训：
        静默的裁剪等于没裁给）。
        """
        from .prompt_audit_store import latest as latest_audit
        entry = latest_audit()
        if entry is None:
            self._add(report, "prompt", "提示装配", WARN,
                      "尚无装配记录（刚启动或还没聊过天）")
            return
        dropped = entry.get("dropped_p2") or []
        head = (f"[{entry.get('persona')}] P0+P1≈{entry.get('p0p1_tokens')}tok"
                f" / 预算{entry.get('effective_budget')}")
        if dropped:
            names = ", ".join(
                f"{d.get('name')}({d.get('tokens')}tok)" for d in dropped)
            self._add(report, "prompt", "提示装配", WARN,
                      f"{head}，配饰被裁: {names} —— 这些内容该轮没有到达模型")
        else:
            self._add(report, "prompt", "提示装配", OK,
                      f"{head}，配饰全部在场")

    def _check_outbox(self, report: Report):
        """发不出去的话积在这儿。压太久必须有人看见。"""
        if self._outbox is None:
            self._add(report, "outbox", "出站队列", WARN, "未接出站队列")
            return
        tally = self._outbox.summary()
        stuck = (tally.get("failed", 0) + tally.get("stale", 0)
                 + tally.get("approved", 0) + tally.get("sending", 0))
        oldest = self._outbox.oldest_unsent()
        age = (oldest or {}).get("age_hours")

        if stuck == 0:
            self._add(report, "outbox", "出站队列", OK,
                      f"无积压 · 已发 {tally.get('sent', 0)} 条")
            return
        parts = [f"待发 {tally.get('approved', 0)}",
                 f"失败 {tally.get('failed', 0)}",
                 f"过期 {tally.get('stale', 0)}"]
        if tally.get("sending", 0):
            parts.append(f"卡在发送中 {tally['sending']}")
        detail = " · ".join(parts)
        if age is not None:
            detail += f" · 最老 {age} 小时"
        if tally.get("failed", 0) or tally.get("sending", 0) or (age or 0) >= 48:
            self._add(report, "outbox", "出站队列", BAD, detail, fix="requeue")
        else:
            self._add(report, "outbox", "出站队列", WARN, detail, fix="requeue")

    def _check_logging(self, report: Report):
        """logger 树断链会让整条链的 INFO 静默消失 —— 这里验"真能落盘"。

        判据是**文件 handler 在不在 `src` 树上**（不是 root 上）。断链的
        原因就是 `logging.getLogger("src.services.xxx")` 找不到 handler。
        """
        import logging
        src_logger = logging.getLogger("src")
        handlers = [h for h in src_logger.handlers
                    if isinstance(h, logging.FileHandler)]
        if not handlers:
            self._add(report, "logging", "日志落盘", WARN,
                      "src.* 模块没有文件 handler —— 这些模块的日志只会打到控制台")
            return
        log_dir = self._resolve_root() / "logs"
        files = sorted(log_dir.glob("*.log")) if log_dir.is_dir() else []
        if not files:
            self._add(report, "logging", "日志落盘", WARN, "尚未产生日志文件")
            return
        latest = max(files, key=lambda p: p.stat().st_mtime)
        size_kb = latest.stat().st_size / 1024
        self._add(report, "logging", "日志落盘", OK,
                  f"{latest.name} · {size_kb:.0f} KB · src.* 已接通")

    def _check_api_key(self, report: Report):
        """没有 key 就等于不能说话 —— 这是最硬的一条。"""
        from ..models.config import _ENV_API_KEYS

        cfg = self._settings_body()
        api = (cfg.get("api") or {}) if isinstance(cfg, dict) else {}
        provider = str(api.get("default_provider") or api.get("provider") or "claude").strip().lower()
        if provider == "local":
            model = (cfg.get("local") or {}).get("model_path")
            ready = bool(model and Path(model).is_file())
            self._add(report, "api", "大模型 API", OK if ready else BAD,
                      "本地模型已配置" if ready else "本地聊天模型文件不可用",
                      fix=None if ready else "open_settings")
            return
        key = next((value for name in _ENV_API_KEYS.get(provider, ())
                    if (value := os.environ.get(name, "").strip())), "")
        saved_key = api.get(f"{provider}_api_key")
        if not key and isinstance(saved_key, str):
            key = saved_key.strip()
        if not key:
            self._add(report, "api", "大模型 API", BAD,
                      f"provider={provider} 但没有可用的 API key", fix="open_settings")
        else:
            # 注意：这里**不打真请求** —— 健康页点开就烧钱是不对的。
            self._add(report, "api", "大模型 API", OK,
                      f"provider={provider} · key 已配置（{len(key)} 字符）")

    def _check_voice(self, report: Report):
        """语音是可选增强：连不上只降级，不影响对话。"""
        cfg = self._settings_body()
        base = str((cfg.get("voice") or {}).get("gpt_sovits_api_base")
                   or "http://127.0.0.1:9881")
        from urllib.parse import urlparse
        parsed = urlparse(base)
        reachable = _port_open(parsed.hostname or "127.0.0.1",
                               parsed.port or 9881)
        if reachable:
            self._add(report, "voice", "语音服务", OK, f"GPT-SoVITS 可达 {base}")
        else:
            self._add(report, "voice", "语音服务", WARN,
                      f"GPT-SoVITS 不可达 {base} —— 语音回退文字，对话不受影响")

    def _check_models(self, report: Report):
        """语义记忆模型：缺了就降级纯词法（能搜，但同义说法搜不到）。"""
        from .semantic_memory import _model_dir

        if os.environ.get("PURESIS_SEMANTIC", "1") != "1":
            self._add(report, "model", "语义模型", WARN, "语义检索已关闭，当前使用词法检索")
            return
        path = Path(_model_dir(self._resolve_root()))
        if any(path.glob("*.safetensors")) or any(path.glob("pytorch_model*.bin")):
            self._add(report, "model", "语义模型", OK, str(path))
        else:
            self._add(report, "model", "语义模型", WARN,
                      "未找到 BGE-M3 —— 语义检索降级纯词法")

    def _check_ffmpeg(self, report: Report):
        """语音播放/音频处理依赖它。没有不至于崩，但语音体验打折。"""
        found = shutil.which("ffmpeg")
        if not found:
            for candidate in ("_internal/ffmpeg.exe", "ffmpeg.exe"):
                path = self._resolve_root() / candidate
                if path.exists():
                    found = str(path)
                    break
        if found:
            self._add(report, "ffmpeg", "ffmpeg", OK, str(found))
        else:
            self._add(report, "ffmpeg", "ffmpeg", WARN,
                      "未找到 —— 语音播放/音频处理不可用")

    def _check_qq(self, report: Report):
        """QQ 桥没连上时，出站会全部堆在 approved —— 必须有单独一条说明。"""
        cfg = self._settings_body()
        enabled = bool((cfg.get("qq") or {}).get("enabled"))
        if not enabled:
            self._add(report, "qq", "QQ 桥", OK, "未启用（不影响主对话）")
            return
        reachable = _port_open("127.0.0.1", 6700)
        if reachable:
            self._add(report, "qq", "QQ 桥", OK, "NapCat 已连接 127.0.0.1:6700")
        else:
            self._add(report, "qq", "QQ 桥", WARN,
                      "已启用但 NapCat 未连接 —— 出站消息会堆在待发队列")

    def _check_qq_receive(self, report: Report):
        """「连着但不健康」这一形态的可视化 —— 日志告警之外的产品面。

        WS 不断、端口在听，但 NapCat 收不到 QQ 数据（心跳停流/自评 bad）——
        `_check_qq` 的端口探测看不见这种坏。快照由桥进程（core 无头或 GUI
        回退）周期写进自己的 state 文件，这边读文件：不新开 IPC 通道。

        记录停更本身也是信号：桥进程没在跑，或版本太老没这块 —— 如实说。
        """
        cfg = self._settings_body()
        if not bool((cfg.get("qq") or {}).get("enabled")):
            return          # 桥未启用时 `_check_qq` 那行已经说明了，不重复占行
        newest: Dict[str, Any] = {}
        try:
            memories = data_root() / "memories"
            if memories.is_dir():
                for path in memories.glob("*_bridge_state.json"):
                    snap = (load_json_or(str(path), {}) or {}).get(
                        "receive_health")
                    if isinstance(snap, dict) and snap.get("at"):
                        if not newest or str(snap["at"]) > str(newest["at"]):
                            newest = snap
        except Exception:   # noqa: BLE001 —— 读不到就当没有记录，别炸自检
            newest = {}
        if not newest:
            self._add(report, "qq_receive", "QQ 接收链路", WARN,
                      "桥已启用但没有接收健康记录 —— 桥进程没在跑或从未连上"
                      "（细看日志里 check_receive_health 相关行）")
            return
        try:
            age_s = (datetime.now()
                     - datetime.fromisoformat(str(newest["at"]))).total_seconds()
        except ValueError:
            self._add(report, "qq_receive", "QQ 接收链路", WARN,
                      f"健康记录时间戳读不懂（{newest.get('at')!r}）—— 手改过？")
            return
        if age_s > 600:
            self._add(report, "qq_receive", "QQ 接收链路", WARN,
                      f"健康记录已 {int(age_s // 60)} 分钟没更新 —— 桥进程多半"
                      "没在跑（core/GUI 没开，或 NapCat 挂了带走了它）")
            return
        if newest.get("degraded"):
            self._add(report, "qq_receive", "QQ 接收链路", WARN,
                      str(newest.get("hint") or "接收链路自评不健康"))
            return
        ago = newest.get("last_packet_ago_s")
        ago_txt = (f"，最后数据帧 {ago:.0f} 秒前"
                   if isinstance(ago, (int, float)) else "")
        self._add(report, "qq_receive", "QQ 接收链路", OK,
                  f"心跳在流、上游自评正常{ago_txt}")

    def _check_disk(self, report: Report):
        """库和日志都在这个盘上，写不进去就全线崩。"""
        root = self._resolve_root()
        try:
            usage = shutil.disk_usage(str(root))
            free_gb = usage.free / (1024 ** 3)
        except OSError as exc:
            self._add(report, "disk", "磁盘空间", WARN, f"读不到: {exc}")
            return
        if free_gb < 1:
            self._add(report, "disk", "磁盘空间", BAD,
                      f"仅剩 {free_gb:.2f} GB —— 数据库写入会失败")
        elif free_gb < 5:
            self._add(report, "disk", "磁盘空间", WARN, f"仅剩 {free_gb:.1f} GB")
        else:
            self._add(report, "disk", "磁盘空间", OK, f"可用 {free_gb:.1f} GB")

    # ── 依赖解析 ────────────────────────────────────────────

    def _resolve_root(self) -> Path:
        if self._root is not None:
            return self._root
        try:
            from ..utils.path_utils import project_root
            self._root = Path(project_root())
        except Exception:
            self._root = Path(os.getcwd())
        return self._root

    def _settings_body(self) -> Dict[str, Any]:
        """配置对象不一定是 dict（可能是 Config 模型），两种都吃。"""
        if self._settings is not None:
            body = self._settings
        else:
            try:
                from ..models.config import ConfigManager
                body = load_json_or(ConfigManager._resolve_config_path(), {})
            except Exception:
                return {}
        if isinstance(body, dict):
            return body
        for attr in ("_data", "data", "to_dict"):
            value = getattr(body, attr, None)
            if callable(value):
                try:
                    value = value()
                except Exception:
                    continue
            if isinstance(value, dict):
                return value
        # Config 对象：逐个 __dict__ 里可能的 dataclass 子树
        try:
            return {
                "api": getattr(body, "api", {}) or {},
                "voice": getattr(body, "voice", {}) or {},
                "qq": getattr(body, "qq", {}) or {},
            }
        except Exception:
            return {}
