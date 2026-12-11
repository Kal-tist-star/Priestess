# -*- coding: utf-8 -*-
"""事实抽取 门禁测试(G1-G8)"""
import asyncio
import os
import types

import pytest

from src.services.fact_extractor import (
    build_prompt, parse_facts, fingerprint, dedup_facts, save_facts,
    read_recent_fingerprints, maybe_extract_and_save,
)
from src.services.storage_service import StorageService


class FakeAPI:
    """可编程假客户端"""

    def __init__(self, response=None, error=False):
        self.response = response
        self.error = error
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append((messages, persona.system_prompt, persona.temperature))
        if self.error:
            raise RuntimeError("API 炸了")
        return self.response


class FakePM:
    def get_persona(self, name):
        return types.SimpleNamespace(system_prompt="旧人格", temperature=0.7)


def test_g1_parse_robust():
    fenced = '```json\n[{"fact": "用户对芒果过敏", "significance": 0.9}]\n```'
    # S2 起 parse_facts 会给每条补 fact_key（模型没给就派生；派生不出来是 None），
    # 所以这里只断"原文与权重没被改动"，不对整条 dict 做全等。
    got = parse_facts(fenced)
    assert len(got) == 1
    assert got[0]["fact"] == "用户对芒果过敏"
    assert got[0]["significance"] == 0.9
    assert got[0].get("fact_key") is None
    second = parse_facts('前言 [{"fact": "用户在学吉他", "significance": 0.6}] 后语')
    assert [(g["fact"], g["significance"]) for g in second] == [
        ("用户在学吉他", 0.6)]
    assert parse_facts("[]") == []
    assert parse_facts("模型胡言乱语，没有数组") == []
    assert parse_facts("") == []
    assert parse_facts("不是 JSON { 的") == []


def test_g2_cap_and_clamp():
    five = [{"fact": f"事实{i}一二三四五", "significance": 0.5} for i in range(5)]
    five[0]["significance"] = 0.9
    kept = parse_facts(json_safe(five))
    assert len(kept) == 3 and kept[0]["fact"].startswith("事实0")
    bad = [{"fact": "短"}, {"fact": 123, "significance": 0.5},
           {"fact": "超" * 130, "significance": 0.5},
           {"fact": "这条可以一二三四五", "significance": 7.0}]
    kept2 = parse_facts(json_safe(bad))
    assert len(kept2) == 1 and kept2[0]["significance"] == 1.0


def json_safe(items):
    import json
    return json.dumps(items, ensure_ascii=False)


def test_g3_fingerprint_normalizes():
    assert fingerprint("你好！世界。") == fingerprint("  你好，世界  ")
    assert fingerprint("你好世界") == fingerprint("你好世界")
    assert fingerprint("你好世界") != fingerprint("别的完全不同")


def test_g3b_dedup_filters_seen():
    facts = [{"fact": "用户对芒果过敏", "significance": 0.9}]
    seen = {fingerprint("用户对芒果过敏！")}
    kept, new = dedup_facts(facts, seen)
    assert kept == [] and new == set()
    kept2, new2 = dedup_facts([{"fact": "用户新养了猫"}], seen)
    assert len(kept2) == 1 and new2


def test_g4_save_facts_writes_rows(tmp_path):
    storage = StorageService(db_path=os.path.join(str(tmp_path), "db.sqlite"))
    facts = [{"fact": "用户对芒果过敏，吃了解毒药也没用", "significance": 0.9}]
    fps = save_facts(storage, "银狼", facts)
    assert len(fps) == 1
    rows = storage.search_memories("银狼", ["芒果过敏"], limit=5)
    assert rows, "事实应可被检索"
    assert any("芒果" in r["user_msg"] and "已记下" in r["ai_msg"] for r in rows)


def test_g5_api_failure_is_silent(tmp_path):
    storage = StorageService(db_path=os.path.join(str(tmp_path), "db.sqlite"))
    seen = set()
    out = asyncio.run(maybe_extract_and_save(
        FakeAPI(error=True), FakePM(), "银狼",
        "我养了只猫", "好", storage, seen=seen))
    assert out == []


def test_g6_happy_path_saves_facts(tmp_path):
    storage = StorageService(db_path=os.path.join(str(tmp_path), "db.sqlite"))
    resp = '[{"fact": "用户对芒果过敏", "significance": 0.9}]'
    out = asyncio.run(maybe_extract_and_save(
        FakeAPI(resp), FakePM(), "银狼", "我吃芒果起疹子", "以后别吃芒果",
        storage, seen=set()))
    assert out == [fingerprint("用户对芒果过敏")]
    rows = storage.search_memories("银狼", ["芒果过敏"], limit=3)
    assert any("芒果" in r["user_msg"] for r in rows)


def test_g7_prompt_has_rules():
    p = build_prompt("我养了只猫", "好")
    assert "JSON 数组" in p and "不记" in p and "最多 3 条" in p
