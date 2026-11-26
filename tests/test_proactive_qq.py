# -*- coding: utf-8 -*-
"""「她先开口 + 她看得出主人不对劲」门禁（2026-10-26）

设计总纲（用户定调）：所有判断归她——观察员只记账不拍板，行为全部出自
她的生成。物理护栏（频率/渠道存在性/频控）管执行节奏，不管意愿。

变异方式（应让对应条变红）:
  G-P1: owner_state 里加 sink/outbox 调用（观察员出手 = 代替她决定）
  G-P2: 观察块夹带指令（"你应该去求助"进 prompt = 剧本）
  G-P3: group_autonomy 关着时群渠道仍然可用（不存在的选项被造出来）
  G-P4: owner_uin 为空仍然投递（瞎猜收件人）
  G-P5: 观察块存在时绕过 ProactiveSystem（想说话就说话 = 无节奏）
  G-P6: 群频控失效（同波连环求助）
  G-C1: 渠道标记解析错位（她选的渠道不被尊重）
"""

import asyncio

from src.services.owner_state import OwnerStateTracker
from src.services.proactive_qq import ProactiveQq


def _run(coro):
    return asyncio.run(coro)


class _Settings:
    def __init__(self, owner_uin="10000", group_autonomy=False):
        self.owner_uin = owner_uin
        self.group_autonomy = group_autonomy


class _Proactive:
    """ProactiveSystem 替身：check 返回 None = 没有说话的余地。"""

    def __init__(self, topic=None):
        self._topic = topic

    last_group = None

    def group_contact_at(self):
        return self.last_group

    def check(self):
        return self._topic

    def reserve(self, topic):
        return True

    def queue_delivery(self, topic):
        return True

    def release(self, topic):
        pass


class _Session:
    persona_id = "银狼"


class _R:
    def __init__(self, text):
        self.content = text


class _CM:
    """只实现 fire() 用到的面。生成内容固定，供渠道断言。"""

    def __init__(self, reply, topic=None, sink=None):
        self.current_session = _Session()
        self._proactive = _Proactive(topic)
        self._sink = sink
        self._reply_text = reply
        self.switched_to = []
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


class _Sink:
    def __init__(self):
        self.sent = []

    def submit_reply(self, contact_id, text, *, proactive=None):
        self.ticket = proactive
        self.sent.append((contact_id, text))
        return 1


# ── G-P1 · 观察员只记账不拍板（拓扑断言，AST 级——docstring 提及不算） ──

def test_gp1_tracker_never_sends():
    """观察员代码里不允许出现发送调用——它只是账本。

    AST 断言而非文本：docstring 里讨论"不该有 outbox"是设计说明，
    真正的禁令是**代码里出现调用**。
    """
    import ast
    import inspect
    from src.services import owner_state

    tree = ast.parse(inspect.getsource(owner_state))
    banned_names = {"submit_reply", "submit_voice", "send_private_msg",
                    "get_qq_reply_sink", "QqReplySink"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "attr", None) or getattr(func, "id", None)
            assert name not in banned_names, (
                f"观察员模块出现发送调用「{name}」——它在替她做决定"
            )


def test_gp1b_tracker_note_returns_none_and_records():
    """note() 只记账：返回 None（没有"状态判定"这种产出物）。"""
    from datetime import datetime
    t = OwnerStateTracker()
    for i in range(6):
        r = t.note("哈哈哈哈哈哈哈哈哈哈哈哈", now=datetime(2026, 10, 26, 2, i))
    assert r is None
    obs = t.observations_for_prompt(now=datetime(2026, 10, 26, 2, 6))
    assert "刷屏" in obs


# ── G-P2 · 观察块是事实不是指令 ─────────────────────────────

def test_gp2_observations_carry_no_instructions():
    """观察块只陈述事实——"应该/赶紧/快去求助"这类指令词出现即红。"""
    from datetime import datetime
    t = OwnerStateTracker()
    for i in range(6):
        t.note("救命 我不行了 呜呜呜 好难受", now=datetime(2026, 10, 26, 2, i))
    obs = t.observations_for_prompt(now=datetime(2026, 10, 26, 2, 6))
    for banned in ("应该", "赶紧", "快去", "必须", "建议你"):
        assert banned not in obs
    assert obs.startswith("-") or obs == ""


def test_gp2b_fire_prompt_facts_only(tmp_path=None):
    """fire() 的生成语境：观察块有"由你自己决定"，无指令句式。"""
    from datetime import datetime
    t = OwnerStateTracker()
    for i in range(6):
        t.note("醉了 好爱你 嘿嘿嘿嘿嘿嘿", now=datetime(2026, 10, 26, 2, i))
    sink = _Sink()
    cm = _CM("嗯。", topic={"content": "想找主人"}, sink=sink)
    pq = ProactiveQq(_Settings(), cm, owner_state=t)
    _run(pq.fire(now=datetime(2026, 10, 26, 2, 6)))
    assert cm.added, "生成没发生"
    body = cm.added[0]
    assert "由你自己决定" in body
    assert "你应该去" not in body and "快去求助" not in body


# ── G-P3 · 群渠道的物理存在性 ────────────────────────────────

def test_gp3_group_channel_absent_when_autonomy_off():
    """group_autonomy 关着：她写了 [给群：...] 也不会投——选项不存在。"""
    sink = _Sink()
    cm = _CM("主人不对劲。[给群：谁来帮我看看主人]",
             topic={"content": "想找主人"}, sink=sink)
    pq = ProactiveQq(_Settings(group_autonomy=False), cm,
                     group_id="1129168602")
    _run(pq.fire())
    assert all(cid != "qq:group:1129168602" for cid, _ in sink.sent)
    assert any(cid == "qq:10000" for cid, _ in sink.sent), "主人线不该被丢"


def test_gp3b_group_channel_works_when_autonomy_on():
    sink = _Sink()
    cm = _CM("[给群：谁来帮我看看主人]",
             topic={"content": "想找主人"}, sink=sink)
    pq = ProactiveQq(_Settings(group_autonomy=True), cm,
                     group_id="1129168602")
    _run(pq.fire())
    assert any(cid == "qq:group:1129168602" for cid, _ in sink.sent)


# ── G-P4 · 没有收件人就不发 ─────────────────────────────────

def test_gp4_no_owner_uin_no_delivery():
    sink = _Sink()
    cm = _CM("在吗", topic={"content": "想找主人"}, sink=sink)
    pq = ProactiveQq(_Settings(owner_uin=""), cm)
    result = _run(pq.fire())
    assert result is None and not sink.sent


# ── G-P5 · 护栏穿透：没有余地就不生成 ───────────────────────

def test_gp5_no_proactive_allowance_no_generation():
    """ProactiveSystem 没给余地（check()=None）且无观察事实 → 不生成。"""
    sink = _Sink()
    cm = _CM("嗯", topic=None, sink=sink)
    pq = ProactiveQq(_Settings(), cm, owner_state=OwnerStateTracker())
    result = _run(pq.fire())
    assert result is None and not cm.added and not sink.sent


# ── G-P6 · 群求助频控 ────────────────────────────────────────

def test_gp6_group_help_rate_limited():
    """同一波观察里群里至多一条——她的意愿可以重复，物理只放行一次。"""
    sink = _Sink()
    cm = _CM("[给群：谁来帮我看看主人]",
             topic={"content": "想找主人"}, sink=sink)
    pq = ProactiveQq(_Settings(group_autonomy=True), cm,
                     group_id="1129168602")
    _run(pq.fire())
    from datetime import datetime
    cm._proactive.last_group = datetime.now()  # 第一条已经由渠道确认
    _run(pq.fire())   # 两拍之内第二次
    group_sends = [1 for cid, _ in sink.sent if cid == "qq:group:1129168602"]
    assert len(group_sends) == 1, f"群被投了 {len(group_sends)} 次——频控失效"


# ── G-C1 · 渠道解析尊重她的选择 ─────────────────────────────

def test_gc1_channel_split_respects_her_choice():
    owner, group = ProactiveQq._split_channels(
        "主人你还好吗。[给群：谁能去看看我主人]")
    assert "还好吗" in owner and "给群" not in owner
    assert "看看我主人" in group


def test_gc1b_no_marker_means_owner_only():
    owner, group = ProactiveQq._split_channels("困了。晚安。")
    assert owner == "困了。晚安。" and group == ""
