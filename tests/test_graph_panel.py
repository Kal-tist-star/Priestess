"""关系星图面板（`src/gui/graph_panel.py`）的守门测试。

只测"面板有没有把数据说对、点下去有没有反应、空库会不会炸"这类会让用户看见
错误的东西；绘制细节（半径公式、渐变）不测——它们改了只要图还像星图就算过。
"""

import json
import sqlite3

import pytest

from PyQt6.QtWidgets import QApplication

from src.gui import graph_panel as gp


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _make_db(path, rows):
    """造一只最小可读的记忆库（列名对齐 knowledge_graph.load_memories）。"""
    conn = sqlite3.connect(str(path))
    conn.execute(
        """CREATE TABLE memories (
            id INTEGER PRIMARY KEY, persona_id TEXT, user_msg TEXT, ai_msg TEXT,
            category TEXT, emotion TEXT, significance REAL, timestamp TEXT,
            used_count INTEGER, recall_count INTEGER, entity_tags TEXT)"""
    )
    conn.executemany(
        "INSERT INTO memories VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows
    )
    conn.commit()
    conn.close()


def _tag(**kw):
    return json.dumps(kw, ensure_ascii=False)


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "chats.db"
    _make_db(path, [
        # 普瑞赛斯说起"银狼" —— 人名撞上别的人设，构成 cross 边
        (1, "普瑞赛斯", "银狼今天又在改权限", "她一直那样", "fact", "平静",
         0.9, "2026-10-28T10:00", 3, 1,
         _tag(人物=["银狼"], 概念=["权限"])),
        (2, "普瑞赛斯", "我修好了那个重构", "辛苦了", "fact", "开心",
         0.7, "2026-10-28T11:00", 0, 0,
         _tag(概念=["重构"])),
        (3, "银狼", "今晚要不要打游戏", "来", "life", "期待",
         0.8, "2026-10-28T22:00", 1, 0,
         _tag(概念=["游戏"])),
    ])
    return path


def test_panel_builds_from_db_and_lists_personas(qapp, db):
    panel = gp.GraphPanel(db_path=db)
    try:
        data = panel.canvas.graph()
        assert data.stats["memories"] == 3
        assert {n.kind for n in data.nodes} == {"core", "entity", "memory"}
        items = [panel.persona_box.itemText(i) for i in range(panel.persona_box.count())]
        assert items[0] == "全部"
        assert set(items[1:]) == {"银狼", "普瑞赛斯"}
        assert "记忆 3" in panel.stats_label.text()
    finally:
        panel.deleteLater()


def test_persona_filter_keeps_only_that_core(qapp, db):
    panel = gp.GraphPanel(db_path=db)
    try:
        panel.persona_box.setCurrentText("银狼")
        data = panel.canvas.graph()
        cores = [n for n in data.nodes if n.kind == "core"]
        assert [n.label for n in cores] == ["银狼"]
        assert all(n.persona == "银狼" for n in data.nodes if n.kind == "memory")
        # 全量人设仍参与 cross 判定：银狼的记忆里没人提普瑞赛斯，所以是 0
        assert data.stats["cross_edges"] == 0
    finally:
        panel.deleteLater()


def test_cross_edges_are_detected_and_marked(qapp, db):
    panel = gp.GraphPanel(db_path=db)
    try:
        data = panel.canvas.graph()
        assert data.stats["cross_edges"] >= 1
        assert data.stats["cross_personas"] == ["普瑞赛斯→银狼"]
        keys = panel.canvas._cross_keys()
        assert any(n.kind == "core" for n in data.nodes if n.key in keys)
        assert any(n.kind == "entity" for n in data.nodes if n.key in keys)
    finally:
        panel.deleteLater()


def test_selecting_memory_node_shows_original_text(qapp, db):
    panel = gp.GraphPanel(db_path=db)
    try:
        mem = next(n for n in panel.canvas.graph().nodes if n.kind == "memory")
        panel._on_node_selected(mem)
        assert panel.detail_title.text() == mem.label
        assert "显著度" in panel.detail_body.text()
    finally:
        panel.deleteLater()


def test_selecting_none_resets_detail(qapp, db):
    panel = gp.GraphPanel(db_path=db)
    try:
        panel._on_node_selected(None)
        assert panel.detail_title.text() == "点一个节点"
        assert panel.detail_body.text() == ""
    finally:
        panel.deleteLater()


def test_missing_db_renders_empty_without_crash(qapp, tmp_path):
    panel = gp.GraphPanel(db_path=tmp_path / "nope.db")
    try:
        assert panel.canvas.graph().nodes == []
        assert "记忆 0" in panel.stats_label.text()
        img = panel.canvas.grab().toImage()
        assert not img.isNull()
        assert img.width() > 100
    finally:
        panel.deleteLater()


def test_canvas_grab_is_dark_and_has_bright_pixels(qapp, db):
    """星图必须真的画出来了：底色暗、有亮像素（核心球/点）。"""
    panel = gp.GraphPanel(db_path=db)
    try:
        panel.resize(640, 480)
        img = panel.canvas.grab().toImage()
        w, h = img.width(), img.height()
        samples = [img.pixelColor(x, y)
                   for x in range(0, w, max(1, w // 24))
                   for y in range(0, h, max(1, h // 24))]
        avg = sum(c.lightness() for c in samples) / len(samples)
        assert avg < 80, f"底色不够暗: {avg:.1f}"
        assert max(c.lightness() for c in samples) > 150, "一颗亮的球都没画出来"
    finally:
        panel.deleteLater()


def test_default_db_path_prefers_project_data(monkeypatch, tmp_path):
    fake_root = tmp_path / "app"
    (fake_root / "data").mkdir(parents=True)
    (fake_root / "data" / "chats.db").write_bytes(b"")
    monkeypatch.setattr(gp, "project_root", lambda: fake_root)
    assert gp._default_db_path() == fake_root / "data" / "chats.db"

    monkeypatch.setattr(gp, "data_root", lambda: tmp_path / "fallback")
    (fake_root / "data" / "chats.db").unlink()
    assert gp._default_db_path() == tmp_path / "fallback" / "chats.db"
