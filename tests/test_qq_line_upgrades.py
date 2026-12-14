# -*- coding: utf-8 -*-
"""QQ 线五件升级门禁（2026-10-28，逆向 qq-bridge 借来的机制）

RB-1  收包健康：心跳挂账 / good 自评 / 边沿告警只翻一次 / 断开复位
RB-5  收包健康快照落盘进 state 文件（健康面板跨进程读的就是它）
RB-2  引用与合并转发注入正文最前（不再丢弃）
RB-3  引用解析：get_msg → [引用 名字：原文]；失败退 [引用消息]
RB-4  转发解析：get_forward_msg → 展开文本；空 → 空
SB-1  分条：换行/全角空格 = 分条，500 字句界硬拆，无标记单条
SB-2  出站分段接了分条（文本行拆、表情行不动）
SB-3  约定文本教的记号 = split_bubbles 认的记号（双侧耦合，单改一边必红）
PB-1  QQ 联系人注入分条约定，群聊再注指向性；桌面主人两段都不出现
SL-1  黑话学习：候选→查证→落成普通记忆（keywords 带词）；重复/UNKNOWN/搜索挂=不学
SL-2  水位推进；新消息不足不动；会话缩短归零跳过
SL-3  接线：core 拍钟注册 + kill switch 同源
RB-6  落盘节流 30s 锁死（健康面板"至多 ~60s 陈旧"的推导依据）
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from src.core.contact_context import ContactContext
from src.core.prompt_builder import (
    GROUP_DIRECTION_RULE,
    QQ_BURST_RULE,
    PromptBuilder,
)
from src.models.chat_message import ChatMessage, ChatSession
from src.services import slang_learner as sl
from src.services.qq_bridge import QqBridge, QqBridgeSettings, _segments_text
from src.services.qq_sender import QqReplySink, split_bubbles
from src.services.storage_service import StorageService
from src.utils.atomic_json import load_json_or

PERSONA = "银狼"


def _settings() -> QqBridgeSettings:
    return QqBridgeSettings(
        enabled=True, mode="L0", listen_host="127.0.0.1", listen_port=0,
        token="t", owner_uin="10000", persona=PERSONA, self_uin="99999",
    )


def _bridge() -> QqBridge:
    class _Gate:
        def submit(self, *a, **k):
            return 1

        def drain(self, *a, **k):
            return {}

        def pending_count(self):
            return 0

    return QqBridge(_settings(), _Gate(), state_path=str(
        Path("/tmp") / "qq_line_upgrades_state.json"))


# ── RB: 收包健康 ─────────────────────────────────────────────

def test_rb1_health_signals_and_edges():
    b = _bridge()
    b._connected = 1
    # 没有任何帧时：连着但无从判断 → 不 degraded
    snap = b.receive_health()
    assert snap["connected"] and not snap["degraded"]
    # 心跳正常 + good=true → 健康
    b._note_packet({"post_type": "meta_event", "meta_event_type": "heartbeat",
                    "interval": 30000, "status": {"good": True}})
    assert b.receive_health()["good"] is True
    assert not b.receive_health()["degraded"]
    # 上游自报 good=false → degraded，且 hint 指向上游
    b._note_packet({"post_type": "meta_event", "meta_event_type": "heartbeat",
                    "interval": 30000, "status": {"good": False}})
    snap = b.receive_health()
    assert snap["degraded"] and "NapCat" in snap["hint"]
    # 边沿触发：连续两拍只告一次
    b.check_receive_health()
    assert b._health_degraded
    b.check_receive_health()
    assert b._health_degraded
    # 恢复 → 复位
    b._note_packet({"post_type": "meta_event", "meta_event_type": "heartbeat",
                    "interval": 30000, "status": {"good": True}})
    b.check_receive_health()
    assert not b._health_degraded
    # 心跳静默（3 倍间隔无心跳）→ 另一类 degraded，措辞讲"链路/进程"
    b._last_heartbeat_at = 0.0
    b._note_packet({"post_type": "message"})
    b._last_heartbeat_at = datetime.now().timestamp() - 1000
    snap = b.receive_health()
    assert snap["heartbeat_silent"] and snap["degraded"]
    assert "卡死" in snap["hint"]
    # 断开 → 复位且不告
    b._connected = 0
    b.check_receive_health()
    assert not b._health_degraded


def test_rb2_quote_and_forward_lead_the_text():
    msg = [
        {"type": "reply", "data": {"id": "777"}},
        {"type": "forward", "data": {"id": "fwd-1"}},
        {"type": "text", "data": {"text": "哈哈笑死"}},
    ]
    text, _ = _segments_text(
        msg, quote_text="[引用 张三：笑不活了]", forward_text="[合并转发：李四: 冲]")
    assert text.startswith("[引用 张三：笑不活了][合并转发：李四: 冲]")
    assert "哈哈笑死" in text


def test_rb3_resolve_reply_formats_and_falls_back():
    b = _bridge()

    async def fake_call(action, params=None, timeout=15.0):
        assert action == "get_msg" and params["message_id"] == "777"
        return {"sender": {"card": "张三", "nickname": "zhang"},
                "raw_message": "笑不活了\n第二行"}

    b.call_action = fake_call
    assert asyncio.run(b._resolve_reply("777")) == "[引用 张三：笑不活了 第二行]"

    async def bad_call(action, params=None, timeout=15.0):
        raise RuntimeError("没这消息")

    b.call_action = bad_call
    assert asyncio.run(b._resolve_reply("404")) == "[引用消息]"


def test_rb4_resolve_forward_expands_and_caps():
    b = _bridge()
    nodes = [{"sender": {"card": f"群友{i}"}, "raw_message": f"第{i}句话"}
             for i in range(12)]

    async def fake_call(action, params=None, timeout=15.0):
        assert action == "get_forward_msg"
        return {"messages": nodes}

    b.call_action = fake_call
    text = asyncio.run(b._resolve_forward("fwd-1"))
    assert text.startswith("[合并转发：群友0: 第0句话")
    assert "第0句话" in text and "群友9" in text
    assert "群友10" not in text and "群友11" not in text

    async def empty_call(action, params=None, timeout=15.0):
        return {"messages": []}

    b.call_action = empty_call
    assert asyncio.run(b._resolve_forward("fwd-2")) == ""


def test_rb5_receive_health_snapshot_persists(tmp_path):
    """健康快照必须并进 state 文件 —— 健康面板在**另一个进程**里，只有文件够得着。

    变异：删掉 `check_receive_health` 里的 `_persist_receive_health` 调用 ⇒ 本条红。
    """
    b = _bridge()
    b._state_path = str(tmp_path / f"{PERSONA}_bridge_state.json")
    b._connected = 1
    b._note_packet({"post_type": "meta_event", "meta_event_type": "heartbeat",
                    "interval": 30000, "status": {"good": True}})
    b.check_receive_health()
    snap = (load_json_or(b._state_path, {}) or {}).get("receive_health")
    assert isinstance(snap, dict), "健康快照没落盘 —— 面板那行将永远显示『没有记录』"
    assert snap["at"] and snap["degraded"] is False

    # 翻转成坏 → force 立即写（不吃 30s 节流），hint 跟着进文件
    b._note_packet({"post_type": "meta_event", "meta_event_type": "heartbeat",
                    "interval": 30000, "status": {"good": False}})
    b.check_receive_health()
    snap = (load_json_or(b._state_path, {}) or {}).get("receive_health")
    assert snap["degraded"] is True and "NapCat" in snap["hint"]


# ── SB: 分条 ────────────────────────────────────────────────

def test_sb1_split_bubbles():
    assert split_bubbles("你好呀") == ["你好呀"]
    assert split_bubbles("第一句\n第二句") == ["第一句", "第二句"]
    assert split_bubbles("冲了　你随意") == ["冲了", "你随意"]
    long_text = "这是一句话。" * 120          # 720 字
    bubbles = split_bubbles(long_text)
    assert len(bubbles) >= 2
    assert all(len(b) <= 500 for b in bubbles)
    joined = "".join(bubbles)
    assert joined == long_text               # 内容一字不丢
    assert split_bubbles("") == []


def test_sb2_outbound_segments_splits_text_keeps_sticker():
    sink = QqReplySink(outbox=None, contact_registry={}, persona=PERSONA)
    segs = sink._outbound_segments("先看这个\n再看那个[表情包:bqb_x]后记")
    texts = [c for k, c in segs if k == "text"]
    # 换行 + 表情标记都成了行边界：三段文本各自成行（标签无本地图时按
    # 既有纪律丢弃，但边界效应在——文本行是围着它切开的）
    assert texts == ["先看这个", "再看那个", "后记"]


def test_sb3_rule_and_sender_agree_on_markers():
    """[QQ 发送约定] 教的记号必须就是 split_bubbles 认的记号。

    两侧是各自独立测试钉的（SB-1 钉发送层字面量、PB-1 import 常量）——
    单改一边两边都还绿，不认的标记会原样飞出去。这条把两边**互相**钉住：
    变异一：QQ_BURST_RULE 里「　」改成别的记号（不同步改发送层）⇒ 红；
    变异二：split_bubbles 加逗号拆分（不同步改约定文本）⇒ 红。
    """
    import re as _re
    marks = _re.findall(r"「(.+?)」", QQ_BURST_RULE)
    assert marks == ["　"], f"约定文本教的分条记号变了：{marks}"
    assert "换行" in QQ_BURST_RULE, "约定里『换行』这条记号被删了"
    for m in marks:
        assert split_bubbles(f"甲{m}乙") == ["甲", "乙"], (
            f"约定教了 {m!r} 但发送层不认 —— 她会发出带着死记号的一条")
    assert split_bubbles("甲\n乙") == ["甲", "乙"], "约定教了换行但发送层不认"

    # 反向：没被教进约定的常见标点，发送层不许自作主张拆
    for sep in ("，", "。", "；", "、", " ", "！"):
        assert split_bubbles(f"甲{sep}乙") == [f"甲{sep}乙"], (
            f"发送层拆了约定没教的 {sep!r} —— 约定文本与实现脱节")


# ── PB: 提示注入 ────────────────────────────────────────────

def _ctx(**kw):
    return ContactContext(**kw)


def test_pb1_prompt_hints_by_contact_type():
    base = "你是一名人设。"
    # 群聊：两段都有
    out = PromptBuilder.build(
        base, PERSONA,
        contact_context=_ctx(conversation_contact_id="qq:group:123",
                             is_group=True, trust_tier=2))
    assert QQ_BURST_RULE in out and GROUP_DIRECTION_RULE in out
    # QQ 私聊：只有分条约定
    out = PromptBuilder.build(
        base, PERSONA,
        contact_context=_ctx(conversation_contact_id="qq:10001",
                             trust_tier=2))
    assert QQ_BURST_RULE in out and GROUP_DIRECTION_RULE not in out
    # 主人（桌面/私聊）：两段都不出现 —— 主人提示逐字节纪律
    out = PromptBuilder.build(
        base, PERSONA,
        contact_context=_ctx(conversation_contact_id="owner:银狼",
                             trust_tier=0))
    assert QQ_BURST_RULE not in out and GROUP_DIRECTION_RULE not in out


# ── SL: 黑话学习 ────────────────────────────────────────────

class _FakeAPI:
    """按序回话：候选判定 → （每词一次）释义判定。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def chat(self, messages=None, persona=None, scene=None):
        self.calls.append({"content": messages[0]["content"],
                           "scene": scene,
                           "system": getattr(persona, "system_prompt", "")})
        return self.replies.pop(0) if self.replies else "UNKNOWN"


class _FakePM:
    def get_persona(self, name):
        return SimpleNamespace(name=name, system_prompt="", temperature=0.7)


class _CM:
    def __init__(self, storage, api):
        self.storage = storage
        self.api_client = api
        self.persona_manager = _FakePM()


def _seed_group(st, contact_id, texts):
    # 时间戳必须各不相同：save_session 增量写按 (timestamp, role, content)
    # 去重，全同时间戳的重复消息会被吃掉只剩一条
    base = datetime.now()
    msgs = [ChatMessage(role="user", content=t,
                        timestamp=base.replace(microsecond=i * 1000),
                        metadata={})
            for i, t in enumerate(texts)]
    msgs.append(ChatMessage(role="assistant", content="好的",
                            timestamp=base.replace(microsecond=len(texts) * 1000 + 1),
                            metadata={}))
    session = ChatSession(id=f"s-{contact_id}", title=contact_id,
                          persona_id=PERSONA, messages=msgs,
                          metadata={"contact_id": contact_id})
    assert st.save_session(session)
    return session


def _sl_ctx(tmp_path, monkeypatch):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    monkeypatch.setattr(sl, "_DIR", tmp_path / "slang")
    return st


def test_sl1_learns_into_plain_memory(tmp_path, monkeypatch):
    st = _sl_ctx(tmp_path, monkeypatch)
    _seed_group(st, "qq:group:123",
                ["这个新梗真的绝绝子新版了"] * 5 + ["随便聊聊"])
    api = _FakeAPI([
        '[{"term": "绝绝子新版", "example": "这个新梗真的 lol 了"}]',
        "形容特别好、值得冲，是夸赞用法。",
    ])
    import src.tools.builtin_web as bw
    monkeypatch.setattr(bw, "search_web", _fake_search)
    monkeypatch.setattr("src.services.slang_learner.search_web",
                        _fake_search, raising=False)
    # 模块内是延迟 import，直接 monkeypatch builtin_web.search_web 即可
    learned = asyncio.run(sl.learn_due(_CM(st, api), PERSONA))
    assert learned == ["绝绝子新版"]
    rows = st.search_memories(PERSONA, ["绝绝子新版"], limit=3, owner_id="qq:group:123")
    assert rows and "网络用语" in rows[0]["ai_msg"]
    assert not st.search_memories(PERSONA, ["绝绝子新版"], owner_id="qq:group:456")
    # 客观抽取：剥离人格（system 是抽取器不是她）+ extract 场景
    assert api.calls and "信息抽取器" in api.calls[0]["system"]
    assert all(c["scene"] == "extract" for c in api.calls)
    # 水位已推进：再跑一轮不重学（没有新消息）
    learned2 = asyncio.run(sl.learn_due(_CM(st, _FakeAPI([])), PERSONA))
    assert learned2 == []


def _fake_search(query):
    async def _inner(q):
        return [{"title": "词解", "url": "https://example.com/x",
                 "snippet": "形容特别好"}], "必应"
    return _inner(query)


def test_sl2_unknown_and_search_failure_do_not_learn(tmp_path, monkeypatch):
    st = _sl_ctx(tmp_path, monkeypatch)
    _seed_group(st, "qq:group:123", ["又是一堆群聊里的神秘词"] * 6)
    import src.tools.builtin_web as bw
    # 搜索挂 → 不学，且不烧释义调用
    api = _FakeAPI(['[{"term": "神秘词", "example": "又是一堆群聊"}]'])
    monkeypatch.setattr(bw, "search_web", lambda q: (_async_fail(q)))
    assert asyncio.run(sl.learn_due(_CM(st, api), PERSONA)) == []
    assert len(api.calls) == 1
    # 模型说 UNKNOWN → 不学
    api2 = _FakeAPI(['[{"term": "神秘词", "example": "又是一堆群聊"}]',
                     "UNKNOWN"])
    monkeypatch.setattr(bw, "search_web", _fake_search)
    assert asyncio.run(sl.learn_due(_CM(st, api2), PERSONA)) == []
    assert st.search_memories(PERSONA, ["神秘词"], limit=1) == []


async def _async_fail(q):
    raise RuntimeError("断网")


def test_sl3_wiring_and_kill_switch(tmp_path, monkeypatch):
    st = _sl_ctx(tmp_path, monkeypatch)
    # 接线：core 拍钟注册 + kill switch 与未来任务同一把尺
    root = Path(__file__).resolve().parents[1]
    core_src = (root / "src" / "services" / "core_host.py").read_text(
        encoding="utf-8")
    assert "self.slang_tick" in core_src and "SLANG_TICK_SEC" in core_src
    assert "PURESIS_SLANG" in core_src


def test_rb6_state_save_throttle_is_locked():
    """落盘节流 30s 是健康面板"至多 ~60s 陈旧"承诺的推导依据（2× 节流）。

    变异：改成 5 或 600 而本条不在 ⇒ 面板新鲜度承诺失真而门禁全绿。
    """
    from src.services import qq_bridge as qb
    assert qb.BRIDGE_STATE_SAVE_S == 30.0
    assert qb.BRIDGE_STATE_SAVE_S * 2 <= 120, "面板陈旧上限承诺不能超过 2 分钟"


# ── 黑话从「词典」变成「嘴边的话」（2026-11-02）──────────────────
#
# 原实现只问释义，落进记忆的是「X 的意思是 Y」—— 她于是「知道」这个词，
# 说出口的仍是通用表达。要的是能直接搬进句子的用法，所以判定同时产出一句
# 她自己的话。变异：把例句要求删掉 / 落记忆时不带 sample ⇒ 下面两条必须红。

def test_sl4_verdict_carries_a_usable_sample(tmp_path, monkeypatch):
    st = _sl_ctx(tmp_path, monkeypatch)
    _seed_group(st, "qq:group:123", ["这波操作有点抽象"] * 6)
    api = _FakeAPI([
        '[{"term": "抽象", "example": "这波操作有点抽象"}]',
        "释义：形容离谱、让人看不懂。\n例句：这波真抽象",
    ])
    import src.tools.builtin_web as bw
    monkeypatch.setattr(bw, "search_web", _fake_search)
    learned = asyncio.run(sl.learn_due(_CM(st, api), PERSONA))
    assert learned == ["抽象"]
    rows = st.search_memories(PERSONA, ["抽象"], limit=3)
    assert "她自己会这样用" in rows[0]["ai_msg"]
    assert "这波真抽象" in rows[0]["ai_msg"]
    # 提示词必须真的要求那两行，否则模型只会回释义
    prompt = sl._judge_prompt("抽象", "这波操作有点抽象", "资料")
    assert "例句：" in prompt and "释义：" in prompt


def test_sl5_format_drift_falls_back_instead_of_dropping_the_word():
    """模型不守格式时退回只存释义 —— 退回旧效果，但不能因此丢词。"""
    assert sl._split_verdict("形容特别好，值得冲。") == ("形容特别好，值得冲。", "")
    assert sl._split_verdict("释义：形容离谱\n例句：这波真抽象") == (
        "形容离谱", "这波真抽象")
    # 引号是模型常带的壳，剥掉才不会在记忆里出现「「这波」」
    assert sl._split_verdict("释义：形容离谱\n例句：「这波真抽象」")[1] == "这波真抽象"


def test_group_words_reach_the_right_prompt_after_learning_and_consolidation(tmp_path, monkeypatch, memory_prompt_base):
    from src.services.memory_consolidator import MemoryConsolidator
    import src.tools.builtin_web as bw

    storage = _sl_ctx(tmp_path, monkeypatch)
    monkeypatch.setattr(bw, "search_web", _fake_search)
    first, second, newest = "qq:group:123", "qq:group:456", "qq:group:789"
    _seed_group(storage, first, ["这是鳞币"] * 6)
    _seed_group(storage, newest, ["随便聊聊"])
    api = _FakeAPI(['[{"term":"鳞币"}]', "释义：鳞片形状的纪念币\n例句：给我也铸一枚"])
    assert asyncio.run(sl.learn_due(_CM(storage, api), PERSONA)) == ["鳞币"]
    _seed_group(storage, second, ["又有鳞币了"] * 6)
    api = _FakeAPI(['[{"term":"鳞币"}]', "释义：周末聚餐时发的饭票\n例句：先发饭票再开桌"])
    assert asyncio.run(sl.learn_due(_CM(storage, api), PERSONA)) == ["鳞币"]
    assert MemoryConsolidator()._merge_similar(PERSONA, storage) == 0
    storage.save_memory(PERSONA, "灯塔项目的桌面私聊", "主人在桌面的私事", ["灯塔", "项目"], [],
                        significance=0.9, owner_id=f"owner:{PERSONA}", visibility="private")

    def prompt(contact_id=None, query="怎么又说鳞币啊", audit=None):
        context = ContactContext(owner_id=contact_id, is_group=True, trust_tier=0) if contact_id else None
        return PromptBuilder.build(memory_prompt_base, PERSONA, user_query=query, storage=storage,
                                   contact_context=context, audit=audit)

    audit = {}
    first_prompt = prompt(first, audit=audit)
    assert ("p1", "conversation_knowledge") in audit["sections"]
    assert "鳞片形状的纪念币" in first_prompt and "周末聚餐" not in first_prompt
    assert "主人在桌面的私事" not in prompt(first, "之前的灯塔项目怎么样了")
    assert "周末聚餐时发的饭票" in prompt(second)
    assert "本群用语" not in prompt(newest)
    assert "鳞片形状的纪念币" not in prompt()
    assert "主人在桌面的私事" in prompt(query="之前的灯塔项目怎么样了")
    assert "本群用语" not in prompt(first, "吃饭没有")

    row = sl.matching_group_slang(storage, PERSONA, first, "鳞币")[0]
    storage.update_memory_policy(row["id"], proactive_use="no")
    assert "鳞片形状的纪念币" not in prompt(first)
