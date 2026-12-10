"""B2.1 outbox —— 所有出站消息的唯一入口，L0 阶段没人审就发不出去。

为什么要有这张表的第二道（`inbox` 是第一道）：

    · **审计**：她说过什么，必须留下"谁批的、什么时候批的"。
      `approved_by` 不是形式字段 —— 没有它，事后无法回答"这句是谁放行的"。
    · **断线**：NapCat 掉线时想发的话先落库，比"在内存里排队然后丢了"强。
    · **防重**：同一条回复被两次点"发"只发一次（`approved → sending` 一次性迁移）。

L0 的硬边界写在 `claim_next()` 里：`sending` 是唯一能进传输层的状态，
而它只能从 `approved` 迁移过来。所以"忘了审批就发出去"在这层做不到。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 状态机：pending → approved → sending → sent
#                    ↘ dropped        ↘ failed（重试次数用完后落这里）
#          approved → stale（通过后太久没发，不自动补发，等人看）
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_SENDING = "sending"
STATUS_SENT = "sent"
STATUS_FAILED = "failed"
STATUS_STALE = "stale"
STATUS_DROPPED = "dropped"

KIND_TEXT = "text"
KIND_STICKER = "sticker"
KIND_IMAGE = "image"
# 语音消息（2026-10-23 B4）：payload 里 `path` 指向 GPT-SoVITS 合成出来的
# wav，`text` 保留原文（审核面板要看"她说了什么"，光看文件名看不出来）。
KIND_VOICE = "voice"

# 审核通过后多久还没发出去就算过期。**不自动重发**：半夜漏发的"晚安"
# 早上补发没有意义，不如让主人自己决定。
STALE_HOURS = 4
PROACTIVE_CHAT_STALE_MINUTES = 15

# 发送失败最多重试几次（不是审核重试）
MAX_RETRY = 2


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Outbox:
    """出站队列。线程安全靠"每次操作一个短事务"+ SQLite 自己的锁。"""

    def __init__(self, storage):
        self._storage = storage

    # `StorageService._get_connection()` 是**生成器**（线程级复用连接，yield 完
    # 不关），所以一处 `with self._conn() as conn:` 就够了；千万不要
    # `__enter__()` 之后再 `conn.close()`，那会把整条线程共用的连接关掉。
    def _conn(self):
        return self._storage._get_connection()

    # ── 写入 ────────────────────────────────────────────────────

    def submit(self, contact_id: str, kind: str, payload: Dict[str, Any],
               *, scrub_hits: List[str] = None) -> int:
        """产出一条待审消息，返回 outbox id。

        `scrub_hits` 是 `scrub_outgoing()` 的命中列表 —— **必须存下来**，
        审核面板要让主人一眼看到"这句差点说了什么"。它不是日志，是证据。
        """
        if not contact_id:
            raise ValueError("submit 必须给 contact_id：无归属的出站不知道发给谁")
        body = json.dumps(payload or {}, ensure_ascii=False)
        meta = {"scrub_hits": list(scrub_hits or [])}
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO outbox (ts, contact_id, kind, payload, status, error) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (_now(), contact_id, kind or KIND_TEXT, body, STATUS_PENDING,
                 json.dumps(meta, ensure_ascii=False)),
            )
            conn.commit()
            return int(cur.lastrowid or 0)

    # ── 审核 ────────────────────────────────────────────────────

    def approve(self, outbox_id: int, approved_by: str) -> bool:
        """主人放行。`approved_by` 为空一律拒绝 —— 这是 L0 的全部意义。"""
        who = (approved_by or "").strip()
        if not who:
            raise ValueError("approve 必须给 approved_by：L0 没有匿名放行")
        return self._transition(
            outbox_id, from_status=STATUS_PENDING, to_status=STATUS_APPROVED,
            extra={"approved_by": who, "approved_at": _now()},
        )

    def drop(self, outbox_id: int, approved_by: str = "owner") -> bool:
        return self._transition(
            outbox_id, from_status=STATUS_PENDING, to_status=STATUS_DROPPED,
            extra={"approved_by": approved_by, "approved_at": _now()},
        )

    def rewrite(self, outbox_id: int, text: str, approved_by: str) -> bool:
        """改写后直接放行：**改写发生在审批前，改写者就是审批者**。"""
        who = (approved_by or "").strip()
        if not who:
            raise ValueError("rewrite 必须给 approved_by")
        row = self.get(outbox_id)
        if not row or row["status"] != STATUS_PENDING:
            return False
        payload = row["payload"]
        payload["text"] = text
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE outbox SET payload = ?, status = ?, approved_by = ?, "
                "approved_at = ? WHERE id = ? AND status = ?",
                (json.dumps(payload, ensure_ascii=False), STATUS_APPROVED, who,
                 _now(), int(outbox_id), STATUS_PENDING),
            )
            conn.commit()
            return cur.rowcount == 1

    def claim_next(self, accept=None, *, prioritize_replies=False) -> Optional[Dict[str, Any]]:
        """取一条可发送的消息并原子地标成 `sending`。

        `WHERE status='approved'` 是唯一入口条件 —— `pending` 的行在 SQL
        层面就取不出来，所以"没审就发"在这层是做不到的，不是"要记得别做"。

        `accept(contact_id, payload) -> bool`（2026-11-03 多开）：两个号
        共用同一张 outbox，各自只该发自己产生的那些行 —— 否则两个桥会互相
        抢，A 号的回复从 B 号的号里发出去。谓词在**认领之前**判断，不匹配
        就跳过继续找下一条；认领之后再回退在并发下不可靠，而发错号的代价
        比晚发几分钟高得多。
        """
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT id, contact_id, payload FROM outbox WHERE status = ?
                ORDER BY CASE WHEN ? AND json_valid(payload)
                              THEN json_type(payload, '$._proactive') IS NOT NULL ELSE 0 END, id
            """, (STATUS_APPROVED, prioritize_replies))
            rows = cur.fetchall()
        for raw_id, raw_contact, raw_payload in rows:
            if accept is not None:
                try:
                    payload = json.loads(raw_payload or "{}")
                except Exception:  # noqa: BLE001 —— 坏 payload 不阻断别的行
                    payload = {}
                try:
                    if not accept(str(raw_contact or ""),
                                  payload if isinstance(payload, dict) else {}):
                        continue
                except Exception:  # noqa: BLE001
                    # 回调签名写错会让**整队列**永远发不出去，而且一条日志都没有
                    # —— 2026-12-10 压测踩到：accept 传成单参 lambda，300 条全卡在
                    # approved、claim_next 永远返回 None。这里必须留痕，否则只能靠猜。
                    logger.warning("outbox.claim_next: accept 回调抛异常，跳过行 %s",
                                   raw_id, exc_info=True)
                    continue
            outbox_id = int(raw_id)
            with self._conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE outbox SET status = ? WHERE id = ? AND status = ?",
                    (STATUS_SENDING, outbox_id, STATUS_APPROVED),
                )
                if cur.rowcount != 1:
                    # 另一个桥/另一轮已经认领了，看下一条。
                    conn.rollback()
                    continue
                conn.commit()
            return self.get(outbox_id)
        return None

    def mark_sent(self, outbox_id: int) -> bool:
        return self._transition(outbox_id, from_status=STATUS_SENDING,
                                to_status=STATUS_SENT, extra={"sent_at": _now()})

    def mark_proactive_sent(self, item, persona, *, group):
        """在同一事务记录渠道确认和聊天历史；重试同一行不会追加第二个气泡。"""
        from uuid import uuid4

        payload = item["payload"]
        at = datetime.now().isoformat()
        contact = item["contact_id"] if group else f"owner:{persona}"
        with self._conn() as conn:
            changed = conn.execute(
                "UPDATE outbox SET status=?, sent_at=? WHERE id=? AND status=?",
                (STATUS_SENT, at, item["id"], STATUS_SENDING)).rowcount
            if not changed:
                return False
            # 联系人与入站会话使用同一查找顺序。
            row = conn.execute("""
                SELECT s.id FROM sessions s LEFT JOIN messages m ON m.session_id=s.id
                WHERE s.persona_id=? AND json_extract(s.metadata, '$.contact_id')=?
                GROUP BY s.id ORDER BY COUNT(m.id) DESC, s.updated_at DESC LIMIT 1
            """, (persona, contact)).fetchone()
            session_id = row[0] if row else str(uuid4())
            if not row:
                conn.execute("INSERT INTO sessions(id,title,persona_id,created_at,updated_at,metadata) "
                             "VALUES(?,?,?,?,?,?)", (session_id, f"与{persona}的对话", persona,
                                                    at, at, json.dumps({"contact_id": contact})))
            text = payload.get("text") or payload.get("tag") or ""
            meta = {"proactive": True, "delivery_id": payload["_proactive"]["delivery_id"],
                    "outbox_id": item["id"]}
            conn.execute("INSERT INTO messages(session_id,role,content,timestamp,metadata) "
                         "VALUES(?,'assistant',?,?,?)", (session_id, text, at, json.dumps(meta)))
            conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (at, session_id))
            conn.commit()
        return True

    def pending_proactive_receipts(self, persona):
        with self._conn() as conn:
            rows = conn.execute("""
                SELECT * FROM outbox WHERE status=? AND json_valid(payload)
                AND json_extract(payload,'$._bridge')=?
                AND json_extract(payload,'$._proactive') IS NOT NULL
                AND json_extract(payload,'$._ack') IS NULL ORDER BY id
            """, (STATUS_SENT, persona)).fetchall()
        return [self._row(row) for row in rows]

    def confirm_proactive_receipt(self, row_id):
        with self._conn() as conn:
            conn.execute("UPDATE outbox SET payload=json_set(payload,'$._ack',1) "
                         "WHERE id=? AND status=?", (row_id, STATUS_SENT))
            conn.commit()

    def mark_failed(self, outbox_id: int, error: str, retry: bool = True) -> bool:
        """发送失败。重试次数用完就留在 `failed`，不自己起来。"""
        row = self.get(outbox_id)
        if not row:
            return False
        count = int(row.get("retry_count") or 0) + 1
        back = retry and count < MAX_RETRY
        with self._conn() as conn:
            conn.execute(
                "UPDATE outbox SET status = ?, error = ?, retry_count = ? "
                "WHERE id = ? AND status = ?",
                (STATUS_APPROVED if back else STATUS_FAILED, error or "",
                 count, int(outbox_id), STATUS_SENDING),
            )
            conn.commit()
            return True

    def recover_interrupted_sends(self) -> int:
        """A previous process may have sent the packet without persisting its receipt."""
        with self._conn() as conn, conn:
            return conn.execute(
                "UPDATE outbox SET status=?, error=? WHERE status=?",
                (STATUS_FAILED, "送达状态未知：Core 在发送时退出，请核对 QQ 后再重试",
                 STATUS_SENDING)).rowcount

    def requeue(self, outbox_id: int, approved_by: str = "owner", *, bulk: bool = False) -> bool:
        """把 `failed` / `stale` 重新排进待发队列（人工重试）。

        为什么不让它自己起来：`mark_failed` 的 `retry=True` 只在 `MAX_RETRY`
        以内自动回 `approved`，用完就落 `failed` 躺平 —— 那是刻意的，半夜
        发不出去的"晚安"早上自动补发没有意义。重试必须由人按，所以这里
        要求 `approved_by`（同 `approve`，不做匿名放行），并把 `retry_count`
        清零：这一次是**新的一次尝试**，不是第 3 次。
        """
        who = (approved_by or "").strip()
        if not who:
            raise ValueError("requeue 必须给 approved_by：重试也要有人认账")
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE outbox SET status = ?, approved_by = ?, approved_at = ?, "
                "error = ?, retry_count = 0 "
                "WHERE id = ? AND status IN (?, ?) AND (?=0 OR "
                "(status='failed' AND COALESCE(error,'') NOT LIKE '%未知%' "
                "AND COALESCE(error,'') NOT LIKE '%QQ action%' "
                "AND json_extract(payload,'$._proactive') IS NULL))",
                (STATUS_APPROVED, who, _now(), "", int(outbox_id),
                 STATUS_FAILED, STATUS_STALE, int(bulk)),
            )
            conn.commit()
            return cur.rowcount == 1

    def expire_stale(self, now: Optional[datetime] = None) -> int:
        """把审核通过太久还没发出的标成 `stale`。**不重发**，等人看。"""
        now = now or datetime.now()
        cutoff = (now - timedelta(hours=STALE_HOURS)).isoformat(timespec="seconds")
        chat_cutoff = (now - timedelta(minutes=PROACTIVE_CHAT_STALE_MINUTES)).isoformat(timespec="seconds")
        with self._conn() as conn:
            expired_chat = conn.execute("""
                UPDATE outbox SET status = ?, error = ?
                WHERE status IN (?, ?) AND ts < ? AND CASE WHEN json_valid(payload) THEN
                    json_type(payload, '$._proactive') = 'object'
                    AND COALESCE(json_extract(payload, '$._proactive.episode'), '') = ''
                    ELSE 0 END
            """, (STATUS_STALE, "主动闲聊已过时", STATUS_PENDING, STATUS_APPROVED, chat_cutoff)).rowcount
            cur = conn.execute(
                "UPDATE outbox SET status = ? WHERE status = ? "
                "AND approved_at IS NOT NULL AND approved_at < ?",
                (STATUS_STALE, STATUS_APPROVED, cutoff),
            )
            conn.commit()
            return expired_chat + int(cur.rowcount or 0)

    def prune(self, *, keep_days: int = 30,
              statuses: tuple = (STATUS_SENT, STATUS_FAILED,
                                 STATUS_DROPPED, STATUS_STALE)) -> int:
        """删掉早就落幕的出站记录，返回删除行数。

        这张表**只增不减**：`expire_stale()` 只是把过期的 pending/approved 标成
        `stale`，一行都不删。2026-12-10 实测 784 B/条 —— 一天 300 条就是 85 MB/年，
        不会爆但也没有上限；SQLite 不 VACUUM 还不缩文件。

        只删**终态**：pending / approved / sending 是还没发出去的，删了就是丢消息，
        那叫数据丢失，不叫清理。非法状态名一律被过滤掉，调用方写成什么样都删不到活行。
        """
        if keep_days <= 0:
            return 0
        allowed = (STATUS_SENT, STATUS_FAILED, STATUS_DROPPED, STATUS_STALE)
        wanted = tuple(s for s in statuses if s in allowed) or allowed
        cutoff = (datetime.now() - timedelta(days=int(keep_days))
                  ).isoformat(timespec="seconds")
        marks = ",".join("?" for _ in wanted)
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(
                f"DELETE FROM outbox WHERE status IN ({marks}) AND ts < ?",
                (*wanted, cutoff),
            )
            n = int(cur.rowcount or 0)
            conn.commit()
        if n:
            logger.info("outbox 清理：删掉 %d 条 %d 天前的终态记录", n, keep_days)
        return n

    # ── 读取 ────────────────────────────────────────────────────

    def get(self, outbox_id: int) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM outbox WHERE id = ?",
                               (int(outbox_id),)).fetchone()
        return self._row(row) if row else None

    def list(self, status: str = STATUS_PENDING, limit: int = 50
             ) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE status = ? ORDER BY id LIMIT ?",
                (status, int(limit)),
            ).fetchall()
        return [self._row(r) for r in rows]

    def count(self, status: str = STATUS_PENDING) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT COUNT(*) FROM outbox WHERE status = ?",
                               (status,)).fetchone()
        return int(row[0] if row else 0)

    def summary(self) -> Dict[str, int]:
        """各状态计数，**一次查完**。

        面板角标和健康自检都要"还有多少条没出去"。挨个 `count()` 是 7 次
        往返，而且两次 count 之间状态可能变了 —— 汇总数字自己就对不上。
        """
        out = {s: 0 for s in (STATUS_PENDING, STATUS_APPROVED, STATUS_SENDING,
                              STATUS_SENT, STATUS_FAILED, STATUS_STALE,
                              STATUS_DROPPED)}
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) FROM outbox GROUP BY status").fetchall()
        for status, n in rows:
            out[str(status)] = int(n)
        return out

    def list_many(self, statuses: List[str], limit: int = 50
                  ) -> List[Dict[str, Any]]:
        """一次取多个状态的行（旧 → 新）。

        滞留视图要的是"所有还没落地成 sent 的"：approved（等着发）、sending
        （卡在途中的半条）、failed（重试用完）、stale（通过太久没发）。分成
        四次 `list()` 再拼，排序会乱，而这一页的全部价值就是"谁等最久"。
        """
        statuses = [str(s) for s in (statuses or [])]
        if not statuses:
            return []
        marks = ",".join("?" for _ in statuses)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM outbox WHERE status IN ({marks}) ORDER BY id LIMIT ?",
                (*statuses, int(limit)),
            ).fetchall()
        return [self._row(r) for r in rows]

    def oldest_unsent(self) -> Optional[Dict[str, Any]]:
        """还没发出去的行里**最老的那一条**（含积压了多久）。

        健康自检要一句"最老的已经压了 N 小时"，而不是一个计数 —— 12 条
        刚生成的和 12 条压了两天的，严重程度差一个数量级。
        """
        rows = self.list_many([STATUS_PENDING, STATUS_APPROVED, STATUS_SENDING,
                               STATUS_FAILED, STATUS_STALE], limit=1)
        if not rows:
            return None
        item = dict(rows[0])
        try:
            stamp = datetime.fromisoformat(str(item.get("ts") or ""))
            item["age_hours"] = round(
                (datetime.now() - stamp).total_seconds() / 3600.0, 1)
        except (TypeError, ValueError):
            item["age_hours"] = None
        return item

    def list_auto(self, limit: int = 20) -> List[Dict[str, Any]]:
        """L1 自动放行的记录（事后审计用，含还没发出去的 approved）。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM outbox WHERE approved_by LIKE 'auto:%' "
                "AND status IN (?, ?, ?, ?) ORDER BY id DESC LIMIT ?",
                (STATUS_APPROVED, STATUS_SENT, STATUS_FAILED, STATUS_STALE,
                 int(limit)),
            ).fetchall()
        return [self._row(r) for r in rows]

    # ── 内部 ────────────────────────────────────────────────────

    def _transition(self, outbox_id: int, *, from_status: str, to_status: str,
                    extra: Dict[str, Any] = None) -> bool:
        sets = ["status = ?"]
        params: List[Any] = [to_status]
        for key, value in (extra or {}).items():
            sets.append(f"{key} = ?")
            params.append(value)
        params.extend([int(outbox_id), from_status])
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE outbox SET {', '.join(sets)} WHERE id = ? AND status = ?",
                params,
            )
            conn.commit()
            return cur.rowcount == 1

    @staticmethod
    def _row(row) -> Dict[str, Any]:
        """行 → dict。`error` 列被复用成 JSON 元数据（scrub_hits），
        只有它不是 JSON 时才当纯错误文本读。"""
        item = {k: row[k] for k in row.keys()}
        try:
            item["payload"] = json.loads(row["payload"] or "{}")
        except ValueError:
            item["payload"] = {}
        raw_error = row["error"] or ""
        scrub_hits: List[str] = []
        error_text = raw_error
        if raw_error.startswith("{"):
            try:
                meta = json.loads(raw_error)
            except ValueError:
                meta = None
            if isinstance(meta, dict) and "scrub_hits" in meta:
                scrub_hits = list(meta.get("scrub_hits") or [])
                error_text = ""
        item["scrub_hits"] = scrub_hits
        item["error_text"] = error_text
        return item
