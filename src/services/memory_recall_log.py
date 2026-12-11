# -*- coding: utf-8 -*-
"""S9：每轮记忆检索的决策日志（JSONL，一行一轮）

为什么单独落一份而不是只写 reply_evidence：
- `reply_evidence` 只在发完消息后的证据面板里看得见，**排查"她为什么没想起
  这件事"时根本没在同一个页面**；
- prompt_budget 的 audit 只记"注入了多少字"，不记"挡了哪条、因为什么"。

日志永不弄坏检索：所有异常吞掉（最坏是没日志，不是崩一轮回复）。
轮转：单文件超 5MB 挪成 `.jsonl.1`（只留一代，排障够用）。

读：`python scripts/memory_recall.py --tail 20`
"""
import json
import os
from datetime import datetime
from pathlib import Path

_MAX_BYTES = 5 * 1024 * 1024


def recall_log_path() -> Path:
    """日志路径；`PURESIS_LOG_DIR` 可覆盖（测试/沙箱用）。"""
    return Path(os.environ.get("PURESIS_LOG_DIR") or "logs") / "memory_recall.jsonl"


def log_recall(persona: str, trace: dict, path=None) -> None:
    """落一行检索决策。`trace` 来自 HybridMemoryRetriever.retrieve_with_trace。"""
    try:
        p = Path(path) if path else recall_log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > _MAX_BYTES:
            p.replace(p.with_name(p.name + ".1"))
        rec = {"ts": datetime.now().isoformat(timespec="seconds"),
               "persona": persona}
        rec.update(trace or {})
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass  # 日志永不弄坏检索
