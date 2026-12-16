"""主窗口 — 历史会话面板 mixin（从 main_window 拆分）"""

import json

from PyQt6.QtWidgets import (
    QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QFrame,
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QPalette, QColor
# P3A-6: 本文件已全部改走令牌层, 不再 import 旧 Theme(theme) —— 全文件
# 唯一的取色入口是 resolved_tokens(), 免得新代码顺手又摸回旧色板。
from .styles import (apply_px_font, chat_font_px, color_alpha,
                     get_menu_style, resolved_tokens)
from .icons import IconProvider
from .toast import Toast
from .desktop_session_ui import prepare_navigation, create_session, allow_history_mutation
from ..utils.logger import get_logger
from ..utils import perf_log

logger = get_logger(__name__)

# 历史抽屉头部图标按钮的原生绘制尺寸。必须与 setIconSize 同源 —— P3A-6 终审实测:
# 原先是 instance(22) 画、setIconSize(18,18) 显示, 与 P3A-3 在 Rail 上修过的同类
# (24 画 20 显示): 实测原生 18 显示 18 时两个图标分别有 52(plus)/36(settings) 个
# 纯墨(alpha==255)像素, 原生 22 显示 18 则是 0 个(全被抗锯齿糊掉, 描边发虚)。
# 测试用 QIcon.availableSizes() 钉住这份同源。
HISTORY_HEADER_ICON_PX = 18


class HistoryPanelMixin:
    """历史会话面板：展示/删除/导出/新建会话"""
    def _show_history(self):
        """显示会话历史面板"""
        self._rebuild_drawer_content(
            "_history_drawer", self._build_history_into, self._refresh_history_list)
        self._history_drawer.open()

    def _hide_history(self):
        """隐藏会话历史面板"""
        d = getattr(self, "_history_drawer", None)
        if d is not None:
            d.close()

    def _build_history_into(self, content):
        """把会话历史的内容建进抽屉内容面 — 现代设计(开合/宽度由 GlassDrawer 管)

        P3A-6: chrome 取色从旧 `Theme` 换成令牌层。旧写法用 `t.neon_cyan`(与角色
        无关的固定霓虹青), 切角色后 Rail 换了色而这只抽屉的标题/分隔线/选中态恒为
        旧的青 —— 同一屏两套色。标题走 #GlassDrawerTitle 契约(色 = 令牌 primary),
        其余取令牌同色系。
        """
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QVBoxLayout, QLabel, QPushButton
        t = resolved_tokens()
        p = t["primary"]
        icons = IconProvider.instance(HISTORY_HEADER_ICON_PX)

        panel = content
        panel.setObjectName("GlassDrawerSurface")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 标题栏（增高以确保文字完整显示）
        header = QWidget()
        header.setFixedHeight(44)
        header.setObjectName("histHeader")
        header.setStyleSheet(f"#histHeader {{ background: {t['bg_hover']}; }}")
        hlay = QHBoxLayout(header)
        hlay.setContentsMargins(16, 0, 8, 0)
        title = QLabel("◆ HISTORY")
        title.setObjectName("GlassDrawerTitle")
        # 字重走 bold= 进登记, 不写内联表: 契约件自带表会以更近的级联压过契约(P7-G1),
        # 且 refresh 重建字体时 QSS 的字重会跟登记的那份打架(两个写入者)。
        # 色与底都来自契约 #GlassDrawerTitle(令牌 primary + background: transparent),
        # 所以这里一个字都不写 —— 旧内联里的 border/padding 对 QLabel 本来就是 no-op。
        apply_px_font(title, 10, "mono", bold=True)
        title.setMinimumWidth(110)
        hlay.addWidget(title)
        hlay.addStretch()

        # 新建会话按钮
        new_btn = QPushButton()
        new_btn.setFixedSize(28, 28)
        new_btn.setIcon(icons.plus())
        new_btn.setIconSize(QSize(HISTORY_HEADER_ICON_PX, HISTORY_HEADER_ICON_PX))
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setToolTip("新建会话")
        new_btn.setObjectName("histNewBtn")
        new_btn.setStyleSheet(f"""
            QPushButton#histNewBtn {{ background: {color_alpha(p, 8)}; border: 1px solid {color_alpha(p, 15)}; border-radius: 7px; }}
            QPushButton#histNewBtn:hover {{ background: {color_alpha(p, 18)}; border-color: {p}; }}
        """)
        new_btn.clicked.connect(self._new_session_from_history)
        hlay.addWidget(new_btn)

        # 清空按钮
        clear_btn = QPushButton()
        clear_btn.setFixedSize(28, 28)
        clear_btn.setIcon(icons.settings())
        clear_btn.setIconSize(QSize(HISTORY_HEADER_ICON_PX, HISTORY_HEADER_ICON_PX))
        clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clear_btn.setToolTip("清空聊天记录")
        err = t["error"]
        clear_btn.setObjectName("histClearBtn")
        clear_btn.setStyleSheet(f"""
            QPushButton#histClearBtn {{ background: {color_alpha(err, 8)}; border: 1px solid {color_alpha(err, 15)}; border-radius: 7px; }}
            QPushButton#histClearBtn:hover {{ background: {color_alpha(err, 18)}; border-color: {err}; }}
        """)
        clear_btn.clicked.connect(self._clear_all_messages)
        hlay.addWidget(clear_btn)

        # 关闭按钮
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 28)
        apply_px_font(close_btn, 12, "sans")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setObjectName("histCloseBtn")
        close_btn.setStyleSheet(f"""
            QPushButton#histCloseBtn {{
                color: {t['text_secondary']}; background: transparent; border: none; border-radius: 8px;
            }}
            QPushButton#histCloseBtn:hover {{ color: {p}; background: {color_alpha(p, 10)}; }}
        """)
        close_btn.clicked.connect(self._hide_history)
        hlay.addWidget(close_btn)
        layout.addWidget(header)

        # 分隔线
        div = QFrame()
        div.setFixedHeight(1)
        div.setObjectName("histDivider")
        div.setStyleSheet(f"#histDivider {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p}, stop:1 transparent); border: none; }}")
        layout.addWidget(div)

        qq_history = QPushButton("查看当前角色的 QQ 私聊")
        qq_history.setObjectName("GlassSecondaryBtn")
        qq_history.clicked.connect(self._show_qq_owner_history)
        layout.addWidget(qq_history)

        # 会话列表
        session_list = QListWidget()
        session_list.setObjectName("historyList")
        session_list.setStyleSheet(f"""
            QListWidget#historyList {{
                background: {t['overlay_bg']};
                border: none; outline: none; padding: 4px;
            }}
            QListWidget#historyList::item {{
                color: {t['text_primary']}; padding: 10px 12px; margin: 2px 4px;
                border-radius: 8px; background: transparent; border: none;
                font-size: {chat_font_px(12)}px;
            }}
            QListWidget#historyList::item:selected {{
                background: {color_alpha(p, 18)}; color: {p};
            }}
            QListWidget#historyList::item:hover {{
                background: {color_alpha(p, 8)};
            }}
        """)
        session_list.itemDoubleClicked.connect(self._on_history_item_clicked)
        session_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        session_list.customContextMenuRequested.connect(self._on_history_context_menu)
        layout.addWidget(session_list, 1)
        # 内容面的底/边框/圆角由 #GlassDrawerSurface 契约提供
        # (见 MainWindow._rebuild_drawer_content: 内联样式会整份盖掉契约)
        self._history_list = session_list

    def _show_qq_owner_history(self):
        from PyQt6.QtWidgets import QDialog, QPlainTextEdit
        from ..models.chat_message import is_silent_reply
        from .glass_decor import apply_glass

        persona = self._current_persona_name()
        dialog = QDialog(self)
        dialog.setObjectName("GlassSurface")
        dialog.setWindowTitle(f"{persona} · 我的 QQ 私聊")
        dialog.resize(610, 460)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 16, 18, 16)
        records = QPlainTextEdit(dialog)
        records.setObjectName("GlassInput")
        records.setReadOnly(True)
        records.setAccessibleName("我与当前角色的 QQ 私聊记录")
        layout.addWidget(records)

        def refresh():
            messages = self.chat_manager.storage.load_qq_owner_messages(persona, include_misrouted=True)
            transcript = "\n\n".join(
                f"{msg.timestamp:%Y-%m-%d %H:%M:%S}  {'我' if msg.role == 'user' else persona}\n{msg.content}"
                for msg in messages if not is_silent_reply(msg)
            )
            records.setPlainText(transcript or "本机还没有你和这个角色的 QQ 私聊记录。")
            records.verticalScrollBar().setValue(records.verticalScrollBar().maximum())

        refresh_button = QPushButton("刷新记录", dialog)
        refresh_button.setObjectName("GlassSecondaryBtn")
        refresh_button.clicked.connect(refresh)
        layout.addWidget(refresh_button)
        apply_glass(dialog)
        refresh()
        dialog.exec()

    def _refresh_history_list(self):
        """刷新会话列表"""
        # 守卫必须查"控件是否还活着": 切主题会 dispose() 掉抽屉, hasattr 仍为真但
        # 列表的 C++ 对象已销毁(见 widget_alive)
        from .glass_drawer import widget_alive
        if not widget_alive(getattr(self, '_history_list', None)):
            return
        self._history_list.clear()
        sessions = self.chat_manager.get_all_persona_sessions()
        for s in sessions:
            persona = s.get("persona_id", "?")
            title = s.get("title", "未命名")
            msg_count = s.get("message_count", 0)
            updated = s.get("updated_at")
            time_str = updated.strftime("%m/%d %H:%M") if updated else ""
            display = f"[{persona}] {title}\n  {msg_count}条消息 · {time_str}"
            item = QListWidgetItem(display)
            item.setData(Qt.ItemDataRole.UserRole, s.get("id", ""))
            self._history_list.addItem(item)

    def _on_history_item_clicked(self, item):
        """双击切换到选中的会话"""
        timing = perf_log.begin_switch("history")
        session_id = item.data(Qt.ItemDataRole.UserRole)
        if not session_id:
            return
        session = self.chat_manager.storage.load_session(session_id)
        if session:
            if not prepare_navigation(self):
                return
            try:
                self.chat_manager.select_desktop_session(session)
            except Exception:
                Toast.error(self, "会话切换失败，已保留当前会话")
                return
            self.chat_view._messages_loaded = False
            self.chat_view.clear_messages()
            self.chat_view.load_messages(switch=timing)
            # 同一角色的历史切换只改变消息和草稿，无需重刷整窗及重建角色卡。
            if getattr(self, "_header_persona", None) != session.persona_id:
                self._update_persona_ui(session.persona_id)
            self._hide_history()

    def _on_history_context_menu(self, pos):
        """历史列表右键菜单"""
        item = self._history_list.itemAt(pos)
        if not item:
            return
        session_id = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.setStyleSheet(get_menu_style())

        delete_action = menu.addAction("◇ 删除会话")
        delete_action.triggered.connect(lambda: self._delete_session(session_id, item))

        clear_action = menu.addAction("◆ 清空记录")
        clear_action.triggered.connect(self._clear_all_messages)

        export_action = menu.addAction("◆ 导出会话")
        export_action.triggered.connect(lambda: self._export_session(session_id))

        menu.exec(self._history_list.mapToGlobal(pos))

    def _delete_session(self, session_id, item):
        """删除会话

        P3A-6: 确认框也走令牌层。原先用的是 `QMessageBox.question(...)` 静态入口
        —— 拿不到实例就发不下样式表, 深色档走系统原生配色, 与另两个对话框不同源。
        """
        t = resolved_tokens()
        if not session_id:
            return
        if not allow_history_mutation(self, session_id):
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("确认删除")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText("确定要删除这个会话吗？")
        dialog.setInformativeText("此操作不可撤销。")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("删除")
        dialog.button(QMessageBox.StandardButton.No).setText("取消")
        # #8 后半(对话框皮批次): 非契约件的内联表每一段选择器都必须被
        # #objectName 锚定(门禁 test_smoke_glass) —— `QMessageBox QLabel` 这种裸
        # 后代在本子树内等价 `*{...}`。labels 的处理见样式表上方注释。
        dialog.button(QMessageBox.StandardButton.Yes).setObjectName("histDelDlgYes")
        dialog.button(QMessageBox.StandardButton.No).setObjectName("histDelDlgNo")
        dialog.setObjectName("histDelDlg")
        # 标签颜色走 palette 下发(QSS color 不沿树继承, 实测), 字号由根规则
        # font-size 沿 QWidget 字体继承链下发(实测成立) —— labels 不点名不上表。
        # ⚠️ 实测坑: 给 Qt 自建 QLabel setObjectName **本身**就改变其 sizeHint
        # 度量(行高 19→13, 框高 142→130, 与样式表内容无关) ⇒ labels 必须零触碰。
        _pal = dialog.palette()
        _pal.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Inactive, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        for _lab in dialog.findChildren(QLabel):
            _lab.setPalette(_pal)
        dialog.setStyleSheet(f"""
            QMessageBox#histDelDlg {{
                background: {t['bg_card']};
                color: {t['text_primary']};
                font-size: {chat_font_px(13)}px;
                border: 1px solid {t['border']};
                border-radius: 12px;
            }}
            QPushButton#histDelDlgYes, QPushButton#histDelDlgNo {{
                background: {t['bg_hover']};
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
                font-size: {chat_font_px(13)}px;
            }}
            QPushButton#histDelDlgYes:hover, QPushButton#histDelDlgNo:hover {{
                border-color: {t['error']};
                color: {t['error']};
                background: {color_alpha(t['error'], 8)};
            }}
        """)
        reply = dialog.exec()
        if reply == QMessageBox.StandardButton.Yes:
            if not allow_history_mutation(self, session_id):
                return
            if not prepare_navigation(self):
                return
            if not self.chat_manager.storage.delete_session(session_id):
                Toast.error(self, "会话删除失败，记录仍保留")
                return
            self.chat_view.forget_session_input(session_id, deleted=True)
            # 已删除的会话不能再被 new_session 的保存旧会话步骤写回。
            if self.chat_manager.current_session and self.chat_manager.current_session.id == session_id:
                persona = self.chat_manager.current_session.persona_id
                self.chat_manager.current_session = None
                try:
                    self.chat_manager.switch_desktop_persona(persona)
                except Exception:
                    Toast.error(self, "会话已删除，打开替代会话失败，请重试")
                self.chat_view._messages_loaded = False
                self.chat_view.clear_messages()
                self.chat_view.load_messages()
            self._refresh_history_list()
            Toast.success(self, "会话已删除")

    def _export_session(self, session_id):
        """导出会话为文件"""
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "导出会话", "", "Markdown (*.md);;JSON (*.json);;文本 (*.txt)"
        )
        if not path:
            return
        fmt = "md" if path.endswith(".md") else "json" if path.endswith(".json") else "txt"
        content = self.chat_manager.storage.export_session(session_id, fmt)
        if content:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            Toast.success(self, f"已导出到 {path.split('/')[-1]}")

    def _confirm_new_session(self) -> bool:
        """新建会话确认对话框

        P3A-6: 对话框样式取令牌层(与抽屉同一套色), 默认键 = 角色色。
        """
        t = resolved_tokens()
        p = t["primary"]
        persona_name = ""
        if self.chat_manager.current_session:
            persona_name = self.chat_manager.current_session.persona_id

        msg = self.chat_manager.current_session
        msg_count = len(msg.messages) if msg else 0

        dialog = QMessageBox(self)
        dialog.setWindowTitle("新建会话")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setText(f"确定要创建新的会话吗？")
        info_parts = [f"当前角色：{persona_name}", f"当前会话消息数：{msg_count} 条"]
        dialog.setInformativeText("\n".join(info_parts) + "\n\n当前会话将被保存，新会话将使用相同角色。")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("创建新会话")
        dialog.button(QMessageBox.StandardButton.No).setText("取消")

        # #8 后半(对话框皮批次): 同 _delete_session 的改法 —— 内部 QLabel 逐只
        # 认领名字; :default/hover 伪类不参与选择器分段, 逗号组每段带 # 即合规。
        dialog.button(QMessageBox.StandardButton.Yes).setObjectName("histNewDlgYes")
        dialog.button(QMessageBox.StandardButton.No).setObjectName("histNewDlgNo")
        dialog.setObjectName("histNewDlg")
        # 标签颜色走 palette 下发(QSS color 不沿树继承, 实测), 字号由根规则
        # font-size 沿 QWidget 字体继承链下发(实测成立) —— labels 不点名不上表。
        # ⚠️ 实测坑: 给 Qt 自建 QLabel setObjectName **本身**就改变其 sizeHint
        # 度量(行高 19→13, 框高 142→130, 与样式表内容无关) ⇒ labels 必须零触碰。
        _pal = dialog.palette()
        _pal.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Inactive, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        for _lab in dialog.findChildren(QLabel):
            _lab.setPalette(_pal)
        dialog.setStyleSheet(f"""
            QMessageBox#histNewDlg {{
                background: {t['bg_card']};
                color: {t['text_primary']};
                font-size: {chat_font_px(13)}px;
                border: 1px solid {t['border']};
                border-radius: 12px;
            }}
            QPushButton#histNewDlgYes, QPushButton#histNewDlgNo {{
                background: {t['bg_hover']};
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
                font-size: {chat_font_px(13)}px;
            }}
            QPushButton#histNewDlgYes:hover, QPushButton#histNewDlgNo:hover {{
                border-color: {p};
                color: {p};
                background: {color_alpha(p, 8)};
            }}
            QPushButton#histNewDlgYes:default, QPushButton#histNewDlgNo:default {{
                background: {color_alpha(p, 15)};
                border-color: {p};
                color: {p};
            }}
        """)
        return dialog.exec() == QMessageBox.StandardButton.Yes

    def _new_session_from_history(self):
        """从历史面板创建新会话（带确认）"""
        if not self._confirm_new_session():
            return
        session = create_session(self)
        if session is None:
            return
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        self._update_persona_ui(session.persona_id)
        self._hide_history()
        Toast.success(self, "新会话已创建")

    def _new_session_from_sidebar(self):
        """从侧边栏创建新会话（带确认）

        收面板走**正统"全收"入口** `_on_nav_chat(None)` —— 它一次做全三件事:
        _hide_other_drawers(None)(抽屉集合只认 _DRAWER_WIDTHS) + _hide_settings()
        + _reset_nav_except("chat")(复位 Rail 勾选态与头像高亮)。
        P3A-6 两轮实测各修了一半: 原先手写 _hide_settings / _hide_history /
        _hide_persona_panel 三行漏了数据与记忆; 改成只调 _hide_other_drawers 后
        抽屉收了, 但 ⋯ 还勾着、导航键还勾着、头像位还高亮 —— 与 _on_nav_chat 的
        口径不一致(同一只抽屉浮层收掉了, Rail 上却还标着"它开着")。
        """
        if not self._confirm_new_session():
            return
        session = create_session(self)
        if session is None:
            return
        self._on_nav_chat(None)
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        self._update_persona_ui(session.persona_id)
        Toast.success(self, "新会话已创建")

    def _clear_all_messages(self):
        """清空当前会话所有聊天记录（带确认）

        P3A-6: 对话框样式取令牌层(与抽屉同一套色); 危险键用令牌 error。
        """
        t = resolved_tokens()
        if not self.chat_manager.current_session:
            Toast.warning(self, "没有活跃的会话")
            return

        session = self.chat_manager.current_session
        if not allow_history_mutation(self, session.id):
            return

        msg_count = len(session.messages)

        dialog = QMessageBox(self)
        dialog.setWindowTitle("清空聊天记录")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setText("确定要清空所有聊天记录吗？")
        dialog.setInformativeText(f"当前会话共有 {msg_count} 条消息。\n此操作不可撤销！")
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        dialog.button(QMessageBox.StandardButton.Yes).setText("全部清空")
        dialog.button(QMessageBox.StandardButton.No).setText("取消")

        # #8 后半(对话框皮批次): 同 _delete_session 的改法。
        dialog.button(QMessageBox.StandardButton.Yes).setObjectName("histClearDlgYes")
        dialog.button(QMessageBox.StandardButton.No).setObjectName("histClearDlgNo")
        dialog.setObjectName("histClearDlg")
        # 标签颜色走 palette 下发(QSS color 不沿树继承, 实测), 字号由根规则
        # font-size 沿 QWidget 字体继承链下发(实测成立) —— labels 不点名不上表。
        # ⚠️ 实测坑: 给 Qt 自建 QLabel setObjectName **本身**就改变其 sizeHint
        # 度量(行高 19→13, 框高 142→130, 与样式表内容无关) ⇒ labels 必须零触碰。
        _pal = dialog.palette()
        _pal.setColor(QPalette.ColorGroup.Active, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Inactive, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        _pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(t["text_primary"]))
        for _lab in dialog.findChildren(QLabel):
            _lab.setPalette(_pal)
        dialog.setStyleSheet(f"""
            QMessageBox#histClearDlg {{
                background: {t['bg_card']};
                color: {t['text_primary']};
                font-size: {chat_font_px(13)}px;
                border: 1px solid {t['border']};
                border-radius: 12px;
            }}
            QPushButton#histClearDlgYes, QPushButton#histClearDlgNo {{
                background: {t['bg_hover']};
                color: {t['text_primary']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 8px 20px;
                min-width: 90px;
                font-size: {chat_font_px(13)}px;
            }}
            QPushButton#histClearDlgYes:hover, QPushButton#histClearDlgNo:hover {{
                border-color: {t['error']};
                color: {t['error']};
                background: {color_alpha(t['error'], 8)};
            }}
        """)

        if dialog.exec() != QMessageBox.StandardButton.Yes:
            return

        if self.chat_manager.current_session is not session:
            Toast.warning(self, "当前会话已切换，请重新确认要清空的会话")
            return
        if not allow_history_mutation(self, session.id) or not prepare_navigation(self):
            return
        # 先确认数据库清空成功，再改变内存；增量保存不会删除历史记录。
        from copy import copy
        empty = copy(session)
        empty.messages = []
        if not self.chat_manager.storage.save_session(empty, incremental=False):
            Toast.error(self, "聊天记录清空失败，原记录仍保留")
            return
        session.messages.clear()
        self.chat_view.forget_session_input(session.id)
        self.chat_view._messages_loaded = False
        self.chat_view.clear_messages()
        self.chat_view.load_messages()
        Toast.success(self, "聊天记录已清空")

    # ── 角色切换面板 ────────────────────────────────────

    # 角色完整信息（用于面板卡片）
    # ⚠️ P4-2 起这里**没有 `color` 键** —— 角色色的唯一真源是令牌层
    #   `design_tokens.resolve(角色, 模式)["primary"]`
    #   (取用口: main_window._resolve_persona_accent)。
    #   原先这四个值是旧霓虹串(#00e5ff / #00ff88 / #ff6b9d / #ffaa00), 与令牌层
    #   **不是同一组值**(银狼: 霓虹青 vs 电光蓝紫), 于是同一个角色在头部标签/数据卡
    #   上是霓虹色、在气泡/发送键上是令牌色。删键而不是留而不用: 留着就会被下一个
    #   `info.get("color")` 悄悄捡回去(门禁 test_persona_info_has_no_color_key 守着)。
    _PERSONA_INFO = {
        "银狼": {
            "role": "黑客少女",
            "style": "慵懒淡漠 · 毒舌调侃",
            "voice": "慵懒轻佻 · 175Hz",
            "mood_range": "30-60%",
            "avatar_file": "silver_wolf.png",
            "tagline": "「怎么样？别当真...」",
        },
        "凯尔希": {
            "role": "医疗专家",
            "style": "沉稳锐利 · 逻辑推理",
            "voice": "沉稳专业 · 165Hz",
            "mood_range": "0-15%",
            "avatar_file": "kelsier.png",
            "tagline": "「从专业角度看...」",
        },
        "流萤": {
            "role": "治愈艺术家",
            "style": "温柔恬静 · 细腻治愈",
            "voice": "轻柔治愈 · 185Hz",
            "mood_range": "50-80%",
            "avatar_file": "flare.png",
            "tagline": "「嗯...希望...」",
        },
        "普瑞赛斯": {
            "role": "文明终末守护者",
            "style": "沉静悲悯 · 宿命守护",
            "voice": "低缓轻柔 · 160Hz",
            "mood_range": "0-20%",
            "avatar_file": "puresis.png",
            "tagline": "「请相信...救赎...」",
        },
        # 大肥鱼（批次 5e 入库, 2026-10-25）：文案全部取自她的既有定稿 ——
        # role/style 取 PERSONA_DETAILS 与 tags, voice 取 voice.tone + edge pitch,
        # tagline 取定稿口癖（G-D2 要素）。没有 mood_range：四位姐姐的那行是
        # 陈列数据且无后端来源, 不给她编一个数。
        "大肥鱼": {
            "role": "DeepSeek 本鱼",
            "style": "贱萌鲸鱼娘 · 毒舌嘴硬",
            "voice": "甜美萝莉、气鼓鼓 · +60Hz",
            "avatar_file": "dafeiyu.png",
            "tagline": "「才不是大肥鱼...哦。」",
        },
    }
