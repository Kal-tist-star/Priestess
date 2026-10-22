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

B2.2 起多了一件事：``kind == sticker`` 时先问一遍收藏表情台账，能拼出
完整 ``mface`` 段就发原生表情，拼不出才退回 ``image``（降级，不是等价）。
台账本身由 `sticker_sync.StickerSync` 维护，这一层只读。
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
    """把 outbox 的已批准行发出去。一个实例对应一个桥的当前连接。

    ``sticker_faces`` 是 B2.2 的挂点：``tag -> 台账项 dict`` 的查询函数
    （通常就是 ``StickerSync.face_by_tag``）。**不做成必需参数**：B2.0/B2.1
    的链路里没有收藏表情台账，缺了它就退回发图片，行为与 B2.2 之前逐字节
    相同 —— 这也是 G-26 变异（强制走 image）要红的那条分支。
    """

    def __init__(self, bridge, outbox, settings, owner_facts=None,
                 sticker_faces=None):
        self._bridge = bridge
        self._outbox = outbox
        self._settings = settings
        self._owner_facts = owner_facts
        self._sticker_faces = sticker_faces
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
            segments = []
            if text:
                segments.append({"type": "text", "data": {"text": text}})
            # B2.2：表情包优先发原生 ``mface``（对方能看到表情包详情），
            # 只有查不到台账项时才退回图片。图片是**降级**不是等价物 ——
            # 收图方点不开表情详情，也不好回一个同款。
            face_segment_data = None
            if kind == KIND_STICKER:
                face_segment_data = self._mface_segment(payload)
            if face_segment_data is not None:
                segments.append(face_segment_data)
            else:
                if not path:
                    raise ValueError(f"{kind} 消息缺 path")
                segments.append({
                    "type": "image",
                    "data": {"file": "file:///" + str(path).lstrip("/")},
                })
            params["message"] = segments
        else:
            raise ValueError(f"未知出站类型: {kind}")
        await self._bridge.call_action(api, params)

    def _mface_segment(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """按 ``payload["tag"]`` 查台账，能拼出完整 ``mface`` 段就返回它。

        查不到、拼不全、查询函数抛异常 —— 一律返回 None（走图片）。这里
        **绝不**用残缺数据硬凑一个段：schema 校验失败会让整条消息发不出去，
        比降级成图片糟得多。
        """
        if self._sticker_faces is None:
            return None
        tag = str(payload.get("tag") or "")
        if not tag:
            return None
        try:
            face = self._sticker_faces(tag)
        except Exception as exc:  # noqa: BLE001 - 台账坏了不该让消息发不出
            logger.warning("查收藏表情台账失败（%s）: %s", tag, exc)
            return None
        if not face:
            return None
        from .sticker_sync import face_segment
        return face_segment(face)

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

    B2.2 起还做第四件事：把回复里的 ``[sticker:x]`` 标签**切成独立行**
    （``kind=sticker``）。不切的话标签会原样飞出去，对方看到的是
    ``[sticker:smug]`` 这串字符 —— 那是 B2.1 就存在的一个显形 bug，
    只是当时没有载体能把它变成真表情。

    L1（白名单自动放行）：`auto_approve_uins` 不是 None 时，白名单内
    （显式 uin 或 `trust_tier<=1`）的私聊联系人提交后立刻 `approved`，
    `approved_by` 记 `auto:l1`。这是"她能不能自己说话"的开关，默认
    不开 —— None 与空集合语义不同：None = L0（谁都不放行），set() =
    L1 但名单为空（只有信任层能放行）。
    """

    def __init__(self, outbox, contact_registry, persona: str,
                 auto_approve_uins=None):
        self._outbox = outbox
        self._registry = contact_registry
        self._persona = persona
        # None = L0；set = L1 白名单（显式 uin）。信任层判定另算，见
        # `_maybe_auto_approve`。统一转成字符串：`contact_id` 切出来的 uin
        # 永远是 str，配置里写成数字（JSON 反序列化常见）时用 int 比对会
        # **静默不命中** —— 那种"配了却没生效"最难查。
        self._auto_approve_uins = (
            None if auto_approve_uins is None
            else {str(u).strip() for u in auto_approve_uins if str(u).strip()})

    def submit_reply(self, contact_id: str, text: str) -> int:
        """提交一条回复，返回**第一条**落库的行 id（没有可提交内容时 0）。

        一条回复可能拆成多行：文本段一行、每个表情标签各一行。返回值保持
        "一个 int"是为了不破坏既有调用方（面板、L1 门禁都只看有没有落库）。
        """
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

        first_id = 0
        for kind, content in self._outbound_segments(text):
            if kind == KIND_TEXT:
                cleaned, hits = scrub_outgoing(
                    content, contact, owner_facts=owner_facts)
                if not str(cleaned).strip():
                    continue
                payload = {"text": cleaned}
            else:
                cleaned, hits = "", []
                payload = dict(content)  # {"tag":..., "path":...}
            outbox_id = self._outbox.submit(
                contact_id, kind, payload, scrub_hits=hits)
            if not first_id:
                first_id = outbox_id
            if self._auto_approve_uins is not None:
                self._maybe_auto_approve(contact_id, outbox_id, contact)
        return first_id

    def _outbound_segments(self, text: str):
        """把回复切成 ``(kind, 内容)``；表情段还会带上本地图片路径。

        没有本地图片的表情标签直接丢掉：既发不出 ``mface``（台账里的项
        都是由本地文件推上去的），也没有 ``image`` 可退回，留着只会变成
        一条注定 ``mark_failed`` 的行，白烧一次重试额度。
        """
        try:
            from .sticker_service import get_sticker_path, iter_sticker_segments
            segments = iter_sticker_segments(text)
        except Exception:  # noqa: BLE001 - 素材模块坏了照发文本
            return [(KIND_TEXT, text)]
        out = []
        for kind, content in segments:
            if kind == "text":
                out.append((KIND_TEXT, content))
                continue
            try:
                path = get_sticker_path(content, self._persona)
            except Exception:  # noqa: BLE001
                path = None
            if not path:
                continue
            out.append((KIND_STICKER, {"tag": content, "path": str(path)}))
        if not out:
            # 整条回复只有一个表情标签且没图 —— 退回原文，至少不静默丢话。
            return [(KIND_TEXT, text)]
        return out

    def _maybe_auto_approve(self, contact_id: str, outbox_id: int,
                            contact: Dict[str, Any]) -> bool:
        """L1：白名单命中就替主人放行；群聊与主人自己的号永不自动。

        白名单命中条件（任一）：
          · `qq:<uin>` 的 uin 在 `l1_allow` 里；
          · 联系人在 B1 信任层里是 `trust_tier<=1`（主人/已认证）。
        """
        cid = str(contact_id or "")
        if not cid.startswith("qq:") or cid.startswith("qq:group:"):
            return False
        uin = cid[3:]
        tier = (contact or {}).get("trust_tier")
        try:
            tier = int(tier) if tier is not None else None
        except (TypeError, ValueError):
            tier = None
        allowed = uin in self._auto_approve_uins or (
            tier is not None and tier <= 1)
        if not allowed:
            return False
        return bool(self._outbox.approve(outbox_id, "auto:l1"))
