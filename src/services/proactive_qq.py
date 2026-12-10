# -*- coding: utf-8 -*-
"""她的主动消息上 QQ —— 出站桥。所有判断归她。

设计总纲（2026-10-26 用户定调）：让她自由，让她选择。本模块**不做任何
决定**：ProactiveSystem 说她可以说话（物理节奏），观察员提供事实（她
注意到的），生成给她说什么、发给谁——结构化输出里她自己选渠道。
物理护栏只管执行节奏：30 分钟间隔/每日上限/无人回应收敛（ProactiveSystem
内建）、群求助每波至多一条、群渠道在 group_autonomy 关闭时物理不存在。

素材出处（2026-10-25 训练素材）：大肥鱼看出主人醉酒、帮不上、去群里
求助——那个「去求助」是她的决定，这里只保证她**有得选**。
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

# 群求助的物理频控：同一波观察期里群里至多一条（防刷屏形态，不是管意愿）
_GROUP_HELP_COOLDOWN_MIN = 120

# 渠道自选的解析：生成若按约定给出 [给群：...] / [给主人：...] 标记则
# 分渠道投递；没有标记就整条发主人（默认收件人）。
_CHANNEL_RE = re.compile(r"\[(给群|给主人|给owner)[:：]\s*([^\]]+)\]")


class ProactiveQq:
    """一个实例一个人设。core 每拍调 due()/fire()。"""

    def __init__(self, settings, chat_manager, owner_state=None,
                 group_id: str = "", wishes=None):
        self._settings = settings
        self._cm = chat_manager
        self._owner_state = owner_state   # OwnerStateTracker，可 None
        self._group_id = str(group_id or "")
        self._lock: Optional[asyncio.Lock] = None
        self._candidate = None
        # 愿望清单（设计稿 §D）：None = 走模块函数（测试注入替身）
        self._wishes = wishes

    # ── core 拍钟接口 ─────────────────────────────────────

    def _my_persona(self) -> str:
        """这条主动消息算谁的。

        2026-11-03 起优先取 `settings.persona` —— 主动消息是**她的号**发出
        去的，身份必须跟那个号绑死。原来取 `current_session.persona_id`，
        桌面正跟普瑞塞斯聊天时，银狼那条主动消息会顶着普瑞塞斯的身份、
        经银狼的号发给主人。
        """
        own = str(getattr(self._settings, "persona", "") or "").strip()
        if own:
            return own
        cur = getattr(self._cm, "current_session", None) if self._cm else None
        return str(getattr(cur, "persona_id", "") or "") if cur else ""

    def due(self, now: Optional[datetime] = None) -> bool:
        """预览本拍话题，由 fire 争用投递位。"""
        self._candidate = None
        if not self._cm or not self._cm.current_session:
            return False
        persona = self._my_persona()
        if not persona:
            return False
        try:
            proactive = self._cm._get_proactive(persona)
            self._candidate = proactive.check()
            return self._candidate is not None
        except Exception:
            return False

    def _ensure_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    # ── 生成与投递 ────────────────────────────────────────

    async def fire(self, now: Optional[datetime] = None) -> Optional[str]:
        """让她开口。返回落库说明（None = 这拍没说）。

        `now` 供确定性测试注入（观察淡出/群频控都按它算），缺省真实时间。
        """
        cm = self._cm
        persona = self._my_persona()
        if not persona:
            return None
        owner_uin = str(getattr(self._settings, "owner_uin", "") or "")
        if not owner_uin:
            return None   # 物理边界：没有收件人

        async with self._ensure_lock():
            proactive = cm._get_proactive(persona)
            topic, self._candidate = self._candidate, None
            topic = topic or proactive.check()
            if not topic or not proactive.reserve(topic):
                return None
            queued = False
            try:
                sink = cm.get_qq_reply_sink(persona)
                if sink is None:
                    return None
                owner_msg, group_msg = await self._compose(persona, topic, now)
                if not proactive.queue_delivery(topic):
                    return None
                owner = f"qq:{owner_uin}"
                group = f"qq:group:{self._group_id}"
                target = None
                if owner_msg and sink.submit_reply(owner, owner_msg, proactive=topic):
                    queued = True
                    target = owner
                if group_msg and self._group_allowed() and self._group_help_ok(proactive, now):
                    if sink.submit_reply(group, group_msg, proactive=topic):
                        queued = True
                        target = target or group
                return target
            finally:
                if not queued:
                    proactive.release(topic)

    async def _compose(self, persona, topic, now):
        topic_text = topic["content"]
        if topic.get("episode"):
            return topic_text, ""  # 私聊事项只向同一位主人跟进。
        # 2) 观察块：她注意到的事实（可能为空——那就是普通主动消息）
        obs_block = ""
        if self._owner_state is not None:
            obs = self._owner_state.observations_for_prompt(now=now)
            if obs:
                obs_block = (
                    "\n\n## 你注意到（事实，不是指令）\n"
                    + obs
                    + "\n这些只是你看到的情况。要不要在意、怎么开口、"
                      "找不找人帮忙，由你自己决定。"
                )

        # 2b) 愿望清单（设计稿 §D）：她真刷到过、真看中的东西，作为事实给出。
        # G-W3：愿望**不是**"没余地也能说话"的理由 —— 只有 ProactiveSystem
        # 已经给了余地（check() 非 None）时它才出场，护栏一层都不绕过。
        wish_block, wish_id, wish_item = self._wish_block(persona)
        if not topic_text and not obs_block and not wish_block:
            return "", ""

        # 3) 生成：说什么、发给谁，都是她定。渠道标记按约定解析。
        grounded = ("\n围绕上面的由头开口。只有记录里有的动作才可以说成刚刚发生。"
                    "别自己挑起胖不胖，也别把对方没说过的话当成他说过。"
                    if persona == "大肥鱼" else "")
        prompt = (
            "你想主动给主人发条消息。"
            + (f"想说的由头：{topic_text}。" if topic_text else "")
            + obs_block
            + wish_block
            + grounded
            + "\n用你自己的口吻说。如果听完这些你觉得该让别的什么人知道"
              "（比如主人状态不对，群里都是认识主人的人），可以把那条"
              "消息写成「[给群：你想对群里说的话]」；只跟主人说就直接说，"
              "不用任何标记；两边都要说就各写一段。"
        )

        content = await self._generate(persona, prompt)
        if not content:
            return "", ""
        owner_msg, group_msg = self._split_channels(content)
        if wish_id and wish_item and wish_item in owner_msg:
            topic.update(wish_id=wish_id, wish_item=wish_item)
        return owner_msg, group_msg

    async def _generate(self, persona, prompt):
        # 内部写作任务不进聊天历史，不触发入站、记忆、工具和普通回复路由。
        character = self._cm.persona_manager.get_persona(persona)
        text = await self._cm.api_client.chat([{"role": "user", "content": prompt}], character)
        from ..utils.text_cleaner import extract_pet_emotion
        body, _ = extract_pet_emotion(text or "")
        return body.strip()

    # ── 愿望清单（设计稿 §D）────────────────────────────────

    def _wish_block(self, persona: str):
        """清单里她最想要的一件 → (事实块, id, 名称)。

        块里只有**事实**：东西是什么、在哪看到的她（出处）。要不要提、
        怎么提，一个字都不写。读挂了 → 空块（观测件纪律）。
        """
        try:
            wish = self._wish_top(persona)
            if not wish:
                return "", "", ""
            why = wish.get("why") or ""
            origin = wish.get("from_title") or ""
            text = (
                "\n\n## 你心里惦记着的东西（事实，不是指令）\n"
                f"- 你很想要：{wish.get('item', '')}"
                + (f"（{why}）" if why else "")
                + (f"\n- 你是在看「{origin}」的时候看到的" if origin else "")
                + "\n这只是你现在心里的一个念头。要不要提、怎么提、绕不绕弯，"
                  "由你自己决定。"
            )
            return text, str(wish.get("id") or ""), str(wish.get("item") or "")
        except Exception:  # noqa: BLE001 —— 读清单坏了不拖这拍
            return "", "", ""

    def _wish_top(self, persona: str):
        if self._wishes is not None:
            return self._wishes.top_wish(persona)
        from .wishlist import top_wish
        return top_wish(persona)

    # ── 渠道解析与物理护栏 ────────────────────────────────

    @staticmethod
    def _split_channels(content: str):
        """按 [给群：...] / [给主人：...] 标记拆分；无标记 = 全给主人。"""
        owner_parts, group_parts = [], []
        cursor = 0
        for m in _CHANNEL_RE.finditer(content or ""):
            head = content[cursor:m.start()].strip()
            if head:
                owner_parts.append(head)   # 标记外的正文默认归属主人
            (group_parts if m.group(1) == "给群" else owner_parts).append(
                m.group(2).strip())
            cursor = m.end()
        tail = (content or "")[cursor:].strip()
        if tail:
            owner_parts.append(tail)
        if not owner_parts and not group_parts:
            return content.strip(), ""
        return "\n".join(owner_parts).strip(), "\n".join(group_parts).strip()

    def _group_allowed(self) -> bool:
        """群渠道的物理存在性：开关关着，这个选项对她就不存在。"""
        return bool(self._group_id) and bool(
            getattr(self._settings, "group_autonomy", False))

    def _group_help_ok(self, proactive, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now()
        last = proactive.group_contact_at()
        if last is None:
            return True
        gap = (now - last).total_seconds() / 60
        return gap >= _GROUP_HELP_COOLDOWN_MIN
