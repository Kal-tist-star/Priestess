# UI 重设计 · P3A 布局骨架 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把主窗口从"72px 侧栏 + 三份复制粘贴的滑板"改成"46px 图标栏（Rail）+ 单一 GlassDrawer 实现"，并接入断点规则、接上孤儿记忆视图——**产出一个能跑、能验收的新布局**。

**Architecture:** 三处收敛。① 三个左侧面板（persona/data/history）各自复制了一份 `setGeometry + b"pos" QPropertyAnimation`，收敛为一个 `GlassDrawer` 组件；② 侧栏裸 `QPushButton` + 旧主题令牌内联样式，收敛为 `GlassRailItem` 契约（走 glass_decor）；③ 断点判断从"不存在"改为纯函数 `layout_breakpoints.py`（无 Qt 依赖，可无 QApplication 测试）。

**Tech Stack:** PyQt5 QSS · 离屏渲染（`QT_QPA_PLATFORM=offscreen`）· pytest

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §4.1 / §4.2 / §6.3

**前置状态:** P2 已完成（提交 `de5e330`，68 测试全绿）。玻璃契约 11 个组件 + 2 个容器见 `glass_decor.OBJECT_NAMES` / `CONTAINER_NAMES`。

**用户已定决策（本轮开工前确认）:**
1. Rail 按 spec §4.1 重排：角色(头像) / 历史 / 记忆 / 设置 + ⋯ 溢出（数据仪表盘、新建会话收进 ⋯）；**记忆视图（`memory_view.py`，全仓从未实例化的孤儿）本期接上**。
2. 设置面板**保持右侧**滑出（贴合 spec §6.3 只列三个面板的字面意思，也保住 P2 已验收成果）；只有 persona/data/history 三个改成左侧抽屉。

**范围外（P3B 计划另写）:** 聊天气泡换皮、输入行工具组、键盘快捷键（Esc / Ctrl+1..4）。理由见本文件末「为什么拆成 P3A/P3B」。

---

## File Structure

- Create: `src/gui/layout_breakpoints.py` — 断点档位与输入行工具组可见性（纯 stdlib，无 Qt）
- Create: `tests/test_layout_breakpoints.py` — 断点边界门禁
- Create: `src/gui/glass_drawer.py` — 覆盖式抽屉组件 + 纯几何函数
- Create: `tests/test_glass_drawer.py` — 几何门禁 + 离屏渲染冒烟
- Create: `scripts/preview_main.py` — 离屏渲染主窗口整窗为 PNG
- Modify: `src/gui/glass_decor.py` — 新增 `GlassRail` / `GlassRailItem` / `GlassDrawerSurface` 契约
- Modify: `src/gui/main_window.py` — `_create_sidebar`（窄化+重排）、三个 `_show_*` / `_hide_*` 改走抽屉、`_propagate_theme`、新增 `resizeEvent`
- Modify: `src/gui/history_panel.py` — `_show_history` / `_hide_history` 改走抽屉
- Modify: `src/gui/memory_view.py` — 换玻璃皮（`COLORS[...]` → 令牌）+ 可被抽屉承载
- Modify: `模块清单.md` / spec（§4.1 补"设置仍在右侧"的落地说明）

---

### Task 1: 断点纯函数

**Files:**
- Create: `src/gui/layout_breakpoints.py`
- Test: `tests/test_layout_breakpoints.py`

- [ ] **Step 1: 写失败测试**

创建 `tests/test_layout_breakpoints.py`：

```python
"""断点规则门禁(spec §4.2)

纯 stdlib, 不需要 QApplication。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import layout_breakpoints as lb


def test_three_tiers_at_boundaries():
    """三档边界: 1199/1200 与 799/800 是两侧各自的最后一格/第一格"""
    assert lb.layout_mode(1199) == lb.MODE_MID
    assert lb.layout_mode(1200) == lb.MODE_WIDE
    assert lb.layout_mode(799) == lb.MODE_NARROW
    assert lb.layout_mode(800) == lb.MODE_MID


def test_extreme_and_invalid_widths():
    """极端值与非法输入必须有确定行为(宁窄勿宽: 宽档会多显示按钮, 猜错就溢出)"""
    assert lb.layout_mode(0) == lb.MODE_NARROW
    assert lb.layout_mode(10 ** 6) == lb.MODE_WIDE
    for bad in (None, "800", [], 8.5):
        # 字符串 "800" 是合法的(数字字符串), 其余一律回落最窄
        assert lb.layout_mode(bad) == lb.MODE_NARROW, bad
    assert lb.layout_mode("800") == lb.MODE_MID


def test_input_tools_collapse_only_in_narrow():
    """<800 只留 麦克风+发送; 其余档位全显示, 且顺序固定(spec §4.1)"""
    assert lb.visible_input_tools(lb.MODE_NARROW) == ("mic", "send")
    for mode in (lb.MODE_MID, lb.MODE_WIDE):
        assert lb.visible_input_tools(mode) == ("mic", "call", "game", "pet", "more", "send")
    # 未知档位按最保守处理
    assert lb.visible_input_tools("whatever") == ("mic", "send")


def test_chat_max_width_is_spec_value():
    """spec §4.2: 聊天区限宽 760 居中"""
    assert lb.CHAT_MAX_WIDTH == 760
    assert lb.RAIL_WIDTH == 46
```

- [ ] **Step 2: 跑测试确认失败**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_layout_breakpoints.py -q
```
Expected: FAIL — `ImportError: cannot import name 'layout_breakpoints' from 'src.gui'`
（`src/gui` 是带 `__init__.py` 的包，所以报 ImportError 而非 ModuleNotFoundError；失败原因就是要找的模块不存在）

- [ ] **Step 3: 写最小实现**

创建 `src/gui/layout_breakpoints.py`：

```python
"""断点档位与自适应规则 —— 纯 stdlib, 无 Qt 依赖(spec §4.2)

抽成纯函数的原因: 宽窄只由窗口像素宽决定, 与 Qt 无关, 因此可以无 QApplication
测试。主窗口的 resizeEvent 只负责"取宽度 → 问档位 → 应用"。

注: 当前 wide 与 mid 的行为完全相同 —— spec §4.2 只对 narrow 定义了额外行为
(工具组收进 ⋯), 对 ≥1200 那档只写了"抽屉仍为覆盖式"(而"固定为常驻右栏"
被 spec 明确列为范围外)。保留三档是为了让将来那块改动落在这个文件里,
而不是散回 resizeEvent。
"""

RAIL_WIDTH = 46          # 图标栏宽度(spec §4.1)
CHAT_MAX_WIDTH = 760     # 聊天区限宽, 居中(spec §4.2)
WIDE_MIN = 1200
MID_MIN = 800

MODE_WIDE = "wide"
MODE_MID = "mid"
MODE_NARROW = "narrow"

# 输入行工具组固定顺序(spec §4.1): 麦克风 · 通话 · 游戏模式 · 宠物 · ⋯(溢出) · 发送
_ALL_TOOLS = ("mic", "call", "game", "pet", "more", "send")
_NARROW_TOOLS = ("mic", "send")


def layout_mode(width) -> str:
    """按窗口宽度返回档位。

    非法输入一律回落 narrow: 窄档少显示控件, 猜错只是少几个按钮;
    猜成宽档会让工具组溢出输入行。数字字符串("800")按数字处理。
    """
    try:
        w = int(width)
    except (TypeError, ValueError):
        return MODE_NARROW
    if w >= WIDE_MIN:
        return MODE_WIDE
    if w >= MID_MIN:
        return MODE_MID
    return MODE_NARROW


def visible_input_tools(mode: str) -> tuple:
    """该档位下输入行应显示的工具按钮(顺序即界面顺序)。

    白名单写法(而非 `if mode == NARROW else ALL`): 未知档位必须按最保守处理,
    与 layout_mode 的"宁窄勿宽"取向一致 —— 猜到宽档会让工具组溢出输入行。
    """
    return _ALL_TOOLS if mode in (MODE_WIDE, MODE_MID) else _NARROW_TOOLS
```

> 定稿修正：本计划初稿此处写的是 `return _NARROW_TOOLS if mode == MODE_NARROW else _ALL_TOOLS`，与上面的测试断言 `visible_input_tools("whatever") == ("mic","send")` 直接矛盾（那样写未知档位会返回全量）。实现时以测试为准改为白名单写法，本文件已同步。

- [ ] **Step 4: 跑测试确认通过**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_layout_breakpoints.py -q
```
Expected: `4 passed`

- [ ] **Step 5: 提交**

```bash
git add src/gui/layout_breakpoints.py tests/test_layout_breakpoints.py
git commit -m "feat(ui): P3A-1 断点纯函数 layout_breakpoints(spec §4.2)"
```

---

### Task 2: `GlassDrawer` 组件

**Files:**
- Create: `src/gui/glass_drawer.py`
- Modify: `src/gui/glass_decor.py`（新增 `GlassDrawerSurface` 契约）
- Test: `tests/test_glass_drawer.py`

**背景（必须先理解，否则会改错）:** 三个面板现在的实现是各自复制一份：

```python
# main_window.py:703-715 (persona) / :998-1011 (data) / history_panel.py:31-45
pr = self.rect()
titlebar_h = 45                      # data 面板写的是 46, history 也是 45
w = 330                              # persona 330 / data 420 / history 340
self._panel.setGeometry(-w, titlebar_h, w, pr.height() - titlebar_h)
anim = QPropertyAnimation(self._panel, b"pos")
anim.setDuration(250); anim.setStartValue(QPoint(-w, titlebar_h)); anim.setEndValue(QPoint(0, titlebar_h))
anim.setEasingCurve(QEasingCurve.OutCubic); anim.start()
```

**两个既有缺陷，本任务一并修掉：**
1. `titlebar_h` 只算了标题栏 42px（写死 45/46），**没算角色头部 78px** → 三个面板滑出后会盖住角色头部（`QWidget#personaHeader`，`main_window.py:459` `setFixedHeight(78)`）。
2. 抽屉从 `x = -w` 滑到 `x = 0`，**终点是窗口最左缘**，会盖住 46px 图标栏（spec §4.1 要求"从图标栏右侧滑出"）。

- [ ] **Step 1: 写失败测试**

创建 `tests/test_glass_drawer.py`：

```python
"""GlassDrawer 几何门禁 + 离屏渲染冒烟

分两部分: 几何是纯函数(无 Qt), 渲染需要 QApplication(offscreen)。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from src.gui.glass_drawer import (
    HEADER_TITLEBAR_H, PERSONA_HEADER_H, RAIL_WIDTH, drawer_geometry, drawer_top,
)


def test_drawer_top_clears_both_bars():
    """抽屉顶边必须在标题栏与角色头部之下 —— 三者都不能被盖住"""
    assert drawer_top() == HEADER_TITLEBAR_H + PERSONA_HEADER_H
    assert drawer_top() == 42 + 78


def test_drawer_geometry_starts_off_screen_ends_right_of_rail():
    """起点在图标栏左侧(完全看不见), 终点贴图标栏右缘(spec §4.1)"""
    g = drawer_geometry(parent_w=1200, parent_h=750, width=330)
    assert (g.width, g.height) == (330, 750 - drawer_top())
    assert (g.start_x, g.start_y) == (RAIL_WIDTH - 330, drawer_top())
    assert (g.end_x, g.end_y) == (RAIL_WIDTH, drawer_top())
    # 终点不能压住图标栏
    assert g.end_x >= RAIL_WIDTH
    # 起点必须完全在可视区外
    assert g.start_x + g.width <= RAIL_WIDTH


def test_drawer_geometry_survives_tiny_window():
    """窗口比抽屉还矮时高度不得为负(负高度会让 Qt 画出错乱矩形)"""
    g = drawer_geometry(parent_w=900, parent_h=100, width=330)
    assert g.height == 0
    g2 = drawer_geometry(parent_w=900, parent_h=drawer_top() + 1, width=420)
    assert g2.height == 1


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


def test_drawer_open_close_moves_content(qapp):
    """开合把内容控件移到几何算出来的位置上, 并报告自身状态"""
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host); content.setObjectName("GlassDrawerSurface")
    d = GlassDrawer(host, content, width=330)
    host.show()

    assert not d.is_open
    d.open(animate=False)          # 动画要事件循环驱动, 测试里用非动画路径
    g = drawer_geometry(1200, 750, 330)
    assert d.is_open
    assert content.x() == g.end_x and content.y() == g.end_y
    assert content.width() == g.width

    d.close_now()
    assert not d.is_open
    assert content.isHidden()
    host.close()


def test_animated_open_starts_off_screen(qapp):
    """带动画开启时, 控件先被放到起点 —— 否则会"瞬间出现再滑一次"

    QPropertyAnimation.start() 会把属性立刻置为 startValue, 所以此刻应落在起点,
    终点由动画在事件循环里推进。测试不推进动画, 因此断言的是起点。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open()                      # 默认 animate=True
    g = drawer_geometry(1200, 750, 330)
    assert content.x() == g.start_x and content.y() == g.start_y
    host.close()


def test_backdrop_leaves_the_rail_clickable(qapp):
    """遮罩不得覆盖图标栏 —— 否则抽屉开着时点图标栏会被吃掉, 切面板要点两次

    _on_nav_settings 本身写了"先收其他面板再开自己"以支持一次点击直达;
    遮罩若盖住图标栏就把它废掉了。顺带也让图标栏区域的窗口拖拽不被吞。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open(animate=False)
    assert d.backdrop.x() >= RAIL_WIDTH, \
        f"遮罩压住图标栏: x={d.backdrop.x()}"
    assert d.backdrop.width() <= 1200 - RAIL_WIDTH
    host.close()


def test_backdrop_click_closes(qapp):
    """点遮罩关闭 —— 覆盖式抽屉的必要交互(spec §4.1)"""
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_drawer import GlassDrawer

    host = QWidget(); host.resize(1200, 750)
    content = QWidget(host)
    d = GlassDrawer(host, content, width=330)
    host.show()
    d.open()
    assert d.is_open

    ev = QMouseEvent(QMouseEvent.MouseButtonPress, QPoint(5, 5),
                     Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    d.backdrop.mousePressEvent(ev)
    assert not d.is_open
    host.close()
```

- [ ] **Step 2: 跑测试确认失败**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_glass_drawer.py -q
```
Expected: FAIL — `ModuleNotFoundError: No module named 'src.gui.glass_drawer'`

- [ ] **Step 3: 写实现**

创建 `src/gui/glass_drawer.py`：

```python
"""覆盖式抽屉 —— 从图标栏右侧滑出, 覆盖而非挤压聊天区(spec §4.1)

收敛前: persona / data / history 三个面板各自复制了一份"设几何 + b'pos'
QPropertyAnimation", 宽度各写各的(330/420/340), titlebar 高度也各写各的
(45/46/45) 且都没算角色头部的 78px —— 滑出后会盖住角色头部。

本模块只负责"移动与开合", 不关心内容控件内部实现: 传进来的 content 原样使用。
几何计算抽成模块级纯函数, 可无 QApplication 测试。
"""
from typing import NamedTuple

from PyQt5.QtCore import QEasingCurve, QObject, QPoint, QPropertyAnimation, Qt
from PyQt5.QtWidgets import QWidget

from .layout_breakpoints import RAIL_WIDTH   # 单一来源, 不要再写死 46

HEADER_TITLEBAR_H = 42     # QWidget#titleBar 固定高(main_window.py:243)
PERSONA_HEADER_H = 78      # QWidget#personaHeader 固定高(main_window.py:459)

SLIDE_IN_MS = 250          # spec §3.5: 位置滑入 ≤250ms
SLIDE_OUT_MS = 200


class DrawerGeom(NamedTuple):
    """纯数据(不含 QPoint), 所以本模块的几何部分可无 Qt 测试"""
    width: int
    height: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


def drawer_top() -> int:
    """抽屉顶边: 标题栏 + 角色头部之下"""
    return HEADER_TITLEBAR_H + PERSONA_HEADER_H


def drawer_geometry(parent_w, parent_h, width) -> DrawerGeom:
    """算出抽屉的尺寸与起止位置。

    起点在图标栏左侧(完全移出可视区), 终点贴图标栏右缘 —— 这样滑出后
    既不压住图标栏, 也不盖住标题栏与角色头部。
    """
    top = drawer_top()
    w = int(width)
    h = max(int(parent_h) - top, 0)      # 窗口过矮时钳到 0, 负高度会画出错乱矩形
    return DrawerGeom(w, h, RAIL_WIDTH - w, top, RAIL_WIDTH, top)


class _Backdrop(QWidget):
    """点一下即关闭的透明遮罩; 位于抽屉之下。

    **不覆盖图标栏**(从 RAIL_WIDTH 起): 否则抽屉开着时点图标栏会被遮罩吃掉,
    用户得点两次才能从"历史"切到"设置" —— 而 _on_nav_settings 本身写的
    "先收其他面板再开自己"正是为了支持一次点击直达。顺带也让图标栏区域的
    窗口拖拽不被吞掉。
    """

    def __init__(self, drawer, host):
        super().__init__(host)
        self._drawer = drawer
        self._host = host
        self.setObjectName("GlassDrawerBackdrop")
        self.hide()

    def sync_to_host(self):
        """铺满 host, 但让开图标栏那一条"""
        self.setGeometry(RAIL_WIDTH, 0,
                         max(self._host.width() - RAIL_WIDTH, 0),
                         self._host.height())

    def mousePressEvent(self, event):
        self._drawer.close()
        event.accept()


class GlassDrawer(QObject):
    """把一个已有的内容控件变成覆盖式抽屉(不改内容控件实现)"""

    def __init__(self, host: QWidget, content: QWidget, width: int, parent=None):
        super().__init__(parent or host)
        self._host = host
        self._content = content
        self._width = int(width)
        self._anim = None
        self._open = False
        self.backdrop = _Backdrop(self, host)

    # ── 状态 ──────────────────────────────────────────
    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def content(self) -> QWidget:
        return self._content

    # ── 开合 ──────────────────────────────────────────
    def open(self, animate: bool = True):
        """滑出抽屉。

        animate=False 直接落到终点位置 —— 测试与离屏预览都用它:
        动画要事件循环驱动, 而 `grab()` 前没有事件循环, 否则抽屉停在起点,
        截图里什么都看不到。
        """
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self.backdrop.sync_to_host()
        self.backdrop.show()
        self.backdrop.raise_()
        self._content.setGeometry(g.start_x, g.start_y, g.width, g.height)
        self._content.show()
        self._content.raise_()
        if animate:
            # 必须保住引用: QPropertyAnimation 无 C++ 父对象, 最后一个 Python
            # 引用一掉 sip 就销毁它、动画当场停住(实测不保引用 x=0 不动,
            # 保引用 x=200 到位)。代码库既有三处也是靠 self._xxx_anim 保引用。
            self._anim = self._animate(g.start_x, g.end_x, g.start_y, SLIDE_IN_MS,
                                       QEasingCurve.OutCubic)
        else:
            self._content.move(g.end_x, g.end_y)
        self._open = True

    def close(self):
        if not self._open:
            return
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self._open = False
        self._anim = self._animate(g.end_x, g.start_x, g.start_y, SLIDE_OUT_MS,
                                   QEasingCurve.InCubic, on_done=self._finish_close)

    def close_now(self):
        """立即收起(无动画) —— 切主题/销毁前的强制复位"""
        self._open = False
        self._anim = None
        self.backdrop.hide()
        self._content.hide()

    def relayout(self):
        """窗口尺寸变化后重新摆位; 收起状态下只更新尺寸不显示"""
        g = drawer_geometry(self._host.width(), self._host.height(), self._width)
        self.backdrop.sync_to_host()
        x = g.end_x if self._open else g.start_x
        self._content.setGeometry(x, g.start_y, g.width, g.height)

    # ── 内部 ──────────────────────────────────────────
    def _finish_close(self):
        self.backdrop.hide()
        self._content.hide()

    def _animate(self, x0, x1, y, ms, curve, on_done=None):
        anim = QPropertyAnimation(self._content, b"pos")
        anim.setDuration(ms)
        anim.setStartValue(QPoint(x0, y))
        anim.setEndValue(QPoint(x1, y))
        anim.setEasingCurve(curve)
        if on_done is not None:
            anim.finished.connect(on_done)
        anim.start()
        return anim
```

- [ ] **Step 4: 跑测试确认通过**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_glass_drawer.py -q
```
Expected: `6 passed`

- [ ] **Step 5: 给抽屉表面加契约**

在 `src/gui/glass_decor.py` 的 `OBJECT_NAMES` 里加 `"GlassDrawerSurface"`，并在 `glass_qss` 的「抽屉/浮层容器」段后追加规则：

```python
# 抽屉内容面(左栏抽屉承载的页面) —— 与右侧设置面板同为不透明 overlay_bg
# GlassDrawerSurface {{
#     background: {t['overlay_bg']};
#     border-right: 1px solid {t['border']};
#     border-top-right-radius: {r['drawer']}px;
#     border-bottom-right-radius: {r['drawer']}px;
# }}
```

同时把 `tests/test_glass_decor.py::test_required_subrules_present` 的 `required` 列表补上 `"#GlassDrawerSurface"`。

- [ ] **Step 6: 跑全量测试**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `73 passed`（68 + Task1 的 4 + Task2 的 5，减去重复计数；以实际输出为准，关键是 0 failed）

- [ ] **Step 7: 提交**

```bash
git add src/gui/glass_drawer.py src/gui/glass_decor.py tests/test_glass_drawer.py tests/test_glass_decor.py
git commit -m "feat(ui): P3A-2 GlassDrawer 组件 + 抽屉几何纯函数(修遮挡/压栏两个缺陷)"
```

---

### Task 3: Rail 窄化 72→46 + 按 spec 重排 + 契约换皮

**Files:**
- Modify: `src/gui/icons.py` — **新增 `memory` 图标**（见下）
- Modify: `src/gui/main_window.py:334-435`（`_create_sidebar` 与 `_get_nav_btn_style`）
- Modify: `src/gui/main_window.py:1296-1301`（`_propagate_theme` 里的 sidebar 段落）
- Modify: `src/gui/main_window.py:1316-1320`（`_propagate_theme` 的按钮样式循环）
- Modify: `src/gui/glass_decor.py`（`GlassRail` / `GlassRailItem` 契约）
- Test: `tests/test_glass_decor.py`（补子规则断言）

**⚠️ 必须先加 `memory` 图标（开工前实测确认）:** `IconProvider` 现有方法只有 `chat / history / persona / data / settings / plus`，**没有 `memory`**。而 `_reset_nav_except`（`main_window.py:609-618`）对每个 nav key 做 `getattr(icons, key, None)` —— 缺图标不会报错，但"记忆"按钮会是**空白**。在 `icons.py` 里按既有模式（`_paint_X` + `_paint_X_active` 一对，参考 `_paint_data` / `_paint_data_active` 在 `:161` / `:178`）补一对，并在 `IconProvider` 上加：

```python
    def memory(self, active=False):     return self._get("memory", active)
```

图元建议：用"层叠卡片"或"书本"意象与 `data`（柱状图）区分开，尺寸/线宽/`active` 配色照抄 `_paint_data` 的写法（`active` 版换主色描边）。同时在 `_get` 的注册表（`:286`）里加上 `("memory", _paint_memory, _paint_memory_active)`。

**要改成的样子（spec §4.1 + 用户决策）:**

```
┌──┐
│◉ │ ← 角色头像（当前角色，点击开角色抽屉）
│☰ │ 历史
│◈ │ 记忆      ← 新增，接 memory_view.MemoryView
│⚙ │ 设置
│  │
│… │ ⋯ 溢出（数据仪表盘 / 新建会话）
└──┘
```

**同时修掉的既有缺陷:** `_propagate_theme` 的按钮样式循环 `if key == "settings": continue`（`main_window.py:1317-1320`）—— 设置按钮的主题样式永远不刷新。

- [ ] **Step 1: 写失败测试（契约层）**

在 `tests/test_glass_decor.py::test_required_subrules_present` 的 `required` 列表中加入：

```python
        "#GlassRail", "#GlassRailItem", "#GlassRailItem:hover",
        "#GlassRailItem:checked",
```

并在 `tests/test_smoke_glass.py::test_panel_claims_every_contract` 的 `must` 集合里加入 `"GlassRail"`、`"GlassRailItem"`（该测试的文件级 fixture 需要相应地把 Rail 也构建出来——见 Step 4）。

- [ ] **Step 2: 跑测试确认失败**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_glass_decor.py -q
```
Expected: FAIL — `子规则缺失: ['#GlassRail', '#GlassRailItem', ...]`

- [ ] **Step 3: 加契约规则**

在 `src/gui/glass_decor.py`：

`OBJECT_NAMES` 追加 `"GlassRail"`、`"GlassRailItem"`；`glass_qss` 的「导航列表」段之后追加：

```python
/* ── 图标栏(Rail) ── */
#GlassRail {{
    background: {t['bg_container']};
    border: none;
    border-right: 1px solid {t['border']};
}}
#GlassRailItem {{
    background: transparent;
    border: none;
    border-left: 2px solid transparent;
    border-radius: {r['button']}px;
}}
#GlassRailItem:hover {{ background: {t['bg_hover']}; }}
/* 选中态 = 角色色左缘条 + 光斑底(spec §5「图标栏项」: 激活=角色色 18% 底 + 左缘 2px 条) */
#GlassRailItem:checked {{
    background: {glow};
    border-left: 2px solid {p};
}}
```

- [ ] **Step 4: 改写 `_create_sidebar`**

把 `src/gui/main_window.py:334-435` 的 `_create_sidebar` 与 `_get_nav_btn_style` 整体替换为：

```python
    def _create_sidebar(self):
        """图标栏(Rail) — 46px, spec §4.1: 角色(头像)/历史/记忆/设置 + ⋯ 溢出"""
        sidebar = QWidget()
        sidebar.setObjectName("GlassRail")
        sidebar.setFixedWidth(RAIL_WIDTH)
        sidebar.setAttribute(Qt.WA_StyledBackground, True)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(5, 10, 5, 8)
        layout.setSpacing(2)

        icons = IconProvider.instance(20)

        # 角色头像位 —— 显示当前角色, 点击开角色抽屉
        # 头像环用角色专属色(令牌层), 不用旧主题的 neon_cyan
        self._rail_avatar = AvatarLabel("", resolved_tokens()["primary"], 30)
        self._rail_avatar.setObjectName("GlassRailItem")
        self._rail_avatar.setCursor(Qt.PointingHandCursor)
        self._rail_avatar.setToolTip("角色")
        self._rail_avatar.mousePressEvent = lambda e: self._on_nav_persona(None)
        layout.addWidget(self._rail_avatar, 0, Qt.AlignHCenter)

        nav_items = [("history", "历史"), ("memory", "记忆"), ("settings", "设置")]

        self._nav_buttons = {}
        self._nav_labels = {}
        for key, tooltip in nav_items:
            btn = QPushButton()
            btn.setFixedSize(36, 36)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(tooltip)
            btn.setCheckable(True)
            btn.setObjectName("GlassRailItem")
            btn.setIconSize(QSize(20, 20))
            icon_method = getattr(icons, key, None)
            if icon_method is not None:
                btn.setIcon(icon_method(active=False))
            if key == "history":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_history(b))
            elif key == "memory":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_memory(b))
            elif key == "settings":
                btn.clicked.connect(lambda checked, b=btn: self._on_nav_settings(b))
            self._nav_buttons[key] = btn
            layout.addWidget(btn, 0, Qt.AlignHCenter)

        layout.addStretch()

        # ⋯ 溢出: 数据仪表盘 + 新建会话(spec §4.1「⋯ 收纳低频入口」)
        self._rail_more = QPushButton("⋯")
        self._rail_more.setFixedSize(36, 36)
        self._rail_more.setCursor(Qt.PointingHandCursor)
        self._rail_more.setToolTip("更多")
        self._rail_more.setObjectName("GlassRailItem")
        self._rail_more.setFont(sans_font(14))
        more_menu = QMenu(self._rail_more)
        more_menu.addAction("数据仪表盘", self._on_nav_data)
        more_menu.addAction("新建会话", self._new_session_from_sidebar)
        self._rail_more.setMenu(more_menu)
        layout.addWidget(self._rail_more, 0, Qt.AlignHCenter)

        return sidebar
```

顶部需要新增 import：

```python
from .layout_breakpoints import RAIL_WIDTH
from .styles import resolved_tokens          # 头像环取角色色
from .glass_decor import GlassDrawer         # Task 4 用
```

并删除 `_get_nav_btn_style`（全仓仅 `_propagate_theme` 与 `_create_sidebar` 调用，两处都在本任务改掉）。若 `styles.py` 的 `get_sidebar_nav_style` 因此彻底无引用，本任务**不删**（P5 统一清理）。

`_on_nav_memory` 在 Task 5 才实现，本任务先加一个空实现避免点击报错：

```python
    def _on_nav_memory(self, btn):
        """记忆抽屉 —— 实现见 Task 5"""
        pass
```

- [ ] **Step 5: 改 `_propagate_theme`**

`main_window.py:1296-1301` 的 sidebar 段落改为：

```python
        self._sidebar.setStyleSheet("")   # 样式交给 glass_qss(契约 #GlassRail)
```

`main_window.py:1316-1320` 的按钮循环改为（**注意删掉 settings 的 continue —— 那是既有缺陷**）：

```python
        # 图标栏按钮样式由 glass_qss 的 #GlassRailItem 契约提供, 无需逐个下发;
        # 但主题切换后要重刷整棵树, 否则 QSS 不会重新解析(见 glass_decor.apply_glass)
        from .glass_decor import apply_glass
        apply_glass(self._sidebar)
```

`main_window.py:1293`（`_propagate_theme` 首行的 `self.settings_panel.apply_theme()`）保持不变。

- [ ] **Step 6: 跑测试**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: 全绿。若 `test_smoke_glass` 因 Rail 未构建而报"缺少认领"，在 `tests/test_smoke_glass.py` 的 `must` 集合中把 `GlassRail` / `GlassRailItem` 移除并注释说明"Rail 属主窗口，不在设置面板子树内"（**不要**为了让它通过而在设置面板里塞 Rail）。

- [ ] **Step 7: 提交**

```bash
git add src/gui/main_window.py src/gui/glass_decor.py tests/
git commit -m "feat(ui): P3A-3 Rail 窄化 46px + 按 spec 重排 + #GlassRail* 契约(修设置按钮不随主题)"
```

---

### Task 4: 三个面板改挂 GlassDrawer

**Files:**
- Modify: `src/gui/main_window.py:689-729`（persona 开合）
- Modify: `src/gui/main_window.py:986-1023`（data 开合）
- Modify: `src/gui/history_panel.py:24-59`（history 开合）
- Modify: `src/gui/main_window.py`（`resizeEvent` 新增）

- [ ] **Step 1: 写失败测试（离屏冒烟）**

追加到 `tests/test_glass_drawer.py`：

```python
def test_three_panels_share_one_geometry_rule(qapp):
    """三个抽屉用同一个几何规则 —— 防止某一处又写死自己的 titlebar_h

    历史 bug: titlebar_h 写死 45/46 且没算角色头部 78px, 滑出后盖住角色头部。
    """
    from src.gui.glass_drawer import drawer_geometry, drawer_top
    for width in (330, 420, 340):        # persona / data / history 三个宽度
        g = drawer_geometry(1200, 750, width)
        assert g.start_y == drawer_top() == 120
        assert g.end_x == 46
        assert g.height == 750 - 120
```

- [ ] **Step 2: 跑测试确认失败**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_glass_drawer.py -q
```
Expected: FAIL — `assert 45 == 120`（若 `drawer_top()` 尚未被这三处使用，说明规则没统一；实际会因 `drawer_top()` 返回 120 而 `45 != 120` 的对照断言失败）

- [ ] **Step 3: 改 persona 面板**

`main_window.py:689-729` 的 `_show_persona_panel` / `_hide_persona_panel` 替换为：

```python
    def _drawer(self, attr: str, width: int) -> "GlassDrawer":
        """按属性名取/建抽屉(三个面板共用一份开合逻辑)"""
        from .glass_drawer import GlassDrawer
        d = getattr(self, attr, None)
        if d is None:
            content = QWidget(self)
            content.setObjectName("GlassDrawerSurface")
            d = GlassDrawer(self, content, width)
            setattr(self, attr, d)
        return d

    def _rebuild_drawer_content(self, attr: str, builder, refresher):
        """重建抽屉内容(沿用原先"每次重建确保结构一致"的做法)

        必须**整只抽屉一起拆**(`dispose()`): 遮罩的父是 host 而非抽屉,
        只 deleteLater 内容的话, 每点一次导航就留下一个 (46,0,W,H) 的
        全窗隐形遮罩与一个 GlassDrawer, 会话内无限累积
        —— P3A-2 质量审查实测模拟 4 次重建后旧对象 3/3 仍存活。
        """
        old = getattr(self, attr, None)
        if old is not None:
            old.dispose()
            delattr(self, attr)
        d = self._drawer(attr, self._drawer_width(attr))
        builder(d.content)
        refresher()
        return d

    def _show_persona_panel(self):
        """显示角色切换面板 — 每次重建确保结构一致"""
        d = self._rebuild_drawer_content(
            "_persona_drawer", self._build_persona_into, self._refresh_persona_list)
        d.open()

    def _hide_persona_panel(self):
        d = getattr(self, "_persona_drawer", None)
        if d is not None:
            d.close()
```

`_drawer_width` 是一个小映射：

```python
    _DRAWER_WIDTHS = {"_persona_drawer": 330, "_data_drawer": 420, "_history_drawer": 340}

    def _drawer_width(self, attr: str) -> int:
        return self._DRAWER_WIDTHS[attr]
```

`_build_persona_into(content)` 由原 `_create_persona_panel` 改写：**只改两行** —— 把 `panel = QWidget(self)` 换成 `panel = content`，把 `panel.setObjectName("personaPanel")` 换成 `panel.setObjectName("GlassDrawerSurface")`，并删掉 `panel.setFixedWidth(330)`（宽度现在由抽屉控制）。其余内容原样保留。

- [ ] **Step 4: 改 data 面板**

同法：`_create_data_panel` → `_build_data_into(content)`（`panel = QWidget(self)` → `panel = content`；`setFixedWidth(420)` 删除），`_show_data_panel` / `_hide_data_panel` → 走上一步的 `_rebuild_drawer_content("_data_drawer", ...)` / `d.close()`。

- [ ] **Step 5: 改 history 面板**

`history_panel.py:24-59` 的 `_show_history` / `_hide_history` 替换为：

```python
    def _show_history(self):
        """显示会话历史面板"""
        self._rebuild_drawer_content(
            "_history_drawer", self._build_history_into, self._refresh_history_list)
        self._history_drawer.open()

    def _hide_history(self):
        d = getattr(self, "_history_drawer", None)
        if d is not None:
            d.close()
```

`_create_history_panel` → `_build_history_into(content)`（同样只改"容器来源"那几行；原先靠 `setGeometry(-340, 45, 340, h)` 撑宽度，现在宽度由抽屉给）。

**⚠️ 销毁路径必须走 `drawer.dispose()`（P3A-2 质量审查实测）:** 现有代码在 `main_window.py:1311-1314` 用 `self._persona_panel.hide(); deleteLater(); del` 拆面板。改成抽屉后，**每一处这样的销毁都必须换成 `drawer.dispose()`** —— 遮罩的父是 **host 而非抽屉**，只 deleteLater 内容的话，每点一次导航就留下一个 `(46,0,W,H)` 的全窗隐形遮罩与一个 GlassDrawer，会话内无限累积（实测：不 dispose 的对照组 3 次重建后残留 3 个遮罩 / 3 个抽屉；走 `dispose()` 的 4 次重建后为 0 / 0）。逐处 grep 确认：`grep -n "deleteLater()" src/gui/main_window.py src/gui/history_panel.py`。

> **订正记录（P3A-2 复审）**：本条此前还写有两个已被修复消掉的前提，现删除，避免误导 ——
> ① "`GlassDrawer` 构造不主动 hide 内容，所以调用方必须记得 `panel.hide()`" —— `5fb38b3` 已在 `__init__` 里收好内容并置 `WA_StyledBackground`，调用方**不再需要**额外的 `hide()`；
> ② "残留抽屉被 `resizeEvent → relayout()` 碰到会抛 RuntimeError 并 abort 进程" —— `5fb38b3` 给四个公开方法加了 `_content_alive()` 守卫，实测 `dispose()` + `DeferredDelete` 后 `relayout()` 安全。
> **结论（用 `dispose()`）不变，依据以上面这段为准。**

**注意:** `_hide_history` / `_hide_data_panel` 原先用 `self._panel.width()` 取宽度做退场动画，改后不再需要；`_history_anim` / `_data_anim` / `_persona_anim` 这三个属性也不再需要，但**先不要删**——`main_window.py:636-640` 有代码读 `settings_panel.geometry()`，另有拖拽逻辑可能引用它们，Step 7 用 grep 确认后再删。

- [ ] **Step 6: 新增 `resizeEvent`**

在 `MainWindow` 类中加：

```python
    def resizeEvent(self, event):
        """窗口尺寸变化: 重排打开的抽屉 + 应用断点(spec §4.2)"""
        super().resizeEvent(event)
        from .layout_breakpoints import layout_mode
        self._layout_mode = layout_mode(self.width())
        for attr in ("_persona_drawer", "_data_drawer", "_history_drawer"):
            d = getattr(self, attr, None)
            if d is not None:
                d.relayout()
```

并在 `__init__` 里初始化 `self._layout_mode = layout_mode(self.width())`。

- [ ] **Step 6b: 补主窗口的"启动玻璃接线"（P3A-3 实测报出的三处可见缺陷）**

P3A-3 把 Rail 的内联样式删掉、改走 `#GlassRail` 契约后，暴露了三处**它不能自己修**的时机问题（它在 `_create_sidebar` 里调 `apply_glass` 会把"默认角色+默认模式"的色烘进去，因为令牌层的角色/模式要到 `__init__` 末尾才初始化）。这三处归本任务，因为它们都是"主窗口何时做玻璃刷新"的问题：

1. **启动后 Rail 完全没有样式** —— `_propagate_theme` 只在 `theme_changed` 信号里被调用，而该信号只由 `_on_theme_switch` 发出；`__init__`/`main.py` 的启动路径都不触发。实测构造完后 `_sidebar.styleSheet()` 是 `''`：没有底、没有右缘分隔线，**直到用户切一次主题才出现**。
   修法：在 `__init__` 里，**`_update_persona_ui` 之后**（此时角色色与模式都已初始化）补一次玻璃全量刷新：

```python
        # 启动玻璃接线: _create_sidebar 阶段令牌层尚未初始化(角色/模式在 __init__
        # 末尾才设), 所以 Rail 的 #GlassRail* 样式必须在这里补一次; 否则要等用户
        # 切一次主题才出现(P3A-3 实测 _sidebar.styleSheet() 启动后为 '')
        from .glass_decor import apply_glass
        apply_glass(self._sidebar)
```

2. **头像环色与实际角色不符** —— 头像在 `_create_sidebar` 里建，环色取的是当时的 `resolved_tokens()["primary"]`（默认角色）；实测开局是 `#4f5bd5`，而真实会话角色的 primary 是 `#a98cf0`，且**没有任何路径会刷新它**（`_update_persona_ui` 与 `_propagate_theme` 都不碰 `_rail_avatar`）。
   修法：在 `_update_persona_ui` 末尾加一行重建头像环色（`AvatarLabel` 的颜色若无法直接改，就重建该控件或按其 API 设置），并在 `_propagate_theme` 里一并刷新。

3. **勾选态图标会糊** —— `_reset_nav_except`（`main_window.py:609-618`）仍取 `IconProvider.instance(24)`，而 Rail 按钮是 `setIconSize(20, 20)`：首次点导航后，勾选态图标是 24px 位图缩到 20 显示，与初始的 20px 原生图标不一致。一行修法：那处 `instance(24)` → `instance(20)`。

4. **（顺带）双分隔线 + 旧令牌残留** —— `init_ui` 里 Rail 之后还有一个 `sidebar_divider`（`QFrame`，取色自旧 `theme().divider`），而 `#GlassRail` 已自带 `border-right: 1px`，视觉上是两条线。删掉 `sidebar_divider` 及其布局插入。

5. **【P3A-3 实测报出的机制缺陷】图标永不随主题/角色刷新** —— `IconProvider` 的缓存键是 `f"{key}_{active}_{size}"`，**不含模式与角色色**；而 `_create_sidebar` 取图标发生在 `init_ui()` 里，早于 `apply_theme()→set_theme_mode()` 与 `_update_persona_ui()→set_persona_accent()`。后果：**浅色用户启动时拿到的是深色墨画的位图，且此后切主题/切角色都不会重画**（`_reset_nav_except` 命中的是同一份缓存）。修法二选一：把模式+角色并入缓存键，或在重刷时 `IconProvider` 的 `_cache.clear()`（后者更简单，且与上面第 1 条的"启动玻璃接线"天然合并——同一次全量刷新里做完）。
   断言：切到浅色后重新取图标，其墨色应等于浅色令牌的 `text_hint`（而不是启动时那份深色的）。

6. **【P3A-3 质量审查实测】切角色不刷新 Rail** —— `_update_persona_ui`（`:1618`）只 `set_persona_accent` + 刷设置面板，实测切银狼→流萤后 sidebar 的 QSS **逐字节相同**：`#GlassRailItem:checked` 会一直用旧角色色，直到下次 Ctrl+T。修法与第 1 条的启动接线合并——在 `_update_persona_ui` 里也对 `self._sidebar` 调一次 `apply_glass`。

7. **【纠正上面第 2 条的修法】头像环色不是"改调用点"就能修的** —— `AvatarLabel.paintEvent`（`chat_widgets.py:110-115`）的**圆环写死了 `theme().neon_cyan`**，构造参数只影响填充色。所以第 2 条的修法必须包含：把 `paintEvent` 里的环色改走令牌（或让 `AvatarLabel` 持有环色属性）。另外该头像当前是**空圆**（`_text=''`、`_pixmap=None`），注释写着"显示当前角色"但并没接人设图——本任务至少让它接上 `AvatarLabel.get_avatar_path()`（角色切换路径 `:519` 已有现成用法）。

8. **【P3A-3 质量审查实测】抽屉打开时 Rail 没有任何激活提示** —— `_reset_nav_except("data"/"persona")` 会把三个按钮全部取消勾选，而 ⋯ 按钮不可 check、头像是 `QLabel`（不在 `_nav_buttons` 里）→ Rail 显示"什么都没开"。本任务需定夺 ⋯ / 头像的激活态口径（例如给 ⋯ 按钮加 `setCheckable(True)` 并在数据抽屉打开时勾上；头像用一个环色高亮态）。

9. **【P3A-3 质量审查实测】`_on_nav_settings` 不调 `_hide_history()`** —— 与其他两个 nav 处理器不对称（改动前即如此）。抽屉/遮罩重构时把 hide 集合对称化，否则"历史开着点设置"会留下历史抽屉。

10. **【P3A-3 质量审查实测】⋯ 菜单没有样式** —— `_rail_more` 的 `QMenu` 从不下发样式，而其他菜单都会 `setStyleSheet(get_menu_style())`（`chat_view.py:737` / `history_panel.py:213` / `main_window.py:1697`），浅色模式下它会脱离配色。

11. **【测试卫生】主窗口冒烟的收尾实际什么都没释放**（P3A-3 质量审查实测）—— `deleteLater()+processEvents()` 后 `sip.isdeleted(win) == False`（无事件循环，DeferredDelete 不派发），每个冒烟测试泄漏一整棵 MainWindow；`pet_overlay` 是无父顶层（`parent() is None`，其 8s `_emotion_timer` 在收尾后继续跳）；`AvatarLabel._shared_timer` 是类级 100ms 定时器（收尾后仍 active、`_instances` 仍握着头像）。本任务新增断言的测试若沿用该 fixture，需一并把收尾做干净（停 `pet_overlay` 的定时器、清 `AvatarLabel._instances`、必要时跑一轮事件循环让 DeferredDelete 真的派发）。

每一条都要有对应断言（至少 1 与 3 可断言：Rail 的 `styleSheet()` 非空且含 `#GlassRail`；`_reset_nav_except` 后按钮的 `iconSize()` 与图标实际尺寸一致）。

- [ ] **Step 7: 清理确认 + 跑测试**

```bash
grep -rn "_persona_anim\|_data_anim\|_history_anim\|_persona_panel\|_data_panel\|_history_panel" src/
```
Expected: 只剩本任务新写的 `_*_drawer` 相关，以及任何遗漏引用（逐条处理；确认无引用后删掉遗留的属性名与 `_create_*_panel` 旧函数名）。

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: 全绿

- [ ] **Step 8: 提交**

```bash
git add src/gui/main_window.py src/gui/history_panel.py tests/
git commit -m "refactor(ui): P3A-4 三面板收敛为 GlassDrawer(修盖住角色头部/压住图标栏)"
```

---

### Task 5: 接上记忆视图 + 换玻璃皮

**Files:**
- Modify: `src/gui/memory_view.py`（`COLORS[...]` → 令牌；加 objectName 认领契约）
- Modify: `src/gui/main_window.py`（`_on_nav_memory`）
- Test: `tests/test_smoke_glass.py`（加一条：MemoryView 可被构建且无硬编码色）

**背景:** `MemoryView`（`src/gui/memory_view.py`，208 行）全仓**从未被实例化**，只有 `styles.py:727` 的注释提到它。本任务把它接进图标栏。

**⚠️ 顺带收口：`#GlassDrawerSurface` 契约当前是"死契约"（P3A-4 规格审查实测）** —— 三个抽屉内容面现在靠**内联** `setStyleSheet("QWidget#GlassDrawerSurface{...}")`（P3A-4 把 `#personaPanel` 等旧选择器各改了一个词，最小改动、外观逐像素一致），而 `glass_decor` 里那条 `#GlassDrawerSurface` 契约规则**根本送不到**：`apply_glass` 只下发给了 `_sidebar` 与设置面板，应用级又没有 `setStyleSheet`（`get_global_stylesheet` 全仓无调用者）。后果：契约在 `OBJECT_NAMES` 里有名、有规则、有测试断言规则存在，但**没有任何控件真正吃它** —— 测试断言的是一个不生效的规则。
本任务换皮时应：删掉那三条内联规则（三个 `_build_*_into` 各一条），改由 `apply_glass(drawer.content)` 走契约。**注意换完要复验外观**：契约规则的背景是 `overlay_bg`、圆角用 `r['drawer']`，与内联规则的值（`bg_gradient_start` + 无圆角）**不同**，所以这不是纯重构，是外观变更 —— 请出预览图确认。

**必须一起做的换皮（否则新入口点开是一个旧霓虹风格的孤儿面板）:** 该文件用了 `COLORS['violet']`、`COLORS['violet_glow']`、`get_progress_bar_style()`，以及硬编码 `#5A5753`。

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_smoke_glass.py`：

```python
def test_memory_view_builds_and_uses_tokens(qapp, tmp_path):
    """记忆视图可构建, 且不再引用旧 COLORS 硬编码色(它此前从未被实例化过)"""
    import re
    src = open("src/gui/memory_view.py", encoding="utf-8").read()
    assert "COLORS[" not in src, "仍有旧 COLORS[...] 硬编码色"
    assert "get_progress_bar_style" not in src, "仍有旧进度条样式函数"
    body = re.sub(r"#[0-9a-fA-F]{3,8}", "", src.split('"""', 2)[-1])
    assert not re.search(r"^\s*#.*[0-9a-fA-F]{6}", body, re.M)

    from src.gui.memory_view import MemoryView
    v = MemoryView("银狼")
    v.resize(340, 620)
    v.show()
    assert v.width() > 0
    v.close()
```

- [ ] **Step 2: 跑测试确认失败**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/test_smoke_glass.py::test_memory_view_builds_and_uses_tokens -q
```
Expected: FAIL — `AssertionError: 仍有旧 COLORS[...] 硬编码色`

- [ ] **Step 3: 换皮**

把 `src/gui/memory_view.py` 中的：
- `COLORS['violet']` / `COLORS['violet_glow']` → `styles.resolved_tokens()["primary"]`（取一次存局部变量，避免循环里反复 resolve）
- `get_progress_bar_style()` → 进度条走 `#GlassSlider` 同款配方；实现方式：给 `QProgressBar` 设 `setObjectName("GlassProgress")`，并在 `glass_decor.glass_qss` 里加

```python
/* ── 进度条 ── */
#GlassProgress {{
    background: {t['bg_input']};
    border: 1px solid {t['border']};
    border-radius: 4px;
    height: 8px;
}}
#GlassProgress::chunk {{ background: {p}; border-radius: 4px; }}
```

  并同步在 `tests/test_glass_decor.py` 的 `required` 里加 `"#GlassProgress"`、`"#GlassProgress::chunk"`，在 `OBJECT_NAMES` 里加 `"GlassProgress"`。
- 卡片 `_card()` 里的内联 `setStyleSheet` → `card.setObjectName("GlassCard")`，删掉内联样式
- 硬编码 `#5A5753` → `tokens["text_hint"]`
- 标题 → `setObjectName("GlassSectionTitle")`

删掉 `COLORS` / `get_progress_bar_style` 的 import；`theme` / `mono_font` / `sans_font` 按剩余引用保留。

- [ ] **Step 4: 接进图标栏**

`main_window.py` 新增：

```python
    def _on_nav_memory(self, btn):
        """打开记忆抽屉"""
        self._hide_other_drawers("_memory_drawer")
        self._show_memory_drawer()
```

`_show_memory_drawer` 用与 Task 4 相同的 `_rebuild_drawer_content` 路径，宽度加入 `_DRAWER_WIDTHS`（建议 340），builder 为：

```python
    def _build_memory_into(self, content):
        """把 MemoryView 装进抽屉内容"""
        from .memory_view import MemoryView
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        self._memory_view = MemoryView(self.chat_view._current_persona or "银狼")
        lay.addWidget(self._memory_view)
```

`resizeEvent` 与 `_hide_other_drawers` 的属性列表加上 `"_memory_drawer"`。

**注意:** `_on_nav_settings`（`main_window.py:592`）里已有"打开设置前先收其他面板"的逻辑（`:604` 附近），`_hide_other_drawers` 应复用那份实现而不是另写一份；若原逻辑是内联的，抽成该方法并让两处共用。

- [ ] **Step 5: 角色切换时刷新**

在 `_update_persona_ui`（`main_window.py:1651`）末尾加：

```python
        # 记忆按角色存储, 切角色后若记忆抽屉开着需要重取
        if getattr(self, "_memory_drawer", None) is not None \
                and self._memory_drawer.is_open:
            self._show_memory_drawer()
```

- [ ] **Step 6: 跑测试**

```bash
"/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: 全绿

- [ ] **Step 7: 提交**

```bash
git add src/gui/memory_view.py src/gui/main_window.py src/gui/glass_decor.py tests/
git commit -m "feat(ui): P3A-5 接上记忆视图(孤儿→图标栏入口) + 玻璃换皮"
```

---

### Task 6: 主窗口预览 + 收尾

**Files:**
- Create: `scripts/preview_main.py`
- Modify: `模块清单.md`、spec §4.1
- Test: 无新增（复用既有冒烟）

**⚠️ 预览脚本必须按模式重建窗口 chrome（P3A-5 规格审查实测的既有预览方法论缺陷）:** P3A-5 出的 16 张预览里所有图的**窗口外壳都是深色** —— 脚本只切了令牌模式（`styles.set_theme_mode`），没有重建/重刷窗口，于是 "light" 那几张实际是**"深色外壳 + 浅色抽屉"**，不能当完整浅色验收。本任务的脚本要在**构造 `MainWindow` 之前**就设好模式与角色（或构造后走一次完整的 `apply_theme()` + `_propagate_theme()` 刷新路径），确保四种组合（角色 × 深浅）都是真·整窗验收图。

**⚠️ 本任务还要出一张整窗总览图**（P3A-5 的 16 张里没有），并在交图前**自己先看一眼深色下的文字可读性** —— P3A-5 就是交了一张"深色下 82% 面积是白底、文字对比度 1.04:1"的图而没人看（提交信息里也未提及），靠规格审查才发现。

**⚠️ 出预览时的三个已实测坑（P3A-5 质量审查）:**
1. **必须先 `show()` + 跑一轮事件循环，再触发导航**，否则抽屉几何全错：实测未 show 就 `_on_nav_memory(None)` → 内容面 `QRect(46, 78, 340, 672)`，正确值是 `(48, 123, 340, 627)`；且随后 `show()` **不会**自动纠正（只有重开抽屉才变对）。成因是 `_drawer_anchor()` 依赖布局激活后的真实控件几何。出图会看到抽屉压住角色头部、下缘超出可视区。
2. **用真实 config 构造 `MainWindow` 会带一串真实副作用**：`__init__` 里 `QTimer.singleShot` 排了 `_check_api_health`(2s) / `_auto_start_wechat`(3s) / `_db_health_check`(3s) / `_update_realtime_info`(5s) 与常驻 `_realtime_timer`；真实 config 的 `game_mode_enabled` 默认 True 会起 ScreenService 常驻线程（对**真实桌面**截图 + OCR），并会写真实的 `data/chats.db` / `data/memories`。按 `tests/test_smoke_glass.py` 的 fixture 口径逐个换空实现 + 显式关游戏模式 + 数据路径指 tmp。
3. 窗口是 `FramelessWindowHint + WA_TranslucentBackground`，整窗 `grab()` **带 alpha、四角透明** —— 存图前先合成到不透明底，否则角上发透明/发黑。

**收尾顺带项（P3A-5 质量审查判"可放行"，故并入本任务）:**
- `glass_decor.py` 里 `#GlassScroll` 那段机制注释**按实测口径订正**：缺陷值是**调色板 Window 色**（默认 `#efefef`，与模式无关）而非 Base。规则本身保留（与全仓既有写法一致）。
  - ⚠️ **本行后半句已作废（P3A-6 修正）**：原文写"写给视口的选择器其实**也有效**（写进样式表有效，builder 时机直接 `vp.setStyleSheet` 会被冲回）"，该结论**无法复现**。P3A-6 在真实记忆抽屉上的 A/B 实测（脚本 `%TEMP%\crops\vp_variants.py`，未入库）：
    - 删掉 `#GlassScroll` 的 background 规则 → 视口 `#efefef`（缺陷复现）；
    - 把背景改写成指向视口的后代选择器**写进样式表** → 视口**仍是** `#efefef`；额外 polish 视口/滚动区、或让规则先于 polish 存在，都不改变结果；
    - 直接 `viewport().setStyleSheet(...)` → 生效，且先设视口再下发祖先样式表**不会**被冲回。
    所以代码注释现在按这组实测落笔（并留了"两位审查员结论相反、日后再测出不同结论请把复现步骤写在那里"的提示），**不要**照本条旧文改回去。
- `glass_decor.py` 模块 docstring 的契约表里，`GlassScroll` 条目补上"规则里的 `background` 是硬要求：视口缺它就会吃调色板 Window 底变白板"。
- **记忆 refresher 的断言升级**：现在只钉 `_memory_view.persona_name == "流萤"`，而变异"只改名不重取数据"**全绿通过**（127 passed）。改成在沙箱记忆目录里给新角色写一份可辨别的记忆，断言刷新后**视图里真的出现该内容**（或 spy `MemoryService._load` 被以新角色名调用）。
- 视口门禁里历史分支的硬编码 `#efefef` 改成比对 `viewport.palette().window().color()`（字面量绑死在"当前调色板默认值"上，将来调色板被主题化会静默失效）。
- （可选）`main_window.py:783` "必须在 builder 之后下发" 的注释经实测**不是硬要求**（挪到 builder 前结果相同），属陈旧机制描述。

- [ ] **Step 1: 写预览脚本**

创建 `scripts/preview_main.py`：

```python
"""渲染主窗口整窗为 PNG(离线, 不连网/不起语音服务)

用法: python scripts/preview_main.py [角色] [dark|light]
输出: .superpowers/preview/main_<角色>_<模式>.png  (另出 _drawer 变体: 打开历史抽屉)
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "windows")   # 要文字就得上真实平台
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtWidgets import QApplication


def main():
    persona = sys.argv[1] if len(sys.argv) > 1 else "silver_wolf"
    mode = sys.argv[2] if len(sys.argv) > 2 else "dark"

    app = QApplication([])
    from src.gui import styles
    from src.models.config import ConfigManager
    styles.set_persona_accent(persona)
    styles.set_theme_mode(mode)

    cfg = ConfigManager(os.path.join(tempfile.mkdtemp(prefix="puresis_preview_"),
                                     "settings.json"))
    from src.gui.main_window import MainWindow
    win = MainWindow(cfg)
    win.resize(1200, 750)
    win.show()
    app.processEvents()

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           ".superpowers", "preview")
    os.makedirs(out_dir, exist_ok=True)

    base = os.path.join(out_dir, f"main_{persona}_{mode}")
    win.grab().save(base + ".png"); print(base + ".png")

    # 抽屉态: 必须用非动画路径 —— 没有事件循环推进动画, 否则抽屉停在起点,
    # 截出来的 PNG 里根本看不到抽屉
    win._show_history()
    win._history_drawer.open(animate=False)
    app.processEvents()
    win.grab().save(base + "_drawer.png"); print(base + "_drawer.png")
    win.close()


if __name__ == "__main__":
    main()
```

**若 `MainWindow(cfg)` 在离屏环境启动时触发网络/定时器导致卡住**：不要改生产代码去迁就脚本，改为在脚本里 `win = MainWindow.__new__(MainWindow)` 手工调用 `__init__` 中被预览需要的部分行不通时，退而渲染"Rail + 空聊天区"的组合件。**先把实际情况跑出来再决定**，把结论写进脚本头部注释。

- [ ] **Step 2: 跑预览**

```bash
"/c/Program Files/Python312/python.exe" scripts/preview_main.py silver_wolf dark
"/c/Program Files/Python312/python.exe" scripts/preview_main.py silver_wolf light
```
Expected: 4 个 PNG 落盘

- [ ] **Step 3: 人工目检并记录**

用视觉核对每张图：图标栏是否 46px、抽屉是否贴图标栏右缘且不盖住角色头部、深浅两色是否可读。把发现的问题记进提交信息。

- [ ] **Step 4: 文档同步**

- `模块清单.md`：`src/gui/` 文件数刷新；新增 `layout_breakpoints.py` / `glass_drawer.py` 两条；`memory_view.py` 从"孤儿"移出（第五节孤儿表只剩 `audio_routing_service.py` / `rvc_service.py`）
- spec §4.1：在"图标栏（46px）"条目后补一句落地说明：「**设置面板仍在右侧滑出**（§6.3 只列 persona/data/history 三个面板；用户 2026-09-10 确认）；抽屉顶边 = 标题栏 42 + 角色头部 78 = 120px，不得盖住二者」

- [ ] **Step 5: 提交**

```bash
git add scripts/preview_main.py 模块清单.md docs/
git commit -m "docs(ui): P3A-6 主窗口预览脚本 + 模块清单/规格同步"
```

---

## Self-Review 记录

**1. Spec 覆盖核对（§4.1/§4.2/§6.3）:**

| spec 要求 | 落在哪个 Task |
|---|---|
| 图标栏 46px | Task 3 |
| 图标栏项：角色(头像)/历史/记忆/设置 | Task 3（记忆的实现在 Task 5） |
| 底部固定"游戏模式" | **未覆盖** — 与输入行工具组里的"游戏模式"重复（spec §4.1 两处都写了）。见下「待澄清」 |
| "⋯"收纳低频入口 | Task 3（数据仪表盘 + 新建会话） |
| 抽屉从图标栏右侧滑出、250ms、宽 320-420 | Task 2（几何）+ Task 4（接入）；三个宽度 330/420/340 全在 320-420 内 |
| 覆盖而非挤压聊天 | Task 2（抽屉是浮动子件，不进 layout，天然覆盖） |
| 点击遮罩/Esc 关闭 | 遮罩 → Task 2；**Esc → P3B** |
| ⩾1200 / 800–1200 / <800 断点 | Task 1（规则）+ Task 4 Step 6（应用）；输入行工具组收缩的**界面落地在 P3B** |
| §6.3 用 `QSplitter`→固定布局 | 现状本就无 `QSplitter`（全仓只有 `persona_view.py:216` 一个，与主窗口无关），故无需改动 |

**待澄清（不阻塞本计划）:** spec §4.1 说图标栏底部"固定游戏模式"，但同一条又说输入行工具组含"游戏模式"。当前实现是 `chat_view.game_mode_button` + `Ctrl+G`。本计划**不新增**图标栏游戏模式按钮，避免同一开关出现两个入口；P3B 做输入行时一并确认。

**2. Placeholder 扫描:** 已逐条检查——无 TBD/TODO；每个改代码的 Step 都给了可直接粘贴的代码或精确的 before→after 描述。（初稿里 Task 3 Step 4 有一处 `RAIL_WIDTH_PX` 笔误与 `theme().neon_cyan` 旧令牌残留，已在定稿前就地修正为 `RAIL_WIDTH` 与 `resolved_tokens()["primary"]`。）

**3. 类型/命名一致性:** `drawer_geometry` 返回 `DrawerGeom(width, height, start_x, start_y, end_x, end_y)`；Task 4 只用 `drawer_top()` 与 `drawer_geometry`，字段名一致。`_rebuild_drawer_content(attr, builder, refresher)` 三处调用签名一致。`_DRAWER_WIDTHS` 的键是抽屉属性名（`_persona_drawer` / `_data_drawer` / `_history_drawer` / `_memory_drawer`），Task 4 与 Task 5 一致。

---

## 为什么拆成 P3A / P3B

writing-plans skill 的要求是「每个 Task 给出可直接执行的完整代码，不留占位」。P3 全量（布局骨架 + 聊天气泡 + 输入行 + 键盘）跨两个独立子系统，且后者的宿主文件（`chat_view.py` 1200+ 行）会被 P3A 改动布局后**再次变动**。在没读到 P3A 落地后的真实代码前写 P3B 的逐行代码，只能是编造。

因此拆为：

- **P3A（本文件）** — 布局骨架。产出可运行、可验收的新布局（Rail + 抽屉 + 断点 + 记忆视图），自身完整。
- **P3B（待写）** — 聊天区与输入行换皮：气泡走 `GlassAiBubble`/`GlassUserBubble` 契约（`bubble_me_stops` 渐变 130°、`bubble_me_text`；AI 气泡 = `bg_card` + 角色色 22% 描边）；统一 `_add_message` / `_add_message_at_top` / `display_stream_start` 三处重复实现；修 `src/utils/markdown_renderer.py:35` 的 `is_dark = t.scanline_enabled` **死分支**（两套主题该值都是 `False` → 深色下 markdown 一直按浅色取色）与其**全硬编码色值**；输入行工具组按 `layout_breakpoints.visible_input_tools()` 落地；Esc / Ctrl+1..4 快捷键。

**P3A 终审交接下来的 P3B/P4 待办（2026-09-11 整合终审）：**

- **断点三件产物在 P3A 里零消费**（A8）：`_layout_mode` 只被写、无读者；`visible_input_tools` 与 `CHAT_MAX_WIDTH` 全仓无生产调用点。即 spec §8.3「断点行为符合 §4.2」目前**只有规则、没有行为** —— P3A 结束时把窗口从 3000px 拖到 700px，界面没有任何变化。P3B 消费它们时，`CHAT_MAX_WIDTH` 那条门禁才有意义（现在等于"用门禁钉一个还不存在的功能"）。
- **`Esc` 的归属已过期**（C3）：本文档 Self-Review 里写「Esc → P3B」，但 P3A-4 已经实现了（`main_window.py` 的 `QShortcut(Qt.Key_Escape, ...)`）。P3B 清单里要把它拆出去，别重复实现。
- **`_DRAWER_WIDTHS` 号称"唯一真相"但有两处绕过**（C6）：`_update_persona_ui` 与 `_new_session_from_sidebar`。
- **死 import**（C5，P3A **之前**就存在，非本阶段引入）：`main_window.py` 的 `get_global_stylesheet` / `get_sidebar_nav_style` / `QParallelAnimationGroup` / `QSequentialAnimationGroup` / `QFont`；其中 `styles.get_sidebar_nav_style` 与 `styles.get_global_stylesheet` 全仓零消费者。
- **仍未纳入门禁的行为**（终审 §3 明确列出）：`_show_*` 直呼时的互斥、抽屉内容点缀色是否跟随角色、抽屉头部/历史列表仍用旧 Theme 令牌、抽屉底边与内容区底边的关系。
  - **P3A-6 收口轮已处理其中三条**（2026-09-11）：抽屉 chrome 点缀色改令牌层并由 `#GlassDrawerTitle` 契约统一、切角色重开还开着的抽屉（门禁 `test_open_drawers_follow_the_persona_accent` 四只全测）；历史列表底改 `overlay_bg`；抽屉 left/top 改**必填**并把"底边取 host.height()"的理由写进 `drawer_geometry` docstring。
  - **仍未处理**：`_show_*` 直呼时的互斥（本轮只把预览脚本改成走 `_on_nav_history`，生产入口没动）、抽屉内容面除标题外的点缀色（角色卡片的 `_PERSONA_INFO["color"]` 等）。
- **P4 侧**：`scripts/preview_main.py` 头部已维护 a~e 五条（标题栏烘焙色、角色头部 tagline 1.77:1、历史抽屉内容面旧皮肤、聊天区/输入行旧主题、「⋯」指示三角）。终审另补两条：**浅色档角色头部青色徽记 1.22:1**（`NeonBadge`：accent on `color_alpha(accent,15)`）、历史抽屉视口豁免在 P4 换皮时应收紧。

- **【度量口径·重要】`test_rail_text_is_readable_on_its_own_background` 量的是「声明的」调色板墨色，不是渲染像素 —— 这是刻意的，不要改成像素测法。**
  实测（P3A 终验）：`⋯` 按钮声明墨 `#b6c2cf`/`#4b5563` → 门禁报 8.14:1 / 7.12:1；而**渲染后最深像素**只有 `#82879b` / `#8b919c` → 4.13:1 / **2.99:1**。
  原因不是缺陷：Windows 下该字形走 **ClearType 亚像素抗锯齿**（8 倍放大可见每个点带蓝/橙/红色边），三通道各自偏移，**没有任何像素达到满墨**；逐像素 RGB 对比度在这种小字形上天然低估，而人眼是按三通道积分的。所以"声明色"反而是更稳的度量口径。
  若将来有人拿像素测法复核这条门禁、看到 2.99:1 就以为坏了 —— 那是测法不适配，不是回归。放大对比工具：整窗 grab 后 `img.copy(QRect(...))` 再 `scaled(w*8, h*8, Qt.FastTransformation)`（本阶段用过，脚本是一次性的未入库）。

**P3B 需一并决定：`Ctrl+P` 的开合语义。** P3A-3 修掉了一个潜伏崩溃——`main_window.py:234` 原本是 `lambda: self._nav_buttons["persona"].toggle()`，而新 Rail 的 `_nav_buttons` 只有 `history/memory/settings`，按下 `Ctrl+P` 必然 `KeyError`。当时改为 `lambda: self._on_nav_persona(None)`（恒开）。差异是"抽屉已开时再按 Ctrl+P 不会关"。P3A-3 时判为可接受（抽屉另有遮罩点击与关闭按钮两条关闭路径，且新 Rail 已无 persona 按钮需要同步勾选态）；重接快捷键时一并定夺是否恢复 toggle。

P3B 在 P3A 合并后开写。
