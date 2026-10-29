# -*- coding: utf-8 -*-
"""落点回落可观测性门禁（2026-10-29）

事故背景：低权限会话里 `data/` `logs/` 会落到 `%TEMP%\\Puresis` —— 程序能跑，
重启就丢。之前只有一行 WARNING 打到 stderr，无人值守的夜间编排看不见它，
第二天只会看到「记忆没了」。

这里钉住三件事：
  ① 每次回落都被记进 `runtime_fallbacks()`（面板/横幅有地方读）；
  ② 落到临时目录那一档升到 ERROR，且文案必须点明「不保留到下次启动」；
  ③ 主目录可写时不产生任何回落记录（别把正常路径也标成降级）。
"""
import logging
import tempfile
from pathlib import Path

import pytest

from src.utils import path_utils


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """每个用例一套独立的应用根与用户目录，清掉跨用例污染的去重集合。"""
    monkeypatch.setattr(path_utils, "_warned_roots", set())
    monkeypatch.setattr(path_utils, "_fallbacks", {})
    root = tmp_path / "approot"
    root.mkdir()
    monkeypatch.setattr(path_utils, "project_root", lambda: root)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    # 沙箱变量默认不凌驾于本文件的用例之上（下面有专门的用例自己设它）
    monkeypatch.delenv("PURESIS_DATA_ROOT", raising=False)
    return root


def test_no_fallback_when_primary_writable(_isolate, monkeypatch):
    monkeypatch.setattr(path_utils, "_is_writable", lambda d: True)
    got = path_utils._writable_root("logs")
    assert got == _isolate / "logs", got
    assert path_utils.runtime_fallbacks() == {}, (
        "主目录可写却记了回落 —— 正常部署会被误标成降级")


def test_fallback_to_user_dir_is_recorded(tmp_path, monkeypatch):
    """主根不可写 → 落到 %LOCALAPPDATA%/Puresis，且必须被记录。"""
    seq = []

    def fake_writable(d):
        seq.append(d)
        return len(seq) > 1          # 第一次(应用根)False，之后 True

    monkeypatch.setattr(path_utils, "_is_writable", fake_writable)
    got = path_utils._writable_root("data")

    assert got == tmp_path / "localappdata" / "Puresis" / "data", got
    assert path_utils.runtime_fallbacks().get("data") == got, (
        "回落路径没进 runtime_fallbacks —— 面板/横幅读不到")


def test_fallback_to_temp_is_recorded_as_error(caplog, monkeypatch):
    """用户目录也不可写 → 临时目录，必须 ERROR 且文案点明会丢。"""
    seq = []

    def fake_writable(d):
        seq.append(d)
        return len(seq) > 3          # 应用根 / LOCALAPPDATA / APPDATA 全不可写

    monkeypatch.setattr(path_utils, "_is_writable", fake_writable)
    with caplog.at_level(logging.ERROR, logger="puresis.path"):
        got = path_utils._writable_root("data")

    expect = Path(tempfile.gettempdir()) / "Puresis" / "data"
    assert got == expect, got
    assert path_utils.runtime_fallbacks().get("data") == got
    assert any(r.levelno == logging.ERROR for r in caplog.records), (
        "落到临时目录只是 WARNING —— 无人值守时看不见，重启丢数据变成静默事故")
    assert "不会保留到下次启动" in caplog.text, caplog.text


def test_owner_hint_mentions_data_root_env(tmp_path, monkeypatch):
    """ERROR 文案必须给出可执行的出路（PURESIS_DATA_ROOT），而不是只说坏了。"""
    seq = []
    monkeypatch.setattr(path_utils, "_is_writable",
                        lambda d: seq.append(d) or len(seq) > 3)
    import logging as _logging
    logger = _logging.getLogger("puresis.path")
    recs = []
    handler = _logging.Handler()
    handler.emit = lambda r: recs.append(r.getMessage())
    logger.addHandler(handler)
    try:
        path_utils._writable_root("data")
    finally:
        logger.removeHandler(handler)
    assert any("PURESIS_DATA_ROOT" in m for m in recs), recs


# ── 模拟沙箱的唯一生产改动（2026-10-29 自动化闭环计划书 §7 批次 1）────────


def test_data_root_override_wins_even_when_primary_writable(
        _isolate, tmp_path, monkeypatch):
    """设了 PURESIS_DATA_ROOT 就必须整体搬过去 —— 沙箱靠这一条才敢跑真链路。

    变异：删掉 `_writable_root` 顶部那段短路 ⇒ 本条红，而其余用例全绿
    （它们都不设该变量），于是「沙箱静默写进真实 data/」没人拦。
    """
    sandbox = tmp_path / "sandbox"
    monkeypatch.setenv("PURESIS_DATA_ROOT", str(sandbox))
    monkeypatch.setattr(path_utils, "_is_writable", lambda d: True)

    for kind in ("data", "logs", "cache"):
        got = path_utils._writable_root(kind)
        assert got == sandbox / kind, f"{kind} 没进沙箱: {got}"
    assert path_utils.runtime_fallbacks() == {}, (
        "显式沙箱是正常路径，不该被记成回落降级")


def test_data_root_unset_keeps_legacy_order(_isolate, monkeypatch):
    """未设该变量时行为必须逐字节不变（老部署/打包态不受影响）。"""
    monkeypatch.setattr(path_utils, "_is_writable", lambda d: True)
    assert path_utils._writable_root("data") == _isolate / "data"


def test_data_root_empty_string_means_unset(_isolate, monkeypatch):
    """`PURESIS_DATA_ROOT=` (空) 等于没设 —— 别把程序根搞成 cwd 或空路径。"""
    monkeypatch.setenv("PURESIS_DATA_ROOT", "   ")
    monkeypatch.setattr(path_utils, "_is_writable", lambda d: True)
    assert path_utils._writable_root("data") == _isolate / "data"


def test_data_root_override_unwritable_warns_and_falls_back(
        _isolate, tmp_path, monkeypatch, caplog):
    """指到不可写处不能把程序打死：一行 WARNING + 回落既有顺序。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("我是文件不是目录", encoding="utf-8")
    monkeypatch.setenv("PURESIS_DATA_ROOT", str(blocker))

    with caplog.at_level(logging.WARNING, logger="puresis.path"):
        got = path_utils._writable_root("data")

    assert got == _isolate / "data", got
    assert "PURESIS_DATA_ROOT" in caplog.text, caplog.text
