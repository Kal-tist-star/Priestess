# -*- coding: utf-8 -*-
"""生活模拟层（批次 6, B 方案）—— sleep-time 让她「自己过生活」

设计:
· 懒触发: 每轮对话检查距上次模拟 ≥ _MIN_GAP_HOURS(默认 4h) → 后台跑一次;
  开关 PURESIS_LIFE_SIM(默认 1, 判定在调用方); 仅 API 提供商(同 fact_extractor);
· 日程表: config/persona_life_schedules.py 按角色人设定制时段活动池,
  采样排除上次活动(连续性), 未登记角色走 default 兜底;
· 生成: LLM 以「时段+事件+她的心情+最近对话」写一两句第一人称生活片段,
  贴人设口吻 —— mood 作输入影响语气(生活事件反向改写 mood 状态面 = 后续项,
  涉及 mood_engine 状态侵入, 本版不做);
· 产出: {persona}_life.json(recent 片段 cap 5 + last_activity + last_sim),
  注入 prompt「你刚才的生活」段(P2, 空 → 零预算);
· 与 episodic 的融合 / proactive 素材池引用 = 观察期后续, 本版不动 episodic;
· 失败静默; 测试路径可注入(不碰真实 data/)。
"""
import copy
import json
import random
import re
from datetime import datetime

from config.persona_life_schedules import get_slot

_MIN_GAP_HOURS = 4
_RECENT_CAP = 5
_FRAG_MIN, _FRAG_MAX = 8, 80


def build_prompt(persona_name: str, slot: dict, activity: str,
                 mood_desc: str, recent_dialog: str) -> str:
    """构造生活片段生成提示词: 第一人称 + 人设口吻 + 具体不空泛"""
    hh = datetime.now().strftime("%H:%M")
    lines = [
        f"你是{persona_name}。用一两句话写下你刚才在做什么、顺带在想什么。",
        "要求：第一人称、贴合你的说话习惯、写具体的事（别空泛）、不超过 60 字。",
        "只输出正文，不要引号，不要任何其他内容。\n",
        f"[当前时段] {slot['label']} {hh}",
        f"[日程事件] 你{activity}",
    ]
    if mood_desc:
        lines.append(f"[你的心情] {mood_desc}")
    if recent_dialog:
        lines.append(f"[最近你和他的对话]\n{recent_dialog[:200]}")
    return "\n".join(lines)


def parse_fragment(text: str) -> str:
    """鲁棒清洗: 剥围栏/引号 → 校验长度(_FRAG_MIN.._FRAG_MAX) → 不合格返回 """""
    if not text:
        return ""
    t = re.sub(r"```[a-zA-Z]*", "", text).strip()
    t = t.strip().strip("\"'“”‘’「」『』").strip()
    if not (_FRAG_MIN <= len(t) <= _FRAG_MAX):
        return ""
    return t


def pick_activity(slot: dict, exclude: str = None) -> str:
    """从时段池采样, 排除上次活动(连续性); 池单元素时直接返回"""
    pool = [a for a in slot["activities"] if a != exclude] or list(slot["activities"])
    return random.choice(pool)


class LifeSimulator:
    """per-persona 生活片段管理器: 装载/落盘/注入文本/冷却判定"""

    def __init__(self, persona: str, path=None):
        from ..utils.path_utils import project_root
        self._persona = persona
        self._path = path or (project_root() / "data" / "memories" / f"{persona}_life.json")
        self._data = {"recent": [], "last_activity": None, "last_sim": None}
        self._load()

    @property
    def data(self) -> dict:
        return self._data

    def should_run(self, now: datetime = None, min_gap_hours: int = _MIN_GAP_HOURS) -> bool:
        """懒触发判定: 首次(无 last_sim)必跑; 距上次 ≥ min_gap_hours 才跑"""
        if not self._data.get("last_sim"):
            return True
        try:
            last = datetime.fromisoformat(self._data["last_sim"])
        except (TypeError, ValueError):
            return True
        now = now or datetime.now()
        return (now - last).total_seconds() >= min_gap_hours * 3600

    def apply(self, fragment: str, activity: str, now: datetime = None) -> bool:
        """落盘: recent 追加(cap) + last_activity + last_sim; 原子覆盖写"""
        if not fragment:
            return False
        now = now or datetime.now()
        recent = list(self._data.get("recent") or [])
        recent.append(fragment)
        data = {
            "recent": recent[-_RECENT_CAP:],
            "last_activity": activity,
            "last_sim": now.isoformat(),
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = str(self._path) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            import os
            os.replace(tmp, self._path)
            self._data = data
            return True
        except Exception:
            return False

    def get_life_text(self) -> str:
        """注入格式: 最近一条生活片段; 空 → ""(零预算)"""
        recent = self._data.get("recent") or []
        if not recent:
            return ""
        return "## 你刚才的生活\n" + recent[-1]

    def _load(self):
        try:
            if not self._path.exists():
                return
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                recent = data.get("recent")
                self._data = {
                    "recent": [r for r in recent if isinstance(r, str)] if isinstance(recent, list) else [],
                    "last_activity": data.get("last_activity"),
                    "last_sim": data.get("last_sim"),
                }
        except Exception:
            pass


async def maybe_simulate(api_client, persona_manager, persona_name: str,
                         mood_desc: str = "", recent_dialog: str = "",
                         now: datetime = None, path=None) -> str:
    """懒触发编排: 冷却判定 → 时段采样 → LLM → 清洗 → 落盘。失败静默返回 ""。

    开关(PURESIS_LIFE_SIM)与仅 API 提供商判定在调用方(chat_manager)。
    """
    try:
        sim = LifeSimulator(persona_name, path=path)
        if not sim.should_run(now):
            return ""
        slot = get_slot(persona_name, (now or datetime.now()).hour)
        activity = pick_activity(slot, exclude=sim.data.get("last_activity"))
        analyst = copy.copy(persona_manager.get_persona(persona_name))
        analyst.system_prompt = (
            f"你是{persona_name}。按用户消息里的要求写生活片段，只输出正文。"
        )
        analyst.temperature = 0.9
        response = await api_client.chat(
            messages=[{
                "role": "user",
                "content": build_prompt(persona_name, slot, activity,
                                        mood_desc, recent_dialog),
            }],
            persona=analyst,
            scene="compact",
        )
        fragment = parse_fragment(response or "")
        if not fragment:
            return ""
        sim.apply(fragment, activity, now=now)
        return fragment
    except Exception:
        return ""
