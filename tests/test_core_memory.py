# -*- coding: utf-8 -*-
"""自编辑 core memory 门禁测试(G1-G8)"""
import asyncio
import json
import os
import types

import pytest

from src.services.core_memory import (
    BLOCKS, _MAX_LINE_LEN, _MAX_LINES,
    build_prompt, parse_ops, apply_ops, get_blocks_text,
    CoreMemoryBlocks, maybe_apply_edits,
)
from src.services.fact_extractor import fingerprint


class FakeAPI:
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


def test_g1_parse_ops_robust():
    fenced = '```json\n[{"op": "append", "block": "human", "text": "他对芒果过敏"}]\n```'
    assert parse_ops(fenced) == [{"op": "append", "block": "human", "text": "他对芒果过敏"}]
    assert parse_ops('前言 [{"op": "append", "block": "self", "text": "我们聊得很顺"}] 后语') == [
        {"op": "append", "block": "self", "text": "我们聊得很顺"}]
    assert parse_ops("[]") == []
    assert parse_ops("") == []
    assert parse_ops("模型胡言乱语，没有数组") == []
    assert parse_ops("不是 JSON [ 的") == []


def test_g2_parse_ops_validates_structure():
    bad = json.dumps([
        {"op": "delete", "block": "human", "text": "x"},                      # 非法 op
        {"op": "append", "block": "world", "text": "x"},                      # 非法块
        {"op": "append", "block": "human", "text": ""},                       # append 空文本
        {"op": "append", "block": "human", "text": 123},                      # 非 str
        {"op": "append", "block": "human", "text": "超" * 90},                # 超长
        {"op": "replace", "block": "human", "text": "新"},                    # 缺 old
        {"op": "replace", "block": "human", "old": "", "text": "新"},         # old 空
        {"op": "replace", "block": "human", "old": "旧行", "text": "超" * 90},  # 新行超长
        {"op": "append", "block": "human", "text": "合法条目一二三四五"},
        "not a dict",
    ], ensure_ascii=False)
    ops = parse_ops(bad)
    assert ops == [{"op": "append", "block": "human", "text": "合法条目一二三四五"}]
    # replace 允许 text 为空(=删行)
    assert parse_ops('[{"op": "replace", "block": "human", "old": "旧行", "text": ""}])') == [
        {"op": "replace", "block": "human", "old": "旧行", "text": ""}]
    # 超过 _MAX_OPS 条裁剪
    many = json.dumps([{"op": "append", "block": "human", "text": f"条目{i}号认知"} for i in range(6)],
                      ensure_ascii=False)
    assert len(parse_ops(many)) == 3


def test_g3_apply_append_rules():
    blocks = {"human": [], "self": []}
    # 正常追加
    new, applied, audit = apply_ops(blocks, [
        {"op": "append", "block": "human", "text": "他对芒果过敏"},
        {"op": "append", "block": "self", "text": "我们最近聊游戏比较多"},
    ])
    assert new["human"] == ["他对芒果过敏"] and new["self"] == ["我们最近聊游戏比较多"]
    assert len(applied) == 2
    # 重复指纹拒(标点差异视为同一条)
    new2, applied2, _ = apply_ops(new, [{"op": "append", "block": "human", "text": "他对芒果过敏！"}])
    assert applied2 == [] and new2["human"] == ["他对芒果过敏"]
    # 原始 blocks 不被就地修改
    assert blocks["human"] == []
    # 块满拒收
    full = {"human": [f"认知{i}号一二三四五六七八九十" for i in range(_MAX_LINES)], "self": []}
    new3, applied3, audit3 = apply_ops(full, [{"op": "append", "block": "human", "text": "新认知一行"}])
    assert applied3 == [] and len(new3["human"]) == _MAX_LINES
    assert any("SKIP" in a for a in audit3)


def test_g4_apply_replace_rules():
    blocks = {"human": ["他住在杭州", "他对芒果过敏"], "self": []}
    # 命中替换
    new, applied, audit = apply_ops(blocks, [
        {"op": "replace", "block": "human", "old": "他住在杭州", "text": "他住在上海"}])
    assert new["human"] == ["他住在上海", "他对芒果过敏"] and len(applied) == 1
    # old 未命中拒(防幻觉)
    new2, applied2, audit2 = apply_ops(blocks, [
        {"op": "replace", "block": "human", "old": "他住在北京", "text": "他住在广州"}])
    assert applied2 == [] and new2["human"] == blocks["human"]
    assert any("SKIP" in a for a in audit2)
    # text 为空 = 删行
    new3, applied3, audit3 = apply_ops(blocks, [
        {"op": "replace", "block": "human", "old": "他对芒果过敏", "text": ""}])
    assert new3["human"] == ["他住在杭州"] and len(applied3) == 1
    assert any("删行" in a for a in audit3)
    # 新行与块内其他行重复指纹拒
    new4, applied4, _ = apply_ops(blocks, [
        {"op": "replace", "block": "human", "old": "他住在杭州", "text": "他对芒果过敏！"}])
    assert applied4 == [] and new4["human"] == blocks["human"]


def test_g5_injection_text_and_empty():
    assert get_blocks_text({"human": [], "self": []}) == ""
    assert get_blocks_text({}) == ""
    text = get_blocks_text({"human": ["他对芒果过敏"], "self": ["我们聊得投机"]})
    assert "## 你对他的认知（你自己维护）" in text
    assert "- 他对芒果过敏" in text
    assert "## 你对这段关系的认知（你自己维护）" in text
    assert "- 我们聊得投机" in text
    # 单块有内容时另一块不出段
    text2 = get_blocks_text({"human": ["一行"], "self": []})
    assert text2.count("## ") == 1


def test_g6_persistence_roundtrip(tmp_path):
    p = tmp_path / "银狼_core_blocks.json"
    cm = CoreMemoryBlocks("银狼", path=p)
    assert cm.blocks == {"human": [], "self": []}
    applied, audit = cm.apply_and_save([
        {"op": "append", "block": "human", "text": "他对芒果过敏"},
        {"op": "append", "block": "self", "text": "关系升温中"},
    ])
    assert len(applied) == 2
    assert p.exists(), "apply_and_save 应落盘"
    cm2 = CoreMemoryBlocks("银狼", path=p)
    assert cm2.blocks["human"] == ["他对芒果过敏"]
    assert cm2.blocks["self"] == ["关系升温中"]
    # 注入文本可从新实例取
    assert "芒果" in cm2.get_blocks_text()
    # 损坏 JSON → 防御性回落空块
    p.write_text("{broken json", encoding="utf-8")
    cm3 = CoreMemoryBlocks("银狼", path=p)
    assert cm3.blocks == {"human": [], "self": []}


def test_g7_orchestration_cooldown_and_silence(tmp_path):
    bp = tmp_path / "银狼_core_blocks.json"
    ap = tmp_path / "audit.md"
    # 冷却: 非 _INTERVAL 倍数轮次直接不调 LLM
    api = FakeAPI(response='[{"op": "append", "block": "human", "text": "他对芒果过敏"}]')
    out = asyncio.run(maybe_apply_edits(api, FakePM(), "银狼", "我吃芒果起疹子", "少碰芒果",
                                        exchange_count=4, blocks_path=bp, audit_path=ap))
    assert out == [] and api.calls == [], "非倍数轮不应触发 LLM"
    assert not bp.exists(), "冷却轮不应落盘"
    out2 = asyncio.run(maybe_apply_edits(api, FakePM(), "银狼", "我吃芒果起疹子", "少碰芒果",
                                         exchange_count=None, blocks_path=bp, audit_path=ap))
    assert out2 == []
    # 倍数轮触发
    out3 = asyncio.run(maybe_apply_edits(api, FakePM(), "银狼", "我吃芒果起疹子", "少碰芒果",
                                         exchange_count=5, blocks_path=bp, audit_path=ap))
    assert len(out3) == 1
    assert len(api.calls) == 1
    assert api.calls[0][1] == "你是记忆编辑助手。只输出 JSON 数组，不输出任何其他内容。"
    assert api.calls[0][2] == 0.1
    # 落盘可读回 + 审计留痕
    assert bp.exists()
    cm = CoreMemoryBlocks("银狼", path=bp)
    assert cm.blocks["human"] == ["他对芒果过敏"]
    assert ap.exists() and "他对芒果过敏" in ap.read_text(encoding="utf-8")
    # LLM 失败静默
    api_bad = FakeAPI(error=True)
    out4 = asyncio.run(maybe_apply_edits(api_bad, FakePM(), "银狼", "x", "y",
                                         exchange_count=5, blocks_path=bp, audit_path=ap))
    assert out4 == []
    # 解析为空静默: 不落盘不改审计
    api_empty = FakeAPI(response="模型胡言乱语没有数组")
    out5 = asyncio.run(maybe_apply_edits(api_empty, FakePM(), "银狼", "x", "y",
                                         exchange_count=5, blocks_path=bp, audit_path=ap))
    assert out5 == []
    assert cm.blocks == CoreMemoryBlocks("银狼", path=bp).blocks


def test_g8_prompt_carries_blocks_and_rules():
    blocks = {"human": ["他对芒果过敏"], "self": []}
    p = build_prompt(blocks, "我吃芒果起疹子", "以后别吃")
    assert "JSON 数组" in p
    assert '"human"' in p and '"self"' in p
    assert "- 他对芒果过敏" in p
    assert "用户: 我吃芒果起疹子" in p
    assert "你: 以后别吃" in p
    # 空块提示
    p2 = build_prompt({"human": [], "self": []}, "a", "b")
    assert "（空" in p2
