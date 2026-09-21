# -*- coding: utf-8 -*-
"""语义记忆层(BGE-M3) —— 批次 2

设计要点:
· BGE-M3 dense 向量(CLS 归一化, 1024 维), 经 transformers AutoModel **直载** ——
  不用 FlagEmbedding(其导入链与共享环境的 torchvision 失配, 2026-09-21 实测);
· 懒加载单例: 首次 encode 才载模型(2.3GB 权重, **CPU 推理**, 不与本地 LLM 抢显存);
· 可用性判定: 模型目录存在 + transformers 可导入, 任一不满足 ⇒ 语义路关闭,
  检索自动回落纯词法 —— 与旧版行为**逐字节一致**(memory_retriever 的降级契约);
· 索引: 每角色一个 sidecar(`data/memories/{persona}_semidx.npz`, ids + dense),
  检索前**增量回填**缺失 id 的向量; 单文件覆盖写(原子替换);
· 隐私: 全本地推理, 记忆文本与向量不出机。
"""
import os
import threading

import numpy as np

import json

from ..utils.path_utils import project_root

_ENV_MODEL = "PURESIS_EMBED_MODEL"
_EMBED_BATCH = 16
_DIM = 1024


def _model_dir():
    return (os.environ.get(_ENV_MODEL)
            or os.path.join(str(project_root()), "models", "bge-m3"))


class SemanticEmbedder:
    """BGE-M3 编码器 —— 懒加载单例"""

    _lock = threading.Lock()
    _instance = None

    def __init__(self, model_dir=None):
        self.model_dir = model_dir or _model_dir()
        self._tokenizer = None
        self._model = None

    @classmethod
    def instance(cls, model_dir=None):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(model_dir)
            return cls._instance

    def available(self) -> bool:
        """权重目录存在才可用; 缺失 ⇒ 调用方回落纯词法(登记的降级契约)"""
        return os.path.isdir(self.model_dir)

    def _ensure_loaded(self):
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            import torch
            from transformers import AutoModel, AutoTokenizer
            self._tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
            self._model = AutoModel.from_pretrained(self.model_dir)
            self._model.to("cpu")
            self._model.eval()
            torch.set_grad_enabled(False)

    def encode(self, texts):
        """→ np.float32 (n, 1024), L2 归一化(BGE-M3 dense = CLS 归一化)"""
        import torch
        self._ensure_loaded()
        chunks = []
        for i in range(0, len(texts), _EMBED_BATCH):
            batch = list(texts[i:i + _EMBED_BATCH])
            enc = self._tokenizer(batch, padding=True, truncation=True,
                                  max_length=512, return_tensors="pt")
            out = self._model(**enc)
            cls = out.last_hidden_state[:, 0]
            cls = torch.nn.functional.normalize(cls, dim=-1)
            chunks.append(cls.cpu().numpy().astype("float32"))
        if not chunks:
            return np.zeros((0, _DIM), "float32")
        return np.concatenate(chunks, axis=0)


class SemanticMemoryIndex:
    """每角色一份向量 sidecar: data/memories/{persona}_semidx.npz (ids + dense)"""

    def __init__(self, persona: str, index_dir: str = None):
        self.persona = persona
        # 索引跟随库的位置(默认 data/memories; 测试库在 tmp 则同侧)
        self.index_dir = index_dir
        self._loaded = False
        self.ids = np.zeros(0, dtype=np.int64)
        self.vecs = np.zeros((0, 0), dtype=np.float32)  # 维度随首个 add 定(假编码器可测)

    @property
    def path(self):
        base = self.index_dir or os.path.join(str(project_root()), "data", "memories")
        return os.path.join(base, f"{self.persona}_semidx.npz")

    def load(self):
        if self._loaded:
            return
        try:
            if os.path.exists(self.path):
                z = np.load(self.path)
                self.ids = z["ids"].astype(np.int64)
                self.vecs = z["vecs"].astype(np.float32)
        except Exception:
            pass
        self._loaded = True

    def known_ids(self) -> set:
        self.load()
        return set(int(i) for i in self.ids)

    def missing(self, all_ids) -> list:
        self.load()
        known = self.known_ids()
        return [i for i in all_ids if i not in known]

    def add(self, ids, vecs):
        self.load()
        new_ids = np.asarray(ids, dtype=np.int64)
        new_vecs = np.asarray(vecs, dtype=np.float32)
        if len(self.ids) == 0 or self.vecs.shape[1] != new_vecs.shape[1]:
            self.ids = new_ids          # 首次填充: 维度由首个 add 决定
            self.vecs = new_vecs
        else:
            self.ids = np.concatenate([self.ids, new_ids])
            self.vecs = np.concatenate([self.vecs, new_vecs])
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            np.savez(f, ids=self.ids, vecs=self.vecs)
        os.replace(tmp, self.path)

    def search(self, qvec, allowed_ids: set, top_k: int):
        """余弦检索(向量已归一化 ⇒ 点积即余弦), 只在仍存在于库的 id 上"""
        self.load()
        if len(self.ids) == 0 or self.vecs.shape[1] == 0:
            return []
        mask = np.array([int(i) in allowed_ids for i in self.ids])
        if not mask.any():
            return []
        ids = self.ids[mask]
        vecs = self.vecs[mask]
        cos = vecs @ qvec
        order = np.argsort(-cos)[:top_k]
        return [(int(ids[i]), float(cos[i])) for i in order]


def ensure_index(storage, persona: str, embedder):
    """增量回填: 库里有而索引没有的 id → 编码补齐(批量)"""
    index = SemanticMemoryIndex(
        persona,
        index_dir=os.path.join(os.path.dirname(str(storage.db_path)), "memories"))
    all_ids = storage.fetch_memory_ids(persona)
    missing = index.missing(all_ids)
    if not missing:
        return index
    rows = storage.fetch_memory_rows(persona, missing)
    by_id = {r["id"]: r for r in rows}
    present = [i for i in missing if i in by_id]
    if present:
        texts = [by_id[i]["user_msg"] + "\n" + by_id[i]["ai_msg"] for i in present]
        vecs = embedder.encode(texts)
        index.add(present, vecs)
    return index


def semantic_search(storage, persona: str, index, qvec, top_k: int):
    """语义路: 余弦 top_k → 拉整行 → [(row, cosine)]"""
    allowed = set(storage.fetch_memory_ids(persona))
    hits = index.search(qvec, allowed, top_k)
    if not hits:
        return []
    rows = storage.fetch_memory_rows(persona, [i for i, _c in hits])
    by_id = {r["id"]: r for r in rows}
    return [(by_id[i], cos) for i, cos in hits if i in by_id]


def entity_boost_candidates(storage, persona: str, query_entities: dict,
                            top_k: int = 15):
    """实体链接候选（批次 4）—— 纯字符串匹配, 零嵌入依赖

    entity_tags 列(建行时写入的 JSON: {"人名": [...], "地名": [...]}) 与查询实体
    求交集, 共享 ≥1 实体的记忆行 → [(row, overlap_n)] 按 overlap 降序。
    查询实体来自 extract_keywords 的 entities 字典(人名/地名/爱好/偏好)。
    """
    ents = []
    for vals in (query_entities or {}).values():
        for e in (vals or []):
            if isinstance(e, str) and len(e) >= 2 and e not in ents:
                ents.append(e)
    if not ents:
        return []
    try:
        with storage._get_connection() as conn:
            cursor = conn.cursor()
            likes = " OR ".join(["entity_tags LIKE ?"] * min(len(ents), 8))
            params = [f"%{e}%" for e in ents[:8]]
            cursor.execute(f"""
                SELECT id, user_msg, ai_msg, emotion, keywords, topics, category,
                       significance, timestamp, proactive_use, sensitivity,
                       evidence_count, entity_tags
                FROM memories
                WHERE persona_id = ? AND ({likes})
                ORDER BY timestamp DESC LIMIT ?
            """, [persona] + params + [top_k * 2])
            out = []
            for row in cursor.fetchall():
                try:
                    tags = json.loads(row[12] or "{}")
                except Exception:
                    tags = {}
                mem_ents = {e for vals2 in tags.values() for e in (vals2 or [])}
                overlap = len(mem_ents & set(ents))
                if overlap >= 1:
                    out.append((
                        {"id": row[0], "user_msg": row[1], "ai_msg": row[2],
                         "emotion": row[3], "keywords": row[4], "topics": row[5],
                         "category": row[6], "significance": row[7],
                         "timestamp": row[8],
                         "proactive_use": row[9] if len(row) > 9 else "yes",
                         "sensitivity": row[10] if len(row) > 10 else 0,
                         "evidence_count": row[11] if len(row) > 11 else 1,
                         "entity_tags": row[12] if len(row) > 12 else "{}"},
                        overlap))
            out.sort(key=lambda x: -x[1])
            return out[:top_k]
    except Exception:
        return []

