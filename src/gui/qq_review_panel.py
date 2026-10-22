"""QQ 出站审核面板（B2.1，L0）—— 她要说的话，先摆在这里，谁批谁负责。

L0 是整条 QQ 线的第一道闸，也是唯一一道**人**的闸。这一页只做四件事：

    · 列出 `outbox` 里 `pending` 的句子（谁、什么时候、说了什么）
    · 显示 `scrub_hits` —— 这句话在入库前被隐私闸门改过哪些地方。
      **这不是日志，是证据**：看到它，主人才能判断"她是不是在被人套话"
    · 放行（`approved_by` 记的是"主机名:用户名"，不做匿名放行）
    · 丢掉

不放行的句子永远不会发送：`QqSender` 只从 `approved` 里取。
"""

from __future__ import annotations

import getpass
import socket
from typing import List

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from ..services.contact_registry import ContactRegistry
from ..services.outbox import STATUS_PENDING, Outbox
from .styles import apply_px_font, resolved_tokens


def _operator() -> str:
    """审批人签名 = 机器 + 用户名。

    不做匿名的理由：`approved_by` 是事后唯一能回答"这句是谁放行的"的字段，
    空值等于没有审计。
    """
    try:
        return f"{socket.gethostname()}:{getpass.getuser()}"
    except Exception:
        return "owner"


class QqReviewPanel(QWidget):
    """待审 QQ 消息列表。"""

    def __init__(self, storage, persona: str = "", theme: str = "dark",
                 on_changed=None):
        super().__init__()
        self.persona = persona
        self.theme = theme
        self._storage = storage
        self._box = Outbox(storage)
        self._registry = ContactRegistry(storage)
        self._on_changed = on_changed
        self._build_ui()

    # ── 构建 ────────────────────────────────────────────────

    def _build_ui(self):
        tokens = resolved_tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        title = QLabel("QQ 待审消息")
        title.setObjectName("GlassDrawerTitle")
        apply_px_font(title, 14, "sans", bold=True)
        layout.addWidget(title)

        self._hint = QLabel("")
        self._hint.setObjectName("qqReviewHint")
        self._hint.setWordWrap(True)
        self._hint.setStyleSheet(
            f"#qqReviewHint {{ color:{tokens['text_secondary']};background:transparent; }}")
        apply_px_font(self._hint, 12, "sans")
        layout.addWidget(self._hint)

        scroll = QScrollArea()
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._container = QWidget()
        self._container.setObjectName("qqReviewContainer")
        self._container.setStyleSheet("#qqReviewContainer { background:transparent; }")
        self._list = QVBoxLayout(self._container)
        self._list.setSpacing(8)
        self._list.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self._container)
        layout.addWidget(scroll, 1)

        self.refresh()

    # ── 刷新 ────────────────────────────────────────────────

    def refresh(self):
        """重取待审列表。每次操作后都调 —— 状态变化必须当场可见。"""
        while self._list.count():
            item = self._list.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        rows: List[dict] = self._box.list(STATUS_PENDING, limit=50)
        if not rows:
            self._hint.setText("没有待审的话。她发出去之前都会先出现在这里。")
        else:
            self._hint.setText(f"{len(rows)} 条待审 —— 通过才会发送，丢掉就永远不发。")
            for row in rows:
                self._list.addWidget(self._card(row))
        self._render_auto_rows()

    def _render_auto_rows(self):
        """L1 自动放行的记录：只读，给主人事后回看（含还没发出去的）。"""
        rows: List[dict] = self._box.list_auto(limit=5)
        if not rows:
            return
        tokens = resolved_tokens()
        sep = QLabel("最近自动放行（L1，只读）")
        sep.setObjectName("qqAutoTitle")
        sep.setStyleSheet(
            f"#qqAutoTitle {{ color:{tokens['text_secondary']};background:transparent; }}")
        apply_px_font(sep, 12, "sans", bold=True)
        self._list.addWidget(sep)
        for row in rows:
            self._list.addWidget(self._auto_line(row))

    def _auto_line(self, row: dict) -> QLabel:
        tokens = resolved_tokens()
        contact = row.get("contact_id") or "?"
        info = self._registry.get(contact) or {}
        name = info.get("display_name") or contact
        text = str((row.get("payload") or {}).get("text", ""))[:60]
        status = {
            "approved": "待发", "sent": "已发", "failed": "失败", "stale": "过期",
        }.get(str(row.get("status") or ""), str(row.get("status") or ""))
        label = QLabel(f"自动放行 · {name} · {status} · {row.get('ts', '')} — {text}")
        label.setObjectName("qqAutoLine")
        label.setWordWrap(True)
        label.setStyleSheet(
            f"#qqAutoLine {{ color:{tokens['text_secondary']};background:transparent; }}")
        apply_px_font(label, 11, "sans")
        return label

    def _card(self, row: dict) -> QWidget:
        tokens = resolved_tokens()
        card = QFrame()
        card.setObjectName("GlassCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(6)

        contact = row.get("contact_id") or "?"
        info = self._registry.get(contact) or {}
        name = info.get("display_name") or contact
        head = QLabel(f"{name} · {contact} · {row.get('ts', '')}")
        head.setObjectName("qqReviewHead")
        head.setStyleSheet(
            f"#qqReviewHead {{ color:{tokens['text_secondary']};background:transparent; }}")
        apply_px_font(head, 11, "sans")
        box.addWidget(head)

        text = (row.get("payload") or {}).get("text", "")
        body = QLabel(text)
        body.setObjectName("qqReviewBody")
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(
            f"#qqReviewBody {{ color:{tokens['text_primary']};background:transparent; }}")
        apply_px_font(body, 13, "sans")
        box.addWidget(body)

        hits = row.get("scrub_hits") or []
        if hits:
            warn = QLabel("⚠ 隐私闸门命中：" + "、".join(hits) + "（已替换，原话不留）")
            warn.setObjectName("qqReviewWarn")
            warn.setWordWrap(True)
            warn.setStyleSheet(
                f"#qqReviewWarn {{ color:{tokens['warning']};background:transparent; }}")
            apply_px_font(warn, 11, "sans")
            box.addWidget(warn)

        bar = QHBoxLayout()
        bar.addStretch()
        outbox_id = int(row["id"])
        for label, slot in (("丢掉", self._drop), ("通过", self._approve)):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("GlassButton")
            apply_px_font(btn, 12, "sans")
            btn.clicked.connect(lambda _=False, i=outbox_id, f=slot: f(i))
            bar.addWidget(btn)
        box.addLayout(bar)
        return card

    # ── 动作 ────────────────────────────────────────────────

    def _approve(self, outbox_id: int):
        self._box.approve(outbox_id, _operator())
        self._after_change()

    def _drop(self, outbox_id: int):
        self._box.drop(outbox_id, _operator())
        self._after_change()

    def _after_change(self):
        self.refresh()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
