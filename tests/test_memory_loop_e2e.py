import asyncio
import sqlite3

import pytest

from src.core import tool_reply
from src.core.reply_generation import ReplySaveError
from src.models.chat_message import ChatMessage
from src.services.storage_service import StorageService
from test_get_ai_response_smoke import _make_chat_manager


@pytest.mark.parametrize("case", ["save_failed", "cropped", "silent", "partial", "wrong_persona"])
def test_rejected_reply(tmp_path, monkeypatch, case):
    cm = _make_chat_manager(tmp_path, monkeypatch)
    session = cm.switch_persona("大肥鱼")
    db = cm.storage
    db.save_memory("大肥鱼", "我买了北极星望远镜", "好", ["北极星望远镜"])
    db.note_injection([{"id": 1}], turn_id="turn")
    ev = {"turn_id": "turn", "memory_ids": [] if case == "cropped" else [1]}
    meta = {"reply_evidence": ev, "persona": "别人" if case == "wrong_persona" else "大肥鱼",
            "silence": case == "silent"}
    if case == "partial":
        meta["reply_status"] = "partial"
    msg = ChatMessage("assistant", "北极星望远镜", metadata=meta)
    if case == "save_failed":
        monkeypatch.setattr(db, "add_message", lambda *a: False)
        with pytest.raises(ReplySaveError):
            cm._commit_reply(msg)
        assert msg not in session.messages
    else:
        cm._commit_reply(msg)
    cm._note_sticker_usage(msg, "大肥鱼")
    with db._get_connection() as c:
        assert c.execute("SELECT used_count FROM memories").fetchone()[0] == 0
        assert not c.execute("SELECT * FROM memory_usage_ledger").fetchall()


def test_migration(tmp_path):
    path = str(tmp_path / "old.db")
    db = StorageService(path)
    with db._get_connection() as c:
        assert c.execute("pragma user_version").fetchone()[0] == 10
        db.save_memory("p", "过去的记录", "好", ["过去"])
        c.execute("UPDATE memories SET used_count=7")
        c.execute("drop table memory_usage_ledger")
        c.execute("pragma user_version=9")
        c.commit()
    for _ in range(2):
        with StorageService(path)._get_connection() as c:
            assert c.execute("pragma user_version").fetchone()[0] == 10
            assert c.execute("SELECT used_count FROM memories").fetchone()[0] == 7
            with pytest.raises(sqlite3.IntegrityError), c:
                c.execute("insert into memory_usage_ledger values(NULL,'x','now')")


@pytest.mark.parametrize("answer", ["北极星望远镜还在阳台。", "今天没看见。"])
def test_formal_reply(tmp_path, monkeypatch, answer):
    cm = _make_chat_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    old = cm.switch_persona("大肥鱼")
    db = cm.storage
    for word in ["北极星望远镜"] + [f"苹果派配方{i}" for i in range(9)]:
        db.save_memory("大肥鱼", f"我昨天买了{word}，终于等到降价了。", "好好收着。", [word], session_id=old.id)
    new = cm.new_session_for_current_persona()
    assert old.id != new.id
    cm.add_user_message("还记得我买的北极星望远镜吗？")
    prompts = []

    async def reply(manager, persona, messages, **kwargs):
        prompts.append(persona.system_prompt)
        return answer

    monkeypatch.setattr(tool_reply, "reply_with_tools", reply)
    msg = asyncio.run(cm.get_ai_response())
    assert "我昨天买了北极星望远镜" in prompts[0]
    evidence = msg.metadata["reply_evidence"]
    assert 1 in evidence["memory_ids"]
    key = f"{new.id}:{msg.timestamp.isoformat()}"
    assert evidence["reply_id"] == key
    assert evidence["used_ids"] == ([1] if answer.startswith("北") else [])
    db.note_injection([{"id": 1, "keywords": "北极星望远镜"}], turn_id=evidence["turn_id"])
    cm._note_sticker_usage(msg, "大肥鱼")
    with db._get_connection() as c:
        expected = int(answer.startswith("北"))
        assert [r[0] for r in c.execute("select used_count from memories where id<=10 order by id")] == [expected]+[0]*9
        assert [tuple(r) for r in c.execute("select memory_id,reply_id from memory_usage_ledger")] == [(1,key)]*expected
