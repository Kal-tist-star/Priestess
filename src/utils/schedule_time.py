# -*- coding: utf-8 -*-
"""时间解析与周期推进（提醒 / 定时任务共用，2026-10-27）

以前这两套逻辑分别住在 `tools/builtin_reminder.py` 和 `services/reminders.py`。
定时任务要用同一把尺子（尤其是"明天 8:00"、月末夹取、weekly 回退），
复制一份必然漂移。这里只保留纯函数，不读配置、不写盘。

口径与提醒原来一致：
- 绝对日期 `2026-10-27 18:00` / `2026/10/27 18:00`
- `今天/今晚/明天/明早/后天` + `HH:MM`
- 只给 `HH:MM` 时，今天已过就顺延到明天
- weekly 没给 weekdays 时退回"和这一次同一个星期几"
- monthly 的 31 号夹到目标月最后一天
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Optional, Sequence

STAMP = "%Y-%m-%d %H:%M"

_SLOT = re.compile(r"(\d{1,2})\s*[:：]\s*(\d{2})")
_DATE = re.compile(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})")


def parse_when(raw: Any, now: datetime) -> Optional[datetime]:
    """把模型给的"什么时候"解析成 datetime；解析不出来返回 None。"""
    text = str(raw or "").strip()
    if not text:
        return None

    day: Optional[datetime] = None
    date_m = _DATE.search(text)
    if date_m:
        try:
            day = datetime(int(date_m.group(1)), int(date_m.group(2)),
                           int(date_m.group(3)))
        except ValueError:
            return None
    else:
        if "后天" in text:
            day = now + timedelta(days=2)
        elif "明天" in text or "明早" in text:
            day = now + timedelta(days=1)
        elif "今天" in text or "今晚" in text:
            day = now

    slot_m = _SLOT.search(text)
    hour = minute = None
    if slot_m:
        hour, minute = int(slot_m.group(1)), int(slot_m.group(2))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        # "晚上八点" 这类中文数字没法可靠转；只在 0-11 且文本里有"晚/下午"时补 12
        if hour < 12 and any(w in text for w in ("晚", "下午", "傍")):
            hour += 12

    if day is None and hour is None:
        return None
    if day is None:
        day = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if day < now:
            day = day + timedelta(days=1)
        return day
    if hour is None:
        return day.replace(hour=9, minute=0, second=0, microsecond=0)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def parse_stamp(raw: Any) -> Optional[datetime]:
    """解析台账里的 `YYYY-MM-DD HH:MM`（兼容旧的秒/斜杠格式）。"""
    if isinstance(raw, datetime):
        return raw
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in (STAMP, "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
        return 29 if leap else 28
    return 30 if month in (4, 6, 9, 11) else 31


def next_occurrence(at: datetime, repeat: str,
                    weekdays: Sequence[int] = ()) -> Optional[datetime]:
    """周期提醒/任务的下一次时间。不认识的 repeat 返回 None。"""
    kind = (repeat or "").strip().lower()
    if kind == "daily":
        return at + timedelta(days=1)
    if kind == "weekly":
        days = [int(d) for d in weekdays if 1 <= int(d) <= 7] or [at.isoweekday()]
        probe = at + timedelta(days=1)
        for _ in range(8):
            if probe.isoweekday() in days:
                return probe
            probe = probe + timedelta(days=1)
        return None
    if kind == "monthly":
        year, month = (at.year + 1, 1) if at.month == 12 else (at.year, at.month + 1)
        day = min(at.day, days_in_month(year, month))
        return at.replace(year=year, month=month, day=day)
    return None
