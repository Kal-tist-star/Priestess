"""对话节奏分析器 — 分析聊天习惯和模式

分析维度：
  - 聊天频率（每天平均几轮）
  - 活跃时段（几点聊得最多）
  - 回复间隔（平均多久回一次）
  - 消息长度分布（短/中/长）
  - 聊天持续时长（一次聊多久）

存储：data/memories/{persona}_rhythm.json
"""

import json
from datetime import datetime
from typing import Dict
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


class RhythmAnalyzer(SyncedJsonState):
    """对话节奏分析器

    落盘契约（2026-10-21 B 路线第三批）：人设级状态，桌面端与 QQ 侧各持一份
    内存副本。读前 `_refresh()` 采纳对方的写入；**写前也要 `_refresh()`** ——
    `hourly_counts` / `message_lengths` 都是"读旧 + 追加 + 整份覆盖"，
    只做读前同步的话，写入方拿着旧快照整份盖上去会把对方刚记的那几条抹掉。
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_rhythm.json"
        self._file_sig = None
        self._data = {
            "sessions": [],        # [{"date": str, "count": int, "start": str, "end": str}]
            "hourly_counts": {},   # {"0": 5, "1": 3, ...} 每小时的消息数
            "response_times": [],  # [秒, 秒, ...] 用户回复间隔
            "message_lengths": [], # [长度, 长度, ...] 用户消息长度
            "last_user_msg_time": "",
        }
        self._load()
        self._note_signature()

    def record_user_message(self, content: str, timestamp: str = None):
        """记录用户消息"""
        self._refresh()   # 写前也要同步，否则会把对方刚记的覆盖掉
        now = datetime.now()
        ts = timestamp or now.isoformat()

        # 更新小时统计
        hour = str(now.hour)
        self._data["hourly_counts"][hour] = self._data["hourly_counts"].get(hour, 0) + 1

        # 记录消息长度
        self._data["message_lengths"].append(len(content))
        if len(self._data["message_lengths"]) > 1000:
            self._data["message_lengths"] = self._data["message_lengths"][-1000:]

        # 计算回复间隔
        last_time = self._data.get("last_user_msg_time")
        if last_time:
            try:
                last_dt = datetime.fromisoformat(last_time)
                gap = (now - last_dt).total_seconds()
                if 0 < gap < 3600:  # 只记录 1 小时内的间隔
                    self._data["response_times"].append(gap)
                    if len(self._data["response_times"]) > 500:
                        self._data["response_times"] = self._data["response_times"][-500:]
            except Exception:
                pass

        self._data["last_user_msg_time"] = ts

        # 更新每日统计
        today = now.strftime("%Y-%m-%d")
        session = self._find_or_create_session(today)
        session["count"] = session.get("count", 0) + 1
        if not session.get("start"):
            session["start"] = now.strftime("%H:%M")
        session["end"] = now.strftime("%H:%M")

        self._save()

    def get_analysis(self) -> Dict:
        """获取节奏分析结果"""
        self._refresh()
        if not self._data["hourly_counts"]:
            return {"status": "数据不足"}

        # 最活跃时段
        hourly = self._data["hourly_counts"]
        peak_hour = max(hourly.items(), key=lambda x: x[1])[0] if hourly else "未知"

        # 平均回复间隔
        intervals = self._data["response_times"]
        avg_interval = sum(intervals) / len(intervals) if intervals else 0

        # 消息长度分布
        lengths = self._data["message_lengths"]
        avg_length = sum(lengths) / len(lengths) if lengths else 0

        # 每日平均对话数
        sessions = self._data["sessions"]
        if sessions:
            total_msgs = sum(s.get("count", 0) for s in sessions)
            days = len(set(s["date"] for s in sessions))
            avg_daily = total_msgs / max(days, 1)
        else:
            avg_daily = 0

        # 聊天时段分类
        morning = sum(int(hourly.get(str(h), 0)) for h in range(6, 12))
        afternoon = sum(int(hourly.get(str(h), 0)) for h in range(12, 18))
        evening = sum(int(hourly.get(str(h), 0)) for h in range(18, 24))
        night = sum(int(hourly.get(str(h), 0)) for h in range(0, 6))
        total = morning + afternoon + evening + night

        if total > 0:
            if night / total > 0.3:
                habit = "夜猫子"
            elif morning / total > 0.4:
                habit = "早起型"
            elif evening / total > 0.4:
                habit = "晚间活跃"
            else:
                habit = "全天均匀"
        else:
            habit = "未知"

        return {
            "peak_hour": f"{peak_hour}:00",
            "avg_interval_sec": round(avg_interval),
            "avg_interval_text": self._format_interval(avg_interval),
            "avg_message_length": round(avg_length),
            "avg_daily_messages": round(avg_daily, 1),
            "chat_habit": habit,
            "total_sessions": len(sessions),
            "distribution": {
                "morning": round(morning / max(total, 1) * 100),
                "afternoon": round(afternoon / max(total, 1) * 100),
                "evening": round(evening / max(total, 1) * 100),
                "night": round(night / max(total, 1) * 100),
            },
        }

    def get_prompt_text(self) -> str:
        """获取注入 prompt 的文本"""
        analysis = self.get_analysis()
        if analysis.get("status") == "数据不足":
            return ""

        parts = ["## 聊天习惯"]
        parts.append(f"最活跃时段: {analysis['peak_hour']}")
        parts.append(f"聊天类型: {analysis['chat_habit']}")
        parts.append(f"平均每天 {analysis['avg_daily_messages']} 轮对话")

        if analysis["avg_interval_sec"] > 0:
            parts.append(f"平均回复间隔: {analysis['avg_interval_text']}")

        return "\n".join(parts)

    def _find_or_create_session(self, date: str) -> Dict:
        for s in self._data["sessions"]:
            if s["date"] == date:
                return s
        session = {"date": date, "count": 0, "start": "", "end": ""}
        self._data["sessions"].append(session)
        # 保留最近 30 天
        if len(self._data["sessions"]) > 30:
            self._data["sessions"] = self._data["sessions"][-30:]
        return session

    def _format_interval(self, seconds: float) -> str:
        if seconds < 60:
            return f"{int(seconds)}秒"
        elif seconds < 3600:
            return f"{int(seconds / 60)}分钟"
        else:
            return f"{int(seconds / 3600)}小时"

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            # 整体替换而不是 update：对方可能删掉了某些键，update 会留下残影
            if isinstance(loaded, dict):
                base = {"sessions": [], "hourly_counts": {}, "response_times": [],
                        "message_lengths": [], "last_user_msg_time": ""}
                base.update(loaded)
                self._data = base
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, self._data)
            self._note_signature()
        except Exception:
            pass
