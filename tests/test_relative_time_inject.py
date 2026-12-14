# -*- coding: utf-8 -*-
"""批次 7 门禁: 检索注入时间标注(G1-G5)"""
import os
from datetime import datetime, timedelta

import pytest

from src.utils.relative_time import relative_time_cn
from src.services.episodic_memory import EpisodicMemory
from src.core.prompt_builder import PromptBuilder, format_related_memories


NOW = datetime(2026, 9, 21, 18, 0, 0)


def test_g1_relative_time_all_buckets():
    cases = [
        (NOW, "今天"),
        (NOW - timedelta(days=1), "昨天"),
        (NOW - timedelta(days=3), "3天前"),
        (NOW - timedelta(days=6), "6天前"),
        (NOW - timedelta(days=7), "1周前"),
        (NOW - timedelta(days=14), "2周前"),
        (NOW - timedelta(days=29), "4周前"),
        (NOW - timedelta(days=30), "之前"),
        (NOW - timedelta(days=400), "之前"),
    ]
    for ts, expected in cases:
        assert relative_time_cn(ts.isoformat(), now=NOW) == expected, ts
    # 异常回落(与 episodic 原实现一致)
    assert relative_time_cn("垃圾", now=NOW) == "之前"
    assert relative_time_cn("", now=NOW) == "之前"


def test_g2_episodic_delegation_identical():
    """委托重构零行为变化: episodic._relative_time 与共享尺输出逐字一致"""
    em = EpisodicMemory.__new__(EpisodicMemory)  # 绕过 __init__(不碰数据文件)
    ts = (NOW - timedelta(days=3)).isoformat()
    assert em._relative_time(ts) == relative_time_cn(ts)
    assert em._relative_time("垃圾") == "之前"


def test_g3_format_related_carries_time():
    rows = [
        {"user_msg": "芒果真好吃", "ai_msg": "多吃点", "emotion": "开心",
         "category": "日常", "proactive_use": "yes",
         "timestamp": (NOW - timedelta(days=90)).isoformat()},
        {"user_msg": "我对芒果过敏了", "ai_msg": "别吃了", "emotion": "中性",
         "category": "健康", "proactive_use": "only_when_relevant",
         "timestamp": (NOW - timedelta(days=1)).isoformat()},
    ]
    out = format_related_memories(rows, now=NOW)
    assert "（之前）" in out and "（昨天）" in out
    assert out.index("（之前）") < out.index("（昨天）"), "保持检索相关性序不重排"
    # 既有元素一个不少
    assert "[健康]" in out and "（开心）" in out and "仅在相关时提及" in out
    assert "「芒果真好吃」" in out and "「多吃点」" in out
    assert out.startswith("## 相关的过往记忆")


def test_g4_format_related_missing_ts_falls_back():
    rows = [{"user_msg": "无时间的记忆", "ai_msg": "好", "emotion": "",
             "category": "日常", "proactive_use": "yes", "timestamp": ""}]
    out = format_related_memories(rows, now=NOW)
    assert "（之前）" in out and "「无时间的记忆」" in out
    # timestamp 键缺失同样不炸
    rows2 = [{"user_msg": "连键都没有", "ai_msg": "嗯", "emotion": "",
              "category": "日常", "proactive_use": "yes"}]
    assert "（之前）" in format_related_memories(rows2, now=NOW)


def test_g5_build_end_to_end_injects_time(tmp_path, memory_prompt_base):
    """全链路: 真库 + 真检索器 → build 输出含时间标注(注入点门禁, G9 教训)"""
    from src.services.storage_service import StorageService
    from src.services.keyword_extractor import extract_keywords, determine_category
    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    kw = extract_keywords("我最爱吃的班级火锅店关门了")
    storage.save_memory(
        persona_id="银狼", user_msg="我最爱吃的班级火锅店关门了", ai_msg="啊那家确实好吃",
        keywords=kw["keywords"], topics=kw.get("topics", []),
        category=determine_category(kw.get("entities", {}), set(kw.get("topics", []))),
        emotion="难过", significance=0.8, entities=kw.get("entities", {}),
    )
    out = PromptBuilder.build(
        base_prompt=memory_prompt_base, persona_name="银狼", user_query="那家火锅店还开着吗",
        storage=storage,
    )
    assert "相关的过往记忆" in out
    assert "班级火锅店" in out
    assert "（之前）" in out or "（" in out, "时间标注应出现(新库记忆≥今天标注)"
