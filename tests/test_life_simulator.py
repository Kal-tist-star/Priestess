# -*- coding: utf-8 -*-
"""生活模拟层 门禁测试(G1-G8)"""
import asyncio
import json
import types
from datetime import datetime, timedelta

import pytest

from config.persona_life_schedules import LIFE_SCHEDULES, _DEFAULT_ACTIVITIES, get_slot
from src.services.life_simulator import (
    LifeSimulator, build_prompt, parse_fragment, pick_activity, maybe_simulate,
)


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


def test_g1_schedule_structure():
    """所有角色表 + 兜底: slots 覆盖 0-24 无缝, activities 非空"""
    for name, sched in list(LIFE_SCHEDULES.items()) + [("_default_", _DEFAULT_ACTIVITIES)]:
        covered = []
        for meta, acts in sched["slots"]:
            assert acts, f"{name} 有空时段池"
            covered.append(tuple(meta["hours"]))
        covered.sort()
        assert covered[0][0] == 0 and covered[-1][1] == 24, f"{name} 未覆盖 0-24"
        for (_, e1), (s2, _) in zip(covered, covered[1:]):
            assert e1 == s2, f"{name} 时段有缝: {e1} != {s2}"


def test_g2_slot_routing():
    assert get_slot("银狼", 2)["label"] == "深夜"
    assert get_slot("银狼", 5)["label"] == "深夜"
    assert get_slot("银狼", 15)["label"] == "下午"
    assert get_slot("银狼", 23)["label"] == "夜晚"
    # 未登记角色兜底可用
    assert get_slot("路人", 14)["activities"]
    # 边界 hour=24 不存在(0-23), 防御性不炸
    assert get_slot("银狼", 23)["hours"] == (21, 24)


def test_g3_pick_activity_excludes_last():
    slot = {"label": "深夜", "hours": (0, 6),
            "activities": ["甲活动描述", "乙活动描述", "丙活动描述"]}
    seen = {pick_activity(slot, exclude="甲活动描述") for _ in range(30)}
    assert "甲活动描述" not in seen and seen <= {"乙活动描述", "丙活动描述"}
    # 单元素池不炸
    solo = {"label": "x", "hours": (0, 6), "activities": ["唯一"]}
    assert pick_activity(solo, exclude="唯一") == "唯一"


def test_g4_prompt_assembly():
    slot = {"label": "深夜", "hours": (0, 6), "activities": ["摆弄终端"]}
    p = build_prompt("银狼", slot, "还醒着, 摆弄刚搞到手的终端",
                     "playful", "用户: 在吗")
    assert "你是银狼" in p and "深夜" in p
    assert "还醒着, 摆弄刚搞到手的终端" in p
    assert "playful" in p and "用户: 在吗" in p
    assert "第一人称" in p and "60 字" in p
    # mood/recent 可选
    p2 = build_prompt("银狼", slot, "活动", "", "")
    assert "[你的心情]" not in p2 and "[最近你和他的对话]" not in p2


def test_g5_parse_fragment():
    assert parse_fragment("```text\n躺着看漫画, 看得很入神```\n") == "躺着看漫画, 看得很入神"
    assert parse_fragment('"窝在被子里追剧到天亮"') == "窝在被子里追剧到天亮"
    assert parse_fragment("太短") == ""
    assert parse_fragment("超" * 90) == ""
    assert parse_fragment("") == ""
    assert parse_fragment("模型胡言乱语没有任何可用内容但不剥引号也行") == \
        "模型胡言乱语没有任何可用内容但不剥引号也行"


def test_g6_cooldown_and_roundtrip(tmp_path):
    p = tmp_path / "银狼_life.json"
    sim = LifeSimulator("银狼", path=p)
    assert sim.should_run(), "首跑(无 last_sim)必触发"
    assert sim.apply("第一段生活", "活动甲", now=datetime(2026, 9, 21, 12, 0, 0))
    assert not sim.should_run(now=datetime(2026, 9, 21, 13, 0, 0)), "1h 内不触发"
    assert sim.should_run(now=datetime(2026, 9, 21, 16, 0, 0)), "4h 后触发"
    assert not sim.apply("", "x"), "空片段不落盘"
    # round-trip + recent cap
    for i in range(7):
        sim.apply(f"第{i}段生活片段", f"活动{i}", now=datetime(2026, 9, 21, 17, i, 0))
    sim2 = LifeSimulator("银狼", path=p)
    assert len(sim2.data["recent"]) == 5, "cap 5"
    assert sim2.data["recent"][-1] == "第6段生活片段"
    assert sim2.data["last_activity"] == "活动6"
    # 损坏 JSON 防御
    p.write_text("{broken", encoding="utf-8")
    sim3 = LifeSimulator("银狼", path=p)
    assert sim3.data["recent"] == [] and sim3.should_run()


def test_g7_life_text_format():
    sim = LifeSimulator.__new__(LifeSimulator)
    sim._data = {"recent": [], "last_activity": None, "last_sim": None,
                 "events": []}
    assert sim.get_life_text() == ""
    # 老文件 / 半对象没有 events 时用 recent 兜底（迁移与兼容路径）
    sim._data["recent"] = ["她在打排位"]
    assert sim.get_life_text() == "## 你最近的生活\n她在打排位"


def test_g8_orchestration(tmp_path):
    p = tmp_path / "银狼_life.json"
    # 冷却外: 不调 LLM
    api = FakeAPI(response="刚打完一局排位, 手感正好")
    out = asyncio.run(maybe_simulate(api, FakePM(), "银狼",
                                     now=datetime(2026, 9, 21, 10, 0, 0),
                                     path=p))
    assert out == "刚打完一局排位, 手感正好"
    assert len(api.calls) == 1 and api.calls[0][2] == 0.9
    sim = LifeSimulator("银狼", path=p)
    assert sim.data["recent"] == ["刚打完一局排位, 手感正好"]
    assert not sim.data["last_activity"] in (None, ""), "last_activity 已记"
    # 冷却内: 直接不触发
    out2 = asyncio.run(maybe_simulate(api, FakePM(), "银狼",
                                      now=datetime(2026, 9, 21, 11, 0, 0), path=p))
    assert out2 == "" and len(api.calls) == 1
    # LLM 失败静默
    api_bad = FakeAPI(error=True)
    out3 = asyncio.run(maybe_simulate(api_bad, FakePM(), "银狼",
                                      now=datetime(2026, 9, 21, 20, 0, 0), path=p))
    assert out3 == ""
    # 解析失败静默(过短)
    api_short = FakeAPI(response="嗯")
    out4 = asyncio.run(maybe_simulate(api_short, FakePM(), "银狼",
                                      now=datetime(2026, 9, 21, 20, 0, 0), path=p))
    assert out4 == ""
    sim5 = LifeSimulator("银狼", path=p)
    assert len(sim5.data["recent"]) == 1, "失败不落盘"


def test_g9_prompt_builder_injection(memory_prompt_base):
    """prompt_builder 注入点门禁: life_text 与 core_memory_text 都进系统提示"""
    from src.core.prompt_builder import PromptBuilder
    kw = dict(base_prompt=memory_prompt_base, persona_name="银狼")
    # life_text 注入
    out = PromptBuilder.build(life_text="## 你刚才的生活\n她在打排位", **kw)
    assert "## 你刚才的生活" in out and "她在打排位" in out
    # core_memory_text 注入(批次 5 注入点同补门禁)
    out2 = PromptBuilder.build(core_memory_text="## 你对他的认知（你自己维护）\n- 对芒果过敏", **kw)
    assert "对芒果过敏" in out2
    # 两者皆空 → 都不出现
    out3 = PromptBuilder.build(**kw)
    assert "你刚才的生活" not in out3 and "你自己维护" not in out3
