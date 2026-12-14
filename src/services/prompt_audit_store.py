# -*- coding: utf-8 -*-
"""prompt 装配台账 —— 每轮一条，滚动保留最近 N 条。

为什么需要
----------
`PromptBuilder` 的 WARNING 只在**裁剪发生**的那一刻出现；"最近每一轮
装配得健不健康"（P0+P1 多大、配饰有没有被裁）需要一个能被**事后查询**
的地方 —— 健康面板读它，排查"她昨天为什么像失忆"时也读它。

设计口径
--------
· 每轮 `record_prompt_audit()` 追加一条 + 原子落盘（`save_json_atomic`，
  半截 JSON 的教训见 atomic_json 模块 docstring）；
· 滚动上限 `_CAP` 条，旧的先丢（台账是"最近状态"，不是审计日志——
  审计有 logs/）；
· **落盘失败绝不影响聊天**：调用方包在 try/except 里，本模块自身也不再抛。
· 测试注入：`prompt_audit_store._dir = tmp_path`（全仓 MemoryService
  同款口径，见 state 文档）。
"""

from __future__ import annotations

import logging
from threading import RLock
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic

logger = logging.getLogger(__name__)

_CAP = 200          # 滚动保留条数
_DIR: Optional[Path] = None  # 测试注入点；None = 每次现算

_SCHEMA = 2
_LOCK = RLock()


def _dir() -> Path:
    global _DIR
    if _DIR is None:
        from ..utils.path_utils import data_root
        _DIR = Path(data_root()) / "cache"
    return _DIR


def _path() -> Path:
    return _dir() / "prompt_audit.json"


def load_entries() -> List[Dict[str, Any]]:
    """读全量台账（文件缺失/损坏 → 空表，绝不抛）。"""
    data = load_json_or(_path(), {"schema": _SCHEMA, "entries": []})
    entries = data.get("entries") or []
    return entries if isinstance(entries, list) else []


def latest() -> Optional[Dict[str, Any]]:
    """最近一条装配记录；从没装配过 → None。"""
    entries = load_entries()
    return entries[-1] if entries else None


def record_prompt_audit(persona: str, audit: Dict[str, Any],
                        now: Optional[datetime] = None) -> Dict[str, Any]:
    """把一轮装配事实追加进台账并原子落盘。

    Args:
        persona: 人设名。
        audit: `PromptBuilder.build(audit=...)` 填出来的那个 dict。
        now: 仅测试注入。

    Returns:
        实际入库的条目（含时间戳）。任何异常都吞掉只留 WARNING ——
        台账是观测件，观测件坏了不许影响被观测的东西。
    """
    entry = {
        "ts": (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S"),
        "persona": persona,
        "p0p1_tokens": audit.get("p0p1_tokens"),
        "effective_budget": audit.get("effective_budget"),
        "total_tokens": audit.get("total_tokens"),
        "dropped_p2": [
            {"name": n, "tokens": t} for n, t in (audit.get("dropped_p2") or [])
        ],
        "included_p2": list(audit.get("included_p2") or []),
        "turn_id": audit.get("turn_id"),
        "context_window": audit.get("context_window"),
        "non_memory_p0p1_tokens": audit.get("non_memory_p0p1_tokens"),
        "section_tokens": dict(audit.get("section_tokens") or {}),
        "memory_budget": audit.get("memory_budget", 0),
        "memory_tokens": audit.get("memory_tokens", 0),
        "memory_share": ((audit.get("memory_tokens") or 0) / audit["total_tokens"]
                         if audit.get("total_tokens") else 0),
        "core_tokens": audit.get("core_tokens", 0),
        "profile_tokens": audit.get("profile_tokens", 0),
        "dropped_memory": list(audit.get("dropped_memory") or []),
        "memory_injected_ids": list(audit.get("memory_injected_ids") or []),
        "memory_hit_ids": list(audit.get("memory_hit_ids") or []),
    }
    try:
        with _LOCK:
            entries = load_entries()
            entries.append(entry)
            if len(entries) > _CAP:
                entries = entries[-_CAP:]
            _dir().mkdir(parents=True, exist_ok=True)
            save_json_atomic(_path(), {"schema": _SCHEMA, "entries": entries})
    except Exception as exc:  # noqa: BLE001 —— 台账失败不许影响聊天主链
        logger.warning("prompt 装配台账落盘失败（不影响聊天）: %s", exc)
    return entry


def record_memory_hits(persona, turn_id, hits):
    """只更新本轮实际入账的 ID。未提及是正常情况，不能用候选填满。"""
    if not turn_id:
        return
    try:
        with _LOCK:
            entries = load_entries()
            for entry in reversed(entries):
                if entry.get("persona") != persona or entry.get("turn_id") != turn_id:
                    continue
                injected = set(entry.get("memory_injected_ids", []))
                ids = list(dict.fromkeys(hits or ()))
                if len(ids) != len(hits or ()) or not injected.issuperset(ids):
                    logger.warning("memory_usage_mismatch 人设=%s", persona)
                if ids:
                    entry["memory_hit_ids"] = [i for i in ids if i in injected]
                    save_json_atomic(_path(), {"schema": _SCHEMA, "entries": entries})
                break
    except Exception as exc:
        logger.warning("记忆命中台账写入失败: %s", exc)
