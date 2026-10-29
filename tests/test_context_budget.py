# -*- coding: utf-8 -*-
"""上下文预算门禁 —— messages 侧 token 水位闸（2026-10-28，src/core/context_budget.py）

从 tests/test_prompt_budget_gate.py 拆出（2026-10-28）：那个文件守的是
system prompt 汇合点（PromptBuilder），本文件守历史消息那一侧的水位。
两条防线共用同一个窗口，守的却是两个不同的汇合点 —— 文件名与守的对象
一一对应，context_budget.py docstring 里的门禁索引才不悬空。

接线门禁在 tests/test_chat_manager.py:425（`_fit_context` 三条用例）：
只测 context_budget 本身不够 —— 把 ChatManager 里的接线删掉，那边要变红。

变异方式（应让对应条变红）:
  C-B1: _emoji_extra 改成 return 0（emoji 退回 other 桶，0.5 tok/个）
  C-B2: split_into_rounds 改成按 assistant 切
  C-B3: 主动消息处把 role != "user" 的单独开轮（不再挂上一轮）
  C-B4: trim_to_budget 去掉 before <= budget 的短路（无条件裁）
  C-B5: 裁到 system 也一起丢 / 最后一轮允许被丢
  C-B6: min_keep_rounds 改成 1 或 0
  C-B7: fit_messages 漏算 system_prompt 或 max_output_tokens
  C-B8: LOCAL_CONTEXT_WINDOW 改成 DEFAULT_CONTEXT_WINDOW
"""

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


def test_cb9_safety_ratio_is_locked():
    """SAFETY_RATIO 是"窗口 → 可用预算"的唯一杠杆（2026-10-29 findings）。

    调大：输出和下一轮没有落脚地，线上开始截断；调小：白扔上下文。
    0.72 是拿 128K×0.72≈92K 与 persona.max_tokens=12288 实测比对后定的。
    变异：改成 0.9 / 0.5 而本条不在 ⇒ 其余门禁全绿，线上才炸。
    """
    assert cb.SAFETY_RATIO == 0.72
    # 语义兜底：可用预算必须仍装得下最大输出 + 一轮对话
    usable = int(cb.DEFAULT_CONTEXT_WINDOW * cb.SAFETY_RATIO)
    assert usable >= 12_288 + 8_000, f"可用预算 {usable} 装不下输出+一轮"
    assert usable < cb.DEFAULT_CONTEXT_WINDOW, "比率没留任何余量"
