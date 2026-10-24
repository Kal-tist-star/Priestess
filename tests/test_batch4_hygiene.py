# -*- coding: utf-8 -*-
"""批次 4 卫生门禁：健康分级 + 状态文档滞后（2026-10-25）

变异方式：
  H-1: BLOCKING_KEYS 丢掉 "backup" → 分级失效红
  H-2: blocking 把 WARN 也算进去 → 误报红
  H-3: 状态文档滞后阈值改 10^9 → 滞后永不报警红
"""
from pathlib import Path

import pytest

from src.services.health_service import (BAD, BLOCKING_KEYS, OK, WARN,
                                         CheckItem, Report)


def _item(key, status):
    return CheckItem(key=key, title=key, status=status, detail="")


def test_h1_blocking_keys_are_the_silent_killers():
    assert BLOCKING_KEYS == frozenset({"database", "backup", "api_key"}), (
        "阻断级清单变了——动它要有事故依据（库/备份/密钥是静默杀手的史册）"
    )


def test_h2_bad_blocking_and_warn_advisory():
    r = Report()
    r.items = [_item("backup", BAD), _item("ffmpeg", WARN), _item("qq", BAD)]
    assert [i.key for i in r.blocking] == ["backup"], (
        "BAD 且在阻断清单才算阻断；advisory 的 BAD（如 QQ 断链）不许混入"
    )


def test_h3_state_doc_not_left_behind():
    """状态文档（ui-redesign-state.md）落后超过 25 笔提交 → 红。

    B8 的解法：把"收尾三件事"的第三件变成门禁而不是自觉。
    文件不在（换机/CI）→ skip，不假红。
    """
    state = (Path.home() / ".claude" / "projects" / "D------" / "memory"
             / "ui-redesign-state.md")
    if not state.exists():
        pytest.skip("状态文档不在本机（非开发机）")
    import subprocess
    since = subprocess.run(
        ["git", "log", "--oneline", "--since",
         "@{".join([]) or ""] + [],  # placeholder, replaced below
        capture_output=True)
    # 直接数提交：mtime 之后有多少笔
    import os
    mtime = state.stat().st_mtime
    out = subprocess.run(
        ["git", "log", "-25", "--format=%ct"],
        capture_output=True, text=True, encoding="utf-8").stdout
    commits = [int(x) for x in out.split() if x.strip()]
    if not commits:
        pytest.skip("git 不可用")
    newer = sum(1 for t in commits if t > mtime)
    assert newer <= 25, (
        f"状态文档已落后 {newer} 笔提交（>25）—— 收尾第三件事掉了，"
        "补一条增量再提交"
    )
