# -*- coding: utf-8 -*-
"""预算汇合点门禁 —— 「她到底看到了什么」必须可验收（2026-10-24）

背景（本门禁存在的理由，全部实测）:
  旧 P2 裁剪是断尾 + debug 级日志。银狼人设 P0 底座 ≈3022 tok（人设 2610 +
  语言技能 412），总预算 3200 —— P0+P1 无条件拼接必然超支，于是**每一轮**
  全部记忆段（突然想起/反思/情景记忆/检索记忆/长期印象）都被裁掉，
  一次都没到过模型眼前；而 data/chats.db 里 27 个会话 21 个是银狼。
  上游调检索召回（"中文短词召回"修复）全是在给一个到不了模型的输出
  做优化。详见 src/core/prompt_builder.py 模块 docstring。

新语义（2026-10-24 重排）:
  记忆/生活类段落 P2→P1 保送；配饰段逐段裁 + WARNING 可见；
  有效预算 = max(MAX_TOKENS, P0+P1 实占 + P2_ROOM)；P0+P1 超 HARD_CAP 打 ERROR。

变异方式（应让对应条变红）:
  G-B1: 把任一记忆段的 append 改回 ("p2", ...)
  G-B2a: 把逐段裁改回 break 断尾
  G-B2b: 把裁剪 WARNING 降回 debug / 删掉
  G-B3: effective_budget 改回固定 MAX_TOKENS
  G-B4: 恢复 contact_hint 在非主人分支里的第二处 append
  G-B5: 删掉 HARD_CAP 的 ERROR
  G-B6: 删掉每轮 INFO 装配摘要（批次 0-1）
  G-B7: game 段分层判定改成恒 p2 / 恒 p1（批次 0-2 模式感知）
"""

import logging
from types import SimpleNamespace

from config.default_personas import PERSONA_DETAILS, _build_system_prompt
from src.core.prompt_builder import PromptBuilder


# ══════════════════════════════════════════════════════════
#  假件（只实现被调用的方法，尺寸按真实生成器的量级给）
# ══════════════════════════════════════════════════════════

class _Mood:
    mood = "平静"

    def describe_for_prompt(self):
        return "## 你现在的心情\n有点无聊，想找点乐子"


class _Episodic:
    def get_episodes_for_prompt(self, limit=3):
        return "## 你还记得这些事\n- 他上次聊到换了新工作，压力大"


class _Mem:
    def build_deep_context(self, persona_name, query=None):
        return "- 他喜欢深夜聊天，讨厌早起"


def _realistic_kwargs():
    """四个 P1 记忆段 + 一个超大 P2 配饰段。记忆段尺寸对齐真实生成器
    （检索 limit=5 每条截 60 字、情景记忆 limit=3 等量级）。"""
    return dict(
        mood_engine=_Mood(),
        episodic=_Episodic(),
        mem=_Mem(),
        recalled_memory="- 上个月他提过想去吃那家新开的面馆",
        life_text="## 你最近的生活\n[昨天] 排位连跪三把，气得下线睡了",
        insights_text="## 你的反思\n最近说话太密了，该留白就留白",
        game_context="## 游戏上下文\n" + "他正在打三角洲行动，画面里有敌人和掩体。" * 60,
    )


# ── G-B1: 记忆/生活段必须保送 P1，四个人设全到场 ─────────────────────

def test_gb1_memories_reach_every_persona():
    """银狼是重点：P0≈3022 tok，旧固定预算 3200 下她的记忆一轮都没到场过。"""
    promoted = ("life", "recalled_memory", "insights", "episodic", "long_term_memory")
    markers = {
        "life": "## 你最近的生活",
        "recalled_memory": "## 你突然想起来的事",
        "insights": "## 你的反思",
        "episodic": "## 你还记得这些事",
        "long_term_memory": "自然印象和记忆",
    }
    for pid in PERSONA_DETAILS:
        audit = {}
        out = PromptBuilder.build(
            base_prompt=_build_system_prompt(pid, PERSONA_DETAILS[pid]),
            persona_name=pid,
            audit=audit,
            **_realistic_kwargs(),
        )
        tiers = {name: tier for tier, name in audit["sections"]}
        for name in promoted:
            assert tiers.get(name) == "p1", (
                f"[{pid}] 段 {name} 不在 P1（现为 {tiers.get(name)}）—— "
                "记忆/生活是产品主体，被降回可裁层了"
            )
            assert markers[name] in out, f"[{pid}] 输出里缺段: {markers[name]!r}"


# ── G-B2: 裁剪必须可见（WARNING），且逐段不连坐 ───────────────────────

def test_gb2_clipping_is_visible_and_does_not_behead(caplog):
    with caplog.at_level(logging.WARNING, logger="src.core.prompt_builder"):
        audit = {}
        out = PromptBuilder.build(
            base_prompt="你是银狼。",
            persona_name="银狼",
            life_text="## 你最近的生活\n在睡觉",
            game_context="## 游戏上下文\n" + "超长画面" * 1500,  # ≈5000 tok，远超任何预算
            correction_learner=None,
            rhythm_analyzer=SimpleNamespace(get_prompt_text=lambda: "## 对话节奏\n短句为主"),
            audit=audit,
        )
    # a) 大段被裁，且是 WARNING 不是 debug
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("game" in r.getMessage() for r in warns), (
        "裁剪发生了但没有 WARNING 提名 game —— 裁剪必须说出裁掉了谁"
    )
    assert any("没有到达模型" in r.getMessage() for r in warns)
    assert any(n == "game" for n, _ in audit["dropped_p2"])
    # b) 断尾禁令：game 之后的小段 rhythm 仍然在场
    assert "## 对话节奏" in out, (
        "rhythm 在超大的 game 之后被连坐裁掉 —— 裁剪必须逐段，不许断尾"
    )
    # c) 生活段（P1）不受任何裁剪影响
    assert "## 你最近的生活" in out


# ── G-B3: 有效预算随人设底座放大 ────────────────────────────────────

def test_gb3_effective_budget_scales_with_persona_base():
    audit = {}
    PromptBuilder.build(
        base_prompt=_build_system_prompt("silver_wolf", PERSONA_DETAILS["silver_wolf"]),
        persona_name="银狼",
        audit=audit,
        **_realistic_kwargs(),
    )
    assert audit["effective_budget"] >= audit["p0p1_tokens"] + PromptBuilder.P2_ROOM - 1, (
        "有效预算没有给配饰段留保底空间（P2_ROOM 失效）"
    )
    assert audit["effective_budget"] > PromptBuilder.MAX_TOKENS, (
        "银狼底座 3000+ tok，有效预算却还停在基础值 —— 动态预算失效，"
        "旧事故（配饰空间恒 0）回来了"
    )
    assert audit["total_tokens"] <= PromptBuilder.HARD_CAP


# ── G-B4: 非主人的 contact_hint 只注入一次 ─────────────────────────

def test_gb4_contact_hint_not_duplicated():
    hint = "## 正在跟你说话的人\nQQ好友·阿明（朋友）"
    contact = SimpleNamespace(
        is_owner=False,
        relationship=None,
        emotion_trend=None,
        user_profile=None,
        episodic=None,
        owner_facts=None,
        contact_id="qq:10001",
        as_prompt_hint=lambda: hint,
    )
    audit = {}
    out = PromptBuilder.build(
        base_prompt="你是银狼。",
        persona_name="银狼",
        contact_context=contact,
        audit=audit,
    )
    assert out.count(hint) == 1, (
        f"contact_hint 出现了 {out.count(hint)} 次 —— 2026-10-24 修掉的重复注入回来了"
    )
    tiers = {name: tier for tier, name in audit["sections"]}
    assert tiers.get("contact_who") == "p1"


# ── G-B6: 每轮装配必有 INFO 摘要（"没裁"也要可见）──────────────────

def test_gb6_info_summary_logged_every_build(caplog):
    """批次 0-1：WARNING 只在裁剪时出现，"健康"要有常态账本可比。

    变异方式（应让本条变红）：删掉 INFO 摘要，或降级为 debug。
    """
    with caplog.at_level(logging.INFO, logger="src.core.prompt_builder"):
        PromptBuilder.build(base_prompt="你是银狼。", persona_name="银狼",
                            life_text="## 你最近的生活\n在睡觉")
    infos = [r for r in caplog.records
             if r.levelno == logging.INFO and "prompt装配" in r.getMessage()]
    assert infos, "每轮装配必须有一条 INFO 摘要 —— 没裁也要可见"
    assert "全部在场" in infos[-1].getMessage() or "配饰" in infos[-1].getMessage()


# ── G-B7: 游戏上下文是模式感知的（游戏模式 P1 保送）─────────────────

def test_gb7_game_context_tier_depends_on_mode():
    """批次 0-2：游戏模式里"看得见你在打什么"是产品主体，升 P1；
    非游戏模式只算配饰（P2，可裁）。

    变异方式（应让本条变红）：把 game_tier 的判定改成恒 "p2"。
    """
    big_game = "## 游戏上下文\n" + "他在打三角洲，" * 700   # ≈3700 tok，必超基础预算

    audit_on = {}
    out_on = PromptBuilder.build(
        base_prompt="你是银狼。", persona_name="银狼",
        game_context=big_game, is_game_mode=True, audit=audit_on,
    )
    tiers_on = {name: tier for tier, name in audit_on["sections"]}
    assert tiers_on.get("game") == "p1", "游戏模式下 game 段必须 P1 保送"
    assert "他在打三角洲" in out_on, "游戏模式下超大的游戏上下文被裁了"
    assert not audit_on["dropped_p2"] or \
        all(n != "game" for n, _ in audit_on["dropped_p2"])

    audit_off = {}
    out_off = PromptBuilder.build(
        base_prompt="你是银狼。", persona_name="银狼",
        game_context=big_game, is_game_mode=False, audit=audit_off,
    )
    tiers_off = {name: tier for tier, name in audit_off["sections"]}
    assert tiers_off.get("game") == "p2", "非游戏模式 game 段只算配饰"
    assert not ("他在打三角洲" in out_off), "超大配饰段没被裁，用例前提失效"
    assert any(n == "game" for n, _ in audit_off["dropped_p2"])


# ── G-B5: P0+P1 超硬顶必须 ERROR ───────────────────────────────────

def test_gb5_hard_cap_raises_error(caplog, monkeypatch):
    monkeypatch.setattr(PromptBuilder, "HARD_CAP", 50)
    with caplog.at_level(logging.ERROR, logger="src.core.prompt_builder"):
        PromptBuilder.build(
            base_prompt="你是银狼。",
            persona_name="银狼",
            life_text="## 你最近的生活\n" + "过得非常充实，" * 50,
        )
    assert any("HARD_CAP" in r.getMessage() for r in caplog.records), (
        "身份段超顶没有 ERROR —— 静默超顶正是旧事故的形态"
    )


# ══════════════════════════════════════════════════════════
#  下半场：历史消息那一侧的水位（2026-10-28，src/core/context_budget.py）
#
#  上面七条守的是 system prompt；messages 此前完全没有上限。本地模型
#  n_ctx=32768，按 max_history//2 全量发就够顶爆 —— 顶爆是 provider 抛
#  异常，她那一轮回复直接消失。
#
#  变异方式（应让对应条变红）:
#    C-B1: _emoji_extra 改成 return 0（emoji 退回 other 桶，0.5 tok/个）
#    C-B2: split_into_rounds 改成按 assistant 切
#    C-B3: 主动消息处把 role != "user" 的单独开轮（不再挂上一轮）
#    C-B4: trim_to_budget 去掉 before <= budget 的短路（无条件裁）
#    C-B5: 裁到 system 也一起丢 / 最后一轮允许被丢
#    C-B6: min_keep_rounds 改成 1 或 0
#    C-B7: fit_messages 漏算 system_prompt 或 max_output_tokens
#    C-B8: LOCAL_CONTEXT_WINDOW 改成 DEFAULT_CONTEXT_WINDOW
# ══════════════════════════════════════════════════════════

from src.core import context_budget as cb


def _convo(pairs):
    """[("user","..."), ("assistant","...")] → API 形状的消息列表。"""
    return [{"role": r, "content": c} for r, c in pairs]


def _long_round(i, size=400):
    """一轮长对话：她说一大段、他回一大段。"""
    return [
        {"role": "user", "content": f"第{i}件事。" + "聊得很细，" * size},
        {"role": "assistant", "content": f"嗯{i}。" + "我记着呢，" * size},
    ]


def test_cb1_estimate_charges_emoji_like_a_tokenizer():
    """emoji 归在 other 桶里只算 0.5 tok，实际 tokenizer 吃 1~3 个。"""
    plain = "好好好"
    emojis = "😀😀😀"
    assert cb.estimate_text(emojis) > cb.estimate_text(plain), (
        "三个 emoji 的报价不高于三字中文 —— emoji 修正失效，"
        "她 emoji 密度高时会被系统性低估"
    )
    # 底色：estimate_tokens 给的 other/2 = int(1.5) = 1，修正补足到 2 tok/个。
    # 取整会吃掉 1（1 + int(3*2 - 1.5) = 5），按「每个至少 1.6 tok」验收。
    assert cb.estimate_text(emojis) >= 5
    assert cb.estimate_text("") == 0
    assert cb.estimate_message({"role": "user", "content": "在"}) > 0


def test_cb2_rounds_split_on_user():
    msgs = _convo([("user", "a"), ("assistant", "b"),
                   ("user", "c"), ("assistant", "d")])
    rounds = cb.split_into_rounds(msgs)
    assert len(rounds) == 2
    assert [m["content"] for m in rounds[0]] == ["a", "b"]
    assert [m["content"] for m in rounds[1]] == ["c", "d"]


def test_cb3_proactive_rides_with_previous_round():
    """她的主动消息没有对应 user —— 必须挂进上一轮，跟着一起被丢。"""
    msgs = _convo([("user", "a"), ("assistant", "b"),
                   ("assistant", "（她主动发的）"), ("user", "c"), ("assistant", "d")])
    rounds = cb.split_into_rounds(msgs)
    assert len(rounds) == 2, "主动消息被单独切成了一轮"
    assert [m["content"] for m in rounds[0]] == ["a", "b", "（她主动发的）"]

    # 历史从半截开始（开头是 assistant）也不能丢内容
    head = cb.split_into_rounds(_convo([("assistant", "断头"), ("user", "a")]))
    assert len(head) == 2 and head[0][0]["content"] == "断头"


def test_cb4_trim_drops_oldest_rounds_only_when_over():
    # 多轮但总量很小：覆盖「有得裁但不该裁」。单轮用例钉不住这条 —— 只有
    # 一轮时 while 的 len(rounds) > min_keep 就已经拦住了，换成无条件裁也绿。
    msgs = _convo([("user", "在吗"), ("assistant", "在"),
                   ("user", "忙吗"), ("assistant", "还行"),
                   ("user", "睡了吗"), ("assistant", "没")])
    assert cb.estimate_messages(msgs) < 200, "用例前提：这几轮本来就很小"
    keep = cb.trim_to_budget(msgs, budget=10_000)
    assert keep.clipped is False
    assert keep.messages == msgs, "没超预算却动了消息 —— 无条件裁"

    many = []
    for i in range(6):
        many.extend(_long_round(i))
    budget = cb.estimate_messages(many) // 3
    cut = cb.trim_to_budget(many, budget=budget)
    assert cut.clipped is True
    assert cut.dropped_rounds >= 1
    assert cut.dropped_tokens == cut.before_tokens - cut.after_tokens
    assert cut.after_tokens <= budget
    # 丢的是最旧的：最后一轮原样还在
    assert cut.messages[-1]["content"] == many[-1]["content"]
    assert cut.messages[-2]["content"] == many[-2]["content"]


def test_cb5_trim_keeps_system_and_last_round():
    msgs = [{"role": "system", "content": "[每日早报]\n今天有雨"}] + \
        [m for i in range(8) for m in _long_round(i)]
    cut = cb.trim_to_budget(msgs, budget=1)
    assert cut.messages[0]["role"] == "system", "system 被裁了"
    assert "每日早报" in cut.messages[0]["content"]
    assert cut.messages[-1] == msgs[-1], "最后一轮（这一轮要回的话）被裁了"
    assert cut.over_budget is True, "裁到保底轮数仍超时必须如实上报"


def test_cb6_trim_respects_min_keep_rounds():
    msgs = [m for i in range(10) for m in _long_round(i)]
    cut = cb.trim_to_budget(msgs, budget=1, min_keep_rounds=3)
    users = [m for m in cut.messages if m["role"] == "user"]
    assert len(users) == 3, f"保底轮数失效，只剩 {len(users)} 轮"

    # 默认值单独钉：传参那条走的是 min_keep_rounds 参数，钉不到常量。
    # 数字写死 2，不引用 cb.MIN_KEEP_ROUNDS —— 否则改了常量门禁跟着改。
    default_cut = cb.trim_to_budget(msgs, budget=1)
    default_users = [m for m in default_cut.messages if m["role"] == "user"]
    assert len(default_users) == 2, (
        f"默认保底轮数是 {len(default_users)} 轮，应为 2 —— "
        "留 1 轮等于前文全断，她接不上话"
    )


def test_cb7_fit_counts_system_prompt_and_output():
    """system prompt 和 messages 共享同一个窗口 —— 漏算它就白算。"""
    msgs = [m for i in range(6) for m in _long_round(i)]
    base = cb.fit_messages(msgs, provider="deepseek")
    fat = cb.fit_messages(msgs, provider="deepseek",
                          system_prompt="设定，" * 4000)
    assert fat.budget < base.budget, "system prompt 没进预算"
    assert fat.after_tokens <= fat.budget

    with_out = cb.fit_messages(msgs, provider="deepseek",
                               max_output_tokens=20_000)
    assert with_out.budget == base.budget - 20_000, "输出预留没进预算"


def test_cb8_local_window_is_the_real_32k():
    """本地 llama n_ctx=32768 是真会炸的那台，别拿 128K 的尺量它。"""
    assert cb.window_for("local", is_local=True) == cb.LOCAL_CONTEXT_WINDOW
    assert cb.LOCAL_CONTEXT_WINDOW == 32_768
    assert cb.window_for("deepseek") == 128_000
    assert cb.window_for("claude") == 200_000
    assert cb.window_for("谁知道这是什么") == cb.DEFAULT_CONTEXT_WINDOW
    assert cb.window_for("claude", override=8_000) == 8_000

    # 真实体量：200 条长消息塞给本地模型 → 必须被裁到预算内
    msgs = [m for i in range(100) for m in _long_round(i, size=200)]
    cut = cb.fit_messages(msgs, provider="local", is_local=True,
                          system_prompt="你是银狼。" * 400,
                          max_output_tokens=512)
    assert cut.clipped is True
    assert cut.after_tokens <= cut.budget < 32_768
    assert cut.messages[-1] == msgs[-1]
