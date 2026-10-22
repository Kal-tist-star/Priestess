"""QQ 入站 → 生成回复 → 投进 outbox 等审。B2.1 之后补的闭环。

## 为什么需要它（这不是"加一行 get_ai_response 就行"）

B2.0 的 `_on_incoming` 只做了一件事：`chat_manager.add_user_message(text)`。
而 `add_user_message` 写的是 `self.current_session` —— **桌面端此刻正打开的那条
会话**。`contact_id` 仅仅被塞进 `message.metadata`，会话归属一个字没变。

后果：朋友在 QQ 上说的一句话，会直接插进你和她的聊天记录里；而
`get_ai_response()` 从头到尾只认 `current_session`，所以她也根本不可能"看见"
一条属于别人的私聊。B2.1 做出来的 outbox → 审核面板 → 发送那条链路因此没有
输入端，一条消息都进不去。

## 做法：QQ 侧一个独立的 ChatManager 视图

`WechatBot` 早在 2026-05 就是这么干的（`wechat_bot.py:89` 自己 new 了一个
`ChatManager`），本模块沿用同一套已验证的形态，理由有两条：

1. **current_session 不能被借来借去**。桌面端的一次生成是 `await` 的，
   QQ 侧如果也去改全局 `current_session`，两边会在同一个 await 点上互相踩。
   独立实例 = 各持一份 current_session，没有共享可变状态。
2. **QQ 会话不应该出现在桌面主界面**。用户已定「她与别人的私聊只看元数据」，
   所以每条私聊有自己的 session（`sessions.metadata.$.contact_id`），
   桌面端那条会话的 id 从头到尾不参与。

代价（必须写清楚，别假装没有）：两个实例都持有 `MoodEngine` / `LifeSimulator` /
`ProactiveSystem` 这些人设级（不是联系人级）的对象，写的是同一批
`{persona}_mood.json` 之类的文件。原子写保证不会写坏，但两边内存里的心情会
各算各的，最后落盘的是"最后写的那个"。这个债在微信桥接上已经存在，不是本期
新欠的；要还只能等 A 线把心情改成事件驱动（`her-own-life` §5）。

## 边界

- **不发送**。回复只进 `outbox`（status=pending），等 L0 审核。这一层永远
  不碰 `QqSender`。
- **群聊**：`group_autonomy=false`（默认）时群里只入库、不出声，与 B2 逐字节
  相同；打开后群里也会生成，且由 sink 侧直接放行（用户 2026-10-22 定的
  「群聊直接自由发，不问」）。节奏由 `group_min_interval_s` 控，被 @ 时应答
  不受它限制 —— 点名叫她还不吭声，那是坏了不是有性格。
- `enabled=false` 时 `build_bridge` 返回 None，本模块根本不会被构造（G-31）。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class QqResponder:
    """把"别人说了一句话"变成"她回了一句话（待审）"。

    一个实例对应一个 QQ 人设。**必须串行**：同一个 QQ 号的会话只有一条，
    两条消息并发生成会让 `get_ai_response` 各自读到半截对话。
    """

    def __init__(self, settings, chat_manager=None):
        self._settings = settings
        self._cm = chat_manager
        self._lock: Optional[asyncio.Lock] = None
        self._bg: set = set()  # 强引用后台任务，CPython 只持弱引用会把任务 GC 掉
        # 每个群上一次开口的时刻（`group_min_interval_s` 用）。只在内存里，
        # 重启后归零 —— 重启本来就该让她"重新进群"一次。
        self._group_last: Dict[str, datetime] = {}
        self.stats: Dict[str, int] = {
            "incoming": 0,
            "replied": 0,
            "empty": 0,
            "skipped": 0,
            "errors": 0,
            "group_spoke": 0,
            "group_cooled": 0,
        }

    # ── 构造 ────────────────────────────────────────────────

    def _ensure_cm(self):
        """惰性建一个独立 ChatManager（与桌面端同库，不同会话视图）。"""
        if self._cm is not None:
            return self._cm
        try:
            from ..core.api_client import APIClient
            from ..core.chat_manager import ChatManager
            from ..models.config import ConfigManager
            from ..models.persona import PersonaManager

            cfg = ConfigManager()
            self._cm = ChatManager(
                api_client=APIClient(cfg),
                persona_manager=PersonaManager(),
                config_manager=cfg,
            )
            logger.info("QQ 侧 ChatManager 已就绪（独立会话视图，同库）")
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 侧 ChatManager 构造失败: %s", exc)
            self._cm = None
        return self._cm

    def _ensure_lock(self) -> asyncio.Lock:
        # asyncio.Lock 必须在有运行中事件循环时创建（3.10+ 才脱钩 loop）
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    # ── 主路径 ──────────────────────────────────────────────

    def _group_allowed(self, payload: dict, contact_id: str,
                       now: Optional[datetime] = None) -> bool:
        """群聊要不要接一句。

        三道判断，顺序即优先级：

        1. `group_autonomy` 关着 → 一律不接（B2 的「群里只入库」）。
        2. **被 @ 了 → 接**，不看冷却。点名叫她还不吭声是坏了，不是有性格。
        3. 否则看冷却：同一个群 `group_min_interval_s` 秒内只开口一次。
           群比私聊吵一个数量级，没有这道闸，十条消息就是十次开口。
        """
        if not bool(getattr(self._settings, "group_autonomy", False)):
            return False
        if bool(payload.get("at_self")):
            return True
        gap = float(getattr(self._settings, "group_min_interval_s", 120) or 0)
        if gap <= 0:
            return True
        last = self._group_last.get(contact_id)
        if last is None:
            return True
        now = now or datetime.now()
        return (now - last).total_seconds() >= gap

    async def handle(self, payload: dict, contact_id: str) -> Optional[str]:
        """处理一条入站消息（私聊或群聊）。返回生成的文本（None = 没生成）。

        注意：**回复会由 `get_ai_response` 内部自动投进 outbox**
        （`chat_manager._route_reply_outbound` 在 `_current_contact_scope`
        是 `qq:` 前缀时就会调用 `QqReplySink`）。这里再 submit 一次等于
        一条消息审两遍，所以绝不再调 sink。
        """
        text = (payload.get("text") or "").strip()
        self.stats["incoming"] += 1
        if not text:
            self.stats["skipped"] += 1
            return None
        is_group = bool(payload.get("is_group"))
        if is_group:
            if not self._group_allowed(payload, contact_id):
                # 分清两种"没接"：开关关着算 skipped（本来就不该说话），
                # 冷却中算 group_cooled（想说，忍住了）—— 后者才值得看数字。
                if bool(getattr(self._settings, "group_autonomy", False)):
                    self.stats["group_cooled"] += 1
                else:
                    self.stats["skipped"] += 1
                return None
            self._group_last[contact_id] = datetime.now()

        cm = self._ensure_cm()
        if cm is None:
            self.stats["skipped"] += 1
            return None

        persona = getattr(self._settings, "persona", "") or "银狼"
        async with self._ensure_lock():
            try:
                # 1) 切到"人设 × 这个人"的会话。这一步同时保证了
                #    add_user_message 不会写进桌面端正在看的会话。
                cm.switch_persona(persona, contact_id=contact_id)
                # 2) 落库（新会话的第一条消息就落在这里）
                cm.add_user_message(
                    text,
                    contact_id=contact_id,
                    trust_tier=payload.get("trust_tier"),
                )
                # 3) 生成。内部的 _route_reply_outbound 会把结果投进 outbox。
                response = await cm.get_ai_response()
            except Exception as exc:  # noqa: BLE001
                self.stats["errors"] += 1
                logger.warning("QQ 回复生成失败（%s）: %s", contact_id, exc)
                return None

        content = getattr(response, "content", None) or ""
        if not content.strip():
            self.stats["empty"] += 1
            return None
        # 沉默决策命中时不发（与微信桥接同一口径）
        meta = getattr(response, "metadata", None) or {}
        if meta.get("silence"):
            self.stats["empty"] += 1
            return None
        self.stats["replied"] += 1
        if is_group:
            self.stats["group_spoke"] += 1
        return content


    # ── 同步入口 ────────────────────────────────────────────

    def submit(self, payload: dict, contact_id: str) -> None:
        """给 `WriteGate` 的同步 handler 用：扔进事件循环，立刻返回。

        `drain()` 是同步的（跑在事件循环的 tick 里），直接 `await` 会把整条
        消费回路卡在一次 LLM 调用上 —— 期间 NapCat 的新消息全堆在 inbox 里。
        所以这里只负责调度，真正的串行由 `handle()` 里的 Lock 保证。

        没有运行中的循环时（比如纯脚本自检）静默跳过：宁可这条不回复，
        也不要在 `asyncio.ensure_future` 上抛异常把 `drain()` 带崩。
        """
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            logger.debug("QQ 入站：无事件循环，跳过回复生成")
            self.stats["skipped"] += 1
            return
        if loop.is_closed():
            self.stats["skipped"] += 1
            return
        task = loop.create_task(self.handle(payload, contact_id))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)


def build_responder(settings, chat_manager=None) -> QqResponder:
    return QqResponder(settings, chat_manager=chat_manager)

