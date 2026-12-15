# -*- coding: utf-8 -*-
"""同进程质量回放门禁 · Layer 1（批次 1，2026-10-24）

回答的问题：**在她开口之前，管线有没有把该给她的东西给她、
有没有把她的话改坏。** 全部断言落在 LLM 边界**之前**——不联网、
不调模型、确定性，所以能进 CI fast 档。

这是本仓第一条"对话质量"门禁（此前 1181 条用例全部管管线与像素）。
三层分工：
  Layer 1（本文件）: 回放到 prompt 边界 + 后处理不破坏人设 + 漂移检测器自身不瞎
  Layer 2（手动档） : scripts/quality_probe.py --baseline <ref> 跨版本配对对比
  Layer 3           : tests/test_memory_recall_e2e.py 记忆召回专项

夹具：tests/fixtures/quality_replay.json —— **全合成**（不带真实私聊进
版本库，与打包门禁同口径），语气样本已用真实实现逐条验证。

变异方式（应让对应条变红）：
  G-Q1: prompt_builder 里检索段的 limit 改 0 / 检索结果不进 sections
  G-Q2: de_ai 加破坏性规则（如 text.replace("…", "") / 剥颜文字）
  G-Q3: 漂移检测器对 forbidden_patterns 失明
"""

import json
import os
from pathlib import Path

import pytest

from src.core.prompt_builder import PromptBuilder
from src.services.de_ai_processor import DeAIPostProcessor
from src.services.persona_drift_detector import PersonaDriftDetector
from src.services.storage_service import StorageService
from src.services.intent_engine import detect_intent, intent_to_prompt_hint

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "quality_replay.json")
    .read_text(encoding="utf-8"))


@pytest.mark.parametrize(("previous", "current", "intent", "reply"), [
    ("今天怎么了？", "方案又被退了，别给建议，我就想说两句", "vent", True),
    ("嗯，你说。", "算了，你帮我看看开头吧", "ask", True),
    ("嗯，你说。", "等等，我改主意了。对方只说目标太空，没提别的问题。给我一句今天能改的开头。", "ask", True),
    ("嗯，你说。", "先别给建议，不过给我一版更具体的提纲。", "ask", True),
    ("要我帮你写开头吗？", "可以给我一段开头。算了，先听我说。", "vent", True),
    ("想听听我的主意吗？", "不用给我什么建议", "vent", True),
    ("要不要看看别的做法？", "但是我不想让你提建议", "vent", True),
    ("我听着。", "别只听我吐槽，帮我拿个主意", "ask", True),
    ("要我陪你练一遍面试开头吗？", "嗯", "accept", True),
    ("那你先忙。", "嗯", "goodbye", False),
    ("需要我陪你吗？算了，你先忙。", "嗯", "goodbye", False),
    ("你要自己改，还是我陪你改？", "嗯", "answer", True),
    ("今天先聊到这？", "行", "goodbye", False),
    ("你明天面试？", "不是我面试，是我妹妹", "correct", True),
    ("周三面试还是周四答辩？", "那个改到周五了", "reference", True),
])
def test_conversational_turn_uses_observed_context(previous, current, intent, reply):
    history = [{"role": "assistant", "content": previous}, {"role": "user", "content": current}]
    result = detect_intent(current, history)
    assert (result["intent"], result["reply"]) == (intent, reply)


def test_reply_hints_ground_vent_and_draft_in_this_turn():
    vent = intent_to_prompt_hint(detect_intent("方案又被退了。我现在只想吐槽两句，先别分析。"))
    assert "第一句接住对方刚说的具体遭遇" in vent
    assert "按对方主动提到的细节接话" in vent
    ask = intent_to_prompt_hint(detect_intent("给我一句今天能改的开头。"))
    assert "遵守对方指定的长度" in ask
    assert "整条回复只发那一句成稿" in ask
    assert "未知的对象、数字和期限用有名称的占位符" in ask


@pytest.fixture()
def storage(tmp_path, monkeypatch):
    """带五条旧记忆的临时库；语义路必须关着（确定性，与测试默认一致）。"""
    monkeypatch.delenv("PURESIS_SEMANTIC", raising=False)
    svc = StorageService(db_path=str(tmp_path / "quality.db"))
    for m in _FIXTURE["old_memories"]:
        svc.save_memory(
            persona_id=_FIXTURE["persona"], user_msg=m["user_msg"],
            ai_msg=m["ai_msg"], keywords=m["keywords"], topics=[],
            category=m.get("category", "日常"), emotion=m.get("emotion", ""),
            significance=0.8, entities={},
        )
    return svc


# ── G-Q1: 回放到 prompt 边界，旧记忆必须真的到达 ───────────────────

def test_gq1_old_memories_reach_the_prompt(storage, memory_prompt_base):
    """对每个召回查询构建真实 prompt，检索段必须在场且含预期记忆。

    这是「2026-10-24 银狼记忆从未到场」事故的直接回归网：上游检索
    到、prompt 没带到，在这里红。
    """
    for case in _FIXTURE["recall_queries"]:
        out = PromptBuilder.build(
            base_prompt=memory_prompt_base, persona_name=_FIXTURE["persona"],
            storage=storage, user_query=case["query"],
        )
        assert "## 相关的过往记忆" in out, \
            f"[{case['query']}] 检索段整段缺席 —— 记忆没到 prompt"
        assert case["expect_contains"] in out, \
            f"[{case['query']}] 检索段在场但没带上预期记忆「{case['expect_contains']}」"


def test_spoken_topics_prioritize_the_full_noun():
    from src.services.keyword_extractor import extract_keywords
    for text, noun in (("我吉他练得怎么样了", "吉他"), ("你的水彩画画得怎么样", "水彩画")):
        assert extract_keywords(text)["keywords"][0] == noun


# ── G-Q2: 后处理不得改坏人设语气 ──────────────────────────────────

def test_gq2_de_ai_does_not_damage_persona_tone():
    """语气样本过一遍 de_ai（force_length 钉死长度随机性），骨架必须存活：
    核心词、省略号（银狼的慵懒味）、颜文字（P0 时代修过的误伤对象）。
    """
    processor = DeAIPostProcessor()
    for sample in _FIXTURE["tone_samples"]:
        out = processor.process(
            sample["text"], persona=_FIXTURE["persona"],
            mood="calm", force_length=len(sample["text"]))
        for keep in sample["must_keep"]:
            assert keep in out, (
                f"de_ai 改坏了人设语气：{sample['text']!r} → {out!r}，"
                f"丢了 {keep!r}"
            )


def test_gq2b_de_ai_never_adds_slop():
    """后处理只许去 AI 味，不许引入 AI 味。"""
    processor = DeAIPostProcessor()
    slop = ("首先", "其次", "综上所述", "值得注意", "让我来分析", "您好")
    for sample in _FIXTURE["tone_samples"]:
        out = processor.process(
            sample["text"], persona=_FIXTURE["persona"],
            mood="calm", force_length=len(sample["text"]))
        for word in slop:
            assert word not in out, f"de_ai 往回复里塞了 {word!r}"


# ── G-Q3: 漂移检测器自身不瞎（好样本不误报 / 坏样本真报）────────────

def test_gq3_drift_detector_clean_on_good_samples():
    for sample in _FIXTURE["tone_samples"]:
        report = PersonaDriftDetector.check(sample["text"], _FIXTURE["persona"])
        assert not report.should_retry, (
            f"人设语气样本被误判漂移（score={report.drift_score:.2f}）："
            f"{sample['text']!r} —— 检测器误报会触发无意义的重新生成"
        )


def test_gq3b_drift_detector_fires_on_slop():
    for bad in _FIXTURE["drift_bad_samples"]:
        report = PersonaDriftDetector.check(bad, _FIXTURE["persona"])
        assert report.should_retry, (
            f"满篇 AI 客套没被检出漂移（score={report.drift_score:.2f}）—— "
            "检测器失明等于没有"
        )


@pytest.mark.parametrize("text", [
    "其实我最近老出错，心里挺慌的", "说实话，我有点撑不下去了",
    "我其实一直在硬撑，感觉快垮了", "这阵子我快撑不住了", "心里特别慌",
])
def test_distress_after_banter_stops_the_joke(text):
    from config.persona_language_skills import build_turn_language_hint
    result = detect_intent(text, [{"role": "assistant", "content": "快成仙了"}])
    assert (result["intent"], result["reply"]) == ("vent", True)
    hint = build_turn_language_hint("大肥鱼", result["intent"], text)
    assert "认真听" in hint and "开玩笑" not in hint


@pytest.mark.parametrize("text", [
    "我家的架子快垮了", "他说自己快撑不下去了", "她说，我快撑不住了", "我最近没觉得慌",
    "这个服务器撑不住了", "我现在心里不慌了", "把这句话翻译成英文：我快撑不住了",
])
def test_conditional_or_third_party_text_is_not_personal_distress(text):
    assert detect_intent(text)["intent"] != "vent"


@pytest.mark.parametrize("text,intent", [
    ("把这段润色得更口语化", "ask"), ("请把这段话改写一下", "ask"),
    ("我有点撑不住了，帮我想个办法", "ask"),
    ("帮我定个九点半的提醒", "ask"), ("我现在搬去西边了", "share"),
    ("我上个月转产品了", "share"), ("早送人了，现在养狗", "share"),
    ("你记错了，我现在住西边", "correct"),
])
def test_short_request_or_change_gets_a_response(text, intent):
    r = detect_intent(text)
    assert (r["intent"], r["reply"]) == (intent, True)


def test_joking_request_needs_banter_context():
    history = [{"role":"assistant", "content":"坟头草都替你长好了"}]
    assert detect_intent("那你帮我上两炷香", history)["intent"] == "tease"
    assert detect_intent("帮我推荐一家咖啡馆", history)["intent"] == "ask"
    assert detect_intent("那你帮我上两炷香")["intent"] != "tease"
