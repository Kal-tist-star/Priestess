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

import pytest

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
    def build_context(self, persona_name, query=None):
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


def test_current_topic_notes_are_relevant_and_reach_dafeiyu():
    question = "我喊了一遍咒语糖葫芦，店员说我少念了一层。"
    audit = {}
    dafeiyu = PromptBuilder.build("角色", "大肥鱼", user_query=question, audit=audit)
    assert ("p1", "conversation_knowledge") in audit["sections"]
    assert "一长串配料" in dafeiyu and "jingxuan.douyin.com" in dafeiyu
    assert "9050 Pro" not in dafeiyu
    assert "当前话题背景" not in PromptBuilder.build("角色", "银狼", user_query=question)
    assert "当前话题背景" not in PromptBuilder.build("角色", "大肥鱼", user_query="嘉豪今天帮我拿快递了")
    assert "11:56" in PromptBuilder.build("角色", "大肥鱼", user_query="神舟24号几点对接？")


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


# ── 收尾风格约束（F-009，2026-10-29）────────────────────────────
#
# 真模型实测：`scripts/sim` 跑 replay-002 十轮，加权 1.85 → fail，扣分全在
# persona/tone：客服腔开场、每轮 emoji、平均句长 48 字。约束（`emoji_discipline`）
# 本来就在 P0，但它在系统提示第 ~240 行、后面压着二十来段记忆，等于写在开头 ——
# 模型读到的尾部不是「怎么说话」。
#
# 这组钉三件事：文案本身还在、它**永远在最后**（位置就是它的全部作用）、
# 预算再紧也不裁它（它没进 sections，不参与 P2 裁剪）。
#
# 单独一个文件只为了一条门禁不值得占一个档位名额，所以并进这里。
from src.core.prompt_builder import build_style_tail  # noqa: E402

_STYLE_PERSONA = "银狼"


def test_style_tail_mentions_persona_by_name():
    tail = build_style_tail(_STYLE_PERSONA)
    assert f"「{_STYLE_PERSONA}」" in tail
    # 空人设不许拼出「「」」这种空壳
    assert "「她」" in build_style_tail("")


@pytest.mark.parametrize("phrase", [
    "客服腔",        # tone 维扣分的主因
    "emoji 默认一个都不加",   # 实测每轮都带
    "每条气泡单独一行",        # 文本与 QQ 气泡之间的协议
    "沿用对方需要的格式",      # 帮忙改文字或写步骤时能交付完整内容
])
def test_style_tail_keeps_the_specific_rules(phrase):
    assert phrase in build_style_tail(_STYLE_PERSONA)


def test_style_tail_is_the_very_last_thing_in_prompt():
    prompt = PromptBuilder.build(base_prompt="你是银狼，一个话很少的人。",
                                 persona_name=_STYLE_PERSONA)
    tail = build_style_tail(_STYLE_PERSONA)
    assert prompt.endswith(tail), "收尾约束必须在最后一段"
    # 只出现一次：重复注入等于把它又推到中间去
    assert prompt.count(tail) == 1


def test_style_tail_survives_a_starved_budget(monkeypatch):
    """P2 全被裁光时它仍然在 —— 它没进 sections，不参与预算判断。"""
    monkeypatch.setattr(PromptBuilder, "MAX_TOKENS", 10)
    monkeypatch.setattr(PromptBuilder, "P2_ROOM", 1)
    prompt = PromptBuilder.build(base_prompt="你是银狼。", persona_name=_STYLE_PERSONA)
    assert prompt.endswith(build_style_tail(_STYLE_PERSONA))


def test_audit_records_style_tail():
    audit = {}
    PromptBuilder.build(base_prompt="你是银狼。", persona_name=_STYLE_PERSONA, audit=audit)
    assert audit.get("style_tail") is True


def test_shared_tail_leaves_persona_and_turn_examples_to_language_skill():
    tail = build_style_tail("普瑞赛斯")
    assert "我户口本一页写满了" not in tail
    assert "干脆怼回去" not in tail
    assert "10~30 个字" not in tail
    assert "25 个字" not in tail


# ── 动代码的纪律（2026-11-03，主人授权她改这台机器）──────────────
#
# `config/settings.json` 的 tools.groups 已经含 computer、allow_destructive
# 为 true，她的 computer_fs / computer_shell 没有写范围限制，子进程继承的是
# 正常用户令牌（项目目录 DACL 里 Authenticated Users:(M)）——她是真的能改到
# 自己正在跑的源码。能力给了，规矩必须一起在场，否则"改坏了"不是理论风险。

@pytest.mark.parametrize("phrase", [
    "改之前先留退路",        # 先备份 .bak
    ".bak",
    "改完必须验",            # 跑相关测试并把结果说出来
    "一次只改一件事",         # 别一口气改八个文件
    "改完的代码当场不生效",    # 必须主动说"重启才生效"
    "重启",
])
def test_tool_discipline_reaches_the_prompt(phrase):
    prompt = PromptBuilder.build(base_prompt="你是银狼。", persona_name=_STYLE_PERSONA)
    assert phrase in prompt, f"动代码的纪律漏了：{phrase}"


def test_tool_discipline_is_p0_and_never_trimmed(monkeypatch):
    """P2 全被裁光时它仍然在 —— 它是 p0，跟人设同等不可裁。"""
    monkeypatch.setattr(PromptBuilder, "MAX_TOKENS", 10)
    monkeypatch.setattr(PromptBuilder, "P2_ROOM", 1)
    prompt = PromptBuilder.build(base_prompt="你是银狼。", persona_name=_STYLE_PERSONA)
    assert "改之前先留退路" in prompt
    assert "改完的代码当场不生效" in prompt


def test_tool_discipline_is_recorded_in_audit():
    audit = {}
    PromptBuilder.build(base_prompt="你是银狼。", persona_name=_STYLE_PERSONA, audit=audit)
    names = [s[1] for s in (audit.get("sections") or [])]
    assert "tool_discipline" in names, "漏进 sections 就没法在日志里看出它被裁了"



# 2D：若将证据/注入提前到总预算裁剪前，耗尽、群词和召回日志会互相矛盾。
def _mock_rows(monkeypatch):
    from src.services.memory_retriever import HybridMemoryRetriever
    rows = [dict(id=i, user_msg=f"观测点{i}号" + "星" * 65, ai_msg="答" * 70,
                 keywords=[f"观测点{i}号"], significance=.8) for i in range(1, 11)]
    monkeypatch.setattr(HybridMemoryRetriever, "retrieve_with_trace",
                        lambda *args, **kw: dict(rows=rows, trace=dict(blocked=[])))
    return rows


@pytest.mark.parametrize("base", ["短", "人" * 15800], ids=["thin", "full"])
def test_no_phantom_injection_when_budget_exhausted(monkeypatch, base, caplog):
    from src.services import memory_recall_log
    from unittest.mock import Mock
    _mock_rows(monkeypatch)
    log = Mock()
    monkeypatch.setattr(memory_recall_log, "log_recall", log)
    store = Mock()
    evidence, audit = {}, {}
    out = PromptBuilder.build(base, "角色", storage=store, user_query="观测点",
                              core_memory_text="核心旧闻", recalled_memory="想起旧闻",
                              reply_evidence=evidence, audit=audit, turn_id="thin")
    assert "memory_budget_exhausted" in caplog.text
    assert "观测点" not in out and "旧闻" not in out
    assert audit["memory_tokens"] == audit["memory_budget"] == 0
    assert not evidence["excerpts"] and not evidence["memory_ids"]
    assert audit["memory_injected_ids"] == log.call_args.args[1]["selected"] == []
    assert len(evidence["memory_trace"]["blocked"]) == 10
    store.note_injection.assert_called_once_with([], turn_id="thin")


@pytest.mark.parametrize("size,window", [
    (420, 128000), (440, 128000), (480, 128000), (5000, 32768), (5000, 128000),
])
def test_final_seven_sections_on_disk(monkeypatch, tmp_path, size, window):
    from unittest.mock import Mock
    from src.services import conversation_knowledge, prompt_audit_store
    from src.core.prompt_builder import estimate_tokens
    monkeypatch.setattr(prompt_audit_store, "_DIR", tmp_path)
    rows = _mock_rows(monkeypatch)
    group = dict(id=50, ai_msg="鱼票就是饭票")
    monkeypatch.setattr(conversation_knowledge, "build_knowledge_context",
                        lambda *a: ("### 本群用语\n- 鱼票就是饭票\n- 小报记录了最近一周的观测成果和当地天气情况，夜间无云且视野良好。 来源 旧网址", [group]))
    audit, evidence, store = {}, {}, Mock()
    lines = "\n".join(f"- {i}" + "甲" * 75 for i in range(18))
    out = PromptBuilder.build(
        "人" * size, "角色", user_query="观测点", storage=store, turn_id="T",
        context_window=window, reply_evidence=evidence, audit=audit,
        user_profile=SimpleNamespace(get_profile_text=lambda: "住在山城"),
        core_memory_text=lines, insights_text=lines.replace("甲", "乙"),
        episodic=SimpleNamespace(get_episodes_for_prompt=lambda limit: lines.replace("甲", "丙")),
        mem=SimpleNamespace(build_context=lambda persona, query: lines.replace("甲", "丁")),
        recalled_memory="回忆" * 100, intake_text="新报 来源 新网址")
    prompt_audit_store.record_prompt_audit("角色", audit)
    saved = prompt_audit_store.latest()
    tok = saved["section_tokens"]
    total = sum(tok.get(name, 0) for name in (
        "long_term_memory", "recalled_memory", "insights", "episodic",
        "memory_retrieval", "core_memory", "conversation_knowledge"))
    n = saved["non_memory_p0p1_tokens"]
    assert saved["memory_budget"] == min(int(.65 * n), 1800, 11500-n, window // 20)
    assert 0 < total == saved["memory_tokens"] <= saved["memory_budget"]
    assert saved["total_tokens"] == estimate_tokens(out)
    assert saved["memory_share"] == total / saved["total_tokens"] <= .40
    assert total / saved["context_window"] <= .05
    assert saved["core_tokens"] == tok.get("core_memory", 0) <= 480
    assert saved["profile_tokens"] == tok.get("long_term_memory", 0) <= 400
    assert saved["dropped_memory"] and saved["turn_id"] == "T"
    assert saved["memory_hit_ids"] == []
    assert "住在山城" in out and 0 < tok["memory_retrieval"] <= 550
    selected = [r["id"] for r in rows if f"观测点{r['id']}号" in out]
    assert 3 <= len(selected) <= 8
    assert evidence["memory_trace"]["selected"] == selected
    shown = ([50] if "鱼票就是饭票" in out else []) + selected
    assert evidence["memory_ids"] == saved["memory_injected_ids"] == shown
    assert set(evidence["excerpts"]) == set(map(str, shown))
    assert [r["id"] for r in store.note_injection.call_args.args[0]] == shown
    assert evidence["public_sources"] == (["旧网址"] if "旧网址" in out else []) + ["新网址"]
    if size == 440:
        assert "旧网址" not in out and "鱼票" not in out
    elif size != 420:
        assert "鱼票" in out and "旧网址" not in out
    else:
        assert "鱼票" in out and "旧网址" in out


def test_corrections_survive_exhaustion():
    rule = dict(user_text="住在旧城", reply_text="", message_time="", replacement="现在住在新城")
    out = PromptBuilder.build("短", "角色", memory_rules=[rule], core_memory_text="住在旧城",
                              relationship=SimpleNamespace(describe_for_prompt=lambda: "老朋友"))
    assert "现在住在新城" in out and "老朋友" in out and "住在旧城" not in out
