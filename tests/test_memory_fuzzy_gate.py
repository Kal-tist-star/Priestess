# -*- coding: utf-8 -*-
"""模糊题门禁（2026-10-27）—— "上次那个"也要能想起来

外部参照（v8 记忆工程清单）自曝的短板：换措辞/模糊指代的查询只有 38% 命中，
"纯'上次那个'没给具体词"就漏。本仓的答案是**分两挡各归其主**：

  · fuzzy（有桥词）—— 查询含一个与记忆共享 ≥1 三字片段的 topical 词
    （"端午节那个旅行"、"那个游戏"）。**词法路必须接住**，进基线棘轮。
  · fuzzy_bare（纯指代）—— 查询与记忆零共享片段（"那个小家伙"）。
    词法路物理不可能命中（FTS trigram 无从匹配），归**语义路**兜底，
    用假编码器钉死"同义词层存在"（test_semantic_memory G1 的模糊题版）。

场景集在 scripts/memory_eval_scenarios.json（type=fuzzy / fuzzy_bare），
本文件走**生产检索路径**（eval_memory.evaluate → HybridMemoryRetriever）。

变异方式（应让对应条变红）:
  · 词法排序里去掉关键词/时间因子 → fuzzy 棘轮红
  · 语义路候选池/RRF 融合坏了 → fuzzy_bare 补位红
  · 场景集里删掉 fuzzy 场景 → 本文件按 n 断言红
"""

import importlib.util
import os

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    "eval_memory", os.path.join(ROOT, "scripts", "eval_memory.py"))
eval_memory = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_memory)


def _load_fuzzy(ftype):
    data = eval_memory.load_scenarios()
    scenarios = [s for s in data.get("scenarios", []) if s.get("type") == ftype]
    assert scenarios, f"场景集里 type={ftype} 的场景被删光了"
    return {"persona": data.get("persona", "银狼"),
            "distractors": data.get("distractors", []),
            "scenarios": scenarios}


# ── fuzzy（桥词）：词法路棘轮 ────────────────────────────────


def test_fuzzy_lexical_ratchet(tmp_path):
    """词法路必须接住带桥词的模糊题：全命中 + MRR 棘轮 0.6。"""
    storage = eval_memory.StorageService(
        db_path=os.path.join(str(tmp_path), "fuzzy.db"))
    data = _load_fuzzy("fuzzy")
    eval_memory.seed_storage(storage, data)
    results, aggregates = eval_memory.evaluate(storage, data, limit=3)
    fuzzy = aggregates["by_type"]["fuzzy"]
    assert fuzzy["n"] == 4, "桥词模糊题应有 4 条"
    assert fuzzy["hit3"] == 4, \
        f"词法路必须全接住: {[(r['id'], r['rank']) for r in results]}"
    assert fuzzy["mrr"] >= 0.6, f"MRR 棘轮 0.6，实际 {fuzzy['mrr']}"


# ── fuzzy_bare（纯指代）：语义路补位 ─────────────────────────


class _SynonymEmbedder:
    """同义词组假编码器：同组词共享一个维度（仓里 G1 配方的模糊题版）。

    组映射刻意是"同概念不同词"：仓鼠/宠物/小家伙 —— 词法零重叠，
    语义一维同向。生产里这件事由 BGE-M3 做，这里用假编码器钉住
    **检索器的语义路会兜住它**这个契约。
    """

    GROUPS = [["仓鼠", "宠物", "小家伙"], ["帐篷", "露营", "借出"]]

    def __init__(self):
        self.dim = len(self.GROUPS)

    def available(self):
        return True

    def encode(self, texts):
        out = np.zeros((len(texts), self.dim), dtype="float32")
        for i, t in enumerate(texts):
            for j, group in enumerate(self.GROUPS):
                if any(w in t for w in group):
                    out[i, j] = 1.0
            n = np.linalg.norm(out[i])
            if n:
                out[i] = out[i] / n
        return out


def test_fuzzy_bare_lexical_misses_is_expected(tmp_path):
    """反证半边：纯指代查询在词法路**理应**落空（trigram 无从匹配）。
    这条红 = 词法路突然能命中了（或场景被改坏了），语义补位的前提变了。"""
    storage = eval_memory.StorageService(
        db_path=os.path.join(str(tmp_path), "bare_lex.db"))
    data = _load_fuzzy("fuzzy_bare")
    eval_memory.seed_storage(storage, data)
    results, _ = eval_memory.evaluate(storage, data, limit=3)
    # 2026-12-10 改口径：原来要求「纯指代词法路必须一条都不中」。单字兜底
    # 上线后 "我借出去的那个东西" 里的「借」是实词，词法确实能捞到帐篷那条 ——
    # 这是**对的召回**，不该假装它瞎。这里守住的是别把整库捞上来：
    # 两条纯指代场景里最多命中一条。
    hits = [r["id"] for r in results if r["rank"] is not None]
    assert len(hits) <= 1, f"纯指代被词法捞到多条（说明单字兜底过宽）: {hits}"


def test_fuzzy_bare_rescued_by_semantic_path(tmp_path):
    """语义补位半边：同一条纯指代查询，接上语义路后必须 rank 1。"""
    storage = eval_memory.StorageService(
        db_path=os.path.join(str(tmp_path), "bare_sem.db"))
    data = _load_fuzzy("fuzzy_bare")
    eval_memory.seed_storage(storage, data)
    # 批次 9 快慢拆分：新库的向量回填走后台、"语义路允许一轮延迟" ——
    # 门禁没有下一轮，这里同步把索引建齐（ensure_index 的本职）。
    from src.services.semantic_memory import ensure_index
    ensure_index(storage, data.get("persona", "银狼"), _SynonymEmbedder())
    retriever = eval_memory.HybridMemoryRetriever(
        embedder=_SynonymEmbedder(), use_semantic=True)
    results, _ = eval_memory.evaluate(storage, data, limit=3, retriever=retriever)
    misses = [(r["id"], r["rank"]) for r in results if r["rank"] != 1]
    assert not misses, f"语义路应把纯指代捞到第 1 位: {misses}"
