# -*- coding: utf-8 -*-
"""S8 记忆注入契约 + 三档 门禁（2026-12-10）

变异点（改坏实现，本文件应红）：
  M1 删掉 build_context 里的 MEMORY_CONTRACT
     → test_facts_section_declares_contract 红
  M2 _split_fact_tiers 把 tone_only 并回 mention
     → test_tone_facts_are_not_restated 红
  M3 format_related_memories 去掉契约行
     → test_retrieval_section_declares_contract 红
  M4 去掉 uncertain 分支（age>30 and sig<0.6）
     → test_old_low_significance_is_marked_uncertain 红
"""
from datetime import datetime, timedelta

from src.core.prompt_builder import format_related_memories
from src.services.memory_service import MEMORY_CONTRACT, MemoryService

NOW = datetime(2026, 12, 10, 12, 0, 0)


def _data(**over):
    d = {"total_exchanges": 42, "bond": 50, "facts": [], "preferences": [],
         "history": [], "topics": [], "ai_insights": []}
    d.update(over)
    return d


def _ctx(monkeypatch, data, query=None):
    ms = MemoryService()
    monkeypatch.setattr(ms, "_load", lambda persona: data)
    return ms.build_context("普瑞塞斯", query=query)


def test_facts_section_declares_contract(monkeypatch):
    data = _data(facts=[{"text": "他在学剪辑", "count": 2,
                         "first_seen": "2026-12-01"}])
    out = _ctx(monkeypatch, data)
    assert "你知道的关于他的事" in out
    assert MEMORY_CONTRACT in out


def test_tone_facts_are_not_restated(monkeypatch):
    data = _data(facts=[
        {"text": "他在学剪辑", "count": 3, "first_seen": "2026-12-01"},
        {"text": "袜子洗丢了", "count": 1, "tone_only": True,
         "first_seen": "2026-06-01"},
    ])
    out = _ctx(monkeypatch, data)
    assert "他在学剪辑" in out
    assert "袜子洗丢了" not in out, "tone 档复述了原句 —— 等于编造"
    assert "近日琐事的旧印象" in out


def test_retrieval_section_declares_contract():
    out = format_related_memories([], now=NOW)
    assert out.startswith("## 相关的过往记忆")
    assert MEMORY_CONTRACT in out


def _row(days_old, sig, **over):
    r = {"user_msg": "我最近在玩银河城", "ai_msg": "好玩吗",
         "category": "娱乐", "emotion": "中性", "proactive_use": "yes",
         "significance": sig,
         "timestamp": (NOW - timedelta(days=days_old)).isoformat()}
    r.update(over)
    return r


def test_old_low_significance_is_marked_uncertain():
    out = format_related_memories([_row(90, 0.3)], now=NOW)
    assert "这条没把握" in out


def test_recent_or_important_is_not_marked_uncertain():
    out_new = format_related_memories([_row(1, 0.3)], now=NOW)
    out_hi = format_related_memories([_row(90, 0.9)], now=NOW)
    assert "这条没把握" not in out_new
    assert "这条没把握" not in out_hi


# ── 2026-12-11：注入质量（问题单 Q11 两条）────────────────────────────
_NOISE_QUESTIONS = [
    "我平时吃甜点会配什么饮料",              # 疑问词夹在短语中间
    "帮我看看我的星座今天运势",              # 请求句，无问号
    "我今天提到过一个朋友跟我借钱，我当时说不知道怎么拒绝，你觉得我该借吗",
    "我今天给你出过一个谜语，谜底你猜出来了吗",
    "我今天说过一个关于猫的场景，是在哪儿",  # 时间副词插在主语与动词之间
]
_REAL_FACTS = [
    "我最近在学做饭",
    "我养的那盆绿萝又黄了两片叶子",
]


def test_questions_never_reach_the_facts_section(monkeypatch):
    """问句/请求句不能进「你知道的关于他的事」—— 念出来就是无中生有。

    这五条是 2026-12-11 从真实 `data/memories/大肥鱼.json` 里抓到的实际漏判，
    当时 17 行注入里有 5 行是问句（29%）。
    """
    facts = ([{"text": t, "count": 1, "first_seen": "2026-12-01"}
              for t in _NOISE_QUESTIONS]
             + [{"text": t, "count": 2, "first_seen": "2026-12-01"}
                for t in _REAL_FACTS])
    out = _ctx(monkeypatch, _data(facts=facts))
    for noise in _NOISE_QUESTIONS:
        assert noise not in out, f"问句进了事实段：{noise}"
    for real in _REAL_FACTS:
        assert real in out


def test_duplicate_history_lines_are_injected_once(monkeypatch):
    """同一轮被记两次（重试/双写）时，注入段不许出现两行一模一样的「他: …」。"""
    line = {"user": "电梯停了一层，门开了却没有人进来。",
            "ai": "这我听见了。", "emotion": "中性"}
    other = {"user": "以后闲聊别接梗了。", "ai": "这我听见了。", "emotion": "中性"}
    out = _ctx(monkeypatch, _data(history=[line, other, dict(line)]))
    assert out.count("电梯停了一层") == 1
    assert out.count("以后闲聊别接梗了") == 1


