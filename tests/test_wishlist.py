# -*- coding: utf-8 -*-
"""「她想要东西」门禁（设计稿 §D，2026-10-26）

用户定调：「是她自己逛、自己看中、自己来开口」——主体性在她。
本文件钉死四条护栏，以及两条"绿着绿着就坏"的接线：

变异方式（应让对应条变红）:
  G-W1: 出处核对失效 —— 模型编一条素材里没有的东西也能进清单
  G-W2: 判断退化成关键词规则（模块里出现购买/拒绝的关键词判定表）
  G-W3: 愿望绕过 ProactiveSystem 想说话就说话（没余地也生成）
  G-W4: 模块引入支付/购物客户端（她的能力超出台词）
  G-W1b: 已看过的同一内容再判一次（清单被同一样东西占满）
  G-W3b: 没开口也标 asked_at（答复窗口凭空打开 → 每轮回复都烧一次判断）
  G-W2b: 翻转判定采信素材里不存在的 id
"""

import asyncio
import ast
import inspect
import json
import types

import pytest

from src.services import wishlist as wl
from src.services.proactive_qq import ProactiveQq


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def store_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(wl, "_DIR", tmp_path)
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


def _item(title, url="https://b23.tv/x"):
    return {"ts": "2026-10-26 10:00", "source": "bilibili",
            "title": title, "summary": "摘要", "url": url}


# ── G-W1 · 清单条目必有出处 ─────────────────────────────────────

def test_gw1_entry_without_source_is_dropped():
    """模型编一条素材里没有的东西 → 丢弃，一条都不进。"""
    items = [_item("深海鲸鱼抱枕测评")]
    text = json.dumps([{"from": "淘宝爆款推荐", "item": "蓝鲸玩偶", "why": "好可爱"}])
    assert wl.parse_judgments(text, items) == []


def test_gw1b_source_fields_come_from_material_not_model():
    """出处三字段（source/url/seen_at）从原素材复制，不采信模型的版本。"""
    items = [_item("深海鲸鱼抱枕测评", url="https://b23.tv/real")]
    text = json.dumps([{
        "from": "深海鲸鱼抱枕测评", "item": "蓝鲸玩偶", "why": "好可爱",
        "source": "伪造平台", "url": "https://evil.example/x", "craving": 0.9,
    }])
    got = wl.parse_judgments(text, items)
    assert len(got) == 1
    assert got[0]["source"] == "bilibili"
    assert got[0]["from_url"] == "https://b23.tv/real"


def test_gw1c_same_material_is_never_judged_twice(store_dir):
    """同一条内容进过清单就不再问第二遍 —— 清单不被同一样东西占满。"""
    api = _FakeAPI(json.dumps([{"from": "深海鲸鱼抱枕测评",
                                "item": "蓝鲸玩偶", "why": "好可爱"}]))
    add1 = _run(wl.judge_intake(api, _FakePM(), "大肥鱼",
                                [_item("深海鲸鱼抱枕测评")]))
    add2 = _run(wl.judge_intake(api, _FakePM(), "大肥鱼",
                                [_item("深海鲸鱼抱枕测评")]))
    assert add1 == 1 and add2 == 0
    assert len(api.calls) == 1, "第二次还在问 —— 白烧一次判断"
    assert len(wl.load_wishes("大肥鱼")) == 1


# ── G-W2 · 判断出自生成侧，模块里没有关键词规则表 ────────────────

def test_gw2_module_has_no_keyword_rule_table():
    """拓扑断言：模块内不许出现"不买/太贵/已下单"这类措辞判定。

    允许出现的字符串只有**交给模型的指令**（build_*_prompt 里的规则说明）
    与状态常量本身；禁止的是把它们当作 `in` 的判定对象去切分用户原话。
    """
    src = inspect.getsource(wl)
    tree = ast.parse(src)
    banned = {"不买", "别想了", "太贵了", "已下单", "已发货", "下单了"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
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


def test_gw2b_flip_ignores_unknown_id():
    """翻转只认这批愿望里真实存在的 id —— 模型编的 id 一个都不采信。"""
    wishes = [{"id": "w-1", "item": "蓝鲸玩偶"}]
    text = json.dumps([{"id": "w-1", "reply": "买到了"},
                       {"id": "w-999", "reply": "被拒"}])
    got = wl.parse_flip(text, wishes)
    assert got == [{"id": "w-1", "status": wl.STATUS_BOUGHT}]


def test_gw2c_flip_reply_must_be_one_of_two_states():
    wishes = [{"id": "w-1", "item": "蓝鲸玩偶"}]
    text = json.dumps([{"id": "w-1", "reply": "也许吧"},
                       {"id": "w-1", "reply": "被拒"}])
    assert wl.parse_flip(text, wishes) == [
        {"id": "w-1", "status": wl.STATUS_REFUSED}]


# ── G-W3 · 求购话题同样过 ProactiveSystem 全部护栏 ────────────────

class _Settings:
    def __init__(self, owner_uin="10000", group_autonomy=False):
        self.owner_uin = owner_uin
        self.group_autonomy = group_autonomy


class _Proactive:
    def __init__(self, topic=None):
        self._topic = topic

    def check(self):
        return self._topic

    def reserve(self, topic):
        return True

    def queue_delivery(self, topic):
        return True

    def release(self, topic):
        pass


class _Session:
    persona_id = "大肥鱼"


class _R:
    def __init__(self, text):
        self.content = text


class _Sink:
    def __init__(self):
        self.sent = []

    def submit_reply(self, contact_id, text, *, proactive=None):
        self.ticket = proactive
        self.sent.append((contact_id, text))
        return 1


class _CM:
    def __init__(self, reply, topic=None, sink=None):
        self.current_session = _Session()
        self._proactive = _Proactive(topic)
        self._sink = sink or _Sink()
        self._reply_text = reply
        self.added = []

    def _get_proactive(self, persona):
        return self._proactive

    @property
    def persona_manager(self):
        return self

    def get_persona(self, name):
        return name

    @property
    def api_client(self):
        return self

    async def chat(self, messages, character):
        self.added.append(messages[0]["content"])
        return self._reply_text

    def get_qq_reply_sink(self, persona):
        return self._sink


class _Wishes:
    """愿望清单替身（记录被问了什么、被标了什么）。"""

    def __init__(self, top=None):
        self.top = top
        self.asked = []

    def top_wish(self, persona):
        return self.top

    def mark_asked(self, persona, wish_id, now=None):
        self.asked.append(wish_id)
        return True


def _seed_wish(store_dir):
    """真落一条愿望进清单（走 _save，形状与线上一致）。"""
    entry = wl._new_entry({"item": "蓝鲸玩偶", "why": "太懂我了吧",
                           "craving": 0.9, "source": "bilibili",
                           "from_title": "深海鲸鱼抱枕测评",
                           "from_url": "https://b23.tv/x",
                           "seen_at": "2026-10-26 10:00"},
                          __import__("datetime").datetime(2026, 10, 26, 10, 5))
    wl._save("大肥鱼", [entry])
    return entry


def test_gw3_no_allowance_no_wish_generation(store_dir):
    """ProactiveSystem 没给余地 → 清单里有愿望也不生成、不发、不标 asked。"""
    _seed_wish(store_dir)
    wishes = _Wishes({"id": "x"})
    cm = _CM("嗯", topic=None)
    pq = ProactiveQq(_Settings(), cm, wishes=wishes)
    assert _run(pq.fire()) is None
    assert cm.added == [] and cm._sink.sent == []
    assert wishes.asked == [], "没开口却标了 asked_at —— 答复窗口凭空打开"


def test_gw3b_wish_enters_context_as_fact_when_allowed(store_dir):
    """有愿望 + 有说话的余地 → 愿望作为事实进生成语境（不是指令）。"""
    _seed_wish(store_dir)
    cm = _CM("主人…那个蓝鲸玩偶…", topic={"content": "想分享点东西"})
    pq = ProactiveQq(_Settings(), cm)
    _run(pq.fire())
    assert cm.added, "生成没发生"
    body = cm.added[0]
    assert "蓝鲸玩偶" in body and "深海鲸鱼抱枕测评" in body
    assert "由你自己决定" in body
    for banned in ("你应该", "快去买", "赶紧要", "必须提"):
        assert banned not in body


def test_gw3c_asked_at_set_only_after_actually_spoken(store_dir):
    """她真的开口了才记 asked_at —— 判定窗口跟着"我说过话"走。"""
    _seed_wish(store_dir)
    wishes = _Wishes({"id": "w-test", "item": "蓝鲸玩偶"})
    cm = _CM("主人，我看到个蓝鲸玩偶…", topic={"content": "想分享点东西"})
    pq = ProactiveQq(_Settings(), cm, wishes=wishes)
    _run(pq.fire())
    assert not wishes.asked
    assert cm._sink.ticket["wish_id"] == "w-test"


def test_gw3d_flip_only_runs_inside_asked_window(store_dir):
    """没开口求过的清单 → 这条判定链路一次 LLM 都不跑（省钱的唯一理由）。"""
    entry = _seed_wish(store_dir)
    api = _FakeAPI(json.dumps([{"id": entry["id"], "reply": "被拒"}]))
    got = _run(wl.maybe_flip_on_reply(api, _FakePM(), "大肥鱼",
                                      "不买", "哼"))
    assert got == [] and api.calls == []

    wl.mark_asked("大肥鱼", entry["id"])
    got2 = _run(wl.maybe_flip_on_reply(api, _FakePM(), "大肥鱼",
                                       "不买", "哼"))
    assert got2 == [entry["id"]]
    assert len(api.calls) == 1


def test_gw3e_flip_window_expires(store_dir):
    """开口问过但过了窗口 → 不再为它烧判断（旧事别一直挂在等待里）。"""
    import datetime as _dt
    entry = _seed_wish(store_dir)
    api = _FakeAPI(json.dumps([{"id": entry["id"], "reply": "被拒"}]))
    old = _dt.datetime(2026, 10, 26, 10, 5) + _dt.timedelta(
        hours=wl._FLIP_WINDOW_HOURS + 1)
    wl.mark_asked("大肥鱼", entry["id"], now=_dt.datetime(2026, 10, 26, 10, 5))
    assert _run(wl.maybe_flip_on_reply(api, _FakePM(), "大肥鱼",
                                       "不买", "哼", now=old)) == []
    assert api.calls == []


# ── G-W4 · 她的一切止步于文本 ───────────────────────────────────

def test_gw4_no_payment_or_shopping_import():
    """拓扑断言：模块不 import 任何支付/购物/HTTP 客户端。"""
    tree = ast.parse(inspect.getsource(wl))
    banned_mods = {"alipay", "wechatpay", "requests", "httpx", "aiohttp",
                   "urllib", "selenium", "playwright", "stripe", "paypal"}
    for node in ast.walk(tree):
        mods = []
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods = [node.module]
        for m in mods:
            assert m.split(".")[0] not in banned_mods, (
                f"愿望模块 import 了「{m}」—— 她的能力止步于台词")


# ── 观测件纪律：判断链路坏了不许拖主链 ───────────────────────────

def test_judge_intake_swallows_api_error(store_dir):
    api = _FakeAPI(boom=True)
    assert _run(wl.judge_intake(api, _FakePM(), "大肥鱼",
                                [_item("深海鲸鱼抱枕测评")])) == 0
    assert wl.load_wishes("大肥鱼") == []


# ── 接线门禁：core 摄入后 / 回复后 真的会喊她（拓扑 + 行为）────────

def test_wiring_core_intake_tick_asks_her(store_dir, monkeypatch):
    """摄入落库后，core 真的把这一批拿去过她的眼光（不是只写了函数没人调）。"""
    from src.services import content_intake as ci
    from src.services import core_host as ch

    monkeypatch.setattr(ci, "_DIR", store_dir)
    monkeypatch.setattr(wl, "_DIR", store_dir)
    seen = []

    async def _fake_judge(api, pm, persona, items, now=None):
        seen.append((persona, [i["title"] for i in items]))
        return len(items)

    monkeypatch.setattr(wl, "judge_intake", _fake_judge)

    class _Prov:
        def available(self):
            return True

        def fetch(self, limit=3):
            return [_item("深海鲸鱼抱枕测评")]

    class _CM2:
        api_client = object()
        persona_manager = object()

    stack = ch.CoreStack(intake_provider=_Prov(), persona_names=["大肥鱼"],
                         chat_manager=_CM2())
    _run(ch.CoreRuntime(stack).intake_tick())
    assert seen == [("大肥鱼", ["深海鲸鱼抱枕测评"])], (
        "摄入落库了却没喊她看 —— 愿望清单永远是空的")


def test_wiring_post_reply_calls_flip():
    """回复后副作用里真的挂着愿望兑现判定（拓扑断言，防"写了没人调"）。"""
    from src.core.chat_parts import post_reply_fanout as prf
    src = inspect.getsource(prf)
    assert "maybe_flip_on_reply" in src, "回复后没挂愿望兑现判定"
    assert "PURESIS_WISHLIST" in src, "少了那条开关（与其它后台件同一条边界）"


def test_judge_intake_swallows_garbage(store_dir):
    api = _FakeAPI("我觉得挺好的，没有 JSON")
    assert _run(wl.judge_intake(api, _FakePM(), "大肥鱼",
                                [_item("深海鲸鱼抱枕测评")])) == 0


def test_top_wish_prefers_craving_then_recency(store_dir):
    now = __import__("datetime").datetime(2026, 10, 26, 10, 0)
    low = wl._new_entry({"item": "小鱼干", "craving": 0.2,
                         "from_title": "猫零食测评"}, now)
    high = wl._new_entry({"item": "蓝鲸玩偶", "craving": 0.9,
                          "from_title": "深海鲸鱼抱枕测评"}, now)
    wl._save("大肥鱼", [low, high])
    assert wl.top_wish("大肥鱼")["item"] == "蓝鲸玩偶"


def test_cap_rolls_oldest_out(store_dir, monkeypatch):
    monkeypatch.setattr(wl, "_CAP", 3)
    now = __import__("datetime").datetime(2026, 10, 26, 10, 0)
    items = [wl._new_entry({"item": f"东西{i}", "craving": 0.5,
                            "from_title": f"内容{i}"}, now) for i in range(5)]
    wl._save("大肥鱼", items[-3:])
    assert len(wl.load_wishes("大肥鱼")) == 3
    assert wl.load_wishes("大肥鱼")[-1]["item"] == "东西4"


def test_asked_status_survives_roundtrip(store_dir):
    entry = _seed_wish(store_dir)
    assert wl.mark_asked("大肥鱼", entry["id"]) is True
    assert wl.load_wishes("大肥鱼")[0]["asked_at"]
    assert wl.mark_asked("大肥鱼", "w-不存在") is False
