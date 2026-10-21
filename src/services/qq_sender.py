"""QQ 出站投递 —— 把 outbox 里"人已经批准"的消息变成真正飞出去的那一句。

四条必须在同一条链路上的东西（缺一条就会出事故）：

    1. **节流**：10 分钟内同一个联系人最多 `max_out_per_10min` 条。
       她不是客服系统，短时间刷屏 = 立刻穿帮。
    2. **合并**：连续几条短消息拼成一条发。人不会"嗯""哦""好的"
       分三条弹窗。
    3. **打字延迟**：`len(text) * typing_delay_ms_per_char`，夹在
       [1.2s, typing_delay_max_ms] 之间。**这一步是 LLM 想不出来的** ——
       它只能靠发送层模拟，所以放在这里而不是提示词里。
    4. **私聊/群聊分派**：`qq:123` → `send_private_msg`，
       `qq:group:456` → `send_group_msg`。

这一层**不判断该不该发**。它拿到的一定是 outbox 里 `approved` 的行
（`claim_next()` 是唯一入口）；它只负责把已批准的东西送出去。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .outbox import KIND_IMAGE, KIND_STICKER, KIND_TEXT

logger = logging.getLogger(__name__)

# 打字延迟下限：低于 1.2s 的"秒回"在真人对话里几乎不存在
MIN_TYPING_DELAY_S = 1.2
# 连续短消息合并阈值（字符数）与最多合并条数
MERGE_MAX_CHARS = 40
MERGE_MAX_ITEMS = 2


def delay_for(text: str, settings) -> float:
    """按字数算打字延迟，夹在 [1.2s, max_ms] 之间。

    `max_ms` 是上限而不是目标值：一条 200 字的长文不该让她"打"一分半钟，
    那比不延迟更像假。
    """
    text = text or ""
    per_char_ms = float(getattr(settings, "typing_delay_ms_per_char", 45) or 45)
    max_ms = float(getattr(settings, "typing_delay_max_ms", 3000) or 3000)
    raw = len(text) * per_char_ms / 1000.0
    return max(MIN_TYPING_DELAY_S, min(raw, max_ms / 1000.0))


def _target(contact_id: str) -> Tuple[str, str, bool]:
    """contact_id → (api, target_id, is_group)。

    `qq:group:123` 的群号是**第二步之后剩下的全部**（群号里不会有冒号，
    但用 split 两次比正则直观，且不会把 `qq:` 前缀吃进 id）。
    """
    cid = str(contact_id or "")
    if not cid.startswith("qq:"):
        raise ValueError(f"出站只支持 QQ 联系人，收到 {cid!r}")
    body = cid[3:]
    if body.startswith("group:"):
        return "send_group_msg", body[6:], True
    return "send_private_msg", body, False


def merge_texts(texts: List[str]) -> List[str]:
    """把连续的短文本合并成一条。

    只合并**纯文本**（图片/表情包不参与，合并后顺序会乱），且最多
    `MERGE_MAX_ITEMS` 条 —— 合并三条以上就不像人在说话了。
    """
    merged: List[str] = []
    buffer: List[str] = []

    def flush():
        if not buffer:
            return
        merged.append("\n".join(buffer))
        buffer.clear()

    for text in texts:
        text = (text or "").strip()
        if not text:
            continue
        candidate_len = sum(len(b) for b in buffer) + len(text)
        if buffer and (len(buffer) >= MERGE_MAX_ITEMS or candidate_len > MERGE_MAX_CHARS):
            flush()
        buffer.append(text)
    flush()
    return merged


class QqSender:
    """把 outbox 的已批准行发出去。一个实例对应一个桥的当前连接。"""

    def __init__(self, bridge, outbox, settings, owner_facts=None):
        self._bridge = bridge
        self._outbox = outbox
        self._settings = settings
        self._owner_facts = owner_facts
        self._sent_window: Dict[str, List[datetime]] = {}
        self.last_error: Optional[str] = None

    # ── 节流 ──

    def recent_count(self, contact_id: str, now: Optional[datetime] = None) -> int:
        now = now or datetime.now()
        since = now - timedelta(minutes=10)
        times = [t for t in self._sent_window.get(contact_id, []) if t >= since]
        self._sent_window[contact_id] = times
        return len(times)

    def throttled(self, contact_id: str) -> bool:
        limit = int(getattr(self._settings, "max_out_per_10min", 6) or 6)
        return self.recent_count(contact_id) >= limit

    def _note_sent(self, contact_id: str) -> None:
        self._sent_window.setdefault(contact_id, []).append(datetime.now())

    # ── 发送 ──

    async def _send_one(self, api: str, target: str, is_group: bool,
                        item: Dict[str, Any]) -> None:
        kind = item.get("kind") or KIND_TEXT
        payload = item.get("payload") or {}
        text = (payload.get("text") or "").strip()
        params: Dict[str, Any] = {
            "group_id" if is_group else "user_id": target,
        }
        if kind == KIND_TEXT:
            if not text:
                raise ValueError("空消息不发送")
            params["message"] = [{"type": "text", "data": {"text": text}}]
        elif kind in (KIND_STICKER, KIND_IMAGE):
            path = payload.get("path") or ""
            if not path:
                raise ValueError(f"{kind} 消息缺 path")
            segments = []
            if text:
                segments.append({"type": "text", "data": {"text": text}})
            # 表情包当图片发：mface 需要 QQ 商城内部 emoji_id，拿不到；
            # 当图片发出去对方看到的是一张图，效果等价。
            segments.append({"type": "image", "data": {"file": "file:///" + str(path).lstrip("/")}})
            params["message"] = segments
        else:
            raise ValueError(f"未知出站类型: {kind}")
        await self._bridge.call_action(api, params)

    async def send_approved(self, limit: int = 5) -> Dict[str, Any]:
        """把当前所有 `approved` 的行发出去。返回统计 dict。

        每发一条之前重新查节流 —— 不是批量算一次，因为合并/重试都会改变计数。
        """
        stats = {"sent": 0, "failed": 0, "skipped_throttle": 0, "expired": 0}
        stats["expired"] = self._outbox.expire_stale()
        for _ in range(int(limit)):
            item = self._outbox.claim_next()
            if item is None:
                break
            contact_id = item["contact_id"]
            if self.throttled(contact_id):
                # 退回 pending 而不是发出去：**节流是硬边界**，宁可不发。
                self._outbox._transition(
                    item["id"], from_status="sending", to_status="approved",
                    extra={"error": "节流：10 分钟内条数已满"},
                )
                stats["skipped_throttle"] += 1
                break
            try:
                api, target, is_group = _target(contact_id)
                payload = item.get("payload") or {}
                text = str(payload.get("text") or "")
                if text:
                    await asyncio.sleep(delay_for(text, self._settings))
                await self._send_one(api, target, is_group, item)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.warning("QQ 发送失败 #%s: %s", item.get("id"), exc)
                self._outbox.mark_failed(item["id"], str(exc))
                stats["failed"] += 1
                # 一条真发不出去就停手：继续试只会把剩下的也送进重试队列，
                # 看起来像"成功了几条"，实际是同一个故障在连累后面的消息。
                break
            self._outbox.mark_sent(item["id"])
            self._note_sent(contact_id)
            stats["sent"] += 1
        return stats


class QqReplySink:
    """把"她刚回的这句话"投进 outbox 等审。

    这一层不发送，只做三件事：
      · 从 `contact_id` 反查联系人（决定打不打码、发给谁）；
      · `scrub_outgoing`（隐私硬边界）——**在任何存储之前**；
      · 写 outbox 并带上 scrub_hits 供审核面板展示。
    """

    def __init__(self, outbox, contact_registry, persona: str):
        self._outbox = outbox
        self._registry = contact_registry
        self._persona = persona

    def submit_reply(self, contact_id: str, text: str) -> int:
        from .source_trust import scrub_outgoing
        text = (text or "").strip()
        if not text:
            return 0
        contact = self._registry.get(contact_id) or {}
        owner_facts = None
        try:
            from .owner_facts import OwnerFacts
            facts = OwnerFacts(self._persona).scrub_facts()
            owner_facts = facts or None
        except Exception:  # noqa: BLE001
            owner_facts = None
        cleaned, hits = scrub_outgoing(text, contact, owner_facts=owner_facts)
        return self._outbox.submit(contact_id, KIND_TEXT, {"text": cleaned},
                                   scrub_hits=hits)
