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
