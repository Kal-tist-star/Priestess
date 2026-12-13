# -*- coding: utf-8 -*-
"""首响/切会话/滚动埋点门禁（第 1C 批）

`src/utils/perf_log.py` 是三条数字的唯一落盘口：默认关闭（`PURESIS_PERF != "1"`），
只往 `logs/{turn,perf_gui}.jsonl` 追加行，任何异常都吞掉 —— 埋点不许弄坏一轮回复。
这里钉三件事：写一行就追加一行、关掉开关时一个字节都不写、一轮的字段齐全。
全部 tmp_path，不建窗口。

变异方式（应让对应条变红）:
  · 删掉 `write_row` 里的 `if not ENABLED: return False` →
    `test_disabled_writes_nothing` 红
  · 删掉 `_write_turn_row` 里的 `t.setdefault("t_first_token", ...)` →
    `test_turn_row_has_all_fields` 红
  · 删掉 `_PaintCounter.eventFilter` 里的 2s 兜底结算 →
    `test_paint_counter_flushes_on_idle_and_after_cap` 红
"""

import json

from src.utils import perf_log


def _rows(path):
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines()]


def test_write_row_appends_one_line(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_log, "ENABLED", True)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    assert perf_log.write_row("turn.jsonl", {"kind": "turn", "x": 1}) is True
    assert perf_log.write_row("turn.jsonl", {"kind": "switch", "x": 2}) is True
    rows = _rows(tmp_path / "turn.jsonl")
    assert len(rows) == 2
    assert rows[0]["ts"] and rows[0]["kind"] == "turn" and rows[0]["x"] == 1
    assert rows[1]["kind"] == "switch" and rows[1]["x"] == 2


def test_disabled_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(perf_log, "ENABLED", False)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    assert perf_log.write_row("turn.jsonl", {"kind": "turn"}) is False
    assert not (tmp_path / "turn.jsonl").exists()


class _Session:
    persona_id = "大肥鱼"
    id = "sess-1"


class _ChatManager:
    current_session = _Session()


class _Stub:
    """MessageFlowMixin._write_turn_row 的最小宿主，不建窗口。"""

    chat_manager = _ChatManager()


def test_turn_row_has_all_fields(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from src.gui.message_flow import MessageFlowMixin

    monkeypatch.setattr(perf_log, "ENABLED", True)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    stub = _Stub()
    stub._turn_t = {"turn_id": "abc123", "t_submit": 1.0}
    response = SimpleNamespace(content="在的。", metadata={})
    MessageFlowMixin._write_turn_row(stub, response)

    rows = _rows(tmp_path / "turn.jsonl")
    assert len(rows) == 1
    row = rows[0]
    for key in ("turn_id", "t_submit", "t_first_token", "t_first_bubble",
                "t_done", "persona", "session_id", "length", "silence", "error"):
        assert key in row, key
    assert row["kind"] == "turn"
    assert row["turn_id"] == "abc123"
    assert row["persona"] == "大肥鱼"
    assert row["session_id"] == "sess-1"
    assert row["length"] == len("在的。")
    assert row["t_first_token"] >= row["t_submit"]
    assert stub._turn_t is None


def test_paint_counter_flushes_on_idle_and_after_cap(tmp_path, monkeypatch):
    """滚动计数：空闲一结算，持续重绘最多 2s 也必须落盘（否则热 UI 下永不写）。"""
    import time as _t

    from PyQt6.QtCore import QEvent, QObject, pyqtSignal

    from src.gui.chat_view import _PaintCounter

    monkeypatch.setattr(perf_log, "ENABLED", True)
    monkeypatch.setenv("PURESIS_LOG_DIR", str(tmp_path))
    vp = QObject()
    pc = _PaintCounter(vp, lambda: "大肥鱼")
    paint = QEvent(QEvent.Type.Paint)

    class Bar(QObject):
        actionTriggered = pyqtSignal(int)

        def value(self):
            return 0

        def sliderPosition(self):
            return 1

    bar = Bar()
    bar.actionTriggered.connect(pc.scroll_action)

    def scroll_frame():
        bar.actionTriggered.emit(1)
        pc.eventFilter(vp, paint)

    for _ in range(3):
        scroll_frame()
        pc.eventFilter(vp, paint)  # 同一动作之后的装饰重绘不能多算
    pc._flush()  # 计时器到点的替身（不真等 300ms）
    rows = _rows(tmp_path / "perf_gui.jsonl")
    assert len(rows) == 1
    assert rows[0]["kind"] == "scroll" and rows[0]["persona"] == "大肥鱼"
    assert rows[0]["paints"] == 3

    for _ in range(2):
        scroll_frame()
    pc._first = _t.perf_counter() - 3.0
    scroll_frame()
    rows = _rows(tmp_path / "perf_gui.jsonl")
    assert len(rows) == 2 and rows[1]["paints"] == 3
