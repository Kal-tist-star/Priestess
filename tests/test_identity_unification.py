# -*- coding: utf-8 -*-
"""群聊 / 私聊同一个人身份门禁（2026-10-27）

今天之前：群消息只带群 id，sender_id 在 QqResponder 被丢掉，`contacts` 表
按 uin 统一了但 prompt 从没用过。结果是同一个人在群里和私聊里是两套关系，
主人在群里也被当成陌生人。

本文件钉死修完后的形状：

  ID-1  群消息的 person_contact_id 是发言人 uin，不是群 id
  ID-2  关系/画像按 person 取；情景记忆群按群取（不把私聊原文带进群）
  ID-3  主人在群里 tier=0、person=owner，提示里认得出是主人
  ID-4  群提示只列同群认识的人，不泄露别的群/私聊的社交图谱
  ID-5  群里的画像只保留"对方自己分享过的事"，主人硬边界字面量被擦掉；
        mem/core/insights/topic/recalled/episodic 全部不注入
"""

from __future__ import annotations

from types import SimpleNamespace

from src.core.chat_parts.contact_view import ContactViewMixin
from src.core.prompt_builder import PromptBuilder
from src.services.contact_registry import ContactRegistry
from src.services.storage_service import StorageService


class _Rel:
    def describe_for_prompt(self, name=None):
        return f"## 你和{name or '你们'}的关系\n阶段: 朋友"

    def get_stage(self):
        return "friend"


class _Profile:
    def __init__(self, text="## 你对他的了解\n- 他住在杭州"):
        self._text = text

    def get_profile_text(self):
        return self._text


class _Episodic:
    def __init__(self, tag="ep"):
        self.tag = tag

    def get_episodes_for_prompt(self, limit=3):
        return f"EPISODIC:{self.tag}"


class _Facts:
    def scrub_facts(self):
        return ["秘密地址"]

    def privacy_rules(self):
        # 这个用例只验"画像里的字面量被擦掉"；privacy_rules 本身会故意列出
        # 字面量告诉模型别说，留着会干扰断言。
        return ""


class _CM(ContactViewMixin):
    def __init__(self, storage):
        self.storage = storage
        self._current_contact_id = None
        self._current_speaker_meta = None
        self.rel = {}
        self.profile = {}
        self.episodic = {}

    def _get_relationship(self, persona, contact_id=None):
        self.rel[contact_id] = _Rel()
        return self.rel[contact_id]

    def _get_user_profile(self, persona, contact_id=None):
        self.profile[contact_id] = _Profile()
        return self.profile[contact_id]

    def _get_episodic(self, persona, contact_id=None):
        self.episodic[contact_id] = _Episodic(contact_id)
        return self.episodic[contact_id]

    def _get_emotion_tracker(self, persona):
        return SimpleNamespace(describe_trend=lambda: "trend")

    def _get_owner_facts(self, persona):
        return _Facts()


def _storage(tmp_path):
    st = StorageService(db_path=str(tmp_path / "chats.db"))
    reg = ContactRegistry(st)
    reg.upsert("qq:20001", persona_id="银狼", platform="qq",
               external_id="20001", display_name="阿明", trust_tier=2,
               met_via="group:7")
    reg.upsert("qq:20002", persona_id="银狼", platform="qq",
               external_id="20002", display_name="别群的人", trust_tier=2,
               met_via="group:8")
    reg.upsert("qq:20003", persona_id="银狼", platform="qq",
               external_id="20003", display_name="同群的人", trust_tier=1,
               met_via="group:7")
    return st


def _speaker(**kw):
    base = {"sender_id": "qq:20001", "sender_name": "阿明", "is_group": True,
            "group_id": "7", "trust_tier": 2, "at_self": False}
    base.update(kw)
    return base


def test_id1_group_speaker_is_person_not_group(tmp_path):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context("银狼", "qq:group:7", speaker=_speaker(at_self=True))
    assert ctx.conversation_contact_id == "qq:group:7"
    assert ctx.person_contact_id == "qq:20001"
    assert ctx.owner_id == "qq:group:7"
    assert ctx.is_group is True and ctx.sender_name == "阿明"
    assert ctx.display_name == "阿明"
    hint = ctx.as_prompt_hint()
    assert "阿明" in hint and "群聊" in hint and "@" in hint
    assert "qq:20001" not in hint, "提示里不该念出 uin"


def test_id2_relationship_person_episodic_group(tmp_path):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context("银狼", "qq:group:7", speaker=_speaker())
    assert "qq:20001" in cm.rel, "关系没用发言人 uin 取"
    assert "qq:group:7" in cm.episodic, "情景记忆不该按人取（会带私聊原文）"
    assert "qq:20001" not in cm.episodic
    assert ctx.relationship is cm.rel["qq:20001"]
    assert ctx.episodic is cm.episodic["qq:group:7"]


def test_id3_owner_in_group_is_owner(tmp_path):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context(
        "银狼", "qq:group:7",
        speaker=_speaker(sender_id="qq:999", sender_name="主人", trust_tier=0))
    assert ctx.is_owner is True
    assert ctx.person_contact_id == "owner:银狼"
    assert ctx.trust_tier == 0
    assert "主人本人" in ctx.as_prompt_hint()


def test_id4_group_acquaintances_only_same_group(tmp_path):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context("银狼", "qq:group:7", speaker=_speaker())
    names = [a.get("display_name") for a in ctx.acquaintances]
    assert "同群的人" in names
    assert "别群的人" not in names


def test_id5_group_prompt_drops_private_sections_and_redacts(tmp_path, memory_prompt_base):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context("银狼", "qq:group:7", speaker=_speaker())
    # 让画像里出现主人硬边界的字面量
    cm.profile["qq:20001"] = _Profile("## 你对他的了解\n- 他住在杭州\n- 秘密地址")

    mem = SimpleNamespace(build_context=lambda *a, **k: "PRIVATE_MEM")
    topic = SimpleNamespace(get_context_text=lambda: "PRIVATE_TOPIC")
    out = PromptBuilder.build(
        base_prompt=memory_prompt_base,
        persona_name="银狼",
        contact_context=ctx,
        mem=mem,
        core_memory_text="PRIVATE_CORE",
        insights_text="PRIVATE_INSIGHT",
        topic_chain=topic,
        recalled_memory="PRIVATE_RECALL",
        episodic=SimpleNamespace(get_episodes_for_prompt=lambda limit=3: "PRIVATE_EP"),
        user_profile=cm.profile["qq:20001"],
    )
    assert "阿明" in out and "群聊" in out
    assert "他住在杭州" in out, "对方自己分享过的事应该还在"
    assert "秘密地址" not in out, "主人硬边界字面量漏进群了"
    for bad in ("PRIVATE_MEM", "PRIVATE_CORE", "PRIVATE_INSIGHT",
                "PRIVATE_TOPIC", "PRIVATE_RECALL", "PRIVATE_EP"):
        assert bad not in out, f"群提示里出现了私有段落: {bad}"


def test_id6_private_contact_still_person_scoped(tmp_path):
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context(
        "银狼", "qq:20001",
        speaker=_speaker(is_group=False, group_id="", trust_tier=2))
    assert ctx.person_contact_id == "qq:20001"
    assert ctx.conversation_contact_id == "qq:20001"
    assert ctx.owner_id == "qq:20001"
    assert ctx.is_group is False
    assert ctx.is_restricted is True, "别人的私聊仍要压掉人格级记忆"
    assert "群聊" not in ctx.as_prompt_hint()


def test_id7_non_owner_private_keeps_person_episodic_but_drops_persona_memory(tmp_path, memory_prompt_base):
    """别人的私聊：保留这个人的画像/情景记忆，但不带主人/别人的人格级记忆。"""
    cm = _CM(_storage(tmp_path))
    ctx = cm.build_contact_context(
        "银狼", "qq:20001",
        speaker=_speaker(is_group=False, group_id="", trust_tier=2))
    ctx.emotion_trend = SimpleNamespace(get_prompt_text=lambda: "PRIVATE_TREND")
    out = PromptBuilder.build(
        base_prompt=memory_prompt_base,
        persona_name="银狼",
        contact_context=ctx,
        mem=SimpleNamespace(build_context=lambda *a, **k: "PRIVATE_MEM"),
        core_memory_text="PRIVATE_CORE",
        insights_text="PRIVATE_INSIGHT",
        topic_chain=SimpleNamespace(get_context_text=lambda: "PRIVATE_TOPIC"),
        user_profile=cm.profile["qq:20001"],
    )
    assert "他住在杭州" in out
    assert "EPISODIC:qq:20001" in out
    # 别人的私聊保留"他自己的情绪趋势"；被压掉的是主人/别人的人格级记忆
    assert "PRIVATE_TREND" in out
    for bad in ("PRIVATE_MEM", "PRIVATE_CORE", "PRIVATE_INSIGHT",
                "PRIVATE_TOPIC"):
        assert bad not in out, f"别人的私聊里出现了人格级段落: {bad}"
