# -*- coding: utf-8 -*-
"""生活时钟门禁（her-own-life 设计稿 P1：G-1 / G-2 / G-3 / G-8 / G-11 / G-12）

为什么单独一个文件：`test_life_simulator.py` 测的是"给定一条片段，落盘对不对"；
这里测的是**她自己会不会在没人说话的时候往前走**。后者错了，前者全绿也没用 ——
这正是这条链路此前三个月一直"有生活的皮、没有生活的骨架"的原因。

每条门禁都配了变异说明：把修复改坏，它必须变红。
"""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from src.services.life_clock import LifeClock, _parse_tick_payload
from src.services.life_simulator import LifeSimulator


# ── 假件（照真实签名造，见 tests/test_life_clock 的历史教训）──

class FakeMood:
    """只记 `apply_event` 被怎么调的，不实现心情推导（那是 MoodEngine 的事）"""

    def __init__(self):
        self.mood = "calm"
        self.applied = []

    def apply_event(self, valence, source="life", weight=1.0, now=None):
        self.applied.append({"valence": valence, "source": source,
                             "weight": weight, "now": now})


class FakeAPI:
    def __init__(self, response=""):
        self.response = response
        self.calls = 0

    async def chat(self, messages, persona, provider=None,
                   is_game_mode=False, scene=None):
        self.calls += 1
        return self.response


class FakePM:
    def get_persona(self, name):
        return SimpleNamespace(system_prompt="旧人格", temperature=0.7)


class FakeCM:
    """只提供 LifeClock 真正用到的那四个入口。

    `get_ai_response` 故意存在但记账：如果哪天有人把 tick 塞回对话链路，
    G-1 会因为"它被调了"而红，而不是先在 FakeCM 上炸 AttributeError。
    """

    def __init__(self, sim, mood=None, api=None):
        self._sim = sim
        self._mood = mood if mood is not None else FakeMood()
        self.api_client = api if api is not None else FakeAPI()
        self.persona_manager = FakePM()
        self.reply_calls = 0

    def _get_life_sim(self, persona):
        return self._sim

    def _get_mood_engine(self, persona):
        return self._mood

    async def get_ai_response(self):
        self.reply_calls += 1
        return ""


TICK_REPLY = "TEXT: 刚把手头的脚本跑通，正想歇会儿\nSAY: 我跟你说，我今天终于把那个东西跑通了\nDURATION: 40"


def _clock(tmp_path, *, last_sim=None, api=None, mood=None, **kw):
    sim = LifeSimulator("银狼", path=tmp_path / "银狼_life.json")
    if last_sim is not None:
        # 直接造一条落盘，避免依赖时钟自己的写入
        sim.append_event({"ts": last_sim.isoformat(), "text": "之前的一件事"},
                         now=last_sim)
    cm = FakeCM(sim, mood=mood, api=api)
    return LifeClock(cm, "银狼", **kw), sim, cm


# ── G-1 时钟独立性 ──

def test_g1_clock_runs_without_any_conversation(tmp_path):
    """`last_sim` 停在 9 天前：`catch_up()` 自己把生活推到今天。

    变异方式：把 tick 塞回 `get_ai_response` 尾部（本批次之前的形态）→ 红。
    """
    last = datetime(2026, 10, 12, 15, 0, 0)
    clock, sim, cm = _clock(tmp_path, last_sim=last,
                            api=FakeAPI("昨天晚上|在楼下便利店转了一圈，买了两盒泡面\n"
                                        "前天下午|窝在椅子上打了一下午排位，赢多输少"))
    import asyncio
    now = datetime(2026, 10, 21, 15, 0, 0)
    events = asyncio.run(clock.catch_up(now=now))

    assert events, "9 天没说话，补算必须产出事件"
    assert cm.reply_calls == 0, "生活推进不许经过对话链路"
    assert sim.data["last_sim"] == now.isoformat(), "last_sim 必须前进到今天"
    assert len(sim.data["events"]) >= 2, "旧事件 + 补算事件都该在"


def test_g1b_due_is_pure_query(tmp_path):
    """`due()` 只回答到没到点：不写盘、不调 LLM。

    变异方式：把"到期就顺手模拟一次"写进 `due()` → 红。
    """
    clock, sim, cm = _clock(tmp_path, api=FakeAPI(TICK_REPLY))
    now = datetime(2026, 10, 21, 15, 0, 0)
    assert clock.due(now=now) is True, "首跑必到期"
    for _ in range(5):
        clock.due(now=now)
    assert cm.api_client.calls == 0, "due() 不该触发任何生成"
    assert sim.data["events"] == [], "due() 不该写盘"


def test_g1c_tick_respects_interval(tmp_path):
    """`tick()` 在间隔未到时什么也不做（否则每次轮询都烧一次 API）"""
    clock, sim, cm = _clock(tmp_path, api=FakeAPI(TICK_REPLY))
    import asyncio
    now = datetime(2026, 10, 21, 15, 0, 0)
    first = asyncio.run(clock.tick(now=now))
    assert len(first) == 1 and cm.api_client.calls == 1
    again = asyncio.run(clock.tick(now=now + timedelta(minutes=2)))
    assert again == [] and cm.api_client.calls == 1, "2 分钟内不该再跑一次"


# ── G-2 补算成本上限 ──

def test_g2_catchup_calls_llm_exactly_once(tmp_path):
    """`gap = 72h` 时 LLM 调用次数 == 1（不是每小时一次）。

    变异方式：改成按小时循环调 LLM → 红（这是这类功能最常见的翻车方式：
    关机三天，开机烧 72 次 API）。
    """
    last = datetime(2026, 10, 18, 12, 0, 0)
    clock, sim, cm = _clock(tmp_path, last_sim=last,
                            api=FakeAPI("前几天|通宵调那台旧机器，白天全睡过去了\n"
                                        "昨天|泡面吃完了，出门补了一次货\n"
                                        "今天上午|补觉补到中午才起"))
    import asyncio
    now = datetime(2026, 10, 21, 12, 0, 0)
    events = asyncio.run(clock.catch_up(now=now))

    assert cm.api_client.calls == 1, f"补算调了 {cm.api_client.calls} 次 LLM"
    assert 1 <= len(events) <= 4, f"锚点数量应在 2~4 附近，实际 {len(events)}"


def test_g2b_short_gap_is_not_backfilled(tmp_path):
    """空档 < 30 分钟：交给 `tick()`, 不做补算（补出来会像"碎碎念"）"""
    last = datetime(2026, 10, 21, 15, 0, 0)
    clock, sim, cm = _clock(tmp_path, last_sim=last, api=FakeAPI(TICK_REPLY))
    import asyncio
    out = asyncio.run(clock.catch_up(now=last + timedelta(minutes=10)))
    assert out == [] and cm.api_client.calls == 0


# ── G-3 首跑不编造历史 ──

def test_g3_first_run_produces_exactly_one_boot_event(tmp_path):
    """无 `last_sim`：只产 1 条 `source="boot"`，且 `ts == now`。

    变异方式：把 gap 算成 `now - datetime.fromtimestamp(0)`（1970 到今天 →
    补出几个月的生活）→ 红。这是"她想起来自己有生活"变成"她开始编造半年
    记忆"的分界线。
    """
    clock, sim, cm = _clock(tmp_path, api=FakeAPI(TICK_REPLY))
    import asyncio
    now = datetime(2026, 10, 21, 15, 30, 0)
    events = asyncio.run(clock.catch_up(now=now))

    assert len(events) == 1, f"首跑只该有 1 条，实际 {len(events)}"
    assert events[0].source == "boot"
    assert events[0].ts == now.isoformat(), "首跑事件的时间就是现在，不许往回编"


# ── G-8 headless 可推 ──

def test_g8_life_clock_does_not_import_pyqt(tmp_path):
    """`life_clock.py` 静态断言不 import PyQt6。

    变异方式：在文件顶部加 `from PyQt6.QtCore import QTimer` → 红。
    `run_wechat_bot.py` 是 `asyncio.run()` 起的 headless 进程，一旦这里
    import 了 Qt，"她在没开桌面端的时候也过日子"就只在你开着电脑时成立。

    查 AST 而不是 grep 源码：模块 docstring 里就写着 "不得 import PyQt6"
    这句话本身（说清约束比沉默有用），字面匹配会把注释判成违规。
    """
    import ast
    import inspect
    import src.services.life_clock as mod

    tree = ast.parse(inspect.getsource(mod))
    banned = ("PyQt6", "PySide6", "PySide2", "PyQt5")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.split(".")[0] in banned, \
                    f"生活时钟 import 了 {alias.name}，headless 路径会崩"
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            assert root not in banned, \
                f"生活时钟 from {node.module} import —— headless 路径会崩"


# ── G-11 旧数据迁移 ──

def test_g11_schema1_file_migrates_to_events(tmp_path):
    """schema 1 文件加载后 `events` 非空且 `shared=true`，`recent` 不丢。

    为什么必须 `shared=true`：旧片段是"你说话的时候她临时编的"，从没打算
    被主动说出口。迁移时若标成未分享，第一次开机会把她三个月前的一句
    "刚才在看漫画"当成新鲜事推给用户。
    """
    p = tmp_path / "银狼_life.json"
    p.write_text(json.dumps({
        "recent": ["躺着看漫画, 看得很入神", "刚打完一局排位"],
        "last_activity": "看漫画",
        "last_sim": "2026-09-22T23:54:04",
    }, ensure_ascii=False), encoding="utf-8")

    sim = LifeSimulator("银狼", path=p)
    data = sim.data
    assert data["schema"] == 2
    assert data["recent"] == ["躺着看漫画, 看得很入神", "刚打完一局排位"], "recent 不许丢"
    assert len(data["events"]) == 2
    assert all(ev["shared"] for ev in data["events"])
    assert all(ev["source"] == "migrated" for ev in data["events"])


# ── G-12 相对时间口径 ──

def test_g12_event_labels_share_the_one_ruler():
    """事件标签与 `_relative_time` 同一把尺：昨晚 / 今天下午 / 3天前。

    变异方式：把所有标签写成 `[最近]` → 红。全仓只有
    `utils/relative_time.relative_time_cn` 一把尺，这里必须委托它。
    """
    from src.services.life_simulator import _event_label
    now = datetime(2026, 10, 21, 15, 0, 0)
    # 昨晚（昨天 22 点）
    assert _event_label(datetime(2026, 10, 20, 22, 0, 0), "夜晚", now) == "昨晚"
    # 今天下午
    assert _event_label(datetime(2026, 10, 21, 14, 0, 0), "下午", now) == "今天下午"
    # 今早
    assert _event_label(datetime(2026, 10, 21, 7, 0, 0), "早晨", now) == "今早"
    # 三天前（不补时段后缀）
    assert _event_label(datetime(2026, 10, 18, 14, 0, 0), "下午", now) == "3天前"


# ── 补算与心情的接线（§4.4）──

def test_catchup_feeds_mood_once_with_half_weight(tmp_path):
    """补算只推一次 mood，权重 0.5。

    变异方式：逐条事件各推一次（3 条 → 3 次叠加）→ 红。一次开机就把她
    推到极端心情，比"没有因果"更糟。
    """
    last = datetime(2026, 10, 18, 12, 0, 0)
    mood = FakeMood()
    clock, sim, cm = _clock(
        tmp_path, last_sim=last, mood=mood,
        api=FakeAPI("昨天|打排位连胜，心情不错\n今天|睡到中午，起来有点困"),
    )
    import asyncio
    now = datetime(2026, 10, 21, 12, 0, 0)
    events = asyncio.run(clock.catch_up(now=now))

    assert events
    assert len(mood.applied) == 1, f"mood 被推了 {len(mood.applied)} 次"
    assert mood.applied[0]["source"] == "catchup"
    assert mood.applied[0]["weight"] == 0.5


# ── G-9 情景记忆不污染（her-own-life §9）──

def test_g9_life_events_stay_out_of_episodic_memory(tmp_path, monkeypatch):
    """生活事件留在 `life.json`，不进 `EpisodicMemory._episodes`。

    理由见 spec §9：情景记忆的语义是「对话情景」，恒定低 significance 的生活
    条目会把「你说你要辞职」这类真事件挤掉。正确接线是「分享被用户回应后走
    原有 try_encode」，而不是把生活事件直接塞进去。

    变异方式：在 `catch_up()` 末尾加一句 `EpisodicMemory(...).try_encode(...)`
    → 磁盘出现 episodes 文件 → 本用例红。
    """
    import asyncio
    from src.services.episodic_memory import EpisodicMemory

    monkeypatch.setattr("src.services.episodic_memory.data_root", lambda: tmp_path)
    em = EpisodicMemory("银狼")
    assert em._episodes == []

    clock, sim, _ = _clock(
        tmp_path,
        last_sim=datetime(2026, 10, 18, 12, 0, 0),
        api=FakeAPI("昨天|在便利店买了两盒泡面\n今天上午|睡到中午才起"),
    )
    events = asyncio.run(clock.catch_up(now=datetime(2026, 10, 21, 12, 0, 0)))
    assert events and sim.data["events"], "生活事件必须落在 life.json"

    assert em._episodes == [], "生活事件不许进情景记忆"
    assert not em._persistence_path.exists(), (
        "catch-up 不许生成 episodes 文件（那意味着生活事件被编码成了情景记忆）"
    )


# ── 解析器 ──

def test_tick_payload_parser():
    text, say, duration = _parse_tick_payload(TICK_REPLY)
    assert text == "刚把手头的脚本跑通，正想歇会儿"
    assert say.startswith("我跟你说")
    assert duration == 40
    # 没按格式来 → 整段当正文，不丢内容
    t2, s2, d2 = _parse_tick_payload("就随便写了一句生活片段，没有标记")
    assert t2 == "就随便写了一句生活片段，没有标记"
    assert s2 == "" and d2 == 0
    # SAY 过短 → 当没给（避免"嗯"这种分享素材）
    t3, s3, _ = _parse_tick_payload("TEXT: 在窗边发呆看楼下\nSAY: 嗯")
    assert t3 and s3 == ""
    # DURATION 超范围 → clamp
    _, _, d4 = _parse_tick_payload("TEXT: 在调试一段很长的脚本\nDURATION: 999")
    assert d4 == 180
