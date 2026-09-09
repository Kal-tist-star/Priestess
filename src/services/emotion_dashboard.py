"""情感仪表盘 — 追踪情感趋势、心情历史、关系发展

数据存储：data/stats/{persona}_stats.json
图表数据格式：按天聚合，保留最近 90 天
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
from ..utils.path_utils import project_root
from ..utils.logger import get_logger

logger = get_logger(__name__)


class EmotionDashboard:
    """情感仪表盘"""

    MAX_DAYS = 90

    def __init__(self, persona: str):
        self._persona = persona
        self._path = project_root() / "data" / "stats" / f"{persona}_stats.json"
        self._data = {
            "emotion_history": [],   # [{"date": "2024-01-15", "emotions": {"开心": 5, "难过": 2, ...}}]
            "mood_history": [],      # [{"date": "2024-01-15", "mood": "happy", "valence": 0.5}]
            "relationship_history": [], # [{"date": "2024-01-15", "intimacy": 45, "trust": 30}]
            "exchange_counts": [],   # [{"date": "2024-01-15", "count": 25}]
            "quality_scores": [],    # [{"date": "2024-01-15", "avg": 0.72}]
        }
        self._load()

    def record_exchange(self, user_emotion: str, ai_mood: str,
                        intimacy: float = 0, trust: float = 0,
                        quality_score: float = 0):
        """记录一轮对话的数据"""
        today = datetime.now().strftime("%Y-%m-%d")

        # 更新情感历史
        emotion_entry = self._find_or_create(self._data["emotion_history"], today)
        if "emotions" not in emotion_entry:
            emotion_entry["emotions"] = {}
        emotion_entry["emotions"][user_emotion] = emotion_entry["emotions"].get(user_emotion, 0) + 1

        # 更新心情历史
        mood_entry = self._find_or_create(self._data["mood_history"], today)
        mood_entry["mood"] = ai_mood
        mood_entry["valence"] = mood_entry.get("valence", 0) * 0.8 + 0.2  # 移动平均

        # 更新关系历史
        if intimacy > 0:
            rel_entry = self._find_or_create(self._data["relationship_history"], today)
            rel_entry["intimacy"] = intimacy
            rel_entry["trust"] = trust

        # 更新对话计数
        count_entry = self._find_or_create(self._data["exchange_counts"], today)
        count_entry["count"] = count_entry.get("count", 0) + 1

        # 更新质量评分
        if quality_score > 0:
            qual_entry = self._find_or_create(self._data["quality_scores"], today)
            if "scores" not in qual_entry:
                qual_entry["scores"] = []
            qual_entry["scores"].append(quality_score)
            qual_entry["avg"] = sum(qual_entry["scores"]) / len(qual_entry["scores"])

        self._trim_old_data()
        self._save()

    def get_emotion_trend(self, days: int = 7) -> List[Dict]:
        """获取最近 N 天的情感趋势"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        return [e for e in self._data["emotion_history"] if e["date"] >= cutoff]

    def get_mood_trend(self, days: int = 7) -> List[Dict]:
        """获取最近 N 天的心情趋势"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        return [e for e in self._data["mood_history"] if e["date"] >= cutoff]

    def get_relationship_trend(self, days: int = 30) -> List[Dict]:
        """获取最近 N 天的关系发展"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        return [e for e in self._data["relationship_history"] if e["date"] >= cutoff]

    def get_exchange_trend(self, days: int = 7) -> List[Dict]:
        """获取最近 N 天的对话量"""
        cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        return [e for e in self._data["exchange_counts"] if e["date"] >= cutoff]

    def get_summary(self) -> Dict:
        """获取仪表盘摘要"""
        today = datetime.now().strftime("%Y-%m-%d")
        week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")

        # 本周对话总数
        week_exchanges = sum(
            e.get("count", 0) for e in self._data["exchange_counts"]
            if e["date"] >= week_ago
        )

        # 本周主要情感
        week_emotions = {}
        for e in self._data["emotion_history"]:
            if e["date"] >= week_ago:
                for emotion, count in e.get("emotions", {}).items():
                    week_emotions[emotion] = week_emotions.get(emotion, 0) + count
        top_emotion = max(week_emotions.items(), key=lambda x: x[1])[0] if week_emotions else "中性"

        # 最新关系数据
        latest_rel = self._data["relationship_history"][-1] if self._data["relationship_history"] else {}

        # 本周平均质量
        week_quality = []
        for e in self._data["quality_scores"]:
            if e["date"] >= week_ago and "avg" in e:
                week_quality.append(e["avg"])
        avg_quality = sum(week_quality) / len(week_quality) if week_quality else 0

        return {
            "week_exchanges": week_exchanges,
            "top_emotion": top_emotion,
            "intimacy": latest_rel.get("intimacy", 0),
            "trust": latest_rel.get("trust", 0),
            "avg_quality": round(avg_quality, 2),
            "data_days": len(self._data["exchange_counts"]),
        }

    def _find_or_create(self, collection: list, date: str) -> Dict:
        for entry in collection:
            if entry.get("date") == date:
                return entry
        entry = {"date": date}
        collection.append(entry)
        return entry

    def _trim_old_data(self):
        """裁剪超过 MAX_DAYS 的旧数据"""
        cutoff = (datetime.now() - timedelta(days=self.MAX_DAYS)).strftime("%Y-%m-%d")
        for key in self._data:
            if isinstance(self._data[key], list):
                self._data[key] = [e for e in self._data[key] if e.get("date", "") >= cutoff]

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self._data.update(loaded)
        except Exception:
            pass

    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
