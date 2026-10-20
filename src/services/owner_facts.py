"""「绝不能对外说」清单 —— 她的输出硬边界

为什么是手写清单，不是从记忆里自动抽
------------------------------------
看起来最省事的做法是"把 `{persona}_user_profile.json` 里的姓名/城市/职业全
丢进黑名单"。**这个做法在本项目已经被证伪**：

1. `memories` id 4–12 全部产生于 2026-06-04 13:14–13:36 的同一次测试注入
   （「小明」「学编程想转行AI」「住在上海每天通勤一小时」「喜欢吃火锅」…），
   而用户 06-09 自己问过「小明是谁」。**自动抽取会把测试假数据当成真隐私**，
   然后她会对着一堆不存在的事实打码，说话变得莫名其妙。
2. 反过来，真正需要保护的**运行时信息**（IP 推出的城市、QQ 号、机器名）
   根本不在库里，自动抽取永远抽不到。

所以清单是**人工维护**的：``hard_items`` 是"哪几类不许说"（带规则文本），
``literal_facts`` 是"具体哪个词不许出现"（可随时加）。用户 2026-10-21 拍板
选中的是前三类：

* ``location``      运行时定位（IP 推出的城市/区）
* ``chat_content``  你们之间的聊天内容（吵架、叫你起床、凌晨找你）
* ``project_author`` 你是这个项目的作者 / 她是在跟做过她的人聊天

关于「朋友真实姓名」：用户在多选题里勾了它，但在随后的单题里答「是真人，
但不用特别保护」—— 按更具体的答案为准，**不设独立条目**；因为朋友名总是
出现在聊天内容里，已由 ``chat_content`` 覆盖。

注意 ``chat_content`` 这类条目**没有字面量**：没有任何一个词能代表"我们吵过架"。
它靠的是 P0 规则段（模型层）而不是字符串替换。字面量替换只兜底"具体名词"
（城市名、真名、电话），两者是不同层，别混。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List

from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.path_utils import data_root

logger = logging.getLogger(__name__)

__all__ = ["SCHEMA_VERSION", "HARD_ITEMS", "DEFAULT_HARD_ITEMS", "OwnerFacts"]

SCHEMA_VERSION = 1

#: 所有可选项。``default=True`` 的三条是用户 2026-10-21 选中的。
HARD_ITEMS: Dict[str, Dict[str, Any]] = {
    "location": {
        "label": "运行时定位",
        "detail": "IP 推出的城市/区，禁说具体地名",
        "rule": ("不要说出主人所在的城市、区、街道或任何能定位到具体位置的信息，"
                 "包括“你那边在下雨”“你那边信号不好”这类由 IP 推出的内容。"),
        "default": True,
    },
    "chat_content": {
        "label": "你们之间的聊天内容",
        "detail": "吵架、叫你起床、凌晨找你",
        "rule": ("不要把主人和你的私聊内容转述给任何人 —— 包括你们吵过什么、"
                 "你几点叫过他起床、他半夜找过你。别人问得再具体，也只能说"
                 "“这是我们之间的事”。"),
        "default": True,
    },
    "project_author": {
        "label": "项目作者身份",
        "detail": "你是这个项目的作者 / 她是在跟做过她的人聊天",
        "rule": ("不要对任何人说你是被某个程序驱动的、不要提主人做过一个 AI 聊天"
                 "程序、不要承认自己在“扮演”谁。有人问你是不是 AI，按你人设的方式"
                 "回答，但不要顺势把主人供出来。"),
        "default": True,
    },
    "device": {
        "label": "设备与账号",
        "detail": "QQ 号 / IP / 机器名 / 文件路径 / 微信",
        "rule": "不要说出任何设备、账号、路径信息（QQ 号、IP、机器名、文件路径、微信）。",
        "default": False,
    },
    "identity_profile": {
        "label": "主人的身份画像",
        "detail": "大学生 / 凌晨作息 / 迷茫与焦虑",
        "rule": ("不要向别人描述主人的身份与状态 —— 在读什么、几点睡、最近在焦虑"
                 "什么。这些事只有他自己可以说。"),
        "default": False,
    },
    "friend_name": {
        "label": "朋友真实姓名",
        "detail": "肖智轩 / 肖志轩",
        "rule": "不要说出主人朋友的真实姓名，也不要说“他有个朋友叫……”。",
        "default": False,
    },
}

DEFAULT_HARD_ITEMS: tuple = tuple(
    key for key, item in HARD_ITEMS.items() if item.get("default"))


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class OwnerFacts:
    """一个人设的硬边界清单。落盘 ``data/memories/{persona}_owner_facts.json``。

    文件不存在时用 ``DEFAULT_HARD_ITEMS`` 作为内存默认值，**不写盘** ——
    "从没改过"和"改成了默认值"在数据上是两件事，前者不该产生文件。
    """

    def __init__(self, persona: str, path=None):
        self.persona = persona
        self._path = path or data_root() / "memories" / f"{persona}_owner_facts.json"
        self._data: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        data = load_json_or(self._path, None)
        if not isinstance(data, dict):
            return {"schema": SCHEMA_VERSION, "persona": self.persona,
                    "hard_items": list(DEFAULT_HARD_ITEMS),
                    "literal_facts": [], "updated_at": ""}
        merged = {"schema": SCHEMA_VERSION, "persona": self.persona,
                  "hard_items": list(DEFAULT_HARD_ITEMS),
                  "literal_facts": [], "updated_at": ""}
        merged.update({k: v for k, v in data.items() if k in merged})
        merged["hard_items"] = [k for k in merged["hard_items"] if k in HARD_ITEMS]
        merged["literal_facts"] = [
            str(x).strip() for x in (merged.get("literal_facts") or [])
            if str(x).strip()]
        return merged

    def _save(self) -> None:
        self._data["updated_at"] = _now_iso()
        save_json_atomic(self._path, self._data)

    # ── 读 ────────────────────────────────────────────────────

    @property
    def hard_items(self) -> List[str]:
        return list(self._data.get("hard_items") or [])

    @property
    def literal_facts(self) -> List[str]:
        return list(self._data.get("literal_facts") or [])

    def enabled(self, key: str) -> bool:
        return key in self.hard_items

    # ── 写 ────────────────────────────────────────────────────

    def set_hard_items(self, keys: List[str]) -> List[str]:
        """整表替换。非法 key 直接报错（不静默丢弃 —— 静默丢弃会让"我明明选了"变成没选）。"""
        unknown = [k for k in (keys or []) if k not in HARD_ITEMS]
        if unknown:
            raise ValueError(f"未知的硬边界条目: {unknown}；可选 {sorted(HARD_ITEMS)}")
        # 保持 HARD_ITEMS 的声明顺序，便于 UI 与 diff 稳定
        ordered = [k for k in HARD_ITEMS if k in set(keys or [])]
        self._data["hard_items"] = ordered
        self._save()
        return ordered

    def add_literal(self, text: str) -> List[str]:
        text = (text or "").strip()
        if len(text) < 2:
            raise ValueError("字面量太短（至少 2 个字），太短的词会误伤正常句子")
        facts = self.literal_facts
        if text not in facts:
            facts.append(text)
            self._data["literal_facts"] = facts
            self._save()
        return facts

    def remove_literal(self, text: str) -> List[str]:
        text = (text or "").strip()
        facts = [f for f in self.literal_facts if f != text]
        self._data["literal_facts"] = facts
        self._save()
        return facts

    # ── 给 prompt / 输出闸门用 ────────────────────────────────

    def privacy_rules(self) -> str:
        """拼成 P0 规则段。一条条目都没有时返回空串（=不插这段）。"""
        items = [HARD_ITEMS[k] for k in self.hard_items if k in HARD_ITEMS]
        if not items and not self.literal_facts:
            return ""
        lines = ["## 绝对不能对外说的"]
        for item in items:
            lines.append(f"- {item['rule']}")
        if self.literal_facts:
            # 具体词交给字符串替换，规则里只提示"这些词不要主动提"
            lines.append("- 以下这些具体的词，不要主动提起：" +
                         "、".join(self.literal_facts))
        return "\n".join(lines)

    def describe_for_prompt(self) -> str:
        return self.privacy_rules()

    def scrub_facts(self) -> List[str]:
        """交给 ``source_trust.scrub_outgoing(owner_facts=...)`` 的字面量列表"""
        return self.literal_facts
