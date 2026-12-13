# -*- coding: utf-8 -*-
"""回访闭环 —— "真用上"才算数（2026-10-27）

此前记忆的强化信号挂在**检索**上：被检索到就 recall_count +1，检索器
按这个计数加分（retriever 的 RECALL_BONUS），遗忘曲线也按它放慢。结果是
一条滚雪球回路——越被检索越靠前、越靠前越常被检索，而她可能一条都没
真用进回复里。v8 参照系（外部记忆工程清单，抖音@生姜）把这个毛病点破：
**检索到不强化，只有回复里真用上才 +1**。

这层只做一件事：判定"这条记忆有没有被这条回复用上"。

判定刻意是**机械的**（不是再跑一次 LLM）：
  · 记忆写入时已经抽过 keywords/entities/topics（keyword_extractor，
    与库同源），回复里命中的就是这些**现成的独特词**，不新造关键词表；
  · 阈值宁严勿松：命中 ≥2 个词，或 1 个 ≥3 字的长词（中文 3 字词
    "望远镜/显示屏"几乎不会是寒暄）；1 个 2 字短词不算（"游戏"
    "工作"满天飞，算上就是假阳性工厂）。
  · 漏判的代价是少强化一次（记忆按普通节奏遗忘）；误判的代价是
    哑记忆赖着不走、挤掉真记忆。所以往"宁漏勿误"偏是对的。

episodic（情景记忆）与 storage（记忆库）两条路共用这一把尺。
"""

from __future__ import annotations

import json
import logging
from typing import Dict, Iterable, List

from .keyword_extractor import ENTITY_TYPES

logger = logging.getLogger(__name__)

#: 单个命中词的最短长度——低于它的独词不构成"用上"
_MIN_LONE_HIT = 3
#: 短词要凑够几个命中才算"用上"
_MIN_HITS = 2


def usage_hits(reply: str, tokens: Iterable[str]) -> List[str]:
    """回复里命中的记忆词（去重、保持传入顺序）。纯函数可测。"""
    text = reply or ""
    if not text:
        return []
    hits: List[str] = []
    for tok in tokens or ():
        tok = str(tok or "").strip()
        if len(tok) < 2 or tok in hits:
            continue
        if tok in text:
            hits.append(tok)
    return hits


def is_used(reply: str, tokens: Iterable[str]) -> bool:
    """回复是否真的用上了这条记忆（宁漏勿误的阈值，见模块头）。"""
    hits = usage_hits(reply, tokens)
    if len(hits) >= _MIN_HITS:
        return True
    return len(hits) == 1 and len(hits[0]) >= _MIN_LONE_HIT


def row_tokens(row: Dict) -> List[str]:
    """从一条记忆行里取独特词。keywords/topics/entities 都是写库时抽好的。"""
    row = dict(row)  # SQLite Row 没有 get 方法。
    tokens: List[str] = []

    def _split(val) -> List[str]:
        if not val:
            return []
        if isinstance(val, str):
            return [p for p in val.replace("，", ",").split(",") if p.strip()]
        if isinstance(val, (list, tuple)):
            return [str(p) for p in val if str(p).strip()]
        return []

    tokens.extend(_split(row.get("keywords")))
    tokens.extend(_split(row.get("topics")))
    for entities in (row.get("entities"), row.get("entity_tags")):
        if isinstance(entities, str):
            try:
                entities = json.loads(entities)
            except (ValueError, RecursionError):
                continue
        if isinstance(entities, dict):
            for group in entities.values():
                if isinstance(group, (list, tuple)):
                    tokens.extend(v for v in group if isinstance(v, str))
    # 去重保序
    seen = set()
    out = []
    for t in tokens:
        t = t.strip()
        if t and t not in ENTITY_TYPES and t != "关键词" and t not in seen:
            seen.add(t)
            out.append(t)
    return out
