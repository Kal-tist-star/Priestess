"""记忆星图页 —— 主窗内翻页（不是另开窗口）。

为什么单开一个 mixin：`main_window.py` 有 2000 行 ratchet（只降不升），
这一页的装配逻辑又只跟"内容区几何 + 导航互斥"有关，拆出来两边都干净。

为什么是"独占整页"而不是普通子控件：这张画布是 **WebEngine**，它是原生窗口，
永远浮在 QWidget 之上（`graph_cabin.py` 的批 N7 注释记过这条 —— 当时就是因为
聊天柱被原生窗口吃掉才把主窗画布换成 QPainter 自绘）。所以这一页只在翻到它时
show + 铺满内容区，翻走立刻 hide；几何还要避让左栏，否则 rail 也被盖住。
"""

from __future__ import annotations

from PyQt6.QtCore import QRect


class MemoryPageHostMixin:
    """宿主需提供：`self._mw_content`（内容容器）、`self._sidebar`（左栏）、
    `self.persona_manager` / `self.chat_manager`、`self._apply_ambient_geometry()`。"""

    _MEMORY_PAGE_GAP = 8

    def _ensure_memory_page(self):
        page = getattr(self, "_memory_page", None)
        if page is not None:
            return page
        from .memory_workbench import MemoryWorkbench

        personas = [p.name for p in self.persona_manager.get_all_personas()]
        persona = (getattr(self.chat_manager.current_session, "persona_id", None)
                   or (personas[0] if personas else "银狼"))
        page = MemoryWorkbench(db_path=self.chat_manager.storage.db_path, persona=persona,
                               all_personas=personas, parent=self._mw_content)
        page.source_requested.connect(self._open_memory_source)
        page.manage_requested.connect(self._manage_from_memory_page)
        page.hide()
        self._memory_page = page
        return page

    def _open_memory_source(self, mid):
        from .reply_evidence import show_records
        persona, owner = self._memory_page._scope
        show_records(self._memory_page, self.chat_manager, persona, owner, [mid], from_map=True)

    def _manage_from_memory_page(self):
        from .memory_manager_dialog import MemoryManagerDialog

        MemoryManagerDialog(self.persona_manager, parent=self._memory_page,
                            persona=self._current_persona_name()).exec()
        self._sync_memory_page()

    def _sync_memory_page(self):
        page = getattr(self, "_memory_page", None)
        if page is None:
            return
        session = self.chat_manager.current_session
        persona = getattr(session, "persona_id", None) or self._current_persona_name()
        owner = (getattr(session, "metadata", None) or {}).get("contact_id") or None
        page.apply_palette()
        page.sync_scope(persona, owner)

    def _reflow_memory_page(self):
        page = getattr(self, "_memory_page", None)
        if page is not None and page.isVisible():
            rect = self._memory_page_rect()
            if rect is not None:
                page.setGeometry(rect)

    def _memory_page_rect(self) -> QRect | None:
        """记忆页矩形 = 内容区去掉左栏那一条（rail 不能被原生窗口盖住）。"""
        root = getattr(self, "_mw_content", None)
        if root is None:
            return None
        rail = getattr(self, "_sidebar", None)
        left = 0
        if rail is not None and rail.isVisible():
            left = rail.x() + rail.width() + self._MEMORY_PAGE_GAP
        return QRect(left, 0, max(root.width() - left, 80), root.height())

    def _show_memory_page(self):
        rect = self._memory_page_rect()
        if rect is None:
            return
        page = self._ensure_memory_page()
        page.setGeometry(rect)
        page.show()
        page.raise_()
        self._sync_memory_page()
        page.canvas.set_running(True)
        # ⚠️ 只藏 chat_view，**不藏 _chat_cabin**。
        # cabin 是布局里那根 stretch=1 的柱子：一 hide，QHBoxLayout 就只剩
        # rail 一个可见项，剩余空间没有接收者，Qt 会把 rail 居中 ——
        # 实测 rail 从 (0,0,56,642) 跳到 (572,0,56,642)，图标栏飞到屏幕中间，
        # 抽屉的锚点（取 rail 右缘）也跟着一起错。
        for name in ("_graph_canvas", "_chat_scrim"):
            w = getattr(self, name, None)
            if w is not None:
                w.hide()
        cv = getattr(self, "chat_view", None)
        if cv is not None:
            cv.hide()
        self._memory_open = True

    def _hide_memory_page(self):
        page = getattr(self, "_memory_page", None)
        if page is None or not page.isVisible():
            return
        page.hide()
        page.canvas.set_running(False)
        self._memory_open = False
        cv = getattr(self, "chat_view", None)
        if cv is not None:
            cv.show()
        for name in ("_graph_canvas", "_chat_scrim", "_chat_cabin", "_status_strip"):
            w = getattr(self, name, None)
            if w is not None:
                w.show()
        self._apply_ambient_geometry()
