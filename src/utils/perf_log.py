# -*- coding: utf-8 -*-
"""性能观测落盘（第 1C 批）。PURESIS_PERF=1 才写，性能采集默认零 I/O。"""
import json
import os
from datetime import datetime
from pathlib import Path
from time import perf_counter

ENABLED = os.environ.get("PURESIS_PERF") == "1"


def begin_switch(how: str) -> dict | None:
    """每次点击独立计时。取消或失败时随调用栈丢弃，成功后再填目标会话。"""
    if ENABLED:
        return {"kind": "switch", "how": how, "t_click": perf_counter()}
    return None


def log_dir() -> Path:
    env = os.environ.get("PURESIS_LOG_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[2] / "logs"


def write_row(name: str, row: dict) -> bool:
    """追加一行 JSON。任何异常吞掉 —— 埋点永远不许弄坏一轮回复。"""
    if not ENABLED:
        return False
    return append_row(name, row)


def append_row(name: str, row: dict) -> bool:
    """由调用方决定采样，质量事件与可选性能采集共用写入和失败隔离。"""
    try:
        d = log_dir()
        d.mkdir(parents=True, exist_ok=True)
        rec = {"ts": datetime.now().astimezone().isoformat(timespec="seconds")}
        rec.update(row)
        with open(d / name, "a", encoding="utf-8") as fp:
            fp.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False
