# 银狼主题 · 聊天布局优化 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将聊天输入区从 ~104px 精简到 ~50px，工具栏折叠为菜单，融入银狼（星穹铁道）赛博朋克×二次元视觉风格。

**Architecture:** 修改 chat_view.py 的输入区布局（工具栏→折叠菜单 + chibi）、styles.py 的深色色盘、sw_decor.py 的装饰元素。不改变 ChatManager/API 层，纯 UI 层改动。

**Tech Stack:** PyQt5, Python 3

---

### Task 1: 更新深色主题色盘

**Files:**
- Modify: `src/gui/styles.py:57-82`

- [ ] **Step 1: 替换深色主题配色**

将 `COLORS["dark"]` 字典替换为银狼主题色：

```python
"dark": {
    "bg_primary":    "#1a1b2e",   # 深邃紫黑底
    "bg_secondary":  "#161728",   # 略深，用于输入区磨砂
    "bg_card":       "#222340",   # 卡片
    "bg_hover":      "#2a2c45",   # hover 紫灰
    "bg_input":      "#1e1f36",   # 输入框底
    "text_primary":  "#dbdee1",   # 柔和白
    "text_secondary":"#949ba4",   # 中灰
    "text_hint":     "#6d6f78",   # 暗提示
    "border":        "#2d2f45",   # 紫灰边框
    "border_glow":   "#8B5CF644", # 紫辉光边框
    "shadow":        "rgba(0,0,0,0.3)",
    "glow_violet":   "0 0 16px rgba(139,92,246,0.2)",
    "glow_cyan":     "0 0 12px rgba(6,182,212,0.15)",
    "chat_bg":       "#1a1b2e",
    "bubble_user":   "#4C3F8A",   # 紫底（渐变在代码中实现）
    "bubble_user_text": "#ffffff",
    "bubble_ai":     "#222340",
    "bubble_ai_text":"#dbdee1",
    "bubble_ai_border":"#8B5CF644",
    "input_bg":      "#1e1f36",
    "input_border":  "#2d2f45",
    "header_bg":     "#1a1b2e",
    "sidebar_bg":    "#1a1b2e",
    "divider":       "#2d2f45",
}
```

- [ ] **Step 2: 验证色盘**

```bash
python -c "from src.gui.styles import COLORS; c = COLORS['dark']; print('chat_bg:', c['chat_bg']); print('bubble_ai:', c['bubble_ai'])"
```

Expected: `chat_bg: #1a1b2e`, `bubble_ai: #222340`

- [ ] **Step 3: Commit**

```bash
git add src/gui/styles.py
git commit -m "feat: update dark theme colors for Silver Wolf aesthetic"
```

---

### Task 2: 霓虹渐变分隔线

**Files:**
- Modify: `src/gui/sw_decor.py`: 新增 `NeonDivider` 类
- Modify: `src/gui/chat_view.py:319`: 替换 `PixelDivider()` 为 `NeonDivider()`

- [ ] **Step 1: 添加 NeonDivider 类**

在 `sw_decor.py` 末尾添加：

```python
class NeonDivider(QWidget):
    """霓虹渐变分隔线 — violet→transparent→cyan"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(2)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        h = self.height()

        violet = QColor(COLORS["violet"])
        cyan = QColor(COLORS["cyan"])
        violet.setAlpha(100)
        cyan.setAlpha(100)

        gradient = QLinearGradient(0, 0, w, 0)
        gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
        gradient.setColorAt(0.15, violet)
        gradient.setColorAt(0.5, QColor(0, 0, 0, 0))
        gradient.setColorAt(0.85, cyan)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))

        p.setPen(QPen(QBrush(gradient), 1.0))
        p.drawLine(0, 1, w, 1)
        p.end()
```

- [ ] **Step 2: chat_view.py 中替换引用**

在 `chat_view.py` 第 319 行，将 `layout.addWidget(PixelDivider())` 替换为 `layout.addWidget(NeonDivider())`。

同时更新 import 行（第 15 行），将 `PixelDivider, GlitchCorner` 改为 `PixelDivider, GlitchCorner, NeonDivider`。

- [ ] **Step 3: Commit**

```bash
git add src/gui/sw_decor.py src/gui/chat_view.py
git commit -m "feat: replace pixel divider with neon gradient divider"
```

---

### Task 3: 聊天区背景像素格线

**Files:**
- Create: `src/gui/bg_grid.py`

- [ ] **Step 1: 创建背景格线 widget**

```python
"""聊天区背景像素格线 — 全息投影底纹"""
from PyQt5.QtWidgets import QWidget
from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QPainter, QColor, QPen


class BackgroundGrid(QWidget):
    """微弱像素格线 — 3-5% 透明度，全息投影感"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._color = QColor(139, 92, 246, 8)  # violet at ~3% alpha

    def set_tint(self, r, g, b, a):
        self._color = QColor(r, g, b, a)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, False)
        w, h = self.width(), self.height()
        grid_size = 32
        pen = QPen(self._color, 0.5)
        p.setPen(pen)

        # 竖线
        for x in range(0, w, grid_size):
            p.drawLine(x, 0, x, h)
        # 横线
        for y in range(0, h, grid_size):
            p.drawLine(0, y, w, y)

        # 对角线（全息感）
        diag_color = QColor(self._color)
        diag_color.setAlpha(max(2, self._color.alpha() // 2))
        p.setPen(QPen(diag_color, 0.3))
        step = grid_size * 2
        for x in range(-h, w, step):
            p.drawLine(x, 0, x + h, h)

        p.end()
```

- [ ] **Step 2: 将格线添加到聊天区**

在 `chat_view.py` 的 `init_ui` 中，`scroll_area` 创建后：

```python
# 像素格线背景
self.bg_grid = BackgroundGrid(self.scroll_area)
self.bg_grid.setGeometry(0, 0, 2000, 2000)  # 足够大
self.bg_grid.lower()  # 置底
```

在 `apply_theme` 中同步更新格线颜色。

- [ ] **Step 3: Commit**

```bash
git add src/gui/bg_grid.py src/gui/chat_view.py
git commit -m "feat: add holographic background grid to chat area"
```

---

### Task 4: 重构输入区 — 工具栏折叠菜单 + Chibi + 尺寸调整

**Files:**
- Modify: `src/gui/chat_view.py:346-454` (整个输入区构建)
- Modify: `src/gui/chat_view.py:283-456` (init_ui 多处)

这是核心改动，分步进行：

- [ ] **Step 1: 修改 input_container 布局参数**

替换 `init_ui` 中第 346-454 行（`# ── 底部输入区` 之后到 `layout.addWidget(self.input_container)` 之前）：

```python
        # ── 底部输入区 · 银狼极简磨砂底栏 ──
        self.input_container = QFrame()
        self.input_container.setObjectName("inputContainer")
        self.input_container.setStyleSheet(f"""
            QFrame#inputContainer {{
                background: rgba(22, 23, 40, 0.88);
                border-top: 1px solid rgba(139, 92, 246, 0.15);
                border-radius: 0;
            }}
        """)

        ia = QVBoxLayout(self.input_container)
        ia.setContentsMargins(8, 6, 8, 8)
        ia.setSpacing(0)

        # 单行：chibi + 折叠按钮 + 输入框 + 发送按钮
        input_row = QHBoxLayout()
        input_row.setSpacing(8)

        # ── 银狼 Chibi 头像 ──
        self.chibi_label = QLabel()
        chibi_path = str(_project_root() / "assets" / "chibi" / "silver_wolf_default.png")
        if _os1.path.exists(chibi_path):
            from PyQt5.QtGui import QPixmap
            px = QPixmap(chibi_path).scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.chibi_label.setPixmap(px)
        self.chibi_label.setFixedSize(32, 32)
        self.chibi_label.setToolTip("银狼")
        input_row.addWidget(self.chibi_label)

        # ── 折叠菜单按钮 ──
        self.tool_menu_btn = QPushButton("⋯")
        self.tool_menu_btn.setFixedSize(28, 28)
        self.tool_menu_btn.setCursor(Qt.PointingHandCursor)
        self.tool_menu_btn.setToolTip("更多功能")
        self.tool_menu_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {c['text_hint']};
                border: none; border-radius: 6px; font-size: 16px; font-weight: bold;
            }}
            QPushButton:hover {{ background: {c['bg_hover']}; color: {COLORS['violet']}; }}
        """)
        self.tool_menu_btn.clicked.connect(self._show_tool_menu)
        input_row.addWidget(self.tool_menu_btn)

        # ── 输入框 ──
        self.input_box = QTextEdit()
        self.input_box.setPlaceholderText("输入消息...")
        self.input_box.setMaximumHeight(100)
        self.input_box.setMinimumHeight(34)
        self.input_box.setAcceptRichText(False)
        self.input_box.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._style_input_box(c)
        self.input_box.keyPressEvent = self.custom_key_press_event
        input_row.addWidget(self.input_box, 1)

        # ── 发送按钮 ──
        self.send_btn = QPushButton("▶")
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedSize(38, 34)
        self.send_btn.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {COLORS['violet']}, stop:1 {COLORS['cyan']});
                color: #ffffff;
                border: none; border-radius: 8px;
                font-size: 13px; font-weight: 600;
            }}
            QPushButton:hover {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {COLORS['violet_glow']}, stop:1 {COLORS['cyan']});
            }}
            QPushButton:pressed {{
                background: {COLORS['violet_dim']};
            }}
        """)
        self.send_btn.clicked.connect(self.send_message)
        input_row.addWidget(self.send_btn)

        ia.addLayout(input_row)
        layout.addWidget(self.input_container)
```

注意：
- 需要把 `import os` 在文件顶部补充为 `import os as _os1`
- 原有的工具栏按钮变量（`self.voice_btn`, `self.call_btn`, `self.game_chat_btn`, `self.clone_toggle_btn`, `self.game_mode_button`）仍然需要在 `__init__` 中创建，但改为在折叠菜单中显示

- [ ] **Step 2: 创建折叠菜单方法**

在 `chat_view.py` 中添加 `_show_tool_menu` 方法：

```python
def _show_tool_menu(self):
    """显示工具折叠菜单"""
    from PyQt5.QtWidgets import QMenu, QWidgetAction

    menu = QMenu(self)
    menu.setObjectName("toolMenu")
    c = get_theme_colors(self.theme)
    menu.setStyleSheet(f"""
        QMenu {{
            background: {c['bg_card']};
            border: 1px solid {COLORS['violet']}33;
            border-radius: 10px;
            padding: 6px;
        }}
        QMenu::item {{
            padding: 8px 32px 8px 14px;
            border-radius: 6px;
            color: {c['text_primary']};
            font-size: 12px;
        }}
        QMenu::item:selected {{
            background: {c['bg_hover']};
            color: {COLORS['violet']};
        }}
    """)

    # 语音输入
    voice_action = menu.addAction("🎤 语音输入")
    voice_action.setCheckable(True)
    voice_action.setChecked(self.voice_btn.isChecked())
    voice_action.triggered.connect(lambda: self.voice_btn.click() if not self.voice_btn.isChecked()
                                   else self.voice_btn.toggle())

    # 通话模式
    call_action = menu.addAction("📞 通话模式")
    call_action.setCheckable(True)
    call_action.setChecked(self.call_btn.isChecked())
    call_action.triggered.connect(lambda: self.call_btn.toggle())

    # 游戏语音
    game_chat_action = menu.addAction("🎮 游戏语音")
    game_chat_action.setCheckable(True)
    game_chat_action.setChecked(self.game_chat_btn.isChecked())
    game_chat_action.triggered.connect(lambda: self.game_chat_btn.toggle())

    menu.addSeparator()

    # 播放/停止
    speak_action = menu.addAction("🔊 播放语音")
    speak_action.triggered.connect(self.on_voice_play_stop)

    # 游戏模式
    game_mode_action = menu.addAction("🎯 游戏模式")
    game_mode_action.setCheckable(True)
    game_mode_action.setChecked(self.game_mode_button.isChecked())
    game_mode_action.triggered.connect(lambda: self.game_mode_button.toggle())

    # 在按钮下方弹出
    menu.exec_(self.tool_menu_btn.mapToGlobal(
        self.tool_menu_btn.rect().bottomLeft()
    ))
```

- [ ] **Step 3: 清理 __init__ 中的旧工具栏创建**

在 `__init__` 中，保留 toolbar 按钮的创建（因为它们被其他地方引用），但将它们隐藏且不添加到任何布局。原来的工具栏按钮创建代码（约第 360-413 行）改为只创建按钮对象，不创建 `tools` 布局也不 `ia.addLayout(tools)`。

具体：在 `__init__` 的第 249-276 行区域（`self._game_chat_mode = False` 之后），添加隐藏按钮的创建：

```python
        # 工具按钮（隐藏，由折叠菜单代理点击）
        self.voice_btn = QPushButton(); self.voice_btn.setCheckable(True)
        self.voice_btn.toggled.connect(self.on_voice_toggled)
        self.call_btn = QPushButton(); self.call_btn.setCheckable(True)
        self.call_btn.toggled.connect(self.on_call_toggled)
        self.game_chat_btn = QPushButton(); self.game_chat_btn.setCheckable(True)
        self.game_chat_btn.toggled.connect(self.on_game_chat_toggled)
        self.clone_toggle_btn = QPushButton()
        self.clone_toggle_btn.clicked.connect(self.on_voice_play_stop)
        self.game_mode_button = QPushButton(); self.game_mode_button.setCheckable(True)
        self.game_mode_button.toggled.connect(self.on_game_mode_toggled)
```

这些隐藏按钮不加入任何布局，仅作为信号接收器和状态持有者。

- [ ] **Step 4: 更新 _style_input_box 的字体大小适配 34px 输入框**

修改 `_style_input_box` 中的 padding，从 `padding: 11px 16px` 改为 `padding: 8px 14px`：

```python
def _style_input_box(self, c, s=None):
    if s is None:
        s = FONTS['sizes']
    self.input_box.setStyleSheet(f"""
        QTextEdit {{
            background: {c['bg_input']};
            border: 1px solid {c['border']};
            border-radius: 10px;
            padding: 8px 14px;
            font-size: {s['base']};
            line-height: 1.5;
            color: {c['text_primary']};
            selection-background-color: {COLORS['violet']}44;
            selection-color: {c['text_primary']};
        }}
        QTextEdit:focus {{
            border-color: {COLORS['violet']};
            background: {c['bg_card']};
        }}
        QTextEdit:hover {{
            border-color: {COLORS['violet']}44;
        }}
    """)
```

- [ ] **Step 5: 更新 apply_theme 中的 input_container 样式**

在 `apply_theme` 方法中，将 `input_container.setStyleSheet` 更新为：

```python
        self.input_container.setStyleSheet(f"""
            QFrame#inputContainer {{
                background: rgba(22, 23, 40, 0.88);
                border-top: 1px solid rgba(139, 92, 246, 0.15);
                border-radius: 0;
            }}
        """)
```

- [ ] **Step 6: 添加 chibi 情绪切换方法**

```python
def set_chibi_emotion(self, emotion: str = "default"):
    """切换银狼 chibi 表情: default/happy/thinking/smug/surprised 等"""
    mapping = {
        "default": "silver_wolf_default.png",
        "happy": "silver_wolf_happy.png",
        "thinking": "silver_wolf_thinking.png",
        "smug": "silver_wolf_smug.png",
        "surprised": "silver_wolf_surprised.png",
        "neutral": "silver_wolf_neutral.png",
        "sad": "silver_wolf_sad.png",
        "angry": "silver_wolf_angry.png",
        "excited": "silver_wolf_excited.png",
        "tired": "silver_wolf_tired.png",
        "shy": "silver_wolf_shy.png",
        "scared": "silver_wolf_scared.png",
        "serious": "silver_wolf_serious.png",
        "love": "silver_wolf_love.png",
    }
    filename = mapping.get(emotion, "silver_wolf_default.png")
    path = str(_project_root() / "assets" / "chibi" / filename)
    import os as _os2
    if _os2.path.exists(path):
        from PyQt5.QtGui import QPixmap
        px = QPixmap(path).scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.chibi_label.setPixmap(px)
```

- [ ] **Step 7: Commit**

```bash
git add src/gui/chat_view.py
git commit -m "feat: restructure input area with fold menu, chibi avatar, and compact sizing"
```

---

### Task 5: 更新聊天气泡配色

**Files:**
- Modify: `src/gui/chat_view.py:198-231` (MessageBubble.init_ui 气泡样式)

- [ ] **Step 1: 用户气泡改为紫→蓝渐变**

在 `MessageBubble.init_ui` 中，用户气泡的样式从纯色改为渐变：

```python
            bubble_frame.setStyleSheet(f"""
                QFrame#userBubble {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                        stop:0 #4C3F8A, stop:1 #3B5FC0);
                    border-radius: 14px 14px 4px 14px;
                    padding: 8px 14px;
                }}
            """)
```

- [ ] **Step 2: AI 气泡使用新配色变量**

AI 气泡已经用了 `c['bubble_ai']` 和 `c['bubble_ai_border']`，Task 1 更新色盘后会自动生效。确认无需额外改动。

- [ ] **Step 3: Commit**

```bash
git add src/gui/chat_view.py
git commit -m "feat: update user bubble to violet-to-blue gradient"
```

---

### Task 6: 验证和微调

- [ ] **Step 1: 运行应用检查布局**

```bash
python main.py
```

验证要点：
- 输入区高度约 50px，比之前窄一半
- chibi 头像在输入框左侧，32px 大小
- ⋯ 按钮点击弹出菜单，5 个功能项正常切换
- 发送按钮 ▶ 正常工作
- 深色底色为紫黑 #1a1b2e
- 分隔线是霓虹渐变

- [ ] **Step 2: 修复发现的问题**

根据运行结果调整任何不对齐的地方。

- [ ] **Step 3: Commit 任何修复**

```bash
git add -A
git commit -m "fix: layout tweaks after visual review"
```
