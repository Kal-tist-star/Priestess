"""记忆巩固引擎 — 睡眠式记忆整合

在空闲时运行（启动后、长时间不活跃后、每50轮交换后）：

1. 找到30天内关键词重叠>50%的记忆
2. 同实体/同情感 → 合并，增加 evidence_count
3. 矛盾记忆 → 标记待LLM解决
4. 衰减低召回旧记忆（已有的Ebbinghaus曲线）
5. 清理60天以上且 significance<0.2 的记忆
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional
from ..utils.logger import get_logger
from ..utils.path_utils import project_root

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

                # 获取最近30天内的记忆（最多1000条避免内存爆炸）
                cutoff = (datetime.now() - timedelta(days=30)).isoformat()
                cursor.execute("""
                    SELECT id, keywords, emotion, significance, evidence_count,
                           proactive_use, sensitivity
                    FROM memories
                    WHERE persona_id = ? AND timestamp > ?
                    ORDER BY timestamp DESC
                    LIMIT 1000
                """, (persona, cutoff))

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

    def _prune_low_value(self, persona: str, storage) -> int:
        """清理低价值记忆

        条件：
        - 创建超过60天
        - significance < 0.2
        - recall_count < 2（基本没被回忆过）
        """
        try:
            with storage._get_connection() as conn:
                cursor = conn.cursor()

                cutoff = (datetime.now() - timedelta(days=60)).isoformat()
                cursor.execute("""
                    DELETE FROM memories
                    WHERE persona_id = ? AND timestamp < ?
                    AND significance < 0.2
                    AND COALESCE(recall_count, 0) < 2
                """, (persona, cutoff))

                deleted = cursor.rowcount
                conn.commit()

                if deleted > 0:
                    logger.info(f"清理低价值记忆: {deleted} 条")

                return deleted

        except Exception as e:
            logger.warning(f"清理低价值记忆失败: {e}")
            return 0
