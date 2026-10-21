"""B1 跨联系人社交事实门禁 —— 「能说我认识谁，不能说你说过什么」

设计边界（本条门禁守的就是它）
------------------------------
系统提示里可以出现「她认识的人」：名字、关系档位、信任层、**她自己的一句印象**。
不允许出现任何来自**对话内容**的东西：聊天记录、对方画像、情景记忆、
`boundaries`（她对这个人的行为约束）、`metadata`、消息数。

为什么这条边界是结构性的而不是提示词性的：`acquaintances` 只从 `contacts` 表
取五个字段，消息内容根本不在数据源里 —— 模型想编也编不出来，只能编名字。

每条门禁用注明的"改坏方式"改一遍必须变红，否则是装饰。
"""

import pytest

from src.core.contact_context import (
    ContactContext,
    TIER_OWNER,
    TIER_UNKNOWN,
    TIER_VERIFIED,
)
from src.core.chat_manager import ChatManager
from src.services.contact_registry import ContactRegistry, owner_id
from src.services.storage_service import StorageService


# ══════════════════════════════════════════════════════════
#  A 段：as_prompt_hint() 的纯函数行为
#  改坏方式：删掉「## 你认识的人」拼接 / 删 is_owner 早退 / 删单行化
# ══════════════════════════════════════════════════════════

def test_acq_section_renders_name_relation_and_impression():
    ctx = ContactContext(
        contact={"display_name": "小明"},
        trust_tier=TIER_UNKNOWN,
        acquaintances=[{
            "display_name": "阿杰",
            "relation": "friend",
            "trust_tier": TIER_VERIFIED,
            "impression": "打排位认识的，嘴很硬",
        }],
    )
    hint = ctx.as_prompt_hint()
    assert "## 正在跟你说话的人" in hint
    assert "小明（陌生人）" in hint
    assert "## 你认识的人" in hint
    assert "- 阿杰（朋友，认识的人）：打排位认识的，嘴很硬" in hint


def test_acq_owner_hint_stays_empty():
    """主人路径必须逐字节不变 —— 即便调用方塞了 acquaintances 也不许出现"""
    ctx = ContactContext(
        trust_tier=TIER_OWNER,
        acquaintances=[{"display_name": "阿杰", "relation": "friend"}],
    )
    assert ctx.as_prompt_hint() == ""


def test_acq_empty_list_adds_nothing():
    ctx = ContactContext(contact={"display_name": "小明"}, trust_tier=TIER_UNKNOWN)
    assert ctx.as_prompt_hint() == "## 正在跟你说话的人\n小明（陌生人）"


def test_acq_without_impression_has_no_dangling_colon():
    ctx = ContactContext(
        contact={"display_name": "小明"},
        trust_tier=TIER_UNKNOWN,
        acquaintances=[{"display_name": "阿杰", "relation": "stranger"}],
    )
    hint = ctx.as_prompt_hint()
    assert "- 阿杰（陌生人，陌生人）" in hint
    assert "：" not in hint.split("## 你认识的人", 1)[1]


def test_acq_impression_is_single_line_and_trimmed():
    ctx = ContactContext(
        contact={"display_name": "小明"},
        trust_tier=TIER_UNKNOWN,
        acquaintances=[{
            "display_name": "阿杰",
            "relation": "friend",
            "impression": "第一行\n第二行" + "很" * 80,
        }],
    )
    hint = ctx.as_prompt_hint()
    block = hint.split("## 你认识的人", 1)[1]
    lines = [ln for ln in block.splitlines() if ln.strip()]
    assert len(lines) == 1, "印象里的换行必须被压平，否则会伪造出一条假的人"
    assert "\n第二行" not in hint, "换行后的内容不许独立成行"
    assert " " + "很" * 80 not in lines[0]
    assert len(lines[0]) <= 80, "单条上限要能装下名字+关系+40 字印象"


def test_acq_does_not_leak_content_derived_fields():
    """毒值法：把"他说过什么"塞进 contacts 的每个非白名单字段，输出里一个都不许有"""
    poison = "他欠我钱，还说要去死"
    ctx = ContactContext(
        contact={"display_name": "小明"},
        trust_tier=TIER_UNKNOWN,
        acquaintances=[{
            "display_name": "阿杰",
            "relation": "friend",
            "trust_tier": TIER_VERIFIED,
            "impression": "嘴很硬",
            "note": poison,
            "boundaries": [poison],
            "metadata": {"last_topic": poison},
            "msg_count": 999,
            "id": "qq:42",
        }],
    )
    hint = ctx.as_prompt_hint()
    assert poison not in hint
    assert "999" not in hint
    assert "qq:42" not in hint


# ══════════════════════════════════════════════════════════
#  B 段：数据源过滤（真实 contacts 表）
#  改坏方式：不排除当前联系人 / 不排除主人行 / 不设上限 / 放行无名行
# ══════════════════════════════════════════════════════════

@pytest.fixture
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "db.sqlite"))


@pytest.fixture
def manager(storage):
    cm = ChatManager.__new__(ChatManager)
    cm.storage = storage
    cm.current_session = None
    return cm


def _seed(storage):
    reg = ContactRegistry(storage)
    reg.ensure_owner("普瑞赛斯")
    reg.upsert("qq:A", persona_id="普瑞赛斯", display_name="A", relation="friend")
    reg.upsert("qq:B", persona_id="普瑞赛斯", display_name="B", relation="acquaintance")
    reg.upsert("qq:C", persona_id="普瑞赛斯", display_name="C", relation="stranger")
    return reg


def test_acq_list_excludes_current_contact(manager, storage):
    _seed(storage)
    names = [r["display_name"] for r in manager._list_acquaintances("普瑞赛斯", "qq:A")]
    assert "A" not in names, "不能让 A 在自己的系统提示里读到自己的档案"
    assert set(names) == {"B", "C"}


def test_acq_list_excludes_owner_row_and_unnamed(manager, storage):
    reg = _seed(storage)
    reg.upsert("qq:D", persona_id="普瑞赛斯", display_name="", relation="stranger")
    rows = manager._list_acquaintances("普瑞赛斯", "qq:A")
    ids = [r["id"] for r in rows]
    assert owner_id("普瑞赛斯") not in ids
    assert "qq:D" not in ids, "没名字的行宁可不说，也不要把 qq:D 念出来"


def test_acq_list_is_capped(manager, storage):
    reg = ContactRegistry(storage)
    reg.ensure_owner("普瑞赛斯")
    reg.upsert("qq:me", persona_id="普瑞赛斯", display_name="我")
    for i in range(12):
        reg.upsert(f"qq:{i}", persona_id="普瑞赛斯", display_name=f"人{i}")
    rows = manager._list_acquaintances("普瑞赛斯", "qq:me")
    assert len(rows) == 8, "系统提示有 3200 token 预算，名单必须封顶"


def test_acq_list_is_persona_scoped(manager, storage):
    reg = ContactRegistry(storage)
    reg.ensure_owner("普瑞赛斯")
    reg.upsert("qq:X", persona_id="普瑞赛斯", display_name="普线的人")
    reg.upsert("qq:Y", persona_id="银狼", display_name="狼线的人")
    names = [r["display_name"] for r in manager._list_acquaintances("普瑞赛斯", "qq:me")]
    assert names == ["普线的人"], "两个角色的社交圈不能串"


# ══════════════════════════════════════════════════════════
#  C 段：装配路径（build_contact_context）
#  改坏方式：主人路径也去查名单（多一次 SQL + hint 被 is_owner 吞掉后仍浪费）
# ══════════════════════════════════════════════════════════

def _stub_persona_getters(monkeypatch, cm):
    for name in ("_get_relationship", "_get_emotion_tracker",
                 "_get_user_profile", "_get_episodic", "_get_owner_facts"):
        monkeypatch.setattr(cm, name, lambda *a, **k: None)


def test_owner_assembly_has_no_acquaintances(manager, storage, monkeypatch):
    _seed(storage)
    _stub_persona_getters(monkeypatch, manager)
    ctx = manager.build_contact_context("普瑞赛斯")
    assert ctx.is_owner
    assert ctx.acquaintances == []
    assert ctx.as_prompt_hint() == ""


def test_stranger_assembly_carries_acquaintances(manager, storage, monkeypatch):
    _seed(storage)
    _stub_persona_getters(monkeypatch, manager)
    ctx = manager.build_contact_context("普瑞赛斯", "qq:A")
    assert not ctx.is_owner
    assert {r["display_name"] for r in ctx.acquaintances} == {"B", "C"}
    assert "## 你认识的人" in ctx.as_prompt_hint()


# ══════════════════════════════════════════════════════════
#  D 段：真正进 PromptBuilder 的那一侧
#  改坏方式：把 contact_hint 从 sections 里摘掉（p1 两处都摘）
# ══════════════════════════════════════════════════════════

def test_prompt_builder_puts_acquaintances_into_prompt():
    from src.core.prompt_builder import PromptBuilder

    ctx = ContactContext(
        contact={"display_name": "A"},
        trust_tier=TIER_UNKNOWN,
        acquaintances=[{
            "display_name": "B",
            "relation": "friend",
            "trust_tier": TIER_VERIFIED,
            "impression": "打排位认识的",
        }],
    )
    out = PromptBuilder.build("BASE", "普瑞赛斯", contact_context=ctx)
    assert "## 你认识的人" in out
    assert "- B（朋友，认识的人）：打排位认识的" in out
