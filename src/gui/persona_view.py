"""人设界面 - 高级质感设计"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QListWidget, QListWidgetItem, QLineEdit, QTextEdit,
    QDoubleSpinBox, QSpinBox, QPushButton, QGroupBox,
    QLabel, QScrollArea, QFrame, QMessageBox, QInputDialog,
    QSplitter, QComboBox, QSizePolicy, QGraphicsDropShadowEffect
)
from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QFont, QColor, QPainter, QPainterPath
from PyQt5.QtWidgets import QGraphicsDropShadowEffect

from ..models.persona import Persona
from .styles import (
    COLORS, FONTS, get_theme_colors, theme, mono_font, sans_font,
    get_neon_button_style, get_glass_input_style, get_scrollable_style,
)


class PersonaCard(QFrame):
    """人设卡片按钮"""

    clicked = pyqtSignal(str)

    def __init__(self, name, desc="", is_default=False, selected=False, theme="dark"):
        super().__init__()
        self.persona_name = name
        self._selected = selected
        self.is_default = is_default
        c = get_theme_colors(theme)

        self.setObjectName("personaCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(72)

        border_color = COLORS['violet_glow'] if selected else c['border']
        bg = c['bg_hover'] if selected else c['bg_card']
        self.setStyleSheet(f"""
            QFrame#personaCard {{
                background: {bg};
                border: 1px solid {border_color};
                border-radius: 10px;
                padding: 12px 16px;
                margin: 2px 0;
            }}
            QFrame#personaCard:hover {{
                border-color: {COLORS['violet_glow']};
                background: {c['bg_hover'] if not selected else c['bg_hover']};
            }}
        """)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        # 头像圈（优先加载人设专属头像图片）
        avatar = QLabel()
        avatar.setFixedSize(40, 40)
        avatar.setAlignment(Qt.AlignCenter)
        avatar_path = self._get_avatar_path(name)
        if avatar_path:
            from PyQt5.QtGui import QPixmap
            px = QPixmap(avatar_path)
            if not px.isNull():
                px = px.scaled(40, 40, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                avatar.setPixmap(px)
                avatar.setStyleSheet("border-radius: 20px;")
            else:
                self._set_text_avatar(avatar, name)
        else:
            self._set_text_avatar(avatar, name)

        # 文字
        text_col = QVBoxLayout()
        text_col.setSpacing(2)

        name_label = QLabel(name)
        name_label.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['base']};
            font-weight: {FONTS()['weights']['semibold']};
            color: {c['text_primary']};
            background: transparent;
        """)

        desc_label = QLabel(desc if desc else ("默认人设" if is_default else "自定义人设"))
        desc_label.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['xs']};
            color: {c['text_hint']};
            background: transparent;
        """)

        text_col.addWidget(name_label)
        text_col.addWidget(desc_label)

        layout.addWidget(avatar)
        layout.addLayout(text_col, 1)

        if is_default:
            badge = QLabel("默认")
            badge.setFixedSize(36, 20)
            badge.setAlignment(Qt.AlignCenter)
            badge.setStyleSheet(f"""
                background: {c['bg_hover']};
                color: {COLORS['violet']};
                border-radius: 10px;
                font-size: 10px;
                font-weight: bold;
            """)
            layout.addWidget(badge, 0, Qt.AlignRight | Qt.AlignVCenter)

    @staticmethod
    def _get_avatar_path(name: str):
        """获取人设头像路径"""
        filename_map = {
            "普瑞赛斯": "puresis.png",
            "凯尔希": "kelsier.png",
            "银狼": "silver_wolf.png",
            "流萤": "flare.png",
        }
        filename = filename_map.get(name)
        if not filename:
            return None
        from ..utils.path_utils import project_root
        import os
        path = str(project_root() / "assets" / "avatars" / filename)
        return path if os.path.exists(path) else None

    def _set_text_avatar(self, avatar_label, name):
        """文字回退头像"""
        avatar_label.setText(name[0])
        avatar_label.setStyleSheet("""
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #A78BFA, stop:1 #7C3AED);
            color: white;
            border-radius: 20px;
            font-size: 15px;
            font-weight: 600;
        """)

    def mousePressEvent(self, event):
        self.clicked.emit(self.persona_name)
        super().mousePressEvent(event)


class PersonaView(QWidget):
    """人设管理视图 - 高级设计"""

    persona_selected = pyqtSignal(str)
    persona_updated = pyqtSignal()

    def __init__(self, persona_manager, theme="dark"):
        super().__init__()
        self.persona_manager = persona_manager
        self.current_persona = None
        self.persona_cards = []
        self.theme = theme
        self.init_ui()

    @property
    def _c(self):
        return get_theme_colors(self.theme)

    def init_ui(self):
        """初始化UI"""
        c = self._c
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # 顶部标题 — 深色融入
        header = QFrame()
        header.setObjectName("personaHeader")
        header.setFixedHeight(40)
        header.setStyleSheet(f"background: {c['chat_bg']}; border: none;")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 0, 20, 0)

        title = QLabel("人设管理")
        title.setStyleSheet(f"""
            font-size: {FONTS()['sizes']['h2']};
            font-weight: {FONTS()['weights']['bold']};
            color: {c['text_primary']};
            background: transparent;
        """)
        header_layout.addWidget(title)
        header_layout.addStretch()

        # 搜索框
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("搜索人设...")
        self.search_input.setFixedWidth(200)
        self.search_input.setStyleSheet(f"""
            QLineEdit {{
                background: {c['bg_input']};
                border: 1px solid {c['input_border']};
                border-radius: 8px;
                padding: 6px 12px;
                font-size: {FONTS()['sizes']['sm']};
                color: {c['text_primary']};
            }}
            QLineEdit:focus {{
                border-color: {COLORS['violet']};
            }}
        """)
        self.search_input.textChanged.connect(self.filter_personas)
        header_layout.addWidget(self.search_input)

        layout.addWidget(header)

        # 主内容
        content = QHBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setStyleSheet(f"QSplitter::handle {{ background: {c['border']}; }}")

        # --- 左侧：人设列表 ---
        left = QFrame()
        left.setObjectName("personaLeft")
        left.setStyleSheet(f"background: {c['bg_primary']};")
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(12, 12, 12, 12)
        left_layout.setSpacing(6)

        # 人设卡片列表
        self.persona_scroll = QScrollArea()
        self.persona_scroll.setWidgetResizable(True)
        self.persona_scroll.setFrameShape(QFrame.NoFrame)
        self.persona_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.persona_scroll.setStyleSheet("""
            QScrollArea { border: none; background: transparent; }
            QScrollArea > QWidget > QWidget { background: transparent; }
            QScrollArea > QWidget { background: transparent; }
        """)

        self.persona_container = QWidget()
        self.persona_container.setStyleSheet("background: transparent;")
        self.persona_list_layout = QVBoxLayout(self.persona_container)
        self.persona_list_layout.setContentsMargins(0, 0, 0, 0)
        self.persona_list_layout.setSpacing(4)
        self.persona_list_layout.addStretch()
        self.persona_scroll.setWidget(self.persona_container)
        left_layout.addWidget(self.persona_scroll, 1)

        # 操作按钮
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        for txt, handler, style in [
            ("+ 新建", self.new_persona, get_neon_button_style("primary")),
            ("复制", self.duplicate_persona, get_neon_button_style("secondary")),
            ("删除", self.delete_persona, get_neon_button_style("danger")),
        ]:
            btn = QPushButton(txt)
            btn.clicked.connect(handler)
            btn.setStyleSheet(style)
            btn.setCursor(Qt.PointingHandCursor)
            btn_row.addWidget(btn)

        left_layout.addLayout(btn_row)
        splitter.addWidget(left)

        # --- 右侧：编辑器 ---
        right = QScrollArea()
        right.setWidgetResizable(True)
        right.setFrameShape(QFrame.NoFrame)
        right.setObjectName("personaRight")
        right.setStyleSheet(f"""
            QScrollArea {{
                border: none;
                background: {c['bg_primary']};
            }}
            QScrollArea > QWidget > QWidget {{
                background: transparent;
            }}
            QScrollArea > QWidget {{
                background: transparent;
            }}
            QScrollBar:vertical {{
                background: transparent; width: 6px;
            }}
            QScrollBar::handle:vertical {{
                background: {c['border']}; border-radius: 3px; min-height: 30px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0;
            }}
        """)

        self.editor = QWidget()
        self.editor.setStyleSheet(f"background: {c['bg_primary']};")
        self.editor_layout = QVBoxLayout(self.editor)
        self.editor_layout.setContentsMargins(20, 16, 20, 20)
        self.editor_layout.setSpacing(12)

        # 编辑区域 (以卡片形式)
        self._build_editor()

        right.setWidget(self.editor)
        splitter.addWidget(right)
        left.setMinimumWidth(200)
        right.setMinimumWidth(260)
        splitter.setSizes([240, 460])

        content.addWidget(splitter)
        layout.addLayout(content)

        # 加载数据
        self.load_personas()
        self.set_editor_enabled(False)

    def _card(self, title):
        """创建设置卡片"""
        c = self._c
        card = QFrame()
        card.setObjectName("editCard")
        card.setStyleSheet(f"""
            QFrame#editCard {{
                background: {c['bg_card']};
                border: 1px solid {c['border']};
                border-radius: 12px;
                padding: 16px 20px;
            }}
        """)
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(20)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 40))
        card.setGraphicsEffect(shadow)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(12)
        if title:
            tl = QLabel(title)
            tl.setStyleSheet(f"""
                font-size: {FONTS()['sizes']['md']};
                font-weight: {FONTS()['weights']['bold']};
                color: {c['text_primary']};
                background: transparent;
            """)
            cl.addWidget(tl)
        return card, cl

    def _input_style(self):
        return get_glass_input_style()

    def _build_editor(self):
        """构建编辑器内容"""
        input_style = self._input_style()

        # 基本信息
        card, cl = self._card("基本信息")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("人设名称")
        self.name_input.setStyleSheet(input_style)
        cl.addWidget(QLabel("名称"))
        cl.addWidget(self.name_input)

        self.description_input = QLineEdit()
        self.description_input.setPlaceholderText("简短的描述")
        self.description_input.setStyleSheet(input_style)
        cl.addWidget(QLabel("描述"))
        cl.addWidget(self.description_input)
        self.editor_layout.addWidget(card)

        # 系统提示词
        card, cl = self._card("系统提示词")
        self.template_combo = QComboBox()
        self.template_combo.addItems(["自定义", "普瑞赛斯", "凯尔希", "银狼", "流萤"])
        self.template_combo.currentTextChanged.connect(self.apply_template)
        self.template_combo.setStyleSheet(input_style)
        cl.addWidget(QLabel("从模板加载"))
        cl.addWidget(self.template_combo)

        self.prompt_edit = QTextEdit()
        self.prompt_edit.setPlaceholderText("输入系统提示词，定义AI角色的行为和性格...")
        self.prompt_edit.setMinimumHeight(160)
        self.prompt_edit.setStyleSheet(input_style)
        cl.addWidget(self.prompt_edit)
        self.editor_layout.addWidget(card)

        # 参数 — 标签在上，输入框在下，节省横向空间
        card, cl = self._card("参数")

        lbl_temp = QLabel("温度")
        lbl_temp.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {self._c['text_hint']}; background: transparent;")
        cl.addWidget(lbl_temp)
        self.temperature_spin = QDoubleSpinBox()
        self.temperature_spin.setRange(0.0, 2.0); self.temperature_spin.setSingleStep(0.1)
        self.temperature_spin.setValue(0.85); self.temperature_spin.setStyleSheet(input_style)
        cl.addWidget(self.temperature_spin)

        lbl_tok = QLabel("最大Token")
        lbl_tok.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {self._c['text_hint']}; background: transparent; margin-top: 10px;")
        cl.addWidget(lbl_tok)
        self.max_tokens_spin = QSpinBox()
        self.max_tokens_spin.setRange(100, 4000); self.max_tokens_spin.setSingleStep(100)
        self.max_tokens_spin.setValue(1000); self.max_tokens_spin.setStyleSheet(input_style)
        cl.addWidget(self.max_tokens_spin)

        lbl_gt = QLabel("游戏模式Token")
        lbl_gt.setStyleSheet(f"font-size: {FONTS()['sizes']['xs']}; color: {self._c['text_hint']}; background: transparent; margin-top: 10px;")
        cl.addWidget(lbl_gt)
        self.game_tokens_spin = QSpinBox()
        self.game_tokens_spin.setRange(50, 1000); self.game_tokens_spin.setSingleStep(50)
        self.game_tokens_spin.setValue(200); self.game_tokens_spin.setStyleSheet(input_style)
        cl.addWidget(self.game_tokens_spin)

        self.editor_layout.addWidget(card)

        # 标签
        card, cl = self._card("标签")
        self.tags_input = QLineEdit()
        self.tags_input.setPlaceholderText("用逗号分隔，如: 游戏, 陪伴, 策略")
        self.tags_input.setStyleSheet(input_style)
        cl.addWidget(self.tags_input)
        self.editor_layout.addWidget(card)

        # 预览
        card, cl = self._card("预览")
        self.preview_label = QLabel("选择一个人设查看预览")
        self.preview_label.setWordWrap(True)
        self.preview_label.setMinimumHeight(80)
        c = self._c
        self.preview_label.setStyleSheet(f"""
            QLabel {{
                background: {c['chat_bg']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 12px;
                font-size: {FONTS()['sizes']['xs']};
                color: {c['text_secondary']};
            }}
        """)
        cl.addWidget(self.preview_label)
        self.editor_layout.addWidget(card)

        # 保存按钮
        self.save_button = QPushButton("保存人设")
        self.save_button.setFixedHeight(44)
        self.save_button.setStyleSheet(get_neon_button_style("primary"))
        self.save_button.clicked.connect(self.save_persona)
        self.editor_layout.addWidget(self.save_button)

        self.editor_layout.addStretch()

    def apply_theme(self, theme_name):
        """切换主题"""
        self.theme = theme_name
        c = self._c

        # 重建人设卡片
        self.load_personas()

        # 重新应用编辑器输入控件样式
        input_style = self._input_style()
        for w in [self.name_input, self.description_input, self.search_input,
                  self.prompt_edit, self.template_combo, self.temperature_spin,
                  self.max_tokens_spin, self.game_tokens_spin, self.tags_input]:
            if w:
                w.setStyleSheet(input_style)

        # 预览标签
        c = self._c
        if self.preview_label:
            self.preview_label.setStyleSheet(f"""
                QLabel {{
                    background: {c['chat_bg']};
                    border: 1px solid {c['border']};
                    border-radius: 8px;
                    padding: 12px;
                    font-size: {FONTS()['sizes']['xs']};
                    color: {c['text_secondary']};
                }}
            """)

        # 保存按钮
        if self.save_button:
            self.save_button.setStyleSheet(f"""
                QPushButton {{
                    background: {COLORS['violet']};
                    color: white; border: none; border-radius: 10px;
                    font-size: {FONTS()['sizes']['base']};
                    font-weight: {FONTS()['weights']['semibold']};
                }}
                QPushButton:hover {{ background: {COLORS['violet']}; }}
                QPushButton:disabled {{ background: {c['bg_hover']}; color: {c['text_hint']}; }}
            """)

        # 编辑器卡片
        for card in self.findChildren(QFrame, "editCard"):
            card.setStyleSheet(f"""
                QFrame#editCard {{
                    background: {c['bg_card']};
                    border: 1px solid {c['border']};
                    border-radius: 12px;
                    padding: 16px 20px;
                }}
            """)

        # 所有滚动区域
        for child in self.findChildren(QScrollArea):
            child.setStyleSheet(f"""
                QScrollArea {{
                    border: none;
                    background: {c['bg_primary']};
                }}
                QScrollArea > QWidget > QWidget {{
                    background: transparent;
                }}
                QScrollArea > QWidget {{
                    background: transparent;
                }}
                QScrollBar:vertical {{
                    background: transparent; width: 6px;
                }}
                QScrollBar::handle:vertical {{
                    background: {c['border']}; border-radius: 3px; min-height: 30px;
                }}
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                    height: 0;
                }}
            """)
            if child.widget():
                child.widget().setStyleSheet("background: transparent;")

        # 左侧面板
        left_panel = self.findChild(QFrame, "personaLeft")
        if left_panel:
            left_panel.setStyleSheet(f"background: {c['bg_primary']};")

        # 右面板编辑器背景
        if self.editor:
            self.editor.setStyleSheet(f"background: {c['bg_primary']};")

        # 分割器
        for spl in self.findChildren(QSplitter):
            spl.setStyleSheet(f"QSplitter::handle {{ background: {c['border']}; }}")

        # 页头
        header = self.findChild(QFrame, "personaHeader")
        if header:
            header.setStyleSheet(f"""
                QFrame#personaHeader {{
                    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                        stop:0 {c['header_bg']}, stop:1 {c['bg_secondary']});
                    border-bottom: 1px solid {c['border']};
                }}
            """)

    def load_personas(self):
        """加载人设列表"""
        # 清除旧卡片
        while self.persona_list_layout.count():
            item = self.persona_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        self.persona_cards = []
        personas = self.persona_manager.get_all_personas()

        for persona in personas:
            card = PersonaCard(
                persona.name,
                persona.description,
                persona.is_default,
                selected=(self.current_persona and self.current_persona.name == persona.name),
                theme=self.theme
            )
            card.clicked.connect(self.on_card_clicked)
            self.persona_list_layout.addWidget(card)
            self.persona_cards.append(card)

        self.persona_list_layout.addStretch()

    def filter_personas(self, text):
        """过滤人设"""
        for card in self.persona_cards:
            card.setVisible(text.lower() in card.persona_name.lower() if text else True)

    def on_card_clicked(self, name):
        """卡片点击"""
        persona = self.persona_manager.get_persona(name)
        if persona:
            self.current_persona = persona
            self.load_persona_data(persona)
            self.set_editor_enabled(not persona.is_default)
            self.persona_selected.emit(name)
            # 刷新高亮
            self.load_personas()

    def load_persona_data(self, persona):
        """加载人设数据"""
        self.name_input.setText(persona.name)
        self.description_input.setText(persona.description)
        self.prompt_edit.setText(persona.system_prompt)
        self.temperature_spin.setValue(persona.temperature)
        self.max_tokens_spin.setValue(persona.max_tokens)
        self.game_tokens_spin.setValue(persona.game_mode_max_tokens)
        self.tags_input.setText(", ".join(persona.tags))
        self.update_preview(persona)

        # 模板选择（阻塞信号，避免触发 apply_template 导致崩溃）
        known = ["普瑞赛斯", "凯尔希", "银狼", "流萤"]
        self.template_combo.blockSignals(True)
        self.template_combo.setCurrentText(persona.name if persona.name in known else "自定义")
        self.template_combo.blockSignals(False)

    def update_preview(self, persona):
        """更新预览"""
        self.preview_label.setText(
            f"【{persona.name}】{persona.description}\n\n"
            f"温度: {persona.temperature} | 最大Token: {persona.max_tokens}\n"
            f"提示词: {persona.system_prompt[:150]}..."
        )

    def set_editor_enabled(self, enabled):
        """启用/禁用编辑器"""
        for w in [self.name_input, self.description_input, self.prompt_edit,
                  self.temperature_spin, self.max_tokens_spin, self.game_tokens_spin,
                  self.tags_input, self.save_button, self.template_combo]:
            w.setEnabled(enabled)

        if not enabled and self.current_persona:
            self.preview_label.setText(f"提示: 默认人设「{self.current_persona.name}」不可编辑，可复制后修改")

    def new_persona(self):
        """新建人设"""
        name, ok = QInputDialog.getText(self, "新建人设", "请输入名称:", text="")
        if ok and name.strip():
            if name in self.persona_manager.get_persona_names():
                QMessageBox.warning(self, "警告", f"人设「{name}」已存在！")
                return
            p = Persona(name=name, description="新人设", system_prompt="你是一个有帮助的AI助手。",
                        temperature=0.7, max_tokens=1000, game_mode_max_tokens=200, tags=["自定义"])
            if self.persona_manager.add_persona(p):
                self.current_persona = p
                self.load_personas()
                self.load_persona_data(p)
                self.set_editor_enabled(True)
                self.persona_updated.emit()

    def delete_persona(self):
        """删除人设"""
        if not self.current_persona:
            return
        if self.current_persona.is_default:
            QMessageBox.warning(self, "警告", "默认人设不能删除！")
            return
        reply = QMessageBox.question(self, "确认", f"删除「{self.current_persona.name}」？",
                                     QMessageBox.Yes | QMessageBox.No)
        if reply == QMessageBox.Yes:
            if self.persona_manager.delete_persona(self.current_persona.name):
                self.current_persona = None
                self.load_personas()
                self.clear_editor()
                self.persona_updated.emit()

    def duplicate_persona(self):
        """复制人设"""
        if not self.current_persona:
            return
        name, ok = QInputDialog.getText(self, "复制人设", "请输入新名称:",
                                        text=f"{self.current_persona.name}_副本")
        if ok and name.strip():
            if name in self.persona_manager.get_persona_names():
                QMessageBox.warning(self, "警告", f"人设「{name}」已存在！")
                return
            p = Persona(name=name, description=self.current_persona.description,
                        system_prompt=self.current_persona.system_prompt,
                        temperature=self.current_persona.temperature,
                        max_tokens=self.current_persona.max_tokens,
                        game_mode_max_tokens=self.current_persona.game_mode_max_tokens,
                        tags=self.current_persona.tags.copy())
            if self.persona_manager.add_persona(p):
                self.current_persona = p
                self.load_personas()
                self.load_persona_data(p)
                self.set_editor_enabled(True)
                self.persona_updated.emit()

    def save_persona(self):
        """保存人设"""
        if not self.current_persona or self.current_persona.is_default:
            return
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "警告", "名称不能为空！")
            return
        system_prompt = self.prompt_edit.toPlainText().strip()
        if not system_prompt:
            QMessageBox.warning(self, "警告", "提示词不能为空！")
            return
        if name != self.current_persona.name and name in self.persona_manager.get_persona_names():
            QMessageBox.warning(self, "警告", f"人设「{name}」已存在！")
            return

        updated = Persona(
            name=name,
            description=self.description_input.text().strip(),
            system_prompt=system_prompt,
            temperature=self.temperature_spin.value(),
            max_tokens=self.max_tokens_spin.value(),
            game_mode_max_tokens=self.game_tokens_spin.value(),
            call_mode_max_tokens=getattr(self.current_persona, 'call_mode_max_tokens', 300),
            tags=[t.strip() for t in self.tags_input.text().split(",") if t.strip()]
        )
        if self.persona_manager.update_persona(self.current_persona.name, updated):
            self.current_persona = updated
            self.load_personas()
            self.load_persona_data(updated)
            QMessageBox.information(self, "成功", "人设已保存！")
            self.persona_updated.emit()

    def apply_template(self, template_name):
        """应用模板"""
        if template_name == "自定义" or not self.current_persona:
            return
        template = self.persona_manager.get_persona(template_name)
        if template:
            self.prompt_edit.setText(template.system_prompt)
            self.temperature_spin.setValue(template.temperature)
            self.max_tokens_spin.setValue(template.max_tokens)
            self.game_tokens_spin.setValue(template.game_mode_max_tokens)
            self.tags_input.setText(", ".join(template.tags))
            self.update_preview(template)

    def clear_editor(self):
        """清空编辑器"""
        self.name_input.clear()
        self.description_input.clear()
        self.prompt_edit.clear()
        self.temperature_spin.setValue(0.7)
        self.max_tokens_spin.setValue(1000)
        self.game_tokens_spin.setValue(200)
        self.tags_input.clear()
        self.preview_label.clear()
        self.template_combo.setCurrentText("自定义")
        self.set_editor_enabled(False)
