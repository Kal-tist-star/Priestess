# -*- coding: utf-8 -*-
"""信息摄入门禁（批次 6a，2026-10-25）

守的命题：**她今天真的在看东西** —— OpenBiliClaw 素材进库 → prompt 有界段
出场 → 不可用时绝不拖聊天。

变异方式（应让对应条变红）：
  I-1: run_intake 对 provider 异常不吞（抛出）
  I-2: 素材库滚动裁剪失效
  I-3: intake prompt 段降级成 p2
  I-4: prompt_context 的观测件纪律失效（空库也产段/读挂了抛出）
"""

import asyncio
import inspect

import pytest

from src.services import content_intake as ci
from src.services.content_intake import (OpenBiliClawProvider, run_intake,
                                         top_items)


@pytest.fixture()
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "_DIR", tmp_path)
    return tmp_path


class _FakeProvider:
    def __init__(self, items=None, available=True, boom=False):
        self._items = items or []
        self._available = available
        self._boom = boom

    def available(self):
        return self._available

    def fetch(self, limit=3):
        if self._boom:
            raise RuntimeError("boom")
        return self._items[:limit]


def _item(title):
    return {"ts": "2026-10-25 10:00", "source": "bilibili",
            "title": title, "summary": "摘要", "url": "https://b23.tv/x"}


# ── I-1: run_intake 的三条纪律 ─────────────────────────────────────

def test_i1_unavailable_provider_is_a_silent_noop(store_dir):
    got = run_intake(["银狼"], _FakeProvider(available=False))
    assert got == {} and top_items("银狼") == []


def test_i1b_items_land_in_every_persona_store(store_dir):
    provider = _FakeProvider(items=[_item("猫猫宕机实录"), _item("深渊竞速")])
    got = run_intake(["银狼", "流萤"], provider)
    assert got == {"银狼": 2, "流萤": 2}
    assert [i["title"] for i in top_items("银狼")] == ["猫猫宕机实录", "深渊竞速"]


def test_i1c_provider_boom_never_escapes(store_dir):
    got = run_intake(["银狼"], _FakeProvider(boom=True))
    assert got == {}


# ── I-2: 滚动裁剪 ─────────────────────────────────────────────────

def test_i2_store_rolls(store_dir, monkeypatch):
    monkeypatch.setattr(ci, "_CAP", 5)
    for i in range(8):
        ci._append("银狼", [_item(f"视频{i}")])
    items = ci.load_items("银狼")
    assert len(items) == 5
    assert items[-1]["title"] == "视频7", "留下的必须是最新的"


# ── I-3: prompt 段必须 P1 且内容到场 ───────────────────────────────

def test_i3_intake_section_is_p1_and_present():
    from src.core.prompt_builder import PromptBuilder
    audit = {}
    out = PromptBuilder.build(
        base_prompt="你是银狼。", persona_name="银狼",
        intake_text="## 你最近关注的内容\n- [bilibili] 猫猫宕机实录",
        audit=audit)
    tiers = {name: tier for tier, name in audit["sections"]}
    assert tiers.get("intake") == "p1", "摄入段被降级 —— 它是她的眼睛不是配饰"
    assert "猫猫宕机实录" in out


# ── I-4: prompt_context 的观测件纪律 ───────────────────────────────

def test_i4_get_intake_text_none_on_empty_or_error(store_dir):
    from src.core.chat_parts.prompt_context import PromptContextMixin

    class _M(PromptContextMixin):
        pass

    m = _M()
    assert m._get_intake_text("银狼") is None, "空库必须整段不出现"

    import src.services.content_intake as ci_mod
    orig = ci_mod.top_items
    ci_mod.top_items = lambda p, limit=3: (_ for _ in ()).throw(RuntimeError("x"))
    try:
        assert m._get_intake_text("银狼") is None, "读挂了必须吞掉返回 None"
    finally:
        ci_mod.top_items = orig

    ci._append("银狼", [_item("猫猫宕机实录")])
    text = m._get_intake_text("银狼")
    assert text and "猫猫宕机实录" in text and "你最近关注的内容" in text


# ── I-5: core 拍钟挂载（拓扑）─────────────────────────────────────

def test_i5_core_runtime_has_intake_loop():
    from src.services import core_host as ch
    src = inspect.getsource(ch.CoreRuntime.run)
    assert "self.intake_tick" in src, "core 主循环没挂摄入拍钟"
    # provider 为 None 时零开销直接返回
    rt = ch.CoreRuntime(ch.CoreStack())
    asyncio.run(rt.intake_tick())  # 不许抛
