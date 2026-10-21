"""对话质量评分器 — 每轮对话自动评分

评分维度：
  emotion_match  — 情感匹配度（AI的情绪是否匹配用户的情绪）
  relevance      — 回复相关性（回复是否切题）
  persona_fit    — 人设一致性（回复是否符合人设）
  naturalness    — 自然度（回复是否像真人）
  engagement     — 参与度（对话是否能延续）

存储：data/memories/{persona}_quality.json
"""

import json
import re
from datetime import datetime
from typing import Dict, List
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


class QualityScorer(SyncedJsonState):
    """对话质量评分器

    落盘契约（2026-10-21 B 路线第三批）：`_scores` 是"读旧 + 追加 + 整份覆盖"，
    两个 ChatManager 各持一份。不先刷新就写会把对方刚评的那些轮次抹掉，
    报告的分母忽大忽小，像一个人忽而勤快忽而失忆。
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._scores: List[Dict] = []
        self._path = data_root() / "memories" / f"{persona}_quality.json"
        self._file_sig = None
        self._load()
        self._note_signature()

    def score_exchange(self, user_msg: str, ai_msg: str,
                       user_emotion: str = "中性",
                       ai_mood: str = "calm") -> Dict:
        """评分一轮对话

        Returns:
            {
                "emotion_match": float,  # 0-1
                "relevance": float,      # 0-1
                "persona_fit": float,    # 0-1
                "naturalness": float,    # 0-1
                "engagement": float,     # 0-1
                "overall": float,        # 0-1
                "timestamp": str,
            }
        """
        self._refresh()   # 写前同步
        scores = {
            "emotion_match": self._score_emotion_match(user_msg, ai_msg, user_emotion, ai_mood),
            "relevance": self._score_relevance(user_msg, ai_msg),
            "persona_fit": self._score_persona_fit(ai_msg),
            "naturalness": self._score_naturalness(ai_msg),
            "engagement": self._score_engagement(user_msg, ai_msg),
        }

        # 综合分（加权平均）
        weights = {
            "emotion_match": 0.2,
            "relevance": 0.3,
            "persona_fit": 0.15,
            "naturalness": 0.2,
            "engagement": 0.15,
        }
        scores["overall"] = sum(scores[k] * weights[k] for k in weights)
        scores["timestamp"] = datetime.now().isoformat()

        self._scores.append(scores)
        # 保留最近 1000 条
        if len(self._scores) > 1000:
            self._scores = self._scores[-1000:]
        self._save()

        return scores

    def get_report(self, days: int = 7) -> Dict:
        """生成质量报告

        Returns:
            {
                "period": str,
                "total_exchanges": int,
                "avg_overall": float,
                "avg_emotion_match": float,
                "avg_relevance": float,
                "avg_naturalness": float,
                "best_topic": str,
                "improvement_areas": list,
            }
        """
        self._refresh()
        cutoff = datetime.now().timestamp() - days * 86400
        recent = [
            s for s in self._scores
            if datetime.fromisoformat(s["timestamp"]).timestamp() > cutoff
        ]

        if not recent:
            return {"period": f"最近{days}天", "total_exchanges": 0}

        def avg(key):
            return sum(s.get(key, 0) for s in recent) / len(recent)

        # 找出需要改进的维度
        avgs = {
            "情感匹配": avg("emotion_match"),
            "回复相关性": avg("relevance"),
            "人设一致性": avg("persona_fit"),
            "自然度": avg("naturalness"),
            "参与度": avg("engagement"),
        }
        improvement = sorted(avgs.items(), key=lambda x: x[1])[:2]

        return {
            "period": f"最近{days}天",
            "total_exchanges": len(recent),
            "avg_overall": round(avg("overall"), 2),
            "avg_emotion_match": round(avg("emotion_match"), 2),
            "avg_relevance": round(avg("relevance"), 2),
            "avg_naturalness": round(avg("naturalness"), 2),
            "avg_engagement": round(avg("engagement"), 2),
            "improvement_areas": [area for area, score in improvement if score < 0.6],
        }

    def _score_emotion_match(self, user_msg, ai_msg, user_emotion, ai_mood) -> float:
        """情感匹配度评分"""
        score = 0.5

        # 用户难过时，AI应该温柔
        if user_emotion in ("难过", "伤心", "委屈") and ai_mood in ("calm", "lonely"):
            score += 0.3
        # 用户开心时，AI应该热情
        elif user_emotion in ("开心", "兴奋") and ai_mood == "happy":
            score += 0.3
        # 用户生气时，AI不应该太嗨
        elif user_emotion in ("生气", "愤怒") and ai_mood == "happy":
            score -= 0.2

        return max(0.0, min(1.0, score))

    def _score_relevance(self, user_msg, ai_msg) -> float:
        """回复相关性评分"""
        if not user_msg or not ai_msg:
            return 0.5

        # 简单的字符重叠率
        user_chars = set(user_msg)
        ai_chars = set(ai_msg)
        overlap = len(user_chars & ai_chars) / max(len(user_chars), 1)

        # 消息长度比（太短可能是敷衍，太长可能是废话）
        len_ratio = len(ai_msg) / max(len(user_msg), 1)
        len_score = 1.0 if 0.3 < len_ratio < 3.0 else 0.5

        return min(1.0, overlap * 0.6 + len_score * 0.4)

    def _score_persona_fit(self, ai_msg) -> float:
        """人设一致性评分"""
        # 检查是否包含AI味套话
        ai_slop = ["首先", "其次", "最后", "总之", "综上所述", "值得注意",
                    "在当今社会", "不可否认", "不得不说", "众所周知"]
        for slop in ai_slop:
            if slop in ai_msg:
                return 0.3

        # 检查是否太正式
        formal = ["您", "请问", "非常感谢", "希望对您有帮助"]
        formal_count = sum(1 for f in formal if f in ai_msg)
        if formal_count >= 2:
            return 0.4

        return 0.8

    def _score_naturalness(self, ai_msg) -> float:
        """自然度评分"""
        score = 0.7

        # 有语气词加分
        particles = ["呢", "吧", "啊", "嘛", "啦", "呀", "哦", "嗯", "哈哈", "emmm"]
        if any(p in ai_msg for p in particles):
            score += 0.15

        # 有省略号加分（自然的犹豫）
        if "……" in ai_msg or "..." in ai_msg:
            score += 0.05

        # 太长扣分
        if len(ai_msg) > 150:
            score -= 0.1

        # 有句号结尾扣分（年轻人不用句号）
        if ai_msg.endswith("。") and len(ai_msg) > 10:
            score -= 0.05

        return max(0.0, min(1.0, score))

    def _score_engagement(self, user_msg, ai_msg) -> float:
        """参与度评分（回复是否能延续对话）"""
        score = 0.5

        # 有问句加分
        if any(w in ai_msg for w in ["？", "?", "吗", "呢", "吧", "嘛"]):
            score += 0.2

        # 有"你"加分（在跟对方互动）
        if "你" in ai_msg:
            score += 0.1

        # 太短扣分（敷衍）
        if len(ai_msg) < 5:
            score -= 0.3

        return max(0.0, min(1.0, score))

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._scores = data.get("scores", [])
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, {
                "persona": self._persona,
                "scores": self._scores[-1000:],
                "updated": datetime.now().isoformat(),
            })
            self._note_signature()
        except Exception:
            pass
