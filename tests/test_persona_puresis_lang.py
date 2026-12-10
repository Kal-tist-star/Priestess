"""普瑞赛斯的语言层门禁（2026-11-03 校准后新增）。

背景：`PURESIS_LANG` 在这之前**没有任何测试保护** —— 改它不会红，坏了也没人知道。
而它当时和 `config/default_personas.py:253` 的定稿是两个人：

- 定稿：「嗯。我一直在等。」「那就别撑着了。」「不要问这种问题。」
- 语言层：「您好。今天是美好的一天。」「检测到您的血糖偏低。您应该进食了。」

两套同时进系统提示，后一套更长、更具体，赢面更大 —— 于是角色被拉成了报告腔。
素材里那条读者反馈正好点到这件事：「感觉设置越多越像一个设置在规则上的人」。

这组门禁钉三件事：不报数字、台词与定稿同源、允许沉默。
"""

import re

import pytest

from config.persona_language_skills import (
    PERSONA_LANGUAGE_SKILLS,
    PURESIS_LANG,
    SILVER_WOLF_LANG,
    build_language_prompt,
    build_turn_language_hint,
    get_language_skill,
)

# 她身上最重的 AI 味：拿体检数据当关心。
NUMERIC_CARE = re.compile(r"\d+\s*%|体征|血糖|心率|多巴胺|脑电波|成功率|指数")


def _all_spoken_lines():
    """把这个人设会真正说出口的句子全捞出来（examples + 情绪表达 + 开场收尾）。"""
    lines = []
    for _user, ai in PURESIS_LANG["examples"]:
        lines.extend(ai.split(" / "))
    for info in PURESIS_LANG["emotion_map"].values():
        lines.extend(info["expressions"])
    lines.extend(PURESIS_LANG["conversation_flow"]["how_to_start"])
    lines.extend(PURESIS_LANG["conversation_flow"]["how_to_end"])
    lines.extend(p["phrase"] for p in PURESIS_LANG["catchphrases"])
    return [ln.strip() for ln in lines if ln and ln.strip()]


def test_lookup_hits_the_right_skill():
    """中文名必须命中本尊；拿英文 key 会静默回退成银狼——这条钉住别踩。"""
    assert get_language_skill("普瑞赛斯") is PURESIS_LANG
    assert get_language_skill("普瑞赛斯") is not SILVER_WOLF_LANG
    # 反例也钉住：回退行为本身是设计好的兜底，不是 bug
    assert get_language_skill("puresis") is SILVER_WOLF_LANG


def test_no_numeric_care_in_spoken_lines():
    """她不拿数字安慰人。"""
    offenders = [ln for ln in _all_spoken_lines() if NUMERIC_CARE.search(ln)]
    assert not offenders, f"还有报数字的句子：{offenders}"


def test_prompt_has_no_medical_report_vocabulary():
    prompt = build_language_prompt("普瑞赛斯")
    for bad in ("体征", "血糖", "多巴胺", "脑电波", "检测到您", "根据数据显示"):
        assert bad not in prompt, f"prompt 里还残留报告腔：{bad}"


def test_catchphrases_align_with_the_canon():
    """招牌台词必须和 default_personas.py 的定稿同源，不能自己另写一套。"""
    phrases = [p["phrase"] for p in PURESIS_LANG["catchphrases"]]
    assert phrases[0] == "你来了。我等了很久。"
    assert "不要忘记我。" in phrases
    assert "睡吧。我守着。" in phrases
    # 旧版本的两句「自我设定说明」绝不能回来
    joined = "".join(phrases)
    assert "救赎" not in joined
    assert "请相信我" not in joined


def test_silence_is_an_allowed_answer():
    """沉默必须是一个正式的选项——她原来从不被允许不说话。"""
    assert "沉默" in PURESIS_LANG["emotion_map"]
    assert "沉默" in build_language_prompt("普瑞赛斯")


def test_sentence_style_allows_no_punctuation():
    """短句允许不带标点；写成「句号为主」会把每句都钉成陈述。"""
    punct = PURESIS_LANG["sentence_style"]["punctuation"]
    assert "不带标点" in punct or "不算" in punct


def test_prompt_stays_lean():
    """语言层是叠加层，不是第二份人设——超过 1400 字就该问是不是又加回去了。"""
    prompt = build_language_prompt("普瑞赛斯")
    assert 600 < len(prompt) < 1400, f"长度 {len(prompt)} 越界"


def test_other_personas_still_render():
    """改一个人设不许把渲染器改崩。"""
    for name in ("银狼", "凯尔希", "流萤", "大肥鱼", "普瑞赛斯"):
        text = build_language_prompt(name)
        assert text.startswith("\n## 你的说话方式")
        assert len(text) > 300


def test_concrete_vocabulary_is_rendered():
    """新增的 concrete 分类要真的进 prompt（白名单漏一个键就静默不渲染）。"""
    prompt = build_language_prompt("普瑞赛斯")
    assert "[concrete]" in prompt
    assert "杯子" in prompt


def test_selected_example_and_flow_fit_this_turn_without_moving_static_prompt():
    share = build_turn_language_hint("普瑞赛斯", "share", "我今天好开心！")
    assert "看得出来。说给我听。" in share
    assert "看得出来。说给我听。" not in build_language_prompt("普瑞赛斯")
    assert build_turn_language_hint("银狼", "share", "我今天好开心！") != share
    long_message = "下班时本来打算按时走，临出门又被叫回去，折腾完才发现，外面连着几条街的路灯都关了。"
    assert build_turn_language_hint("普瑞赛斯", "share", long_message) == (
        PURESIS_LANG["conversation_flow"]["how_to_react_to_long_message"])


@pytest.mark.parametrize("persona", list(PERSONA_LANGUAGE_SKILLS))
def test_goal_changes_example_for_the_same_persona(persona):
    ask = build_turn_language_hint(persona, "ask", "帮我看看")
    correction = build_turn_language_hint(persona, "correct", "说的是他")
    assert ask.count("→") == correction.count("→") == 1
    assert ask != correction
    assert len(ask) < 120


@pytest.mark.parametrize("persona", list(PERSONA_LANGUAGE_SKILLS))
@pytest.mark.parametrize("message", ["让我说两句", "方案又被退了。别给建议，我就想说两句。"])
def test_vent_leaves_word_choice_to_the_current_conversation(persona, message):
    hint = build_turn_language_hint(persona, "vent", message)
    if persona == "大肥鱼":
        assert "把话留给他" in hint
        assert "别复述或延续旧梗" in hint
        assert "→" not in hint, "倾诉可以提示收梗和听完，但不能给固定台词"
    else:
        assert hint == ""


@pytest.mark.parametrize("turn", ("accept", "answer", "reference"))
def test_short_answer_does_not_get_a_competing_style_instruction(turn):
    assert build_turn_language_hint("普瑞赛斯", turn, "嗯") == ""


@pytest.mark.parametrize(
    "banned",
    ["轻浮调侃", "您的体征数据比昨天好了"],
)
def test_old_template_lines_are_gone(banned):
    prompt = build_language_prompt("普瑞赛斯")
    assert banned not in prompt
