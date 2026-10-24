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
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic

logger = logging.getLogger(__name__)

_CAP = 200          # 滚动保留条数
_DIR: Optional[Path] = None  # 测试注入点；None = 每次现算

_SCHEMA = 1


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
    }
    try:
        entries = load_entries()
        entries.append(entry)
        if len(entries) > _CAP:
            entries = entries[-_CAP:]
        _dir().mkdir(parents=True, exist_ok=True)
        save_json_atomic(_path(), {"schema": _SCHEMA, "entries": entries})
    except Exception as exc:  # noqa: BLE001 —— 台账失败不许影响聊天主链
        logger.warning("prompt 装配台账落盘失败（不影响聊天）: %s", exc)
    return entry
