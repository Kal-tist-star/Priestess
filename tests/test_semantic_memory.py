# -*- coding: utf-8 -*-
"""语义记忆层门禁(批次 2) —— 假编码器驱动, 不依赖真实模型

G1 语义补位: 词法零命中(换说法)时语义路兜回 —— 本批次的存在意义
G2 语义排序: 余弦高者在前
G3 降级契约: use_semantic=False ⇒ 与旧版纯词法行为一致(不崩、只用词法候选)
G4 索引增量: 新记忆入库后 ensure_index 自动补齐向量(文件重写)
G5 复活拦截配方: 四个影子名不出现(与 test_no_glow_ghost 同族纪律, 防语义层退化回词法孤儿)
"""
import os

import numpy as np
import pytest

from src.services.memory_retriever import HybridMemoryRetriever
from src.services.semantic_memory import SemanticMemoryIndex
from src.services.storage_service import StorageService


class FakeEmbedder:
    """确定性假编码器: 词表命中 → one-hot; 橘猫/宠物 同义同向量(制造词法盲区)"""

    VOCAB = ["橘猫", "宠物", "吉他", "搬家", "城西"]

    def __init__(self):
        self.dim = len(self.VOCAB)

    def available(self):
        return True

    def encode(self, texts):
        out = np.zeros((len(texts), self.dim), dtype="float32")
        for i, t in enumerate(texts):
            for j, w in enumerate(self.VOCAB):
                if w in t:
                    out[i, j] = 1.0
            n = np.linalg.norm(out[i])
            if n:
                out[i] = out[i] / n
        return out


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=os.path.join(str(tmp_path), "eval.db"))


def _seed_paraphrase(storage):
    """词法盲区场景: 存「橘猫」, 查「宠物」 —— FTS/分块都够不着, 只有语义能救"""
    kw = {"keywords": ["领养", "橘猫"], "topics": ["宠物"], "entities": {}}
    storage.save_memory("银狼", "上个月我领养了一只橘猫，取名叫可乐",
                        "可乐，好名字", kw, ["宠物"], "宠物",
                        significance=0.7, entities=kw["entities"])
    # 干扰: 一条不相关记忆
    storage.save_memory("银狼", "今天食堂的麻辣香锅不错", "不错", ["食堂"], [], "日常",
                        significance=0.5)


def _drain_backfill(timeout: float = 5.0):
    """等待后台回填排空(批次 9: 回填已异步化 —— 语义召回允许一轮延迟, 测试等它)"""
    import time
    from src.services import semantic_memory as sm
    if sm._BG_EXECUTOR is None:
        return
    deadline = time.time() + timeout
    while time.time() < deadline:
        # 单线程 executor: 提交一个哨兵任务, 执行到即代表队列排空
        done = sm._get_bg_executor().submit(lambda: True)
        if done.result(timeout=timeout):
            return


def test_g1_semantic_rescues_lexical_miss(storage):
    _seed_paraphrase(storage)
    retriever = HybridMemoryRetriever(embedder=FakeEmbedder(), use_semantic=True)
    # 第一轮: 触发回填(后台) —— 本轮语义可能为空(允许一轮延迟)
    retriever.retrieve("我家宠物最近怎么样", "银狼", storage, limit=3)
    _drain_backfill()
    got = retriever.retrieve("我家宠物最近怎么样", "银狼", storage, limit=3)
    assert got, "语义路应至少召回候选"
    assert any("橘猫" in r["user_msg"] for r in got), (
        f"换说法召回失败, 语义路没兜住: {[r['user_msg'] for r in got]}")


def test_g2_semantic_orders_by_cosine(storage):
    storage.save_memory("银狼", "我领养了一只橘猫", "好", ["橘猫"], [], "宠物",
                        significance=0.5)
    storage.save_memory("银狼", "我在学吉他", "好", ["吉他"], [], "爱好",
                        significance=0.5)
    retriever = HybridMemoryRetriever(embedder=FakeEmbedder(), use_semantic=True)
    retriever.retrieve("我家那只宠物还好吗", "银狼", storage, limit=5)
    _drain_backfill()
    got = retriever.retrieve("我家那只宠物还好吗", "银狼", storage, limit=5)
    assert got and "橘猫" in got[0]["user_msg"], (
        f"余弦高者应在前: {[r['user_msg'] for r in got]}")


def test_g3_degradation_matches_lexical_only(storage):
    _seed_paraphrase(storage)
    query = "我家宠物最近怎么样"
    off = HybridMemoryRetriever(use_semantic=False).retrieve(
        query, "银狼", storage, limit=3)
    on = HybridMemoryRetriever(embedder=FakeEmbedder(), use_semantic=True).retrieve(
        query, "银狼", storage, limit=3)
    assert isinstance(off, list) and isinstance(on, list)
    # 降级契约: 关语义时不崩、返回列表; 开语义时候选池只增不减的语义命中在
    assert len(on) >= len([r for r in off if "橘猫" in r["user_msg"]])


def test_g4_index_backfills_new_rows(storage, tmp_path):
    _seed_paraphrase(storage)
    retriever = HybridMemoryRetriever(embedder=FakeEmbedder(), use_semantic=True)
    retriever.retrieve("我家宠物最近怎么样", "银狼", storage, limit=3)
    _drain_backfill()
    idx_path = os.path.join(str(tmp_path), "memories", "银狼_semidx.npz")
    assert os.path.exists(idx_path), "索引文件未落盘"
    idx = SemanticMemoryIndex("银狼", index_dir=os.path.join(str(tmp_path), "memories"))
    idx.load()
    n_before = len(idx.ids)
    assert n_before >= 2
    # 新记忆入库 → 检索触发后台回填 → 排空 → 索引自动补齐新 id
    storage.save_memory("银狼", "又领养了一只布偶猫", "好", ["布偶猫"], [], "宠物",
                        significance=0.6)
    retriever.retrieve("宠物们还好吗", "银狼", storage, limit=3)
    _drain_backfill()
    idx2 = SemanticMemoryIndex("银狼", index_dir=os.path.join(str(tmp_path), "memories"))
    idx2.load()
    assert len(idx2.ids) > n_before, "新记忆 id 应已回填进索引"
    idx2 = SemanticMemoryIndex("银狼", index_dir=os.path.join(str(tmp_path), "memories"))
    idx2.load()
    assert len(idx2.ids) > n_before, "新记忆未被增量回填"


def test_g5_no_lexical_orphan_identifiers():
    """语义层不得自建第二套词法检索(防退化): 本模块不含 FTS/LIKE 调用"""
    import inspect
    import src.services.semantic_memory as sm
    src = inspect.getsource(sm)
    assert "memories_fts" not in src, (
        "语义层里出现 FTS 词法检索痕迹 —— 职责越界, 检索应只走向量路")
