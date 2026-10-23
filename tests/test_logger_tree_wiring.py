# -*- coding: utf-8 -*-
"""logger 树断链门禁（2026-10-24 修）

背景：本仓有两套模块名 ——
· 走 `get_logger(__name__)` 的变成 `puresis.<短名>`，handler 挂在这棵树上，正常；
· 直接 `logging.getLogger(__name__)` 的拿到真名 `src.services.qq_bridge`，
  **不在 puresis 树下**，且 root 上没有 handler → 一条 INFO 都进不了文件。
实测因此静默的模块一度有 15 个：qq_bridge / qq_sender / qq_responder /
qq_profile_sync / outbox / write_gate / source_trust / sticker_sync /
avatar_gate / image_source / owner_facts / persona_self / text_cleaner /
background_wiring / styles —— 恰好覆盖 QQ 桥 → 发件 → outbox → 写入闸门
这一整条最需要排障的链路。

修法：在 `_setup_root_logger()` 里把同一个 handler 也给 `src` 这棵树挂上。
本门禁锁的是**行为**（日志真的落了盘），不是「handler 对象存在」。
"""

import logging
import time

import pytest


def _flush_all():
    for name in ("puresis", "src"):
        for h in logging.getLogger(name).handlers:
            try:
                h.flush()
            except Exception:
                pass


def _app_log_text():
    """读 app 日志文件的内容。

    注意：`puresis` 和 `src` 两棵树上挂的是**同一个** FileHandler（同一个文件），
    所以必须按路径去重再读 —— 否则同一条日志会被数成两份（2026-10-24 踩过：
    G4 因此假红，查了半天以为是 handler 配重）。
    """
    from logging import FileHandler
    seen, texts = set(), []
    for lname in ("puresis", "src"):
        for h in logging.getLogger(lname).handlers:
            if isinstance(h, FileHandler) and h.baseFilename not in seen:
                seen.add(h.baseFilename)
                try:
                    with open(h.baseFilename, encoding="utf-8", errors="replace") as f:
                        texts.append(f.read())
                except OSError:
                    pass
    return "\n".join(texts)


@pytest.fixture(scope="module", autouse=True)
def _boot_logger():
    from src.utils.logger import get_logger
    get_logger(__name__)     # 幂等，确保 _setup_root_logger 跑过


# ── G1: src.* 的 INFO 必须真的落进文件 ─────────────────────────────
def test_g1_src_tree_info_reaches_file():
    """用真实模块名（不是 puresis.* 别名）打一条 INFO，必须能在文件里找到。

    这条是把 `for _h in root.handlers: src_root.addHandler(_h)` 删掉后
    唯一会红的断言 —— handler 没挂上时记录连 handler 都到不了。
    """
    marker = f"LOGGER-GATE-{time.time_ns()}"
    logging.getLogger("src.services.qq_bridge").info(marker)
    _flush_all()

    assert marker in _app_log_text(), (
        "src.* 的 INFO 没进日志文件 —— logger 树断链又回来了"
        "（文件 handler 只挂在 puresis 上，src.* 不在那棵树下）"
    )


# ── G2: src 这棵树的 level 必须是 DEBUG ────────────────────────────
def test_g2_src_root_level_allows_info():
    """祖先 logger 的 level 会先把子 logger 的 INFO 滤掉，改 handler level 没用。"""
    lvl = logging.getLogger("src").level
    assert lvl <= logging.INFO, (
        f"logging.getLogger('src').level = {logging.getLevelName(lvl)}，"
        f"INFO 会在祖先这层被滤掉"
    )


# ── G3: src 树必须持有与 puresis 同一个文件 handler ────────────────
def test_g3_src_shares_puresis_file_handler():
    from logging import FileHandler

    def _files(lname):
        return {h.baseFilename for h in logging.getLogger(lname).handlers
                if isinstance(h, FileHandler)}

    assert _files("src") & _files("puresis"), (
        "src 树上没有 puresis 的那个文件 handler（或指向了别的文件）"
    )


# ── G4: 不能重复落盘（src 树冒泡 + 自己挂 handler 可能写两遍）────────
def test_g4_record_written_exactly_once():
    """同一条记录在文件里只能出现一次。

    2026-10-24 踩过：修断链时顺手把 `src.propagate` 设成 False 来「防重复」，
    结果是 root 上挂的捕获（pytest caplog、将来的崩溃上报）全都看不见 src.*
    的日志 —— test_design_tokens 里那条 caplog 断言当场变红。
    正确做法是保留 propagate、只保证 handler 不重复：app 的 handler 只挂在
    `puresis` 和 `src` 两棵树上，root 上是空的，所以冒泡不会再写第二遍。
    """
    marker = f"LOGGER-ONCE-{time.time_ns()}"
    logging.getLogger("src.services.qq_bridge").info(marker)
    _flush_all()

    n = _app_log_text().count(marker)
    assert n == 1, f"同一条日志落了 {n} 份（应为 1）—— handler 或 propagate 配重了"


# ── G5: root 上不该有 app 自己的文件 handler（否则冒泡会重复）───────
def test_g5_no_app_file_handler_on_root():
    """app 的日志文件不该也挂到 root 上。

    只查 app 用的那个文件（`puresis.log`）：pytest 自己会往 root 挂一个
    `\\.\nul` 之类的捕获 handler，那是测试框架的东西，不是本仓配重。

    2026-10-24 踩过：修断链时顺手把 `src.propagate` 设成 False 来「防重复」，
    结果是 root 上挂的捕获（pytest caplog、将来的崩溃上报）全都看不见
    `src.*` 的日志 —— test_design_tokens 那条 caplog 断言当场变红。
    正确做法是保留 propagate、只保证 handler 不重复：app 的 handler 只挂在
    `puresis` 和 `src` 两棵树上，root 上是空的。
    """
    from logging import FileHandler

    root_app_files = [h.baseFilename for h in logging.getLogger().handlers
                      if isinstance(h, FileHandler)
                      and "puresis.log" in str(h.baseFilename).lower()]
    assert not root_app_files, (
        f"root 上挂了 app 的日志文件 handler: {root_app_files}\n"
        f"  src/puresis 两棵树自己带 handler 且会冒泡到 root, 两边都写就重复了"
    )


# ── G5: 那 15 个曾静默的模块，现在都得被覆盖 ──────────────────────
@pytest.mark.parametrize("mod", [
    "src.services.qq_bridge", "src.services.qq_sender",
    "src.services.qq_responder", "src.services.qq_profile_sync",
    "src.services.outbox", "src.services.write_gate",
    "src.services.source_trust", "src.services.sticker_sync",
    "src.services.avatar_gate", "src.services.image_source",
    "src.services.owner_facts", "src.services.persona_self",
    "src.utils.text_cleaner", "src.gui.background_wiring",
    "src.gui.styles",
])
def test_g6_previously_silent_modules_are_covered(mod):
    """逐个点名：这些模块的 INFO 必须过得了 level 关（能到达 handler）。"""
    lg = logging.getLogger(mod)
    # 找到第一个拦得住 INFO 的祖先
    cur = lg
    while cur is not None:
        if cur.isEnabledFor(logging.INFO):
            return
        cur = cur.parent
    pytest.fail(f"{mod} 的 INFO 被 {cur or 'root'} 挡住了")
