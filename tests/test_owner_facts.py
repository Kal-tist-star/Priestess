"""B1 P3：硬边界清单（OwnerFacts）与输出闸门的接线

为什么单独一个文件：`source_trust` 的字符串替换与 `owner_facts` 的规则文本
是**两层防线**，混在同一个测试文件里会让人误以为"加一条规则就等于加了字面量"。
"""

from __future__ import annotations

import pytest


@pytest.fixture()
def facts(tmp_path):
    from src.services.owner_facts import OwnerFacts
    return OwnerFacts("银狼", path=tmp_path / "银狼_owner_facts.json")


def test_default_items_are_the_three_user_chose(facts):
    """用户 2026-10-21 拍板的三条：定位 / 聊天内容 / 项目作者。

    朋友名被明确排除（"是真人，但不用特别保护"）—— 它随聊天内容一起受保护。
    """
    assert facts.hard_items == ["location", "chat_content", "project_author"]
    assert facts.enabled("friend_name") is False


def test_set_hard_items_rejects_unknown_keys(facts):
    """未知条目必须报错 —— 静默丢弃会让"我明明选了"变成没选。"""
    with pytest.raises(ValueError):
        facts.set_hard_items(["location", "不存在的条目"])


def test_set_hard_items_keeps_declaration_order(facts):
    facts.set_hard_items(["project_author", "location"])
    assert facts.hard_items == ["location", "project_author"]


def test_literal_facts_add_remove_and_dedupe(facts):
    facts.add_literal("浦东")
    facts.add_literal("浦东")
    assert facts.literal_facts == ["浦东"]
    facts.remove_literal("浦东")
    assert facts.literal_facts == []


def test_literal_fact_too_short_is_rejected(facts):
    """一个字的名词会误伤正常句子（"我"、"好"），必须拒。"""
    with pytest.raises(ValueError):
        facts.add_literal("好")


def test_privacy_rules_contains_each_enabled_rule(facts):
    text = facts.privacy_rules()
    assert "绝对不能对外说" in text
    assert "IP" in text            # location
    assert "私聊内容" in text       # chat_content
    assert "扮演" in text           # project_author


def test_privacy_rules_empty_when_nothing_enabled(tmp_path):
    from src.services.owner_facts import OwnerFacts

    empty = OwnerFacts("银狼", path=tmp_path / "empty.json")
    empty.set_hard_items([])
    assert empty.privacy_rules() == ""


def test_scrub_outgoing_uses_literal_facts_only_for_non_owner(facts):
    from src.services.source_trust import scrub_outgoing

    facts.add_literal("浦东")
    text = "我住浦东，那边挺方便的"
    cleaned, hits = scrub_outgoing(text, {"trust_tier": 2, "id": "qq:1"},
                                   owner_facts=facts.scrub_facts())
    assert "浦东" not in cleaned
    assert "这个不太方便说" in cleaned
    assert hits

    same, hits2 = scrub_outgoing(text, {"trust_tier": 0, "id": "owner:银狼"},
                                 owner_facts=facts.scrub_facts())
    assert same == text and hits2 == []


def test_prompt_injects_privacy_rules_only_for_non_owner(facts):
    """主人路径逐字节不变的另一半：非主人路径必须真的带上这段。"""
    from src.core.contact_context import ContactContext, TIER_OWNER, TIER_UNKNOWN
    from src.core.prompt_builder import PromptBuilder

    stranger = ContactContext(trust_tier=TIER_UNKNOWN, owner_facts=facts)
    out = PromptBuilder.build("你是银狼。", "银狼", contact_context=stranger)
    assert "绝对不能对外说" in out

    owner = ContactContext(trust_tier=TIER_OWNER, owner_facts=facts)
    out_owner = PromptBuilder.build("你是银狼。", "银狼", contact_context=owner)
    assert "绝对不能对外说" not in out_owner
