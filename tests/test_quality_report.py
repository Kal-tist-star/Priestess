"""3G 离线报告，只用合成快照与临时日志。"""
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from scripts import quality_report as report


def test_last_twenty_and_scope():
    metrics = report.report_metrics([["相同"] * 21, ["相同"]])
    assert metrics["重复相似度均值"][:2] == (1, 190)
    assert metrics["相似度 >0.8 的比例"][:2] == (1, 190)
    assert metrics["平均字数"][:2] == (2, 22)
    assert report.report_metrics([["不同"], ["不同"]])["重复相似度均值"][0] is None
    assert report.report_metrics([["甲乙丙丁戊", "甲乙丙丁戊己"]])["相似度 >0.8 的比例"][0] == 0


def test_replay_excludes_silence_and_marks_unknown(tmp_path):
    file = tmp_path / "sample.json"
    file.write_text(json.dumps([dict(returned="嗯", silence=False),
                                dict(returned="[已读不回]", silence=True)]), encoding="utf8")
    result = report.replay(file)["固定回放"]
    assert result["平均字数"][:2] == (1, 1)
    for name in ("重生成率", "主动消息十分钟回应率", "人工客服腔或总结腔", "重复相似度均值"):
        assert result[name][:2] == (None, 0)
    assert "未验" in report.render({"合成": result}, "回放", 0)


def test_snapshot_scope_delivery_trace_and_silence(tmp_path):
    now = datetime(2026, 12, 16, 12).timestamp()

    def at(delta):
        return datetime.fromtimestamp(now + delta).isoformat()

    path = tmp_path / "chats.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE sessions(id, persona_id, metadata);
        CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content, timestamp, metadata);
        INSERT INTO sessions VALUES ('a','甲','{}'), ('b','甲','{"contact_id":"qq:2"}'), ('c','乙','{}');
    """)
    def add(sid, delta, role, body, **meta):
        con.execute("INSERT INTO messages VALUES (NULL,?,?,?,?,?)",
                    (sid, role, body, at(delta), json.dumps(meta)))
    add("a", -90000, "assistant", "窗口外")
    add("a", -4000, "assistant", "不应计入", is_error=True)
    add("a", -3900, "assistant", "不应计入", reply_status="partial")
    add("a", -3800, "assistant", "不应计入", silence=True)
    add("a", -3000, "assistant", "第一条", proactive=True, delivery_id="desktop")
    add("a", -2400, "user", "游戏打赢了")
    add("a", -2300, "user", "游戏还玩吗")
    add("a", -2100, "user", "在吗")
    add("a", -2000, "assistant", "两字[sticker:happy]")
    add("b", -2000, "assistant", "两字")
    add("b", -1500, "assistant", "消息", proactive=True, delivery_id="qq", outbox_id=1)
    add("b", -1499, "assistant", "续", proactive=True, delivery_id="qq", outbox_id=2)
    add("a", -1450, "user", "跨联系人不能记成回应")
    add("b", -899, "user", "超时")
    add("b", -599, "assistant", "还没到期", proactive=True, delivery_id="pending")
    add("c", -1000, "assistant", "测试", postprocess_trace={"retry_count": 1})
    con.commit()
    con.close()
    before = path.read_bytes()
    rows = [dict(kind="switch"), dict(kind="turn", error=True), dict(kind="turn", ts="bad"),
            dict(kind="turn", ts=at(-2350), session_id="a", persona="甲", silence=True),
            dict(kind="turn", ts=at(-2000), session_id="a", persona="甲",
                 retry_count=1, t_first_token=2.5, t_submit=2),
            dict(kind="turn", ts=at(-1950), session_id="b", persona="甲",
                 retry_count=0, t_first_token=5, t_submit=3)]
    (tmp_path / "turn.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n{", encoding="utf8")
    data, skipped = report.snapshot(tmp_path, tmp_path, 1, now)
    assert path.read_bytes() == before and skipped == 2
    m = data["甲"]
    assert m["平均字数"][:2] == (2, 2)
    assert m["重复相似度均值"][0] is None
    assert m["重生成率"][:2] == (.5, 2)
    assert m["首响 p95 秒（桌面埋点）"][:2] == (2, 2)
    assert m["首响 p50 秒（桌面埋点）"][0] == 1.25
    assert m["主动消息十分钟回应率"][:2] == (.5, 2)
    assert m["静默后两轮内追问的会话比例"][:2] == (.5, 2)
    assert m["同话题连续轮数估计"][:2] == (2, 1)
    assert data["乙"]["重生成率"][:2] == (1, 1)
    assert data["乙"]["静默后两轮内追问的会话比例"][0] is None
    assert "跨联系人不能记成回应" not in report.render(data, "合成", skipped)


@pytest.mark.parametrize("extra", [[], ["--days", "0"]])
def test_cli_no_implicit_live_data(tmp_path, monkeypatch, extra):
    monkeypatch.delenv("PURESIS_DATA_ROOT", raising=False)
    output = tmp_path / "report.md"
    run = subprocess.run([sys.executable, str(Path(report.__file__)), "--out", str(output), *extra],
                         cwd=tmp_path, capture_output=True)
    assert run.returncode == 2 and not output.exists()
