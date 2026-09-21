# -*- coding: utf-8 -*-
"""报障回路门禁: crash_digest 的解析/聚合/启动序/简报鲜度

判据四组(每组带牙口):
  G1 会话边界 —— digest 只认**最后一个** [session start] 之后的窗口;
     旧账泄漏 ⇒ 红; 无标记 ⇒ None(升级首启静默, 登记边界); 空窗口 ⇒ 0。
  G2 聚合排名 —— 键 = 类型@仓内最深帧, 按条数降序; Toast 文案逐字钉住。
  G3 启动序 —— startup_crash_brief **先读后写**(反了就永远读到 0, 本门禁专钉)
     + digest 单文件覆盖写(干净启动不覆盖, 保鲜度戳)。
  G4 简报鲜度 —— 只认**今天写的** digest; mtime 拨回昨天 ⇒ None。
"""
import datetime
import os

from src.utils.crash_digest import (
    CRASH_MARK, digest_last_session, read_digest_brief_line,
    render_toast_text, startup_crash_brief,
)


def _entry(ts, exc="TypeError: boom",
           frame='File "D:/app/src/gui/widget.py", line 214, in paint'):
    return (f"[{ts}] 未捕获的异常:\n"
            "Traceback (most recent call last):\n"
            f"  {frame}\n"
            "    w.draw()\n"
            f"{exc}\n\n")


def _make(app_dir, sessions):
    """sessions = [ [entry, ...], ... ] → marker 与条目交替落盘"""
    with open(os.path.join(str(app_dir), "crash.log"), "a", encoding="utf-8") as f:
        for entries in sessions:
            f.write(f"[2026-09-21 09:00:00.000] {CRASH_MARK}\n")
            for e in entries:
                f.write(e)


def test_g1_digest_reads_only_last_session(tmp_path):
    _make(tmp_path, [[_entry("2026-09-20 08:00:00.000")],
                     [_entry("2026-09-21 08:00:00.000", exc="ValueError: late"),
                      _entry("2026-09-21 08:05:00.000")]])
    d = digest_last_session(tmp_path)
    assert d["count"] == 2, f"旧账泄漏(count 应为 2): {d}"
    assert d["groups"] == [("TypeError @ widget.py:214", 1),
                           ("ValueError @ widget.py:214", 1)], d


def test_g1b_no_marker_is_none(tmp_path):
    with open(os.path.join(str(tmp_path), "crash.log"), "w", encoding="utf-8") as f:
        f.write(_entry("2026-09-20 08:00:00.000"))
    assert digest_last_session(tmp_path) is None


def test_g1c_clean_window_is_zero(tmp_path):
    _make(tmp_path, [[]])
    assert digest_last_session(tmp_path) == {"count": 0, "groups": []}


def test_g2_groups_ranked_by_count(tmp_path):
    _make(tmp_path, [[
        _entry("2026-09-21 08:00:00.000"),
        _entry("2026-09-21 08:01:00.000", exc="KeyError: k",
               frame='File "D:/app/src/gui/other.py", line 30, in refresh'),
        _entry("2026-09-21 08:02:00.000"),
    ]])
    d = digest_last_session(tmp_path)
    assert d["groups"][0] == ("TypeError @ widget.py:214", 2), d
    assert d["groups"][1][1] == 1


def test_g2b_toast_text_pins(tmp_path):
    _make(tmp_path, [[_entry("2026-09-21 08:00:00.000")]])
    text = render_toast_text(digest_last_session(tmp_path))
    assert text == "上次会话 1 条内部异常, Top: TypeError @ widget.py:214 ×1"
    assert render_toast_text(None) is None
    assert render_toast_text({"count": 0, "groups": []}) is None


def test_g3_startup_brief_reads_then_marks(tmp_path):
    _make(tmp_path, [[_entry("2026-09-21 08:00:00.000")]])
    d = startup_crash_brief(tmp_path)
    assert d is not None and d["count"] == 1, "先读后写被颠倒 ⇒ 永远 0(本门禁专钉)"
    with open(os.path.join(str(tmp_path), "crash.log"), encoding="utf-8") as f:
        text = f.read()
    assert text.count(CRASH_MARK) == 2, "启动未写新边界"
    d2 = startup_crash_brief(tmp_path)
    assert d2 == {"count": 0, "groups": []}, "第二次启动应读到干净窗口"


def test_g3b_clean_startup_keeps_digest_mtime(tmp_path):
    _make(tmp_path, [[_entry("2026-09-21 08:00:00.000")]])
    startup_crash_brief(tmp_path)
    p = os.path.join(str(tmp_path), "logs", "crash_digest.md")
    assert os.path.exists(p)
    before = open(p, encoding="utf-8").read()
    startup_crash_brief(tmp_path)      # 干净启动: count=0 ⇒ 不写档(鲜度戳不动)
    assert open(p, encoding="utf-8").read() == before


def test_g4_brief_line_only_fresh(tmp_path):
    _make(tmp_path, [[_entry("2026-09-21 08:00:00.000")]])
    startup_crash_brief(tmp_path)
    line = read_digest_brief_line(tmp_path)
    assert line is not None and "TypeError @ widget.py:214" in line
    p = os.path.join(str(tmp_path), "logs", "crash_digest.md")
    old = datetime.datetime.now() - datetime.timedelta(days=2)
    os.utime(p, (old.timestamp(), old.timestamp()))
    assert read_digest_brief_line(tmp_path) is None
