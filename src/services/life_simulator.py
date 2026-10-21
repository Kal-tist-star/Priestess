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

## 落盘契约（2026-10-21 B 路线第二批）

生活是**人设级**状态, 不是会话级: 她在 QQ 上过了一个下午, 桌面端应该知道。
两个 ChatManager 实例各持一个 LifeSimulator, 所以:

1. **读前先同步**: `_refresh()` 比 `st_mtime_ns`, 文件比内存新就重读。没有这一步,
   桌面端那份缓存会一直显示"上次对话时"的旧片段, 而 QQ 侧早就过了三段生活。
2. **写前先同步**: `apply()` 在追加前也要 `_refresh()`。它是"读旧 + 追加 + 整份覆盖",
   不先重读就会把另一实例刚写进去的片段直接覆盖掉 —— 这不只是"看不到",
   是**真的丢了**。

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
        from ..utils.path_utils import data_root
        self._persona = persona
        self._path = path or (data_root() / "memories" / f"{persona}_life.json")
        self._data = {"recent": [], "last_activity": None, "last_sim": None}
        self._file_sig: int = None
        self._load()

    @property
    def data(self) -> dict:
        self._refresh()
        return self._data

    @property
    def path(self):
        return self._path

    def _refresh(self) -> None:
        """采纳磁盘上别的实例写过的片段（人设级状态，多实例共用）。

        桌面端和 QQ 侧各持一个 LifeSimulator。没有这一步，两边都在"读旧 +
        追加 + 整份覆盖"，先写的那份会被后写的静默盖掉 —— 不是看不到，是丢了。
        写之前也必须先刷新，理由同上。

        `_path` 缺失（`__new__` 造的半对象 / 纯逻辑单测）时直接跳过：这类对象
        没有落点，也就没有"别人的写入"要采纳。
        """
        path = getattr(self, "_path", None)
        if path is None:
            return
        try:
            sig = path.stat().st_mtime_ns
        except OSError:
            return
        if sig != getattr(self, "_file_sig", None):
            self._load()

    def should_run(self, now: datetime = None, min_gap_hours: int = _MIN_GAP_HOURS) -> bool:
        """懒触发判定: 首次(无 last_sim)必跑; 距上次 ≥ min_gap_hours 才跑"""
        self._refresh()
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
        # 先采纳别人的写入再追加，否则整份覆盖会把对方刚写的那条盖掉
        self._refresh()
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
            # 收敛到统一实现（原本自己写 tmp + os.replace，缺 fsync）
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._path, data)
            self._data = data
            try:
                self._file_sig = self._path.stat().st_mtime_ns
            except OSError:
                self._file_sig = None
            return True
        except Exception:
            return False

    def get_life_text(self) -> str:
        """注入格式: 最近一条生活片段; 空 → ""(零预算)"""
        self._refresh()
        recent = self._data.get("recent") or []
        if not recent:
            return ""
        return "## 你刚才的生活\n" + recent[-1]

    def _load(self):
        try:
            if not self._path.exists():
                self._file_sig = None
                return
            sig = self._path.stat().st_mtime_ns
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                recent = data.get("recent")
                self._data = {
                    "recent": [r for r in recent if isinstance(r, str)] if isinstance(recent, list) else [],
                    "last_activity": data.get("last_activity"),
                    "last_sim": data.get("last_sim"),
                }
            self._file_sig = sig
        except Exception:
            self._file_sig = None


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
