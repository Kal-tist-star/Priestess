# -*- coding: utf-8 -*-
"""工具权限 —— 主人授权落到"她能看见什么"（2026-10-27）

为什么不是只读环境变量
----------------------
`PURESIS_TOOLS` / `PURESIS_TOOL_ALLOW` 是进程级开关，GUI 通过
`subprocess.Popen` 拉起 core 时 core 继承的是**启动那一刻**的环境。
主人在设置页点"允许她操作电脑"之后，已经跑着的 core 收不到；要生效只能
重启，或者去改系统环境变量 —— 两种都不像"设置"。

所以权限的**真相**放在 `config/settings.json` 的 `tools` 段，环境变量保留为
最高优先级覆盖（测试/无头启动/排障用）。core 每 5 分钟看一次 settings 的
mtime，变了就重新应用，不用重启。

为什么要有 `owner_only`
-----------------------
`computer` 组能读写整台机器。把它打开之后，**群里的任何人都不能看见这些
工具**，连主人在群里说话也不行 —— 群里输出会直接飞到别人屏幕上。主人限定
是工具表层的过滤（`ToolRegistry.subset`），不是 prompt 里劝一句。

安全默认
--------
* 没有 `tools` 段 → `qq + memory + web`，destructive 全拒（与今天一致）。
* 非法/未知组名 → 丢掉；`groups` 显式空列表 → 全关（主人可以主动关死）。
* 干净包在 `scripts/build.py` 里强制去掉 computer 与 allow_destructive。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_GROUPS: Tuple[str, ...] = ("qq", "memory", "web")
VALID_GROUPS: Tuple[str, ...] = ("qq", "memory", "computer", "web")

_SCHEMA = 1
_mtime_cache: Dict[str, int] = {}


@dataclass(frozen=True)
class ToolPermissions:
    groups: Tuple[str, ...] = DEFAULT_GROUPS
    allow_destructive: bool = False
    source: str = "default"
    granted_at: str = ""
    granted_by: str = ""
    reason: str = ""

    def has(self, group: str) -> bool:
        return group in self.groups


def _clean_groups(raw: Any) -> Optional[Tuple[str, ...]]:
    """None = 没给（走默认）；空元组 = 显式关死。未知组名丢弃。"""
    if raw is None:
        return None
    if isinstance(raw, str):
        raw = [p.strip() for p in raw.split(",")]
    if not isinstance(raw, (list, tuple, set)):
        return None
    out = []
    for item in raw:
        name = str(item).strip().lower()
        if name in VALID_GROUPS and name not in out:
            out.append(name)
    return tuple(out)


def normalize_tools_config(raw: Any) -> ToolPermissions:
    """把 settings.tools 的任意形状收敛成 ToolPermissions。"""
    if not isinstance(raw, dict):
        return ToolPermissions()
    groups = _clean_groups(raw.get("groups"))
    if groups is None:
        groups = DEFAULT_GROUPS
    allow = bool(raw.get("allow_destructive", False))
    # 显式空 groups 时 allow 没有意义；保留 true 也不会让任何工具出现，
    # 但会让下一次加组时"悄悄带着 destructive 授权"——所以清掉。
    if not groups:
        allow = False
    return ToolPermissions(
        groups=tuple(groups),
        allow_destructive=allow,
        source="config",
        granted_at=str(raw.get("granted_at") or ""),
        granted_by=str(raw.get("granted_by") or ""),
        reason=str(raw.get("reason") or ""),
    )


def _raw_from(cm) -> Dict[str, Any]:
    if cm is None:
        return {}
    try:
        raw = cm.get("tools", {})
        return dict(raw) if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001 - 读配置坏了走安全默认
        return {}


def load_permissions(cm) -> ToolPermissions:
    return normalize_tools_config(_raw_from(cm))


def _env_groups_set() -> bool:
    return os.environ.get("PURESIS_TOOLS") is not None


def _env_allow_set() -> bool:
    return os.environ.get("PURESIS_TOOL_ALLOW") is not None


def apply_permissions(perm: ToolPermissions) -> ToolPermissions:
    """把权限写进 tools.spec 的进程内 effective 状态，并丢掉旧注册表。"""
    from ..tools import spec as tools_spec

    tools_spec._EFFECTIVE_GROUPS = tuple(perm.groups)  # type: ignore[attr-defined]
    tools_spec._EFFECTIVE_ALLOW = bool(perm.allow_destructive)  # type: ignore[attr-defined]
    tools_spec._REGISTRY = None  # type: ignore[attr-defined]
    return perm


def apply_from_config(cm) -> ToolPermissions:
    """应用 settings.tools；**显式 env 优先**，对应那一项不动。"""
    perm = load_permissions(cm)
    if not _env_groups_set():
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_GROUPS = tuple(perm.groups)  # type: ignore[attr-defined]
    if not _env_allow_set():
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_ALLOW = bool(perm.allow_destructive)  # type: ignore[attr-defined]
    from ..tools import spec as tools_spec
    tools_spec._REGISTRY = None  # type: ignore[attr-defined]
    return perm


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def grant_computer_access(cm, reason: str = "") -> ToolPermissions:
    """主人授权：computer 组 + destructive 放行。写盘并立即生效。"""
    if cm is None:
        return apply_permissions(ToolPermissions(groups=VALID_GROUPS,
                                                allow_destructive=True,
                                                source="owner",
                                                granted_at=_now_iso(),
                                                granted_by="owner",
                                                reason=reason))
    raw = _raw_from(cm)
    groups = list(_clean_groups(raw.get("groups")) or DEFAULT_GROUPS)
    if "computer" not in groups:
        groups.append("computer")
    raw.update({
        "schema": _SCHEMA,
        "groups": groups,
        "allow_destructive": True,
        "granted_at": _now_iso(),
        "granted_by": "owner",
        "reason": reason or str(raw.get("reason") or ""),
    })
    cm.set("tools", raw)
    return apply_permissions(normalize_tools_config(raw))


def revoke_computer_access(cm) -> ToolPermissions:
    """撤销：移出 computer 组并清掉 destructive 授权（不留潜伏授权）。"""
    if cm is None:
        return apply_permissions(ToolPermissions())
    raw = _raw_from(cm)
    groups = [g for g in (_clean_groups(raw.get("groups")) or DEFAULT_GROUPS)
              if g != "computer"]
    raw.update({
        "schema": _SCHEMA,
        "groups": groups,
        "allow_destructive": False,
        "granted_at": "",
        "granted_by": "",
        "reason": "",
    })
    cm.set("tools", raw)
    return apply_permissions(normalize_tools_config(raw))


def _settings_path(cm) -> Optional[Path]:
    if cm is None:
        return None
    try:
        path = getattr(cm, "_writeable_config_path", None) or getattr(cm, "config_path", None)
        return Path(str(path)) if path else None
    except Exception:  # noqa: BLE001
        return None


def refresh_from_disk(cm) -> Optional[ToolPermissions]:
    """settings.json 变了就重新应用。返回新权限；没变返回 None。

    直接读文件而不是 `cm.reload()`：core 的 ConfigManager 在启动时拿的是一份
    快照，reload 会顺带重新解析 API key 等无关状态；这里只需要 `tools` 段。
    读到什么就同步回 `cm.config.tools`，保证同进程后续 `cm.get("tools")` 不旧。
    """
    path = _settings_path(cm)
    if path is None:
        return None
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    key = str(path)
    if _mtime_cache.get(key) == mtime:
        return None
    _mtime_cache[key] = mtime
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 半截写入/坏 JSON 不拖 core
        logger.debug("权限刷新读配置失败（保持旧值）: %s", exc)
        return None
    raw = data.get("tools") if isinstance(data, dict) else None
    raw = dict(raw) if isinstance(raw, dict) else {}
    try:
        cm.config.tools = dict(raw)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    perm = normalize_tools_config(raw)
    if _env_groups_set():
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_GROUPS = None  # type: ignore[attr-defined]
    else:
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_GROUPS = tuple(perm.groups)  # type: ignore[attr-defined]
    if _env_allow_set():
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_ALLOW = None  # type: ignore[attr-defined]
    else:
        from ..tools import spec as tools_spec
        tools_spec._EFFECTIVE_ALLOW = bool(perm.allow_destructive)  # type: ignore[attr-defined]
    from ..tools import spec as tools_spec
    tools_spec._REGISTRY = None  # type: ignore[attr-defined]
    return perm
