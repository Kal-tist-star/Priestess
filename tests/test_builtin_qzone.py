# -*- coding: utf-8 -*-
"""`post_qzone` 工具门禁（2026-10-27）

  Q-T1  桥连着：当场发，正文进 `send_qzone_msg`
  Q-T2  core 模式（GUI 没 bridge）：写进 qzone_requests，回"排上了"且不说已发
  Q-T3  没桥也没 storage：如实失败
  Q-T4  超过 120 字：拒，不截断
  Q-T5  owner_only：非主人私聊/群里不可见也不可执行
  Q-T6  空间人设取 qq_bridge.persona，不取桌面当前人设
"""

from __future__ import annotations

import asyncio

import pytest

from src.services.qzone_requests import QzoneRequests
from src.services.storage_service import StorageService
from src.tools import spec as tools_spec
from src.tools.builtin_qzone import _post, _space_persona
from src.tools.spec import ToolContext


class _FakeBridge:
    def __init__(self, connections=1):
        self.connections = connections
        self.calls = []

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        return {"tid": "tid-qzone"}


class _FakeCM:
    def __init__(self, storage=None, persona="银狼"):
        self.storage = storage
        self._persona = persona

    def _get_config(self):
        return {
            "qzone": {"enabled": True, "max_per_day": 3, "min_interval_min": 60},
            "qq_bridge": {"persona": self._persona},
        }


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def tmp_storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "chats.db"))


@pytest.fixture(autouse=True)
def _qzone_data_root(tmp_path, monkeypatch):
    """工具里的 QzonePublisher 默认落到 data_root()/memories —— 钉到 tmp。"""
    monkeypatch.setattr("src.services.qzone_publisher.data_root", lambda: tmp_path)


def test_qt1_direct_publish_when_bridge_connected(tmp_path, tmp_storage):
    bridge = _FakeBridge(connections=1)
    ctx = ToolContext(persona_name="银狼", chat_manager=_FakeCM(tmp_storage),
                      bridge=bridge, is_owner=True)
    got = _run(_post({"text": "今天赢了一把"}, ctx))
    assert got.ok is True
    assert "发出去了" in got.text
    assert bridge.calls[0][0] == "send_qzone_msg"
    assert bridge.calls[0][1]["content"] == "今天赢了一把"


def test_qt2_core_mode_queues_without_claiming_sent(tmp_path, tmp_storage):
    ctx = ToolContext(persona_name="银狼", chat_manager=_FakeCM(tmp_storage),
                      bridge=None, is_owner=True)
    got = _run(_post({"text": "等核心发"}, ctx))
    assert got.ok is True
    assert "排上了" in got.text and "发出去了" not in got.text
    reqs = QzoneRequests(tmp_storage)
    assert reqs.count_pending() == 1
    claimed = reqs.claim_next()
    assert claimed["text"] == "等核心发"


def test_qt3_no_bridge_no_storage_fails():
    class _NoStore:
        storage = None

        def _get_config(self):
            return {"qq_bridge": {"persona": "银狼"}}

    ctx = ToolContext(persona_name="银狼", chat_manager=_NoStore(),
                      bridge=None, is_owner=True)
    got = _run(_post({"text": "发不出去"}, ctx))
    assert got.ok is False
    assert "发不了" in got.text


def test_qt4_too_long_is_rejected(tmp_path, tmp_storage):
    ctx = ToolContext(persona_name="银狼", chat_manager=_FakeCM(tmp_storage),
                      bridge=_FakeBridge(), is_owner=True)
    got = _run(_post({"text": "字" * 121}, ctx))
    assert got.ok is False
    assert "太长" in got.text


def test_qt5_owner_only_gate(tmp_path, tmp_storage):
    reg = tools_spec.build_registry()
    spec = reg.get("post_qzone")
    assert spec is not None and spec.owner_only is True

    stranger = ToolContext(contact_id="qq:123", is_owner=False,
                           chat_manager=_FakeCM(tmp_storage), bridge=None)
    got = _run(tools_spec.execute(spec, {"text": "陌生人也想发"}, stranger))
    assert got.ok is False
    assert "主人" in got.text
    assert QzoneRequests(tmp_storage).count_pending() == 0


def test_qt6_space_persona_comes_from_qq_bridge(tmp_storage):
    ctx = ToolContext(persona_name="普瑞塞斯", chat_manager=_FakeCM(tmp_storage),
                      bridge=None, is_owner=True)
    assert _space_persona(ctx) == "银狼"
