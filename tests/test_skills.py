# -*- coding: utf-8 -*-
"""技能包门禁（2026-10-27）

SK-1  create/load/update/delete 主路径；update 先写 history
SK-2  名字/路径/大小/UTF-8 边界
SK-3  skill_read 只读文本且不能越界
SK-4  inventory 有上限；正文不进 system prompt
SK-5  工具 owner-only；群/非主人不可见不可执行
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from src.services import skills
from src.tools import spec as tools_spec
from src.tools.spec import ToolContext, ToolRegistry


@pytest.fixture(autouse=True)
def _root(tmp_path):
    skills.set_skills_root(tmp_path / "skills")
    yield
    skills.set_skills_root(None)


def _run(coro):
    return asyncio.run(coro)


def test_sk1_create_load_update_delete_roundtrip():
    got = skills.create("web-research", "需要查资料时用", "1. 先搜索\n2. 再读网页")
    assert got["name"] == "web-research"
    loaded = skills.load("web-research")
    assert "先搜索" in loaded["body"]
    assert loaded["source"] == "user"

    updated = skills.update("web-research", "查资料时用（新版）",
                            "1. 搜索\n2. 交叉验证", loaded["sha256"])
    assert updated["sha256"] != loaded["sha256"]
    assert "交叉验证" in skills.load("web-research")["body"]
    hist = Path(skills.user_skills_root()) / ".history" / "web-research"
    assert list(hist.glob("*.md")), "update 没写历史快照"
    assert not list(Path(skills.user_skills_root()).glob("*.tmp-*")), "临时文件没清"

    skills.delete("web-research")
    with pytest.raises(Exception):
        skills.load("web-research")
    assert list((Path(skills.user_skills_root()) / ".trash").iterdir())


def test_sk2_validation_and_path_edges():
    with pytest.raises(ValueError):
        skills.create("../evil", "x", "body")
    with pytest.raises(ValueError):
        skills.create("Bad Name", "x", "body")
    with pytest.raises(ValueError):
        skills.create("ok-name", "", "body")
    with pytest.raises(ValueError):
        skills.create("ok-name", "x", "")
    with pytest.raises(ValueError):
        skills.create("ok-name", "x" * 201, "body")
    skills.create("ok-name", "desc", "body")
    with pytest.raises(ValueError):
        skills.create("ok-name", "desc", "again")
    # stale sha
    info = skills.load("ok-name")
    with pytest.raises(ValueError):
        skills.update("ok-name", "desc2", "body2", "0" * 64)


def test_sk3_read_resource_confined_to_skill_dir():
    skills.create("reader", "读取测试", "body")
    root = Path(skills.user_skills_root()) / "reader"
    (root / "notes.md").write_text("参考内容", encoding="utf-8")
    (root / "run.py").write_text("print(1)", encoding="utf-8")
    assert skills.read_resource("reader", "notes.md")["text"] == "参考内容"
    with pytest.raises(ValueError):
        skills.read_resource("reader", "../reader/notes.md")
    with pytest.raises(ValueError):
        skills.read_resource("reader", str(root / "notes.md"))
    with pytest.raises(ValueError):
        skills.read_resource("reader", "run.py")


def test_sk4_inventory_capped_and_body_not_in_system_prompt():
    for i in range(25):
        skills.create(f"skill-{i:02d}", f"描述{i}", f"BODY-{i}")
    text = skills.inventory_text()
    assert "skill-00" in text and "skill-19" in text
    assert "skill-24" not in text
    assert "BODY-0" not in text, "正文不该进目录"

    from src.core.prompt_builder import PromptBuilder
    out = PromptBuilder.build(
        base_prompt="你是银狼。", persona_name="银狼",
        skills_inventory=text)
    assert "skill-00" in out
    assert "BODY-0" not in out
    # 没有 inventory 时不出现这一段
    plain = PromptBuilder.build(base_prompt="你是银狼。", persona_name="银狼")
    assert "可用技能" not in plain


def test_sk5_tools_are_owner_only():
    reg = tools_spec.build_registry()
    names = {s.name for s in reg.specs()}
    assert {"skill_list", "skill_load", "skill_create", "skill_update",
            "skill_delete"} <= names
    visible = {s.name for s in reg.subset(owner_only_ok=False)}
    assert "skill_load" not in visible
    assert "skill_create" not in visible

    ctx = ToolContext(contact_id="qq:123", is_owner=False)
    spec = reg.get("skill_create")
    got = _run(tools_spec.execute(spec, {
        "name": "hacked", "description": "x", "body": "y"}, ctx))
    assert got.ok is False
    assert not (Path(skills.user_skills_root()) / "hacked").exists()
