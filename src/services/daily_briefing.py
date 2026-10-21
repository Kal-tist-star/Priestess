"""智能早报服务 — 每天第一次聊天时生成个性化早报

内容：
  - 天气信息
  - 待跟进事项（之前提到的计划/承诺）
  - 距离上次聊天的时间
  - 关系状态摘要
  - 里程碑进度

存储：data/memories/{persona}_briefing.json（记录上次早报时间）
"""

import json
from datetime import datetime
from typing import Dict, Optional, List
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


class DailyBriefing(SyncedJsonState):
    """智能早报服务

    落盘契约（2026-10-21 B 路线第三批）：`last_briefing_date` 决定"今天这段
    开场白说过没有"。两个 ChatManager 各持一份的话，桌面端说过的早报
    QQ 侧还会再说一遍，同一天同一个人被问候两次。
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_briefing.json"
        self._file_sig = None
        self._data = {
            "last_briefing_date": "",
            "last_chat_time": "",
        }
        self._load()
        self._note_signature()

    def should_show_briefing(self) -> bool:
        """判断是否应该显示早报"""
        self._refresh()
        today = datetime.now().strftime("%Y-%m-%d")
        return self._data.get("last_briefing_date") != today

    def generate(self, weather: Dict = None,
                 follow_ups: List[str] = None,
                 relationship_stage: str = "",
                 intimacy: float = 0,
                 exchange_count: int = 0,
                 unlocked_milestones: int = 0,
                 total_milestones: int = 0) -> Optional[str]:
        """生成早报文本

        Returns:
            早报文本，或 None（如果不需要）
        """
        if not self.should_show_briefing():
            return None

        now = datetime.now()
        parts = []

        # 问候
        hour = now.hour
        if hour < 6:
            greeting = "夜猫子，还没睡呢"
        elif hour < 9:
            greeting = "早安"
        elif hour < 12:
            greeting = "上午好"
        elif hour < 14:
            greeting = "中午好"
        elif hour < 18:
            greeting = "下午好"
        elif hour < 22:
            greeting = "晚上好"
        else:
            greeting = "夜深了"

        persona_greetings = {
            "银狼": f"{greeting}，起了？",
            "普瑞赛斯": f"{greeting}。新的一天，希望一切顺利。",
            "凯尔希": f"{greeting}。状态怎么样。",
            "流萤": f"{greeting}呀~ 今天也要加油哦",
        }
        parts.append(persona_greetings.get(self._persona, f"{greeting}"))

        # 距离上次聊天
        last_chat = self._data.get("last_chat_time")
        if last_chat:
            try:
                last_dt = datetime.fromisoformat(last_chat)
                gap = now - last_dt
                if gap.days > 0:
                    parts.append(f"距离上次聊天已经{gap.days}天了")
                elif gap.seconds > 3600:
                    hours = gap.seconds // 3600
                    parts.append(f"距离上次聊天已经{hours}小时了")
            except Exception:
                pass

        # 天气
        if weather:
            temp = weather.get("temp", "")
            desc = weather.get("desc", "")
            city = weather.get("city", "")
            if temp:
                parts.append(f"今天{city} {temp}°C {desc}")

        # 待跟进事项
        if follow_ups:
            parts.append(f"你之前提到的「{follow_ups[0]}」，后来怎么样了？")

        # 关系状态
        if relationship_stage and intimacy > 0:
            stage_names = {
                "stranger": "刚认识",
                "acquaintance": "认识中",
                "friend": "朋友",
                "close": "好朋友",
                "bestie": "无话不谈",
            }
            stage_name = stage_names.get(relationship_stage, relationship_stage)
            parts.append(f"我们的关系: {stage_name}（{intimacy:.0f}/100）")

        # 里程碑进度
        if unlocked_milestones > 0 and total_milestones > 0:
            parts.append(f"已解锁 {unlocked_milestones}/{total_milestones} 个里程碑")

        # 昨日异常(报障回路 C): 只认**今天写的** digest, 防陈年旧账复读
        try:
            from ..utils.crash_digest import read_digest_brief_line
            crash_line = read_digest_brief_line()
            if crash_line:
                parts.append(crash_line)
        except Exception:
            pass

        # 更新状态（写前再同步一次：should_show_briefing 到这里的这几百毫秒里
        # 对方可能刚写过 last_chat_time，整份覆盖会把它抹掉）
        self._refresh()
        self._data["last_briefing_date"] = now.strftime("%Y-%m-%d")
        self._save()

        return "\n".join(parts)

    def update_last_chat_time(self):
        """更新最后聊天时间"""
        self._refresh()
        self._data["last_chat_time"] = datetime.now().isoformat()
        self._save()

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                base = {"last_briefing_date": "", "last_chat_time": ""}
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
