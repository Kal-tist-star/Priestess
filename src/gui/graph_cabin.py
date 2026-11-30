"""内容区骨架（视觉语言 v3「台面」）—— main_window 的 mixin。

v3 把 v2 的「星图氛围底 + 浮层对话柱 + 三档主角」整套手写几何删掉，换成
标准两栏布局：

    content ┌─ Rail 56px ─┬─ 主区(chat_view) stretch ─┐

没有画布铺底、没有 setGeometry、没有 scrim、没有档位动画 —— `QHBoxLayout`
就是布局本身。星图仍在，但它是**独立窗口**（`starmap_window`），不再当背景。

保留的对外入口（main_window / memory_page_host / preview 仍在调，名字不动）：
    _build_graph_cabin / _apply_ambient_geometry / _refresh_ambient_qss
    _graph_on_persona / _graph_on_theme / _graph_on_window_state / _graph_on_status_tick
    _build_graph_mode_switch（v3 无档位，空实现）
    _open_starmap / _sync_starmap_check
    _build_status_strip / _attach_status_strip / _refresh_status_strip
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

# ⚠️ 这条不是给本模块用的：它把 QtWebEngineWidgets 拽进进程，而 WebEngine 必须在
# QApplication 建起来**之前**完成初始化（批 N6 实测：晚加载时 GraphCanvas 首帧黑屏）。
# v3 之后星图不再单开窗口（starmap_window 已退役），但这条预加载仍然必须留着 ——
# 「记忆」页的 GraphCanvas 走的是同一个 WebEngine。
try:
    import PyQt6.QtWebEngineWidgets as _webengine_preload
except ImportError:  # 没装 WebEngine 时星图页会退回空画布，其余界面不受影响
    _webengine_preload = None
_ = _webengine_preload
from .styles import apply_px_font, resolved_tokens

__all__ = ["GraphCabinMixin"]

# 状态条定高（贴在角色头部右缘的一行只读小字）
STRIP_H = 24


class _NullCanvas(QWidget):
    """v3 没有氛围画布。留同名替身，让 memory_page_host 的按名遍历不必分支。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_keys = ()
        self.setVisible(False)
        self.setFixedSize(0, 0)

    def set_persona(self, *_a, **_k):
        pass

    def refresh(self):
        pass

    def set_running(self, *_a, **_k):
        pass

    def grow(self):
        pass

    def set_focus_height(self, *_a, **_k):
        pass


class GraphCabinMixin:
    """两栏内容骨架（Rail + 主区）+ 状态条 + 星图独立窗入口。"""

    GRAPH_MODES = ("map", "even", "chat")
    GRAPH_MODE_CABIN_H = {"map": 320, "even": 450, "chat": 620}
    GRAPH_MODE_LABELS = {"map": "星图主", "even": "均衡", "chat": "聊天主"}

    # ── 构造（main_window.__init__ 各调一次） ───────────────────────────

    def _build_graph_cabin(self, content: QWidget):
        """装配两栏：Rail 左、主区右。content 由 main_window 交给布局。"""
        self._ambient_root = content

        root = QHBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 左：图标栏（通高）
        self._sidebar.setParent(content)
        root.addWidget(self._sidebar, 0)

        # 右：主区 = 聊天视图。它就是"对话柱"，但不再浮在别的东西上。
        self._chat_cabin = QWidget()
        self._chat_cabin.setObjectName("ChatCabin")
        self._chat_cabin.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        cabin_lay = QVBoxLayout(self._chat_cabin)
        cabin_lay.setContentsMargins(0, 0, 0, 0)
        cabin_lay.setSpacing(0)
        cabin_lay.addWidget(self.chat_view, 1)
        root.addWidget(self._chat_cabin, 1)

        self._chat_cabin.installEventFilter(self)

        # 兼容替身：这两件 v3 不画，但 memory_page_host 与状态条刷新按名取用。
        self._graph_canvas = _NullCanvas(content)
        self._chat_scrim = QWidget(content)
        self._chat_scrim.setObjectName("ChatScrim")
        self._chat_scrim.setVisible(False)
        self._chat_scrim.setFixedSize(0, 0)

        self._apply_graph_mode(self.config_manager.config.graph_mode, animate=False)
        self._build_status_strip()
        self._refresh_ambient_qss()
        self._apply_ambient_geometry()

    # ── 几何（布局接管后只剩两件事：气泡限宽、空态定位） ─────────────────

    def _apply_ambient_geometry(self):
        root = getattr(self, "_ambient_root", None)
        cabin = getattr(self, "_chat_cabin", None)
        if root is None or cabin is None:
            return
        w = cabin.width()
        if w <= 0:
            return
        cv = getattr(self, "chat_view", None)
        if cv is not None and hasattr(cv, "set_available_width"):
            cv.set_available_width(w)
        self._place_empty_hint()

    def _place_empty_hint(self):
        cabin = getattr(self, "_chat_cabin", None)
        cv = getattr(self, "chat_view", None)
        if cabin is None:
            return
        hint = getattr(self, "_empty_hint", None)
        if hint is None:
            hint = QLabel("……来了。\n\n说点什么吧，我在这儿。", cabin)
            hint.setObjectName("EmptyHint")
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            apply_px_font(hint, 15, "sans")
            self._empty_hint = hint
        ic = getattr(cv, "input_container", None) if cv is not None else None
        ic_h = ic.height() if ic is not None and ic.height() > 0 else 96
        hint.setGeometry(0, 0, cabin.width(), max(cabin.height() - ic_h, 40))
        hint.raise_()
        hint.setVisible(self._messages_empty())
        # 空态提示原先只在 3 秒一次的状态心跳里翻身 —— 第一条消息进来之后
        # 它还要压在对话上最多 3 秒（v3 首张截图里那行"说点什么吧"就骑在
        # 第三条消息上）。装一个 200ms 的只读自检，代价是一次 count()。
        if not hasattr(self, "_empty_timer"):
            from PyQt6.QtCore import QTimer
            self._empty_timer = QTimer(self)
            self._empty_timer.setInterval(200)
            self._empty_timer.timeout.connect(self._sync_empty_hint)
            self._empty_timer.start()

    def _sync_empty_hint(self):
        hint = getattr(self, "_empty_hint", None)
        if hint is not None:
            hint.setVisible(self._messages_empty())

    def _messages_empty(self) -> bool:
        """消息区只有末尾那条 addStretch 时 = 一条消息都没有。"""
        cv = getattr(self, "chat_view", None)
        lay = getattr(cv, "msg_layout", None)
        if lay is None:
            return False
        return lay.count() <= 1

    def eventFilter(self, obj, event):
        if obj is getattr(self, "_chat_cabin", None) and \
                event.type() == QEvent.Type.Resize:
            self._apply_ambient_geometry()
        return super().eventFilter(obj, event)

    def _refresh_ambient_qss(self):
        """主区底色（主题/角色两个漏斗都会重下发）。"""
        cabin = getattr(self, "_chat_cabin", None)
        if cabin is None:
            return
        t = resolved_tokens()
        cabin.setStyleSheet(f"""
            #ChatCabin {{
                background: {t['bg_start']};
                border: none;
            }}
            #EmptyHint {{
                color: {t['text_hint']};
                background: transparent;
                border: none;
            }}
        """)
        self._refresh_status_strip_qss()
        # 挂载不要等到 3s 心跳的第一次 tick —— 那样"打开就看不到状态"，
        # 截图/首屏也一样（_quiesce 会停掉所有 QTimer）。
        if not getattr(self, "_strip_attached", False):
            self._attach_status_strip()

    # ── 档位（v3 无档位：保留 API，不执行几何） ──────────────────────────

    def _build_graph_mode_switch(self, header_layout):
        """v3 取消「星图主/均衡/聊天主」—— 布局不再按星图占比分配。空实现。"""
        return None

    def _set_graph_mode(self, mode: str):
        if mode not in self.GRAPH_MODE_CABIN_H:
            return
        self._apply_graph_mode(mode, animate=False)
        self.config_manager.config.graph_mode = mode
        self.config_manager.save_config()

    def _apply_graph_mode(self, mode: str, animate: bool = True):
        if mode not in self.GRAPH_MODE_CABIN_H:
            mode = "even"
        self._graph_mode = mode

    def _refresh_graph_mode_check(self):
        pass

    def _refresh_graph_mode_qss(self):
        pass

    def _animate_cabin(self, target: int, animate: bool):
        pass

    # ── 四个漏斗（main_window 各留一行） ────────────────────────────────

    def _graph_on_persona(self, persona_name: str):
        self._refresh_ambient_qss()
        if getattr(self, "_memory_open", False):
            self._sync_memory_page()

    def _graph_on_theme(self):
        self._refresh_ambient_qss()
        self._apply_ambient_geometry()
        if getattr(self, "_memory_open", False):
            self._sync_memory_page()

    def _graph_on_window_state(self):
        pass

    def _open_starmap(self, btn=None):
        """星图入口 —— v3 起不再单开窗口。

        以前这里 new 一个 `StarmapWindow`：同一份 knowledge_graph、同一个
        GraphCanvas，却和「记忆」页分成两个窗口两个入口（一个弹窗、一个整页），
        用户看到的是"同一张图有两个门"。现在统一走主区整页 —— 数据抽屉里的
        「关系星图…」按钮与 rail 的记忆键指向同一处。

        `_sync_starmap_check` 保留成空转：外部的勾选态现在由 rail 统一管。
        """
        on_memory = getattr(self, "_on_nav_memory", None)
        if callable(on_memory):
            on_memory(None)

    def _sync_starmap_check(self, checked: bool):
        """v3: rail 里已经没有独立的星图键了，勾选态由 _reset_nav_except 统一管。"""
        return

    def _graph_on_status_tick(self):
        """状态条与空态都跟着消息条数走（3s 节拍，无画布生长）。"""
        if not getattr(self, "_strip_attached", True):
            self._strip_attached = True
            self._attach_status_strip()
        self._graph_tick = getattr(self, "_graph_tick", 0) + 1
        hint = getattr(self, "_empty_hint", None)
        if hint is not None:
            hint.setVisible(self._messages_empty())
        if self._graph_tick % 5 == 0 and self.isVisible():
            self._refresh_status_strip()

    # ── 状态条：贴角色头部右缘的一行只读小字 ────────────────────────────

    _STRIP_MOOD = {"calm": "平静", "happy": "愉悦", "annoyed": "烦躁",
                   "cold": "冷淡", "lonely": "寂寞"}

    def _build_status_strip(self) -> None:
        bar = QWidget()
        bar.setObjectName("StatusStrip")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar.setFixedHeight(STRIP_H)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._strip_vals = {}
        for key, title in (("now", "现在"), ("mood", "心情"),
                           ("proactive", "主动"), ("screen", "屏幕")):
            cap = QLabel(title)
            cap.setObjectName("StripCap")
            apply_px_font(cap, 10, "sans")
            val = QLabel("—")
            val.setObjectName("StripVal")
            apply_px_font(val, 10, "sans")
            lay.addWidget(cap)
            lay.addWidget(val)
            lay.addSpacing(10)
            self._strip_vals[key] = val
        lay.addStretch()
        self._status_strip = bar
        self._strip_attached = False

    def _attach_status_strip(self) -> None:
        strip = self._status_strip
        # 挂到角色头部右缘（v3 头部有留白，状态是"看得到但不抢戏"的第三层）。
        header_layout = getattr(self, "_header_layout", None)
        if header_layout is not None:
            header_layout.addWidget(strip)
        else:
            strip.setParent(self._ambient_root)
        strip.show()
        self._refresh_status_strip()

    def _place_status_strip(self) -> None:
        """布局接管后无需定位（保留入口）。"""
        return None

    def _refresh_status_strip_qss(self) -> None:
        if not hasattr(self, "_status_strip"):
            return
        # header 若被重建（_create_persona_header 会覆盖 _header_layout），旧
        # 状态条会随父控件被 C++ 回收，此时再 setStyleSheet 会抛
        # "wrapped C/C++ object of type QWidget has been deleted"。
        try:
            from PyQt6 import sip
            if sip.isdeleted(self._status_strip):
                return
        except Exception:
            pass
        t = resolved_tokens()
        self._status_strip.setStyleSheet(f"""
            #StatusStrip {{
                background: transparent;
                border: none;
            }}
            #StatusStrip QLabel#StripCap {{ color: {t['text_hint']};
                background: transparent; border: none; }}
            #StatusStrip QLabel#StripVal {{ color: {t['text_secondary']};
                background: transparent; border: none; }}
            #StatusStrip QLabel#StripVal[hot="true"] {{ color: {t['primary']}; }}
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
            hot = lp is not None
            if vals["proactive"].property("hot") != hot:
                vals["proactive"].setProperty("hot", hot)
                st = vals["proactive"].style()
                st.unpolish(vals["proactive"]); st.polish(vals["proactive"])
        except Exception:
            vals["proactive"].setText("—")
        try:
            ss = getattr(cm, "screen_service", None)
            vals["screen"].setText("开" if ss is not None and ss.is_running else "关")
        except Exception:
            vals["screen"].setText("—")
