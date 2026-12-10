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


def test_i1d_raw_provider_items_are_normalized_before_storage(store_dir):
    """provider 给 raw（`bili_direct` 的 platform/desc 形状）也必须落成规范条目。

    2026-10-26 内嵌直连后 `BiliDirectProvider.fetch` 返回 `_to_raw` 原始形状，
    归一化此前只在 `OpenBiliClawProvider` 内部做 → 库里条目缺 ts/source/summary。
    """
    class _Raw:
        def available(self):
            return True

        def fetch(self, limit=3):
            return [{"platform": "bilibili", "title": "灰石剧场400杀",
                     "desc": "干员均专三60级", "url": "https://b23.tv/x",
                     "author": "某UP"}]

    got = run_intake(["银狼"], _Raw())
    assert got == {"银狼": 1}
    item = top_items("银狼")[-1]
    assert item["source"] == "bilibili", "raw 的 platform 必须映射成 source"
    assert item["summary"] == "干员均专三60级", "desc 必须映射成 summary"
    assert item["ts"], "必须盖摄入时间戳"


def test_i1e_normalize_is_idempotent_keeps_original_ts():
    """二次归一不许把「她什么时候刷到的」刷成现在（时间戳得留原值）。"""
    once = ci._normalize({"platform": "bilibili", "title": "猫猫宕机实录"})
    twice = ci._normalize(dict(once, ts="2026-10-01 08:00"))
    assert twice["ts"] == "2026-10-01 08:00"
    assert twice["title"] == once["title"] and twice["source"] == "bilibili"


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


def test_configured_intake_runs_after_saving_and_reloading(tmp_path, store_dir, monkeypatch):
    from types import SimpleNamespace
    from src.models.config import ConfigManager
    from src.services import core_host as ch
    from src.services.bili_direct import BiliDirectProvider

    path = tmp_path / "settings.json"
    path.write_text('{"content_intake":{"enabled":true,"ps":2}}', encoding="utf-8")
    cfg = ConfigManager(str(path))
    cfg.set("ui.theme", "light")
    cfg.reload()
    assert cfg.get("content_intake") == {"enabled": True, "ps": 2}
    monkeypatch.setattr(ch, "_all_persona_names", lambda _: ["银狼"])
    monkeypatch.setattr(BiliDirectProvider, "fetch", lambda self, limit: [_item("后台摄入")])
    runtime = ch.CoreRuntime(ch.build_core_stack(cfg, SimpleNamespace()))
    asyncio.run(runtime.intake_tick())
    assert ci.load_items("银狼")[0]["title"] == "后台摄入"


def test_daily_project_resumes_with_original_source(tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from src.services.storage_service import StorageService
    from src.services.life_projects import advance, notes
    from unittest.mock import AsyncMock
    chat = AsyncMock(side_effect=["第一版笔记", "隔天的新问题"])
    monkeypatch.setattr("src.services.wishlist.top_wish", lambda _: None)
    manager = SimpleNamespace(storage=StorageService(tmp_path / "life.db"),
                              persona_manager=SimpleNamespace(get_persona=lambda _: SimpleNamespace()),
                              api_client=SimpleNamespace(chat=chat))
    items = [dict(url="https://example.org/original", title="资料", summary="简介")]
    start = datetime(2026, 1, 1, 10)
    asyncio.run(advance(manager, "测试", items, now=start))
    asyncio.run(advance(manager, "测试", items, now=start + timedelta(hours=23)))
    manager.storage = StorageService(tmp_path / "life.db")
    asyncio.run(advance(manager, "测试", [], now=start + timedelta(days=1)))
    assert [n["stage"] for n in notes(manager.storage, "测试")] == [2, 1]
    assert notes(manager.storage, "测试")[0]["url"] == items[0]["url"]
    assert not notes(manager.storage, "其他人")
    assert chat.await_count == 2
