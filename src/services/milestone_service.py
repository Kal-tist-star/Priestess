"""关系里程碑系统 — 关系升级庆祝 + 里程碑徽章

里程碑：
  first_chat     — 第一次聊天
  10_exchanges   — 聊了10轮
  50_exchanges   — 聊了50轮
  100_exchanges  — 聊了100轮
  200_exchanges  — 聊了200轮
  stage_upgrade  — 关系阶段升级
  first_night    — 第一次深夜聊天
  first_morning  — 第一次早安
  streak_3       — 连续3天聊天
  streak_7       — 连续7天聊天

存储：data/memories/{persona}_milestones.json
"""

import json
from datetime import datetime
from typing import Dict, List
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


# 里程碑定义
MILESTONES = {
    "first_chat": {
        "name": "初次相遇",
        "desc": "你们的第一次对话",
        "icon": "🌟",
    },
    "10_exchanges": {
        "name": "破冰",
        "desc": "已经聊了10轮了",
        "icon": "💬",
    },
    "50_exchanges": {
        "name": "老朋友",
        "desc": "已经聊了50轮了",
        "icon": "🤝",
    },
    "100_exchanges": {
        "name": "无话不谈",
        "desc": "已经聊了100轮了",
        "icon": "❤️",
    },
    "200_exchanges": {
        "name": "灵魂伴侣",
        "desc": "已经聊了200轮了",
        "icon": "💖",
    },
    "stage_upgrade": {
        "name": "关系升级",
        "desc": "你们的关系更近了一步",
        "icon": "⬆️",
    },
    "first_night": {
        "name": "夜猫子",
        "desc": "第一次深夜聊天（凌晨后）",
        "icon": "🌙",
    },
    "first_morning": {
        "name": "早起鸟",
        "desc": "第一次早上聊天（7点前）",
        "icon": "🌅",
    },
    "streak_3": {
        "name": "三天打鱼",
        "desc": "连续3天都聊了天",
        "icon": "🔥",
    },
    "streak_7": {
        "name": "一周不落",
        "desc": "连续7天都聊了天",
        "icon": "⭐",
    },
}


class MilestoneService(SyncedJsonState):
    """关系里程碑服务

    落盘契约（2026-10-21 B 路线第三批）：`unlocked` / `chat_days` 是"读旧 +
    追加 + 整份覆盖"。桌面端和 QQ 侧都会在聊天时推进，不先刷新就写会
    把对方刚解锁的里程碑又打回未解锁，同一条庆祝弹两遍。
    """

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_milestones.json"
        self._file_sig = None
        self._data = {
            "unlocked": {},       # {"milestone_id": {"time": str, "notified": bool}}
            "exchange_count": 0,
            "chat_days": [],      # ["2024-01-15", "2024-01-16", ...]
            "last_stage": "",
        }
        self._load()
        self._note_signature()

    def check(self, exchange_count: int, current_stage: str,
              current_hour: int = None) -> List[Dict]:
        """检查是否触发新里程碑

        Returns:
            [{"id": str, "name": str, "desc": str, "icon": str}]
        """
        self._refresh()   # 写前同步
        if current_hour is None:
            current_hour = datetime.now().hour

        today = datetime.now().strftime("%Y-%m-%d")
        new_milestones = []

        # 更新聊天天数
        if today not in self._data["chat_days"]:
            self._data["chat_days"].append(today)
            # 只保留最近 30 天
            self._data["chat_days"] = self._data["chat_days"][-30:]

        self._data["exchange_count"] = exchange_count

        # 第一次聊天
        if exchange_count >= 1:
            new_milestones.extend(self._try_unlock("first_chat"))

        # 轮数里程碑
        for count, ms_id in [(10, "10_exchanges"), (50, "50_exchanges"),
                              (100, "100_exchanges"), (200, "200_exchanges")]:
            if exchange_count >= count:
                new_milestones.extend(self._try_unlock(ms_id))

        # 关系阶段升级
        if current_stage != self._data["last_stage"] and self._data["last_stage"]:
            new_milestones.extend(self._try_unlock("stage_upgrade"))
        self._data["last_stage"] = current_stage

        # 时间里程碑
        if current_hour >= 0 and current_hour < 5:
            new_milestones.extend(self._try_unlock("first_night"))
        if current_hour >= 5 and current_hour < 7:
            new_milestones.extend(self._try_unlock("first_morning"))

        # 连续聊天天数
        streak = self._calculate_streak()
        if streak >= 3:
            new_milestones.extend(self._try_unlock("streak_3"))
        if streak >= 7:
            new_milestones.extend(self._try_unlock("streak_7"))

        self._save()
        return new_milestones

    def get_unlocked(self) -> List[Dict]:
        """获取所有已解锁的里程碑"""
        self._refresh()
        result = []
        for ms_id, info in self._data["unlocked"].items():
            ms = MILESTONES.get(ms_id, {})
            result.append({
                "id": ms_id,
                "name": ms.get("name", ms_id),
                "desc": ms.get("desc", ""),
                "icon": ms.get("icon", "🏆"),
                "time": info.get("time", ""),
            })
        return sorted(result, key=lambda x: x["time"])

    def get_summary_text(self) -> str:
        """获取里程碑摘要（注入 prompt）"""
        unlocked = self.get_unlocked()
        if not unlocked:
            return ""

        icons = [m["icon"] for m in unlocked[-5:]]  # 最近 5 个
        return f"## 已解锁的里程碑\n{''.join(icons)} ({len(unlocked)}个)"

    def _try_unlock(self, ms_id: str) -> List[Dict]:
        """尝试解锁里程碑"""
        if ms_id in self._data["unlocked"]:
            return []

        self._data["unlocked"][ms_id] = {
            "time": datetime.now().isoformat(),
            "notified": False,
        }
        ms = MILESTONES.get(ms_id, {})
        logger.info(f"里程碑解锁: {ms.get('name', ms_id)}")
        return [{"id": ms_id, **ms}]

    def _calculate_streak(self) -> int:
        """计算连续聊天天数"""
        if not self._data["chat_days"]:
            return 0

        days = sorted(self._data["chat_days"], reverse=True)
        streak = 1
        for i in range(1, len(days)):
            d1 = datetime.strptime(days[i-1], "%Y-%m-%d")
            d2 = datetime.strptime(days[i], "%Y-%m-%d")
            if (d1 - d2).days == 1:
                streak += 1
            else:
                break
        return streak

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                base = {"unlocked": {}, "exchange_count": 0,
                        "chat_days": [], "last_stage": ""}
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
