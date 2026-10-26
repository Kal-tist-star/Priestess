"""情景记忆系统 — 事件编码 + 联想回忆 + "突然想起来"

不是每轮对话都会被记住。只记住"有意义"的时刻：
1. 情感强度高的时刻（开心到极点、愤怒、伤心）
2. 用户主动分享的重要信息（新工作、分手、搬家）
3. 对话中出现转折的时刻
4. 用户明确表达需求的时刻
5. 有"仪式感"的时刻（第一次、最后一次、生日）
"""

import json
import math
import random
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import List, Optional
from ..models.emotion_state import EmotionState
from ..utils.path_utils import data_root
from ..utils.contact_ids import persona_scoped_path


@dataclass
class Episode:
    """一个情景记忆"""
    timestamp: str = ""              # ISO格式时间
    user_msg: str = ""               # 用户消息（截取200字）
    ai_msg: str = ""                 # AI回复（截取200字）
    emotion_discrete: str = "中性"   # 情感标签
    emotion_valence: float = 0.0     # 情感效价
    emotion_intensity: float = 0.0   # 情感强度
    significance: float = 0.0        # 重要性 0.0~1.0
    tags: List[str] = field(default_factory=list)  # 自动标签
    recalled_count: int = 0          # 被回忆次数（2026-10-27 起纯遥测，不再自增）
    used_count: int = 0              # 回复里真用上的次数（回访闭环：强化信号）
    follow_up_resolved: bool = False # 待跟进事件是否已解决

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> 'Episode':
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})


# 重要性评分规则
_SIGNIFICANCE_KEYWORDS = {
    # 高重要性事件
    "高": [
        "分手", "离婚", "结婚", "怀孕", "去世", "死了", "离开",
        "辞职", "被开除", "失业", "入职", "新工作", "面试",
        "搬家", "出国", "回来", "毕业", "退学",
        "生病", "住院", "手术", "确诊",
        "表白", "在一起", "复合", "吵架",
        "生日", "周年", "纪念",
        "梦想", "目标", "决定", "下定决心",
    ],
    # 中重要性
    "中": [
        "买了", "入手", "退款", "入坑",
        "考试", "成绩", "挂科", "过了",
        "旅行", "出差", "回来",
        "学会", "开始学", "放弃",
        "推荐", "安利", "种草",
    ],
    # 低重要性（日常）
    "低": [
        "吃了", "喝了", "睡了", "起了",
        "看了", "玩了", "刷了",
        "无聊", "没事", "随便",
    ],
}

# 待跟进标签
_FOLLOW_UP_TAGS = ["计划", "期待", "担心", "决定", "尝试", "打算", "准备", "明天", "下周"]


class EpisodicMemory:
    """情景记忆管理器

    用法：
        episodic = EpisodicMemory("银狼")
        # 对话后尝试编码
        episode = episodic.try_encode(user_msg, ai_msg, emotion_state, {"exchange_count": 42})
        # 需要回忆时
        recalled = episodic.recall("游戏", current_emotion)
        # 概率性"突然想起来"
        sudden = episodic.maybe_recall(text, emotion)
    """

    def __init__(self, persona: str, contact_id: str = None):
        """Args:
            persona: 人设名
            contact_id: 联系人 id（B1 P1）。None 或 `owner:<persona>` → 老文件名
                `{persona}_episodes.json`；其他联系人 →
                `{persona}_episodes_qq_12345.json`。老数据不迁移。
        """
        self._persona = persona
        self._contact_id = contact_id
        self._episodes: List[Episode] = []
        self._max_episodes = 100
        self._last_recalled: Optional[Episode] = None   # 本轮想起的（回访闭环对账用）
        self._persistence_path = (
            data_root() / "memories" / persona_scoped_path(
                "{persona}_episodes{suffix}.json", persona, contact_id)
        )
        self._load()

    def try_encode(self, user_msg: str, ai_msg: str,
                   emotion: EmotionState, context: dict = None) -> Optional[Episode]:
        """尝试将当前对话编码为情景记忆

        只有重要性超过阈值的对话才会被记住。

        Args:
            user_msg: 用户消息
            ai_msg: AI回复
            emotion: 当前情感状态
            context: 额外上下文 {"exchange_count": int, ...}

        Returns:
            Episode 如果被编码，否则 None
        """
        significance = self._calculate_significance(user_msg, ai_msg, emotion)

        if significance < 0.3:  # 不够重要，不记
            return None

        tags = self._auto_tag(user_msg, emotion)

        episode = Episode(
            timestamp=datetime.now().isoformat(),
            user_msg=user_msg[:200],
            ai_msg=ai_msg[:200],
            emotion_discrete=emotion.discrete,
            emotion_valence=emotion.valence,
            emotion_intensity=emotion.intensity,
            significance=significance,
            tags=tags,
            follow_up_resolved=False,
        )

        self._episodes.append(episode)

        # 容量管理：淘汰低重要性记忆
        if len(self._episodes) > self._max_episodes:
            self._episodes.sort(key=lambda e: e.significance, reverse=True)
            self._episodes = self._episodes[:80]

        self._save()
        return episode

    def recall(self, cue: str, current_emotion: Optional[EmotionState] = None,
               threshold: float = 0.3, limit: int = 3) -> List[Episode]:
        """基于线索的联想回忆

        不是数据库查询，而是"联想回忆"：
        - 用户提到"游戏" → 联想到上次一起聊游戏的经历
        - 用户情绪低落 → 联想到上次他低落时发生了什么

        Args:
            cue: 回忆线索（通常是用户当前消息）
            current_emotion: 当前情感状态（用于情感相似性匹配）
            threshold: 最低相关性阈值
            limit: 最多返回几条

        Returns:
            按相关性排序的Episode列表
        """
        if not self._episodes:
            return []

        scored = []
        for ep in self._episodes:
            score = self._calculate_recall_score(ep, cue, current_emotion)
            if score >= threshold:
                scored.append((ep, score))

        scored.sort(key=lambda x: -x[1])
        return [ep for ep, _ in scored[:limit]]

    def maybe_recall(self, text: str, emotion: EmotionState) -> Optional[str]:
        """概率性回忆——"突然想起来"

        触发条件：
        1. 强关联: 当前话题与某个情景记忆高度相关 (概率 70%)
        2. 情感触发: 当前情感状态与某个情景记忆相似 (概率 20%)
        3. 随机回忆: 没有触发条件，就是突然想起来 (概率 3%)

        Returns:
            自然语言的回忆文本，或 None
        """
        if not self._episodes:
            return None

        # 强关联触发
        strong_matches = self.recall(text, emotion, threshold=0.6, limit=1)
        if strong_matches and random.random() < 0.7:
            ep = strong_matches[0]
            # 回访闭环（2026-10-27）：想起不算用上，不在此处计数 ——
            # 这条记忆挂到本轮（_last_recalled），回复落了由
            # confirm_usage_reply 对账，真用上才 used_count +1。
            self._last_recalled = ep
            return self._format_recall(ep)

        # 情感触发
        if emotion.intensity > 0.5:
            emotion_matches = [
                ep for ep in self._episodes
                if ep.emotion_discrete == emotion.discrete
                and abs(ep.emotion_valence - emotion.valence) < 0.3
            ]
            if emotion_matches and random.random() < 0.2:
                ep = random.choice(emotion_matches)
                self._last_recalled = ep
                return self._format_recall(ep)

        # 随机回忆
        if random.random() < 0.03:
            recent = [ep for ep in self._episodes if ep.significance > 0.5]
            if recent:
                ep = random.choice(recent)
                self._last_recalled = ep
                return self._format_recall(ep)

        return None

    def confirm_usage_reply(self, reply_text: str) -> Optional["Episode"]:
        """回访闭环对账：回复里真用上的那条情景记忆 used_count +1。

        判定是机械的（memory_usage.is_used）：独特词来自写记忆时抽好的
        tags + user_msg 关键词，不新造关键词表、不再跑一次 LLM。
        账挂在 _last_recalled（本轮 maybe_recall 想起的那条），对完即清 ——
        异常/没想起/没对上都不产生假 +1。
        """
        ep = getattr(self, "_last_recalled", None)
        self._last_recalled = None
        if ep is None or not (reply_text or "").strip():
            return None
        try:
            from .memory_usage import is_used
            from .keyword_extractor import extract_keywords
            tokens = list(ep.tags or [])
            tokens.extend(extract_keywords(ep.user_msg).get("keywords", []))
            if not is_used(reply_text, tokens):
                return None
            ep.used_count += 1
            self._save()
            return ep
        except Exception:
            return None  # 对账失败只是少强化一次

    def get_follow_ups(self) -> List[Episode]:
        """获取待跟进的事件（用户提到的计划/期待/担心）"""
        return [
            ep for ep in self._episodes
            if not ep.follow_up_resolved
            and any(tag in ep.tags for tag in _FOLLOW_UP_TAGS)
        ]

    def mark_resolved(self, episode: Episode):
        """标记事件已跟进"""
        episode.follow_up_resolved = True
        self._save()

    def get_episodes_for_prompt(self, limit: int = 3) -> str:
        """获取供system prompt使用的情景记忆摘要（含遗忘曲线衰减）"""
        if not self._episodes:
            return ""

        # 按衰减后的重要性排序
        now = datetime.now()
        def _decayed_significance(ep: Episode) -> float:
            try:
                ep_time = datetime.fromisoformat(ep.timestamp)
                days = (now - ep_time).days
                # 遗忘曲线：30天半衰期，**真用上过**的记忆衰减更慢
                #（2026-10-27 回访闭环：信号从"被想起"换成"回复里用上"）
                half_life = 30 + ep.used_count * 10
                decay = math.exp(-0.693 * days / half_life)
                return ep.significance * decay
            except Exception:
                return ep.significance

        important = sorted(self._episodes, key=_decayed_significance, reverse=True)[:limit]
        if not important:
            return ""

        parts = []
        for ep in important:
            time_str = self._relative_time(ep.timestamp)
            parts.append(f"- {time_str}他说：「{ep.user_msg[:60]}」（{ep.emotion_discrete}）")

        return "## 你记得的重要时刻\n" + "\n".join(parts)

    def _calculate_significance(self, user_msg: str, ai_msg: str,
                                 emotion: EmotionState) -> float:
        """计算对话的重要性评分"""
        score = 0.0

        # 情感强度贡献（最高0.3）
        score += emotion.intensity * 0.3

        # 关键词贡献（最高0.4）
        for level, keywords in _SIGNIFICANCE_KEYWORDS.items():
            for kw in keywords:
                if kw in user_msg:
                    if level == "高":
                        score += 0.4
                    elif level == "中":
                        score += 0.2
                    else:
                        score += 0.05
                    break  # 一级只算一次

        # 消息长度贡献（长消息=深度分享，最高0.15）
        length_score = min(len(user_msg) / 200, 1.0) * 0.15
        score += length_score

        # 待跟进事件贡献（最高0.15）
        for tag in _FOLLOW_UP_TAGS:
            if tag in user_msg:
                score += 0.15
                break

        return min(score, 1.0)

    def _calculate_recall_score(self, episode: Episode, cue: str,
                                 current_emotion: Optional[EmotionState]) -> float:
        """计算回忆相关性分数"""
        score = 0.0

        # 关键词匹配（30%）
        cue_chars = set(cue)
        ep_chars = set(episode.user_msg)
        overlap = len(cue_chars & ep_chars) / max(len(cue_chars), 1)
        score += overlap * 0.3

        # 标签匹配（25%）
        for tag in episode.tags:
            if tag in cue:
                score += 0.25
                break

        # 情感相似性（25%）
        if current_emotion and episode.emotion_discrete:
            if episode.emotion_discrete == current_emotion.discrete:
                score += 0.15
            if abs(episode.emotion_valence - current_emotion.valence) < 0.3:
                score += 0.1

        # 时间衰减（10%）——最近的记忆更容易被想起
        try:
            ep_time = datetime.fromisoformat(episode.timestamp)
            days_ago = (datetime.now() - ep_time).days
            time_score = math.exp(-days_ago / 14)  # 两周半衰期
            score += time_score * 0.1
        except Exception:
            pass

        # 重要性（10%）
        score += episode.significance * 0.1

        return score

    def _auto_tag(self, text: str, emotion: EmotionState) -> List[str]:
        """自动标签生成"""
        tags = []

        # 情感标签
        tags.append(emotion.discrete)

        # 主题标签
        topic_keywords = {
            "游戏": ["游戏", "打", "玩", "开黑", "排位", "段位", "上分"],
            "工作": ["工作", "上班", "加班", "老板", "同事", "项目", "开会"],
            "学习": ["学习", "考试", "作业", "课", "大学", "考研"],
            "感情": ["喜欢", "爱", "分手", "在一起", "暗恋", "表白"],
            "食物": ["吃", "喝", "食堂", "外卖", "做饭", "饿"],
            "娱乐": ["电影", "音乐", "综艺", "小说", "漫画", "追剧"],
            "健康": ["累", "困", "生病", "医院", "睡", "运动"],
            "科技": ["手机", "电脑", "代码", "编程", "AI"],
        }
        for topic, keywords in topic_keywords.items():
            if any(kw in text for kw in keywords):
                tags.append(topic)

        # 待跟进标签
        for tag in _FOLLOW_UP_TAGS:
            if tag in text:
                tags.append(tag)

        return tags[:5]  # 最多5个标签

    def _format_recall(self, episode: Episode) -> str:
        """将回忆格式化为自然语言"""
        time_str = self._relative_time(episode.timestamp)
        templates = [
            f"对了，{time_str}你说「{episode.user_msg[:40]}」……后来怎么样了？",
            f"突然想起来，{time_str}你好像提过{episode.tags[0] if episode.tags else '什么'}相关的事？",
            f"诶，{time_str}你说的那个事我记着呢——{episode.user_msg[:30]}",
        ]
        return random.choice(templates)

    def _relative_time(self, timestamp_str: str) -> str:
        """将ISO时间转为相对时间描述 —— 委托全仓唯一尺(批次 7 提取, 语义逐字一致)"""
        from ..utils.relative_time import relative_time_cn
        return relative_time_cn(timestamp_str)

    def _load(self):
        """从磁盘加载情景记忆"""
        if not self._persistence_path.exists():
            return
        try:
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._episodes = [Episode.from_dict(ep) for ep in data.get("episodes", [])]
        except Exception:
            pass

    def _save(self):
        """保存情景记忆到磁盘"""
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "persona": self._persona,
                "episodes": [ep.to_dict() for ep in self._episodes],
                "updated": datetime.now().isoformat(),
            }
            # 原子写：tmp + fsync + os.replace（见 utils/atomic_json.py）
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._persistence_path, data)
        except Exception:
            pass
