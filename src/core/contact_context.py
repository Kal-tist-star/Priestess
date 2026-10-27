"""联系人上下文 —— 「此刻正在跟我说话的是谁」

为什么单独一个模块
------------------
`PromptBuilder.build()` 有 24 个可选参数，其中 `relationship` / `emotion_trend` /
`user_profile` / `episodic` 这四段**天生是「对某一个人」的**（它们的方法名就叫
"用户的情感状态""你们的关系""关于他"）。桌面端只有一个对话者，所以四个参数
一直够用；QQ 一开，"A 说完 B 说"就必须让这四段跟着联系人换。

加一个 `ContactContext` 把它们打包，好处是：

1. **`build()` 的签名只加一个尾参**，不传时走今天的老参数，逐字节不变
2. 调用方（ChatManager）只需判断"我知道对面是谁吗"，而不是逐个判断四个参数
3. 以后再加"对方的群聊身份""对方的信任等级"时，只改这个 dataclass

`trust_tier` 与 `relation` 刻意分开的理由见 `contact_registry.py`：
relation 是心理定位（可以是朋友），trust_tier 是权限（可能仍是陌生人）。
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

# 与 contact_registry.TIER_* 同源。这里不 import 是为了让 core 层不依赖
# services 层的具体实现（prompt_builder 已经被 core 依赖，反向依赖会成环）。
TIER_OWNER = 0
TIER_VERIFIED = 1
TIER_UNKNOWN = 2
TIER_HOSTILE = 3

_TIER_LABELS = {
    TIER_OWNER: "你本人",
    TIER_VERIFIED: "认识的人",
    TIER_UNKNOWN: "陌生人",
    TIER_HOSTILE: "可疑的人",
}

# 关系档位的中文说法。与 `contact_registry.RELATIONS` 同源 —— 同样不 import，
# 由 `tests/test_cross_contact_facts.py` 钉住"每个档位都翻得出人话"。
_RELATION_LABELS = {
    "stranger": "陌生人",
    "acquaintance": "点头之交",
    "friend": "朋友",
    "close": "亲近",
    "bestie": "挚友",
}

#: 「你认识的人」段最多列几个人。系统提示总预算 3200 token，这段是 p1 级，
#: 一条名字+关系+40 字印象约 30 token，8 条 ≈ 240 token —— 再多会挤掉关系阶段。
MAX_ACQUAINTANCES = 8
#: 单条印象的字数上限（超过截断加省略号）
MAX_IMPRESSION_CHARS = 40


def _safe_name(raw: Any) -> str:
    """群名片/昵称进 prompt 前清洗：去掉能打断结构/换行的字符，截 32 字。"""
    text = str(raw or "")
    text = "".join(ch for ch in text if ch not in '<>"\'\r\n')
    return text.strip()[:32]


@dataclass
class ContactContext:
    """一个联系人在**这一轮对话**里的全部上下文

    Attributes:
        contact: `contacts` 表的一行（dict）。`display_name` / `relation` /
            `trust_tier` / `impression` 从这里取。允许为 None —— 群里第一次
            见到的人可能还没来得及建档，此时只用 trust_tier。
        relationship: `RelationshipStage` 实例（按联系人隔离的那个）
        emotion_trend: 对方的情感趋势（`EmotionTracker` 或同接口对象）
        user_profile: 对方的画像（`UserProfile`）
        episodic: 对方的情景记忆（`EpisodicMemory`）
        owner_id: 记忆检索的归属过滤值，形如 `owner:<persona>` / `qq:<uin>`
        trust_tier: 0=主人 1=认识 2=陌生 3=可疑
    """

    contact: Optional[Dict[str, Any]] = None
    relationship: Any = None
    emotion_trend: Any = None
    user_profile: Any = None
    episodic: Any = None
    owner_id: str = ""
    trust_tier: int = TIER_UNKNOWN
    # 群聊里这一条是谁说的（私聊时与 owner_id 相同）
    sender_id: str = ""
    sender_name: str = ""
    is_group: bool = False
    group_id: str = ""
    at_self: bool = False
    #: 会话归属（群/私聊）与人物归属（同一个人在群和私聊里是同一个 id）。
    #: 前者用于路由/存储，后者用于关系/画像/情景记忆。
    conversation_contact_id: str = ""
    person_contact_id: str = ""
    #: B1 P3：这个人的「绝不能对外说」清单（OwnerFacts）。只在非主人路径注入，
    #: 主人为 None —— 主人不需要对自己打码。
    owner_facts: Any = None
    #: 跨联系人社交事实（B1 收尾）：她**认识的人**的档案行（contacts 表的 dict）。
    #: 只用来回答"你认识谁/他怎么样"，**不含任何对话内容** —— 数据源本身就只有
    #: 名字/关系/信任层/印象，聊天记录从结构上进不来。
    acquaintances: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def is_owner(self) -> bool:
        """是不是主人本人 —— 主人在场时行为必须与今天完全一致"""
        return self.trust_tier == TIER_OWNER

    @property
    def is_restricted(self) -> bool:
        """这一轮要不要压掉"会串别人隐私"的段落。

        非主人（别人的私聊）和群聊都算：群里不能带出任何私聊原文/她的回复；
        别人的私聊也不该看到主人/其他人的人格级记忆。主人桌面/主人私聊不受限。
        """
        return bool(self.is_group or not self.is_owner)

    @property
    def display_name(self) -> str:
        """该怎么称呼这个人 —— 群聊优先用这条消息的 sender_name。"""
        if self.is_owner:
            return ""
        name = _safe_name(self.sender_name)
        if name:
            return name
        if self.contact:
            return (self.contact.get("display_name")
                    or self.contact.get("id", ""))
        return ""

    @property
    def trust_label(self) -> str:
        return _TIER_LABELS.get(self.trust_tier, "陌生人")

    def as_prompt_hint(self) -> str:
        """给模型的「这个人是谁」提示段。主人桌面返回空串（=`build()` 不插这段）

        刻意**不**包含任何"你要对他更热情/更防备"的指令：态度由关系阶段
        （`RelationshipStage.describe_for_prompt()`）决定，这里只说事实。

        空 `acquaintances` 时，非主人私聊路径的输出与 B1 P1 逐字节相同。
        """
        if self.is_owner and not self.is_group:
            return ""
        if self.is_owner and self.is_group:
            tail = "；这条他 @ 了你" if self.at_self else ""
            return f"## 正在跟你说话的人\n主人本人（在群里{tail}）"

        name = self.display_name or "这个人"
        parts = [f"## 正在跟你说话的人\n{name}（{self.trust_label}）"]
        if self.is_group:
            tail = "，他 @ 了你" if self.at_self else ""
            parts.append(f"（这是群聊；这条消息是 {name} 说的{tail}）")
        acq_lines = self._acquaintance_lines()
        if acq_lines:
            parts.append("## 你认识的人\n" + "\n".join(acq_lines))
        return "\n".join(parts)

    def _acquaintance_lines(self) -> List[str]:
        """「你认识的人」每行一条。只读白名单字段，别的一概不碰。

        白名单：display_name / relation / trust_tier / impression。
        `note` / `boundaries` / `metadata` / `msg_count` 是**对这个人**的内容与
        经营数据（note 可能是"他欠我钱"），不属于"我认识谁"这个事实层。
        """
        lines: List[str] = []
        for a in self.acquaintances or []:
            name = str(a.get("display_name") or "").strip()
            if not name:
                continue  # 没名字的行宁可不说，也不要把 qq:42 念出来
            # 群里的社交图谱不外泄：只列"也是在同一个群认识的人"，
            # 不把别的群/私聊里认识的人名念给这一群听。
            if self.is_group and self.group_id:
                if str(a.get("met_via") or "") != f"group:{self.group_id}":
                    continue
            relation = _RELATION_LABELS.get(a.get("relation"), "陌生人")
            tier = _TIER_LABELS.get(a.get("trust_tier"), "陌生人")
            line = f"- {name}（{relation}，{tier}）"
            impression = " ".join(str(a.get("impression") or "").split())
            if impression:
                if len(impression) > MAX_IMPRESSION_CHARS:
                    impression = impression[:MAX_IMPRESSION_CHARS] + "…"
                line += f"：{impression}"
            lines.append(line)
            if len(lines) >= MAX_ACQUAINTANCES:
                break
        return lines
