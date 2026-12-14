"""写入闸门 —— 应用内记忆同步准入，跨来源事件先落 `inbox`，再由唯一写者消费。

为什么要有这一层（B1 P2 的核心）：

1. **并发变排队**：桌面端、微信桥接、将来的 NapCat 会在不同线程里同时
   想写记忆。sqlite 能扛住并发写，但"要不要写"这种判断一旦分散到各处，
   同一条对话被写两遍、或两个来源互相覆盖，就无法追责。改成先 INSERT
   inbox，再串行消费，并发问题变成排队问题。
2. **对账**：来源断线时，已经收下但还没消费的东西留在 `pending` 里，
   重启后继续消费。这是"答应了就一定能做到"的技术底座 —— 没做的事
   不会因为进程退出而凭空消失。
3. **审计**：`dropped` 与 `error` 都留痕，B2 校准准入阈值时有据可查。

进程内用 `threading.Lock` 串行化 `drain()`；跨进程锁（msvcrt/fcntl）
只留了接口不启用 —— B1 一律同进程部署。
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from .fact_extractor import DAILY_FACT_QUOTA
from .fact_key import derive_fact_key
from .memory_service import _is_meta_question
from .storage_memory import locked_database

DAILY_UTTERANCES = 200
MONTHLY_MEMORIES = 5000


# 每个进程独立的审计别名，避免把可枚举的联系人 ID 直接散列到磁盘。
_AUDIT_KEY = os.urandom(32)
_AUDIT_LOCK = threading.Lock()
_AUDIT_BYTES = 5 * 1024 * 1024 // 2
_MAX_FAILURES = 5


def _audit(persona, owner, reason):
    """仅写准入结果，不记录聊天正文。审计失败不改变写入状态。"""
    try:
        from ..utils.path_utils import log_dir
        directory = Path(os.environ.get("PURESIS_LOG_DIR") or log_dir())
        directory.mkdir(parents=True, exist_ok=True)
        alias = hmac.digest(_AUDIT_KEY, str(owner).encode(), "sha256").hex()[:20]
        record = dict(ts=_now_local(), persona=persona, owner_id=alias, reason=reason)
        path = directory / "memory_admission.jsonl"
        line = (json.dumps(record, ensure_ascii=False) + "\n").encode()
        with _AUDIT_LOCK:
            if path.exists() and path.stat().st_size + len(line) > _AUDIT_BYTES:
                previous = path.with_suffix(".jsonl.1")
                path.replace(previous)
                if previous.stat().st_size > _AUDIT_BYTES:
                    # 旧版无界文件只保留末尾完整行。
                    with previous.open("rb") as fp:
                        fp.seek(-_AUDIT_BYTES, 2)
                        fp.readline(_AUDIT_BYTES)
                        tail = fp.read()
                    previous.write_bytes(tail)
            with path.open("ab") as fp:
                fp.write(line)
    except Exception:
        logger.debug("写记忆准入审计失败", exc_info=True)


def _now_local() -> str:
    """本地时间 `YYYY-MM-DD HH:MM:SS`。

    **不许用 SQLite 的 `datetime('now')`**：它返回 UTC，而库里其它所有时间
    （messages.timestamp / memories.timestamp）都是本地时间。差 8 小时的后果
    不是显示难看 —— 对账时"这条 pending 是几分钟前还是明天"会算错，
    按时间排序的排查也全乱。
    """
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


logger = logging.getLogger(__name__)

# 记忆准入阈值（去重阈值/窗口与 storage 的写入侧共用，唯一真源在 storage_memory）
MIN_TEXT_LEN = 24  # 一般对话的去空白总长度。只有明确的用户短陈述可豁免。

# 只匹配用户原话中完整的「归属 + 名称/位置 + 确定值」。不根据助手、
# 实体标签或关键词补齐槽位，也不把原话升级为可取代旧值的 fact。
_SHORT_STATEMENT = re.compile(
    r"我(?:们)?(?:这边|的)?(?:"
    r"(?:紧急联系人|联系人|对接人|(?:快递)?收件(?:人|名)|昵称|(?:项目)?代号|项目名称)"
    r"(?:现在|目前)?(?:填的是|写的是|定成|改成|改为|换成|是|叫)"
    r"(?P<name>[\u4e00-\u9fffA-Za-z]{2,12})"
    r"|(?:合同|文件|证件|护照|钥匙|快递|包裹)(?:现在|目前)?(?:都)?"
    r"(?:放在|存在|收在|寄到|送到)"
    r"(?P<place>[\u4e00-\u9fffA-Za-z]{1,10}(?:柜子?|抽屉|架子?|箱子?|驿站|代收点|前台|办公室))"
    r"(?:[，,](?:最[上下]|第[一二三四五六七八九十])层)?"
    r")[。！!]?"
)
_UNCERTAIN_VALUE = re.compile(
    r"谁|哪|什么|怎么|多少|为何|不|没|可能|大概|好像|也许|应该|还是|暂时|"
    r"待定|待确认|未知|忘了|以前|那个|这个|原来|之前|别记|别存|别保存|[吗呢吧嘛么呀啊]$"
)

_QQ_SCOPE = """
    (:persona = '' OR kind <> 'incoming_msg' OR (
        COALESCE(
            CASE WHEN json_valid(payload) THEN NULLIF(json_extract(payload, '$.persona_id'), '') END,
            CASE WHEN contact_id LIKE 'owner:%' THEN substr(contact_id, 7) END
        ) = :persona
    ))
"""


def _explicit_short_statement(user: str) -> bool:
    match = _SHORT_STATEMENT.fullmatch(user)
    return bool(match and not _UNCERTAIN_VALUE.search(match["name"] or match["place"]))


class WriteGate:
    """inbox 的唯一消费者。"""

    def __init__(self, storage, interval_s: float = 2.0, on_incoming=None, *, qq_persona: str = ""):
        self._storage = storage
        self._interval = interval_s
        self._lock = threading.Lock()
        self._file_lock = None
        # 入站消息落地回调（B2）。**不由本模块 import ChatManager**：
        # services 层不认识 core 层，否则分层破掉、单测要拖起整个会话栈。
        # 调用方注入 `chat_manager.add_user_message` 即可，签名
        # `(payload: dict, contact_id: str) -> None`。为 None 时保持 B1 行为
        # （消息由调用方自己落库），这样 B1 的既有用例一行都不用改。
        self._on_incoming = on_incoming
        self._qq_persona = qq_persona
        # 每个 kind 一个 handler：handler(payload, contact_id, inbox_id) -> None
        self._handlers = {
            "memory_candidate": self._handle_memory_candidate,
            "incoming_msg": self._handle_incoming_msg,
            "event": self._handle_noop,
            "life_event": self._handle_noop,
        }

    # ── 生产者侧 ────────────────────────────────────────────────

    def submit(self, kind: str, contact_id: str, payload: dict,
               dedup_key: str = None) -> int:
        """把一次写入意图投进 inbox，返回 inbox.id（重复投递返回 0）。

        只做 INSERT，不做任何决策 —— 决策留给唯一的消费者 `drain()`。

        `dedup_key` 由生产方给（QQ 侧是 `qq:<message_id>`）。NapCat 重连后
        会重投最近事件，没有这个键的后果是**同一句话被她回三遍**。
        重复不算错误：静默返回 0，调用方据此知道"这条我见过"。
        """
        if not contact_id:
            raise ValueError("submit 必须给 contact_id：无归属的写入会污染主人画像")
        if self._qq_persona and kind == "incoming_msg":
            payload = {**payload, "persona_id": self._qq_persona}
        with self._storage._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO inbox (ts, kind, contact_id, payload, status, dedup_key) "
                    "VALUES (?, ?, ?, ?, 'pending', ?)",
                    (_now_local(), kind,
                     contact_id, json.dumps(payload, ensure_ascii=False),
                     dedup_key),
                )
            except sqlite3.IntegrityError:
                # idx_inbox_dedup 命中 —— 见过的事件，当成功但没新建行
                logger.debug("inbox 去重: %s", dedup_key)
                return 0
            inbox_id = cursor.lastrowid
            conn.commit()
        return int(inbox_id)

    def pending_count(self) -> int:
        with self._storage._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"SELECT COUNT(*) FROM inbox WHERE status = 'pending' AND {_QQ_SCOPE}",
                           {"persona": self._qq_persona})
            return int(cursor.fetchone()[0])

    # ── 消费者侧 ────────────────────────────────────────────────

    def drain(self, max_items: int = 50) -> Dict[str, Any]:
        """消费最多 max_items 条 pending，返回统计。

        handler 抛异常时该条留在 pending 并记 error，下一轮重试；
        handler 主动判定"不该记"（重复/太短）时记 dropped 并写明原因。
        """
        stats: Dict[str, Any] = {"consumed": 0, "dropped": 0, "errors": []}
        with self._lock:
            # 逐条取、逐条消费：一批里如果同时有多条相似记忆，先前的写入必须
            # 已经落库，去重才看得见它。整批预取会让同批重复内容全部漏过。
            last_id = 0
            for _ in range(max_items):
                try:
                    rows = self._fetch_pending(1, last_id)
                except sqlite3.OperationalError as exc:
                    if not locked_database(exc):
                        raise
                    stats["errors"].append("inbox busy")
                    break
                if not rows:
                    break
                inbox_id, kind, contact_id, payload = rows[0]
                last_id = inbox_id  # 失败项留到下一轮，避免一次 drain 重试 50 次
                handler = self._handlers.get(kind)
                if handler is None:
                    stats["errors"].append(f"unknown kind: {kind}")
                    self._mark_dropped(inbox_id, f"unknown_kind:{kind}")
                    continue
                try:
                    outcome = handler(payload, contact_id, inbox_id)
                except Exception as exc:  # noqa: BLE001 —— 单条失败不能拖垮整批
                    logger.error("inbox #%s 消费失败(%s): %s", inbox_id, kind, exc)
                    stats["errors"].append(f"#{inbox_id}: {exc}")
                    if locked_database(exc):
                        break  # 同一数据库暂时不可写，保留 pending，不消耗失败预算。
                    try:
                        self._mark_error(inbox_id, str(exc))
                    except sqlite3.OperationalError as mark_exc:
                        if not locked_database(mark_exc):
                            raise
                        break
                    continue
                if outcome == "dropped":
                    stats["dropped"] += 1
                else:
                    stats["consumed"] += 1
                if kind != "memory_candidate":
                    self._mark_consumed(inbox_id)
        return stats

    # ── inbox 读写 ─────────────────────────────────────────────

    def _fetch_pending(self, max_items: int, after: int = 0) -> List[tuple]:
        with self._storage._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, kind, contact_id, payload FROM inbox "
                f"WHERE status = 'pending' AND id > :after AND {_QQ_SCOPE} ORDER BY id LIMIT :limit",
                {"persona": self._qq_persona, "limit": max_items, "after": after},
            )
            rows = []
            for r in cursor.fetchall():
                payload = r[3]
                if isinstance(payload, str):
                    try:
                        payload = json.loads(payload)
                    except ValueError:
                        payload = {}
                rows.append((r[0], r[1], r[2], payload or {}))
            return rows

    def _mark_consumed(self, inbox_id: int) -> None:
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE inbox SET status = 'consumed', consumed_at = ? "
                "WHERE id = ?",
                (_now_local(), inbox_id),
            )
            conn.commit()

    def revive_candidate(self, inbox_id: int) -> bool:
        """维护入口：仅重驱指定的已修正记忆候选，绝不重发聊天消息。"""
        with self._storage._get_connection() as conn, conn:
            return conn.execute("""UPDATE inbox SET status='pending', attempts=0,
                error=NULL,consumed_at=NULL WHERE id=? AND kind='memory_candidate'
                AND status='dead'""", (inbox_id,)).rowcount == 1

    def _mark_error(self, inbox_id: int, error: str) -> None:
        with self._storage._get_connection() as conn, conn:
            conn.execute(
                "UPDATE inbox SET error = ?, attempts=attempts+1 WHERE id = ? AND status = 'pending'",
                (error[:500], inbox_id),
            )

            dead = conn.execute(
                "UPDATE inbox SET status='dead', consumed_at=? "
                "WHERE id=? AND status='pending' AND attempts>=?",
                (_now_local(), inbox_id, _MAX_FAILURES))
            if dead.rowcount:
                logger.error("inbox dead id=%s failures=%s", inbox_id, _MAX_FAILURES)

    def _mark_dropped(self, inbox_id: int, reason: str) -> None:
        with self._storage._get_connection() as conn, conn:
            conn.execute(
                "UPDATE inbox SET status = 'dropped', consumed_at = ?, "
                "error = ? WHERE id = ? AND status = 'pending'",
                (_now_local(), f"dropped:{reason}"[:500], inbox_id),
            )

    # ── handlers ───────────────────────────────────────────────

    def _handle_noop(self, payload: dict, contact_id: str, inbox_id: int) -> str:
        return "consumed"

    def _handle_incoming_msg(self, payload: dict, contact_id: str,
                             inbox_id: int) -> str:
        """入站消息落地（B2 起由 NapCat 走到这里）。

        调用方注入了 `on_incoming` 就交给它落库（B2：`chat_manager.add_user_message`），
        没注入则保持 B1 行为 —— 消息已由调用方自己存好，这里只是占位。
        """
        if self._on_incoming is None:
            return "consumed"
        self._on_incoming(payload, contact_id)
        return "consumed"

    def _handle_memory_candidate(self, payload: dict, contact_id: str,
                                 inbox_id: int) -> str:
        accepted, reason, _ = self.admit_memory(payload, contact_id, inbox_id=inbox_id)
        if reason == "error":
            raise RuntimeError("memory write failed")
        if not accepted:
            # 数据库作出的判定已经与证据更新一起提交。纯文本规则在事务外判定。
            if reason not in ("duplicate", "merged", "daily_cap", "monthly_cap"):
                self._mark_dropped(inbox_id, reason)
            return "dropped"
        return "consumed"

    def admit_memory(self, payload: dict, contact_id: str, *, source="chat", inbox_id=None):
        """同步准入，返回 (是否新增, 原因, 新行或合并目标的 id)。

        source 由调用点指定，不能由 inbox 的 payload 自报来源以绕过限制。
        """
        persona = (payload.get("persona_id") or "").strip()
        user = (payload.get("user_msg") or "").strip()
        ai = (payload.get("ai_msg") or "").strip()
        kind = {"arbitration": "fact", "extract": "fact", "remember": "fact", "summary": "summary",
                "promoted": "promoted"}.get(source, "utterance")
        event_key = None

        def result(reason, rid=None):
            _audit(persona, contact_id, reason)
            return reason == "accepted", reason, rid

        if not persona:
            return result("no_persona")
        # 只有历史 save_facts(..., owner_id=None) 兼容未归属调用。
        if not (contact_id or "").strip() and not (source == "extract" and contact_id is None):
            return result("no_owner")
        if source == "chat":
            if (not ai or ai == "[已读不回]" or payload.get("silence")
                    or (payload.get("metadata") or {}).get("silence")):
                return result("silent")
            short = len("".join((user + ai).split())) < MIN_TEXT_LEN
            if not user or (short and not _explicit_short_statement(user)):
                return result("short")
            if _is_meta_question(user) or (
                    user.endswith(("？", "?")) and not any((payload.get("entities") or {}).values())
                    and not derive_fact_key(user)
                    and not re.search(r"我(?:喜欢|讨厌|有|要|计划|打算|养|叫|是|在|[^？?]{1,30}了(?:[，,。]|感觉|觉得|心情))", user)):
                return result("question")
        elif source == "arbitration":
            event_key = payload.get("arbitration_key")
            if (not isinstance(event_key, str) or not event_key.startswith("daily:")
                    or not user.startswith("用户") or not 5 <= len(user) <= 120):
                return result("invalid_fact")
        elif source == "extract":
            if not 5 <= len(user) <= 120:
                return result("invalid_fact")
        elif source == "remember":
            if not user or len(user) > 120:
                return result("invalid_fact")
        elif source == "summary":
            offset = payload.get("summary_offset")
            sid = payload.get("session_id")
            if not sid or len(user) < 5 or type(offset) is not int or offset <= 0:
                return result("invalid_summary")
            event_key = json.dumps([sid, offset, payload.get("feedback_version", "")])
        elif source == "promoted":
            event_key = payload.get("episode_key")
            if not user or not event_key:
                return result("invalid_episode")
        elif source == "slang":
            if not contact_id.startswith("qq:group:") or not user or not ai:
                return result("invalid_group")
        else:
            return result("invalid_source")

        decision = None

        def record_decision(conn, reason):
            nonlocal decision
            decision = reason
            if inbox_id is None:
                return
            success = reason == "accepted"
            cur = conn.execute(
                "UPDATE inbox SET status=?, consumed_at=?, error=? "
                "WHERE id=? AND status='pending' AND kind='memory_candidate' AND contact_id=?",
                ("consumed" if success else "dropped", _now_local(),
                 None if success else "dropped:" + reason, inbox_id, contact_id))
            if cur.rowcount != 1:
                raise RuntimeError("inbox already handled")

        try:
            rid, inserted = self._storage.save_memory(
                persona_id=persona, user_msg=user, ai_msg=ai, kind=kind,
                keywords=payload.get("keywords") or [], topics=payload.get("topics"),
                category=payload.get("category", "日常"), emotion=payload.get("emotion", ""),
                significance=(0.8 if source == "remember" else 0.7 if source == "summary"
                              else float(payload.get("significance", 0.5))),
                session_id=payload.get("session_id", ""), source_time=payload.get("source_time", ""),
                entities=payload.get("entities"), owner_id=contact_id,
                visibility="private" if source == "slang" else payload.get("visibility", "shared"),
                daily_limit={"fact": DAILY_FACT_QUOTA, "utterance": DAILY_UTTERANCES}.get(kind),
                monthly_limit=None if kind == "fact" else MONTHLY_MEMORIES,
                on_decision=record_decision,
                **({"event_key": event_key, "source_digest": payload.get("source_digest", "")}
                   if event_key else {}),
            )
        except Exception as exc:
            if inbox_id is not None and locked_database(exc):
                raise
            return result("error")
        if rid is None:
            return result(decision if decision in ("daily_cap", "monthly_cap") else "error")
        return result("accepted" if inserted else (decision or "duplicate"), rid)
