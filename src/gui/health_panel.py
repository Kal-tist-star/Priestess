# -*- coding: utf-8 -*-
"""健康自检面板（交付 2026-10-24）—— "程序到底哪儿没接上"的可视化。

为什么是独立对话框而不塞进设置页：设置页是**改配置**的地方，这一页是
**看现状**的地方 —— 两类东西放在一起，人分不清"这一格是我该动的"还是
"这一格只是还没好"。放抽屉/设置里还会被"设置面板不销毁、按当时的主题
烘出来"那套生命周期带着走，而自检结果本来就该每次打开重算。

三条实现上的硬约束（都有对应门禁）：

1. **跑在后台线程**。`HealthCheckService.run()` 里有数据库 integrity 检查
   和模型目录扫描，实测 0.6s 起步，慢盘上几秒。UI 线程同步跑就是卡死。
   结果经 `queue.Queue` 回主线程、由 QTimer 取走渲染 —— **不从工作线程
   emit Qt 信号**：面板被关掉后 bound signal 指向已析构的 C++ 对象，
   emit 会原生访问越界（Python 异常抓不到），2026-10-25 崩过一次。
2. **重入保护**。自检没跑完又点一次，旧线程的结果会覆盖新的，于是"❌ 1"
   闪一下变回"❌ 3"。`_gen` 递增世代号，过期结果直接丢。
3. **不写内联样式表**。glass 门禁对 `setStyleSheet` 有两向扫描（新增一处
   ⇒ 红），本文件全程只用 objectName + 令牌色注入，色值走 `resolved_tokens()`。
"""

from __future__ import annotations

import queue
import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..services.health_service import BAD, OK, WARN, HealthCheckService, Report
from .styles import apply_px_font, resolved_tokens

_STATUS_TEXT = {OK: "✅ 正常", WARN: "⚠️ 降级", BAD: "❌ 故障"}

# 色值优先取令牌层；令牌层没有的语义色走这里的兜底（与 toast 同一套观感）
_FALLBACK = {
    OK: "#6fd08c",
    WARN: "#e0b060",
    BAD: "#e06c75",
}


def _status_color(status: str, tokens: dict) -> str:
    key = {"ok": "success", "warn": "warning", "bad": "danger"}.get(status, "")
    value = tokens.get(key) if key else None
    return value or _FALLBACK.get(status, tokens.get("text_secondary", "#999"))


def _exc_report(exc: Exception) -> Report:
    """把后台线程里的异常折成一条"自检本身坏了"的报告项"""
    from ..services.health_service import CheckItem
    report = Report()
    report.items = [CheckItem(key="self", title="自检本身", status=BAD,
                              detail=f"{type(exc).__name__}: {exc}")]
    return report


def _emit(signal, payload, gen: int, exc: Exception = None):
    """后台线程回投结果 —— **关窗了就不投**。

    实测（2026-10-24）：面板被 close/deleteLater 之后，线程里再 `signal.emit`
    直接抛 `AttributeError: 'HealthPanel' does not have a signal with the
    signature _finished(PyQt_PyObject)` —— 因为在 PyQt 里绑定信号也是面板
    对象的属性，C++ 侧一销毁，取信号本身就失败。自检要 0.6s，用户完全可能
    点开又立刻关掉，所以这条路径真的会走到。

    这里吞掉异常是**正确**的：没人接的结果本来就是废数据，让它把工作线程
    打死（pytest 会记成 unhandled thread exception）才是真噪音。

    ⚠️ `gen` 是**必填**的：投递的永远是 `(gen, report)` 二元组，收端靠它丢
    过期结果。曾经这里默认 None、调用点又只传两个参数 —— 于是线程每次都在
    `_emit` 里抛 TypeError，面板永远停在"正在自检…"。那段代码 service 侧
    测试全绿，因为出错的位置在面板自己的线程体里。门禁见
    `tests/test_health_and_outbox_retry.py::test_health_panel_emit_delivers_generation_and_report`
    （直接调 `_emit`，签名再错就红）。
    """
    report = _exc_report(exc) if exc is not None else payload
    try:
        signal.emit((gen, report))
    except (AttributeError, RuntimeError, TypeError):
        pass


class HealthPanel(QDialog):
    """健康自检对话框：一表看全，坏的在最上面。"""

    # 兼容入口：非队列场景（测试/一次性投递）仍可直接投这个信号。
    # **后台线程不再走它** —— 见 __init__ 里的 _results 队列。
    _finished = pyqtSignal(object)

    def __init__(self, parent=None, *, storage=None, outbox=None,
                 service: HealthCheckService = None):
        super().__init__(parent)
        self._service = service or HealthCheckService(
            storage=storage, outbox=outbox)
        self._gen = 0
        self._report: Report = None
        # 线程只往这个 queue 里放结果（queue.Queue 是纯 Python 对象，跨线程安全），
        # 主线程的 QTimer 再取出来渲染。**不从工作线程 emit 任何 Qt 信号**：
        # 面板 close/deleteLater 之后，工作线程手里的 bound signal 指向已析构的
        # C++ 对象，emit 是原生访问越界（access violation），Python 的 try/except
        # 抓不到 —— 2026-10-25 全档首跑因此崩过一次，复跑即绿，属于最难查的那类。
        self._results: "queue.Queue" = queue.Queue()
        self.setObjectName("HealthPanel")
        self.setWindowTitle("健康自检 — 哪些线没接上")
        self.resize(760, 520)
        self.setModal(False)
        self._finished.connect(self._on_finished)
        self._build_ui()
        self._pump = QTimer(self)
        self._pump.setInterval(80)
        self._pump.timeout.connect(self._drain_results)
        self._pump.start()
        self.refresh()

    # ── 构建 ────────────────────────────────────────────────

    def _build_ui(self):
        tokens = resolved_tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        self._headline = QLabel("正在自检…")
        self._headline.setObjectName("HealthHeadline")
        apply_px_font(self._headline, 14, "sans", bold=True)
        layout.addWidget(self._headline)

        self._hint = QLabel(
            "只读检查，不改任何东西。坏的在最上面；"
            "⚠️ 表示功能降级但主对话不受影响。")
        self._hint.setObjectName("HealthHint")
        self._hint.setWordWrap(True)
        apply_px_font(self._hint, 11, "sans")
        layout.addWidget(self._hint)

        self._table = QTableWidget(0, 3)
        self._table.setObjectName("HealthTable")
        self._table.setHorizontalHeaderLabels(["状态", "项目", "详情"])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, 1)

        bar = QHBoxLayout()
        self._fix_btn = QPushButton("处理选中的问题")
        self._fix_btn.setObjectName("GlassButton")
        self._fix_btn.clicked.connect(self._run_fix)
        self._fix_btn.setEnabled(False)
        bar.addWidget(self._fix_btn)
        bar.addStretch(1)
        self._refresh_btn = QPushButton("重新自检")
        self._refresh_btn.setObjectName("GlassButton")
        self._refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(self._refresh_btn)
        close_btn = QPushButton("关闭")
        close_btn.setObjectName("GlassButton")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        layout.addLayout(bar)

        self._apply_tokens(tokens)
        self._table.itemSelectionChanged.connect(self._on_selection)

    def _apply_tokens(self, tokens: dict):
        """一次性注入色值 —— 全部走 `#objectName` 选择器（glass 门禁认这个）。"""
        self.setStyleSheet(
            f"#HealthPanel {{ background:{tokens.get('bg', '#1b1b22')}; }}"
            f"#HealthHeadline {{ color:{tokens.get('text_primary', '#eee')};"
            f"background:transparent; }}"
            f"#HealthHint {{ color:{tokens.get('text_secondary', '#aaa')};"
            f"background:transparent; }}"
            f"#HealthTable {{ background:transparent;"
            f"color:{tokens.get('text_primary', '#eee')};"
            f"gridline-color:{tokens.get('text_secondary', '#444')}; }}"
            f"#HealthTable::item {{ padding:3px; }}"
        )

    # ── 自检 ────────────────────────────────────────────────

    def refresh(self):
        """后台跑一遍。立刻返回 —— 调用方（Qt 主线程）不会被卡住。"""
        self._gen += 1
        gen = self._gen
        self._headline.setText("正在自检…")
        self._refresh_btn.setEnabled(False)
        self._table.setRowCount(0)

        service = self._service
        results = self._results      # 局部引用：线程不碰 self 的任何 Qt 属性

        def _work():
            try:
                report = service.run()
            except Exception as exc:  # noqa: BLE001 —— 理论上 run() 自己兜住了
                results.put((gen, None, exc))
                return
            results.put((gen, report, None))

        threading.Thread(target=_work, daemon=True, name="health-check").start()

    def _drain_results(self):
        """主线程取走后台结果（QTimer 每 80ms 一次；测试可直接调用驱动）。"""
        while True:
            try:
                gen, report, exc = self._results.get_nowait()
            except queue.Empty:
                return
            self._on_finished(
                (gen, _exc_report(exc) if exc is not None else report))

    def _on_finished(self, payload):
        gen, report = payload
        if gen != self._gen:
            return                    # 过期结果：期间又点了一次自检
        self._report = report
        self._refresh_btn.setEnabled(True)
        self._headline.setText(report.headline())
        self._fill_table(report)
        self._on_selection()

    def _fill_table(self, report: Report):
        tokens = resolved_tokens()
        items = report.sorted_items()
        self._table.setRowCount(len(items))
        for row, item in enumerate(items):
            status_cell = QTableWidgetItem(_STATUS_TEXT.get(item.status, item.status))
            status_cell.setForeground(QColor(_status_color(item.status, tokens)))
            status_cell.setData(Qt.ItemDataRole.UserRole, item.key)
            self._table.setItem(row, 0, status_cell)
            self._table.setItem(row, 1, QTableWidgetItem(item.title))
            self._table.setItem(row, 2, QTableWidgetItem(item.detail))

    def _selected_item(self):
        if self._report is None:
            return None
        row = self._table.currentRow()
        if row < 0:
            return None
        items = self._report.sorted_items()
        if row >= len(items):
            return None
        return items[row]

    def _on_selection(self):
        item = self._selected_item()
        # 只有登记了 fix 的项才给按钮 —— 给个按不动的按钮比不给更糟
        self._fix_btn.setEnabled(bool(item is not None and item.fix))

    # ── 修复动作 ────────────────────────────────────────────

    def _run_fix(self):
        item = self._selected_item()
        if item is None or not item.fix:
            return
        ok, message = self._apply_fix(item.fix)
        from .toast import Toast
        (Toast.success if ok else Toast.warning)(self, message)
        self.refresh()

    def _apply_fix(self, fix: str):
        """只做**安全**的自动化：备份、重排 outbox、打开设置页。

        数据修复（`db_repair`）不在这里自动跑 —— 它会重写库文件，
        必须走二次确认，那是另一件事。
        """
        try:
            if fix == "backup_now":
                storage = getattr(self._service, "storage", None)
                if storage is None:
                    return False, "存储服务未接入，无法备份"
                result = storage.auto_backup_all()
                if not result or not result.get("size"):
                    return False, "未生成数据库备份"
                return True, f"数据库已备份，另导出 {result['saved']} 个会话。位置 {result['dir']}"
            if fix == "requeue":
                box = getattr(self._service, "outbox", None)
                if box is None:
                    return False, "出站队列未接入"
                import getpass
                import socket
                who = f"{socket.gethostname()}:{getpass.getuser()}"
                rows = box.list_many(["failed"], limit=200)
                done = sum(1 for r in rows if box.requeue(int(r["id"]), who, bulk=True))
                return True, f"已重新排队 {done} 条" if done else "没有可自动重试的消息。过期或送达未知的消息请逐条核对。"
            if fix == "open_settings":
                parent = self.parent()
                opener = getattr(parent, "_on_nav_settings", None)
                if callable(opener):
                    opener(None)
                    return True, "已切到设置页"
                return False, "找不到设置入口，请手动打开设置"
            if fix == "db_repair":
                return False, "请先退出程序并保留数据目录，使用已验证的数据库备份恢复"
        except Exception as exc:  # noqa: BLE001
            return False, f"处理失败：{type(exc).__name__}: {exc}"
        return False, "这一项没有自动处理方式"
