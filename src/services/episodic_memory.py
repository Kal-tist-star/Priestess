"""情景记忆系统 — 事件编码 + 联想回忆 + "突然想起来"

不是每轮对话都会被记住。只记住"有意义"的时刻：
1. 情感强度高的时刻（开心到极点、愤怒、伤心）
2. 用户主动分享的重要信息（新工作、分手、搬家）
3. 对话中出现转折的时刻
4. 用户明确表达需求的时刻
5. 有"仪式感"的时刻（第一次、最后一次、生日）
"""

import hashlib
import json
import logging
import math
import random
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from typing import List, Optional
from ..models.emotion_state import EmotionState
from ..utils.path_utils import data_root
from ..utils.contact_ids import persona_scoped_path
from ..utils.state_lock import locked_state, state_signature

logger = logging.getLogger(__name__)


def decayed_significance(significance, days, used_count):
    half_life = 30 + max(0, used_count) * 10
    return significance * math.exp(-0.693 * max(0, days) / half_life)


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

    follow_up_topic: str = ""
    follow_up_due: str = ""          # 本地时间；空值走旧记录的一天宽限期
    follow_up_asked: bool = False
    follow_up_revision: int = 0
    follow_up_update: str = ""
    follow_up_submission: str = ""
    care_only: bool = False
    promoted: bool = False
    faded: bool = False
    source_digest: str = ""
    anchor: bool = False

    def age(self, now):
        try:
            return now - datetime.fromisoformat(self.timestamp)
        except (ValueError, TypeError):
            return timedelta()

    def ready(self, now):
        return not self.promoted and self.used_count >= 2 and self.age(now) >= timedelta(days=1)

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


_TOPIC = re.compile(r"面试|考试|答辩|复查|比赛|演出|汇报|搬家|出差|手术")
_DAY = re.compile(r"今天|明天|后天|(?P<next>下)?(?:周|星期|礼拜)(?P<day>[一二三四五六日天])")
_MOVE = re.compile(r"改(?:时间|到|在|期|周|星期|明天|后天)|推迟|推到|延期|提前")
_STOP = re.compile(r"(?:先|暂时)?别(?:再)?(?:追)?问|不(?:用|要)(?:再)?(?:追)?问|取消了")
_RESULT = re.compile(r"^(?:我)?(?:今天|昨天)?(?:面试|考试|答辩|复查|比赛|演出|汇报)?(?:已经|终于)?(?:过了|通过了|没过|结束了|拿到offer了|录取了|出结果了)[！!。啦啊\s]*$", re.I)


def _follow_up_time(text, now):
    if re.search(r"上(?:周|星期|礼拜)|昨天|前天", text):
        return ""
    match = _DAY.search(text)
    if not match:
        return ""
    day = match.group()
    if match["day"]:
        weekday = "一二三四五六日".index(match["day"].replace("天", "日"))
        offset = weekday - now.weekday()
        offset = offset + 7 if match["next"] else offset % 7
    else:
        offset = {"今天": 0, "明天": 1, "后天": 2}[day]
    # 明确上午/下午时等时段结束；只有日期则等到次日。
    if "上午" in text or "早上" in text:
        hour = 13
    elif "下午" in text:
        hour = 19
    else:
        offset += 1
        hour = 9
    return (now + timedelta(days=offset)).replace(
        hour=hour, minute=0, second=0, microsecond=0).isoformat()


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

    @locked_state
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
        self._refresh()
        significance = self._calculate_significance(user_msg, ai_msg, emotion)
        if (context or {}).get("concern_matched"):
            significance = min(1.0, significance + 0.12)

        from .emotion_anchor import anchor_kind
        anchor = bool(anchor_kind(user_msg, emotion.intensity, (context or {}).get("turning_point")))
        if anchor:
            now = datetime.now()
            anchor = not any(e.anchor and e.age(now) < timedelta(minutes=1)
                             for e in self._episodes)
        if anchor:
            significance = max(significance, 0.9)

        digest = ""
        if max(len(user_msg), len(ai_msg)) > 200:
            from .storage_memory import dialogue_digest
            digest = dialogue_digest(user_msg.strip(), ai_msg.strip()).hex()
        submission = (context or {}).get("submission_id")
        if submission:
            for ep in self._episodes:
                if ep.follow_up_submission == submission:
                    ep.anchor = ep.anchor or anchor
                    ep.ai_msg = ai_msg[:200]
                    ep.source_digest = digest
                    ep.emotion_discrete = emotion.discrete
                    ep.emotion_valence = emotion.valence
                    ep.emotion_intensity = emotion.intensity
                    ep.tags = self._auto_tag(user_msg, emotion)
                    ep.significance = max(ep.significance, significance)
                    self._save()
                    return ep

        # 0.3 → 0.2（2026-12-10 压测：140 轮真实对话只留下 8 条 episode，
        # 记忆段每轮只能看见其中 3 条；上限 _max_episodes=100 仍按显著性保留，
        # 所以放宽录入线不会挤掉重要的那几条）
        if significance < 0.2:  # 不够重要，不记
            return None

        tags = self._auto_tag(user_msg, emotion)

        episode = Episode(
            timestamp=datetime.now().isoformat(),
            user_msg=user_msg[:200],
            ai_msg=ai_msg[:200],
            source_digest=digest,
            emotion_discrete=emotion.discrete,
            emotion_valence=emotion.valence,
            emotion_intensity=emotion.intensity,
            significance=significance,
            anchor=anchor,
            tags=tags,
            follow_up_resolved=bool("提醒" in user_msg or _STOP.search(user_msg) or
                                    _MOVE.search(user_msg) or _RESULT.fullmatch(user_msg) or
                                    (_TOPIC.search(user_msg) and _DAY.search(user_msg))),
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

    def _select_recall(self, episode):
        text = self._format_recall(episode)
        self._last_recalled = episode if text else None
        return text

    def maybe_recall(self, text: str, emotion: EmotionState) -> Optional[str]:
        """概率性回忆——"突然想起来"

        触发条件：
        1. 强关联: 当前话题与某个情景记忆高度相关 (概率 70%)
        2. 情感触发: 当前情感状态与某个情景记忆相似 (概率 20%)
        3. 随机回忆: 没有触发条件，就是突然想起来 (概率 3%)

        Returns:
            自然语言的回忆文本，或 None
        """
        self._refresh()
        if not self._episodes:
            return None

        self._last_recalled = None
        # 强关联触发
        strong_matches = self.recall(text, emotion, threshold=0.6, limit=1)
        if strong_matches and random.random() < 0.7:
            ep = strong_matches[0]
            # 回访闭环（2026-10-27）：想起不算用上，不在此处计数 ——
            # 这条记忆挂到本轮（_last_recalled），回复落了由
            # confirm_usage_reply 对账，真用上才 used_count +1。
            return self._select_recall(ep)

        # 情感触发
        if emotion.intensity > 0.5:
            emotion_matches = [
                ep for ep in self._episodes
                if ep.emotion_discrete == emotion.discrete
                and abs(ep.emotion_valence - emotion.valence) < 0.3
            ]
            if emotion_matches and random.random() < 0.2:
                ep = random.choice(emotion_matches)
                return self._select_recall(ep)

        # 随机回忆
        if random.random() < 0.03:
            recent = [ep for ep in self._episodes if ep.significance > 0.5]
            if recent:
                ep = random.choice(recent)
                return self._select_recall(ep)

        return None

    @locked_state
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
            self._refresh()
            ep = next((e for e in self._episodes if e.timestamp == ep.timestamp), ep)
            ep.used_count += 1
            self._save()
            return ep
        except Exception:
            return None  # 对账失败只是少强化一次

    @locked_state
    def observe_follow_up(self, text, now=None, *, submission_id="", previous=""):
        """只处理有明确指向的更新；允许对方在被追问之前先报结果。"""
        self._refresh()
        now = now or datetime.now()
        text = text.strip()
        if (not text or "提醒" in text or text.endswith(("吗", "么", "？", "?"))
                or re.search(r"(?:假如|假设|如果|要是|没有|不用去|不需要去|不(?:去|打算))[，, ]*[^。！？]{0,12}(?:面试|考试|答辩|比赛|复查|汇报|手术)", text)):
            return
        topics = set(_TOPIC.findall(text))
        if len(topics) > 1:
            return
        topic = next(iter(topics), "")
        stopping = _STOP.search(text)
        clause = re.split(r"[！!。；;，,]", text, maxsplit=1)[0].strip()
        finished = _RESULT.fullmatch(clause)
        if finished and not topic:
            anchors = set(_TOPIC.findall(previous))
            if len(anchors) != 1:
                return
            topic = anchors.pop()
        moving = _MOVE.search(text)
        date_text = text[moving.start():] if moving else text
        corrected = re.search(r"不是[^，,。]{1,12}[，, ]+是(.+)", text)
        if corrected:
            moving = corrected
            date_text = corrected.group(1)
        due = _follow_up_time(date_text, now)
        if re.search(r"还没定|未定|不确定|可能|也许|待定", date_text):
            due = ""
        if stopping or finished or moving:
            matches = [ep for ep in self._episodes if not ep.follow_up_resolved and
                       (ep.follow_up_topic or any(t in ep.tags for t in _FOLLOW_UP_TAGS)) and
                       (not topic or topic in ep.user_msg)]
            if not topic:
                # “别问我密码”和“作业改周五交”不应落在唯一的那场面试上。
                reference = re.fullmatch(
                    r"(?:这件事|这个事|这事|那个事|那个|它)?[，, ]*(?:又|已经|暂时|先)?"
                    r"(?:改(?:到|在|期|时间)?|推迟|推到|延期|提前|别(?:再)?问|不用(?:再)?问|不要(?:再)?问|取消)"
                    r"(?:到|在)?(?:今天|明天|后天|(?:下)?(?:周|星期|礼拜)[一二三四五六日天])?"
                    r"(?:早上|上午|中午|下午|晚上)?(?:了|啦)?[！!。 ]*", text)
                if not finished and not reference and not (corrected and due and _DAY.search(corrected.group(0))):
                    return
                scheduled = [ep for ep in matches if ep.follow_up_topic]
                matches = scheduled or matches
            if len(matches) != 1:
                return
            ep = matches[0]
            if stopping or finished:
                ep.follow_up_resolved = True
            else:
                ep.follow_up_due = due
                ep.care_only = not bool(due)
                ep.follow_up_asked = False
            ep.follow_up_revision += 1
            ep.follow_up_update = text[:200]
        elif topic and (due or re.match(r"(?:我(?:很|有点|真的)?)?(?:担心|害怕|紧张|焦虑)", text)):
            if submission_id and any(ep.follow_up_submission == submission_id for ep in self._episodes):
                return
            if any(ep.follow_up_resolved and ep.follow_up_due == due and ep.follow_up_topic == topic
                   for ep in self._episodes):
                return
            same = [ep for ep in self._episodes if ep.follow_up_topic == topic
                    and not ep.follow_up_resolved and (ep.follow_up_due == due or
                    (not ep.follow_up_due and (ep.follow_up_revision or ep.care_only)))]
            if len(same) == 1:
                ep = same[0]
                if ep.follow_up_due != due:
                    ep.follow_up_due = due
                    ep.care_only = not bool(due)
                    ep.follow_up_revision += 1
                    ep.follow_up_update = text[:200]
                    self._save()
                return
            # 单独记录明确日程，模型静默或生成失败也不漏掉事项。
            self._episodes.append(Episode(timestamp=now.isoformat(), user_msg=text[:200],
                                          significance=0.6, tags=[topic],
                                          follow_up_topic=topic, follow_up_due=due,
                                          follow_up_submission=submission_id,
                                          care_only=not bool(due)))
            self._episodes = self._episodes[-self._max_episodes:]
        else:
            return
        self._save()

    def open_concerns(self):
        self._refresh()
        return [ep for ep in reversed(self._episodes)
                if ep.follow_up_topic and not ep.follow_up_resolved]

    def get_follow_ups(self, now=None) -> List[Episode]:
        self._refresh()
        now = now or datetime.now()
        due = []
        for ep in self._episodes:
            if ep.follow_up_resolved or ep.follow_up_asked or ep.care_only:
                continue
            if not ep.follow_up_topic and not any(tag in ep.tags for tag in _FOLLOW_UP_TAGS):
                continue
            if ep.follow_up_revision and not ep.follow_up_due:
                continue  # 改期但新时间不明，等用户再提。
            try:
                after = (datetime.fromisoformat(ep.follow_up_due) if ep.follow_up_due else
                         datetime.fromisoformat(ep.timestamp) + timedelta(days=1))
                if timedelta(0) <= now - after <= timedelta(days=7):
                    due.append(ep)
            except (ValueError, TypeError):
                continue
        return due

    def follow_up_current(self, result, *, delivered=False, allowed=None):
        self._refresh()
        return any(ep.timestamp == result["episode"] and not ep.follow_up_resolved
                   and (delivered or not ep.follow_up_asked)
                   and ep.follow_up_revision == result["revision"]
                   and (allowed is None or allowed(ep)) for ep in self._episodes)

    @locked_state
    def mark_asked(self, result):
        if self.follow_up_current(result):
            ep = next(ep for ep in self._episodes if ep.timestamp == result["episode"])
            ep.follow_up_asked = True
            self._save()

    @locked_state
    def mark_resolved(self, episode: Episode):
        self._refresh()
        for ep in self._episodes:
            if ep.timestamp == episode.timestamp:
                ep.follow_up_resolved = True
                self._save()
                break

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
                return decayed_significance(ep.significance, days, ep.used_count)
            except Exception:
                return ep.significance

        # 本轮已走单条回忆通道的锚点，不再占用情景摘要名额。
        candidates = (e for e in self._episodes if not (e.anchor and e is self._last_recalled))
        important = sorted(candidates, key=_decayed_significance, reverse=True)[:limit]
        if not important:
            return ""

        parts = []
        for ep in important:
            time_str = self._relative_time(ep.timestamp)
            if ep.follow_up_update:
                parts.append(f"- {time_str}提过「{ep.user_msg[:45]}」，后来补充「{ep.follow_up_update[:45]}」")
                continue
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

    def _format_recall(self, episode: Episode) -> Optional[str]:
        """将回忆格式化为自然语言"""
        if episode.follow_up_resolved or episode.follow_up_asked or episode.follow_up_topic or episode.follow_up_revision:
            return None  # 由事件跟进处理，随机回忆不再另追问一次。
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

    def _fade_unused(self, now):
        changed = False
        for ep in self._episodes:
            if not ep.faded and ep.used_count == 0 and ep.age(now) > timedelta(hours=72):
                ep.significance *= 0.5
                ep.faded = True
                changed = True
        if changed:
            self._save()

    @locked_state
    def promote(self, episode, storage):
        """仅成功写入或拿到同一事件的 SQL 回执才标记，JSON 保存失败可安全重试。"""
        from .keyword_extractor import extract_keywords
        from .write_gate import WriteGate
        self._refresh()
        ep = next((e for e in self._episodes if e.timestamp == episode.timestamp
                   and e.user_msg == episode.user_msg and e.ai_msg == episode.ai_msg
                   and e.source_digest == episode.source_digest), None)
        if ep is None or not ep.ready(datetime.now()):
            return False
        owner = self._contact_id or f"owner:{self._persona}"
        from .memory_feedback import matches
        if any(matches(ep.user_msg, rule) or matches(ep.ai_msg, rule)
               for rule in storage.memory_rules(self._persona, owner)):
            return False
        identity = json.dumps([ep.timestamp, ep.user_msg, ep.ai_msg, ep.source_digest])
        payload = dict(persona_id=self._persona, user_msg=ep.user_msg, ai_msg=ep.ai_msg,
                       significance=min(1.0, ep.significance + 0.15), emotion=ep.emotion_discrete,
                       episode_key=hashlib.sha256(identity.encode()).hexdigest(),
                       source_digest=ep.source_digest, **extract_keywords(ep.user_msg))
        _, _, rid = WriteGate(storage).admit_memory(payload, owner, source="promoted")
        if not rid:
            return False
        ep.promoted = True
        try:
            self._save()
        except OSError:
            ep.promoted = False
            logger.warning("升级标记保存失败，下次将核对数据库回执")
            return False
        return True

    @locked_state
    def promote_due(self, storage):
        self._refresh()
        now = datetime.now()
        self._fade_unused(now)
        return sum(self.promote(ep, storage) for ep in self._episodes if ep.ready(now))

    async def maintain_in_background(self, storage):
        import asyncio
        try:
            await asyncio.to_thread(self.promote_due, storage)
        except Exception:
            logger.warning("情景升级未完成，保留原情景待重试", exc_info=True)

    def needs_maintenance(self):
        now = datetime.now()
        return any(ep.ready(now) or (not ep.faded and ep.used_count == 0
                   and ep.age(now) > timedelta(hours=72)) for ep in self._episodes)

    def _refresh(self):
        try:
            signature = state_signature(self._persistence_path)
        except OSError:
            return
        if getattr(self, "_file_sig", None) != signature:
            self._load()

    @locked_state
    def _load(self):
        """从磁盘加载情景记忆"""
        if not self._persistence_path.exists():
            return
        try:
            self._file_sig = state_signature(self._persistence_path)
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._episodes = [Episode.from_dict(ep) for ep in data.get("episodes", [])]
            self._fade_unused(datetime.now())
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
            self._file_sig = state_signature(self._persistence_path)
        except OSError:
            self._file_sig = None
            raise
