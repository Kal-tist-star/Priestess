# -*- coding: utf-8 -*-
"""主人状态观察员 —— 只记账，不拍板。

设计总纲（2026-10-26 用户定调）：所有事情都由她判断。本模块是她的
「注意到的事实」账本：主人深夜刷屏了、说话开始语无伦次、连发丧气话、
她的回复很久没被回应……这些是**事实**，整理成观察块供生成语境取用。

它发不出任何消息、不触发任何行为、没有「警觉态」——要不要多问一句、
要不要找人帮忙，全部出自她的生成（G-P1 拓扑断言钉死：本模块内不存在
任何 sink/outbox 调用）。素材出处（2026-10-25 训练素材）：大肥鱼看出
主人醉酒刷屏、自己帮不上、去找群友帮忙——那一步「去找人」是她的决定，
这里只负责让她**看得见**。

纯统计、零 LLM、零 IO：这条链路每条消息都要过，成本和延迟必须是零。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional

# 观察窗口与阈值（物理参数，不是判断——判断在生成侧）
_NIGHT_START, _NIGHT_END = 22, 5      # 深夜窗口（记录用）
_WINDOW_SEC = 300.0                    # 连发窗口
_BURST_MIN = 4                         # 窗口内 ≥4 条记"刷屏"事实
_FACT_TTL_MIN = 90                     # 事实淡出：90 分钟没恶化就不再提
_NEG_STREAK_MIN = 3                    # 连续 ≥3 条负面记"情绪低"事实

_DRUNK_WORDS = ("喝醉", "醉了", "喝酒", "喝了", "干杯", "吐了", "断片",
                "爱你", "么么", "我爱你", "想你", "呜呜", "嘿嘿",
                "哈哈哈哈", "宝")
_NEG_WORDS = ("累", "烦", "难受", "丧", "想死", "不开心", "难过", "哭",
              "压力大", "失眠", "撑不住", "没意思")
_PUNCT_RE = re.compile(r"[，。！？、,.!?~…\s]")


@dataclass
class Observation:
    """一条她注意到的事实。"""

    kind: str          # burst / incoherent / night / negative / drinking / ignored
    detail: str
    at: datetime

    def as_text(self, now: datetime) -> Optional[str]:
        """淡出判定后的文本形态；过期返回 None（生成语境里不再提）。"""
        if (now - self.at) > timedelta(minutes=_FACT_TTL_MIN):
            return None
        return self.detail


class OwnerStateTracker:
    """主人私聊的观察账本。纯内存，重启归零（事实本来就是一阵一阵的）。"""

    def __init__(self, window_sec: float = _WINDOW_SEC,
                 burst_min: int = _BURST_MIN,
                 night_start: int = _NIGHT_START, night_end: int = _NIGHT_END):
        self._window = window_sec
        self._burst_min = burst_min
        self._night_start = night_start
        self._night_end = night_end
        self._times: List[datetime] = []
        self._facts: List[Observation] = []
        self._neg_streak = 0
        # 她最后一次开口（回复或主动）的时刻——"发了消息没被回应"由此起算
        self._reply_pending_since: Optional[datetime] = None
        self._last_reply_seen: Optional[datetime] = None

    # ── 入口：每条主人私聊（合并前） ─────────────────────

    def note(self, text: str, now: Optional[datetime] = None) -> None:
        """记一条主人消息。只记账，无行为、无返回判定（G-P1：决定不在这层）。"""
        now = now or datetime.now()
        text = (text or "").strip()
        self._times = [t for t in self._times
                       if (now - t).total_seconds() <= self._window]
        self._times.append(now)
        self._last_reply_seen = now
        self._reply_pending_since = None   # 主人说话了 = 她的消息被回应了
        self._neg_streak = 0 if self._positive_text(text) else (
            self._neg_streak + 1 if self._negative_text(text) else 0)

        if len(self._times) >= self._burst_min:
            self._remember("burst", f"短时间内连发了 {len(self._times)} 条消息", now)
        if self._is_night(now) and len(self._times) >= self._burst_min:
            self._remember("night", f"现在是深夜，主人在刷屏", now)
        if self._incoherent(text) and len(self._times) >= self._burst_min:
            self._remember("incoherent", "最近几条消息语无伦次", now)
        if self._mentions_drinking(text):
            self._remember("drinking", "主人提到在喝酒", now)
        if self._neg_streak >= _NEG_STREAK_MIN:
            self._remember("negative", f"主人已经连着说了 {self._neg_streak} 条丧气话", now)

    def note_reply_sent(self, now: Optional[datetime] = None) -> None:
        """她给主人发了一条消息（回复或主动）。"没被回应"计时从此起算。"""
        self._reply_pending_since = now or datetime.now()

    # ── 出口：给生成语境的观察块 ─────────────────────────

    def observations_for_prompt(self, now: Optional[datetime] = None) -> str:
        """「你注意到：……」观察块。没有未淡出的事实返回空串（整段不出现）。"""
        now = now or datetime.now()
        lines = []
        for fact in self._facts:
            txt = fact.as_text(now)
            if txt and txt not in lines:
                lines.append(txt)
        if self._reply_pending_since is not None:
            gap_min = (now - self._reply_pending_since).total_seconds() / 60
            if gap_min >= 10:
                lines.append(f"你发的消息已经 {int(gap_min)} 分钟没有回应")
        if not lines:
            return ""
        return "\n".join(f"- {ln}" for ln in lines[:5])

    def clear(self) -> None:
        """主人明显缓过来了（生成侧可用，也可不用——观察是她的自由）。"""
        self._facts = []
        self._times = []
        self._neg_streak = 0

    # ── 内部 ─────────────────────────────────────────────

    def _remember(self, kind: str, detail: str, now: datetime) -> None:
        for f in self._facts:
            if f.kind == kind and (now - f.at).total_seconds() < self._window:
                f.at = now          # 同类事实刷新时间戳，不堆叠
                f.detail = detail
                return
        self._facts.append(Observation(kind=kind, detail=detail, at=now))
        self._facts = self._facts[-8:]   # 账本上限，防长夜爆账

    def _is_night(self, now: datetime) -> bool:
        return now.hour >= self._night_start or now.hour < self._night_end

    def _incoherent(self, text: str) -> bool:
        t = text
        if not t:
            return False
        if any(w in t for w in _DRUNK_WORDS):
            return True
        clean = _PUNCT_RE.sub("", t)
        if len(clean) >= 10:
            top = max(set(clean), key=clean.count)
            if clean.count(top) / len(clean) >= 0.4:
                return True
        return len(clean) >= 40 and not _PUNCT_RE.search(t)

    def _mentions_drinking(self, text: str) -> bool:
        return any(w in text for w in ("喝醉", "醉了", "喝酒", "喝了", "干杯", "断片"))

    def _negative_text(self, text: str) -> bool:
        return any(w in text for w in _NEG_WORDS)

    def _positive_text(self, text: str) -> bool:
        return any(w in text for w in ("开心", "高兴", "没事", "好多了", "放心"))
