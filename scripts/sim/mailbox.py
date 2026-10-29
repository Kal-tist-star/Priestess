# -*- coding: utf-8 -*-
"""JSONL 邮箱 —— driver 进程与编排会话之间唯一的 IPC（2026-10-29 批次 1）

为什么是文件而不是 socket：编排会话（ZCode 定时任务）是**另一个进程**，
每条消息要经它中继两次（她 → 编排 → 模拟用户 → 编排 → 她）。用 socket 就得
管端口、管重连、管半开连接；用文件则天然可重放、可事后取证、可人肉 debug。

幂等契约（计划书 §8「driver 进程生命周期」）：
  * 每条记录都带 `seq`（单调递增，从 1 开始）；
  * 读侧按 seq 建索引，**同一 seq 重读不重放** —— 编排会话中途死掉重启后，
    它会把 out.jsonl 从头读一遍，已答过的 call 直接跳过；
  * 写入用追加 + flush，不留 `.tmp` 半截文件（JSONL 一行一条，坏行跳过）。

两个文件：
  out.jsonl   driver → 编排。`{"seq", "kind": "call", "provider", "max_tokens",
              "messages": [...], "system_chars", "ts"}`
  in.jsonl    编排 → driver。`{"seq", "kind": "reply", "content": "...", "ts"}`
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional


class Mailbox:
    """一个目录 + 两条 JSONL 流。所有方法都返回"已落盘之后"的状态。"""

    def __init__(self, box_dir: Path | str):
        self.dir = Path(box_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.out_path = self.dir / "out.jsonl"
        self.in_path = self.dir / "in.jsonl"
        self.transcript_path = self.dir / "transcript.jsonl"
        self._replies: Dict[int, str] = {}
        self._seen_lines = {"in": 0, "out": 0}

    # ── 底层读写 ────────────────────────────────────────────────
    def _append(self, path: Path, obj: dict) -> None:
        line = json.dumps(obj, ensure_ascii=False)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            try:
                os.fsync(f.fileno())      # 编排会话可能随时来读，别留在缓冲里
            except OSError:
                pass

    def _read_new(self, path: Path, tag: str) -> List[dict]:
        """读上次之后新追加的行（坏行跳过，不让一条残缺记录卡死整场）。"""
        if not path.exists():
            return []
        out: List[dict] = []
        with open(path, "r", encoding="utf-8") as f:
            for i, raw in enumerate(f):
                if i < self._seen_lines[tag]:
                    continue
                self._seen_lines[tag] = i + 1
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
        return out

    # ── 出站：driver 请求一次"她的大脑" ────────────────────────
    def publish_call(self, seq: int, *, provider: str, max_tokens: int,
                     messages: List[dict], system_prompt: str) -> None:
        self._append(self.out_path, {
            "seq": seq,
            "kind": "call",
            "provider": provider,
            "max_tokens": max_tokens,
            "system_chars": len(system_prompt or ""),
            "messages": messages,
            "ts": time.time(),
        })

    # ── 入站：编排给的回复 ────────────────────────────────────
    def _pump(self) -> None:
        for obj in self._read_new(self.in_path, "in"):
            seq = obj.get("seq")
            if isinstance(seq, int) and obj.get("content") is not None:
                self._replies.setdefault(seq, str(obj["content"]))

    def wait_reply(self, seq: int, timeout: float) -> Optional[str]:
        """阻塞到 seq 有回复或超时。返回 None 表示超时（driver 会记一条 error）。"""
        deadline = time.monotonic() + timeout
        if seq in self._replies:
            return self._replies[seq]
        while time.monotonic() < deadline:
            self._pump()
            if seq in self._replies:
                return self._replies[seq]
            time.sleep(0.2)
        return None

    # ── 取证：每轮一行 ────────────────────────────────────────
    def transcript(self, **row) -> None:
        self._append(self.transcript_path, {"ts": time.time(), **row})
