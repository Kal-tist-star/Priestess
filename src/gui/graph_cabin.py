"""星图氛围底 + 对话玻璃柱（视觉语言 v2 / 2026-11-01 计划书 §4 批 N1）—— main_window 的 mixin。

为什么单独一个文件：main_window 有**拆分棘轮**（test_main_window_split 的
LOC 上限，只许下降）——氛围底这一整套（画布全幅 + 浮层几何 + scrim + 三档
主角切换 + 落盘 + 动画 + 状态条浮层）照 GraphCabinMixin 的既有形态收在本文件，
main_window 只留构造漏斗一行。

与旧布局 D（H: 图标栏|星图舱|对话舱）的关系：**构件一个没删，变的只是几何归属**——
画布从"左舱"升格为常驻活背景（吃满 content），图标栏/对话柱/scrim/状态条全部
浮在它上面（定调骨架：星图氛围底 + 右聊天玻璃柱，用户 2026-11-01 拍板）。

数值即规格（改前先过用户）：
· 档位 = 对话柱宽度 352/560/830px（定调 11 原文沿用），width 0.4s 缓动；
· 缓动时长登记进 test_smoke_glass 的 _SPEC_CLOCK_SITES（§2.1.1 的"生命钟
  合法档位，登记制"）—— 值钉死，变了就是改规格；
· 档位落盘走 AppConfig.graph_mode（红线 10：改→重启→还在；自由键会被
  from_dict 丢掉，所以 config.py 里加的是**定型字段**）。
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QParallelAnimationGroup, QPropertyAnimation, \
    QEasingCurve, Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .ambient_canvas import AmbientCanvas
from .starmap_window import StarmapWindow   # ⚠️ 模块层导入: 链着 QtWebEngineWidgets,
                                            # 必须先于 QApplication（批 N6 实测教训）
from .styles import apply_px_font, color_alpha, resolved_tokens

__all__ = ["GraphCabinMixin"]

# 对话柱宽度的缓动时长（定调 11 原文 0.4s）。**规格值**：动它 = 动规格，
# 门禁 _SPEC_CLOCK_SITES 钉着，先过用户。
GRAPH_CABIN_ANIM_MS = 400

# ── 氛围底几何（浮层与 content 边缘的呼吸边 / scrim 渐隐带 / 状态条浮层高） ──
AMBIENT_PAD = 10        # 浮层离 content 四缘的留白
SCRIM_FADE = 150        # scrim 从对话柱左缘向画布再探出的渐隐带宽度
STRIP_H = 26            # 状态条浮层定高


class GraphCabinMixin:
    """星图氛围底（画布吃满）+ 对话玻璃柱（三档定宽浮层）+ 三档切换器。"""

    GRAPH_MODES = ("map", "even", "chat")
    GRAPH_MODE_CABIN_W = {"map": 352, "even": 560, "chat": 830}
    GRAPH_MODE_LABELS = {"map": "星图主", "even": "均衡", "chat": "聊天主"}

    # ── 构造（main_window.__init__ 各调一次） ───────────────────────────

    def _build_graph_cabin(self, content: QWidget):
        """氛围底装配。content = 主窗内容容器（v2 起不再吃 QHBoxLayout，
        全部子件改**手动几何**：画布全幅、其余浮层）。"""
        self._ambient_root = content
        # 批 N7: 氛围底改 QPainter 自绘（零 Chromium）—— WebEngine 视图是原生
        # 窗口, 永远浮在玻璃件之上(聊天柱被吃), 且 GPU 进程崩溃会无声带走整个
        # GUI(实机两次)。深空星仪的完整交互面在独立窗(崩溃只损失那一个窗)。
        self._graph_canvas = AmbientCanvas(
            all_personas=[p.name for p in self.persona_manager.get_all_personas()],
            persona=getattr(self.chat_manager.current_session, "persona_id", None)
            or "银狼")
        self._graph_canvas.setMinimumWidth(1)     # 窄窗不许被画布撑住(0=未设置)
        self._graph_canvas.setParent(content)
        self._graph_canvas.lower()                # 氛围底 = 最底层

        # scrim：对话柱身后的渐变幕（星图→正文之间那道可读性防线，预览的 --scrim）
        self._chat_scrim = QWidget(content)
        self._chat_scrim.setObjectName("ChatScrim")
        self._chat_scrim.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)

        # 对话柱：宽度是三档主角的**唯一**执行面，玻璃底（bg_card + 双缘）浮在 scrim 上
        self._chat_cabin = QWidget()
        self._chat_cabin.setObjectName("ChatCabin")
        self._chat_cabin.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)
        _cabin_lay = QVBoxLayout(self._chat_cabin)
        _cabin_lay.setContentsMargins(0, 0, 0, 0)
        _cabin_lay.addWidget(self.chat_view)
        self._chat_cabin.setParent(content)
        # 宽度动画动的是 min/maxWidth 约束 → 每帧 Resize → eventFilter 里
        # 把柱子贴回右缘（几何与宽度同拍，不会出现"柱子变宽、位置不动"）
        self._chat_cabin.installEventFilter(self)

        # 图标栏：从 H 布局改浮层（左缘玻璃条，抽屉锚点取活几何自动跟随）
        self._sidebar.setParent(content)
        self._sidebar.raise_()

        self._mode_anim = None
        # 档位恢复（红线 10）。缺省"均衡"——首次进来最不打人的一档；存档野值
        # 在 _apply_graph_mode 里按均衡处理，别炸启动。
        self._apply_graph_mode(self.config_manager.config.graph_mode,
                               animate=False)
        self._build_status_strip()
        self._refresh_ambient_qss()

    # ── 氛围底几何 ──────────────────────────────────────────────────────

    def _apply_ambient_geometry(self):
        """全幅 + 浮层的一次重排。content Resize（含动画每帧）都会进来；
        未显示/未建齐时早退（构造期 content.rect 还是默认值，交给首次
        Resize/首个状态节拍补齐）。"""
        root = getattr(self, "_ambient_root", None)
        if root is None:
            return
        cabin = getattr(self, "_chat_cabin", None)
        scrim = getattr(self, "_chat_scrim", None)
        rail = getattr(self, "_sidebar", None)
        if cabin is None or scrim is None or rail is None:
            return
        w, h = root.width(), root.height()
        if w <= 0 or h <= 0:
            return
        self._graph_canvas.setGeometry(0, 0, w, h)
        rail_w = rail.width()
        rail.setGeometry(AMBIENT_PAD, AMBIENT_PAD,
                         rail_w, h - 2 * AMBIENT_PAD)
        cw = cabin.width()
        cx = w - cw - AMBIENT_PAD
        cabin.setGeometry(cx, AMBIENT_PAD, cw, h - 2 * AMBIENT_PAD)
        scrim.setGeometry(cx - SCRIM_FADE, AMBIENT_PAD,
                          cw + SCRIM_FADE, h - 2 * AMBIENT_PAD)
        # z 序: canvas(底) < scrim < cabin < rail —— scrim.lower() 是 N1 遗留
        # 死代码(WebEngine 原生层时代 scrim 本来就被压住没画出来), QPainter
        # 氛围底是不透明实绘, 再 lower 就把可读性防线彻底藏掉了(批 N7 实测)。
        self._graph_canvas.raise_()
        scrim.raise_()
        cabin.raise_()
        rail.raise_()
        self._place_status_strip()

    def _place_status_strip(self):
        """状态条浮层：图标栏右侧、content 底缘（预览的左下 chips 位）。"""
        strip = getattr(self, "_status_strip", None)
        root = getattr(self, "_ambient_root", None)
        if strip is None or root is None or strip.parent() is not root:
            return
        rail = self._sidebar
        x = AMBIENT_PAD + rail.width() + 8
        sw = min(strip.sizeHint().width(),
                 max(root.width() - x - AMBIENT_PAD, 60))
        strip.setGeometry(x, root.height() - STRIP_H - AMBIENT_PAD,
                          sw, STRIP_H)

    def eventFilter(self, obj, event):
        """对话柱/氛围根的 Resize → 浮层重排。宽度动画每帧都发 Resize，
        这是"柱宽变了、位置跟着贴右缘"的唯一挂点。"""
        if getattr(self, "_ambient_root", None) is not None and \
                obj in (self._ambient_root, getattr(self, "_chat_cabin", None)) \
                and event.type() == QEvent.Type.Resize:
            self._apply_ambient_geometry()
        return super().eventFilter(obj, event)

    def _refresh_ambient_qss(self):
        """氛围底三件的配色（主题/角色两个漏斗都会重下发）。"""
        if not hasattr(self, "_chat_cabin"):
            return
        t = resolved_tokens()
        r = t["radius"]
        # scrim：右实左虚的渐变幕 —— 色 = 底座 bg_start（对话柱身后那片"退底"）
        if t["mode"] == "dark":
            scrim_end = color_alpha(t["bg_start"], 0.78)
        else:
            scrim_end = color_alpha(t["bg_start"], 0.85)
        self._chat_scrim.setStyleSheet(f"""
            #ChatScrim {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 rgba(0,0,0,0), stop:1 {scrim_end});
            }}
        """)
        self._chat_cabin.setStyleSheet(f"""
            #ChatCabin {{
                background: {t["bg_card"]};
                border-top: 1px solid {t["glass_edge_top"]};
                border-left: 1px solid {t["border"]};
                border-right: 1px solid {t["border"]};
                border-bottom: 1px solid {t["glass_edge_bottom"]};
                border-radius: {r["card"]}px;
            }}
        """)
        self._refresh_status_strip_qss()

    # ── 三档切换器（挂在角色头部右缘，保留自布局 D） ─────────────────────

    def _build_graph_mode_switch(self, header_layout):
        """三档切换器：挂在角色头部右缘（deco 图左边）。

        角色头部是主窗唯一常驻的条 —— 可见性优先于归属。勾选态与配色由
        _apply_graph_mode / _refresh_graph_mode_qss 维护。
        """
        self._graph_mode_switch = QWidget()
        self._graph_mode_switch.setObjectName("GraphModeSwitch")
        _sw_lay = QHBoxLayout(self._graph_mode_switch)
        _sw_lay.setContentsMargins(0, 0, 0, 0)
        _sw_lay.setSpacing(4)
        self._graph_mode_btns = {}
        for _mode in self.GRAPH_MODES:
            _btn = QPushButton(self.GRAPH_MODE_LABELS[_mode])
            _btn.setObjectName("GraphModeBtn")
            _btn.setCheckable(True)
            _btn.setCursor(Qt.CursorShape.PointingHandCursor)
            apply_px_font(_btn, 10, "sans")
            _btn.clicked.connect(
                lambda _checked=False, m=_mode: self._set_graph_mode(m))
            _sw_lay.addWidget(_btn)
            self._graph_mode_btns[_mode] = _btn
        header_layout.addWidget(self._graph_mode_switch)
        self._refresh_graph_mode_qss()
        if getattr(self, "_graph_mode", ""):
            self._refresh_graph_mode_check()

    # ── 档位 ────────────────────────────────────────────────────────────

    def _set_graph_mode(self, mode: str):
        """点档位：动画过渡 + 落盘（红线 10 —— 改→重启→还在）。"""
        if mode not in self.GRAPH_MODE_CABIN_W:
            return
        self._apply_graph_mode(mode, animate=True)
        self.config_manager.config.graph_mode = mode
        self.config_manager.save_config()

    def _apply_graph_mode(self, mode: str, animate: bool = True):
        """执行档位（不落盘）。构造期以 animate=False 一次到位。"""
        if mode not in self.GRAPH_MODE_CABIN_W:
            mode = "even"          # 存档里的野值按均衡处理，别炸启动
        self._graph_mode = mode
        if hasattr(self, "_graph_mode_btns"):
            self._refresh_graph_mode_check()
        self._animate_cabin(self.GRAPH_MODE_CABIN_W[mode], animate)

    def _refresh_graph_mode_check(self):
        for m, btn in self._graph_mode_btns.items():
            btn.setChecked(m == self._graph_mode)

    def _refresh_graph_mode_qss(self):
        """切换器配色 —— 色全部走令牌（角色/主题两个漏斗都会重下发）。"""
        if not hasattr(self, "_graph_mode_switch"):
            return
        t = resolved_tokens()
        accent = t["primary"]
        # 圆角走目录（RADIUS.button）：字面半径会被圆角钉死门禁点名
        radius = t["radius"]["button"]
        self._graph_mode_switch.setStyleSheet(f"""
            QPushButton#GraphModeBtn {{
                background: transparent;
                border: 1px solid {color_alpha(t["border"], 90)};
                border-radius: {radius}px; padding: 3px 10px;
                color: {t["text_secondary"]};
            }}
            QPushButton#GraphModeBtn:hover {{
                border-color: {color_alpha(accent, 100)};
            }}
            QPushButton#GraphModeBtn:checked {{
                background: {color_alpha(accent, 30)};
                border-color: {color_alpha(accent, 120)};
                color: {t["text_primary"]};
            }}
        """)

    def _animate_cabin(self, target: int, animate: bool):
        """对话柱宽度到位。0.4s InOutCubic ≈ mockup 的 cubic-bezier(.4,0,.2,1)。

        动的是 min/maxWidth **约束对**（等值同动 = setFixedWidth 的动画版）；
        每帧 Resize 由 eventFilter 接住 → 柱子贴右缘 + scrim 跟宽 —— 氛围底
        版的"主角切换"演出。0.4s 这个值在 test_graph_canvas 的规格门禁里
        钉死，改它 = 改定调 11，先过用户。
        """
        cabin = self._chat_cabin
        start = cabin.width()
        if not animate or start == target or not self.isVisible():
            cabin.setFixedWidth(target)
            self._apply_ambient_geometry()
            return
        if self._mode_anim is not None:
            self._mode_anim.stop()
        # 两条约束各自显式构造（属性名写 bytes 字面量）—— 动效门禁静态认构造点,
        # 循环变量传属性名会被记成"读不出是什么动画"的哑站直接红。
        group = QParallelAnimationGroup(self)
        anim_min = QPropertyAnimation(cabin, b"minimumWidth")
        anim_min.setStartValue(start)
        anim_min.setEndValue(target)
        anim_min.setDuration(GRAPH_CABIN_ANIM_MS)
        anim_min.setEasingCurve(QEasingCurve.Type.InOutCubic)
        anim_max = QPropertyAnimation(cabin, b"maximumWidth")
        anim_max.setStartValue(start)
        anim_max.setEndValue(target)
        anim_max.setDuration(GRAPH_CABIN_ANIM_MS)
        anim_max.setEasingCurve(QEasingCurve.Type.InOutCubic)
        group.addAnimation(anim_min)
        group.addAnimation(anim_max)
        self._mode_anim = group
        group.start()

    # ── 四个漏斗（main_window 各留一行） ────────────────────────────────

    def _graph_on_persona(self, persona_name: str):
        """换角色（定调 1/3：每人一份、整图切换）+ 切换器强调色随角色。"""
        self._graph_canvas.set_persona(persona_name)
        self._refresh_graph_mode_qss()

    def _graph_on_theme(self):
        """换主题：强调色/底色在 payload 里 → 整图重推。布局确定性（kg.layout
        固定种子）→ 位置不变只换色，画面不跳。氛围底三件（scrim/柱/状态条）
        同拍重下发。"""
        self._graph_canvas.refresh()
        self._refresh_graph_mode_qss()
        self._refresh_ambient_qss()
        self._apply_ambient_geometry()

    def _graph_on_window_state(self):
        """最小化 → 全停（定调 11 ③）。浏览器自己的 document.hidden 在
        QtWebEngine 里未必触发，主程序在这里再推一次是双保险的那一足。"""
        self._graph_canvas.set_running(not self.isMinimized())

    def _open_starmap(self, btn=None):
        """rail「星图」键：打开深空星仪独立页（starmap_window, 关窗=藏）。

        批 N6: 星图除氛围底外另有专门页面（用户拍板"星图单独做个页面"）——
        页内是搜索/缩放/固定信息卡的完整观测面, 氛围底只是她的日常剪影。"""
        sm = getattr(self, "_starmap", None)
        if sm is None:
            session = self.chat_manager.current_session
            sm = self._starmap = StarmapWindow(
                personas=[p.name for p in self.persona_manager.get_all_personas()],
                persona=getattr(session, "persona_id", None) or "银狼",
                on_close=lambda: self._sync_starmap_check(False))
            sm.canvas.refresh()
        sm.show()
        sm.raise_()
        sm.activateWindow()
        self._sync_starmap_check(True)

    def _sync_starmap_check(self, checked: bool):
        btn = getattr(self, "_nav_buttons", {}).get("starmap")
        if btn is not None:
            btn.setChecked(checked)

    def _graph_on_status_tick(self):
        """随聊天生长（定调 2）：core 层没有信号可听（全仓 0 个 pyqtSignal），
        借状态节拍 3s×5 ≈ 15s 查一次库里有没有长出新记忆。grow() 自己先比
        key 集，没新东西就早退 —— 空转成本一次只读查询。首拍顺带把状态条
        浮层挂上（见 _build_status_strip 的时序注记）。"""
        if not getattr(self, "_strip_attached", True):
            self._strip_attached = True
            self._attach_status_strip()
        self._graph_tick = getattr(self, "_graph_tick", 0) + 1
        if self._graph_tick % 5 == 0 and self.isVisible():
            self._graph_canvas.grow()
            self._refresh_status_strip()

    # ── 状态条浮层（预览左下 chips 的贴面） ──────────────────────────────
    # 标签文案取自预览图（现在/心情/主动/星图/屏幕感知）—— 不是我编的 UX 文案。
    # 全部只读出口，缺源显式 "—"；每 15s 与星图生长同拍刷新。

    _STRIP_MOOD = {"calm": "平静", "happy": "愉悦", "annoyed": "烦躁",
                   "cold": "冷淡", "lonely": "寂寞"}

    def _build_status_strip(self) -> None:
        bar = QWidget()
        bar.setObjectName("StatusStrip")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 2, 12, 2)
        lay.setSpacing(6)
        self._strip_vals = {}
        for key, title in (("now", "现在"), ("mood", "心情"),
                           ("proactive", "主动"), ("graph", "星图"),
                           ("screen", "屏幕感知")):
            cap = QLabel(title)
            cap.setObjectName("StripCap")
            apply_px_font(cap, 10, "sans")
            val = QLabel("—")
            val.setObjectName("StripVal")
            apply_px_font(val, 10, "mono")
            lay.addWidget(cap)
            lay.addWidget(val)
            lay.addSpacing(10)
            self._strip_vals[key] = val
        # 不再加 stretch 收尾：浮层的宽 = sizeHint（chips 行的本宽），铺满没意义
        self._status_strip = bar
        # ⚠️ 延迟挂载：此刻 content 还没进主布局、没有真几何。挂载点不在
        # singleShot(0)（实机 qasync 那一拍不落地——离屏却正常，两套事件流的
        # 真实差异），改挂**首个状态节拍**（启动 3s 后必到），那是实机确定会
        # 跑的路径；挂上后 _place_status_strip 定位、show 亮件。
        self._strip_attached = False

    def _attach_status_strip(self) -> None:
        strip = self._status_strip
        strip.setParent(self._ambient_root)
        strip.setFixedHeight(STRIP_H)
        strip.show()
        strip.raise_()
        self._place_status_strip()
        self._refresh_status_strip()

    def _refresh_status_strip_qss(self) -> None:
        if not hasattr(self, "_status_strip"):
            return
        t = resolved_tokens()
        # 浮层 pill：底 = 半透明底座色压在星图上（bg_card 的 6.5% 白纱在氛围底
        # 上不够读），圆角走 drawer 半高；状态条不再是通栏，不需要 border-top。
        if t["mode"] == "dark":
            pill = color_alpha(t["bg_start"], 0.72)
        else:
            pill = t["bg_card"]
        self._status_strip.setStyleSheet(f"""
            #StatusStrip {{
                background: {pill};
                border: 1px solid {t["border_soft"]};
                border-radius: {STRIP_H // 2}px;
            }}
            #StatusStrip QLabel#StripCap {{ color: {t["text_hint"]};
                background: transparent; border: none; }}
            #StatusStrip QLabel#StripVal {{ color: {t["text_secondary"]};
                background: transparent; border: none; }}
            #StatusStrip QLabel#StripVal[hot="true"] {{ color: {t["primary"]}; }}
        """)

    def _refresh_status_strip(self) -> None:
        cm = self.chat_manager
        session = getattr(cm, "current_session", None)
        name = getattr(session, "persona_id", None) or "银狼"
        vals = self._strip_vals
        try:
            act = cm._get_life_sim(name).current_activity()
            vals["now"].setText((act or {}).get("text") or "闲着")
        except Exception:
            vals["now"].setText("—")
        try:
            m = cm._get_mood_engine(name).mood
            vals["mood"].setText(self._STRIP_MOOD.get(m, str(m)))
        except Exception:
            vals["mood"].setText("—")
        try:
            lp = getattr(cm._get_proactive(name), "_last_proactive", None)
            vals["proactive"].setText(
                lp.strftime("%H:%M") if lp else "还没主动过")
            # v2 主动 chip: 主动过(有时间读数)才亮角色色 —— "她会来找你"看得见
            hot = lp is not None
            if vals["proactive"].property("hot") != hot:
                vals["proactive"].setProperty("hot", hot)
                st = vals["proactive"].style()
                st.unpolish(vals["proactive"]); st.polish(vals["proactive"])
        except Exception:
            vals["proactive"].setText("—")
        try:
            vals["graph"].setText(f"{len(self._graph_canvas._current_keys)} 节点")
        except Exception:
            vals["graph"].setText("—")
        try:
            ss = getattr(cm, "screen_service", None)
            vals["screen"].setText(
                "开" if ss is not None and ss.is_running else "关")
        except Exception:
            vals["screen"].setText("—")
