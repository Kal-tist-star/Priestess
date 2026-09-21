# -*- coding: utf-8 -*-
"""记忆评估回路 自检门禁(批次 1)

评 harness 本身的牙口: 场景 seeding / 生产路径检索 / 判定逻辑 三者任一坏掉,
本门禁先红 —— 防止"评估工具坏了还出报告"的假基线。
场景: 用一个**词法必然命中**的哨兵场景(查询与存储共享独特词「北极星望远镜」)
+ 一个干净库场景(全 miss 不崩) + 结构断言。
变异抓手: 若 marker 匹配或 seeding 被改坏, 哨兵 miss ⇒ 红。
"""
import importlib.util
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    "eval_memory", os.path.join(ROOT, "scripts", "eval_memory.py"))
eval_memory = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(eval_memory)


def test_harness_sanity_scenario_hits(tmp_path):
    """哨兵场景必须命中: 查询与记忆共享独特词 ⇒ 词法检索必然召回"""
    data = {
        "persona": "银狼",
        "distractors": [],
        "scenarios": [
            {"id": "sanity", "type": "single_hop",
             "stores": [{"user": "我把私房钱藏在北极星望远镜的盒子里",
                         "ai": "这个藏宝点很冷门", "sig": 0.9,
                         "days_ago": 5, "emotion": ""}],
             "query": "我那个北极星望远镜的盒子是干嘛用的",
             "expect": {"markers": ["北极星望远镜"], "require_all": False,
                        "top_k": 3}},
            {"id": "empty", "type": "single_hop",
             "stores": [{"user": "我今天只是路过便利店买了瓶水",
                         "ai": "嗯", "sig": 0.3, "days_ago": 1, "emotion": ""}],
             "query": "我上次说要去月球旅行是哪天",
             "expect": {"markers": ["月球旅行"], "require_all": False,
                        "top_k": 3}},
        ],
    }
    storage = eval_memory.StorageService(
        db_path=os.path.join(str(tmp_path), "eval.db"))
    eval_memory.seed_storage(storage, data)
    results, aggregates = eval_memory.evaluate(storage, data, limit=3)

    by_id = {r["id"]: r for r in results}
    assert by_id["sanity"]["pass"], f"哨兵场景未命中: {by_id['sanity']}"
    assert not by_id["empty"]["pass"], "空场景应不命中(判据方向校验)"
    assert aggregates["overall"]["n"] == 2
    assert "by_type" in aggregates


def test_harness_seed_backdates_timestamps(tmp_path):
    """时序回拨必须生效: days_ago=40 的记忆 timestamp 应是 40 天前(供时序场景用)"""
    data = {
        "persona": "银狼",
        "distractors": [],
        "scenarios": [
            {"id": "aged", "type": "temporal",
             "stores": [{"user": "四十天前的旧账条目",
                         "ai": "旧", "sig": 0.5, "days_ago": 40,
                         "emotion": ""}],
             "query": "无关查询", "expect": {"markers": ["旧账"],
                                             "require_all": False, "top_k": 3}},
        ],
    }
    storage = eval_memory.StorageService(
        db_path=os.path.join(str(tmp_path), "eval.db"))
    eval_memory.seed_storage(storage, data)
    import sqlite3
    from datetime import datetime as _dt
    conn = sqlite3.connect(storage.db_path)
    try:
        row = conn.execute(
            "SELECT timestamp FROM memories WHERE user_msg LIKE '%四十天前%'"
        ).fetchone()
    finally:
        conn.close()
    assert row, "条目未入库"
    age = (_dt.now() - _dt.fromisoformat(row[0])).days
    assert age >= 39, f"回拨未生效: ts={row[0]}"
