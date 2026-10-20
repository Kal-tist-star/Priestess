"""联系人登记 —— "现在说话的是谁"

为什么单独一个模块
------------------
``StorageService`` 只依赖 ``path_utils``，不认识人设配置（不 import
``config.default_personas``）。而主人行（``owner:<persona>``）需要人设名，
把这件事塞进 ``_init_database()`` 会破坏分层：存储层得反过来知道业务里有哪些
角色。

所以 owner 行是**懒创建**的 —— 第一次真正要用到"这个人是谁"时由业务层调用
``ensure_owner(persona)``，用 ``INSERT ... ON CONFLICT DO NOTHING`` 保证幂等。

id 设计
-------
``owner:银狼`` / ``qq:123456`` / ``world:银狼``。带前缀的字符串而不是自增整数，
理由是它会在日志、JSON 记忆文件、inbox 里到处出现 —— 排障时能一眼看出是谁，
比对着 42 猜半天强。代价是多了几个字节，值。
"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from ..utils.logger import get_logger

logger = get_logger(__name__)

# 信任层级 —— 权限，与"感情"分开，两者不能互相推导
# （她可以很喜欢一个人，同时不让他改自己的东西）
TIER_OWNER = 0        # 主人：可以下指令
TIER_VERIFIED = 1     # 认识的人：说过话、验证过身份
TIER_UNKNOWN = 2      # 陌生人：默认值
TIER_HOSTILE = 3      # 可疑：只读，且要防套话

TIER_NAMES = {
    TIER_OWNER: "主人",
    TIER_VERIFIED: "认识的人",
    TIER_UNKNOWN: "陌生人",
    TIER_HOSTILE: "可疑",
}

# 关系档位 —— 她对这个人的心理定位（快照），与 RelationshipStage 的四维
# 连续量刻意不合并：允许"亲密度 80 但此刻只想把他当熟人"这种不同步。
RELATIONS = ("stranger", "acquaintance", "friend", "close", "bestie")


def owner_id(persona: str) -> str:
    """主人在该人设下的 contact id。"""
    return f"owner:{persona}"


def qq_id(uin) -> str:
    """QQ 号对应的 contact id。"""
    return f"qq:{uin}"


def world_id(persona: str) -> str:
    """她自己的世界知识（不属于任何具体联系人，但只在这条人设线下可见）。"""
    return f"world:{persona}"


class ContactRegistry:
    """contacts 表的读写入口。"""

    def __init__(self, storage):
        self._storage = storage

    # ---------- 内部 ----------

    def _row_to_dict(self, row) -> Dict[str, Any]:
        d = dict(row)
        for key in ("aliases", "boundaries", "metadata"):
            raw = d.get(key)
            if isinstance(raw, str):
                try:
                    d[key] = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    d[key] = {} if key == "metadata" else []
        d["tier_name"] = TIER_NAMES.get(d.get("trust_tier"), "陌生人")
        return d

    # ---------- 写 ----------

    def ensure_owner(self, persona: str) -> Dict[str, Any]:
        """确保主人行存在并返回它（幂等，可以随便调）。"""
        cid = owner_id(persona)
        now = datetime.now().isoformat()
        with self._storage._get_connection() as conn:
            conn.execute("""
                INSERT INTO contacts
                    (id, persona_id, platform, external_id, display_name,
                     relation, trust_tier, first_seen, last_seen, met_via,
                     impression, msg_count, metadata)
                VALUES (?, ?, 'local', NULL, ?, 'bestie', ?, ?, ?, 'local',
                        '本人', 0, '{}')
                ON CONFLICT(id) DO NOTHING
            """, (cid, persona, persona, TIER_OWNER, now, now))
            conn.commit()
            row = conn.execute("SELECT * FROM contacts WHERE id = ?", (cid,)).fetchone()
        return self._row_to_dict(row) if row else {}

    def upsert(self, contact_id: str, **fields) -> Dict[str, Any]:
        """按 id 插入或部分更新。未给的字段保持不变。

        ``aliases`` / ``boundaries`` / ``metadata`` 传 list/dict 会自动序列化。
        """
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()
            now = datetime.now().isoformat()
            if row is None:
                persona = fields.pop("persona_id", "")
                platform = fields.pop("platform", "qq" if contact_id.startswith("qq:") else "local")
                ext = fields.pop("external_id", None)
                if ext is None and contact_id.startswith("qq:"):
                    ext = contact_id.split(":", 1)[1]
                cols = {
                    "id": contact_id,
                    "persona_id": persona,
                    "platform": platform,
                    "external_id": ext,
                    "display_name": fields.pop("display_name", None),
                    "aliases": json.dumps(fields.pop("aliases", []), ensure_ascii=False),
                    "relation": fields.pop("relation", "stranger"),
                    "trust_tier": fields.pop("trust_tier", TIER_UNKNOWN),
                    "first_seen": now,
                    "last_seen": now,
                    "met_via": fields.pop("met_via", None),
                    "impression": fields.pop("impression", None),
                    "note": fields.pop("note", None),
                    "boundaries": json.dumps(fields.pop("boundaries", []), ensure_ascii=False),
                    "msg_count": fields.pop("msg_count", 0),
                    "metadata": json.dumps(fields.pop("metadata", {}), ensure_ascii=False),
                }
                placeholders = ", ".join("?" * len(cols))
                conn.execute(
                    f"INSERT OR IGNORE INTO contacts ({', '.join(cols)}) VALUES ({placeholders})",
                    tuple(cols.values()),
                )
            else:
                if not fields:
                    return self._row_to_dict(row)
                sets = []
                vals: List[Any] = []
                for key, value in fields.items():
                    if key in ("aliases", "boundaries", "metadata") and not isinstance(value, str):
                        value = json.dumps(value, ensure_ascii=False)
                    sets.append(f"{key} = ?")
                    vals.append(value)
                vals.append(contact_id)
                conn.execute(
                    f"UPDATE contacts SET {', '.join(sets)} WHERE id = ?", tuple(vals)
                )
            conn.commit()
            out = conn.execute(
                "SELECT * FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()
        return self._row_to_dict(out) if out else {}

    def touch(self, contact_id: str, *, msg_delta: int = 1) -> None:
        """更新 last_seen 与消息计数。"""
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE contacts SET last_seen = ?, msg_count = msg_count + ? WHERE id = ?",
                (datetime.now().isoformat(), msg_delta, contact_id),
            )
            conn.commit()

    def mark_viewed_by_owner(self, contact_id: str) -> None:
        """记录"主人看过这个人的私聊内容"—— 透明性留痕。"""
        with self._storage._get_connection() as conn:
            conn.execute(
                "UPDATE contacts SET last_viewed_by_owner = ? WHERE id = ?",
                (datetime.now().isoformat(), contact_id),
            )
            conn.commit()

    # ---------- 读 ----------

    def get(self, contact_id: str) -> Optional[Dict[str, Any]]:
        with self._storage._get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM contacts WHERE id = ?", (contact_id,)
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def find_by_external(self, persona: str, platform: str, external_id: str):
        """按 (人设, 平台, 外部 id) 找人 —— QQ 消息里只知道 uin 时用。"""
        with self._storage._get_connection() as conn:
            row = conn.execute("""
                SELECT * FROM contacts
                WHERE persona_id = ? AND platform = ? AND external_id = ?
            """, (persona, platform, str(external_id))).fetchone()
        return self._row_to_dict(row) if row else None

    def list_for_persona(self, persona: str, include_owner: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM contacts WHERE persona_id = ?"
        params: List[Any] = [persona]
        if not include_owner:
            sql += " AND id != ?"
            params.append(owner_id(persona))
        sql += " ORDER BY last_seen DESC"
        with self._storage._get_connection() as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def owner(self, persona: str) -> Dict[str, Any]:
        return self.get(owner_id(persona)) or self.ensure_owner(persona)
