"""话题链追踪器 — 维护最近的话题序列

功能：
  - 自动从对话中提取话题
  - 检测话题切换
  - 维护最近 5 个话题的链
  - 注入 prompt 让 AI 知道"我们刚才在聊什么"

存储：内存 + data/memories/{persona}_topics.json
"""

import json
from datetime import datetime
from typing import List, Dict, Optional
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)

# 话题关键词映射
_TOPIC_PATTERNS = {
    "游戏": ["游戏", "打游戏", "开黑", "排位", "上分", "段位", "赢了", "输了", "MVP", "carry",
              "原神", "王者", "LOL", "吃鸡", "steam", "switch", "PS5", "手游", "端游"],
    "工作": ["工作", "上班", "加班", "老板", "同事", "项目", "开会", "摸鱼", "内卷", "996",
              "工资", "升职", "辞职", "面试", "offer"],
    "学习": ["学习", "考试", "作业", "课", "大学", "考研", "论文", "毕业", "挂科", "成绩"],
    "感情": ["喜欢", "爱", "分手", "在一起", "暗恋", "表白", "恋爱", "男朋友", "女朋友",
              "对象", "约会", "吵架", "复合"],
    "美食": ["吃", "喝", "食堂", "外卖", "做饭", "好吃", "奶茶", "火锅", "烧烤", "减肥"],
    "娱乐": ["电影", "音乐", "综艺", "小说", "漫画", "追剧", "B站", "抖音", "直播", "演唱会"],
    "健康": ["累", "困", "生病", "医院", "睡", "运动", "感冒", "发烧", "失眠", "焦虑"],
    "科技": ["手机", "电脑", "代码", "编程", "AI", "数码", "苹果", "华为", "小米"],
    "天气": ["天气", "下雨", "出太阳", "冷", "热", "下雪", "台风"],
    "日常": ["起床", "洗澡", "打扫", "搬家", "快递", "购物", "逛街"],
    "吐槽": ["烦", "累", "气死", "受不了", "崩溃", "无语", "离谱", "逆天"],
    "分享": ["告诉你", "跟你说", "你知道吗", "居然", "竟然", "没想到"],
}


class TopicChain(SyncedJsonState):
    """话题链追踪器

    落盘契约（2026-10-21 B 路线第三批）：`_chain` 是"读旧 + 追加 + 整份覆盖"。
    桌面端和 QQ 侧各持一份，不先刷新就写会把对方刚聊出的话题整条抹掉。
    """

    MAX_CHAIN_LENGTH = 5

    def __init__(self, persona: str):
        self._persona = persona
        self._chain: List[Dict] = []  # [{"topic": str, "time": str, "msg": str}]
        self._path = data_root() / "memories" / f"{persona}_topics.json"
        self._file_sig = None
        self._load()
        self._note_signature()

    def update(self, user_msg: str) -> Optional[str]:
        """从用户消息中提取话题并更新链

        Returns:
            如果检测到话题切换，返回切换描述；否则返回 None
        """
        self._refresh()   # 写前同步
        topic = self._extract_topic(user_msg)
        if not topic:
            return None

        # 检查是否和最近的话题相同
        if self._chain and self._chain[-1]["topic"] == topic:
            return None  # 同一话题，不更新

        # 话题切换
        old_topic = self._chain[-1]["topic"] if self._chain else None

        self._chain.append({
            "topic": topic,
            "time": datetime.now().isoformat(),
            "msg": user_msg[:50],
        })

        # 保持链长度
        if len(self._chain) > self.MAX_CHAIN_LENGTH:
            self._chain = self._chain[-self.MAX_CHAIN_LENGTH:]

        self._save()

        if old_topic and old_topic != topic:
            return f"从「{old_topic}」切换到「{topic}」"
        return None

    def get_context_text(self) -> str:
        """获取话题链的 prompt 注入文本"""
        self._refresh()
        if not self._chain:
            return ""

        topics = [item["topic"] for item in self._chain]
        if len(topics) == 1:
            return f"## 当前话题\n你们正在聊：{topics[0]}"

        recent = topics[-3:]  # 最近 3 个
        return f"## 话题轨迹\n最近聊过的话题：{' → '.join(recent)}"

    def get_current_topic(self) -> Optional[str]:
        """获取当前话题"""
        self._refresh()
        return self._chain[-1]["topic"] if self._chain else None

    def _extract_topic(self, text: str) -> Optional[str]:
        """从文本中提取话题"""
        # 按优先级匹配
        for topic, keywords in _TOPIC_PATTERNS.items():
            for kw in keywords:
                if kw in text:
                    return topic
        return None

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            chain = data.get("chain", [])
            # 只保留最近 24 小时的话题
            cutoff = datetime.now().timestamp() - 86400
            self._chain = [
                item for item in chain
                if self._parse_time(item.get("time", "")) > cutoff
            ]
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, {
                "persona": self._persona,
                "chain": self._chain,
                "updated": datetime.now().isoformat(),
            })
            self._note_signature()
        except Exception:
            pass

    @staticmethod
    def _parse_time(ts: str) -> float:
        try:
            return datetime.fromisoformat(ts).timestamp()
        except Exception:
            return 0
