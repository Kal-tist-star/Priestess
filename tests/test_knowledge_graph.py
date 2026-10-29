"""知识图谱数据层门禁（`src/services/knowledge_graph.py`）。

为什么这批断言长这样：这张图是**批次 5 的验收面板**，它的读数错一次，
「关系在生长」这个判断就跟着错。所以重点不在画得好看，而在三件事：
①脏数据不能把图炸掉（库里确实有整句塞进实体槽的数据）；
②共现/跨人设的边语义不能漂（跨人设边是批次 5 唯一的观测物）；
③布局必须确定（同样的库给同样的图，否则两次截图没法比）。
"""

from __future__ import annotations

import sqlite3

import pytest

from src.services import knowledge_graph as kg


def _make_db(path, rows):
    """建一个最小 memories 表并塞入 rows。

    rows 的每项：(persona, user_msg, significance, used_count, entity_tags)
    建表语句照抄 `storage_service.py:107` 的现行字段，只留下本模块用到的。
    """
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE memories ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " persona_id TEXT NOT NULL, user_msg TEXT NOT NULL, ai_msg TEXT NOT NULL DEFAULT '',"
        " keywords TEXT NOT NULL DEFAULT '', category TEXT DEFAULT '日常', emotion TEXT,"
        " significance REAL DEFAULT 0.5, timestamp TIMESTAMP NOT NULL, session_id TEXT,"
        " last_recalled TIMESTAMP, recall_count INTEGER DEFAULT 0, used_count INTEGER DEFAULT 0,"
        " proactive_use TEXT DEFAULT 'yes', sensitivity INTEGER DEFAULT 0,"
        " evidence_count INTEGER DEFAULT 1, entity_tags TEXT DEFAULT '{}')"
    )
    for persona, user_msg, sig, used, tags in rows:
        conn.execute(
            "INSERT INTO memories (persona_id, user_msg, ai_msg, keywords, significance,"
            " timestamp, used_count, entity_tags) VALUES (?,?,'','',?,?,?,?)",
            (persona, user_msg, sig, "2026-10-29T10:00:00", used, tags),
        )
    conn.commit()
    conn.close()
    return path


# ---------------------------------------------------------------- 解析


@pytest.mark.parametrize("raw", [
    None, "", "   ", "{}", "[]", "null", "None", "not json at all",
    "[1,2,3]", '"a string"', "123",
])
def test_parse_entity_tags_tolerates_garbage(raw):
    """任何坏形态都返回空 dict，绝不抛 —— 一条脏记忆不许炸整张图。"""
    assert kg.parse_entity_tags(raw) == {}


def test_parse_entity_tags_accepts_str_value_and_dedupes():
    """value 是字符串（历史数据里出现过）、类别内重复 → 都收敛成一个。"""
    parsed = kg.parse_entity_tags('{"人名": "银狼", "爱好": ["吉他", "吉他", " 吉他 "]}')
    assert parsed["人名"] == ["银狼"]
    assert parsed["爱好"] == ["吉他"]


def test_over_long_entity_is_dropped(tmp_path):
    """超长"实体"是一句话，不是实体 —— 建节点就糊，必须丢。"""
    long_text = "到一手很妙的重构" * 4
    assert len(long_text) > kg.MAX_ENTITY_LEN
    assert kg.parse_entity_tags('{"爱好": ["%s"]}' % long_text) == {}


# ---------------------------------------------------------------- 组装


def test_cooccurrence_edges_accumulate(tmp_path):
    """同一条记忆里的实体两两连边，跨记忆共享则权重累加。"""
    db = _make_db(tmp_path / "g.db", [
        ("银狼", "我和主人玩吉他", 0.8, 0, '{"爱好": ["吉他", "游戏"]}'),
        ("银狼", "又在打游戏", 0.6, 0, '{"爱好": ["游戏", "吉他"]}'),
    ])
    data = kg.build_graph(db)
    edge = {(e.a, e.b): e for e in data.edges if e.kind == kg.EDGE_COOC}
    key = tuple(sorted([kg.entity_key("吉他"), kg.entity_key("游戏")]))
    assert key in edge
    assert edge[key].weight == 2


def test_cross_persona_edge_is_marked(tmp_path):
    """A 的记忆里提到 B 的名字 → 这条边必须是 cross（批次 5 的验收物）。"""
    db = _make_db(tmp_path / "g.db", [
        ("普瑞赛斯", "银狼那家伙又在打游戏", 0.9, 0, '{"人名": ["银狼"]}'),
        ("银狼", "主人今天没来", 0.5, 0, "{}"),
    ])
    data = kg.build_graph(db, personas=["普瑞赛斯"], all_personas=["普瑞赛斯", "银狼"])
    crosses = [e for e in data.edges if e.kind == kg.EDGE_CROSS]
    assert crosses, "跨人设边消失了 —— 批次 5 就没法验收了"
    assert any(
        {e.a, e.b} == {kg.core_key("普瑞赛斯"), kg.entity_key("银狼")}
        for e in crosses
    )
    assert data.stats["cross_edges"] >= 1
    assert "普瑞赛斯→银狼" in data.stats["cross_personas"]


def test_same_persona_name_is_not_cross(tmp_path):
    """提到自己的名字不算跨人设 —— 否则每张图都自带一条假 cross。"""
    db = _make_db(tmp_path / "g.db", [
        ("银狼", "我是银狼", 0.5, 0, '{"人名": ["银狼"]}'),
    ])
    data = kg.build_graph(db, personas=["银狼"], all_personas=["银狼"])
    assert not [e for e in data.edges if e.kind == kg.EDGE_CROSS]


def test_used_count_lifts_memory_weight(tmp_path):
    """真被用上的记忆更亮（used_count）—— backlog「按需点亮」那一条。"""
    db = _make_db(tmp_path / "g.db", [
        ("银狼", "从没用过", 0.5, 0, "{}"),
        ("银狼", "被用上五次", 0.5, 5, "{}"),
    ])
    data = kg.build_graph(db)
    cold = data.node(kg.memory_key(1))
    hot = data.node(kg.memory_key(2))
    assert cold and hot
    assert hot.weight > cold.weight
    assert data.stats["used_memories"] == 1


def test_persona_filter_limits_scope(tmp_path):
    """只选一个运行时，别的人设的记忆不进图。"""
    db = _make_db(tmp_path / "g.db", [
        ("银狼", "银狼的记忆", 0.5, 0, "{}"),
        ("普瑞赛斯", "普瑞赛斯的记忆", 0.5, 0, "{}"),
    ])
    data = kg.build_graph(db, personas=["银狼"])
    assert data.personas == ["银狼"]
    assert data.stats["memories"] == 1
    assert all(n.persona == "银狼" for n in data.nodes)


def test_memory_detail_carries_text(tmp_path):
    """点节点要能看到记忆原文 —— 详情里必须带 user_msg。"""
    db = _make_db(tmp_path / "g.db", [("银狼", "主人的猫叫团子", 0.7, 0, "{}")])
    data = kg.build_graph(db)
    node = data.node(kg.memory_key(1))
    assert node is not None
    assert "主人的猫叫团子" in node.detail


# ---------------------------------------------------------------- 布局


def test_layout_is_deterministic_and_bounded(tmp_path):
    """同库同尺寸 → 同样的坐标，且全部落在画布内。

    确定性是**门禁**不是洁癖：布局随机，两次跑的截图就没法对比，
    「节点长出来了没有」这个验收动作就退化成肉眼碰运气。
    """
    rows = [("银狼", f"记忆{i}", 0.5 + i * 0.03, 0,
             '{"爱好": ["吉他", "游戏"]}' if i % 2 else '{"人名": ["主人"]}')
            for i in range(12)]
    db = _make_db(tmp_path / "g.db", rows)
    data = kg.build_graph(db)

    a = kg.layout(data, 800, 600, iterations=40)
    b = kg.layout(data, 800, 600, iterations=40)
    assert a == b
    assert len(a) == len(data.nodes)
    for x, y in a.values():
        assert 0 <= x <= 800
        assert 0 <= y <= 600


def test_layout_single_core_is_centered(tmp_path):
    """单个核心球钉在正中 —— 参照图「中央一颗核心光球」的形态。"""
    db = _make_db(tmp_path / "g.db", [("银狼", "记忆", 0.5, 0, "{}")])
    data = kg.build_graph(db)
    pos = kg.layout(data, 400, 400, iterations=20)
    x, y = pos[kg.core_key("银狼")]
    assert 150 < x < 250 and 150 < y < 250


def test_layout_handles_empty_and_single(tmp_path):
    """空图与单点不许除零。"""
    db = _make_db(tmp_path / "g.db", [])
    data = kg.build_graph(db)
    assert kg.layout(data, 100, 100) == {}

    db2 = _make_db(tmp_path / "g2.db", [("银狼", "唯一一条", 0.5, 0, "{}")])
    data2 = kg.build_graph(db2)
    data2.nodes = [n for n in data2.nodes if n.kind == kg.KIND_CORE]
    assert kg.layout(data2, 100, 100) == {kg.core_key("银狼"): (50.0, 50.0)}


# ---------------------------------------------------------------- 只读


def test_open_readonly_creates_no_files(tmp_path):
    """只读打开不建 -wal/-shm —— 面板不许在记忆库旁边留垃圾。"""
    db = _make_db(tmp_path / "g.db", [("银狼", "记忆", 0.5, 0, "{}")])
    before = sorted(p.name for p in tmp_path.iterdir())
    kg.build_graph(db)
    after = sorted(p.name for p in tmp_path.iterdir())
    assert before == after


def test_missing_db_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        kg.build_graph(tmp_path / "nope.db")
