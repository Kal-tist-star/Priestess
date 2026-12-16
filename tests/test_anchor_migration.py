"""合成锚点、隔离 SQLite 快照与实际情景记忆链路。"""

from datetime import datetime
import json
import sqlite3

import pytest

from scripts import migrate_anchors as migration
from src.core.prompt_builder import PromptBuilder
from src.services.episodic_memory import Episode, EpisodicMemory
from src.services.memory_feedback import revise_record
from src.services.storage_service import StorageService


P = "银狼"
OWNER = "owner:银狼"
QQ = "qq:12345"


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr("src.services.episodic_memory.data_root", lambda: tmp_path)
    (tmp_path / ".anchor-sandbox").touch()
    folder = tmp_path / "memories"
    folder.mkdir()
    storage = StorageService(tmp_path / "synthetic.db")
    entries, claims = [], []

    def seed(owner, text, *, policy="yes", feedback=None):
        item = dict(user_msg=text, ai_msg="合成回声", emotion_discrete="开心",
                    emotion_valence=0.8, emotion_intensity=0.95,
                    timestamp=datetime.now().isoformat(), id=f"anchor_{len(entries)}",
                    anchor_type="高强度情感", recall_count=0)
        entries.append(item)
        mid, ok = storage.save_memory(P, text, item["ai_msg"], ["合成"], owner_id=owner)
        assert ok
        if policy != "yes":
            storage.update_memory_policy(mid, proactive_use=policy)
        if feedback is not None:
            revise_record(storage, P, owner, mid, feedback)
        claims.append(dict(persona=P, contact_id=owner, memory_id=mid,
                           sha256=migration.fingerprint(item)))
        return item

    def snapshot():
        with storage._get_connection() as src:
            dst = sqlite3.connect(tmp_path / "chats.db")
            try:
                src.backup(dst)
            finally:
                dst.close()
        path = folder / f"{P}_anchors.json"
        path.write_bytes(json.dumps(dict(persona=P, anchors=entries)).encode())
        return path

    return seed, snapshot, claims


def test_preview_merge_replay_restore(tmp_path, sandbox, memory_prompt_base):
    seed, snapshot, claims = sandbox
    item = seed(OWNER, "合成紫杉音乐会")
    seed(QQ, "合成松鼠车站")
    source = snapshot()
    original = source.read_bytes()
    dest = migration.target(source.parent, P, OWNER)
    qq = migration.target(source.parent, P, QQ)
    old = Episode(user_msg=item["user_msg"], ai_msg=item["ai_msg"], timestamp=item["timestamp"],
                  used_count=1, significance=0.64).to_dict()
    old.pop("anchor")
    start = json.dumps(dict(persona=P, episodes=[old])).encode()
    dest.write_bytes(start)
    files = set(tmp_path.rglob("*"))
    stats = migration.migrate(tmp_path, P, claims)
    assert stats == dict(added=1, marked=1, skipped=0, applied=False)
    assert set(tmp_path.rglob("*")) == files and dest.read_bytes() == start
    assert migration.migrate(tmp_path, P, claims, apply=True) == dict(stats, applied=True)
    assert migration.migrate(tmp_path, P, claims, apply=True)["already_applied"]
    assert migration.migrate(tmp_path, P, claims)["added"] == 0
    assert source.read_bytes() == original
    for owner, visible, hidden in [(OWNER, "紫杉音乐会", "松鼠车站"), (QQ, "松鼠车站", "紫杉音乐会")]:
        service = EpisodicMemory(P, owner)
        ep, = service._episodes
        assert ep.anchor and ep.used_count == int(owner == OWNER)
        prompt = PromptBuilder.build(memory_prompt_base, P, episodic=service)
        assert prompt.count(visible) == 1 and hidden not in prompt
        rules = [dict(user_text=ep.user_msg, reply_text="", message_time="", replacement="")]
        assert visible not in PromptBuilder.build(memory_prompt_base, P, episodic=service, memory_rules=rules)
    assert not EpisodicMemory("流萤", QQ)._episodes
    assert migration.restore(tmp_path, P) == {"restored": 2}
    assert dest.read_bytes() == start and not qq.exists() and source.read_bytes() == original


def test_unverified_ambiguous_blocked_and_truncated_are_quarantined(tmp_path, sandbox):
    seed, snapshot, claims = sandbox
    seed(OWNER, "缺确认")
    claims.clear()
    seed(OWNER, "归属不符")
    claims[-1]["contact_id"] = QQ
    seed(OWNER, "重复声明")
    claims.append(dict(claims[-1]))
    seed(OWNER, "跨联系人同文")
    seed(QQ, "跨联系人同文")
    seed(OWNER, "重" * 200)
    seed(OWNER, "内容已变")["timestamp"] = "2025-01-01"
    seed(OWNER, "禁用内容", policy="no")
    seed("qq:2", "已遗忘的合成消息", feedback="")
    seed("qq:3", "已纠正的合成消息", feedback="新内容")
    source = snapshot()
    result = migration.migrate(tmp_path, P, claims, apply=True)
    assert result["skipped"] == 10
    assert list(source.parent.iterdir()) == [source]
    assert (tmp_path / f"{P}.anchor-backup.json").is_file()


def test_partial_write_can_be_restored_without_overwriting_new_data(tmp_path, sandbox, monkeypatch):
    seed, snapshot, claims = sandbox
    seed(OWNER, "合成一")
    seed(QQ, "合成二")
    source = snapshot()
    first = migration.target(source.parent, P, OWNER)
    real = migration.atomic_write

    def fail_second(path, blob):
        if path != first:
            raise OSError("模拟中断")
        real(path, blob)

    monkeypatch.setattr(migration, "atomic_write", fail_second)
    with pytest.raises(OSError):
        migration.migrate(tmp_path, P, claims, apply=True)
    with pytest.raises(ValueError, match="迁移中断"):
        migration.migrate(tmp_path, P, claims, apply=True)
    after = first.read_bytes()
    first.write_bytes(b"new data")
    with pytest.raises(ValueError, match="拒绝覆盖"):
        migration.restore(tmp_path, P)
    assert first.read_bytes() == b"new data"
    first.write_bytes(after)
    assert migration.restore(tmp_path, P) == {"restored": 1}
    assert not first.exists()


def test_missing_scope_or_snapshot_never_defaults_to_owner(tmp_path, sandbox):
    seed, snapshot, claims = sandbox
    seed(QQ, "合成隔离")
    snapshot()
    for owner in ("", "owner:流萤", "qq_12345", "../"):
        with pytest.raises(ValueError):
            migration.target(tmp_path, P, owner)
    with pytest.raises(ValueError):
        migration.migrate(tmp_path, "../", claims)
    (tmp_path / "chats.db").unlink()
    with pytest.raises(sqlite3.OperationalError):
        migration.migrate(tmp_path, P, claims, apply=True)
    (tmp_path / ".anchor-sandbox").unlink()
    with pytest.raises(ValueError):
        migration.migrate(tmp_path, P, claims, apply=True)
    assert not (tmp_path / f"{P}.anchor-backup.json").exists()


def test_new_episode_single_injection_and_independent_cooldown(sandbox, monkeypatch, memory_prompt_base):
    from src.models.emotion_state import EmotionState
    emotion = EmotionState(discrete="开心", intensity=0.95)
    service = EpisodicMemory(P, OWNER)
    other = EpisodicMemory(P, QQ)
    marker = "雪松灯塔"
    ep = service.try_encode(marker, "合成", emotion)
    assert ep.anchor and ep.significance >= 0.9
    assert not service.try_encode("第二条", "同一分钟", emotion).anchor
    assert other.try_encode("好耶", "合成", EmotionState()).anchor
    assert EpisodicMemory(P, "qq:group:6").try_encode(
        "转折", "合成", EmotionState(), {"turning_point": "转喜"}).anchor
    assert not list(service._persistence_path.parent.glob("*_anchors.json"))
    assert marker not in other.get_episodes_for_prompt()
    monkeypatch.setattr("src.services.episodic_memory.random.random", lambda: 0)
    monkeypatch.setattr("src.services.episodic_memory.random.choice", lambda rows: rows[0])
    recall = service.maybe_recall(marker, emotion)
    assert marker in recall
    prompt = PromptBuilder.build(memory_prompt_base, P, episodic=service, recalled_memory=recall)
    assert prompt.count(marker) == 1
    ep.follow_up_resolved = True
    assert service.maybe_recall(marker, emotion) is None
    assert service.get_episodes_for_prompt().count(marker) == 1


def test_old_entry_points_removed_and_thought_retained(memory_prompt_base):
    import inspect
    from src.core.chat_manager import ChatManager
    from src.models.emotion_state import EmotionState
    from src.services.inner_monologue import InnerMonologueGenerator
    assert not hasattr(ChatManager, "_get_emotion_anchor")
    assert "emotion_anchor" not in inspect.signature(PromptBuilder.build).parameters
    generator = InnerMonologueGenerator()
    assert not hasattr(generator, "build_prompt")
    thought = generator.generate("合成", EmotionState(valence=-0.7), "calm", "friend", "", "")
    prompt = PromptBuilder.build(memory_prompt_base, P, inner_thought=thought.to_prompt_text())
    assert thought.situational_read and thought.situational_read in prompt


def test_faded_episode_is_not_revived(tmp_path, sandbox):
    seed, snapshot, claims = sandbox
    anchor = seed(QQ, "已衰减的经历")
    dest = migration.target(snapshot().parent, P, QQ)
    ep = Episode.from_dict(anchor)
    ep.faded = True
    ep.significance = 0.1
    original = json.dumps(dict(persona=P, episodes=[ep.to_dict()])).encode()
    dest.write_bytes(original)
    assert migration.migrate(tmp_path, P, claims, apply=True)["skipped"] == 1
    assert dest.read_bytes() == original
