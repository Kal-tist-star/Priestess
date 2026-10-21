"""情感锚点记忆 — 高强度情感时刻自动创建锚点

触发条件：
  - 情感强度 > 0.8（大哭/大笑/崩溃/狂喜）
  - 情感转折点（从开心急剧转为难过）
  - 用户明确表达强烈情感（"我受不了了""太开心了"）

锚点特点：
  - 回忆时优先触发
  - 衰减更慢（半衰期 x3）
  - 带有情感标签和强度

存储：data/memories/{persona}_anchors.json
"""

import json
import math
from datetime import datetime
from typing import Dict, List, Optional
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)

# 高强度情感关键词
_HIGH_INTENSITY_KEYWORDS = {
    "positive": ["太开心了", "爽死了", "爽爆", "绝了", "完美", "梦想成真", "人生巅峰",
                  "笑死我了", "笑不活了", "太棒了", "好耶", "冲冲冲"],
    "negative": ["受不了了", "崩溃了", "我炸了", "裂开了", "破防了", "心碎了",
                  "想哭", "太难了", "绝望", "完了", "毁了", "我死了"],
    "surprise": ["卧槽", "天哪", "我的天", "不是吧", "怎么可能", "逆天", "炸裂",
                  "震惊", "离谱", "我惊了"],
}


class EmotionAnchor(SyncedJsonState):
    """情感锚点管理器

    落盘契约（2026-10-21 B 路线第三批）：`_anchors` 是"读旧 + 追加 + 整份
    覆盖"。两个 ChatManager 各持一份，不先刷新就写会互相抹掉对方刚记下的
    高强度时刻 —— 那次"我受不了了"就白记了。
    """

    MAX_ANCHORS = 50

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_anchors.json"
        self._anchors: List[Dict] = []
        self._file_sig = None
        self._load()
        self._note_signature()

    def check_and_create(self, user_msg: str, ai_msg: str,
                         emotion_valence: float, emotion_intensity: float,
                         emotion_discrete: str,
                         turning_point: str = None) -> Optional[Dict]:
        """检查是否应该创建情感锚点

        Returns:
            锚点对象，或 None
        """
        self._refresh()   # 写前同步
        should_create = False
        anchor_type = ""

        # 高强度情感
        if emotion_intensity > 0.8:
            should_create = True
            anchor_type = "高强度情感"

        # 情感转折点
        if turning_point:
            should_create = True
            anchor_type = f"情感转折: {turning_point}"

        # 关键词匹配
        for category, keywords in _HIGH_INTENSITY_KEYWORDS.items():
            if any(kw in user_msg for kw in keywords):
                should_create = True
                anchor_type = f"关键词触发: {category}"
                break

        if not should_create:
            return None

        # 检查是否和最近的锚点太近（避免重复）
        if self._anchors:
            last = self._anchors[-1]
            try:
                last_time = datetime.fromisoformat(last["timestamp"])
                if (datetime.now() - last_time).total_seconds() < 60:
                    return None  # 1分钟内不重复创建
            except Exception:
                pass

        anchor = {
            "id": f"anchor_{len(self._anchors) + 1}_{datetime.now().strftime('%H%M%S')}",
            "user_msg": user_msg[:200],
            "ai_msg": ai_msg[:200],
            "emotion_discrete": emotion_discrete,
            "emotion_valence": round(emotion_valence, 3),
            "emotion_intensity": round(emotion_intensity, 3),
            "anchor_type": anchor_type,
            "timestamp": datetime.now().isoformat(),
            "recall_count": 0,
        }

        self._anchors.append(anchor)
        if len(self._anchors) > self.MAX_ANCHORS:
            self._anchors = self._anchors[-self.MAX_ANCHORS:]

        self._save()
        logger.info(f"情感锚点创建: {anchor_type} - {emotion_discrete}({emotion_intensity:.2f})")
        return anchor

    def recall(self, current_emotion: str = "", limit: int = 2) -> List[Dict]:
        """回忆情感锚点（按相关性和时间排序）"""
        self._refresh()   # 这个方法会写 recall_count，读前写前都要同步
        if not self._anchors:
            return []

        now = datetime.now()
        scored = []

        for anchor in self._anchors:
            score = 0

            # 情感匹配
            if current_emotion and anchor["emotion_discrete"] == current_emotion:
                score += 0.5

            # 强度加权
            score += anchor["emotion_intensity"] * 0.3

            # 时间衰减（但比普通记忆慢 3 倍）
            try:
                anchor_time = datetime.fromisoformat(anchor["timestamp"])
                days = (now - anchor_time).days
                decay = math.exp(-0.693 * days / 90)  # 90天半衰期（普通记忆30天）
                score *= decay
            except Exception:
                pass

            # 被回忆过的加权
            score += min(0.2, anchor.get("recall_count", 0) * 0.05)

            scored.append((anchor, score))

        scored.sort(key=lambda x: -x[1])
        results = [a for a, _ in scored[:limit]]

        # 更新回忆计数
        for anchor in results:
            anchor["recall_count"] = anchor.get("recall_count", 0) + 1
        self._save()

        return results

    def get_prompt_text(self, current_emotion: str = "") -> str:
        """获取注入 prompt 的文本"""
        recalled = self.recall(current_emotion, limit=2)
        if not recalled:
            return ""

        parts = ["## 情感锚点（你印象最深的时刻）"]
        for anchor in recalled:
            time_str = self._relative_time(anchor["timestamp"])
            parts.append(
                f"- {time_str}他{anchor['emotion_discrete']}地说「{anchor['user_msg'][:40]}」"
                f"（{anchor['anchor_type']}）"
            )

        return "\n".join(parts)

    def get_stats(self) -> Dict:
        """获取锚点统计"""
        self._refresh()
        if not self._anchors:
            return {"total": 0}

        types = {}
        emotions = {}
        for a in self._anchors:
            t = a.get("anchor_type", "未知")
            types[t] = types.get(t, 0) + 1
            e = a.get("emotion_discrete", "中性")
            emotions[e] = emotions.get(e, 0) + 1

        return {
            "total": len(self._anchors),
            "types": types,
            "emotions": emotions,
            "most_intense": max(self._anchors, key=lambda a: a.get("emotion_intensity", 0)),
        }

    def _relative_time(self, ts: str) -> str:
        try:
            dt = datetime.fromisoformat(ts)
            days = (datetime.now() - dt).days
            if days == 0:
                return "今天"
            elif days == 1:
                return "昨天"
            elif days < 7:
                return f"{days}天前"
            elif days < 30:
                return f"{days // 7}周前"
            else:
                return "之前"
        except Exception:
            return "之前"

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._anchors = data.get("anchors", [])
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, {
                "persona": self._persona,
                "anchors": self._anchors,
                "updated": datetime.now().isoformat(),
            })
            self._note_signature()
        except Exception:
            pass
