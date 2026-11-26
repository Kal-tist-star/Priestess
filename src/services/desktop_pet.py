"""电子宠物行为引擎 — 桌面小精灵

功能：
  - 随机行为：眨眼、走动、跳跃、坐下、发呆
  - 情感驱动：开心时跳舞、难过时低头、生气时跺脚
  - 互动触发：鼠标靠近时反应、点击时互动
  - 时间感知：早上问候、晚上犯困、深夜睡觉

用法：
    pet = DesktopPet(persona="银狼")
    pet.update()  # 每帧调用
"""

import random
import time
from typing import Dict
from ..utils.logger import get_logger

log = get_logger(__name__)

# 行为定义
BEHAVIORS = {
    "idle": {"icon": "😐", "duration": (2, 5), "desc": "发呆"},
    "blink": {"icon": "😑", "duration": (0.1, 0.3), "desc": "眨眼"},
    "walk": {"icon": "🚶", "duration": (3, 8), "desc": "走动"},
    "jump": {"icon": "⬆️", "duration": (0.5, 1), "desc": "跳跃"},
    "sit": {"icon": "🧘", "duration": (5, 15), "desc": "坐下"},
    "stretch": {"icon": "🙆", "duration": (2, 4), "desc": "伸懒腰"},
    "yawn": {"icon": "🥱", "duration": (1, 3), "desc": "打哈欠"},
    "look_around": {"icon": "👀", "duration": (2, 5), "desc": "东张西望"},
}

MOOD_BEHAVIORS = {
    "happy": {
        "dance": {"icon": "💃", "duration": (3, 6), "desc": "跳舞"},
        "spin": {"icon": "🌀", "duration": (1, 3), "desc": "转圈"},
        "bounce": {"icon": "🎈", "duration": (2, 4), "desc": "蹦跳"},
    },
    "sad": {
        "droop": {"icon": "😢", "duration": (3, 8), "desc": "低头"},
        "sigh": {"icon": "💨", "duration": (1, 2), "desc": "叹气"},
        "hide": {"icon": "🫣", "duration": (5, 10), "desc": "躲起来"},
    },
    "annoyed": {
        "stomp": {"icon": "🦶", "duration": (1, 2), "desc": "跺脚"},
        "pout": {"icon": "😤", "duration": (2, 5), "desc": "撅嘴"},
        "ignore": {"icon": "🙄", "duration": (3, 6), "desc": "不理你"},
    },
    "lonely": {
        "pace": {"icon": "🚶", "duration": (5, 10), "desc": "来回踱步"},
        "stare_window": {"icon": "🪟", "duration": (3, 8), "desc": "看窗外"},
        "check_phone": {"icon": "📱", "duration": (2, 4), "desc": "看手机"},
    },
}

# 人设行为偏好
PERSONA_PREFERENCES = {
    "银狼": {
        "frequent": ["idle", "yawn", "sit", "stretch"],
        "rare": ["dance", "jump"],
        "style": "慵懒、爱打游戏",
    },
    "流萤": {
        "frequent": ["blink", "look_around", "bounce"],
        "rare": ["stomp", "ignore"],
        "style": "温柔、好奇",
    },
    "凯尔希": {
        "frequent": ["idle", "sit", "look_around"],
        "rare": ["dance", "spin"],
        "style": "沉稳、专业",
    },
    "普瑞赛斯": {
        "frequent": ["idle", "look_around", "sit"],
        "rare": ["jump", "bounce"],
        "style": "沉静、温柔",
    },
    "大肥鱼": {
        "frequent": ["idle", "sit", "blink"],
        "rare": ["dance", "jump"],
        "style": "毒舌嘴硬、贪吃、懒得动",
    },
}


class DesktopPet:
    """电子宠物行为引擎"""

    def __init__(self, persona: str = "银狼"):
        self._persona = persona
        self._current_behavior = "idle"
        self._behavior_start = time.time()
        self._behavior_duration = 3.0
        self._current_icon = "😐"
        self._mood = "calm"
        self._last_interaction = time.time()
        self._idle_counter = 0

    def set_mood(self, mood: str):
        """设置心情"""
        self._mood = mood

    def set_persona(self, persona: str):
        """切换人设"""
        self._persona = persona

    def interact(self):
        """用户互动时调用"""
        self._last_interaction = time.time()
        self._idle_counter = 0

        # 随机反应
        reactions = {
            "happy": ["😊", "🥰", "💕"],
            "calm": ["😊", "👋", "✨"],
            "sad": ["🥺", "😢", "💧"],
            "annoyed": ["😒", "🙄", "😤"],
            "lonely": ["🥹", "🫂", "💖"],
        }
        icons = reactions.get(self._mood, ["😊"])
        return random.choice(icons)

    def update(self) -> Dict:
        """每帧更新，返回当前行为状态

        Returns:
            {"icon": str, "behavior": str, "desc": str}
        """
        now = time.time()

        # 检查是否需要切换行为
        if now - self._behavior_start > self._behavior_duration:
            self._pick_new_behavior()
            self._behavior_start = now
            # 随机持续时间
            min_dur, max_dur = self._behavior_duration, self._behavior_duration * 2
            self._behavior_duration = random.uniform(0.5, max(min_dur, 5))

        # 长时间无互动（3分钟+）触发互动
        if now - self._last_interaction > 180:
            self._idle_counter += 1
            if self._idle_counter > 10 and random.random() < 0.3:
                self._idle_counter = 0
                return {
                    "icon": "💬",
                    "behavior": "talk",
                    "desc": self._get_idle_message(),
                }

        return {
            "icon": self._current_icon,
            "behavior": self._current_behavior,
            "desc": self._get_behavior_desc(),
        }

    def _pick_new_behavior(self):
        """选择新行为"""
        prefs = PERSONA_PREFERENCES.get(self._persona, {})

        # 心情行为优先
        mood_behaviors = MOOD_BEHAVIORS.get(self._mood, {})
        if mood_behaviors and random.random() < 0.3:
            behavior = random.choice(list(mood_behaviors.keys()))
            self._current_behavior = behavior
            self._current_icon = mood_behaviors[behavior]["icon"]
            return

        # 正常行为
        behaviors = list(BEHAVIORS.keys())
        # 去掉不喜欢的
        if prefs.get("rare"):
            behaviors = [b for b in behaviors if b not in prefs["rare"]]

        self._current_behavior = random.choice(behaviors)
        self._current_icon = BEHAVIORS[self._current_behavior]["icon"]

    def _get_behavior_desc(self) -> str:
        """获取行为描述"""
        all_behaviors = {**BEHAVIORS}
        for mood_behs in MOOD_BEHAVIORS.values():
            all_behaviors.update(mood_behs)

        beh = all_behaviors.get(self._current_behavior, BEHAVIORS["idle"])
        return beh.get("desc", "发呆")

    def _get_idle_message(self) -> str:
        """获取空闲时消息"""
        messages = {
            "银狼": ["无聊……", "打个游戏？", "你人呢", "啧"],
            "普瑞赛斯": ["你在吗？", "……", "有点想你"],
            "凯尔希": ["在忙？", "有空吗", "嗯"],
            "流萤": ["在做什么呀？", "好久没聊了呢", "嘿嘿"],
            "大肥鱼": ["哦。", "喂食呢？", "还活着？", "戳什么戳。"],
        }
        msgs = messages.get(self._persona, ["在吗"])
        return random.choice(msgs)
