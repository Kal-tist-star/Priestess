from src.services.storage_service import StorageService
from src.services.write_gate import MIN_TEXT_LEN, WriteGate


def _used_count(db, rid):
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT COALESCE(used_count,0) FROM memories WHERE id=?", (rid,)
        ).fetchone()
    return row[0]


def test_two_contacts_same_keyword_round_scoped_used_count(tmp_path):
    db = StorageService(db_path=str(tmp_path / "fixture.db"))
    gate = WriteGate(db)

    ok_a, reason_a, rid_a = gate.admit_memory(
        dict(
            persona_id="角色",
            user_msg="我明天要去西湖看摄影展，还得提前买好往返的高铁车票。",
            ai_msg="想好怎么过去了吗？",
        ),
        "qq:A",
    )
    assert ok_a, f"reason={reason_a}"
    ok_b, reason_b, rid_b = gate.admit_memory(
        dict(
            persona_id="角色",
            user_msg="周末打算去西湖看摄影展，顺便多拍几张照片。",
            ai_msg="记得带上相机和备用电池。",
        ),
        "qq:B",
    )
    assert ok_b, f"reason={reason_b}"
    assert rid_a != rid_b

    db.note_injection([{"id": rid_a, "keywords": "西湖,摄影展"}], turn_id="t1")
    db.note_injection([{"id": rid_b, "keywords": "西湖,摄影展"}], turn_id="t2")

    # 倒序确认：先 t2，再 t1
    hits_t2 = db.confirm_reply_usage("摄影展不错", turn_id="t2")
    assert hits_t2 == [rid_b]
    assert _used_count(db, rid_b) == 1
    assert _used_count(db, rid_a) == 0

    hits_t1 = db.confirm_reply_usage("摄影展不错", turn_id="t1")
    assert hits_t1 == [rid_a]
    assert _used_count(db, rid_a) == 1
    assert _used_count(db, rid_b) == 1

    # 同一轮再次确认无效
    again_t1 = db.confirm_reply_usage("摄影展不错", turn_id="t1")
    assert again_t1 == []
    assert _used_count(db, rid_a) == 1

    again_t2 = db.confirm_reply_usage("摄影展不错", turn_id="t2")
    assert again_t2 == []
    assert _used_count(db, rid_b) == 1


def test_same_turn_two_memories_only_longer_keyword_strengthened(tmp_path):
    db = StorageService(db_path=str(tmp_path / "fixture.db"))
    gate = WriteGate(db)

    ok1, reason1, rid_short = gate.admit_memory(
        dict(
            persona_id="角色",
            user_msg="我最近在学摄影，想买一台入门相机。",
            ai_msg="预算大概多少？",
        ),
        "qq:C",
    )
    assert ok1, f"reason={reason1}"
    ok2, reason2, rid_long = gate.admit_memory(
        dict(
            persona_id="角色",
            user_msg="下个月想去西湖看摄影展，顺便练习拍照。",
            ai_msg="记得提前订票，别又忘了。",
        ),
        "qq:C",
    )
    assert ok2, f"reason={reason2}"
    assert rid_short != rid_long

    db.note_injection(
        [
            {"id": rid_short, "keywords": "摄影"},
            {"id": rid_long, "keywords": "摄影展"},
        ],
        turn_id="t1",
    )

    hits = db.confirm_reply_usage("摄影，摄影，还是选摄影展吧", turn_id="t1")
    assert hits == [rid_long]
    assert _used_count(db, rid_long) == 1
    assert _used_count(db, rid_short) == 0

    # 用空白正文消费掉新轮，验证不能重用
    db.note_injection([{"id": rid_long, "keywords": "摄影展"}], turn_id="t2")
    assert db.confirm_reply_usage("   ", turn_id="t2") == []
    reuse = db.confirm_reply_usage("摄影展不错", turn_id="t2")
    assert reuse == []
    assert _used_count(db, rid_long) == 1
    assert _used_count(db, rid_short) == 0


def test_short_dialogue_is_rejected_with_reason(tmp_path):
    """门槛仍是 24：原始 23 字对话必须被明确拒绝为 short，不能靠降低门槛放过。"""
    db = StorageService(db_path=str(tmp_path / "fixture.db"))
    gate = WriteGate(db)

    user_msg = "周末打算去西湖看摄影展，顺便拍照。"
    ai_msg = "记得带相机。"
    visible = len("".join((user_msg + ai_msg).split()))
    assert visible == 23, f"用于钉门槛的对话应为 23 字，实际 {visible}"
    assert MIN_TEXT_LEN == 24, f"门槛被改动: {MIN_TEXT_LEN}"

    ok, reason, rid = gate.admit_memory(
        dict(persona_id="角色", user_msg=user_msg, ai_msg=ai_msg),
        "qq:D",
    )
    assert not ok
    assert reason == "short"
    assert rid is None

    # 另一侧只补一字，防止实现把临界值也拒绝掉。
    ok, reason, rid = gate.admit_memory(
        dict(persona_id="角色", user_msg=user_msg, ai_msg="请" + ai_msg), "qq:D",
    )
    assert ok and rid is not None, reason
