# -*- coding: utf-8 -*-
"""批次 8 门禁: 8A 洞察注入(G1-G3) + 8B 语义证据累积(G4-G6)

注入纪律: MemoryService 测试必须用 svc._dir = tmp_path 实例属性覆盖
（monkeypatch project_root 无效 —— 它是 _memory_dir() 内的函数级 from-import,
patch 模块属性不到, 曾因此污染真实 data/memories/银狼.json, 已清理）。
"""
import asyncio
import types
from datetime import datetime, timedelta

import pytest

from src.utils.path_utils import project_root
from src.services.memory_service import MemoryService
from src.core.prompt_builder import PromptBuilder


class FakeAPI:
    def __init__(self, response=None, error=False):
        self.response = response
        self.error = error
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append(messages)
        if self.error:
            raise RuntimeError("API 炸了")
        return self.response


class FakePM:
    def get_persona(self, name):
        return types.SimpleNamespace(system_prompt="旧人格", temperature=0.7)


def _svc(tmp_path):
    """隔离实例: _dir 指向 tmp（_cache 也独立, 不会碰真实 data/memories）"""
    svc = MemoryService()
    svc._dir = tmp_path
    svc._cache = {}
    return svc


def test_g1_recent_insights_freshness(tmp_path):
    """8A: 新鲜度过滤 + cap + 坏时间行丢弃"""
    svc = _svc(tmp_path)
    now = datetime(2026, 9, 21, 18, 0, 0)
    svc.add_ai_insight("银狼", "[自省] 新鲜自省一条")
    svc.add_ai_insight("银狼", "[自省] 十天前的一条")
    svc.add_ai_insight("银狼", "三十天前的旧洞察")
    svc.add_ai_insight("银狼", "第四条填充")
    data = svc._load("银狼")
    data["ai_insights"][1]["time"] = (now - timedelta(days=10)).isoformat()
    data["ai_insights"][2]["time"] = (now - timedelta(days=30)).isoformat()
    data["ai_insights"][3]["time"] = (now - timedelta(days=5)).isoformat()
    svc._save("银狼", data)
    recent = svc.get_recent_insights("银狼", now=now)
    texts = [i["text"] for i in recent]
    assert texts == ["[自省] 新鲜自省一条", "[自省] 十天前的一条", "第四条填充"], \
        "30 天前的丢弃, 其余按序保留"
    # cap 生效
    many = svc._load("银狼")
    for i in range(8):
        many["ai_insights"].append({"text": f"新洞察{i}", "time": now.isoformat()})
    svc._save("银狼", many)
    assert len(svc.get_recent_insights("银狼", limit=4, now=now)) == 4
    # 坏 time 行不炸且被丢
    broken = svc._load("银狼")
    broken["ai_insights"].append({"text": "坏时间行", "time": "不是时间"})
    svc._save("银狼", broken)
    assert all("坏时间行" not in i["text"] for i in svc.get_recent_insights("银狼", now=now))


def test_g3_build_injects_insights():
    """8A 注入点门禁(G9 同款): insights_text 进 prompt, 空不出现"""
    out = PromptBuilder.build(
        insights_text="## 你最近的自我观察（之前反思时沉淀的，供参考不必复述）\n- [自省] 测试洞察",
        base_prompt="人设基础", persona_name="银狼")
    assert "你最近的自我观察" in out and "测试洞察" in out
    out2 = PromptBuilder.build(base_prompt="人设基础", persona_name="银狼")
    assert "你最近的自我观察" not in out2


def test_g4_parse_dup_verdict():
    """8B: 判重解析鲁棒"""
    from src.services.memory_consolidator import MemoryConsolidator
    p = MemoryConsolidator._parse_dup_verdict
    assert p('{"dup": true}') is True
    assert p('{"dup":true}') is True
    assert p('前言 {"dup": true} 后语') is True
    assert p('{"dup": false}') is False
    assert p('模型胡言乱语') is False
    assert p('') is False


def _make_rows(tmp_path, keyword_sets):
    from src.services.storage_service import StorageService
    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    for msg, kws in keyword_sets:
        storage.save_memory(
            persona_id="银狼", user_msg=msg, ai_msg="好",
            keywords=kws, topics=[], category="日常", emotion="",
            significance=0.6, entities={})
    return storage


def test_g5_semantic_evidence_end_to_end(tmp_path, monkeypatch):
    """8B 全链路: 漏网对筛选(cos 高+关键词重叠低) → LLM dup → evidence 累积 + 软退役"""
    import numpy as _np
    from src.services import memory_consolidator as mc

    msg_a = "我最喜欢吃的那家芒果甜品店在老城区巷子里"
    msg_b = "老城区巷子里那家芒果甜品店是我心头好"
    msg_c = "完全无关的一句话讲讲天气好不好"
    storage = _make_rows(tmp_path, [
        (msg_a, ["芒果", "甜品店", "老城区"]),
        (msg_b, ["心头好"]),   # 关键词零重叠(规则式漏网)
        (msg_c, ["天气"]),
    ])

    class FakeEmbedder:
        def available(self):
            return True

        def encode(self, texts):
            vecs = []
            for t in texts:
                if "芒果甜品" in t:
                    vecs.append([1.0, 0.9, 0.0])
                elif "甜品店" in t or "芒果" in t:
                    vecs.append([0.95, 0.92, 0.05])
                else:
                    vecs.append([0.0, 0.1, 1.0])
            return _np.array(vecs, dtype="float32")

    class FakeEmbedderCls:
        @classmethod
        def instance(cls, model_dir=None):
            return FakeEmbedder()

    monkeypatch.setattr("src.services.semantic_memory.SemanticEmbedder",
                        FakeEmbedderCls, raising=False)

    api = FakeAPI(response='{"dup": true}')
    cons = mc.MemoryConsolidator()
    n = asyncio.run(cons.upgrade_semantic_evidence(
        "银狼", storage, api, FakePM(), cos_threshold=0.85))
    assert n == 1, "只 a/b 一对漏网"
    # SQL 直查(不走 search 的关键词过滤 —— 被 evidence 升级的条目关键词可能搜不到)
    with storage._get_connection() as conn:
        db_rows = {tuple(r)[1]: (tuple(r)[2], tuple(r)[3])
                   for r in conn.execute(
                       "SELECT id, user_msg, significance, evidence_count FROM memories"
                   ).fetchall()}
    assert db_rows[msg_b][1] == 2, "高 sig 条 evidence 应 +1"
    assert db_rows[msg_a][0] < 0.3, "低 sig 条应软退役 sig×0.3"
    assert db_rows[msg_c][1] == 1 and db_rows[msg_c][0] == 0.6, "无关条目不动"
    # LLM 判否 → 不动库
    api2 = FakeAPI(response='{"dup": false}')
    n2 = asyncio.run(cons.upgrade_semantic_evidence(
        "银狼", storage, api2, FakePM(), cos_threshold=0.0))
    assert n2 == 0


def test_g6_semantic_evidence_silent_paths(tmp_path, monkeypatch):
    """8B 静默: embedder 不可用 / 池子太小 → 返回 0 不炸"""
    from src.services.storage_service import StorageService
    from src.services import memory_consolidator as mc

    storage = _make_rows(tmp_path, [("一条A", ["a"]), ("一条B", ["b"])])

    class DeadEmbedderCls:
        @classmethod
        def instance(cls, model_dir=None):
            return types.SimpleNamespace(available=lambda: False)

    monkeypatch.setattr("src.services.semantic_memory.SemanticEmbedder",
                        DeadEmbedderCls, raising=False)
    cons = mc.MemoryConsolidator()
    assert asyncio.run(cons.upgrade_semantic_evidence(
        "银狼", storage, FakeAPI(), FakePM())) == 0
    # 池子太小(<2 条不满足) → 0（可用 embedder 但库空）
    class OkEmbedderCls:
        @classmethod
        def instance(cls, model_dir=None):
            return types.SimpleNamespace(available=lambda: True,
                                         encode=lambda texts: None)
    monkeypatch.setattr("src.services.semantic_memory.SemanticEmbedder",
                        OkEmbedderCls, raising=False)
    empty = StorageService(db_path=str(tmp_path / "empty.sqlite"))
    assert asyncio.run(cons.upgrade_semantic_evidence(
        "银狼", empty, FakeAPI(), FakePM())) == 0
