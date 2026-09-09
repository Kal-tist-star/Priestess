"""混合记忆检索器 — 多维评分替换直接FTS5搜索

检索分数 = 语义相似度 × e^(-λ × 天数) × 重要性 × 使用策略因子

维度说明:
  - 语义相似度: FTS5匹配(现有) + 实体重叠(新) + 类别匹配(新)
  - 时间衰减: e^(-λ × 天数), λ=0.05 (半衰期约14天)
  - 重要性: significance × (1 + 0.1×recall_count) × (1 + 0.05×evidence_count)
  - 使用策略: yes=1.0 / only_when_relevant=0.3 / no=0.0
  - 敏感度过滤: sensitivity=2且relationship<close时 ×0.1
"""

import math
from datetime import datetime
from typing import List, Dict, Optional


TIME_DECAY_LAMBDA = 0.05  # 半衰期约14天
RECALL_BONUS_WEIGHT = 0.1  # 每次回忆+10%重要性
EVIDENCE_BONUS_WEIGHT = 0.05  # 每个证据+5%重要性


class HybridMemoryRetriever:
    """混合多维记忆检索器

    封装现有 StorageService.search_memories() 的结果，
    对其应用时间衰减、重要性加权、使用策略过滤。
    """

    def __init__(self):
        pass

    def retrieve(self, query: str, persona: str, storage,
                 current_emotion: str = None,
                 relationship_stage: str = "stranger",
                 topic_context: str = None,
                 limit: int = 5) -> List[dict]:
        """多维度混合检索

        Args:
            query: 当前用户消息
            persona: 人设名称
            storage: StorageService 实例
            current_emotion: 当前用户情感（用于情感匹配加分）
            relationship_stage: 关系阶段（用于敏感度过滤）
            topic_context: 当前话题（用于proactive_use判断）
            limit: 返回数量上限

        Returns:
            记忆条目列表 [{user_msg, ai_msg, emotion, keywords, ...}]
        """
        from .keyword_extractor import extract_keywords

        kw = extract_keywords(query)
        if not kw.get("keywords"):
            return []

        # 获取原始搜索结果（FTS5 + 分类匹配）
        raw_results = storage.search_memories(
            persona, kw["keywords"], limit=limit * 3,
            query_entities=kw.get("entities"),
        )

        if not raw_results:
            return []

        now = datetime.now()
        scored = []

        for mem in raw_results:
            # 1. 时间衰减
            ts_str = mem.get("timestamp", "")
            age_days = 0
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str)
                    age_days = (now - ts).total_seconds() / 86400.0
                except (ValueError, TypeError):
                    pass
            time_decay = math.exp(-TIME_DECAY_LAMBDA * age_days)

            # 2. 重要性加权
            significance = mem.get("significance", 0.5) or 0.5
            recall_count = mem.get("recall_count", 0) or 0
            evidence_count = mem.get("evidence_count", 1) or 1
            importance = significance * (
                1.0 + RECALL_BONUS_WEIGHT * min(recall_count, 10)
            ) * (
                1.0 + EVIDENCE_BONUS_WEIGHT * min(evidence_count, 10)
            )

            # 3. 情感匹配加分
            emotion_bonus = 1.0
            if current_emotion and mem.get("emotion"):
                if current_emotion == mem["emotion"]:
                    emotion_bonus = 1.3
                elif mem["emotion"] in ("开心", "难过", "生气"):
                    emotion_bonus = 1.1  # 强情感记忆稍微加分

            # 4. 使用策略因子
            proactive_use = mem.get("proactive_use", "yes") or "yes"
            policy_factor = {"yes": 1.0, "only_when_relevant": 0.3, "no": 0.0}.get(
                proactive_use, 1.0
            )

            # 5. 敏感度过滤
            sensitivity = mem.get("sensitivity", 0) or 0
            sensitivity_factor = 1.0
            if sensitivity >= 2 and relationship_stage not in ("close", "bestie"):
                sensitivity_factor = 0.1
            elif sensitivity >= 1 and relationship_stage == "stranger":
                sensitivity_factor = 0.3

            # 6. 话题匹配：only_when_relevant时检查
            if proactive_use == "only_when_relevant" and topic_context:
                topics_str = mem.get("topics", "") or ""
                if topic_context and any(t in topics_str for t in topic_context.split(",")):
                    policy_factor = 0.8  # 话题匹配时提升
                else:
                    policy_factor = 0.05  # 话题不匹配时几乎不展示

            # 综合分数
            final_score = emotion_bonus * time_decay * importance * policy_factor * sensitivity_factor

            mem["_retrieval_score"] = final_score
            scored.append(mem)

        # 排序并返回
        scored.sort(key=lambda x: x["_retrieval_score"], reverse=True)
        result = scored[:limit]

        # 清理内部字段
        for item in result:
            if "_retrieval_score" in item:
                del item["_retrieval_score"]

        return result

    def set_policy(self, memory_id: int, proactive_use: str, sensitivity: int, storage):
        """更新记忆的使用策略"""
        storage.update_memory_policy(memory_id, proactive_use, sensitivity)
