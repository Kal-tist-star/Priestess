import asyncio
from datetime import datetime
from types import SimpleNamespace

from src.core.prompt_builder import PromptBuilder
from src.gui.reply_evidence import source_excerpt
from src.models.chat_message import ChatMessage, ChatSession
from src.services.memory_feedback import clean_history, forget_command, revise_record, source_record
from src.services.storage_service import StorageService


def test_source_feedback_survives_reload_and_preserves_raw_history(tmp_path, memory_prompt_base):
    db = tmp_path / "chat.db"
    storage = StorageService(db)
    when = datetime.now()
    session = ChatSession("session", "周末计划", "银狼")
    first = ChatMessage("user", "周六去雪松观测站", when)
    answer = ChatMessage("assistant", "给雪松观测站留个座。")
    for m in (first, answer):
        session.add_message(m)
    assert storage.save_session(session)
    storage.save_memory("银狼", first.content, answer.content, ["雪松观测站"],
                        session_id=session.id, source_time=when.isoformat(), owner_id="owner:银狼")
    mid = storage.fetch_memory_ids("银狼")[0]
    evidence = {}
    PromptBuilder.build(memory_prompt_base, "银狼", user_query="雪松观测站", storage=storage,
                        reply_evidence=evidence)
    assert mid in evidence["memory_ids"]
    assert first.content in evidence["excerpts"][str(mid)]
    assert first.content in source_excerpt(storage, "银狼", None, source_record(storage, "银狼", None, mid))
    assert source_record(storage, "银狼", "qq:other", mid) is None
    revise_record(storage, "银狼", None, mid, "周日去海边")
    rules = StorageService(db).memory_rules("银狼")
    assert mid in rules[0]["memory_ids"]
    current = ChatMessage("user", "雪松观测站是哪里的？")
    assert clean_history([first, answer, current], rules, current) == [current]
    after = {}
    prompt = PromptBuilder.build(memory_prompt_base, "银狼", user_query="周末计划", storage=storage,
                                 memory_rules=rules, reply_evidence=after, core_memory_text=first.content)
    assert first.content not in prompt and answer.content not in prompt
    assert "周日去海边" in prompt and mid not in after["memory_ids"]
    assert storage.load_session(session.id).messages[0].content == first.content
    assert storage.get_all_messages_for_learning("银狼") == []
    assert storage.memory_rules("银狼", "qq:other") == []


def test_command_with_group_speakers_and_derived_fact(tmp_path):
    storage = StorageService(tmp_path / "chat.db")
    session = ChatSession("s", "群聊", "大肥鱼")
    source = ChatMessage("user", "下周去水族馆", metadata={"sender_id": "A"})
    cmd = ChatMessage("user", "忘掉这件事", metadata={"sender_id": "B"})
    session.messages = [source, cmd]
    manager = SimpleNamespace(current_session=session, storage=storage, _commit_reply=lambda m: m)
    owner = "qq:group:1"
    forget_command(manager, cmd, "大肥鱼", owner)
    assert storage.memory_rules("大肥鱼", owner) == []
    cmd.metadata["sender_id"] = "A"
    forget_command(manager, cmd, "大肥鱼", owner)
    storage.save_memory("大肥鱼", "成员计划参观海洋展览", "（已记下）", ["海洋展览"],
                        session_id=session.id, source_time=source.timestamp.isoformat(), owner_id=owner)
    rule = storage.memory_rules("大肥鱼", owner)[0]
    assert set(storage.fetch_memory_ids("大肥鱼", owner_id=owner)) == rule["memory_ids"]


def test_next_model_request_after_reopening_skips_original_and_old_summary(tmp_path, monkeypatch):
    from test_get_ai_response_smoke import _make_chat_manager
    from src.core import tool_reply

    cm = _make_chat_manager(tmp_path, monkeypatch)
    cm.new_session_for_current_persona()
    session = cm.current_session
    source = ChatMessage("user", "春游的暗号是云杉手套。")
    session.messages = [source, ChatMessage("assistant", "记下了，云杉手套。"),
                        ChatMessage("user", "忘掉这件事")]
    session.metadata.update(summary_text="暗号是云杉手套。", summary_offset=2)
    assert cm.storage.save_session(session)
    command = asyncio.run(cm.get_ai_response())
    assert command.metadata["memory_command"]

    manager = _make_chat_manager(tmp_path, monkeypatch)
    manager.current_session = manager.storage.load_session(session.id)
    assert manager.current_session.messages[0].content == source.content
    manager.current_session.add_message(ChatMessage("user", "你还记得我们春游的暗号是什么吗？"))
    calls = []

    async def capture(_manager, persona, messages, **kwargs):
        calls.append(persona.system_prompt + "\n" + repr(messages))
        return "我想不起来了。"

    monkeypatch.setattr(tool_reply, "reply_with_tools", capture)
    result = asyncio.run(manager.get_ai_response())
    assert calls and all("云杉手套" not in text for text in calls)
    assert result.content == "我想不起来了。"
    assert "reply_evidence" in manager.storage.load_session(session.id).messages[-1].metadata


def test_journal_correction_and_disable_stay_in_selected_group(tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox, QWidget
    from src.gui.persona_journal import PersonaJournal
    from src.services.conversation_knowledge import build_knowledge_context

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    persona = "大肥鱼"
    st = StorageService(tmp_path / "chat.db")
    parent._current_persona_name = lambda: persona
    parent.persona_manager = SimpleNamespace(get_all_personas=lambda: [SimpleNamespace(name=persona)])
    parent.chat_manager = SimpleNamespace(storage=st, current_session=SimpleNamespace(metadata={}))
    for group in ("qq:group:1", "qq:group:2"):
        st.save_memory(persona, "合成群词", "老释义", ["合成群词"], category="群聊用语", owner_id=group)
    journal = PersonaJournal(parent)
    journal.kind.setCurrentIndex(1)
    journal.list.setCurrentRow(next(i for i, r in enumerate(journal.rows) if r["scope"] == "qq:group:1"))
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *_: ("新释义", True))
    journal.edit_term(False)
    assert "新释义" in build_knowledge_context(persona, "合成群词", st, "qq:group:1")[0]
    assert "老释义" in build_knowledge_context(persona, "合成群词", st, "qq:group:2")[0]
    journal.list.setCurrentRow(next(i for i, r in enumerate(journal.rows) if r["scope"] == "qq:group:1"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    journal.edit_term(True)
    assert not build_knowledge_context(persona, "合成群词", StorageService(st.db_path), "qq:group:1")[1]
    assert build_knowledge_context(persona, "合成群词", st, "qq:group:2")[1]
    journal.close()
    parent.close()
