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

审批来自三条路，`approved_by` 就是它们的账：

    · 主人手点 → `owner`（L0，默认）
    · 私聊白名单 / 信任层 → `auto:l1`
    · 群聊自由发言（B3 前置）→ `auto:group`

B2.2 起表情包有了真载体：``kind == sticker`` 的行由 ``QqReplySink`` 从
``[sticker:x]`` 标签拆出来，带着本地图片路径；发送时一律走 ``image`` 段。

**为什么不发 mface**：2026-10-22 用真 QQ 实测过。``fetch_custom_face_detail``
返回的是**个人收藏表情**（``personal_emoji``），项里没有 ``package_id`` /
``emoji_id`` / ``key`` 这套商城表情字段；硬拼一个 ``mface`` 段发出去，NTQQ
内核直接拒（``retcode 1200``，``EventRet.result = -13100``），而同一条消息里
的 ``image`` 段发得掉。所以这里不存在"降级"——图片是**唯一可行形态**。
收藏夹同步（``sticker_sync``）的价值在别处：账号级可见，手机 QQ 里也能选。
"""

from __future__ import annotations

import asyncio
import os
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .qq_bridge import QqActionUnconfirmed
from .outbox import KIND_IMAGE, KIND_STICKER, KIND_TEXT, KIND_VOICE

logger = logging.getLogger(__name__)

# 打字延迟下限：低于 1.2s 的"秒回"在真人对话里几乎不存在
MIN_TYPING_DELAY_S = 1.2
# 连续短消息合并阈值（字符数）与最多合并条数
MERGE_MAX_CHARS = 40
MERGE_MAX_ITEMS = 2
# 分条发送（2026-10-28，逆向 qq-bridge 借来的一课）：单条气泡的安全上限。
# 超过就按句界硬拆 —— 500 字的墙一样扑过来不像人说话。
MAX_BUBBLE_CHARS = 500
# 模型的分条标记：全角空格「　」表示"这里拆成下一条"。半角空格是正常
# 排版，不参与。约定教在 prompt 的 QQ 分条约定段里（prompt_builder）。
BURST_SEP = "\u3000"
# 句界字符：硬拆时优先从这些字符后面切。
_SENTENCE_END = "。！？!?…~；;）)」』"


def _split_long_line(text: str, max_chars: int = MAX_BUBBLE_CHARS) -> List[str]:
    """单条超长的安全硬拆：在 max_chars 以内找最后一个句界切，找不到就硬切。"""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return [text] if text else []
    out: List[str] = []
    while len(text) > max_chars:
        window = text[:max_chars]
        cut = max(window.rfind(c) for c in _SENTENCE_END)
        if cut < max_chars // 2:
            cut = max_chars - 1     # 半屏内没有句界：硬切，保证推进
        out.append(text[:cut + 1].strip())
        text = text[cut + 1:].strip()
    if text:
        out.append(text)
    return [t for t in out if t]


def split_bubbles(text: str, *, max_chars=MAX_BUBBLE_CHARS) -> List[str]:
    """她的话 → 气泡列表。**分条权在她，发送层只兜底。**

    约定：换行 = 分条；全角空格「　」= 行内分条；单条超 500 字按句界硬拆。
    她想分条就分条（几句话各有各的语气，一个气泡糊成一团反而假），
    不想分就连写 —— 没有标记就永远是一条，行为与旧版一致。
    """
    bubbles: List[str] = []
    for line in str(text or "").split("\n"):
        for piece in line.split(BURST_SEP):
            bubbles.extend(_split_long_line(piece, max_chars))
    return bubbles


def delay_for(text: str, settings, planned_ms=None) -> float:
    """按字数算打字延迟，夹在 [1.2s, max_ms] 之间。

    `max_ms` 是上限而不是目标值：一条 200 字的长文不该让她"打"一分半钟，
    那比不延迟更像假。
    """
    if os.getenv("PURESIS_TYPING") == "0":
        return 0.0
    if isinstance(planned_ms, (int, float)):
        return max(0, min(6000, planned_ms)) / 1000
    text = text or ""
    per_char_ms = float(getattr(settings, "typing_delay_ms_per_char", 45) or 45)
    max_ms = float(getattr(settings, "typing_delay_max_ms", 3000) or 3000)
    raw = len(text) * per_char_ms / 1000.0
    return max(MIN_TYPING_DELAY_S, min(raw, max_ms / 1000.0))


def _text_without_stickers(text: str) -> str:
    """剥掉 ``[表情包:x]`` / ``[sticker:x]`` 标记后的纯文本。

    语音改签用：TTS 只该念"她说的字"，标记是给图片链路的路由指令，
    混进去就会被当成台词念出来（心声=表情包之后这是高频形态）。
    """
    try:
        from .sticker_service import iter_sticker_segments
        parts = [seg for kind, seg in iter_sticker_segments(text) if kind == "text"]
    except Exception:  # noqa: BLE001 - 素材模块坏了照退原文，语音别因此断供
        return text
    return "\n".join(parts)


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

    def __init__(self, bridge, outbox, settings, owner_facts=None,
                 primary: bool = True, proactive_for=None):
        self._bridge = bridge
        self._outbox = outbox
        self._settings = settings
        self._owner_facts = owner_facts
        self._sent_window: Dict[str, List[datetime]] = {}
        self.last_error: Optional[str] = None
        # 多开（2026-11-03）：这张 outbox 是两个号共用的，发送时必须只认
        # 自己产的行 —— 否则 A 号写的话会从 B 号的号里发出去。
        # `primary` 由调用方按"列表里的第一个桥"传，默认 True 保住老调用方。
        self._primary = bool(primary)
        self._proactive_for = proactive_for
        self._recover_receipts = True
        # 归属键用 **persona**：一个号一个角色，persona 天然唯一，而
        # `bridge_id` 是可选字段（单桥时为空）。两边都按 persona 算，
        # 落库的戳和发送器的判断才对得上。
        self._bridge_id = str(
            getattr(settings, "persona", "")
            or getattr(settings, "bridge_id", "") or "").strip()
        # outbox 只增不减（2026-12-10 实测 784 B/条，一天 300 条约 85 MB/年）。
        # 清理一小时最多扫一次 —— send_approved 是高频 tick，每轮都 DELETE 没必要。
        self._last_prune: Optional[datetime] = None

    def _accepts(self, contact_id: str, payload: Dict[str, Any]) -> bool:
        """这条行归不归我这个号发。

        · 行上没写 `_bridge`（多开之前落库的历史、`submit_voice` 之类
          不经过回复链的行）→ **只让主桥发**，副桥跳过。否则两个号同时
          醒着时，先醒的那个会把不属于它的历史积压用错号送出去。
        · 写了 → 必须跟自己的 id 对上。
        """
        marked = str(payload.get("_bridge") or "").strip()
        if not marked:
            return self._primary
        if not self._bridge_id:
            return self._primary
        return marked == self._bridge_id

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

    def _submit(self, contact_id: str, kind: str, payload: Dict[str, Any],
                scrub_hits=None) -> int:
        """落库前盖上本桥的戳（多开时靠它认领）。

        标记写在 payload 里而不是新开一列：payload 本来就是自由 JSON，
        加一列要动表结构与迁移，而这一位的语义只是"这条归谁发"。
        """
        body = dict(payload or {})
        if self._bridge_id:
            body["_bridge"] = self._bridge_id
        return self._outbox.submit(contact_id, kind, body,
                                  scrub_hits=scrub_hits)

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
            from .qq_faces import face_segments
            params["message"] = face_segments(text)
        elif kind in (KIND_STICKER, KIND_IMAGE):
            path = payload.get("path") or ""
            if not path:
                raise ValueError(f"{kind} 消息缺 path")
            segments = []
            if text:
                segments.append({"type": "text", "data": {"text": text}})
            # 表情包与图片走同一条路：都是 ``image`` 段。表情包**不**发
            # ``mface`` —— 个人收藏表情拼不出可渲染的 mface（实测内核
            # ``-13100`` 拒绝），见模块 docstring。
            segments.append({
                "type": "image",
                "data": {"file": "file:///" + str(path).lstrip("/")},
            })
            params["message"] = segments
        elif kind == KIND_VOICE:
            path = payload.get("path") or ""
            if not path:
                raise ValueError("语音消息缺 path")
            # OneBot v11 的语音段。NapCat 拿到本地 wav 会自己转 silk，
            # 这里不用预先编码（2026-10-23 真机验证）。
            params["message"] = [{
                "type": "record",
                "data": {"file": "file:///" + str(path).lstrip("/")},
            }]
        else:
            raise ValueError(f"未知出站类型: {kind}")
        receipt = await self._bridge.call_action(api, params)
        if payload.get("_proactive") and not (isinstance(receipt, dict) and receipt.get("message_id")):
            raise QqActionUnconfirmed("NapCat 未返回主动消息的 message_id，送达状态未知")

    async def send_approved(self, limit: int = 5) -> Dict[str, Any]:
        """把当前所有 `approved` 的行发出去。返回统计 dict。

        每发一条之前重新查节流 —— 不是批量算一次，因为合并/重试都会改变计数。
        """
        stats = {"sent": 0, "failed": 0, "skipped_throttle": 0, "expired": 0}
        if self._recover_receipts and self._proactive_for:
            for row in self._outbox.pending_proactive_receipts(self._bridge_id):
                self._ack_receipt(row)
            self._recover_receipts = False
        stats["expired"] = self._outbox.expire_stale()
        try:
            now_p = datetime.now()
            if (self._last_prune is None
                    or (now_p - self._last_prune).total_seconds() >= 3600):
                self._last_prune = now_p
                self._outbox.prune()
        except Exception as exc:  # noqa: BLE001 —— 清理失败不许拦住发消息
            logger.warning("outbox 清理失败（不影响发送）: %s", exc)
        for _ in range(int(limit)):
            item = self._outbox.claim_next(accept=self._accepts, prioritize_replies=True)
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
                    delay = delay_for(text, self._settings, payload.get("_delay_ms"))
                    if delay:
                        try:
                            await asyncio.sleep(delay)
                        except asyncio.CancelledError:
                            # 仅等待期间可以确认尚未投递；发包后中断仍按未知处理。
                            self._outbox._transition(
                                item["id"], from_status="sending", to_status="approved", extra={})
                            raise
                ticket = payload.get("_proactive")
                tracker = None
                if ticket:
                    if self._proactive_for is None:
                        raise RuntimeError("缺少主动消息投递确认接口")
                    tracker = self._proactive_for(self._bridge_id)
                    if not tracker.can_deliver(ticket):
                        self._outbox._transition(item["id"], from_status="sending", to_status="stale",
                                                 extra={"error": "话题或发送窗口已更新"})
                        stats["expired"] += 1
                        continue
                await self._send_one(api, target, is_group, item)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.warning("QQ 发送失败 #%s: %s", item.get("id"), exc)
                uncertain = isinstance(exc, QqActionUnconfirmed)
                reason = f"送达状态未知：{exc}" if uncertain else str(exc)
                self._outbox.mark_failed(item["id"], reason, retry=not uncertain)
                stats["failed"] += 1
                # 一条真发不出去就停手：继续试只会把剩下的也送进重试队列，
                # 看起来像"成功了几条"，实际是同一个故障在连累后面的消息。
                break
            if tracker:
                self._recover_receipts = True
                if self._outbox.mark_proactive_sent(item, self._bridge_id, group=is_group):
                    self._ack_receipt(self._outbox.get(item["id"]))
                self._recover_receipts = False
            else:
                self._outbox.mark_sent(item["id"])
            self._note_sent(contact_id)
            stats["sent"] += 1
        return stats

    def _ack_receipt(self, row):
        ticket = row["payload"]["_proactive"]
        tracker = self._proactive_for(self._bridge_id)
        tracker.ack_proactive(ticket, owner=not row["contact_id"].startswith("qq:group:"),
                              sent_at=datetime.fromisoformat(row["sent_at"]))
        self._outbox.confirm_proactive_receipt(row["id"])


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

    L2（只对 QQ 好友全自动）：`full_auto_friends=True` 时，私聊联系人若在
    NapCat 的好友名单里，提交后立刻 `approved`，`approved_by` 记
    `auto:l2`。名单没拉到（`qq_friends.fetched()` 为 False）时一个都不
    放行 —— 宁可多审一条，也不把陌生人当好友。非好友仍进人工审核。

    群聊自由发言（B3 前置）：`group_autonomy=True` 时群回复也自动放行，
    `approved_by` 记 `auto:group`。它与 `auto_approve_uins` **互相独立** ——
    私聊仍是 L0 人工审、群里她自己说，这是两个场子。要分清哪个放行的，
    看 `approved_by` 前缀就够了，不用再开一列。
    """

    def __init__(self, outbox, contact_registry, persona: str,
                 auto_approve_uins=None, group_autonomy: bool = False,
                 full_auto_friends: bool = False):
        self._outbox = outbox
        self._registry = contact_registry
        self._persona = persona
        # 多开（2026-11-03）：这条回复是**哪个号**发出来的 —— 落库时盖进
        # payload，发送器按它对号。缺了它，两个号同时在线时谁先醒谁就发。
        # 用 persona 而不是 bridge_id：这是 sink 手上唯一稳定的身份，
        # 而 bridge_id 是可选的（单桥时为空字符串）。
        self._bridge_id = str(persona or "").strip()
        # None = L0；set = L1 白名单（显式 uin）。信任层判定另算，见
        # `_maybe_auto_approve`。统一转成字符串：`contact_id` 切出来的 uin
        # 永远是 str，配置里写成数字（JSON 反序列化常见）时用 int 比对会
        # **静默不命中** —— 那种"配了却没生效"最难查。
        self._auto_approve_uins = (
            None if auto_approve_uins is None
            else {str(u).strip() for u in auto_approve_uins if str(u).strip()})
        self._group_autonomy = bool(group_autonomy)
        # L2：只对 QQ 好友全自动。名单由 QqBridge 连上后拉取、存在
        # `qq_friends` 里；这里只持开关，判定时现查（名单可能热更新）。
        self._full_auto_friends = bool(full_auto_friends)
        # 语音抑制：`request_voice(contact_id)` 之后，下一条投给这个联系人的
        # 文本**不落 outbox**，而是暂存在 `_voice_text` 里交给调用方去合成。
        # 只影响那一个人、只消费一次 —— 群聊里 A 的语音不该吃掉 B 的文字。
        self._voice_request: Optional[str] = None
        self._voice_text: Optional[str] = None

    # ── 语音（B4，2026-10-23）──────────────────────────────

    def request_voice(self, contact_id: str) -> None:
        """请求把下一条回复改成语音（只消费一次）。"""
        self._voice_request = str(contact_id)

    def take_voice_text(self) -> Optional[str]:
        """取走被抑制成语音的文本；没有则 None。"""
        text = self._voice_text
        self._voice_text = None
        return text

    def cancel_voice(self) -> None:
        """丢弃未消费的语音请求（生成失败时调用，防止残留到下一轮）。"""
        self._voice_request = None
        self._voice_text = None

    def submit_voice(self, contact_id: str, text: str, path: str) -> int:
        """投一条语音消息，返回 outbox id；不该发时返回 0。

        语音是"已经说过的话"的另一种形态，所以照样过隐私闸。但**音频没法
        打码** —— 一旦 `scrub_outgoing` 认为原文需要改，整条语音就不发，
        让调用方回退成打码后的文字。宁可少一条语音，也不让敏感事实以音频
        形式飞出去。
        """
        text = (text or "").strip()
        path = str(path or "")
        if not text or not path:
            return 0
        from .source_trust import scrub_outgoing
        contact = self._registry.get(contact_id) or {}
        owner_facts = None
        try:
            from .owner_facts import OwnerFacts
            facts = OwnerFacts(self._persona).scrub_facts()
            owner_facts = facts or None
        except Exception:  # noqa: BLE001
            owner_facts = None
        cleaned, hits = scrub_outgoing(text, contact, owner_facts=owner_facts)
        if hits or cleaned != text:
            return 0
        outbox_id = self._submit(
            contact_id, KIND_VOICE, {"text": text, "path": path},
            scrub_hits=hits)
        self._maybe_auto_approve(contact_id, outbox_id, contact)
        return outbox_id

    def _submit(self, contact_id: str, kind: str, payload: Dict[str, Any],
                scrub_hits=None) -> int:
        """落库前盖上本桥的戳（多开时发送器靠它认领）。"""
        body = dict(payload or {})
        if self._bridge_id:
            body["_bridge"] = self._bridge_id
        return self._outbox.submit(contact_id, kind, body,
                                   scrub_hits=scrub_hits)

    def submit_reply(self, contact_id: str, text: str,
                     approved_by: str = "", *, proactive=None, pacing=None) -> int:
        """提交一条回复，返回**第一条**落库的行 id（没有可提交内容时 0）。

        `approved_by` 非空 = 调用方已经替主人做过这道决定（目前只有
        `PeerProactive` 的 `auto:relation`），落库后直接 approve；仍然先过
        `scrub_outgoing`，内容不干净的行根本不会落库。

        一条回复可能拆成多行：文本段一行、每个表情标签各一行。返回值保持
        "一个 int"是为了不破坏既有调用方（面板、L1 门禁都只看有没有落库）。
        """
        from .source_trust import scrub_outgoing
        text = (text or "").strip()
        if not text:
            return 0
        # 语音请求：这一条被"改签"成语音，不落文本行。`take_voice_text`
        # 由调用方在合成成功/失败后取走 —— 失败时它会把同一段文字退回来。
        if not proactive and self._voice_request and self._voice_request == contact_id:
            self._voice_request = None
            # 心声=表情包（2026-10-26）后标记会高频出现，而 TTS 不能把
            # 「[表情包:bqb_ganfan]」当字念出来：语音文本剥掉标记，表情段
            # 照常落行 —— 她发语音的那条，心声图也照样飞出去。
            self._voice_text = _text_without_stickers(text)
            for kind, content in self._outbound_segments(text):
                if kind == KIND_TEXT:
                    continue
                outbox_id = self._submit(contact_id, kind, dict(content))
                self._approve(contact_id, outbox_id,
                              self._registry.get(contact_id) or {},
                              approved_by=approved_by)
            return 0
        contact = self._registry.get(contact_id) or {}
        owner_facts = None
        try:
            from .owner_facts import OwnerFacts
            facts = OwnerFacts(self._persona).scrub_facts()
            owner_facts = facts or None
        except Exception:  # noqa: BLE001
            owner_facts = None

        if pacing is not None and not proactive:
            from .sticker_service import iter_sticker_tags
            if not iter_sticker_tags(text):
                # 完整正文先过隐私闸，避免硬拆切断手机号或主人事实。
                from ..core.reply_generation import segment_plan
                cleaned, hits = scrub_outgoing(text, contact, owner_facts=owner_facts)
                first_id = 0
                for piece, delay in segment_plan(cleaned, **pacing):
                    if not piece.strip():
                        continue
                    row_id = self._submit(contact_id, KIND_TEXT,
                                          {"text": piece, "_delay_ms": delay}, scrub_hits=hits)
                    self._approve(contact_id, row_id, contact, approved_by=approved_by)
                    first_id = first_id or row_id
                return first_id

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
            if proactive:
                payload["_proactive"] = {key: proactive[key] for key in (
                    "delivery_id", "episode", "revision", "event_id", "game_event", "type", "created_at"
                ) if key in proactive}
                if proactive.get("wish_item") and proactive["wish_item"] in cleaned:
                    payload["_proactive"]["wish_id"] = proactive["wish_id"]
            outbox_id = self._submit(
                contact_id, kind, payload, scrub_hits=hits)
            if not first_id:
                first_id = outbox_id
            # 无条件问一次，让哨兵自己判断：私聊看白名单/信任层，群聊看
            # `group_autonomy`。调用方不再各自判断"要不要问"，两处开关
            # 就不会有一处忘了改。
            self._approve(contact_id, outbox_id, contact,
                          approved_by=approved_by)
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
            segments = [(KIND_TEXT, text)]
        out = []
        for kind, content in segments:
            if kind == "text":
                # 分条（2026-10-28）：她的换行/全角空格=一条气泡，超长兜底硬拆。
                bubbles = split_bubbles(content)
                if len(bubbles) > 2:
                    from .mood_engine import MoodEngine
                    if MoodEngine(self._persona).valence < -0.5:
                        bubbles = [bubbles[0], *_split_long_line(" ".join(bubbles[1:]))]
                for bubble in bubbles:
                    out.append((KIND_TEXT, bubble))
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

    def replay_pending(self, limit: int = 200,
                       max_age_hours: float = 6.0) -> int:
        """重连后把断线期写下的 pending 行重新过一遍批准闸。

        2026-10-30：主人发图那天发现 `outbox` 里四条主动消息从 00:35 躺到
        02:52 —— 一句都没发出去。写它们的时候 NapCat 正断线，好友名单是空
        的，`is_friend()` 恒 False ⇒ 不放行 ⇒ pending；**而没有任何环节回头
        重问**。主人看到的不是"她不想说话"，是"她明明有话憋着却不发"，
        跟别的框架里角色会自己接着说完全两样。

        只在桥从断变通时调用（名单这会儿刚拉完，判定才有意义）。仍不放行
        的行保持原状 —— 那是真的该给人审，不是补偿逻辑该硬塞的。

        **两个必须的护栏**（首版都踩到了）：

        - `limit` 要够大：`Outbox.list` 是 `ORDER BY id LIMIT ?`（**升序**，
          取最老的那批）。首版 `limit=20` 只翻到 10-27 的老行，最新的四条
          反而根本没被扫到，日志却照样报"11 条已补批准"。
        - `max_age_hours`：10-27 的「晚了三天，我刚看到」现在补发出去只会更
          怪。断线补偿的语义是"刚才想说没说成"，不是"把积压的历史都念一遍"。
        """
        approved = 0
        cutoff = ""
        try:
            from datetime import datetime, timedelta

            cutoff = (datetime.now() - timedelta(hours=float(max_age_hours))
                      ).isoformat(timespec="seconds")
        except Exception:  # noqa: BLE001 —— 算不出窗口就不做时间过滤
            cutoff = ""
        try:
            self._outbox.expire_stale()
            rows = self._outbox.list(status="pending", limit=max(1, int(limit)))
        except Exception as exc:  # noqa: BLE001 —— 补偿逻辑不该拖垮主循环
            logger.warning("pending 重放：读取失败（%s）", exc)
            return 0
        skipped_old = 0
        for row in rows or []:
            cid = str(row.get("contact_id") or "")
            oid = row.get("id")
            if not cid or oid is None:
                continue
            ts = str(row.get("ts") or "")
            if cutoff and ts and ts < cutoff:
                skipped_old += 1
                continue
            contact = None
            try:
                contact = self._registry.get(cid) if self._registry else None
            except Exception:  # noqa: BLE001 —— 通讯录坏了退回无 contact 判定
                contact = None
            try:
                if self._maybe_auto_approve(cid, int(oid), contact or {}):
                    approved += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("pending 重放：id=%s 失败（%s）", oid, exc)
        if approved or skipped_old:
            logger.info("pending 重放：%d 条补批准、%d 条超 %.0f 小时不再补发",
                        approved, skipped_old, float(max_age_hours))
        return approved

    def _approve(self, contact_id: str, outbox_id: int, contact: dict,
                 approved_by: str = "") -> None:
        """显式 approved_by 优先（主动私聊的 auto:relation）；否则走旧闸。"""
        if approved_by:
            try:
                self._outbox.approve(outbox_id, approved_by)
            except Exception as exc:  # noqa: BLE001 - 审批失败留在 pending
                logger.warning("显式审批失败（%s）: %s", approved_by, exc)
            return
        self._maybe_auto_approve(contact_id, outbox_id, contact)

    def _maybe_auto_approve(self, contact_id: str, outbox_id: int,
                            contact: Dict[str, Any]) -> bool:
        """替主人放行这一行（如果开关和对象都对得上）。

        **两个场子，两套开关**：

        - 私聊（`qq:<uin>`）：命中 `l1_allow` 白名单或 `trust_tier<=1`
          就放行，记 `auto:l1`。白名单没配（None）时一律不碰。
        - 群聊（`qq:group:<gid>`）：只看 `group_autonomy`，记 `auto:group`。
          信任层与白名单都**不参与** —— 群里说话的是谁都可以，被约束的是
          "她能不能自己开口"，不是"对方够不够格"。
        - 主人自己的号（`owner:` 前缀）：永不自动 —— 那是桌面端，主人本来
          就在看着。
        """
        cid = str(contact_id or "")
        if not cid.startswith("qq:"):
            return False
        if cid.startswith("qq:group:"):
            if not self._group_autonomy:
                return False
            return bool(self._outbox.approve(outbox_id, "auto:group"))
        if self._auto_approve_uins is None and not self._full_auto_friends:
            return False
        uin = cid[3:]
        # L2：好友名单命中才放行。名单未拉取时 `is_friend()` 恒 False，
        # 自然退化为人工审核（fail closed）。
        if self._full_auto_friends:
            try:
                from .qq_friends import is_friend
                if is_friend(uin):
                    return bool(self._outbox.approve(outbox_id, "auto:l2"))
            except Exception:  # noqa: BLE001 - 名单模块坏了就退回人工审
                pass
        if self._auto_approve_uins is None:
            return False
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
