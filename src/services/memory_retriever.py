# -*- coding: utf-8 -*-
"""混合记忆检索器 —— 词法(FTS5) + 语义(BGE-M3) RRF 融合

批次 2(2026-09-21)升级: 在原三维因子(时间衰减 × 重要性 × 策略/敏感度)之上,
候选池从「词法单路」扩为「词法 + 语义」两路 RRF 融合(Reciprocal Rank Fusion):

    fused = sum( 1/(60 + rank_路) )   # 词法名次 + 语义余弦名次各自贡献

· 降级契约: 语义路不可用(模型缺失/加载失败/任何异常)时自动回落纯词法 ——
  此时全部 rrf=1.0, 排序与旧版完全一致(零回归);
· 语义路只影响「候选池构成」与「rrf 加权」, 因子管线一字未动;
· 语义开关: HybridMemoryRetriever(use_semantic=True) 或注入 embedder;
  生产由 main.py 设 PURESIS_SEMANTIC=1(模型缺失自动回落), 测试默认关(确定性)。

S9(2026-12-10): 新增 `retrieve_with_trace()` —— 同一次检索附带**决策轨迹**
(candidates / 三路贡献数 / 每条被挡下的原因 / 最终选中)。这不是第二套检索:
`retrieve()` 与 `retrieve_with_trace()` 走同一个 `_retrieve_core`, 所以两者
结果逐字一致, 只是后者把 filter 处 `continue` 的原因记了下来。
"""

import math
import re
import sqlite3
from datetime import datetime
from typing import List


TIME_DECAY_LAMBDA = 0.05  # 半衰期约14天
USED_BONUS_WEIGHT = 0.1  # 每次真用上(回复里用了) +10%重要性 —— 2026-10-27 起
# 强化信号是 used_count(回访闭环, memory_usage.py), 不再是 recall_count(纯遥测)。
# 沿用旧名 RECALL_BONUS_WEIGHT 已删: 挂在"被检索到"上是滚雪球回路, 与她
# 有没有真用上无关。
EVIDENCE_BONUS_WEIGHT = 0.05  # 每个证据+5%重要性
RRF_K = 60  # Vespa/Elastic 推荐值
SEM_WEIGHT = 4.0  # 语义余弦权重
SUPERSEDED_FACTOR = 0.6  # S3：同一 fact_key 组里旧值的降权系数（不删，只靠后）
SEM_FLOOR = 0.42  # 噪声地板: 无关中文句对余弦 0.42~0.55(实测), 减去后再加权
ENT_WEIGHT = 1.0  # 实体链接: 共享实体数/3(封顶 1.0)


def _rewrite_query(query, topics=()):
    """去掉回忆请求的口头框架，保留话题、时间方向和否定词。"""
    text = query.strip(" \t\n？?。")
    text = re.sub(r"^(?:你还记得|你记不记得|你记得|帮我回忆一下)", "", text)
    text = re.sub(r"(?:的事)?你还记得吗$", "", text)
    text = re.sub(r"(?:的事)?吗[，,]后来(?:怎么样|如何)(?:了)?$", " 后来", text)
    text = re.sub(r"(?:汇报|总结|回顾|梳理)一下[，,]?", " ", text)
    # “搬家后我有点担心……”的具体事件比尾随的泛化情绪更利于定位历史。
    event = re.match(r"(.{2,24}之后)[，,]?我(?:有点|还是|一直)?(?:担心|害怕|紧张|焦虑)", text)
    if event:
        text = event.group(1)
    return " ".join([text.strip() or query, *topics])


def _deduplicate(scored, blocked):
    """在取前 N 条之前按原话和回答去重，数字、否定和单值事实变化需保留。"""
    from .fact_extractor import fingerprint
    from .fact_key import derive_fact_key

    kept, seen, prior = [], set(), []
    for row in scored:
        user = row.get("user_msg") or ""
        reply = row.get("ai_msg") or ""
        text = user + "\n" + reply
        signals = tuple(re.findall(r"[-+]?\d+(?:\.\d+)?|[零一二三四五六七八九十百千万两]+|不|没|无|别|否|未|改成|换成", text))
        key = (row.get("owner_id"), fingerprint(user), fingerprint(reply), signals)
        joined = key[1] + "\n" + key[2]
        grams = set(zip(joined, joined[1:]))
        duplicate = key in seen and bool(joined.strip())
        fact = row.get("fact_key") or derive_fact_key(user)
        if not duplicate and len(grams) >= 5:
            for old_key, old_grams, old_fact in prior:
                if key[0] != old_key[0] or signals != old_key[3]:
                    continue
                if (fact or old_fact) and key[1] != old_key[1]:
                    continue
                if len(grams & old_grams) > 0.8 * len(grams | old_grams):
                    duplicate = True
                    break
        if duplicate:
            blocked.append({"id": row.get("id"), "reason": "duplicate"})
            continue
        seen.add(key)
        prior.append((key, grams, fact))
        kept.append(row)
    return kept


class HybridMemoryRetriever:
    """混合多维记忆检索器(词法 + 语义 RRF → 时间衰减/重要性/策略/敏感度因子)"""

    def __init__(self, embedder=None, use_semantic: bool = False):
        self._injected = embedder
        self.use_semantic = use_semantic

    def _resolve_embedder(self):
        """→ 可用 embedder 或 None(降级)。注入优先; 否则按开关走懒加载单例。"""
        if self._injected is not None:
            return (self._injected
                    if getattr(self._injected, "available", lambda: True)()
                    else None)
        if not self.use_semantic:
            return None
        try:
            from .semantic_memory import SemanticEmbedder
            emb = SemanticEmbedder.instance()
            return emb if emb.available() else None
        except Exception:
            return None

    def retrieve(self, query: str, persona: str, storage,
                 current_emotion: str = None,
                 relationship_stage: str = "stranger",
                 topic_context: str = None,
                 limit: int = 5,
                 owner_id: str = None) -> List[dict]:
        """多维混合检索(词法 + 语义 RRF → 因子管线)

        Args:
            query: 当前用户消息
            persona: 人设名称
            storage: StorageService 实例
            current_emotion: 当前用户情感(情感匹配加分)
            relationship_stage: 关系阶段(敏感度过滤)
            topic_context: 当前话题(only_when_relevant 判断)
            limit: 返回数量上限
            owner_id: 只看"关于谁"的记忆(None = 不过滤, 桌面端今天的逻辑)。
                **必须三条路全传**：只给词法路加过滤的话，语义路和实体路
                照样会把别人的事捞出来。

        Returns:
            记忆条目列表 [{id, user_msg, ai_msg, emotion, keywords, ...}]
        """
        rows, _trace = self._retrieve_core(
            query, persona, storage,
            current_emotion=current_emotion,
            relationship_stage=relationship_stage,
            topic_context=topic_context, limit=limit, owner_id=owner_id)
        return rows

    def retrieve_with_trace(self, query: str, persona: str, storage,
                            current_emotion: str = None,
                            relationship_stage: str = "stranger",
                            topic_context: str = None,
                            limit: int = 5,
                            owner_id: str = None) -> dict:
        """S9：同一次检索，附带决策轨迹。

        Returns:
            {"rows": [...], "trace": {...}}
            trace = {query, kw, semantic, paths{lexical,semantic,entity},
                     candidates, selected[], blocked[{id, reason}]}
            blocked.reason ∈ rule / policy / sensitivity / cut
        """
        rows, trace = self._retrieve_core(
            query, persona, storage,
            current_emotion=current_emotion,
            relationship_stage=relationship_stage,
            topic_context=topic_context, limit=limit, owner_id=owner_id)
        return {"rows": rows, "trace": trace}

    def _retrieve_core(self, query: str, persona: str, storage,
                       current_emotion: str = None,
                       relationship_stage: str = "stranger",
                       topic_context: str = None,
                       limit: int = 5,
                       owner_id: str = None):
        """retrieve / retrieve_with_trace 的唯一实现 → (rows, trace)。"""
        from .keyword_extractor import extract_keywords

        trace = {
            "query": (query or "")[:80],
            "kw": [],
            "semantic": False,
            "paths": {"lexical": 0, "semantic": 0, "entity": 0},
            "candidates": 0,
            "selected": [],
            "blocked": [],
            "owner_id": owner_id,
        }

        if not query or not query.strip():
            return [], trace

        compact = query.strip(" ？?。！!")
        topics = []
        if len(compact) < 4 or re.fullmatch(r"(?:以前|上次|之前)?(?:那|这)(?:个|件事|回事|些)(?:呢|啊)?", compact):
            try:
                topics = storage.recent_memory_topics(persona, owner_id)
            except (AttributeError, OSError, ValueError, sqlite3.Error):
                topics = []
        trace["context_topics"] = topics
        focus = _rewrite_query(query, topics)
        kw = extract_keywords(query)
        if re.search(r"住址|我(?:现在|目前)?住(?:在)?哪", query):
            kw["keywords"] = list(dict.fromkeys([*(kw.get("keywords") or []), "住址"]))
        kw["keywords"] = list(dict.fromkeys(topics + list(kw.get("keywords") or [])))[:8]
        trace["kw"] = kw["keywords"]
        pool_size = max(30, limit * 3)

        # ── 候选融合池: rrf 值越大越靠前 ──
        fused = {}

        # 路1: 词法(FTS5 + 分类/关键词匹配) —— 原样保留
        if kw.get("keywords"):
            raw_results = storage.search_memories(
                persona, kw["keywords"], limit=pool_size,
                query_entities=kw.get("entities"),
                owner_id=owner_id,
            )
            trace["paths"]["lexical"] = len(raw_results)
            for rank, row in enumerate(raw_results):
                rid = row.get("id")
                if rid is None:
                    continue
                fused[rid] = {"row": row, "rrf": 1.0 / (RRF_K + rank + 1)}

        # 路2: 语义(BGE-M3 dense 余弦) —— 可降级, 永不弄坏词法路
        embedder = self._resolve_embedder()
        if embedder is not None:
            try:
                from .semantic_memory import (ensure_index_split, semantic_search,
                                              is_model_loaded, schedule_backfill)
                if not is_model_loaded(embedder):
                    raise RuntimeError("模型未就绪(后台预热中) —— 本轮降级纯词法")
                index, missing = ensure_index_split(storage, persona, embedder)
                if missing:
                    # 编码回填(慢)丢后台 —— 主线程零阻塞(批次 9 卡死修复);
                    # 缺失 id 本轮不参与语义命中, 词法路兜底, 语义允许一轮延迟
                    schedule_backfill(storage.db_path, persona, embedder)
                qvec = embedder.encode([focus])[0]
                sem = semantic_search(storage, persona, index, qvec,
                                      top_k=pool_size, owner_id=owner_id)
                trace["paths"]["semantic"] = len(sem)
                trace["semantic"] = True
                for rank, (row, _cos) in enumerate(sem):
                    rid = row.get("id")
                    entry = fused.setdefault(rid, {"row": row, "rrf": 0.0})
                    entry["rrf"] += 1.0 / (RRF_K + rank + 1)
                    entry["sem"] = SEM_WEIGHT * max(0.0, _cos - SEM_FLOOR)
            except Exception:
                pass  # 语义路永不弄坏检索

        # 路3: 实体链接（批次 4）—— entity_tags 共享实体提权, 零嵌入依赖
        if kw.get("entities"):
            try:
                from .semantic_memory import entity_boost_candidates
                ent_rows = entity_boost_candidates(storage, persona,
                                                   kw["entities"],
                                                   top_k=pool_size,
                                                   owner_id=owner_id)
                trace["paths"]["entity"] = len(ent_rows)
                for rank, (row, overlap_n) in enumerate(ent_rows):
                    rid = row.get("id")
                    ent_term = ENT_WEIGHT * min(overlap_n, 3) / 3.0
                    if rid in fused:
                        fused[rid]["rrf"] += 1.0 / (RRF_K + rank + 1)
                        fused[rid]["ent"] = max(fused[rid].get("ent", 0.0),
                                                ent_term)
                    else:
                        fused[rid] = {"row": row, "rrf": 1.0 / (RRF_K + rank + 1),
                                      "ent": ent_term}
            except Exception:
                pass  # 实体路永不弄坏检索

        if not fused:
            return [], trace

        now = datetime.now()
        # 追问后续时，近期进展比背景更有用。一般回忆仍保留原衰减曲线。
        progress = re.search(r"后来|近况|最近|近期|最新|目前|现在.{0,6}(?:情况|进展|进度|哪一步)", query)
        scored = []

        from .memory_feedback import matches
        from .storage_memory import _source_weight
        rules = getattr(storage, "memory_rules", lambda *_: [])(persona, owner_id)
        for item in fused.values():
            mem = item["row"]
            if any(mem["id"] in rule.get("memory_ids", ()) or
                   matches(mem.get("user_msg"), rule) or matches(mem.get("ai_msg"), rule)
                   for rule in rules):
                trace["blocked"].append({"id": mem.get("id"), "reason": "rule"})
                continue
            # 1. 时间衰减 —— 温和化（2026-12-10）。整乘 `exp(-λ·age)` 等于
            # 把「老」判成「不该被想起」，而这个服务的用途恰恰是翻旧事。
            # 现在 0.7 是底线，只有剩下 30% 随年龄衰减。
            ts_str = mem.get("timestamp", "")
            age_days = 0
            if ts_str:
                try:
                    ts = datetime.fromisoformat(ts_str)
                    age_days = (now - ts).total_seconds() / 86400.0
                except (ValueError, TypeError):
                    pass
            time_decay = 0.7 + 0.3 * math.exp(-TIME_DECAY_LAMBDA * age_days)
            if progress and ts_str:
                time_decay *= 1.0 + 0.5 * math.exp(-max(0, age_days) / 7)

            # 2. 重要性加权 —— significance 同样只做温和倾斜。它是时间衰减
            # 分，和「这条多相关」正交；整乘会让噪声条目压死真答案
            # （实测同一查询：真答案 sig=0.03、噪声 sig=0.75，差 20 倍）。
            significance = mem.get("significance", 0.5) or 0.5
            used_count = mem.get("used_count", 0) or 0
            evidence_count = mem.get("evidence_count", 1) or 1
            importance = (0.85 + 0.15 * significance) * (
                1.0 + USED_BONUS_WEIGHT * min(used_count, 10)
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
            policy_factor = {"yes": 1.0, "only_when_relevant": 0.3,
                             "no": 0.0}.get(proactive_use, 1.0)

            # 5. 敏感度过滤
            sensitivity = mem.get("sensitivity", 0) or 0
            sensitivity_factor = 1.0
            if sensitivity >= 2 and relationship_stage not in ("close", "bestie"):
                sensitivity_factor = 0.1
            elif sensitivity >= 1 and relationship_stage == "stranger":
                sensitivity_factor = 0.3

            # 6. 话题匹配: only_when_relevant 时检查
            if proactive_use == "only_when_relevant" and topic_context:
                topics_str = mem.get("topics", "") or ""
                if topic_context and any(t in topics_str
                                         for t in topic_context.split(",")):
                    policy_factor = 0.8
                else:
                    policy_factor = 0.05

            # 综合分数 = RRF × 因子管线
            final_score = ((item["rrf"] + item.get("sem", 0.0)
                            + item.get("ent", 0.0)) * emotion_bonus
                           * time_decay
                           * importance * policy_factor * sensitivity_factor * _source_weight(mem))

            if policy_factor == 0 or sensitivity_factor == 0:
                # 记录**为什么**被挡下 —— 这正是"她为什么没想起这件事"
                # 唯一能诊断的地方（S9）。
                reason = "policy" if policy_factor == 0 else "sensitivity"
                trace["blocked"].append({"id": mem.get("id"), "reason": reason})
                continue
            mem["_retrieval_score"] = final_score
            scored.append(mem)

        trace["candidates"] = len(fused)
        scored.sort(key=lambda x: x["_retrieval_score"], reverse=True)

        # S3 · 读取侧取代（2026-12-10，Q1 拍板）：同一 `fact_key` 组里只让
        # 最新的一条按原分参与排序，更早的旧值**降权但不剔除**。
        # 不加列、不改写入路径 —— 键不落库，检索时由 `derive_fact_key(user_msg)`
        # 现算（S2 的白名单只覆盖 12 个单值方面，推不出来的就不分组）。
        # 已知粗粒度：`用户.年龄` 与 `用户.生日` 是不同键，不互顶；但同键的两条
        # （比如「三十岁」和「三十一岁」）会被降权，两次都还在池里。
        from .fact_key import derive_fact_key

        def _key_of(mem):
            key = ((mem.get("fact_key") or "").strip()
                   or derive_fact_key(mem.get("user_msg") or ""))
            return (mem.get("owner_id"), key) if key else None

        latest_by_key = {}
        for m in scored:
            key = _key_of(m)
            if not key:
                continue
            cur = latest_by_key.get(key)
            if cur is None or (m.get("timestamp") or "") > (cur.get("timestamp") or ""):
                latest_by_key[key] = m
        superseded = []
        for m in scored:
            key = _key_of(m)
            if key and latest_by_key.get(key) is not m:
                m["_retrieval_score"] *= SUPERSEDED_FACTOR
                m["_superseded"] = True
                superseded.append(m.get("id"))
        if superseded:
            trace["superseded"] = superseded
            scored.sort(key=lambda x: x["_retrieval_score"], reverse=True)

        scored = _deduplicate(scored, trace["blocked"])
        result = scored[:limit]
        for item in scored[limit:]:
            trace["blocked"].append({"id": item.get("id"), "reason": "cut"})

        for item in result:
            item.pop("_retrieval_score", None)
            item.pop("_superseded", None)

        trace["selected"] = [m.get("id") for m in result]
        return result, trace

    def set_policy(self, memory_id: int, proactive_use: str, sensitivity: int,
                   storage):
        """更新记忆的使用策略"""
        storage.update_memory_policy(memory_id, proactive_use, sensitivity)
