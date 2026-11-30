# -*- coding: utf-8 -*-
"""记忆管理对话框（交付 B1）—— 用户查看/删除「她记了什么」的界面

注意: 本对话框**不使用 setStyleSheet**（glass 门禁对 inline 样式表为
纯前向扫描, 新站点必须走登记流程; 默认 Qt 样式 + 布局即可满足功能）。
多角色接口化: 角色列表来自 PersonaManager, 未来桌宠等新接入方注册
persona 后自动出现在下拉里 —— 服务层(MemoryAdminService)按 persona 参数化。
"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox,
    QListWidget, QPushButton, QMessageBox, QAbstractItemView,
)

from ..services.memory_admin import MemoryAdminService, CATEGORIES, category_label


class MemoryManagerDialog(QDialog):
    """记忆管理: 角色切换 + 分类切换 + 条目列表 + 删除/清空（均带确认）"""

    def __init__(self, persona_manager, parent=None, *, persona=None):
        super().__init__(parent)
        self._admin = MemoryAdminService()
        self._pm = persona_manager
        self._personas = list(getattr(persona_manager, "personas", {}) or {}) or \
            [getattr(persona_manager, "current_persona_name", lambda: "银狼")()]
        self.setWindowTitle("记忆管理 — 她记住了什么")
        self.resize(640, 480)
        self.setModal(True)

        layout = QVBoxLayout(self)

        # ── 角色行 ──
        role_row = QHBoxLayout()
        role_row.addWidget(QLabel("角色:"))
        self._role_combo = QComboBox()
        self._role_combo.addItems(self._personas)
        if persona in self._personas:
            self._role_combo.setCurrentText(persona)
        self._role_combo.currentTextChanged.connect(self._reload)
        role_row.addWidget(self._role_combo, stretch=1)
        layout.addLayout(role_row)

        # ── 分类行 ──
        cat_row = QHBoxLayout()
        cat_row.addWidget(QLabel("类别:"))
        self._cat_combo = QComboBox()
        for c in CATEGORIES:
            self._cat_combo.addItem(category_label(c), c)
        self._cat_combo.currentIndexChanged.connect(self._reload)
        cat_row.addWidget(self._cat_combo, stretch=1)
        layout.addLayout(cat_row)

        # ── 提示行 ──
        self._hint = QLabel("删除会立即生效且不可恢复；删除后她将不再记得对应内容。")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._hint)

        # ── 条目列表 ──
        self._list = QListWidget()
        self._list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        layout.addWidget(self._list, stretch=1)

        # ── 按钮行 ──
        btn_row = QHBoxLayout()
        self._del_btn = QPushButton("删除选中")
        self._del_btn.clicked.connect(self._delete_selected)
        self._clear_btn = QPushButton("清空本类…")
        self._clear_btn.clicked.connect(self._clear_current)
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(self._del_btn)
        btn_row.addWidget(self._clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._reload()

    # ── 内部 ──
    def _persona(self) -> str:
        return self._role_combo.currentText()

    def _category(self) -> str:
        return self._cat_combo.currentData()

    def _reload(self):
        self._list.clear()
        rows = self._admin.list_category(self._persona(), self._category())
        if not rows:
            self._list.addItem("（空 —— 该类别暂无记忆）")
            self._list.setEnabled(False)
            self._del_btn.setEnabled(False)
            self._clear_btn.setEnabled(False)
            return
        self._list.setEnabled(True)
        self._del_btn.setEnabled(True)
        self._clear_btn.setEnabled(True)
        for r in rows:
            text = r.get("text", "")
            time = r.get("time", "")
            suffix = f"  ·  {time[:19]}" if time else ""
            self._list.addItem(f"{text}{suffix}")
            self._list.item(self._list.count() - 1).setData(Qt.ItemDataRole.UserRole, r.get("id"))

    def _selected_id(self):
        item = self._list.currentItem()
        if item is None:
            return None
        return item.data(Qt.ItemDataRole.UserRole)

    def _delete_selected(self):
        entry_id = self._selected_id()
        if entry_id is None:
            return
        cat_label = self._cat_combo.currentText()
        confirm = QMessageBox.question(
            self, "删除确认",
            f"确定删除这条{cat_label}吗？\n\n「{self._list.currentItem().text()[:80]}」\n\n"
            "删除后不可恢复，她将不再记得该内容。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes:
            return
        ok, detail = self._admin.delete_entry(self._persona(), self._category(), entry_id)
        if ok:
            self._reload()
        else:
            QMessageBox.warning(self, "删除失败", detail)

    def _clear_current(self):
        cat_label = self._cat_combo.currentText()
        n = self._list.count()
        confirm = QMessageBox.question(
            self, "清空确认",
            f"确定清空「{self._persona()}」的全部{cat_label}（共 {n} 条）吗？\n\n"
            "此操作不可恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if confirm != QMessageBox.StandardButton.Yes:
            return
        ok, detail = self._admin.clear_category(self._persona(), self._category())
        if ok:
            self._reload()
        else:
            QMessageBox.warning(self, "清空失败", detail)
