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
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from ..services.contact_registry import ContactRegistry
from ..services.outbox import STATUS_FAILED, STATUS_PENDING, STATUS_STALE, Outbox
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
        self._render_stuck_rows()
        self._render_auto_rows()

    def _render_stuck_rows(self):
        """发不出去的：`failed`（重试用完躺平）/ `stale`（通过太久没发）。

        为什么必须在这一页出现：这两类行**永远不会自己再动** ——
        `mark_failed` 用完 `MAX_RETRY` 就落 `failed` 不再重试，`expire_stale`
        也只是打标记。旧版这一页只列 `pending`，于是"发失败的话"在界面上
        彻底消失：它还在库里、还占着一条待办，主人却以为早就发出去了。
        """
        rows = self._box.list_many([STATUS_FAILED, STATUS_STALE], limit=20)
        if not rows:
            return
        tokens = resolved_tokens()
        sep = QLabel("发不出去的（需要重试或丢掉）")
        sep.setObjectName("qqStuckTitle")
        sep.setStyleSheet(
            f"#qqStuckTitle {{ color:{tokens['warning']};background:transparent; }}")
        apply_px_font(sep, 12, "sans", bold=True)
        self._list.addWidget(sep)
        for row in rows:
            self._list.addWidget(self._stuck_card(row))

    def _stuck_card(self, row: dict) -> QWidget:
        tokens = resolved_tokens()
        card = QFrame()
        card.setObjectName("GlassCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(6)

        contact = row.get("contact_id") or "?"
        info = self._registry.get(contact) or {}
        name = info.get("display_name") or contact
        status_text = {
            STATUS_FAILED: "发送失败", STATUS_STALE: "已过期",
        }.get(str(row.get("status") or ""), str(row.get("status") or ""))
        head = QLabel(f"[{status_text}] {name} · {row.get('ts', '')}")
        head.setObjectName("qqStuckHead")
        head.setStyleSheet(
            f"#qqStuckHead {{ color:{tokens['warning']};background:transparent; }}")
        apply_px_font(head, 11, "sans")
        box.addWidget(head)

        text = (row.get("payload") or {}).get("text", "")
        body = QLabel(text)
        body.setObjectName("qqReviewBody")
        body.setWordWrap(True)
        body.setMinimumWidth(1)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(
            f"#qqReviewBody {{ color:{tokens['text_primary']};background:transparent; }}")
        apply_px_font(body, 13, "sans")
        box.addWidget(body)

        # 失败原因：这行文字是主人判断"该不该重试"的唯一依据
        reason = str(row.get("error") or row.get("error_text") or "").strip()
        if reason:
            why = QLabel(f"原因：{reason[:200]}")
            why.setObjectName("qqStuckWhy")
            why.setWordWrap(True)
            why.setStyleSheet(
                f"#qqStuckWhy {{ color:{tokens['text_secondary']};background:transparent; }}")
            apply_px_font(why, 11, "sans")
            box.addWidget(why)

        bar = QHBoxLayout()
        tries = int(row.get("retry_count") or 0)
        if tries:
            count = QLabel(f"已试 {tries} 次")
            count.setObjectName("qqStuckWhy")
            count.setStyleSheet(
                f"#qqStuckWhy {{ color:{tokens['text_secondary']};background:transparent; }}")
            apply_px_font(count, 11, "sans")
            bar.addWidget(count)
        bar.addStretch()
        outbox_id = int(row["id"])
        for label, slot in (("丢掉", self._drop), ("重试", self._requeue)):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            # v3: 契约里没有 "GlassButton" 这个名 —— 认领一个不存在的 objectName
            # 等于没穿衣服，按钮回落到 Qt 原生灰块（padding 还是系统默认，两个
            # 按钮并排就撑破 380px 的抽屉，右边那只被裁一半）。
            # 「丢掉」是破坏性动作走次按钮，「重试」是主操作走主按钮。
            btn.setObjectName("GlassSecondaryBtn" if label == "丢掉" else "GlassPrimaryBtn")
            apply_px_font(btn, 12, "sans")
            btn.clicked.connect(lambda _=False, i=outbox_id, f=slot: f(i))
            bar.addWidget(btn)
        box.addLayout(bar)
        return card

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
        # 三段拼「名字 · qq号 · ISO 时间」在 380px 抽屉里必然超宽；名字回落到
        # 显示名时常常与 contact 相同，就只留一份，时间也把 T 换成空格。
        who = contact if (not name or name == contact) else f"{name} · {contact}"
        stamp = str(row.get("ts", "")).replace("T", " ")[:16]
        head = QLabel(f"{who} · {stamp}")
        head.setObjectName("qqReviewHead")
        # 这行已经是「qq号 · 时间」两段，11px 下约 200px，380px 抽屉放得下；
        # 但仍要 Ignored 宽度策略 —— QLabel 默认按 minimumSizeHint 谈判宽度，
        # 遇上不可断的长 token（QQ 号）会把卡片撑出视口，横向滚动条又是关的。
        head.setWordWrap(False)
        head.setMinimumWidth(1)
        head.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        head.setStyleSheet(
            f"#qqReviewHead {{ color:{tokens['text_secondary']};background:transparent; }}")
        apply_px_font(head, 11, "sans")
        box.addWidget(head)

        text = (row.get("payload") or {}).get("text", "")
        body = QLabel(text)
        body.setObjectName("qqReviewBody")
        body.setWordWrap(True)
        body.setMinimumWidth(1)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(
            f"#qqReviewBody {{ color:{tokens['text_primary']};background:transparent; }}")
        # v3: 正文档从 13 提到 body(15) —— 11 与 15 之间隔了 1.36×，
        # 层级才分得开；13 只比 11 大 1.18×，一串 QQ 号会把两者糊成一片。
        apply_px_font(body, 15, "sans")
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

    def _requeue(self, outbox_id: int):
        """把发不出去的那条重新排回待发。

        `requeue` 会清掉 `retry_count` —— 这一次是**新的一次尝试**，不是第 4 次。
        签名用 `_operator()`（同 approve）：重试也要有人认账，半夜自动补发
        没有意义，是主人看了原因之后决定再试。
        """
        from PyQt6.QtWidgets import QMessageBox
        row = self._box.get(outbox_id) or {}
        preview = str((row.get("payload") or {}).get("text") or "")[:200]
        if QMessageBox.question(self, "确认重新发送", f"{preview}\n\n请先核对收件方是否已经收到。仍要重试？",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._box.requeue(outbox_id, _operator())
        self._after_change()

    def _after_change(self):
        self.refresh()
        if callable(self._on_changed):
            try:
                self._on_changed()
            except Exception:
                pass
