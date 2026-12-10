# -*- coding: utf-8 -*-
"""健康自检 + outbox 重试/可见化门禁（交付 2026-10-24）。

守的东西分两层：

**服务层**（`HealthCheckService` / `Outbox.requeue|summary|oldest_unsent`）
—— 判据全在返回值里，直接断言。

**"静默失效"这条主症**：这个仓里最贵的 bug 不崩溃、不报警，只是某条线
悄悄断了（备份五个月没跑、日志整链不落盘、发失败的话从界面上消失）。
所以每条检查都配了**变异**：把实现改坏，这里必须红，而不是继续绿着骗人。
变异方式写在各自的 docstring 里。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest

from src.services.health_service import (
    BAD, OK, WARN, CheckItem, HealthCheckService, Report)
from src.services.outbox import (
    MAX_RETRY, STATUS_APPROVED, STATUS_FAILED, STATUS_PENDING, STATUS_STALE,
    Outbox)
from src.services.storage_service import StorageService


@pytest.fixture()
def storage(tmp_path):
    return StorageService(db_path=str(tmp_path / "chats.db"))


@pytest.fixture(scope="module")
def qapp():
    """Qt 那个 app 由 conftest 的 session 级 fixture 握着，这里只借不造。"""
    from PyQt6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def box(storage):
    return Outbox(storage)


# ══ outbox：重试与可见化 ═════════════════════════════════════════


def test_requeue_only_accepts_failed_and_stale(box):
    """只有 `failed`/`stale` 能重排。

    ⚠️ 关键：**不能**接受 `pending`/`approved`/`sent`。
    对 `sent` 重排 = 同一句话发两遍；对 `pending` 重排 = 悄悄跳过主人审批；
    对 `approved` 重排 = 把正在发的行抢回来。三者都比"发不出去"更严重。
    变异：把 WHERE 的 `status IN (?, ?)` 删掉 ⇒ 本条红。
    """
    # 每个状态各造一行，各自独立走完 —— `claim_next()` 取的是**最老的
    # approved**，混着造行会让它认领到别人，测试就变成"碰巧过"。
    pending_id = box.submit("qq:1", "text", {"text": "待审的"})
    assert box.requeue(pending_id, "owner") is False

    approved_id = box.submit("qq:1", "text", {"text": "已批准的"})
    box.approve(approved_id, "owner")
    assert box.requeue(approved_id, "owner") is False

    # 先把自己发完，再独立造一行已经 sent 的
    box.claim_next()
    box.mark_sent(approved_id)
    assert box.requeue(approved_id, "owner") is False, "对 sent 重排会重发同一句话"

    failed_id = box.submit("qq:1", "text", {"text": "要失败的"})
    box.approve(failed_id, "owner")
    box.claim_next()
    box.mark_failed(failed_id, "网络断了", retry=False)
    assert box.get(failed_id)["status"] == STATUS_FAILED
    assert box.requeue(failed_id, "owner") is True
    assert box.get(failed_id)["status"] == STATUS_APPROVED


def test_requeue_resets_retry_count(box):
    """重排 = **新的一次尝试**，不是第 N 次。

    不清零的话，主人点了"重试"，第一次失败就直接又掉回 `failed`（额度
    早就用完了）—— 按钮看起来有效，实际什么都没做。这是本仓最典型的
    "绿着绿着就坏"，所以单独钉一条。
    变异：删掉 `retry_count = 0` ⇒ 本条红。
    """
    oid = box.submit("qq:1", "text", {"text": "试试"})
    box.approve(oid, "owner")
    # MAX_RETRY 是 2，所以第 1 次失败会自动回 approved，第 2 次才躺平。
    # 每次 mark_failed 前都必须重新 claim（状态机只认 sending）。
    for _ in range(MAX_RETRY):
        box.claim_next()
        box.mark_failed(oid, "网络断了")
    row = box.get(oid)
    assert row["status"] == STATUS_FAILED
    assert int(row["retry_count"]) >= MAX_RETRY

    assert box.requeue(oid, "owner") is True
    row = [r for r in box.list(STATUS_APPROVED) if r["id"] == oid][0]
    assert int(row["retry_count"]) == 0, "重排没清零重试次数，下一次失败会立刻躺回 failed"


def test_requeue_requires_operator(box):
    """重试也要有人认账（同 approve，不做匿名放行）。"""
    oid = box.submit("qq:1", "text", {"text": "x"})
    box.approve(oid, "owner")
    box.claim_next()
    box.mark_failed(oid, "失败", retry=False)
    with pytest.raises(ValueError):
        box.requeue(oid, "")
    with pytest.raises(ValueError):
        box.requeue(oid, "   ")


def test_summary_counts_every_status_in_one_query(box):
    """`summary()` 一次查全 —— 面板角标和健康页都靠它。

    挨个 `count()` 是 7 次往返，两次之间状态还可能变，汇总数字自己就对不上。
    变异：改成循环调 `count()` ⇒ 计数仍对，但"一次查"这条退化（性能门禁
    不测这个，测的是**分类齐全**：新加状态没进 summary 就漏了）。
    """
    a = box.submit("qq:1", "text", {"text": "a"})     # → 之后 sent
    b = box.submit("qq:1", "text", {"text": "b"})     # → 之后 failed
    box.submit("qq:1", "text", {"text": "c"})         # 留 pending
    d = box.submit("qq:1", "text", {"text": "d"})     # → approved
    for oid in (a, b, d):
        box.approve(oid, "owner")
    assert int(box.claim_next()["id"]) == a
    box.mark_sent(a)
    assert int(box.claim_next()["id"]) == b
    box.mark_failed(b, "失败", retry=False)

    tally = box.summary()
    assert tally[STATUS_PENDING] == 1, tally       # c
    assert tally[STATUS_APPROVED] == 1, tally      # d
    assert tally["sent"] == 1, tally               # a
    assert tally[STATUS_FAILED] == 1, tally        # b
    # 没出现过的状态也要有键，面板读 `tally.get(...)` 才不会 KeyError
    for status in (STATUS_STALE, "sent", "dropped", "sending"):
        assert status in tally, f"summary 漏了状态 {status}"


def test_list_many_orders_by_id_not_by_group(box):
    """跨状态取行必须**按时间/id 统一排序**。

    分四次 `list()` 再拼会得到 "所有 approved 在前、failed 在后"——而这一页
    的全部价值是"谁等最久"。变异：改成分别 list 再相加 ⇒ 本条红（顺序错）。
    """
    first = box.submit("qq:1", "text", {"text": "最早的"})
    second = box.submit("qq:1", "text", {"text": "第二"})
    third = box.submit("qq:1", "text", {"text": "第三"})
    box.approve(first, "owner")
    box.claim_next()
    box.mark_failed(first, "失败", retry=False)
    box.approve(third, "owner")
    box.claim_next()
    box.mark_failed(third, "失败", retry=False)
    # second 留在 pending，用来验证"取哪些状态由参数决定"
    assert second

    rows = box.list_many([STATUS_FAILED, STATUS_APPROVED], limit=10)
    ids = [int(r["id"]) for r in rows]
    assert ids == [first, third], f"多状态取行不对: {ids}"
    assert ids == sorted(ids), f"滞留视图顺序错乱: {ids}"


def test_oldest_unsent_reports_age_and_ignores_sent(box):
    """最老的那条要带"压了多久"，而且**已发的不算**。

    只有计数看不出严重程度：12 条刚生成 vs 12 条压了两天，差一个数量级。
    变异：把 `STATUS_SENT` 也塞进 list_many ⇒ 本条红（age 会被老消息占住）。
    """
    old = box.submit("qq:1", "text", {"text": "老的"})
    box.submit("qq:1", "text", {"text": "新的"})
    # 手工把第一条的时间戳往前拨 72 小时 —— 走真实路径要等三天
    with box._conn() as conn:
        conn.execute("UPDATE outbox SET ts = ? WHERE id = ?",
                     ((datetime.now() - timedelta(hours=72)).isoformat(), old))
        conn.commit()

    oldest = box.oldest_unsent()
    assert oldest is not None
    assert int(oldest["id"]) == old
    assert oldest["age_hours"] >= 71, f"age 算错了: {oldest['age_hours']}"

    box.approve(old, "owner")
    claimed = box.claim_next()
    box.mark_sent(claimed["id"])
    newer = box.oldest_unsent()
    assert newer is not None and int(newer["id"]) != old, "已发的行不该出现在滞留视图里"


def test_summary_with_no_rows_does_not_explode(box):
    """空库也要给出全零字典 —— 面板/健康页在首次启动时就是这个状态。"""
    tally = box.summary()
    assert set(tally) >= {STATUS_PENDING, STATUS_APPROVED, STATUS_FAILED}
    assert sum(tally.values()) == 0
    assert box.oldest_unsent() is None


# ══ 健康自检服务 ════════════════════════════════════════════════


def _report_of(service: HealthCheckService) -> Report:
    return service.run()


def _item(report: Report, key: str) -> CheckItem:
    for item in report.items:
        if item.key == key:
            return item
    raise AssertionError(f"报告里没有 {key}；实有: {[i.key for i in report.items]}")


def test_report_sorts_bad_first():
    """坏的必须在最上面 —— 这一页是给人看的，排序就是它的可读性。"""
    report = Report(items=[
        CheckItem("a", "甲", OK, ""),
        CheckItem("b", "乙", BAD, ""),
        CheckItem("c", "丙", WARN, ""),
    ])
    assert [i.key for i in report.sorted_items()] == ["b", "c", "a"]
    assert report.headline().startswith("❌ 1")


def test_service_never_raises_when_a_check_explodes(storage, box):
    """自检自己炸掉就等于没有自检。

    单项抛异常 ⇒ 记成"检查本身失败"那一条，其余项继续跑。
    变异：去掉 `run()` 里的 try/except ⇒ 本条红（整页打不开）。
    """
    service = HealthCheckService(storage=storage, outbox=box)
    service._checks = [
        lambda r: (_ for _ in ()).throw(RuntimeError("故意炸")),
        lambda r: r.items.append(CheckItem("ok", "活着", OK, "")),
    ]
    report = _report_of(service)
    assert len(report.items) == 2
    assert report.items[0].status == BAD
    assert "故意炸" in report.items[0].detail
    assert report.items[1].status == OK


def test_health_flags_missing_backup_as_bad(tmp_path, storage, box):
    """从未备份过 = 红。

    这条检查的存在理由：本仓的自动备份曾经**连挂五个月**而门禁全绿。
    变异：把 `if not latest.exists()` 那支改成 WARN ⇒ 本条红。
    """
    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    item = _item(_report_of(service), "backup")
    assert item.status == BAD
    assert item.fix == "backup_now", "红项没给一键处理，等于只喊不做"


def test_health_flags_stale_backup_by_age(tmp_path, storage, box):
    """备份 30 天前 = 红；8 天前 = 黄；今天 = 绿。

    三档都要钉：只判"文件在不在"的话，五个月不更新的文件一样是绿的 ——
    那正是当年漏掉它的原因。
    """
    import os
    import time

    backup_dir = tmp_path / "data" / "backups"
    backup_dir.mkdir(parents=True)
    latest = backup_dir / "chats.db"
    storage.auto_backup_all(backup_dir)

    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    assert _item(_report_of(service), "backup").status == OK

    def _age(days):
        when = time.time() - days * 86400
        os.utime(latest, (when, when))

    _age(8)
    assert _item(_report_of(service), "backup").status == WARN
    _age(30)
    assert _item(_report_of(service), "backup").status == BAD


def test_health_defers_backup_fix_to_one_click_not_automatic(tmp_path, storage, box):
    """红项可以给 `fix`，但 `run()` 自己**绝不写盘**。

    自检是只读的：点开健康页就把库备份一遍，等于把"看"变成"改"。
    变异：在 `_check_backup` 里顺手调 `auto_backup_all()` ⇒ 本条红。
    """
    backup_dir = tmp_path / "data" / "backups"
    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    _report_of(service)
    assert not backup_dir.exists(), "自检不该自己造备份"


def test_health_outbox_reports_failed_as_bad(storage, box):
    """有 `failed` 就是红：那些话**永远不会再动**，主人还以为发出去了。"""
    service = HealthCheckService(storage=storage, outbox=box)
    oid = box.submit("qq:1", "text", {"text": "发不出去的"})
    box.approve(oid, "owner")
    box.claim_next()
    box.mark_failed(oid, "网络断了", retry=False)

    item = _item(_report_of(service), "outbox")
    assert item.status == BAD
    assert "失败 1" in item.detail
    assert item.fix == "requeue", "红项必须给出可执行的出口"


def test_health_outbox_clean_when_only_sent(storage, box):
    """全发出去了 = 绿，且措辞里不该出现"积压"。"""
    service = HealthCheckService(storage=storage, outbox=box)
    oid = box.submit("qq:1", "text", {"text": "发出去的"})
    box.approve(oid, "owner")
    claimed = box.claim_next()
    box.mark_sent(claimed["id"])

    item = _item(_report_of(service), "outbox")
    assert item.status == OK
    assert item.fix is None, "全发出去了还给「处理」按钮，等于让人去动不该动的东西"


def test_health_detects_broken_logger_tree(tmp_path, storage, box, monkeypatch):
    """"src.* 没有文件 handler" 必须被看见。

    这就是 P0-4 修的那个坑：`logging.getLogger(__name__)` 在 `src.services.xxx`
    树上拿不到 handler，日志静默丢失。修好后要有人能**验证它没再断**。
    变异：把 logger.py 里给 `src` 挂 handler 的那段删掉 ⇒ 本条由绿转黄。
    """
    src_logger = logging.getLogger("src")
    monkeypatch.setattr(src_logger, "handlers", [], raising=False)
    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    item = _item(_report_of(service), "logging")
    assert item.status == WARN
    assert "handler" in item.detail


def test_health_api_check_does_not_make_network_call(storage, box, monkeypatch):
    """没有 key 判红，**但不许去打真请求**。

    健康页是"点开就看"的东西，一打开就烧一次计费请求是不对的。
    变异：在 `_check_api_key` 里加 `test_connection()` ⇒ 本条红（会真打网络）。
    """
    import socket

    def _boom(*a, **kw):
        raise AssertionError("健康自检不该发起任何网络连接")

    monkeypatch.setattr(socket, "create_connection", _boom)
    service = HealthCheckService(storage=storage, outbox=box,
                                 settings={"api": {"provider": "deepseek",
                                                   "deepseek_api_key": "sk-xxxx"}})
    item = _item(_report_of(service), "api")
    assert item.status == OK
    assert "key 已配置" in item.detail
    assert "sk-xxxx" not in item.detail, "健康页不该回显完整 key"


def test_health_api_missing_key_is_bad(storage, box, monkeypatch):
    """没 key = 不能说活，最硬的一条。"""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    service = HealthCheckService(storage=storage, outbox=box,
                                 settings={"api": {"provider": "deepseek"}})
    item = _item(_report_of(service), "api")
    assert item.status == BAD
    assert item.fix == "open_settings"


def test_health_reports_db_and_active_provider_as_blocking(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    storage = SimpleNamespace(check_integrity=lambda: {"ok": False})
    service = HealthCheckService(root=tmp_path, storage=storage, settings={
        "api": {"default_provider": "openai", "deepseek_api_key": "other-provider"},
    })
    assert {"db", "api"} <= {item.key for item in service.run().blocking}


def test_health_finds_the_model_at_the_runtime_path(tmp_path, monkeypatch):
    model = tmp_path / "models" / "bge-m3"
    model.mkdir(parents=True)
    (model / "model.safetensors").touch()
    monkeypatch.delenv("PURESIS_EMBED_MODEL", raising=False)
    monkeypatch.setenv("PURESIS_SEMANTIC", "1")
    service = HealthCheckService(root=tmp_path, settings={})
    assert _item(service.run(), "model").status == OK


def test_health_report_is_json_safe(storage, box, tmp_path):
    """`to_dict()` 要能直接进 JSON（将来写进日志/上报都靠它）。"""
    import json

    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    payload = _report_of(service).to_dict()
    json.dumps(payload, ensure_ascii=False)      # 抛异常即红
    assert "items" in payload and "elapsed_ms" in payload


def test_health_check_covers_the_lines_that_silently_broke(storage, box, tmp_path):
    """体检项必须覆盖历史上真静默失效过的那几条线。

    这不是"多测点更好"，是**回归钉**：备份(挂五个月)、日志(整链不落盘)、
    出站(发失败从界面消失) —— 三条都在这份清单里，少一条就意味着将来
    再断一次也没人看得见。
    变异：删掉 `_check_logging` 的注册 ⇒ 本条红。
    """
    service = HealthCheckService(storage=storage, outbox=box, root=tmp_path)
    keys = {i.key for i in _report_of(service).items}
    assert {"backup", "logging", "outbox", "db", "api"} <= keys


# ══ 端口探测不能空等 ═════════════════════════════════════════════════

def test_port_probe_does_not_stall_when_nothing_listens():
    """没人听的端口必须**立刻**判 false，不许把 timeout 耗满。

    由来（2026-10-24 实测）：本机 Win11 对 `127.0.0.1` 上没人听的端口，
    TCP 先走 SYN 重试再回 RST，`socket.create_connection` 要耗满 timeout
    才返回 —— 9881 与 6700 各 0.6s，**打开健康页白等 1.2s**。而自检的第一条
    约束就是"不阻塞"。

    变异：把 `_port_open` 改回 `socket.create_connection((host, port),
    timeout=0.6)` ⇒ 本条红（实测 0.6s+）。
    """
    import time

    from src.services.health_service import _port_open

    # 挑一个几乎不可能被占的端口
    started = time.perf_counter()
    assert _port_open("127.0.0.1", 59_999) is False
    elapsed = time.perf_counter() - started
    assert elapsed < 0.15, (
        f"探测无人监听的端口花了 {elapsed:.3f}s —— 健康页会卡在这里"
    )


def test_port_probe_sees_a_real_listener():
    """正向：真有人在听时必须报 true，否则"服务已起"永远显示不可达。"""
    import socket

    from src.services.health_service import _port_open

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert _port_open("127.0.0.1", port) is True
    finally:
        srv.close()


# ══ 面板这一侧：结果真的回到主线程了吗 ═══════════════════════════════
#
# 为什么单独补这一层（2026-10-24 实测，代价是一次"全绿但功能是死的"）：
# 上面那一批 service 用例全绿，可面板**永远停在"正在自检…"** —— 因为
# `_emit()` 的签名要 `(signal, payload, gen)`，调用点却传 `(signal, (gen,
# report))`，于是工作线程每次都抛 TypeError，而那个 TypeError 发生在
# **面板自己的线程体里**，service 侧一个断言都碰不到它。
# 教训很直白：测了数据生产者，没测"数据有没有被人接住"。
#
# 这两条刻意绕过 Qt 事件循环：直接调模块级 `_emit`，用假 signal 收；再跑
# 一遍真 `refresh()`（后台线程）并轮询 `_on_finished` 的结果占位。这样在
# offscreen / 无事件循环的宿主里也能红。


def test_health_panel_emit_delivers_generation_and_report():
    """`_emit` 必须把 `(gen, report)` 作为一个整体投出去。

    变异：调用点写回 `_emit(signal, (gen, report))`（少传 gen）⇒ 本条直接
    TypeError 红 —— 这正是那次真 bug 的形状。
    """
    from src.gui.health_panel import _emit

    got = []

    class _FakeSignal:
        def emit(self, payload):
            got.append(payload)

    report = Report()
    report.items = [CheckItem(key="db", title="数据库", status=OK)]
    _emit(_FakeSignal(), report, 7)

    assert got, "结果根本没投出去 —— 面板会永远停在“正在自检…”"
    gen, delivered = got[0]
    assert gen == 7 and delivered is report, f"投递的形状不对: {got[0]!r}"


def test_health_panel_emit_wraps_exception_as_bad_item():
    """线程里炸了也要有一条结果回去 —— 否则面板同样停在“正在自检…”。"""
    from src.gui.health_panel import _emit

    got = []
    _emit(type("S", (), {"emit": lambda self, p: got.append(p)})(),
          None, 3, ValueError("探测器坏了"))

    gen, report = got[0]
    assert gen == 3
    assert report.items[0].status == BAD
    assert "ValueError" in report.items[0].detail


def test_health_panel_refresh_thread_lands_in_on_finished(qapp):
    """端到端：`refresh()` 起的后台线程，结果必须走到 `_on_finished`。

    变异：`refresh()` 里的 `_emit(...)` 参数顺序/个数写错 ⇒ 本条红（并且
    面板会一直显示"正在自检…"，正是人眼看到的样子）。
    """
    import time

    from src.gui.health_panel import HealthPanel
    from src.services.health_service import _port_open

    panel = HealthPanel(service=HealthCheckService(
        storage=None, outbox=None, settings={"api": {}}))
    landed = []
    emitted = []
    orig = panel._on_finished

    def _spy(payload):
        landed.append(payload)
        orig(payload)

    # 队列路径：线程放进 _results，QTimer 在主线程取走。旧实现是工作线程直接
    # emit 信号 —— 面板关掉后那条路径会原生越界崩，2026-10-25 崩过一次。
    panel._on_finished = _spy
    panel._finished.connect(lambda p: emitted.append(p))

    panel.refresh()                  # 构造函数自己也刷过一次，这里再刷 ⇒ 世代 +1
    target = panel._gen
    deadline = time.time() + 15
    while not any(g == target for g, _ in landed) and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)

    assert landed, "自检跑完了却没回主线程 —— 面板会一直卡在“正在自检…”"
    current = [r for g, r in landed if g == target]
    assert current, f"最新一代({target})没回来，回来的只有 {[g for g, _ in landed]}"
    assert current[0].items, "投回来的是空报告"
    assert not emitted, (
        "工作线程又走回了 emit 信号的老路 —— 面板销毁时会原生越界(UAF)，"
        "而 Python 异常抓不到")
    assert not _port_open("127.0.0.1", 59_999)   # 顺带确认没留下坏状态
    panel.close()


def test_health_panel_drain_drops_stale_generation(qapp):
    """重入保护：旧一代的结果即便晚到，也不许覆盖新一次自检的渲染。"""
    from src.gui.health_panel import HealthPanel
    from src.services.health_service import CheckItem as CI

    panel = HealthPanel(service=HealthCheckService(
        storage=None, outbox=None, settings={"api": {}}))
    panel._gen = 9
    fresh = Report()
    fresh.items = [CI(key="fresh", title="新", status=OK)]
    stale = Report()
    stale.items = [CI(key="stale", title="旧", status=BAD)]
    panel._results.put((8, stale, None))     # 过期：世代比当前小
    panel._results.put((9, fresh, None))
    panel._drain_results()
    assert panel._report is fresh, "过期结果覆盖了当前渲染"
    assert panel._table.rowCount() == 1
    panel.close()


def test_health_panel_drain_turns_exception_into_bad_item(qapp):
    """线程里炸了要变成一条「自检本身坏了」，而不是让面板静默卡住。"""
    from src.gui.health_panel import HealthPanel

    panel = HealthPanel(service=HealthCheckService(
        storage=None, outbox=None, settings={"api": {}}))
    gen = panel._gen
    panel._results.put((gen, None, ValueError("探测器坏了")))
    panel._drain_results()
    assert panel._report.items[0].status == BAD
    assert "ValueError" in panel._report.items[0].detail
    panel.close()


# ── QQ 接收链路（2026-10-29 融合审计收尾）────────────────────────────
#
# 由来：`check_receive_health` 的告警此前只进日志 —— "连着但不健康"（WS 不断、
# 端口在听、但 NapCat 收不到 QQ 数据）这种形态，`_check_qq` 的端口探测看不见，
# 主人只有翻日志才见得到。桥现在把快照写进自己的 state 文件，本检查读它。
# 变异：把 `_check_qq_receive` 里 `if newest.get("degraded")` 改成恒 False ⇒
# degraded 条红；删掉 600s 停更分支 ⇒ stale 条红。

def _write_bridge_state(tmp_path, snap, persona="银狼"):
    import json
    mem = tmp_path / "memories"
    mem.mkdir(exist_ok=True)
    (mem / f"{persona}_bridge_state.json").write_text(
        json.dumps({"receive_health": snap}, ensure_ascii=False),
        encoding="utf-8")


def _qq_receive_item(monkeypatch, tmp_path):
    import src.services.health_service as hs
    monkeypatch.setattr(hs, "data_root", lambda: tmp_path)
    service = HealthCheckService(
        settings={"qq": {"enabled": True, "persona": "银狼"}})
    return _item(_report_of(service), "qq_receive")


def test_health_qq_receive_healthy_snapshot_is_ok(tmp_path, monkeypatch):
    _write_bridge_state(tmp_path, {
        "at": datetime.now().isoformat(timespec="seconds"),
        "degraded": False, "hint": "", "good": True,
        "last_packet_ago_s": 3.2})
    item = _qq_receive_item(monkeypatch, tmp_path)
    assert item.status == OK
    assert "心跳在流" in item.detail and "3 秒前" in item.detail


def test_health_qq_receive_flags_degraded_hint(tmp_path, monkeypatch):
    _write_bridge_state(tmp_path, {
        "at": datetime.now().isoformat(timespec="seconds"),
        "degraded": True, "hint": "QQ 上游自报接收链路异常", "good": False})
    item = _qq_receive_item(monkeypatch, tmp_path)
    assert item.status == WARN, "接收链路坏了还报绿 —— 静默失效本症复发"
    assert "上游自报" in item.detail


def test_health_qq_receive_flags_stale_record(tmp_path, monkeypatch):
    _write_bridge_state(tmp_path, {
        "at": (datetime.now() - timedelta(seconds=700)).isoformat(
            timespec="seconds"),
        "degraded": False, "hint": "", "good": True})
    item = _qq_receive_item(monkeypatch, tmp_path)
    assert item.status == WARN and "没更新" in item.detail


def test_health_qq_receive_missing_record_when_enabled(tmp_path, monkeypatch):
    item = _qq_receive_item(monkeypatch, tmp_path)   # memories 目录都不存在
    assert item.status == WARN and "没有接收健康记录" in item.detail


def test_health_qq_receive_silent_when_bridge_disabled(tmp_path, monkeypatch):
    import src.services.health_service as hs
    monkeypatch.setattr(hs, "data_root", lambda: tmp_path)
    service = HealthCheckService(settings={"qq": {"enabled": False}})
    items = _report_of(service).items
    assert items, "报告空了 —— 别的检查被误伤"
    assert all(i.key != "qq_receive" for i in items), (
        "桥没启用时占一行是噪音 —— _check_qq 那行已说明")


def test_bulk_retry_skips_unknown_delivery(box):
    item = box.submit("qq:7", "text", {"text": "合成消息"})
    box.approve(item, "owner")
    box.claim_next()
    box.mark_failed(item, "送达状态未知：回执超时", retry=False)
    assert not box.requeue(item, "owner", bulk=True)
    assert box.get(item)["status"] == "failed"
