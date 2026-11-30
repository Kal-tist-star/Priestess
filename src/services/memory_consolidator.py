"""记忆巩固引擎 — 睡眠式记忆整合



在空闲时运行（启动后、长时间不活跃后、每50轮交换后）：



1. 找到30天内关键词重叠>50%的记忆

2. 同实体/同情感 → 合并，增加 evidence_count

3. 矛盾记忆 → 标记待LLM解决

4. 衰减低召回旧记忆（已有的Ebbinghaus曲线）

5. 清理60天以上且 significance<0.2 的记忆

"""



from datetime import datetime, timedelta

from ..utils.logger import get_logger



logger = get_logger(__name__)





class MemoryConsolidator:

    """记忆巩固引擎



    模拟睡眠中的记忆整合过程——相似记忆合并、无关记忆清理。

    """



    def __init__(self):

        pass



    def consolidate(self, persona: str, storage) -> dict:

        """执行完整记忆巩固流程



        Returns:

            {"merged": int, "decayed": int, "pruned": int}

        """

        report = {"merged": 0, "decayed": 0, "pruned": 0}



        try:

            # 1. 合并相似记忆

            merged = self._merge_similar(persona, storage)

            report["merged"] = merged

        except Exception as e:

            logger.debug(f"记忆合并失败: {e}")



        try:

            # 2. 衰减旧记忆（已有实现）

            storage.decay_memories(persona)

            report["decayed"] = 1  # decay_memories不返回计数

        except Exception as e:

            logger.debug(f"记忆衰减失败: {e}")



        try:

            # 3. 清理低价值记忆

            pruned = self._prune_low_value(persona, storage)

            report["pruned"] = pruned

        except Exception as e:

            logger.debug(f"记忆清理失败: {e}")



        return report



    def _merge_similar(self, persona: str, storage) -> int:

        """合并相似记忆



        规则：

        - 关键词重叠率 > 50%

        - 创建时间在7天内

        - 同情感类别

        → 合并为一条，evidence_count += 1，significance取均值



        Returns:

            合并的记忆对数

        """

        try:

            with storage._get_connection() as conn:

                cursor = conn.cursor()



                # 群聊用语由学习器按群和词去重。同一个词在别的群可能有另一种意思。
                from .slang_learner import SLANG_CATEGORY

                # 获取最近30天内的记忆（最多1000条避免内存爆炸）

                cutoff = (datetime.now() - timedelta(days=30)).isoformat()

                cursor.execute("""

                    SELECT id, keywords, emotion, significance, evidence_count,

                           proactive_use, sensitivity

                    FROM memories

                    WHERE persona_id = ? AND timestamp > ? AND category IS NOT ?

                    ORDER BY timestamp DESC

                    LIMIT 1000

                """, (persona, cutoff, SLANG_CATEGORY))



                memories = []

                for row in cursor.fetchall():

                    keywords = set((row[1] or "").split(","))

                    memories.append({

                        "id": row[0],

                        "keywords": keywords,

                        "emotion": row[2] or "",

                        "significance": row[3] or 0.5,

                        "evidence_count": row[4] or 1,

                    })



                merged_count = 0

                merged_ids = set()



                for i in range(len(memories)):

                    if memories[i]["id"] in merged_ids:

                        continue

                    for j in range(i + 1, len(memories)):

                        if memories[j]["id"] in merged_ids:

                            continue



                        a, b = memories[i], memories[j]



                        # 关键词重叠率

                        if not a["keywords"] or not b["keywords"]:

                            continue

                        overlap = len(a["keywords"] & b["keywords"])

                        union = len(a["keywords"] | b["keywords"])

                        overlap_ratio = overlap / max(union, 1)



                        # 同情感

                        same_emotion = a["emotion"] == b["emotion"] if a["emotion"] else False



                        if overlap_ratio > 0.5 and (overlap_ratio > 0.7 or same_emotion):

                            # 合并：保留更重要的那条，提升evidence_count

                            if a["significance"] >= b["significance"]:

                                keeper, merged = a, b

                            else:

                                keeper, merged = b, a



                            new_evidence = min(keeper["evidence_count"] + 1, 20)

                            new_significance = (keeper["significance"] + merged["significance"]) / 2



                            cursor.execute("""

                                UPDATE memories

                                SET evidence_count = ?, significance = ?

                                WHERE id = ?

                            """, (new_evidence, new_significance, keeper["id"]))



                            merged_ids.add(merged["id"])

                            merged_count += 1



                # 删除被合并的记忆

                if merged_ids:

                    placeholders = ",".join("?" * len(merged_ids))

                    cursor.execute(f"""

                        DELETE FROM memories WHERE id IN ({placeholders})

                    """, list(merged_ids))

                    # 同步删除FTS索引

                    try:

                        for mid in merged_ids:

                            cursor.execute(

                                "INSERT INTO memories_fts(memories_fts, rowid, keywords, user_msg, ai_msg, topics) VALUES ('delete', ?, '', '', '', '')",

                                (mid,)

                            )

                    except Exception:

                        pass



                conn.commit()

                return merged_count



        except Exception as e:

            logger.warning(f"合并相似记忆失败: {e}")

            return 0



    async def upgrade_semantic_evidence(self, persona: str, storage,
                                        api_client, persona_manager,
                                        max_pairs: int = 3, cos_threshold: float = 0.85) -> int:
        """语义证据累积（批次 8B）—— 规则式合并的语义补漏, ADD-only 友好。

        池: 最近 30 天记忆(含 user_msg, cap 200);
        漏网对: BGE-M3 余弦 ≥ cos_threshold 且关键词重叠 < 0.5
        (规则式 _merge_similar 只看关键词重叠, 语义重复但措辞不同的对会漏);
        LLM 判「同一件事的重复/补充表达」→ 高 sig 条 evidence_count += 1,
        低 sig 条 sig × 0.3 软退役(批次 4 仲裁同款, 不删行不改文本)。
        任何失败静默返回 0。embedding/LLM 失败均不弄脏库。
        """
        try:
            from .semantic_memory import SemanticEmbedder
            import copy as _copy
            import json as _json
            import math as _math

            embedder = SemanticEmbedder.instance()
            if not embedder.available():
                return 0

            with storage._get_connection() as conn:
                cursor = conn.cursor()
                cutoff = (datetime.now() - timedelta(days=30)).isoformat()
                from .slang_learner import SLANG_CATEGORY

                cursor.execute("""
                    SELECT id, user_msg, keywords, significance, evidence_count
                    FROM memories
                    WHERE persona_id = ? AND timestamp > ? AND category IS NOT ?
                    ORDER BY timestamp DESC
                    LIMIT 200
                """, (persona, cutoff, SLANG_CATEGORY))
                rows = cursor.fetchall()
            if len(rows) < 2:
                return 0

            texts = [(r[1] or "")[:120] for r in rows]
            vecs = embedder.encode(texts)
            if vecs is None or len(vecs) != len(rows):
                return 0

            # 漏网对: 语义高相似 且 关键词重叠低(规则式没吃到的)
            pairs = []
            for i in range(len(rows)):
                for j in range(i + 1, len(rows)):
                    va, vb = vecs[i], vecs[j]
                    denom = (_math.sqrt(sum(x * x for x in va))
                             * _math.sqrt(sum(x * x for x in vb)))
                    if not denom:
                        continue
                    cos = sum(x * y for x, y in zip(va, vb)) / denom
                    if cos < cos_threshold:
                        continue
                    ka = set((rows[i][2] or "").split(","))
                    kb = set((rows[j][2] or "").split(","))
                    union = len(ka | kb) or 1
                    if len(ka & kb) / union >= 0.5:
                        continue  # 规则式已覆盖, 不重复处理
                    pairs.append((rows[i], rows[j]))
                    if len(pairs) >= max_pairs:
                        break
                if len(pairs) >= max_pairs:
                    break
            if not pairs:
                return 0

            analyst = _copy.copy(persona_manager.get_persona(persona))
            analyst.system_prompt = "你是判重助手。只输出 JSON，不输出任何其他内容。"
            analyst.temperature = 0.1

            upgraded = 0
            for a, b in pairs:
                prompt = (
                    "判断下面两句话是否表达同一件事（重复或互相补充的表述）。"
                    '只输出 JSON：{"dup": true} 或 {"dup": false}\n\n'
                    f"句A: {(a[1] or '')[:120]}\n"
                    f"句B: {(b[1] or '')[:120]}"
                )
                response = await api_client.chat(
                    messages=[{"role": "user", "content": prompt}],
                    persona=analyst,
                    scene="extract",
                )
                dup = self._parse_dup_verdict(response or "")
                if not dup:
                    continue
                hi, lo = (a, b) if (a[3] or 0.5) >= (b[3] or 0.5) else (b, a)
                with storage._get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "UPDATE memories SET evidence_count = evidence_count + 1 WHERE id = ?",
                        (hi[0],))
                    cursor.execute(
                        "UPDATE memories SET significance = ? WHERE id = ?",
                        ((lo[3] or 0.5) * 0.3, lo[0]))
                    conn.commit()
                upgraded += 1
            return upgraded
        except Exception:
            return 0

    @staticmethod
    def _parse_dup_verdict(text: str) -> bool:
        """鲁棒解析判重结果: 取首个 true/false"""
        low = (text or "").lower()
        return '"dup": true' in low or '"dup":true' in low or '"dup" : true' in low

    def _prune_low_value(self, persona: str, storage) -> int:

        """清理低价值记忆



        条件：

        - 创建超过60天

        - significance < 0.2

        - used_count < 2（从没被真用上过 —— 2026-10-27 回访闭环：
        
        被检索到不算价值，回复里用上才算；recall_count 已降为纯遥测）

        """

        try:

            with storage._get_connection() as conn:

                cursor = conn.cursor()



                cutoff = (datetime.now() - timedelta(days=60)).isoformat()

                cursor.execute("""

                    DELETE FROM memories

                    WHERE persona_id = ? AND timestamp < ?

                    AND significance < 0.2

                    AND COALESCE(used_count, 0) < 2

                """, (persona, cutoff))



                deleted = cursor.rowcount

                conn.commit()



                if deleted > 0:

                    logger.info(f"清理低价值记忆: {deleted} 条")



                return deleted



        except Exception as e:

            logger.warning(f"清理低价值记忆失败: {e}")

            return 0

    def detect_contradiction_pairs(self, persona: str, storage,
                                   max_pairs: int = 3) -> list:
        """矛盾事实配对（批次 4）—— 共享实体 + 文本不同的抽取事实对

        启发式（精度低是设计假设, 配对后由 LLM 仲裁, 这里只管"可能相关"）:
        - 只看抽取事实（ai_msg = 已记下 标记）
        - entity_tags 共享 ≥1 实体
        - 文本不同（完全相同会被指纹去重拦住, 理论上不会出现, 防御性跳过）
        Returns:
            [(row_a, row_b, shared_entities), ...] 最多 max_pairs 对
        """
        import json as _json
        try:
            with storage._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, user_msg, ai_msg, entity_tags, significance, timestamp
                    FROM memories
                    WHERE persona_id = ? AND ai_msg = '（已记下）'
                    AND entity_tags != '{}' AND entity_tags != ''
                    ORDER BY timestamp DESC LIMIT 80
                """, (persona,))
                rows = []
                for row in cursor.fetchall():
                    try:
                        tags = _json.loads(row[3] or "{}")
                    except Exception:
                        tags = {}
                    ents = {e for vals in tags.values() for e in (vals or [])}
                    if ents:
                        rows.append({"id": row[0], "user_msg": row[1],
                                     "entity_tags": row[3], "entities": ents,
                                     "significance": row[4] or 0.5})
                pairs = []
                used = set()
                for i in range(len(rows)):
                    if rows[i]["id"] in used:
                        continue
                    for j in range(i + 1, len(rows)):
                        if rows[j]["id"] in used:
                            continue
                        shared = rows[i]["entities"] & rows[j]["entities"]
                        if not shared or rows[i]["user_msg"] == rows[j]["user_msg"]:
                            continue
                        pairs.append((rows[i], rows[j], sorted(shared)))
                        used.add(rows[i]["id"])
                        used.add(rows[j]["id"])
                        break
                    if len(pairs) >= max_pairs:
                        break
                return pairs
        except Exception as e:
            logger.warning(f"矛盾配对失败: {e}")
            return []


    @staticmethod
    def build_arbitration_prompt(row_a, row_b, shared) -> str:
        return (
            "下面是同一主题的两条记忆。判断第二条是否更新/修正/否定了第一条。\n"
            '只输出 JSON：{"supersede": true/false, "merged": "合并后的最新事实(一句话, 仅 supersede 为 true 时)"}\n'
            "若两条只是互补而非矛盾，supersede 为 false。\n\n"
            f"记忆一：{row_a}\n记忆二：{row_b}\n共享实体：{','.join(shared)}"
        )


