# -*- coding: utf-8 -*-
"""工具权限门禁（2026-10-27）

G-P1  默认安全：没有 tools 段 → qq+memory+web，destructive 全拒
G-P2  settings.tools 能开 computer + allow_destructive
G-P3  显式 env 优先于 settings（测试/无头/排障）
G-P4  grant/revoke 往返；撤销后不留潜伏的 destructive 授权
G-P5  owner_only：桌面/主人私聊可见可执行；群/非主人私聊不可见也不可执行
G-P6  干净包强制去掉 computer 与 allow_destructive
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

from src.models.config import ConfigManager
from src.services import permissions as perm
from src.tools import spec as ts
from src.tools.spec import (
    DANGER_DESTRUCTIVE,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
)


def _run(coro):
    return asyncio.run(coro)


async def _ok(args, ctx):
    return ToolResult.done("做完了")


def _destructive_spec(name="perm_probe"):
    return ToolSpec(
        name=name,
        description="权限门禁用的探针工具（不对外注册）",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_ok,
        danger=DANGER_DESTRUCTIVE,
    )


def _clear_env(monkeypatch):
    monkeypatch.delenv("PURESIS_TOOLS", raising=False)
    monkeypatch.delenv("PURESIS_TOOL_ALLOW", raising=False)


def test_gp1_defaults_are_safe(monkeypatch):
    _clear_env(monkeypatch)
    perm.apply_permissions(perm.ToolPermissions())
    assert ts.enabled_groups() == ("qq", "memory", "web")
    blocked = ts._danger_gate(_destructive_spec(), ToolContext())
    assert blocked, "默认状态下 destructive 必须被拒"


def test_gp2_config_opens_computer_and_destructive(monkeypatch):
    _clear_env(monkeypatch)
    p = perm.normalize_tools_config({
        "groups": ["qq", "memory", "web", "computer"],
        "allow_destructive": True,
    })
    perm.apply_permissions(p)
    assert "computer" in ts.enabled_groups()
    assert ts._danger_gate(_destructive_spec(), ToolContext()) == ""


def test_gp3_env_overrides_config(monkeypatch):
    _clear_env(monkeypatch)
    perm.apply_permissions(perm.ToolPermissions(
        groups=("qq", "computer"), allow_destructive=True))
    monkeypatch.setenv("PURESIS_TOOLS", "web")
    monkeypatch.setenv("PURESIS_TOOL_ALLOW", "none")
    assert ts.enabled_groups() == ("web",)
    assert ts._danger_gate(_destructive_spec(), ToolContext()), \
        "env 明确关掉 destructive 时，config 里的 true 不能越权"


def test_gp4_grant_revoke_roundtrip(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    cm = ConfigManager(config_path=str(tmp_path / "settings.json"))
    granted = perm.grant_computer_access(cm, reason="测试授权")
    assert granted.has("computer") and granted.allow_destructive
    assert "computer" in cm.get("tools")["groups"]
    assert cm.get("tools")["granted_by"] == "owner"
    assert "computer" in ts.enabled_groups()

    revoked = perm.revoke_computer_access(cm)
    assert not revoked.has("computer") and not revoked.allow_destructive
    assert "computer" not in cm.get("tools")["groups"]
    assert cm.get("tools")["allow_destructive"] is False
    assert "computer" not in ts.enabled_groups()


def test_gp5_owner_only_hidden_and_blocked_outside_owner_private():
    calls = []

    async def _handler(args, ctx):
        calls.append(ctx.contact_id)
        return ToolResult.done("动了")

    spec = ToolSpec(
        name="owner_probe",
        description="owner_only 门禁探针（描述足够长）",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_handler,
        owner_only=True,
    )
    reg = ToolRegistry()
    reg.register(spec)

    assert [s.name for s in reg.subset(owner_only_ok=False)] == []
    assert [s.name for s in reg.subset(owner_only_ok=True)] == ["owner_probe"]

    owner = ToolContext(contact_id="owner:银狼")
    group_owner = ToolContext(contact_id="qq:group:1", is_owner=True, is_group=True)
    stranger = ToolContext(contact_id="qq:123", is_owner=False)
    assert owner.owner_ok() is True
    assert group_owner.owner_ok() is False
    assert stranger.owner_ok() is False

    assert _run(ts.execute(spec, {}, stranger)).ok is False
    assert calls == [], "非主人居然执行了 owner_only 工具"
    assert _run(ts.execute(spec, {}, owner)).ok is True
    assert calls == ["owner:银狼"]


def test_gp6_clean_build_scrubs_computer_grant():
    path = Path(__file__).resolve().parent.parent / "scripts" / "build.py"
    spec = importlib.util.spec_from_file_location("puresis_build_for_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    data = mod._scrub_tools({
        "tools": {"groups": ["qq", "memory", "web", "computer"],
                  "allow_destructive": True, "granted_by": "owner"},
    })
    assert "computer" not in data["tools"]["groups"]
    assert data["tools"]["allow_destructive"] is False
    assert data["tools"]["granted_by"] == ""


def test_gp7_refresh_from_disk_hot_reloads(tmp_path, monkeypatch):
    """core 不重启也能拿到设置页的授权/撤销（mtime 变了才 apply）。"""
    _clear_env(monkeypatch)
    cm = ConfigManager(config_path=str(tmp_path / "settings.json"))
    cm.set("tools", {"groups": ["qq", "memory", "web"],
                     "allow_destructive": False})
    perm.apply_from_config(cm)
    assert "computer" not in ts.enabled_groups()

    cm.set("tools", {"groups": ["qq", "memory", "web", "computer"],
                     "allow_destructive": True})
    got = perm.refresh_from_disk(cm)
    assert got is not None and got.has("computer")
    assert "computer" in ts.enabled_groups()
    assert ts._danger_gate(_destructive_spec(), ToolContext()) == ""


def test_gp8_context_flags_drive_owner_only_visibility():
    """tool_reply 的 (is_owner,is_group) → owner_only 工具只在桌面/主人私聊出现。"""
    from types import SimpleNamespace
    from src.core.tool_reply import context_flags

    def cm(meta, speaker=None):
        obj = SimpleNamespace(current_session=SimpleNamespace(metadata=meta))
        obj._current_speaker_meta = speaker
        return obj

    cases = {
        "desktop": (cm({}), True, False),
        "owner_private": (cm({"contact_id": "owner:银狼"}), True, False),
        "stranger_private": (cm({"contact_id": "qq:123"}), False, False),
        "group_owner": (cm({"contact_id": "qq:group:7", "group_id": "7"},
                           {"trust_tier": 0, "sender_id": "qq:999"}),
                        True, True),
        "group_other": (cm({"contact_id": "qq:group:7", "group_id": "7"},
                           {"trust_tier": 2, "sender_id": "qq:123"}),
                        False, True),
    }
    reg = ToolRegistry()
    reg.register(ToolSpec(
        name="owner_probe2", description="owner_only 上下文探针（够长）",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=_ok, owner_only=True))
    for name, (obj, want_owner, want_group) in cases.items():
        got_owner, got_group = context_flags(obj)
        assert (got_owner, got_group) == (want_owner, want_group), name
        ctx = ToolContext(contact_id=(obj.current_session.metadata or {}).get("contact_id", ""),
                          is_owner=got_owner, is_group=got_group)
        names = [s.name for s in reg.subset(owner_only_ok=ctx.owner_ok())]
        expect = ["owner_probe2"] if (want_owner and not want_group) else []
        assert names == expect, name
