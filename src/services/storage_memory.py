"""存储服务 — 记忆子系统（从 storage_service 拆分的 mixin）"""





import difflib
import sqlite3
import hashlib
import json
import re
from contextlib import contextmanager


from datetime import datetime





from ..utils.logger import get_logger





logger = get_logger(__name__)

# 写入近似去重（第 1B 批第一刀）：同一段对话重复写入只保留 1 行，
# evidence_count 累加。阈值与窗口由 write_gate 复用，别在两处各写一份。
WRITE_DEDUP_RATIO = 0.92
WRITE_DEDUP_WINDOW = 200


# 相似度本身无法分辨“周三/周四”“爱吃/不爱吃”。只把空白、
# 语气标点和独立语气词当作可忽略差异。保留数字符号、否定和具体值。
_PAUSE = re.compile(r"[\s，。！？、；：…~!?]+")
_FILLER = re.compile(r"^(?:嗯+|呃+|唔+)[，、。！\s]+|[，、。！\s]+(?:嗯+|呃+|唔+)$")


def dialogue_digest(user, ai):
    raw = json.dumps([user, ai], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _memory_excerpt(text):
    """保留两端供召回，省略号占一个字符。查重使用截取前的全文。"""
    return text if len(text) <= 200 else text[:99] + "…" + text[-100:]


def locked_database(exc):
    return (isinstance(exc, sqlite3.OperationalError)
            and getattr(exc, "sqlite_errorcode", 0) & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED))


def _same_wording(text):
    return _PAUSE.sub("", _FILLER.sub("", text.strip()))


def _duplicate_reason(old_user, old_ai, user, ai):
    old_user, old_ai = old_user or "", old_ai or ""
    if old_user == user and old_ai == ai:
        return "duplicate"
    if (_same_wording(old_user) != _same_wording(user)
            or _same_wording(old_ai) != _same_wording(ai)):
        return None
    if _PAUSE.sub("", old_user) == _PAUSE.sub("", user) and _PAUSE.sub("", old_ai) == _PAUSE.sub("", ai):
        return "duplicate"
    ratio = difflib.SequenceMatcher(None, old_user + "\n" + old_ai,
                                    user + "\n" + ai, autojunk=False).ratio()
    if ratio > WRITE_DEDUP_RATIO:
        return "duplicate"
    return "merged" if ratio >= 0.80 else None


def _merge_tags(old, new, limit):
    values = [v for v in (old or "").split(",") if v]
    return ",".join(list(dict.fromkeys(values + list(new or ())))[:limit])


def _source_weight(row: dict) -> float:
    """摘要 vs 原文的排位权重。

    `_extract_facts` 写进来的是第三人称概括（「用户的部署脚本…」），而真正
    有用的答案往往是原始对话片段（「今天走得太多，脚底磨了个泡。」）。
    实测（2026-12-10，284 条库）：查「脚」时摘要里的「部署脚本」稳稳压过
    原文，她连问五道记忆题全答「没记到」。摘要在词频上天生更容易命中宽泛
    查询，所以排序时给它打折，让原文优先浮上来。
    """
    return 0.6 if row.get("kind") in ("fact", "summary") else 1.0








class StorageMemoryMixin:


    """对话记忆的存取、检索、衰减"""


    # ---------------------------------------------------------------


    # 记忆数据库 — 关键词索引的对话记忆


    # ---------------------------------------------------------------





    def count_memories_since(self, persona_id: str, since_iso: str,
                             kind: str = None) -> int:
        """S5′ 日配额：自 since_iso 起写入的条数（timestamp 列，ISO 前缀可比较）。

        kind 给了就只数该类（配额只约束自动抽取的 fact，不数普通对话记忆）。
        任何异常返回 0 —— 配额是"防一天灌爆"，不该因为读不到计数而丢记忆。
        """
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                sql = ("SELECT COUNT(*) FROM memories "
                       "WHERE persona_id = ? AND timestamp >= ?")
                params = [persona_id, since_iso]
                if kind:
                    sql += " AND kind = ?"
                    params.append(kind)
                cur.execute(sql, tuple(params))
                row = cur.fetchone()
                return int(row[0]) if row else 0
        except Exception:
            return 0

    @contextmanager
    def _memory_transaction(self):
        """写之前锁定候选与配额，异常回滚。禁止意外提交调用者的事务。"""
        with self._get_connection() as conn:
            if conn.in_transaction:
                raise RuntimeError("memory write requires an independent transaction")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield conn

    def save_memory(self, persona_id: str, user_msg: str, ai_msg: str,
                    keywords: list, topics: list = None, category: str = "日常",
                    emotion: str = "", significance: float = 0.5,
                    session_id: str = "", entities: dict = None,
                    owner_id: str = None, visibility: str = "shared", source_time: str = "",
                    kind: str = "utterance", *, daily_limit=None, monthly_limit=None,
                    on_decision=None, event_key=None, source_digest=""):
        """原子查重、检查配额并写入。返回 (id, inserted)，失败为 (None, False)。

        on_decision 在同一事务内确认收件箱。外层 _get_connection 只复用连接，
        内层 sqlite 上下文负责提交与异常回滚，不能在写入回执前提前 commit。
        """
        try:
            all_keywords = list(keywords)
            for values in (entities or {}).values():
                all_keywords.extend(values)
            all_keywords = list(dict.fromkeys(all_keywords))[:15]
            kind = kind or "utterance"
            visibility = visibility or "shared"
            digest = bytes.fromhex(source_digest) if source_digest else None
            if max(len(user_msg), len(ai_msg)) > 200:
                # 用 JSON 分隔双方原文，避免同一串文字分属不同说话人时碰撞。
                digest = dialogue_digest(user_msg, ai_msg)
                user_msg, ai_msg = _memory_excerpt(user_msg), _memory_excerpt(ai_msg)
            with self._memory_transaction() as conn:
                if event_key and kind == "fact":
                    from .daily_consolidation import current
                    if not current(conn, persona_id, owner_id, visibility, event_key):
                        return None, False
                if event_key and kind == "summary":
                    # 生成摘要和登记索引之间也可能发生纠错，在写事务内复核。
                    from .memory_feedback import feedback_version, rules_from_connection
                    current = rules_from_connection(conn, persona_id, owner_id)
                    if json.loads(event_key)[2] != feedback_version(current):
                        return None, False
                if event_key:
                    event = (persona_id, owner_id, kind, event_key)
                    prior = conn.execute(
                        "SELECT memory_id FROM memory_write_events WHERE persona_id=? "
                        "AND owner_id=? AND kind=? AND event_key=?", event).fetchone()
                    if prior:
                        return prior[0], False
                    if kind == "promoted":
                        original = self._episode_original(conn, persona_id, owner_id, visibility,
                                                          user_msg, ai_msg, digest)
                        if original:
                            conn.execute("UPDATE memories SET evidence_count=COALESCE(evidence_count,0)+1 "
                                         "WHERE id=?", (original,))
                            conn.execute("INSERT INTO memory_write_events VALUES (?,?,?,?,?)",
                                         (*event, original))
                            return original, False
                # 摘要以会话进度为准，相同文字在不同会话也应独立。
                rows = () if event_key else conn.execute(
                    "SELECT id,user_msg,ai_msg,keywords,topics,f.digest FROM memories "
                    "LEFT JOIN memory_long_fingerprints f ON f.memory_id=memories.id "
                    "WHERE persona_id=? AND owner_id IS ? AND COALESCE(kind,'utterance')=? "
                    "AND COALESCE(visibility,'shared')=? ORDER BY id DESC LIMIT ?",
                    (persona_id, owner_id, kind, visibility, WRITE_DEDUP_WINDOW))
                for rid, old_user, old_ai, old_keys, old_topics, old_digest in rows:
                    if digest is not None or old_digest is not None:
                        # 展示片段相同并不能证明全文相同。无指纹的旧行不与长文合并。
                        reason = "duplicate" if digest == old_digest else None
                    else:
                        reason = _duplicate_reason(old_user, old_ai, user_msg, ai_msg)
                        # 同一句明确自述，助手换措辞不产生第二份事实。排除群术语和泛问句。
                        if (not reason and kind == "utterance" and old_user == user_msg
                                and len(user_msg) >= 6 and re.search(
                                    r"我(?:喜欢|讨厌|有|计划|打算|养|叫|是|在|[^？?]{1,30}了)", user_msg)
                                and not user_msg.endswith(("吗？", "吗?", "呢？", "呢?"))
                                and not (owner_id or "").startswith("qq:group:")):
                            reason = "duplicate"
                    if reason:
                        conn.execute(
                            "UPDATE memories SET evidence_count=COALESCE(evidence_count,0)+1, "
                            "significance=MAX(COALESCE(significance,0),?), keywords=?, topics=? WHERE id=?",
                            (significance, _merge_tags(old_keys, all_keywords, 15),
                             _merge_tags(old_topics, topics, 5), rid))
                        if on_decision:
                            on_decision(conn, reason)
                        return rid, False

                now = datetime.now()
                # 同一事务内复核；计数查询失败时回滚，不按零条继续写入。
                if daily_limit is not None and conn.execute(
                        "SELECT COUNT(*) FROM memories WHERE persona_id=? AND timestamp>=? AND kind=?",
                        (persona_id, now.date().isoformat(), kind)).fetchone()[0] >= daily_limit:
                    if on_decision:
                        on_decision(conn, "daily_cap")
                    return None, False
                if monthly_limit is not None and conn.execute(
                        "SELECT COUNT(*) FROM memories WHERE persona_id=? AND timestamp>=?",
                        (persona_id, now.date().replace(day=1).isoformat())).fetchone()[0] >= monthly_limit:
                    if on_decision:
                        on_decision(conn, "monthly_cap")
                    return None, False

                cur = conn.execute("""
                    INSERT INTO memories
                    (persona_id, user_msg, ai_msg, keywords, topics, category, emotion,
                     significance, timestamp, session_id, entity_tags, owner_id, visibility, kind)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (persona_id, user_msg, ai_msg, ",".join(all_keywords),
                      ",".join(topics[:5]) if topics else "", category, emotion, significance,
                      now.isoformat(), session_id, json.dumps(entities or {}, ensure_ascii=False),
                      owner_id, visibility, kind))
                memory_id = cur.lastrowid
                if event_key:
                    conn.execute("INSERT INTO memory_write_events VALUES (?,?,?,?,?)", (*event, memory_id))
                if digest is not None:
                    conn.execute("INSERT INTO memory_long_fingerprints(memory_id,digest) VALUES (?,?)",
                                 (memory_id, digest))
                if source_time:
                    conn.execute("INSERT INTO memory_origins VALUES (?, ?)", (memory_id, source_time))

                # 延续既有容量管理：超过 5 万条时保留重要性最高的 4 万条。
                if conn.execute("SELECT COUNT(*) FROM memories WHERE persona_id=?",
                                (persona_id,)).fetchone()[0] > 50000:
                    removed = conn.execute("""
                        DELETE FROM memories WHERE persona_id = ? AND id NOT IN (
                            SELECT id FROM memories WHERE persona_id = ?
                            ORDER BY significance DESC, timestamp DESC LIMIT 40000)
                    """, (persona_id, persona_id))
                    logger.warning("记忆容量裁剪 %d 行", removed.rowcount)
                if on_decision:
                    on_decision(conn, "accepted")
            return memory_id, True
        except Exception as exc:
            if on_decision and locked_database(exc):
                raise
            logger.warning("保存记忆失败: %s", type(exc).__name__)
            return None, False

    @staticmethod
    def _episode_original(conn, persona, owner, visibility, user, ai, digest):
        """升级按人设、联系人和可见性匹配历史原话，不能只查最近 200 行。"""
        from .fact_extractor import fingerprint
        if digest:
            row = conn.execute(
                "SELECT m.id FROM memory_long_fingerprints f JOIN memories m ON m.id=f.memory_id "
                "WHERE f.digest=? AND m.persona_id=? AND m.owner_id=? "
                "AND COALESCE(m.visibility,'shared')=? AND m.kind IN ('utterance','promoted') "
                "ORDER BY m.id DESC LIMIT 1", (digest, persona, owner, visibility)).fetchone()
            return row[0] if row else None
        wanted = (fingerprint(user), fingerprint(ai))
        rows = conn.execute(
            "SELECT m.id,m.user_msg,m.ai_msg FROM memories m "
            "WHERE m.persona_id=? AND m.owner_id=? AND COALESCE(m.visibility,'shared')=? "
            "AND COALESCE(m.kind,'utterance') IN ('utterance','promoted') "
            "AND NOT EXISTS (SELECT 1 FROM memory_long_fingerprints f WHERE f.memory_id=m.id) "
            "ORDER BY m.id DESC", (persona, owner, visibility))
        for rid, old_user, old_ai in rows:
            if wanted == (fingerprint(old_user), fingerprint(old_ai)):
                return rid
        return None

    def set_memory_entities(self, memory_id, entities, *, persona_id, owner_id):
        """只向同人设、同归属的原话回填非空实体，保留已有值。"""
        if not memory_id or not entities or not owner_id:
            return False
        with self._memory_transaction() as conn:
            row = conn.execute(
                "SELECT entity_tags,keywords FROM memories WHERE id=? AND persona_id=? "
                "AND owner_id=? AND kind='utterance'", (memory_id, persona_id, owner_id)).fetchone()
            if not row:
                return False
            try:
                tags = json.loads(row[0] or "{}")
            except (ValueError, RecursionError):
                return False
            if not isinstance(tags, dict):
                return False
            changed = False
            for key, group in entities.items():
                if not isinstance(group, list):
                    continue
                values = [v.strip() for v in group if isinstance(v, str) and v.strip()]
                if values:
                    existing = tags.get(key, [])
                    if not isinstance(existing, list):
                        existing = []
                    old = [v for v in existing if isinstance(v, str)]
                    limit = 8 if key == "关键词" else 5
                    tags[key] = list(dict.fromkeys(values + old))[:limit]
                    changed = True
            if not changed:
                return False
            # 两个后台任务顺序不定。实体始终优先于分词，避免已有 15 个关键词时回填失效。
            from .keyword_extractor import ENTITY_TYPES
            priority = [v for key in (*ENTITY_TYPES, "关键词") if isinstance(tags.get(key), list)
                        for v in tags[key] if isinstance(v, str)]
            keywords = _merge_tags(",".join(priority), (row[1] or "").split(","), 15).rstrip(",")
            conn.execute("UPDATE memories SET entity_tags=?,keywords=? WHERE id=?",
                         (json.dumps(tags, ensure_ascii=False), keywords, memory_id))
            return True

    def recent_memory_topics(self, persona_id, owner_id):
        """短查询只补同一归属最近的两个话题，旧桌面数据可归入主人。"""
        from .memory_feedback import matches
        owner = owner_id or f"owner:{persona_id}"
        rules = self.memory_rules(persona_id, owner)
        topics = []
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT id,topics,user_msg,ai_msg FROM memories WHERE persona_id=? "
                "AND COALESCE(owner_id,?)=? AND topics<>'' AND proactive_use='yes' "
                "AND sensitivity=0 AND kind='utterance' ORDER BY timestamp DESC,id DESC LIMIT 12",
                (persona_id, f"owner:{persona_id}", owner))
            for rid, labels, user, reply in rows:
                if any(rid in r["memory_ids"] or matches(user, r) or matches(reply, r) for r in rules):
                    continue
                for word in labels.split(","):
                    if word and word not in topics and word not in ("日常", "人名", "地名", "事物", "事件"):
                        topics.append(word)
                        if len(topics) == 2:
                            return topics
        return topics

    def _owner_filter_sql(self, persona_id: str, owner_id: str):
        """记忆归属的 SQL 片段 → (子句, 参数)

        `owner_id=None` 保留旧接口的全库查询。聊天时显式传归属，
        仅主人可读尚未标注归属的旧记录。

        给值时**必须在 SQL 层过滤**，不能拿回来在 Python 里筛：FTS5 的
        `LIMIT 50` 名额一旦被别人的记忆占满，Python 层再删就剩不下几条，
        表现为"她突然什么都想不起来了"，且极难 debug。
        """
        if owner_id is None:
            return "", []  # 保留桌面旧调用的未限定查询契约
        if not isinstance(owner_id, str) or not owner_id.strip():
            return " AND 1=0", []
        legacy = " OR owner_id IS NULL" if owner_id == f"owner:{persona_id}" else ""
        return (
            f" AND (owner_id = ?{legacy} OR (visibility = 'shared'"
            " AND owner_id = 'world:' || ?))",
            [owner_id, persona_id],
        )

    def search_memories(self, persona_id: str, query_keywords: list,


                        limit: int = 5, query_entities: dict = None,
                        owner_id: str = None) -> list:


        """根据关键词搜索相关记忆（FTS5 加速）





        检索策略：


        1. FTS5 全文搜索 keywords + user_msg + ai_msg（毫秒级）


        2. 按分类精确匹配补充（如果查询含实体）


        3. 两路结果合并去重，按 匹配度×重要性 排序





        Args:


            persona_id: 人设名称


            query_keywords: 当前用户消息的关键词列表


            limit: 最多返回几条


            query_entities: 当前用户消息的实体分类 {"人名": [...], "地名": [...], ...}





        Returns:


            [{"user_msg": str, "ai_msg": str, "emotion": str,


              "keywords": str, "topics": str, "category": str,


              "significance": float, "timestamp": str}]


        """


        if not query_keywords:


            return []





        try:


            with self._get_connection() as conn:


                cursor = conn.cursor()


                from .keyword_extractor import match_score, _SUBSTR_STOP



                owner_clause, owner_params = self._owner_filter_sql(persona_id, owner_id)


                seen_ids = set()


                scored = []





                # ── 路径1: FTS5 全文搜索（毫秒级）──


                # trigram 分词器的最小匹配单位是 3 个字符 —— 少于 3 字的词
                # （最典型的就是中文双字词「游戏」「代码」「好难」）放进 MATCH 里
                # **恒返回 0 条**，不报错、只是白跑。2026-10-24 实测：记忆关键词里
                # 2 字纯中文占 23%。这类词统一交给路径3 的 LIKE 兜底。
                #
                # 注意它必须定义在 try 之外：路径1 抛异常时路径3 仍要读它，
                # 放在 try 里会变成 NameError（被外层 except 吞掉 → 静默不兜底）。
                short_terms = []


                try:


                    # 构建 FTS5 查询：每个关键词用 OR 连接


                    # unicode61 分词器会把中文拆成单字，所以用前缀匹配


                    fts_terms = []


                    for kw in query_keywords[:8]:


                        # 去掉 FTS5 特殊字符


                        safe_kw = kw.replace('"', '').replace("'", "").strip()


                        # trigram 下只有 ≥3 字才可能命中；1~2 字词交给 LIKE 兜底，
                        # 绝不能塞进 fts_query —— 塞进去不只是无效，还会让
                        # 「有 3 字词命中」的混合查询把短词那一路整体吃掉。
                        #
                        # 1 字词也必须收（2026-10-24 补）：库里 2514 个关键词片段
                        # 里有 7 个是单字（"吃"/"累"），而单字恰恰是最典型、最该
                        # 搜得到的那类 —— 先前只收 ==2，这 7 个两边都不进，静默丢失。
                        if len(safe_kw) >= 3:


                            # 用双引号包裹做短语匹配，支持中文多字词


                            fts_terms.append(f'"{safe_kw}"')


                        elif safe_kw:


                            short_terms.append(safe_kw)


                    if fts_terms:


                        # trigram 分词器直接支持中文匹配，无需短语引号


                        fts_query = " OR ".join(kw.replace('"', '').strip() for kw in fts_terms)


                        cursor.execute("""


                            SELECT rowid, rank FROM memories_fts


                            WHERE memories_fts MATCH ?


                            ORDER BY rank


                            LIMIT 50


                        """, (fts_query,))


                        fts_rows = cursor.fetchall()





                        if fts_rows:


                            fts_ids = [r[0] for r in fts_rows]


                            fts_ranks = {r[0]: r[1] for r in fts_rows}


                            placeholders = ",".join("?" * len(fts_ids))


                            cursor.execute(f"""


                                SELECT id, user_msg, ai_msg, emotion, keywords,


                                       topics, category, significance, timestamp,


                                       proactive_use, sensitivity, evidence_count, entity_tags,
                                       COALESCE(used_count, 0) AS used_count,
                                       COALESCE(kind, 'utterance') AS kind, owner_id


                                FROM memories


                                WHERE id IN ({placeholders})


                                AND persona_id = ?
                                {owner_clause}


                            """, fts_ids + [persona_id] + owner_params)





                            for row in cursor.fetchall():


                                mem_id = row[0]


                                seen_ids.add(mem_id)


                                # FTS5 rank 是负数，越小越相关；转为 0~1 分数


                                fts_score = min(1.0, abs(fts_ranks.get(mem_id, -1)) / 10)


                                cat_score = match_score(


                                    query_keywords, row[4],


                                    query_entities=query_entities,


                                    memory_category=row[6],


                                )


                                final_score = max(fts_score, cat_score)


                                if final_score > 0:


                                    scored.append({


                                        "_id": mem_id,


                                        "user_msg": row[1],


                                        "ai_msg": row[2],


                                        "emotion": row[3],


                                        "keywords": row[4],


                                        "topics": row[5],


                                        "category": row[6],


                                        "significance": row[7],


                                        "timestamp": row[8],


                                        "proactive_use": row[9] if len(row) > 9 else "yes",


                                        "sensitivity": row[10] if len(row) > 10 else 0,


                                        "evidence_count": row[11] if len(row) > 11 else 1,


                                        "entity_tags": row[12] if len(row) > 12 else "{}",


                                        "used_count": row[13] if len(row) > 13 else 0,
                                        "kind": row[14] if len(row) > 14 else "utterance",
                                        "owner_id": row[15] if len(row) > 15 else None,


                                        "_score": final_score,


                                    })


                except Exception:


                    pass  # FTS5 不可用时静默回退





                # ── 路径2: 分类精确匹配补充（如果查询含实体）──


                if query_entities:


                    cats = list(query_entities.keys())


                    if cats:


                        placeholders = ",".join("?" * len(cats))


                        cursor.execute(f"""


                            SELECT id, user_msg, ai_msg, emotion, keywords,


                                   topics, category, significance, timestamp,


                                   proactive_use, sensitivity, evidence_count, entity_tags,
                                   COALESCE(used_count, 0) AS used_count,
                                   COALESCE(kind, 'utterance') AS kind, owner_id


                            FROM memories


                            WHERE persona_id = ?


                            AND category IN ({placeholders})
                            {owner_clause}


                            ORDER BY timestamp DESC


                            LIMIT 30


                        """, [persona_id] + cats + owner_params)





                        for row in cursor.fetchall():


                            if row[0] in seen_ids:


                                continue


                            seen_ids.add(row[0])


                            score = match_score(


                                query_keywords, row[4],


                                query_entities=query_entities,


                                memory_category=row[6],


                            )


                            if score > 0:


                                scored.append({


                                    "_id": row[0],


                                    "user_msg": row[1],


                                    "ai_msg": row[2],


                                    "emotion": row[3],


                                    "keywords": row[4],


                                    "topics": row[5],


                                    "category": row[6],


                                    "significance": row[7],


                                    "timestamp": row[8],


                                    "proactive_use": row[9] if len(row) > 9 else "yes",


                                    "sensitivity": row[10] if len(row) > 10 else 0,


                                    "evidence_count": row[11] if len(row) > 11 else 1,


                                    "entity_tags": row[12] if len(row) > 12 else "{}",


                                    "used_count": row[13] if len(row) > 13 else 0,
                                    "kind": row[14] if len(row) > 14 else "utterance",
                                    "owner_id": row[15] if len(row) > 15 else None,


                                    "_score": score,


                                })





                # ── 路径3: 关键词 LIKE 兜底 ──
                #
                # 2026-10-24 修：原来只在 `not scored` 时才跑（即"整轮全空"才兜），
                # 但 trigram 对 2 字词恒不命中 —— 一旦这一轮里有 ≥3 字的词命中，
                # scored 就非空，2 字词那一路被整体跳过，对应记忆直接消失。
                # 实测：库里有 "打游戏"(命中) + "代码"(2字, FTS 不中) 两条记忆，
                # 查 ["打游戏","代码"] 只返回前者，后者丢失。
                # 现在改成：只有当轮 FTS **确实跑了**并且**已经覆盖了本次查询的全部
                # 关键词**时才跳过兜底；否则一律补一轮 LIKE。
                # 2026-10-27：窗口从 [:5] 放开到全部 —— 原来和 FTS 循环的 [:8]
                # 是两个不一样的窗口，排在第 6~8 位的短词进了 short_terms（会
                # 触发兜底）却进不了 like_words（兜底又不查它），两头落空。
                # 实测（模糊题门禁）：查 ["上次说","想开二","我最近","上次",
                # "周目","游戏"]，"游戏" 排第 6 —— FTS 没它、LIKE 也没它，
                # 命中与否取决于关键词顺序（抽序随机时隐时现，确定性修复后
                # 恒丢）。关键词最多 15 个，OR 参数开销可忽略。
                like_words = [w for w in query_keywords if w and w.strip()]

                # 2026-12-10：原来只在「FTS 全空」或「有短词」时才补 LIKE。
                # 但 3 字查询词走 FTS 命中时，命中的可能是**提问本身**
                # （库里有「我说过我脚怎么了来着？」这条记忆），答案那条
                # （"脚底磨了个泡"）反而因为 scored 非空被判"不用兜底"，
                # 于是永远捞不到 —— 8 道离线召回题里唯一剩下的 MISS。
                # LIKE 很便宜（LIMIT 30），一律补。
                needs_like_fallback = bool(like_words)

                if needs_like_fallback:


                    # 2026-12-10 修：原来只 `keywords LIKE ?` —— 而 keywords
                    # 字段存的是 extract_keywords 的产出（"偏好,说话,累"这种），
                    # **原话里的事实词根本不在里面**。实测：库里有 3 条
                    # user_msg 含「面包」、FTS 因 trigram 3 字下限不收 2 字词，
                    # LIKE 又只扫 keywords → 三路全空，返回 0 条。
                    # 8 道离线召回题里「脚」「手机」就是这么漏的。
                    # 现在 1~2 字的词额外扫 user_msg / ai_msg 原文。
                    like_parts = []
                    like_params = []
                    for kw in like_words:
                        like_parts.append("keywords LIKE ?")
                        like_params.append(f"%{kw}%")
                        if len(kw) < 3:
                            like_parts.append("user_msg LIKE ?")
                            like_params.append(f"%{kw}%")
                            like_parts.append("ai_msg LIKE ?")
                            like_params.append(f"%{kw}%")
                    # 2026-12-10 再补一路：n-gram 抽取会把单字实词包进三字窗口
                    # （"我说过我脚怎么了" → "我脚怎"），记忆侧存的却是另一组
                    # 片段（"脚底磨"），两边永远碰不上 —— 8 道离线召回题里
                    # 「脚」就是这么漏的（SQL 侧明明有 "脚底磨了个泡"）。
                    # 补非停用单字的 LIKE，最多 8 个，避免占位符膨胀。
                    _seen_ch = set()
                    _single_chars = []
                    for kw in like_words:
                        for ch in kw:
                            if ("\u4e00" <= ch <= "\u9fff"
                                    and ch not in _SUBSTR_STOP
                                    and ch not in _seen_ch):
                                _seen_ch.add(ch)
                                _single_chars.append(ch)
                    for ch in _single_chars[:8]:
                        like_parts.append("keywords LIKE ?")
                        like_params.append(f"%{ch}%")
                    like_conditions = " OR ".join(like_parts)


                    cursor.execute(f"""


                        SELECT id, user_msg, ai_msg, emotion, keywords,


                               topics, category, significance, timestamp,


                               proactive_use, sensitivity, evidence_count, entity_tags,
                               COALESCE(used_count, 0) AS used_count,
                               COALESCE(kind, 'utterance') AS kind, owner_id


                        FROM memories


                        WHERE persona_id = ? AND ({like_conditions})
                        {owner_clause}


                        ORDER BY timestamp DESC


                        LIMIT 30


                    """, [persona_id] + like_params + owner_params)





                    for row in cursor.fetchall():


                        if row[0] in seen_ids:


                            continue


                        seen_ids.add(row[0])


                        score = match_score(


                            query_keywords, row[4],


                            query_entities=query_entities,


                            memory_category=row[6],


                        )


                        # 2026-12-10：LIKE 兜底捞出来的行，SQL 已证明字面命中，
                        # 不该再由 n-gram 关键词集合二次判死刑（"我脚怎" vs "脚底磨"
                        # 永远对不上）。0.01 只做排序垫底，保证别被扔。
                        if score <= 0:
                            score = 0.01
                        if score > 0:


                            scored.append({


                                "_id": row[0],


                                "user_msg": row[1],


                                "ai_msg": row[2],


                                "emotion": row[3],


                                "keywords": row[4],


                                "topics": row[5],


                                "category": row[6],


                                "significance": row[7],


                                "timestamp": row[8],


                                "proactive_use": row[9] if len(row) > 9 else "yes",


                                "sensitivity": row[10] if len(row) > 10 else 0,


                                "evidence_count": row[11] if len(row) > 11 else 1,


                                "entity_tags": row[12] if len(row) > 12 else "{}",


                                "used_count": row[13] if len(row) > 13 else 0,
                                "kind": row[14] if len(row) > 14 else "utterance",
                                "owner_id": row[15] if len(row) > 15 else None,


                                "_score": score,


                            })





                # 按匹配度 × 重要性排序


                # 排序 = 语义匹配 × 原文优先 × 重要性「微调」。
                #
                # 2026-12-10 实测（284 条库）：原来的 `_score × significance`
                # 里 significance 是**时间衰减**分数，量级能差 20 倍以上——
                # 真答案「脚底磨了个泡」sig=0.032、干扰项「部署脚本」sig=0.75，
                # 两边 _score 都是 1.0，于是老记忆无论多贴切都被压到看不见，
                # 她连问五道记忆题全答「没记到」。检索要的是「说得对」，
                # 不是「说得新」；所以把 significance 压成 0.7~1.0 的微调项，
                # 只用来在同分时让重要的事往前站一点。
                scored.sort(key=lambda x: x["_score"] * _source_weight(x)
                            * (0.7 + 0.3 * x["significance"]), reverse=True)


                result = scored[:limit]





                # 更新被回忆的记忆的 last_recalled 和 recall_count
                #
                # 2026-10-27 起这是**纯遥测**：recall_count 不再参与检索加分、
                # 抗遗忘与合并候选（那些信号全部换成 used_count —— 回复里
                # 真用上才 +1，见 memory_usage.py）。保留写入是为了
                # "她想起过几次"这个观测面（知识图谱面板的数据源之一）。


                recalled_ids = [item.get("_id") for item in result if item.get("_id")]


                if recalled_ids:


                    placeholders = ",".join("?" * len(recalled_ids))


                    now = datetime.now().isoformat()


                    cursor.execute(f"""


                        UPDATE memories


                        SET last_recalled = ?, recall_count = COALESCE(recall_count, 0) + 1


                        WHERE id IN ({placeholders})


                    """, [now] + recalled_ids)


                    conn.commit()





                for item in result:


                    del item["_score"]


                    # id 保留(批次 2: 语义路 RRF 融合按 id 并池; 对既有消费者无害)。


                    item["id"] = item.pop("_id", None)





                return result


        except Exception as e:


            logger.warning(f"搜索记忆失败: {e}")


            return []






    # ── 回访闭环（2026-10-27）：检索记一笔，回复落了再对账 ──────
    #
    # note_injection 在 prompt 装配时记下"这轮她眼前摆了哪些记忆"；
    # confirm_reply_usage 在回复落库后跑：机械判定哪几条真被用上了，
    # 用的 used_count +1（检索器加分、抗遗忘、合并候选都认这个数）。
    # 两步之间隔着一整轮生成 —— 账挂在 storage 实例上（同一 turn 内
    # 装配与回复是同一个调用栈），异常路径没对上账就自然过期，下次
    # 注入覆盖，绝不产生假 +1。

    def memory_rules(self, persona, owner=None):
        from .memory_feedback import rules_for
        return rules_for(self, persona, owner)

    def note_injection(self, rows: list, turn_id=None) -> None:

        """记录本轮注入给模型的记忆行（prompt 装配侧调用）。"""

        try:

            # ContextVar 的副本共享值，不能原地修改另一个异步任务的映射。
            pending = dict(self._injected_rows.get())
            key = turn_id or "default"
            pending.pop(key, None)
            if rows:
                pending[key] = tuple(rows)
            while len(pending) > 4:
                pending.pop(next(iter(pending)))
                logger.warning("待对账轮次超过 4，已移除最早一轮")
            self._injected_rows.set(pending)

        except Exception:

            pass  # 记账失败不影响检索本身

    def confirm_reply_usage(self, reply_text: str, turn_id=None, *, reply_id=None, persona=None) -> list:

        """对账：回复里真用上的记忆 used_count +1。返回命中的 id。

        判定是机械的（memory_usage.is_used）：命中的是写库时抽好的
        keywords/topics/entities，不新造关键词表、不再跑一次 LLM。
        任何异常都吞掉 —— 对账失败只是少强化一次，不能拖垮回复。
        """

        try:

            pending = dict(self._injected_rows.get())
            rows = pending.pop(turn_id or "default", ())
            self._injected_rows.set(pending)

            if not rows or not (reply_text or "").strip():

                return []

            if reply_id is not None:
                from .usage_ledger import confirm
                with self._memory_transaction() as conn:
                    return confirm(conn, reply_id, persona, turn_id, reply_text,
                                   {r.get("id") for r in rows})

            from .memory_usage import is_used, row_tokens

            hit_ids = []

            with self._get_connection() as conn:

                cursor = conn.cursor()

                for row in rows:

                    rid = row.get("id")

                    if rid is None:

                        continue

                    if not is_used(reply_text, row_tokens(row)):

                        continue

                    cursor.execute("""

                        UPDATE memories

                        SET used_count = COALESCE(used_count, 0) + 1

                        WHERE id = ?

                    """, (rid,))

                    if cursor.rowcount:
                        hit_ids.append(rid)

                if hit_ids:

                    conn.commit()

            return hit_ids

        except Exception as e:

            logger.debug(f"回访对账失败（不影响回复）: {e}")

            return []

    def update_memory_policy(self, memory_id: int, proactive_use: str = None,


                             sensitivity: int = None):


        """更新记忆的使用策略





        Args:


            memory_id: 记忆ID


            proactive_use: 'yes' / 'only_when_relevant' / 'no'


            sensitivity: 0=公开 / 1=私密 / 2=敏感


        """


        try:


            with self._get_connection() as conn:


                cursor = conn.cursor()


                updates = []


                params = []


                if proactive_use is not None:


                    updates.append("proactive_use = ?")


                    params.append(proactive_use)


                if sensitivity is not None:


                    updates.append("sensitivity = ?")


                    params.append(sensitivity)


                if not updates:


                    return


                params.append(memory_id)


                cursor.execute(


                    f"UPDATE memories SET {', '.join(updates)} WHERE id = ?",


                    params


                )


                conn.commit()


        except Exception as e:


            logger.warning(f"更新记忆策略失败: {e}")





    def increment_recall(self, memory_id: int):


        """记录记忆被回忆"""


        try:


            with self._get_connection() as conn:


                cursor = conn.cursor()


                cursor.execute("""


                    UPDATE memories


                    SET last_recalled = ?, recall_count = COALESCE(recall_count, 0) + 1


                    WHERE id = ?


                """, (datetime.now().isoformat(), memory_id))


                conn.commit()


        except Exception:


            pass





    def decay_memories(self, persona_id: str):


        """记忆衰减 — 艾宾浩斯曲线





        规则：


        - 距上次回忆 1天+ → significance × 0.9


        - 距上次回忆 3天+ → significance × 0.8


        - 距上次回忆 7天+ → significance × 0.7


        - 距上次回忆 30天+ → significance × 0.5


        - 被回忆过的记忆衰减更慢（recall_count 每次 +10% 保留率）


        - 高重要性（>0.7）衰减速度减半


        2026-10-27 回访闭环：抗遗忘的信号从 recall_count（被检索到）
        换成 used_count（回复里真用上）—— 检索到不算记住，用上才算。


        """


        try:


            with self._get_connection() as conn:


                cursor = conn.cursor()


                now = datetime.now()





                # 获取所有记忆


                cursor.execute("""


                    SELECT id, significance, last_recalled,
                           COALESCE(used_count, 0), timestamp


                    FROM memories WHERE persona_id = ?


                """, (persona_id,))





                updates = []


                for row in cursor.fetchall():


                    mem_id, sig, last_recalled, used_count, ts = row


                    used_count = used_count or 0





                    # 确定基准时间（上次回忆时间，或创建时间）


                    ref_time_str = last_recalled or ts


                    try:


                        ref_time = datetime.fromisoformat(ref_time_str)


                    except Exception:


                        continue





                    days_ago = (now - ref_time).days


                    if days_ago < 1:


                        continue  # 1天内不衰减





                    # 基础衰减率


                    if days_ago >= 30:


                        decay_rate = 0.5


                    elif days_ago >= 7:


                        decay_rate = 0.7


                    elif days_ago >= 3:


                        decay_rate = 0.8


                    else:


                        decay_rate = 0.9





                    # 高重要性记忆衰减更慢


                    if sig > 0.7:


                        decay_rate = 1.0 - (1.0 - decay_rate) * 0.5





                    # 真用上的记忆衰减更慢（used_count 每次 +5% 保留率，封顶 30%）


                    recall_bonus = min(0.3, used_count * 0.05)


                    decay_rate = min(1.0, decay_rate + recall_bonus)





                    new_sig = round(sig * decay_rate, 3)


                    if new_sig < sig - 0.01:  # 只在有显著变化时更新


                        updates.append((new_sig, mem_id))





                if updates:


                    cursor.executemany(


                        "UPDATE memories SET significance = ? WHERE id = ?",


                        updates


                    )


                    conn.commit()


                    logger.info(f"记忆衰减完成: {len(updates)} 条记忆已更新")





        except Exception as e:


            logger.warning(f"记忆衰减失败: {e}")



    def fetch_memory_ids(self, persona_id: str, owner_id: str = None) -> list:

        """全部记忆 id(语义索引增量回填用)

        `owner_id` 给值时只返回"对这次对话可见"的 id —— 语义路的 `allowed`
        集合就是它；不传等于允许全部（今天的逻辑）。
        """

        try:

            with self._get_connection() as conn:

                cursor = conn.cursor()

                clause, params = self._owner_filter_sql(persona_id, owner_id)

                cursor.execute(
                    "SELECT id FROM memories WHERE persona_id = ?"
                    + clause + " ORDER BY id",
                    (persona_id,) + tuple(params))

                return [r[0] for r in cursor.fetchall()]

        except Exception as e:

            logger.warning(f"读取记忆 id 失败: {e}")

            return []



    def fetch_memory_rows(self, persona_id: str, ids: list,
                          owner_id: str = None) -> list:

        """按 id 批量取行(语义检索路用), 字段与 search_memories 输出一致 + id"""

        if not ids:

            return []

        try:

            with self._get_connection() as conn:

                cursor = conn.cursor()

                placeholders = ",".join("?" * len(ids))

                clause, params = self._owner_filter_sql(persona_id, owner_id)

                cursor.execute(f"""

                    SELECT id, user_msg, ai_msg, emotion, keywords,

                           topics, category, significance, timestamp,

                           proactive_use, sensitivity, evidence_count, entity_tags,
                           kind, owner_id

                    FROM memories

                    WHERE persona_id = ? AND id IN ({placeholders})
                    {clause}

                """, [persona_id] + list(ids) + params)

                rows = []

                for row in cursor.fetchall():

                    rows.append({

                        "id": row[0], "user_msg": row[1], "ai_msg": row[2],

                        "emotion": row[3], "keywords": row[4], "topics": row[5],

                        "category": row[6], "significance": row[7],

                        "timestamp": row[8],

                        "proactive_use": row[9] if len(row) > 9 else "yes",

                        "sensitivity": row[10] if len(row) > 10 else 0,

                        "evidence_count": row[11] if len(row) > 11 else 1,

                        "entity_tags": row[12] if len(row) > 12 else "{}",
                        "kind": row[13] if len(row) > 13 else "utterance",
                        "owner_id": row[14] if len(row) > 14 else None,

                    })

                return rows

        except Exception as e:

            logger.warning(f"按 id 取记忆失败: {e}")

            return []

    def purge_meta_questions(self, persona_id: str = None) -> int:
        """删掉被误存成「事实」的提问行，返回删掉的条数。

        2026-12-10：`_is_meta_question` 只拦**新写入**，历史库里那些
        「我说过我脚怎么了来着？」「我手机呢？」仍在，而且因为关键词命中
        在检索里排得很前（实测查「脚」前四条有两条是这种）。这里把历史
        脏数据一次清干净。

        只删 `user_msg` 命中的行；messages 表里的原始对话不动 —— 记忆索引
        不该引用提问，但对话本身是历史。
        """
        from .memory_service import _is_meta_question
        try:
            with self._get_connection() as conn:
                sql = "SELECT id, user_msg FROM memories"
                params: list = []
                if persona_id:
                    sql += " WHERE persona_id = ?"
                    params.append(persona_id)
                rows = conn.execute(sql, params).fetchall()
                doomed = [r[0] for r in rows if _is_meta_question(r[1] or "")]
                if not doomed:
                    return 0
                marks = ",".join("?" * len(doomed))
                conn.execute(f"DELETE FROM memories WHERE id IN ({marks})",
                             doomed)
                conn.commit()
                logger.info("清理提问类记忆 %d 条（persona=%s）",
                            len(doomed), persona_id or "全部")
                return len(doomed)
        except Exception as exc:  # noqa: BLE001
            logger.warning("清理提问类记忆失败: %s", exc)
            return 0

    def soft_retire_memories(self, persona_id: str, ids: list,
                             factor: float = 0.3) -> int:
        """软退役（批次 4 矛盾仲裁）: 降低旧记忆 significance 而不删除(ADD-only 精神)"""
        if not ids:
            return 0
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                placeholders = ",".join("?" * len(ids))
                cursor.execute(f"""
                    UPDATE memories
                    SET significance = significance * ?
                    WHERE persona_id = ? AND id IN ({placeholders})
                """, [factor, persona_id] + list(ids))
                conn.commit()
                return cursor.rowcount
        except Exception as e:
            logger.warning(f"软退役失败: {e}")
            return 0





