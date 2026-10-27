# -*- coding: utf-8 -*-
"""「她记着到点提醒」门禁（2026-10-26）

用户定调：主人说「晚上六点提醒我吃饭」，她要真能到点提醒，而且
**应用内 + QQ 两个出口都要**。

本文件钉死四条护栏，外加两条"写了没人调"的接线：

变异方式（应让对应条变红）:
  G-R1: 时间校验失效 —— 模型给的"1969 年""三年前"也能进台账（哑弹）
  G-R2: 判断退化成关键词规则（模块里出现"提醒/闹钟/叫我"的措辞判定表）
  G-R3: 抢执行权失效 —— 两个进程同时拍钟，同一条被投两次
  G-R4: 模块自己发网络/QQ（绕开隐私闸与审核闸）
  G-R1b: at 用相对时间/没有时间也能建（她替主人编时间）
  G-R3b: 失败不回收 —— 投递炸了这条永远卡在"发送中"
"""

import ast
import asyncio
import inspect
import json
import types
from datetime import datetime, timedelta

import pytest

from src.services import reminders as rm

_NOW = datetime(2026, 10, 26, 10, 0)


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "_DIR", tmp_path)
    return tmp_path


class _FakeAPI:
    def __init__(self, response="[]", boom=False):
        self.response = response
        self.boom = boom
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append((messages, persona.system_prompt, persona.temperature))
        if self.boom:
            raise RuntimeError("API 炸了")
        return self.response


class _FakePM:
    def get_persona(self, name):
        return types.SimpleNamespace(system_prompt="旧人格", temperature=0.7)


def _add(what="提醒主人吃饭", at="2026-10-26 18:00", action="add", rid=None):
    if action == "cancel":
        return {"action": "cancel", "id": rid}
    return {"action": "add", "at": at, "what": what}


def _seed(what="吃饭", at="2026-10-26 18:00"):
    entry = rm._new_entry({"at": datetime.strptime(at, rm._STAMP), "what": what},
                          _NOW, "晚上六点提醒我吃饭")
    rm._save("大肥鱼", [entry])
    return entry


# ── G-R1 · 时间必须真实可用 ──────────────────────────────────────

def test_gr1_past_time_is_dropped():
    """模型把时间算到过去 → 丢弃，一条都不建（那颗哑弹永远不会响）。"""
    acts = rm.parse_intent(json.dumps([_add(at="2026-10-20 18:00")]), _NOW, [])
    assert acts == []


def test_gr1b_unparsable_or_relative_time_is_dropped():
    """没有绝对时间（相对说法/空/乱码）→ 丢弃，她不替主人编时间。"""
    for bad in ("", "晚上六点", "明天", "18:00", "2026/13/45 18:00"):
        acts = rm.parse_intent(json.dumps([_add(at=bad)]), _NOW, [])
        assert acts == [], f"时间「{bad}」居然建成了提醒"


def test_gr1c_too_far_ahead_is_dropped():
    """超过 30 天 → 丢弃（多半是模型算错，不是主人的托付）。"""
    far = (_NOW + timedelta(days=rm._MAX_AHEAD_DAYS + 1)).strftime(rm._STAMP)
    assert rm.parse_intent(json.dumps([_add(at=far)]), _NOW, []) == []
    near = (_NOW + timedelta(days=2)).strftime(rm._STAMP)
    assert len(rm.parse_intent(json.dumps([_add(at=near)]), _NOW, [])) == 1


def test_gr1d_cancel_requires_existing_id():
    """撤销只认真实存在的那条 —— 模型编的 id 不许把台账清空。"""
    real = _seed()
    text = json.dumps([_add(action="cancel", rid="r-不存在"),
                       _add(action="cancel", rid=real["id"])])
    acts = rm.parse_intent(text, _NOW, [real])
    assert acts == [{"action": "cancel", "id": real["id"]}]


def test_gr1e_cap_keeps_waiting_entries():
    """滚动截断只裁已办结的 —— 等待中的提醒一条都不能丢。"""
    items = []
    for i in range(rm._CAP):
        e = rm._new_entry({"at": datetime(2026, 11, 1, 18, 0),
                           "what": f"事{i}"}, _NOW, "x")
        items.append(e)
    for i in range(30):
        e = rm._new_entry({"at": datetime(2026, 9, 1, 18, 0),
                           "what": f"旧的{i}"}, _NOW, "x")
        e["status"] = rm.STATUS_DONE
        items.append(e)
    trimmed = rm._trim(items)
    assert len(trimmed) == rm._CAP
    waiting = [r for r in trimmed if r["what"].startswith("事")]
    assert len(waiting) == rm._CAP, "等待中的提醒被裁掉了 —— 那颗哑弹不会响"


# ── G-R2 · 判断出自生成侧，模块里没有关键词规则表 ────────────────

def test_gr2_module_has_no_keyword_rule_table():
    """拓扑断言：模块内不许把「提醒/闹钟/叫我」当 `in` 的判定对象。"""
    tree = ast.parse(inspect.getsource(rm))
    banned = {"提醒", "闹钟", "叫我", "别忘了", "到点"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for op, comp in zip(node.ops, node.comparators):
            if not isinstance(op, (ast.In, ast.NotIn)):
                continue
            consts = [comp] if isinstance(comp, ast.Constant) else []
            if isinstance(comp, (ast.List, ast.Tuple, ast.Set)):
                consts = list(comp.elts)
            for c in consts:
                if isinstance(c, ast.Constant) and c.value in banned:
                    raise AssertionError(
                        f"模块里出现关键词判定「{c.value}」—— 那是规则在说话")


def test_gr2b_garbage_output_records_nothing(store_dir):
    """模型不按格式输出 → 一条不建，也不抛（判定坏了不拖回复链路）。"""
    api = _FakeAPI("好呀，我记下了～")
    got = _run(rm.maybe_record(api, _FakePM(), "大肥鱼",
                               "晚上六点提醒我吃饭", "好", now=_NOW))
    assert got == []
    assert rm.load("大肥鱼") == []


def test_gr2c_short_message_skips_judgement(store_dir):
    """不是语义判断：太短的一句话不值得烧一次生成（纯长度门槛）。"""
    api = _FakeAPI("[]")
    _run(rm.maybe_record(api, _FakePM(), "大肥鱼", "嗯", "嗯", now=_NOW))
    assert api.calls == []


# ── G-R3 · 一条只发一次 ────────────────────────────────────────

def test_gr3_claim_is_exclusive(store_dir):
    """两个进程同时到点：只有一个抢到执行权，另一个跳过。"""
    entry = _seed()
    assert rm.claim("大肥鱼", entry["id"], _NOW) is True
    assert rm.claim("大肥鱼", entry["id"], _NOW) is False, (
        "第二个进程也抢到了 —— 主人会收到两条一样的提醒")
    rm.release("大肥鱼", entry["id"])
    assert rm.claim("大肥鱼", entry["id"], _NOW) is True


def test_gr3b_stale_claim_is_reclaimed(store_dir):
    """上一任执行者崩了留下锁 → 超过 TTL 后能被重新抢到（不会永久卡死）。"""
    entry = _seed()
    assert rm.claim("大肥鱼", entry["id"], _NOW) is True
    lock = rm._claim_path("大肥鱼", entry["id"])
    old = 0
    import os
    os.utime(lock, (old, old))
    assert rm.claim("大肥鱼", entry["id"], _NOW) is True


def test_gr3c_run_due_delivers_once_per_entry(store_dir):
    """真调 run_due：同一批到点只投一次，第二次拍钟不重复投。"""
    entry = _seed(at="2026-10-26 09:30")
    api = _FakeAPI("六点啦，去吃饭！")
    seen = []
    n1 = _run(rm.run_due(api, _FakePM(), "大肥鱼",
                         lambda e, t: seen.append((e["id"], t)), now=_NOW))
    n2 = _run(rm.run_due(api, _FakePM(), "大肥鱼",
                         lambda e, t: seen.append((e["id"], t)), now=_NOW))
    assert [x["id"] for x in n1] == [entry["id"]]
    assert n2 == [] and len(seen) == 1
    assert seen[0][1] == "六点啦，去吃饭！"
    assert rm.load("大肥鱼")[0]["status"] == rm.STATUS_DONE


def test_gr3d_future_entry_is_not_due(store_dir):
    """没到点的一条都不投（到点判定是纯时间条件）。"""
    _seed(at="2026-10-26 18:00")
    assert rm.due("大肥鱼", _NOW) == []
    assert len(rm.due("大肥鱼", datetime(2026, 10, 26, 18, 1))) == 1


def test_gr3e_failed_handle_returns_to_waiting(store_dir):
    """投递炸了 → 回等待，下一次还能再试（不是永远卡在"发送中"）。"""
    entry = _seed(at="2026-10-26 09:30")

    def _boom(e, t):
        raise RuntimeError("QQ 断了")

    _run(rm.run_due(_FakeAPI("x"), _FakePM(), "大肥鱼", _boom, now=_NOW))
    got = rm.load("大肥鱼")[0]
    assert got["status"] == rm.STATUS_WAITING and got["tries"] == 1
    assert got["id"] == entry["id"]


def test_gr3f_gives_up_after_max_tries(store_dir):
    """连续失败到上限 → 放弃并留痕（不无限重试烧 LLM）。"""
    entry = _seed(at="2026-10-26 09:30")
    for _ in range(rm._MAX_TRIES):
        rm.claim("大肥鱼", entry["id"], _NOW)
        rm.finish("大肥鱼", entry["id"], ok=False, now=_NOW)
    got = rm.load("大肥鱼")[0]
    assert got["status"] == rm.STATUS_CANCELLED
    assert "次没送出去" in got["note"]


def test_gr3g_compose_falls_back_to_plain_line(store_dir):
    """她这句没生成出来 → 兜底也要响（到点没动静比话糙严重）。"""
    _seed(what="吃饭", at="2026-10-26 09:30")
    api = _FakeAPI(boom=True)
    seen = []
    _run(rm.run_due(api, _FakePM(), "大肥鱼",
                    lambda e, t: seen.append(t), now=_NOW))
    assert seen and "吃饭" in seen[0]


# ── G-R4 · 出口归调用方，模块不自己发 ───────────────────────────

def test_gr4_no_network_or_qq_import():
    """拓扑断言：模块不 import 任何网络/QQ 客户端 —— 出口只有 handle。"""
    tree = ast.parse(inspect.getsource(rm))
    banned = {"requests", "httpx", "aiohttp", "urllib", "websocket", "socket",
              "selenium", "playwright", "napcat"}
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods = [node.module]
        for m in mods:
            assert m.split(".")[0] not in banned, (
                f"提醒模块 import 了「{m}」—— 出口必须由调用方给")


def test_gr4b_in_app_marker_only_once(store_dir):
    """应用内补显示只标一次（重开窗口不该反复冒同一条）。"""
    entry = _seed(at="2026-10-26 09:30")
    first = _run(rm.run_due(_FakeAPI("到点了"), _FakePM(), "大肥鱼",
                            lambda e, t: None, now=_NOW))
    assert first
    assert len(rm.pending_in_app()) == 1
    assert rm.mark_in_app("大肥鱼", entry["id"], _NOW) is True
    assert rm.pending_in_app() == []


# ── 接线门禁：回复后 / 拍钟 真的会喊它 ──────────────────────────

def test_wiring_post_reply_calls_maybe_record():
    """回复后副作用里真的挂着「她记着」判定（防"写了没人调"）。"""
    from src.core.chat_parts import post_reply_fanout as prf
    src = inspect.getsource(prf)
    assert "maybe_record" in src, "回复后没挂提醒判定 —— 托付永远建不成"
    assert "PURESIS_REMINDER" in src, "少了那条开关（与其它后台件同一条边界）"


def test_wiring_core_tick_runs_due():
    """core 的拍钟里真的会跑到点提醒（不是只有函数没人调）。"""
    from src.services import core_host as ch
    src = inspect.getsource(ch)
    assert "run_due" in src, "core 拍钟没接到点提醒 —— QQ 出口是死的"


def test_wiring_gui_has_reminder_timer():
    """GUI 侧也有一拍：应用内出口靠它（core 只管 QQ，桌面端要自己显示）。"""
    from src.gui import background_wiring as bw
    src = inspect.getsource(bw)
    assert "reminders" in src, "GUI 没接到点提醒 —— 应用内出口是死的"
    assert "run_due" in src


def test_wiring_record_actually_lands(store_dir):
    """真调 maybe_record：一句有时间的托付真的进台账了。"""
    api = _FakeAPI(json.dumps([_add(what="吃饭", at="2026-10-26 18:00")]))
    got = _run(rm.maybe_record(api, _FakePM(), "大肥鱼",
                               "晚上六点提醒我吃饭", "好", now=_NOW))
    assert len(got) == 1
    entry = rm.load("大肥鱼")[0]
    assert entry["what"] == "吃饭"
    assert entry["at"] == "2026-10-26 18:00"
    assert entry["status"] == rm.STATUS_WAITING
    assert entry["said"] == "晚上六点提醒我吃饭", "没留主人的原话（说不出出处）"


def test_wiring_gui_flush_displays_and_marks(store_dir):
    """真调 GUI 那一拍：台账里"响过没显示"的那句真的进了聊天，且只进一次。

    这条不满足于"源码里出现了 reminders"——构造一个最小 mixin 宿主，
    让 `_flush_reminder_in_app` 真的跑一遍，断言 chat_view 收到了那句话。
    两个进程分工（core 投 QQ、GUI 补显示）全靠这条缝，缝漏了就是
    "QQ 响过、窗口里什么都没有"。
    """
    from src.gui.background_wiring import BackgroundWiringMixin

    class _View:
        def __init__(self):
            self.seen = []

        def display_ai_response(self, text):
            self.seen.append(text)

    class _Host(BackgroundWiringMixin):
        def __init__(self):
            self.chat_view = _View()

        def _current_persona_name(self):
            return "大肥鱼"

    entry = _seed(at="2026-10-26 09:30")
    _run(rm.run_due(_FakeAPI("该吃饭了"), _FakePM(), "大肥鱼",
                    lambda e, t: None, now=_NOW))
    host = _Host()
    host._flush_reminder_in_app()
    assert host.chat_view.seen == ["该吃饭了"], "补显示没把那一句送到聊天里"
    assert rm.pending_in_app() == [], "显示过却没标 in_app_at —— 每次开窗都会重冒"

    # 第二拍不该再说一遍
    host._flush_reminder_in_app()
    assert host.chat_view.seen == ["该吃饭了"]


def test_wiring_run_due_saves_her_words(store_dir):
    """响过的那句原话要留在台账里 —— 否则补显示只能说"吃饭"两个字。"""
    _seed(at="2026-10-26 09:30")
    _run(rm.run_due(_FakeAPI("六点啦，吃饭"), _FakePM(), "大肥鱼",
                    lambda e, t: None, now=_NOW))
    pending = rm.pending_in_app()
    assert len(pending) == 1
    assert pending[0][1]["text"] == "六点啦，吃饭"


# ── G-R5 迟到事实 + 自由口吻（2026-10-27 去脚本化）──────────────

def test_gr5_prompt_carries_late_facts_not_false_on_time():
    """17 小时迟到时必须给事实，不能再说「时间到了」，也不许框死她的话。"""
    entry = _seed(what="吃饭", at="2026-10-26 18:00")
    prompt = rm.build_speak_prompt(entry, _NOW + timedelta(hours=25))
    assert "2026-10-26 18:00" in prompt
    assert "迟到" in prompt and "17.0" in prompt
    assert "主人当时的原话" in prompt
    assert "由你决定" in prompt and "不要编造" in prompt
    assert "时间到了" not in prompt
    assert "短，就一句话" not in prompt


def test_gr5b_fallback_does_not_claim_on_time():
    assert rm._fallback_line("吃饭") == "吃饭。"
    assert "到点" not in rm._fallback_line("吃饭")


# ── G-R6 创建侧去重（2026-10-27 真机两条吃饭）──────────────────

def test_gr6_extractor_dedups_same_at_and_what(store_dir):
    dup = json.dumps([
        _add(what="吃饭", at="2026-10-26 18:00"),
        _add(what="吃饭", at="2026-10-26 18:00"),
    ])
    got = _run(rm.maybe_record(_FakeAPI(dup), _FakePM(), "大肥鱼",
                               "晚上六点提醒我吃饭", "好", now=_NOW))
    assert len(got) == 1, f"重复提醒建了 {len(got)} 条"
    assert len(rm.load("大肥鱼")) == 1
    assert rm.load("大肥鱼")[0]["what"] == "吃饭"

    # 同一条再来一轮（跨调用）也不该再建
    got2 = _run(rm.maybe_record(_FakeAPI(dup), _FakePM(), "大肥鱼",
                                "晚上六点提醒我吃饭", "好", now=_NOW))
    assert got2 == [] and len(rm.load("大肥鱼")) == 1


def test_gr6b_fired_reminder_is_not_recreated(store_dir):
    """已提醒的同一 at+what 也算重复：核心重启回放旧消息时不许再建。"""
    entry = _seed(what="吃饭", at="2026-10-26 18:00")
    entry["status"] = rm.STATUS_DONE
    entry["fired_at"] = "2026-10-26 18:01"
    rm._save("大肥鱼", [entry])

    dup = json.dumps([_add(what="吃饭", at="2026-10-26 18:00")])
    got = _run(rm.maybe_record(_FakeAPI(dup), _FakePM(), "大肥鱼",
                               "晚上六点提醒我吃饭", "好", now=_NOW))
    assert got == [] and len(rm.load("大肥鱼")) == 1
    assert rm.load("大肥鱼")[0]["id"] == entry["id"]
