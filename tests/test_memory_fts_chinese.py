# -*- coding: utf-8 -*-
"""FTS 2 字词召回门禁（2026-10-24）

背景：memories_fts 用 trigram 分词器，最小匹配单位 3 个字符 ——
中文双字词（「游戏」「代码」「好难」）放进 MATCH 恒返回 0 条，不报错、白跑。
实测记忆关键词里 2 字纯中文占 23%。

更隐蔽的一层：路径3 的 LIKE 兜底原先只写 `if not scored:`，
即"整轮全空"才兜。一旦本轮有 ≥3 字的词命中，scored 非空 →
2 字词那一路被整体跳过，对应记忆直接消失（不是排序靠后，是查不到）。
"""
import pytest

from src.services.storage_service import StorageService


@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "fts.db"))


def _seed(storage, user_msg, keywords, ai_msg="嗯"):
    storage.save_memory(
        persona_id="银狼", user_msg=user_msg, ai_msg=ai_msg,
        keywords=keywords, topics=[], category="日常",
        emotion="", significance=0.8, entities={},
    )


def _msgs(rows):
    return sorted(r.get("user_msg", "") for r in rows)


# ── G1: 2 字词单独查必须能查到（trigram 不中 → LIKE 兜底要接住）────────
def test_g1_two_char_keyword_is_recallable(storage):
    _seed(storage, "这段代码写得真费劲", ["代码"])
    rows = storage.search_memories("银狼", ["代码"], limit=10)
    assert [m for m in _msgs(rows) if "代码" in m], "2 字词「代码」查不到自己的记忆"


# ── G2: 混合查询里 2 字词不得被 3 字词的命中吃掉（本修的核心）──────
def test_g2_two_char_not_swallowed_by_three_char_hit(storage):
    """「打游戏」(3字, FTS 能中) + 「代码」(2字, FTS 不中) 一起查，两条都要在。

    这就是把 `if not scored` 改坏成原样时唯一会红的断言：
    原实现返回 1 条（只有「打游戏」那条），修复后返回 2 条。
    """
    _seed(storage, "周末一直在打游戏很爽", ["打游戏"])
    _seed(storage, "这段代码写得真费劲", ["代码"])

    rows = storage.search_memories("银狼", ["打游戏", "代码"], limit=50)
    got = _msgs(rows)
    assert any("打游戏" in m for m in got), "3 字词的记忆丢了"
    assert any("代码" in m for m in got), "2 字词的记忆被 3 字词的命中吃掉了"


# ── G3: 2 字词不能进 MATCH（进了也白跑，还会误导人）────────────────
def test_g3_short_terms_never_enter_fts_query():
    """源码级：fts_terms 的收集条件必须是 >=3 字。"""
    import inspect
    from src.services import storage_memory

    src = inspect.getsource(storage_memory.StorageMemoryMixin.search_memories)
    assert "len(safe_kw) >= 3" in src, "2 字词又被塞进 FTS MATCH 了"


# ── G4: 兜底触发条件不能被"有结果就跳过"绑死 ──────────────────────
def test_g4_like_fallback_not_gated_on_empty_scored():
    """源码级：路径3 的开关不能只剩 `if not scored`。"""
    import inspect
    from src.services import storage_memory

    src = inspect.getsource(storage_memory.StorageMemoryMixin.search_memories)
    assert "if not scored:" not in src, (
        "LIKE 兜底又回到「整轮全空才兜」—— 混合查询会丢 2 字词"
    )
    assert "needs_like_fallback" in src


# ── G6: 1 字词也必须能召回（原先两边都不收，静默丢失）─────────────
def test_g6_single_char_keyword_is_recallable(storage):
    """"吃"/"累" 这类单字词：FTS(≥3) 不收，short_terms 若只收 ==2 也不收。

    2026-10-24 实测：库里 2514 个关键词片段有 7 个是单字（"吃"/"累"），
    而单字恰恰是最该搜得到的那类。修前这条会红（返回 0 条）。
    """
    _seed(storage, "她今天特别累，一整天没吃东西", ["累", "吃"])

    for word in ("累", "吃"):
        rows = storage.search_memories("银狼", [word], limit=10)
        got = _msgs(rows)
        assert any(word in m for m in got), f"单字词「{word}」查不到自己的记忆"


# ── G7: 单字词不得被塞进 FTS MATCH ───────────────────────────────
def test_g7_single_char_never_enters_fts(storage):
    """1 字词进 MATCH 同样恒不命中；它只能走 LIKE。"""
    import inspect
    from src.services import storage_memory

    src = inspect.getsource(storage_memory.StorageMemoryMixin.search_memories)
    assert "elif safe_kw:" in src, (
        "短词分流又只认 ==2 了 —— 1 字词会两边都不进，静默丢失"
    )

# ── G8: 单字 + 三字混合 —— 单字那一路不能被 FTS 命中吃掉（行为级）──
def test_g8_single_char_not_swallowed_by_long_hit(storage):
    """「打游戏」(3字, FTS 命中) + 「累」(1字) 一起查，两条都要在。

    这是 G7 的行为级版本：G7 只查源码里有没有 `elif safe_kw:`，把条件改回
    `== 2` 时它红。但更本质的是行为 —— 1 字词若没进 short_terms，
    `needs_like_fallback` 在"已有 FTS 命中"时就是 False，兜底不跑，
    单字词那条记忆直接消失。修前实测：只返回「打游戏」那条。
    """
    _seed(storage, "周末一直在打游戏很爽", ["打游戏"])
    _seed(storage, "她今天特别累", ["累"])

    rows = storage.search_memories("银狼", ["打游戏", "累"], limit=50)
    got = _msgs(rows)
    assert any("打游戏" in m for m in got), "3 字词的记忆丢了"
    assert any("特别累" in m for m in got), "1 字词的记忆被 3 字词的命中吃掉了"


# ── G5: 纯 3 字+ 查询不应白跑一遍 LIKE（性能回归防护）─────────────
def test_g5_all_long_keywords_do_not_trigger_like(storage, monkeypatch):
    """全部关键词都 ≥3 字且 FTS 有命中时，不该再多打一趟 LIKE。"""
    _seed(storage, "周末一直在打游戏很爽", ["打游戏"])

    like_sqls = []
    real_get_conn = storage._get_connection

    class _CursorProxy:
        def __init__(self, cur):
            self._cur = cur

        def __getattr__(self, name):
            return getattr(self._cur, name)

        def execute(self, sql, *a, **k):
            if "keywords LIKE" in sql:
                like_sqls.append(sql)
            return self._cur.execute(sql, *a, **k)

    class _ConnProxy:
        """sqlite3.Connection 的 cursor 属性只读，只能包一层。"""

        def __init__(self, conn):
            self._conn = conn

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def cursor(self):
            return _CursorProxy(self._conn.cursor())

    import contextlib

    @contextlib.contextmanager
    def _spy_conn():
        with real_get_conn() as conn:
            yield _ConnProxy(conn)

    monkeypatch.setattr(storage, "_get_connection", _spy_conn)

    rows = storage.search_memories("银狼", ["打游戏"], limit=10)
    assert rows, "3 字词本该命中的查询没结果"
    # 2026-12-10 改口径：原来要求「纯长词查询一趟 LIKE 都不许跑」，目的是省一趟
    # 全表扫。但 FTS 命中的可能只是**提问本身**（库里存着「我说过我脚怎么了来着？」
    # 这类用户原话），答案那条（"脚底磨了个泡"）反而因为 scored 非空被跳过 ——
    # 8 道离线召回题里「脚」就是这么卡的。现在保召回，允许补一趟 LIKE；
    # 这里守住的是「只补一趟、不重复」和「SQL 必须带 LIMIT」。
    assert len(like_sqls) <= 1, f"LIKE 兜底重复跑了 {len(like_sqls)} 趟：{like_sqls}"
    if like_sqls:
        assert "LIMIT" in like_sqls[0].upper(), "LIKE 兜底缺 LIMIT，大库会全表拖死"
