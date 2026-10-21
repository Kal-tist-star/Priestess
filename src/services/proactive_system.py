"""主动消息系统 + 沉默决策器

让AI偶尔主动发消息，而不是永远等用户开口。

触发条件：
1. 时间触发：早上好、中午吃饭了吗、晚上早点睡
2. 事件触发：上次说的事有后续了吗
3. 情感触发：感觉你最近不太开心
4. 寂寞触发：长时间没互动
5. 沉默决策：有时候不回复也是表达
"""

import json
import random
from datetime import datetime
from typing import Optional
from ..utils.path_utils import data_root


# 最少间隔 30 分钟没主动说过话才允许再说
_MIN_GAP_SEC = 1800


class ProactiveSystem:
    """主动消息系统

    用法：
        proactive = ProactiveSystem("银狼", mood_engine, episodic_memory)
        msg = proactive.check()  # 返回 None 或 {"content": "...", "type": "..."}
    """

    def __init__(self, persona: str, mood_engine=None, episodic_memory=None,
                 screen_service=None):
        self._persona = persona
        self._mood = mood_engine
        self._episodic = episodic_memory
        self._screen = screen_service   # 游戏事件源（批次 10「她在观战」, 可 None）
        self._last_game_event: Optional[datetime] = None  # 事件触发独立冷却 60s
        self._last_proactive: Optional[datetime] = None
        self._last_check: datetime = datetime.now()
        self._persistence_path = (
            data_root() / "memories" / f"{persona}_proactive.json"
        )
        self._file_sig: Optional[int] = None
        self._load()

    def _refresh(self) -> None:
        """采纳磁盘上别的实例写过的 `last_proactive`（人设级状态，多实例共用）。

        桌面端和 QQ 侧各持一个实例。没有这一步，"30 分钟最少间隔"只在各自
        进程内成立 —— 两边各发一条，她就会连着刷两次。文件比内存新就重读。
        """
        try:
            sig = self._persistence_path.stat().st_mtime_ns
        except OSError:
            return
        if sig != self._file_sig:
            self._load()

    def check(self) -> Optional[dict]:
        """检查是否应该主动发消息

        Returns:
            None 如果不需要主动发消息
            {"content": str, "type": str, "priority": float} 如果需要
        """
        now = datetime.now()
        self._refresh()

        # 最少间隔30分钟
        if self._last_proactive:
            gap = (now - self._last_proactive).total_seconds()
            if gap < _MIN_GAP_SEC:
                return None

        # 检查各触发条件（按优先级排序）
        checks = [
            self._check_game_event(now),       # 游戏大事件（批次 10「她在观战」, 最高优先）
            self._check_night_care(now),       # 深夜关心
            self._check_morning(now),           # 早安
            self._check_mealtime(now),          # 饭点
            self._check_loneliness(now),        # 寂寞
            self._check_follow_up(),            # 事件追询
            self._check_random(now),            # 随机触发
        ]

        for result in checks:
            if result:
                self._last_proactive = now
                self._save()
                return result

        self._last_check = now
        self._save()
        return None

    def should_reply(self, message: str, mood: str = "calm") -> bool:
        """沉默决策——决定是否要回复

        真人会"已读不回"的场景：
        1. 对方发了一个表情包，没什么好回的
        2. 对方说了"嗯"、"哦"等终结话题的词
        3. 故意冷落（生气时）
        4. 不知道怎么回

        Returns:
            True = 要回复, False = 不回复
        """
        # 一定回复的场景
        if self._is_direct_question(message):
            return True
        if self._is_emotional_need(message):
            return True
        if len(message) > 10:
            return True

        # 可能不回复的场景（大幅降低不回复概率，避免用户体验差）
        if mood == "cold" and random.random() < 0.08:
            return False

        if mood == "annoyed" and random.random() < 0.05:
            return False

        if self._is_conversation_ender(message) and random.random() < 0.1:
            return False

        if self._is_just_emoji(message) and random.random() < 0.1:
            return False

        return True

    # ── 时间触发 ──

    def _check_morning(self, now: datetime) -> Optional[dict]:
        """早安消息（8-9点）"""
        if now.hour < 8 or now.hour > 9:
            return None

        persona_templates = {
            "银狼": [
                "起了？",
                "早啊，昨晚几点睡的",
                "（打了个哈欠） 早",
                "你居然起得来",
            ],
            "普瑞赛斯": [
                "早安。昨晚睡得好吗？",
                "你来了。新的一天，希望一切顺利。",
            ],
            "凯尔希": [
                "早。别忘了吃早饭。",
                "起了？状态怎么样。",
            ],
            "流萤": [
                "早上好呀~ 今天也要加油哦",
                "早安！昨晚睡得好吗？",
            ],
        }
        templates = persona_templates.get(self._persona, ["早"])
        return {"content": random.choice(templates), "type": "早安", "priority": 0.7}

    def _check_mealtime(self, now: datetime) -> Optional[dict]:
        """饭点消息（12-13点，18-19点）"""
        if now.hour in (12, 13):
            templates = ["吃了吗", "午饭吃什么", "该吃饭了吧", "饿了吗"]
            return {"content": random.choice(templates), "type": "午饭", "priority": 0.5}
        if now.hour in (18, 19):
            templates = ["晚饭吃啥", "吃了吗", "该吃饭了"]
            return {"content": random.choice(templates), "type": "晚饭", "priority": 0.4}
        return None

    # ── 游戏事件触发（批次 10「她在观战」）──
    _GAME_EVENT_TEMPLATES = {
        "combat_start": [
            "打起来了？稳住，战况随时报我。",
            "交火了？深呼吸，报个点，我帮你盯。",
            "听见动静了——别浪，打好你自己的节奏。",
        ],
        "combat_end": [
            "打完了？赢没赢，说来听听。",
            "枪声停了——收拾战场还是继续摸？",
            "活下来了？说说刚才什么情况。",
        ],
        "extraction_available": [
            "撤离点开了——包里值钱的话，考虑跑路吗？",
            "撤离窗口出现了。贪还是走，你来定，我都在。",
            "能撤了。记住：活着带出来才算赚。",
        ],
        "mission_fail": [
            "……人没事吧。装备丢了能再攒，人别垮。",
            "下把再战。这局就当交学费了。",
            "别看回放了，先喘口气。",
        ],
    }
    _GAME_EVENT_COOLDOWN_SEC = 60

    def _check_game_event(self, now: datetime) -> Optional[dict]:
        """游戏大事件主动插话（批次 10「她在观战」）

        感知层(screen_service)在战况突变(交战开始/结束/撤离点出现/任务失败)
        时推入 pending_events —— 本触发器消费最新事件, 用事件模板池生成
        简短反应。独立冷却 60s(游戏节奏快, 防刷屏); LLM 角色化短评留待
        proactive 异步化(登记后续)。
        """
        if self._screen is None or not getattr(self._screen, "game_active", False):
            return None
        if self._last_game_event:
            gap = (now - self._last_game_event).total_seconds()
            if gap < self._GAME_EVENT_COOLDOWN_SEC:
                self._screen.pending_events.clear()  # 冷却期内事件直接放弃, 防积压突刺
                return None
        if not self._screen.pending_events:
            return None
        event = self._screen.pending_events[-1]  # 最新事件
        self._screen.pending_events.clear()
        self._last_game_event = now
        templates = self._GAME_EVENT_TEMPLATES.get(
            event["type"],
            ["看见画面有动静，打完这波跟我说一声。"],
        )
        return {
            "content": random.choice(templates),
            "type": "游戏事件",
            "priority": 0.9,
        }

    def _check_night_care(self, now: datetime) -> Optional[dict]:
        """深夜关心（23点后）"""
        if now.hour < 23 and now.hour >= 1:
            return None

        persona_templates = {
            "银狼": [
                "还不睡？",
                "你明天不上班是吧",
                "都几点了还不睡",
                "（瞥了眼时间） 你这是要通宵？",
            ],
            "普瑞赛斯": [
                "夜深了。早点休息吧。",
                "还没有休息吗？身体很重要。",
            ],
            "凯尔希": [
                "这个点还不睡？明天不想活了？",
                "去睡觉。这不是建议。",
            ],
            "流萤": [
                "还没睡吗？明天会很累的……",
                "晚安……早点休息哦",
            ],
        }
        templates = persona_templates.get(self._persona, ["晚了，早点睡"])
        return {"content": random.choice(templates), "type": "晚安", "priority": 0.8}

    def _check_loneliness(self, now: datetime) -> Optional[dict]:
        """寂寞触发"""
        if not self._mood or not self._mood.check_loneliness():
            return None

        persona_templates = {
            "银狼": [
                "人呢",
                "？忙去了？",
                "（盯着屏幕发呆）",
                "在干嘛",
            ],
            "普瑞赛斯": [
                "你在吗？",
                "……没有你的消息。",
            ],
            "凯尔希": [
                "在忙？",
                "有空回个消息。",
            ],
            "流萤": [
                "在做什么呀？",
                "好久没聊了呢",
            ],
        }
        templates = persona_templates.get(self._persona, ["在吗"])
        return {"content": random.choice(templates), "type": "寂寞", "priority": 0.6}

    # ── 事件追询 ──

    def _check_follow_up(self) -> Optional[dict]:
        """事件追询——追问上次提到的事"""
        if not self._episodic:
            return None

        follow_ups = self._episodic.get_follow_ups()
        if not follow_ups:
            return None

        # 选择最老的待跟进事件
        oldest = min(follow_ups, key=lambda e: e.timestamp)

        # 至少过了一天才追问
        try:
            ep_time = datetime.fromisoformat(oldest.timestamp)
            if (datetime.now() - ep_time).days < 1:
                return None
        except Exception:
            return None

        # 生成追问消息
        content = self._generate_follow_up(oldest.user_msg, oldest.tags)
        self._episodic.mark_resolved(oldest)

        return {"content": content, "type": "追问", "priority": 0.6}

    def _generate_follow_up(self, original_msg: str, tags: list) -> str:
        """生成自然的追问消息"""
        topic = tags[0] if tags else "那个事"

        persona_templates = {
            "银狼": [
                f"对了，你之前说的那个{topic}，后来怎样了",
                f"（突然想起来） {original_msg[:20]}……结局呢",
                f"上次你说的那个事解决没",
            ],
            "普瑞赛斯": [
                f"之前你提到{topic}……不知现在如何了？",
                f"你上次说的{original_msg[:20]}，有后续吗？",
            ],
            "凯尔希": [
                f"之前那个{topic}，有进展吗",
                f"你上次提的事，处理得怎么样了",
            ],
            "流萤": [
                f"对了，之前你说{original_msg[:20]}……后来怎么样了呀？",
                f"那个{topic}的事，还好吗？",
            ],
        }
        templates = persona_templates.get(self._persona, [f"之前那个{topic}怎么样了"])
        return random.choice(templates)

    # ── 随机触发 ──

    def _check_random(self, now: datetime) -> Optional[dict]:
        """随机触发（3%概率）"""
        if random.random() > 0.03:
            return None

        persona_templates = {
            "银狼": [
                "无聊",
                "你在干嘛",
                "（薯片掉了）",
                "今天没什么意思",
                "发现个好玩的……算了懒得说",
            ],
            "普瑞赛斯": [
                "……想聊聊吗？",
                "不知道为什么，突然想和你说说话。",
            ],
            "凯尔希": [
                "在忙什么",
                "有空聊聊吗",
            ],
            "流萤": [
                "在做什么呀？",
                "今天过得怎么样？",
                "嘿嘿，突然想找你聊天",
            ],
        }
        templates = persona_templates.get(self._persona, ["在吗"])
        return {"content": random.choice(templates), "type": "随机", "priority": 0.3}

    # ── 判断方法 ──

    def _is_direct_question(self, message: str) -> bool:
        """是否是直接提问"""
        return message.endswith(("？", "?")) or any(
            w in message for w in ["吗", "呢", "什么", "啥", "怎么", "咋",
                                    "为什么", "为啥", "哪", "谁", "几",
                                    "多少", "可不可以", "能不能", "好不好"]
        )

    def _is_emotional_need(self, message: str) -> bool:
        """是否是情感求助"""
        need_words = ["难过", "伤心", "哭", "害怕", "担心", "焦虑", "烦", "累",
                      "不想", "受不了", "崩溃", "压力", "孤独", "寂寞"]
        return any(w in message for w in need_words)

    def _is_conversation_ender(self, message: str) -> bool:
        """是否是话题终结"""
        enders = ["嗯", "哦", "好吧", "行吧", "知道了", "嗯嗯", "哦哦",
                  "好的", "行", "ok", "OK", "Ok"]
        return message.strip() in enders

    def _is_just_emoji(self, message: str) -> bool:
        """是否只是emoji/表情"""
        import re
        # 移除所有emoji后看是否为空
        cleaned = re.sub(r'[\U0001f600-\U0001f64f\U0001f300-\U0001f5ff'
                         r'\U0001f680-\U0001f6ff\U0001f1e0-\U0001f1ff'
                         r'\U00002702-\U000027b0\U000024c2-\U0001f251'
                         r'\U0001f900-\U0001f9ff\U0001fa00-\U0001fa6f'
                         r'\U0001fa70-\U0001faff\s]+', '', message)
        return len(cleaned.strip()) == 0

    # ── 持久化 ──

    def _load(self):
        if not self._persistence_path.exists():
            self._file_sig = None
            return
        try:
            sig = self._persistence_path.stat().st_mtime_ns
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("last_proactive"):
                self._last_proactive = datetime.fromisoformat(data["last_proactive"])
            self._file_sig = sig
        except (OSError, ValueError, TypeError):
            self._file_sig = None

    def _save(self):
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "persona": self._persona,
                "last_proactive": self._last_proactive.isoformat() if self._last_proactive else None,
                "last_check": datetime.now().isoformat(),
            }
            # 原子写：tmp + fsync + os.replace（见 utils/atomic_json.py）
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._persistence_path, data)
            try:
                self._file_sig = self._persistence_path.stat().st_mtime_ns
            except OSError:
                self._file_sig = None
        except Exception:
            pass
