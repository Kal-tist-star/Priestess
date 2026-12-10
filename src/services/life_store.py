# -*- coding: utf-8 -*-
"""生活记账本 —— 备忘、账本、生日、签到（2026-12-10）

一个文件放四件事，共用一次读写。理由：这四样都是**几十到几百条**的
小数据，分开四个文件只会让"今天签到了没"这种一次对话里问三遍的问题
开三次文件。真有哪一天账本涨到几千条，再按分区拆出去。

边界
----
- **只按角色隔离**，不按联系人：账本是"她记的账"，群里谁说了一句
  "中午花了 30"记的就是同一本。要按人分开的东西（偏好、称呼）在
  `memory` 那边，别往这里塞。
- **不做提醒**。"记下来"和"到点叫你"是两件事，后者是
  `builtin_reminder`。这里只负责记着，会不会被想起来由她自己在对话里
  决定。
- **不改历史**。`done` / `del` 是软操作：删除只打标记，条目留着 ——
  "这笔账是不是我记的"比"账本干净"重要。

存储
----
``data/<data_root>/life/<persona>_life.json``，写入走 `save_json_atomic`。
读坏了（手改出语法错）不抛异常：返回空本子并在日志里留一行，否则
一个坏字符会让她的账本从此打不开。
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.utils.atomic_json import save_json_atomic
from src.utils.path_utils import data_root

logger = logging.getLogger(__name__)

SCHEMA = 1
#: 签到历史只留这么多天。留满一年只是让文件变大，没有别的用处。
CHECKIN_KEEP = 120
#: 单本最多多少条。超了拒绝新增并明说 —— 静默丢最老的一条更糟。
MAX_ITEMS = 500


def _safe(name: str) -> str:
    """角色名进文件名前先洗一遍（防 `../`）。"""
    s = re.sub(r"[^\w\u4e00-\u9fa5-]+", "_", str(name or "default"))
    return s.strip("_") or "default"


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _empty() -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "notes": [],
        "ledger": [],
        "birthdays": [],
        "checkin": {"last": "", "streak": 0, "total": 0, "days": []},
    }


class LifeStore:
    """一本生活记账本。每次操作都立刻落盘 —— 她说完"记下了"就该真的记下了。"""

    def __init__(self, persona: str, root: Optional[Path] = None):
        self.persona = str(persona or "default")
        base = Path(root) if root is not None else data_root() / "life"
        self.path = base / f"{_safe(self.persona)}_life.json"

    # ── 读写 ────────────────────────────────────────────────────────────

    def load(self) -> Dict[str, Any]:
        data = _empty()
        try:
            if self.path.exists():
                import json
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k in ("notes", "ledger", "birthdays"):
                        v = loaded.get(k)
                        if isinstance(v, list):
                            data[k] = v
                    ck = loaded.get("checkin")
                    if isinstance(ck, dict):
                        data["checkin"].update(ck)
        except Exception as exc:                    # noqa: BLE001
            logger.warning("生活账本读取失败（当成空本子继续）%s: %s", self.path, exc)
        return data

    def save(self, data: Dict[str, Any]) -> None:
        data["schema"] = SCHEMA
        try:
            save_json_atomic(self.path, data)
        except Exception as exc:                    # noqa: BLE001
            logger.warning("生活账本写入失败 %s: %s", self.path, exc)
            raise

    # ── 通用条目操作 ────────────────────────────────────────────────────

    @staticmethod
    def _next_id(items: List[Dict[str, Any]], prefix: str) -> str:
        used = {str(i.get("id", "")) for i in items}
        for n in range(1, 10000):
            cand = f"{prefix}{n}"
            if cand not in used:
                return cand
        return f"{prefix}{int(time.time())}"

    def add(self, section: str, item: Dict[str, Any], prefix: str) -> Dict[str, Any]:
        data = self.load()
        items = data.setdefault(section, [])
        if len(items) >= MAX_ITEMS:
            raise ValueError(f"{section} 已经 {len(items)} 条，满了")
        item = dict(item)
        item.setdefault("id", self._next_id(items, prefix))
        item.setdefault("created", _now_iso())
        items.append(item)
        self.save(data)
        return item

    def find(self, section: str, ref: str) -> Optional[Dict[str, Any]]:
        """按 id 或（唯一的）关键词找一条。找不到返回 None。"""
        items = self.load().get(section) or []
        ref = str(ref or "").strip()
        if not ref:
            return None
        for it in items:
            if str(it.get("id", "")) == ref:
                return it
        low = ref.lower()
        hits = [it for it in items if low in str(it).lower()]
        return hits[0] if len(hits) == 1 else None

    def update(self, section: str, ref: str, **changes: Any) -> Optional[Dict[str, Any]]:
        data = self.load()
        items = data.get(section) or []
        target = None
        for it in items:
            if str(it.get("id", "")) == str(ref):
                target = it
                break
        if target is None:
            low = str(ref or "").lower()
            hits = [it for it in items if low and low in str(it).lower()]
            target = hits[0] if len(hits) == 1 else None
        if target is None:
            return None
        target.update(changes)
        self.save(data)
        return target

    # ── 账本统计 ────────────────────────────────────────────────────────

    def ledger_summary(self, since: Optional[str] = None) -> Dict[str, float]:
        """按 `date` 前缀过滤（`2026-12` 就是那个月）。只统计未删的。"""
        rows = [r for r in (self.load().get("ledger") or [])
                if not r.get("deleted")
                and (not since or str(r.get("date", "")).startswith(since))]
        expense = sum(float(r.get("amount", 0)) for r in rows if r.get("kind") != "income")
        income = sum(float(r.get("amount", 0)) for r in rows if r.get("kind") == "income")
        cats: Dict[str, float] = {}
        for r in rows:
            if r.get("kind") == "income":
                continue
            k = str(r.get("category") or "其他")
            cats[k] = cats.get(k, 0.0) + float(r.get("amount", 0))
        return {"expense": round(expense, 2), "income": round(income, 2),
                "count": len(rows),
                "cats": dict(sorted(cats.items(), key=lambda kv: -kv[1]))}

    # ── 生日 ────────────────────────────────────────────────────────────

    def upcoming_birthdays(self, days: int = 30, today: Optional[date] = None) -> List[Dict[str, Any]]:
        """未来 N 天内（含今天）的生日，按还剩几天升序。

        `02-29` 这种四年一次的日子：非闰年算 02-28，免得它从清单里消失
        四年 —— 那正好是"忘了她生日"最不该发生的方式。
        """
        today = today or date.today()
        out: List[Dict[str, Any]] = []
        for b in (self.load().get("birthdays") or []):
            raw = str(b.get("date") or "").strip()
            m = re.match(r"^(\d{1,2})-(\d{1,2})$", raw)
            if not m:
                continue
            mo, dd = int(m.group(1)), int(m.group(2))
            if not (1 <= mo <= 12 and 1 <= dd <= 31):
                continue
            for year in (today.year, today.year + 1):
                try:
                    when = date(year, mo, dd)
                except ValueError:
                    if mo == 2 and dd == 29:
                        when = date(year, 2, 28)
                    else:
                        break
                delta = (when - today).days
                if 0 <= delta <= days:
                    out.append({"name": b.get("name", ""), "date": raw,
                                "in_days": delta, "note": b.get("note", ""),
                                "id": b.get("id", "")})
                    break
        out.sort(key=lambda x: x["in_days"])
        return out

    # ── 签到 ────────────────────────────────────────────────────────────

    def checkin(self, today: Optional[date] = None) -> Dict[str, Any]:
        """签今天。返回 ``{"signed": bool, "streak": n, "total": n, "yesterday_ok": bool}``。

        `signed=False` 表示今天已经签过 —— 重复签到**不加数**，但也不报错：
        主人连点两下不该看到一句红字。
        """
        today = today or date.today()
        key = today.strftime("%Y-%m-%d")
        data = self.load()
        ck = data.setdefault("checkin", {"last": "", "streak": 0, "total": 0, "days": []})
        if ck.get("last") == key:
            return {"signed": False, "streak": int(ck.get("streak", 0)),
                    "total": int(ck.get("total", 0)), "today": key}

        ykey = (today - timedelta(days=1)).strftime("%Y-%m-%d")
        streak = int(ck.get("streak", 0)) + 1 if ck.get("last") == ykey else 1
        ck["last"] = key
        ck["streak"] = streak
        ck["total"] = int(ck.get("total", 0)) + 1
        days = list(ck.get("days") or [])
        if key not in days:
            days.append(key)
        ck["days"] = days[-CHECKIN_KEEP:]
        self.save(data)
        return {"signed": True, "streak": streak, "total": ck["total"], "today": key}
