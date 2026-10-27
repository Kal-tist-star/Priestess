# -*- coding: utf-8 -*-
"""发说说跨进程队列门禁（2026-10-27）

GUI 在 core 模式下没有 bridge，`post_qzone` 只能把请求写进 SQLite；
core 的 30 秒拍钟 claim → 发送 → mark_sent。这里钉状态机与去重：

  Q-R1  提交后能被 claim 一次；第二次 claim 同一时刻没有第二条
  Q-R2  同人设同正文重复提交复用同一条（防连点两下）
  Q-R3  mark_sent / mark_failed 落到状态；失败带错误
  Q-R4  count_pending 只数 pending/sending
"""

from datetime import datetime

import pytest

from src.services.qzone_requests import QzoneRequests
from src.services.storage_service import StorageService


@pytest.fixture()
def reqs(tmp_path):
    return QzoneRequests(StorageService(db_path=str(tmp_path / "chats.db")))


def test_qr1_claim_once(reqs):
    rid = reqs.submit("银狼", "今天赢了")
    got = reqs.claim_next()
    assert got and got["id"] == rid and got["text"] == "今天赢了"
    assert reqs.claim_next() is None, "同一条被 claim 了两次"


def test_qr2_duplicate_submit_reuses_pending(reqs):
    a = reqs.submit("银狼", "同一句")
    b = reqs.submit("银狼", "同一句")
    assert a == b
    assert reqs.count_pending() == 1


def test_qr3_mark_sent_and_failed(reqs):
    a = reqs.submit("银狼", "发出去")
    assert reqs.claim_next()["id"] == a
    reqs.mark_sent(a, "tid-1")
    assert reqs.count_pending() == 0

    b = reqs.submit("银狼", "发失败")
    assert reqs.claim_next()["id"] == b
    reqs.mark_failed(b, "QQ 断了")
    assert reqs.count_pending() == 0


def test_qr4_count_pending_excludes_finished(reqs):
    a = reqs.submit("银狼", "a")
    b = reqs.submit("银狼", "b")
    assert reqs.count_pending() == 2
    reqs.claim_next()
    assert reqs.count_pending("银狼") == 2, "sending 也算在途"
    reqs.mark_sent(a, "t")
    assert reqs.count_pending() == 1
    assert reqs.count_pending("别人") == 0
