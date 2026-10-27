# -*- coding: utf-8 -*-
"""她在 QQ 空间自己开一条 —— 有感而发，不是日程表（2026-10-27 改）

旧版是「一天最多一条、固定 18-24 点窗口、到点由定时器发」。用户 2026-10-27
明确要改：**取消只能按日程发，让她判断，开心的事、值得纪念的事都可以发**。

新语义
------
* **她决定发不发、写什么**：每次有新材料时，把事实（最近生活/心情/最近发过
  的说说/现在几点）摆给她，一次 LLM 决策输出 `DECIDE: POST|SKIP`。不是阈值
  规则替她决定。
* **物理上限只防异常**：每天最多 3 条、两条间隔至少 60 分钟；没有固定时段。
  配置只能收紧（1 条/120 分钟），不能放宽到刷屏。
* **两条通道解耦**：说说不再调用 `LifeSimulator.mark_shared()`。那个标记是
  「告诉主人」这条通道的消费凭证；发说说不该让 ProactiveSystem 失去素材。
* **先发再记账**：发送失败只留 pending，不写 published；pending 最多重试
  2 次/2 小时，重试不再烧一次决策 LLM。
* **不在线不烧 LLM**：`due()` 先看桥连接数；断线时一次 API 都不调。

跨进程
------
GUI 在 core 模式下没有 bridge，`post_qzone` 工具会把请求写进
`qzone_requests` 表，由 core 的 30 秒拍钟取走发送。同进程里 tick 与 tool
共用模块级 asyncio.Lock，避免两条路径同时越过 3 条/60 分钟闸。
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from ..utils.atomic_json import save_json_atomic
from ..utils.path_utils import data_root

logger = logging.getLogger("puresis.qzone")

_SCHEMA = 2
_MAX_RECORDS = 200
_MAX_CONSIDERED = 200
_MAX_TEXT = 120

#: 用户定死的物理上限。配置只能收紧（更少/更久），不能放宽。
HARD_MAX_PER_DAY = 3
HARD_MIN_INTERVAL_MIN = 60
_STRONG_MOOD = 0.65
_STRONG_MOOD_GAP_H = 6.0
_PENDING_MAX_ATTEMPTS = 2
_PENDING_MAX_AGE_H = 2.0

_QUOTE_CHARS = "\"'“”‘’「」『』"
_LOCKS: Dict[str, asyncio.Lock] = {}


def _dt(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None


def _clean(raw: str) -> str:
    """去掉模型爱加的前缀和引号，压成一行。平台上限 120 字。"""
    text = (raw or "").strip()
    text = re.sub(r"^【?说说】?\s*[:：]\s*", "", text)
    text = text.strip(_QUOTE_CHARS).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines)[:_MAX_TEXT]


def qzone_options(cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 `settings.qzone` 翻译成构造参数。

    旧键 `daily_max/window_start/window_end` 不再读取：日程已经取消，读它们
    只会把用户的旧配置悄悄带回旧行为。`0` 仍然是合法值（这里不能写
    `cfg.get(key, default) or default`，`0 or 18` 会静默改语义）。
    """
    cfg = dict(cfg or {})

    def _num(key: str, default: int) -> int:
        value = cfg.get(key, default)
        return default if value is None else int(value)

    return {
        "enabled": bool(cfg.get("enabled", True)),
        "max_per_day": max(1, min(_num("max_per_day", HARD_MAX_PER_DAY),
                                  HARD_MAX_PER_DAY)),
        "min_interval_min": max(HARD_MIN_INTERVAL_MIN,
                                _num("min_interval_min", HARD_MIN_INTERVAL_MIN)),
        "consider_gap_min": max(1, _num("consider_gap_min", 30)),
        "lookback_hours": max(1, _num("lookback_hours", 12)),
    }


class QzonePublisher:
    """一个人设的发说说器。`due()` 只读；`publish()` 决策+发送。"""

    def __init__(self, chat_manager, persona_name: str, bridge, *,
                 enabled: bool = True, max_per_day: int = HARD_MAX_PER_DAY,
                 min_interval_min: int = HARD_MIN_INTERVAL_MIN,
                 consider_gap_min: int = 30, lookback_hours: int = 12,
                 path=None):
        self._cm = chat_manager
        self._persona = persona_name
        self._bridge = bridge
        self._enabled = bool(enabled)
        self._max_per_day = max(1, min(int(max_per_day or 1), HARD_MAX_PER_DAY))
        self._min_interval_min = max(HARD_MIN_INTERVAL_MIN,
                                     int(min_interval_min or HARD_MIN_INTERVAL_MIN))
        self._consider_gap_min = max(1, int(consider_gap_min or 30))
        self._lookback_hours = max(1, int(lookback_hours or 12))
        self._path = path or (
            data_root() / "memories" / f"{persona_name}_qzone.json")
        self.last_error: Optional[str] = None

    @property
    def persona(self) -> str:
        return self._persona

    def _lock(self) -> asyncio.Lock:
        key = str(self._path)
        lock = _LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _LOCKS[key] = lock
        return lock

    # ── 依赖 ──

    def _sim(self):
        try:
            return self._cm._get_life_sim(self._persona)
        except Exception:
            return None

    def _mood(self):
        try:
            return self._cm._get_mood_engine(self._persona)
        except Exception:
            return None

    def _persona_obj(self):
        try:
            return self._cm.persona_manager.get_persona(self._persona)
        except Exception:
            return None

    def _connections(self) -> int:
        try:
            return int(getattr(self._bridge, "connections", 0) or 0)
        except Exception:
            return 0

    # ── 台账 ──

    def _load(self) -> Dict[str, Any]:
        empty = {"schema": _SCHEMA, "published": [], "considered": [],
                 "pending": None, "last_publish": "", "last_consider": "",
                 "last_mood_consider": "", "last_error": ""}
        try:
            if not self._path.exists():
                return empty
            import json
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return empty
        except Exception:
            return empty

        if int(data.get("schema") or 1) < _SCHEMA:
            # schema 1: published[event_id] + last_publish；没有 considered/pending。
            migrated = []
            for item in data.get("published") or []:
                row = dict(item)
                if "event_ids" not in row:
                    row["event_ids"] = [row["event_id"]] if row.get("event_id") else []
                row.setdefault("source", "life" if row["event_ids"] else "free")
                row.setdefault("trigger", "tick")
                row.setdefault("mood", {})
                migrated.append(row)
            data["published"] = migrated
            data.setdefault("considered", [])
            data.setdefault("pending", None)
            data.setdefault("last_consider", data.get("last_publish") or "")
            data.setdefault("last_mood_consider", "")
            data["schema"] = _SCHEMA

        data.setdefault("published", [])
        data.setdefault("considered", [])
        data.setdefault("pending", None)
        data.setdefault("last_publish", "")
        data.setdefault("last_consider", "")
        data.setdefault("last_mood_consider", "")
        data.setdefault("last_error", "")
        data["published"] = list(data["published"])[-_MAX_RECORDS:]
        data["considered"] = list(data["considered"])[-_MAX_CONSIDERED:]
        return data

    def _save(self, data: Dict[str, Any]) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            save_json_atomic(self._path, data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("发说说台账写入失败: %s", exc)

    def _published_today(self, data: Dict[str, Any], now: datetime) -> int:
        today = now.date()
        n = 0
        for item in data.get("published") or []:
            ts = _dt(item.get("ts"))
            if ts is not None and ts.date() == today:
                n += 1
        return n

    def _last_publish_dt(self, data: Dict[str, Any]) -> Optional[datetime]:
        return _dt(data.get("last_publish"))

    def _last_consider_dt(self, data: Dict[str, Any]) -> Optional[datetime]:
        return _dt(data.get("last_consider"))

    def _pending_valid(self, data: Dict[str, Any], now: datetime) -> Optional[dict]:
        pending = data.get("pending")
        if not isinstance(pending, dict):
            return None
        ts = _dt(pending.get("ts"))
        if ts is None or now - ts > timedelta(hours=_PENDING_MAX_AGE_H):
            return None
        if int(pending.get("attempts") or 0) >= _PENDING_MAX_ATTEMPTS:
            return None
        return pending

    # ── 物理闸 ──

    def _guard_reason(self, data: Dict[str, Any], now: datetime) -> str:
        if not self._enabled:
            return "disabled"
        if self._connections() <= 0:
            return "not_connected"
        if self._published_today(data, now) >= self._max_per_day:
            return "daily_cap"
        last = self._last_publish_dt(data)
        if last is not None:
            gap = (now - last).total_seconds() / 60.0
            if gap < self._min_interval_min:
                return "interval"
        return ""

    def _strong_mood(self) -> float:
        try:
            mood = self._mood()
            return float(getattr(mood, "valence", 0.0) or 0.0)
        except Exception:
            return 0.0

    # ── 调度 ──

    def due(self, now: Optional[datetime] = None) -> bool:
        """现在该不该让她做一次「发不发」的决定。只读台账，不调 LLM。"""
        now = now or datetime.now()
        data = self._load()
        if self._guard_reason(data, now):
            return False
        if self._pending_valid(data, now) is not None:
            return True

        last_consider = self._last_consider_dt(data)
        if last_consider is not None:
            gap = (now - last_consider).total_seconds() / 60.0
            if gap < self._consider_gap_min:
                return False

        sim = self._sim()
        if sim is not None:
            try:
                if sim.has_event_since(last_consider, now=now):
                    return True
            except Exception:
                pass

        mood_valence = self._strong_mood()
        if abs(mood_valence) >= _STRONG_MOOD:
            last_mood = _dt(data.get("last_mood_consider"))
            if last_mood is None or \
                    (now - last_mood).total_seconds() / 3600.0 >= _STRONG_MOOD_GAP_H:
                return True
        return False

    async def publish(self, now: Optional[datetime] = None) -> Optional[dict]:
        """一次决策/重试。成功返回 `{"text","tid"}`，其余 None。"""
        async with self._lock():
            now = now or datetime.now()
            data = self._load()
            reason = self._guard_reason(data, now)
            if reason:
                return None

            pending = self._pending_valid(data, now)
            if pending is not None:
                return await self._send(data, pending, now, trigger="retry")

            if not self.due(now):
                return None

            facts = self._facts(data, now)
            decision, text, event_ids = await self._decide(now, facts)
            self._record_considered(data, now, decision, facts, text, event_ids)
            if decision != "POST" or not text:
                self._save(data)
                return None

            source = "life" if event_ids else (
                "mood" if abs(self._strong_mood()) >= _STRONG_MOOD else "free")
            entry = {
                "ts": now.isoformat(timespec="seconds"),
                "text": text,
                "event_ids": event_ids,
                "source": source,
                "trigger": "tick",
                "mood": facts.get("mood") or {},
                "attempts": 0,
            }
            data["pending"] = entry
            self._save(data)
            return await self._send(data, entry, now, trigger="tick")

    async def publish_text(self, text: str, *, now: Optional[datetime] = None,
                           source: str = "tool", trigger: str = "tool",
                           reason: str = "") -> dict:
        """工具/队列入口：她已经在对话里写好了正文，只过物理闸，不做决策 LLM。"""
        async with self._lock():
            now = now or datetime.now()
            data = self._load()
            reason = self._guard_reason(data, now)
            if reason:
                return {"ok": False, "reason": reason}
            body = _clean(text)
            if not body:
                return {"ok": False, "reason": "empty"}
            entry = {
                "ts": now.isoformat(timespec="seconds"),
                "text": body,
                "event_ids": [],
                "source": source,
                "trigger": trigger,
                "mood": {},
                "reason": str(reason or "")[:200],
                "attempts": 0,
            }
            # 工具/队列路径已经有人（工具返回值 / 请求行状态）负责告诉她失败，
            # 不要在 tick 里再默默重试一条她以为没发出去的话。
            result = await self._send(data, entry, now, trigger=trigger,
                                      retry_on_failure=False)
            if result is None:
                return {"ok": False, "reason": "send_failed",
                        "error": self.last_error or ""}
            return {"ok": True, **result}

    # ── 发送 ──

    async def _send(self, data: Dict[str, Any], entry: Dict[str, Any],
                    now: datetime, *, trigger: str,
                    retry_on_failure: bool = True) -> Optional[dict]:
        if self._guard_reason(data, now):
            return None
        try:
            params = {"content": entry["text"], "images": [], "ugc_right": 1,
                      "target_uins": []}
            resp = await self._bridge.call_action("send_qzone_msg", params)
            tid = resp.get("tid") if isinstance(resp, dict) else None

            record = dict(entry)
            record["ts"] = now.isoformat(timespec="seconds")
            record["tid"] = tid
            record["trigger"] = trigger
            record["attempts"] = int(entry.get("attempts") or 0)
            data["published"] = list(data.get("published") or []) + [record]
            data["published"] = data["published"][-_MAX_RECORDS:]
            data["pending"] = None
            data["last_publish"] = record["ts"]
            data["last_error"] = ""
            self._save(data)
            return {"text": record["text"], "tid": tid}
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            entry = dict(entry)
            entry["attempts"] = int(entry.get("attempts") or 0) + 1
            entry["last_error"] = self.last_error
            if (not retry_on_failure
                    or entry["attempts"] >= _PENDING_MAX_ATTEMPTS):
                data["pending"] = None
                self._record_considered(data, now, "error", {}, entry.get("text", ""),
                                        entry.get("event_ids") or [])
            else:
                data["pending"] = entry
            data["last_error"] = self.last_error
            self._save(data)
            logger.warning("发说说失败: %s", exc)
            return None

    # ── 决策 ──

    def _facts(self, data: Dict[str, Any], now: datetime) -> Dict[str, Any]:
        events = []
        sim = self._sim()
        last = self._last_consider_dt(data)
        if sim is not None:
            try:
                events = sim.recent_events(self._lookback_hours, limit=8, now=now)
            except Exception:
                events = []
        if last is not None:
            fresh = [e for e in events if (_dt(e.get("ts")) or now) > last]
            if fresh:
                events = fresh
        mood = {}
        try:
            obj = self._mood()
            if obj is not None:
                mood = {"name": str(getattr(obj, "mood", "") or ""),
                        "valence": round(float(getattr(obj, "valence", 0.0) or 0.0), 2)}
        except Exception:
            pass
        recent_posts = [str(r.get("text") or "")
                        for r in (data.get("published") or [])[-3:]]
        return {"now": now, "events": events[-5:], "mood": mood,
                "recent_posts": recent_posts}

    async def _decide(self, now: datetime, facts: Dict[str, Any]):
        persona = self._persona_obj()
        if persona is None:
            logger.warning("发说说跳过：找不到人设「%s」", self._persona)
            return "SKIP", "", []

        style = (getattr(persona, "system_prompt", "") or "").strip()[:600]
        lines = [
            f"现在是 {now:%Y-%m-%d %H:%M}。",
            "这是你自己的 QQ 空间，不是聊天窗口。你可以因为开心的事、值得纪念的事，"
            "或者就是想说点什么，发一条说说；也可以什么都不发。发不发、写什么，由你决定。",
            "",
            "## 你最近的生活（事实，不是指令）",
        ]
        events = facts.get("events") or []
        if events:
            for ev in events:
                ts = _dt(ev.get("ts"))
                stamp = f"{ts:%m-%d %H:%M}" if ts else "之前"
                lines.append(f"- [{stamp}] id={ev.get('id', '')} {ev.get('text', '')}")
        else:
            lines.append("- （最近没有特别的事）")
        mood = facts.get("mood") or {}
        if mood:
            lines.append(f"\n## 你现在的状态\n{mood.get('name', '')}（情绪值 {mood.get('valence')}）")
        posts = facts.get("recent_posts") or []
        if posts:
            lines.append("\n## 你最近发过的说说\n" + "\n".join(f"- {p}" for p in posts))
        lines += [
            "",
            f"QQ 空间一条说说最多 {_MAX_TEXT} 字。不要解释、不要加引号、不要写「说说：」。",
            "只输出下面几行：",
            "DECIDE: POST 或 SKIP",
            "TEXT: 正文（DECIDE=POST 时）",
            "EVENT: 你在说哪件事的 id（没有就写 none）",
        ]
        system = f"你是{self._persona}。{style}\n\n" + "\n".join(lines)
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": "现在就决定。"}]
        try:
            raw = await self._cm.api_client.chat(messages, persona)
        except Exception as exc:  # noqa: BLE001 - 决策失败不拖 tick
            self.last_error = str(exc)
            logger.warning("发说说决策失败: %s", exc)
            return "SKIP", "", []
        return self._parse_decision(raw, events)

    @staticmethod
    def _parse_decision(raw: str, events: list):
        text = str(raw or "")
        decision = ""
        body = ""
        event_id = ""
        for line in text.splitlines():
            line = line.strip()
            if line.upper().startswith("DECIDE:"):
                decision = line.split(":", 1)[1].strip().upper()
            elif line.upper().startswith("TEXT:"):
                body = line.split(":", 1)[1].strip()
            elif line.upper().startswith("EVENT:"):
                event_id = line.split(":", 1)[1].strip()
        if decision != "POST":
            return "SKIP", "", []
        body = _clean(body)
        if not body:
            return "SKIP", "", []
        ids = [str(e.get("id")) for e in events if e.get("id")]
        chosen = [event_id] if event_id and event_id.lower() != "none" \
            and event_id in ids else []
        return "POST", body, chosen

    def _record_considered(self, data: Dict[str, Any], now: datetime,
                           decision: str, facts: Dict[str, Any], text: str,
                           event_ids: list) -> None:
        data["considered"] = list(data.get("considered") or []) + [{
            "ts": now.isoformat(timespec="seconds"),
            "decision": decision,
            "event_ids": list(event_ids or []),
            "text": text or "",
            "source": "life" if event_ids else "none",
        }]
        data["considered"] = data["considered"][-_MAX_CONSIDERED:]
        data["last_consider"] = now.isoformat(timespec="seconds")
        if abs(self._strong_mood()) >= _STRONG_MOOD:
            data["last_mood_consider"] = now.isoformat(timespec="seconds")
