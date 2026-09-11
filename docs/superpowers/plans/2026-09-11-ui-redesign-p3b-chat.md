# UI 重设计 · P3B 聊天区 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把聊天区从旧主题迁到玻璃令牌层——气泡改用契约（`GlassUserBubble` 角色色渐变 / `GlassAiBubble` 角色色 22% 描边），删掉 ~130 行死代码，把两条重复的消息渲染路径收敛成一条，并让 markdown 渲染不再吃 30 个硬编码色。

**Architecture:** 三件事。① **删除**：`display_stream_*` 整块是死代码（唯一入口 `display_stream_start` 全仓零调用者，`display_stream_end` 只在两处错误路径被调且因 `_stream_bubble` 永不设置而必然早退）。② **收敛**：`_add_message`（追加）与 `_add_message_at_top`（顶部插入）是同一段代码的两份拷贝，宽度公式/圆角/padding/阴影/贴纸四处不一致 → 抽成 `_render_message(..., at_top=False)`。③ **换皮**：气泡认领 QSS 契约，取色从旧 `Theme` 换到 `resolved_tokens()`；角色渐变由 `BUBBLE_ME_ANGLE` 经纯函数换算成 QSS 的 `qlineargradient` 坐标。

**Tech Stack:** PyQt5 QSS（`qlineargradient`）· 离屏渲染（`QT_QPA_PLATFORM=offscreen`）· pytest

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §5（AI 气泡 / 用户气泡 / 时间戳）、§9（气泡文字对比度门禁）

**前置状态:** P3A 完成（提交 `2f7bdcf`，137 测试全绿）。玻璃契约 16 个见 `glass_decor.OBJECT_NAMES`。

**范围外（P3C 另写）:** 输入行（`_style_input_box` / `tool_menu_btn` / `image_btn` / `send_btn` / `char_count` 四处内联 QSS 的迁移与刷新路径）、`Ctrl+Enter` / `Ctrl+1..4` 快捷键、`Esc` 中止朗读、`WaveformWidget` 换色、断点工具组落地（`visible_input_tools`）。

**已确认的既有行为（不需要动，P3B 依赖它）:** 切主题（`_on_theme_switch → apply_theme`）与切角色（`_animate_persona_transition → on_faded_out`）**都会** `clear_messages() + load_messages()` 重建气泡 —— 所以气泡只要在渲染时读当前令牌，就会自动跟随，无需新增刷新路径。

---

## File Structure

- Modify: `src/gui/chat_view.py` — 删死代码、收敛渲染路径、气泡换皮（本阶段主战场）
- Modify: `src/gui/glass_decor.py` — 新增 4 个气泡契约 + 渐变行换算
- Modify: `src/gui/design_tokens.py` — 新增 `bubble_gradient_line()`（纯函数）+ `AI_BUBBLE_BORDER_ALPHA`
- Modify: `src/utils/markdown_renderer.py` — 去硬编码色 + 修 `is_dark` 死分支
- Modify: `tests/test_glass_decor.py` — 契约/子规则/rgba 白名单
- Modify: `tests/test_design_tokens.py` — 渐变行换算的纯函数门禁
- Create: `tests/test_chat_glass.py` — 聊天区渲染门禁（像素级 + 结构级）
- Create: `scripts/preview_chat.py` — 聊天区三态预览（用户+AI+连续消息+贴纸）
- Modify: `模块清单.md`、spec §5（补落地的契约名）

---

### Task 1: 删死代码 + 修两个既有 bug

**Files:**
- Modify: `src/gui/chat_view.py:1121-1249`（删整块）、`:976-1114`（修贴纸丢失）、`:660-671`（合并相同分支）
- Modify: `src/gui/main_window.py:1653,1658`（删两处 `display_stream_end` 调用）
- Test: `tests/test_chat_glass.py`（新建）

**背景（必须先理解）:** `display_stream_start` / `display_stream_chunk` / `_flush_stream_chunk` **全仓零调用者**；`display_stream_end` 被 `main_window.py:1653`（超时）与 `:1658`（异常）调用，但它首行是 `if not hasattr(self, '_stream_bubble') or not self._stream_bubble: return`，而 `_stream_bubble` 只在 `display_stream_start` 里被设置 → **它必然早退，是空操作**。

**同时修两个既有 bug：**
1. `_add_message_at_top:993-996` 解析了 `sticker_paths` 却**从未渲染** → 向上滚动加载的历史消息**贴纸全部丢失**。
2. `_add_message:664-671` 的 `if isinstance(bubble, QTextBrowser): ... else: ...` **两个分支代码逐字相同**。

- [ ] **Step 1: 写失败测试**

创建 `tests/test_chat_glass.py`：

```python
"""聊天区渲染门禁(P3B)

与 test_smoke_glass.py 的分工: 那个测玻璃组件的通用契约, 这个专测聊天区
(气泡/时间戳/分隔线/加载更多)的**渲染结果**。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def chat(qapp, tmp_path, monkeypatch):
    """真实 ChatView(离屏) —— 只建聊天区, 不建整个主窗口

    ChatView 构造需要 chat_manager(取会话/人设), 这里给一个最小替身:
    气泡渲染只用到 current_session.persona_id 与 storage, 不需要真数据库。
    """
    import json
    from src.gui import styles
    from src.gui.chat_view import ChatView
    from src.core import chat_manager as _cm
    from src.models.config import ConfigManager as _Cfg
    from src.services.storage_service import StorageService as _SS

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = _Cfg(str(tmp_path / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)      # 不走 __init__(免连库)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(str(tmp_path / "chats.db"))
    manager.current_session = None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)          # 签名是 (chat_manager, config_manager)
    view.resize(900, 600)
    yield view
    view.close()
    view.deleteLater()


def test_streaming_block_is_gone(chat):
    """流式渲染整块已删除 —— 它是死代码(唯一入口零调用者)

    `display_stream_end` 被 main_window 两处错误路径调用, 但它首行就
    `if not self._stream_bubble: return`, 而 `_stream_bubble` 只在
    `display_stream_start` 里设置(零调用者) → 必然早退。删掉整块后,
    那两处调用也必须一并删掉, 否则 AttributeError。
    """
    from src.gui.chat_view import ChatView
    for name in ("display_stream_start", "display_stream_chunk",
                 "_flush_stream_chunk", "display_stream_end"):
        assert not hasattr(ChatView, name), f"{name} 还在(应为死代码已删)"

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "src", "gui", "main_window.py"),
               encoding="utf-8").read()
    assert "display_stream" not in src, "main_window 还在调已删除的方法"


def test_at_top_renders_stickers(chat, tmp_path, monkeypatch):
    """顶部插入的历史消息必须渲染贴纸 —— 原来解析了 sticker_paths 却从不使用

    `_add_message_at_top:993-996` 调了 parse_stickers 拿到路径, 但下面没有
    任何渲染代码 → 向上滚动加载的历史消息贴纸全部丢失。
    """
    from PyQt5.QtGui import QColor, QPixmap
    from PyQt5.QtWidgets import QLabel
    from src.services import sticker_service

    # 造一张真贴纸, 并让 parse_stickers 返回它
    sticker = tmp_path / "sticker.png"
    px = QPixmap(32, 32)
    px.fill(QColor(255, 0, 255))          # fill() 不收 int, 必须给 QColor
    assert px.save(str(sticker))

    # ⚠️ 必须 patch **源模块**: chat_view 里是函数内 `from ..services.sticker_service
    # import parse_stickers`(局部 import), 模块上根本没有这个名字 ——
    # patch `chat_view.parse_stickers` 会 AttributeError。
    monkeypatch.setattr(sticker_service, "parse_stickers",
                        lambda text, persona: (text, [str(sticker)]))

    chat._add_message_at_top("assistant", "[贴纸]", "银狼")
    chat.grab()

    with_pixmap = [w for w in chat.findChildren(QLabel)
                   if w.pixmap() is not None and not w.pixmap().isNull()]
    assert with_pixmap, "顶部插入的消息没有渲染贴纸(parse_stickers 的返回值被丢弃)"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: FAIL — `AssertionError: display_stream_start 还在(应为死代码已删)` 与 `顶部插入的消息没有渲染贴纸`

- [ ] **Step 3: 删死代码**

删除 `src/gui/chat_view.py` 的 `display_stream_start`（1121）、`display_stream_chunk`（1192）、`_flush_stream_chunk`（1206）、`display_stream_end`（1220）四个方法**整块**（到 1249 行结束，含 `display_stream_end` 尾部把 `self._stream_bubble = None` 那几行）。

同时删除 `src/gui/main_window.py:1653` 与 `:1658` 两行 `self.chat_view.display_stream_end()`（保留其后的 `logger.warning` / `display_ai_response` / `Toast.error` 等原有逻辑）。

- [ ] **Step 4: 修两个 bug**

`src/gui/chat_view.py:660-671` 的两个相同分支合并为一处：

```python
        # 右键菜单
        bubble.setContextMenuPolicy(Qt.CustomContextMenu)
        bubble._msg_role = role
        bubble._msg_content = content
        bubble.customContextMenuRequested.connect(
            lambda pos, b=bubble: self._show_msg_context_menu(pos, b)
        )
```

`_add_message_at_top` 里补贴纸渲染（**照抄 `_add_message:689-700` 的那段**，插到它原来解析 `sticker_paths` 之后、组装之前的位置）：

```python
        # 贴纸图片 —— 原实现解析了 sticker_paths 却从不渲染, 历史消息贴纸全丢
        for spath in sticker_paths:
            sticker_label = QLabel()
            sticker_label.setStyleSheet("background: transparent; border: none;")
            sticker_label.setAlignment(Qt.AlignLeft)
            px = QPixmap(spath)
            if not px.isNull():
                sticker_size = 120
                scaled = px.scaled(sticker_size, sticker_size, Qt.KeepAspectRatio,
                                   Qt.SmoothTransformation)
                sticker_label.setPixmap(scaled)
                sticker_label.setFixedSize(scaled.size())
                content_col.addWidget(sticker_label)
```

（`content_col` 在该方法里的变量名以实际代码为准；`QPixmap` 已在该文件导入。）

- [ ] **Step 5: 跑测试确认通过**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: `2 passed`

再跑全量确认没打破别的：
```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `139 passed`（137 + 2）

- [ ] **Step 6: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/gui/chat_view.py src/gui/main_window.py tests/test_chat_glass.py && git commit -m "refactor(ui): P3B-1 删流式死代码(~130行) + 修顶部插入丢贴纸/重复分支"
```

---

### Task 1b: 修 `AvatarLabel` 类级状态（P3B-1 实测暴露的生产缺陷）

**Files:**
- Modify: `src/gui/chat_widgets.py`（`_instances` / `_tick_all` / `__del__`）
- Test: `tests/test_chat_glass.py`

**背景（P3B-1 实测，非本阶段引入）:** `AvatarLabel._instances` 的注释写着"弱引用在 `__del__` 中清理"，但它**是强引用列表** —— 强引用让 `__del__` **永不触发**，于是列表只增不减。

**实测的生产后果**（探针：建 ChatView → 加 3 轮消息 → `clear_messages()` → 销毁视图 → 让共享定时器跑 6 拍）：

```
加消息后 _instances = 6
clear_messages 后 _instances = 6      ← 被清除消息里的头像没被移出表
视图销毁后 _instances = 6 (timer 仍 active)

RuntimeError: wrapped C/C++ object of type AvatarLabel has been deleted
  File "src/gui/chat_widgets.py", line 51, in _tick_all
    if av.isVisible():
（每 100ms 一次, 每秒 10 次, 永不停止）
```

**触发条件很平常**：切角色（`_animate_persona_transition`）与切主题（`apply_theme`）都会 `clear_messages()` 销毁消息控件，包括头像 —— 之后共享定时器就对着死对象调 `isVisible()`。1. **日志刷屏**（10 次/秒）；2. **潜在 abort**（PyQt5 对 Qt 回调里未捕获异常会 `qFatal`，当前只是被 logger excepthook 兜住）；3. **内存泄漏**（所有历史头像永不释放）；4. **性能**：`_tick_all` 每拍遍历一个只增不减的列表。

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_chat_glass.py`：

```python
def test_dead_avatars_do_not_break_the_shared_timer(chat, qapp):
    """头像被销毁后, 类级共享定时器不得对着死对象调用

    AvatarLabel._instances 是**类级强引用表**(注释误写"弱引用"), 强引用让
    __del__ 永不触发 → 表只增不减; 而共享 100ms 定时器会对表里每个头像调
    isVisible()。切角色/切主题都会 clear_messages() 销毁头像, 于是每秒 10 次
    RuntimeError(实测), 且被 logger excepthook 兜住——换掉 hook 就会 abort。
    """
    from PyQt5.QtCore import QEvent
    from src.gui.chat_widgets import AvatarLabel

    chat._add_message("user", "一条消息", "银狼")     # 建出头像
    chat.grab()
    assert AvatarLabel._instances, "没建出头像, 本测试失去意义"

    chat.clear_messages()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)   # 真的删掉 C++ 对象

    # 直接调 _tick_all —— 定时器回调里抛异常在生产会 abort, 这里必须不抛
    AvatarLabel._tick_all()

    # 表里不该继续留着已经死掉的对象(否则每拍都白跑一遍)
    live = [av for av in AvatarLabel._instances if not __import__("PyQt5.sip", fromlist=["x"]).isdeleted(av)]
    assert len(live) == len(AvatarLabel._instances), \
        f"_instances 里仍有 {len(AvatarLabel._instances) - len(live)} 个已销毁对象"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py::test_dead_avatars_do_not_break_the_shared_timer -q
```
Expected: FAIL — `RuntimeError: wrapped C/C++ object of type AvatarLabel has been deleted`

- [ ] **Step 3: 修**

`src/gui/chat_widgets.py`：
1. 顶部 `import weakref`（若未导入）；
2. `_instances` 改为**弱引用表**并订正注释：
```python
    _instances: list = []  # weakref.ref[AvatarLabel] —— 见 _tick_all/_register
```
3. `__init__` 里 `AvatarLabel._instances.append(self)` → `AvatarLabel._instances.append(weakref.ref(self))`，并删掉 `__del__` 里那段 remove（弱引用表不需要它；`__del__` 若还有别的用途就保留其余部分）；
4. `_tick_all` 改成"跳过已死、顺手清表"：
```python
    @classmethod
    def _tick_all(cls):
        """100ms 心跳: 只刷新可见头像

        ⚠️ 两个守卫都不能省(实测):
        - `ref()` 为 None: Python 侧已回收
        - `sip.isdeleted(av)`: Python 包装还活着但 **C++ 对象已被销毁**
          (切角色/切主题会 clear_messages() 销毁消息控件)。缺这个守卫时,
          `av.isVisible()` 每 100ms 抛一次 RuntimeError —— 在 Qt 定时器回调里
          抛未捕获异常, PyQt5 会调 qFatal 中止进程。
        """
        from PyQt5 import sip
        cls._shared_phase += 0.08
        if cls._shared_phase > 6.28:
            cls._shared_phase = 0.0
        alive = []
        for ref in cls._instances:
            av = ref() if isinstance(ref, weakref.ref) else ref
            if av is None or sip.isdeleted(av):
                continue
            alive.append(ref)
            if av.isVisible():
                av.update()
        if len(alive) != len(cls._instances):
            cls._instances[:] = alive        # 顺手清掉死引用, 表不再只增不减
```

- [ ] **Step 4: 跑测试**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `140 passed`（139 + 1）

**并复跑 P3B-1 的探针口径**（建视图 → 加消息 → clear → 销毁 → 跑 6 拍），确认**不再有 RuntimeError**、且 `_instances` 会随消息清理而下降。把探针输出贴进汇报。

- [ ] **Step 5: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/gui/chat_widgets.py tests/test_chat_glass.py && git commit -m "fix(ui): P3B-1b AvatarLabel 类级状态改弱引用+死对象守卫(修每秒10次RuntimeError与无界泄漏)"
```

---

### Task 2: 渐变换算纯函数 + 气泡契约

**Files:**
- Modify: `src/gui/design_tokens.py`（`bubble_gradient_line` + `AI_BUBBLE_BORDER_ALPHA`）
- Modify: `src/gui/glass_decor.py`（4 个契约）
- Test: `tests/test_design_tokens.py`、`tests/test_glass_decor.py`

**背景:** `BUBBLE_ME_ANGLE = 130` 与 `bubble_me_stops` 目前**零消费**（全仓只有 design_tokens 自己引用）。P3B 是第一个消费者。QSS 的 `qlineargradient` 要的是单位坐标 `(x1,y1,x2,y2)`，而令牌给的是 CSS 角度，需要一个换算函数。

- [ ] **Step 1: 写失败测试（纯函数）**

追加到 `tests/test_design_tokens.py`：

```python
def test_bubble_gradient_line_from_angle():
    """CSS 角度 → QSS qlineargradient 单位坐标

    口径: CSS 0° 指向上方、顺时针为正; Qt 的 y 轴向下, 故方向的 y 分量取负。
    取过中心、两端各 0.5 单位的线段(包围盒是单位正方形, 这足以表达方向)。
    """
    from src.gui.design_tokens import BUBBLE_ME_ANGLE, bubble_gradient_line

    # 四个正交方向(易核对)
    assert bubble_gradient_line(0) == (0.5, 1.0, 0.5, 0.0)      # 向上: 底→顶
    assert bubble_gradient_line(90) == (0.0, 0.5, 1.0, 0.5)     # 向右: 左→右
    assert bubble_gradient_line(180) == (0.5, 0.0, 0.5, 1.0)    # 向下: 顶→底
    assert bubble_gradient_line(270) == (1.0, 0.5, 0.0, 0.5)    # 向左: 右→左

    # 默认参数 = BUBBLE_ME_ANGLE(=130), 且四点都在单位盒内
    line = bubble_gradient_line()
    assert line == bubble_gradient_line(BUBBLE_ME_ANGLE)
    assert all(0.0 <= v <= 1.0 for v in line)
    # 130° 是"向右下" —— 起点在左上、终点在右下
    x1, y1, x2, y2 = line
    assert x1 < 0.5 < x2 and y1 < 0.5 < y2


def test_ai_bubble_border_alpha_is_spec_value():
    """spec §5: AI 气泡描边 = 角色色 22% 透明"""
    from src.gui.design_tokens import AI_BUBBLE_BORDER_ALPHA
    assert AI_BUBBLE_BORDER_ALPHA == 0.22
```

追加到 `tests/test_glass_decor.py` 的 `test_required_subrules_present` 的 `required` 列表：

```python
        # P3B 聊天气泡
        "#GlassUserBubble", "#GlassAiBubble",
        "#GlassBubbleTime", "#GlassBubbleName",
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py tests/test_glass_decor.py -q
```
Expected: FAIL — `ImportError: cannot import name 'bubble_gradient_line'` 与 `子规则缺失: ['#GlassUserBubble', ...]`

- [ ] **Step 3: 写纯函数**

在 `src/gui/design_tokens.py` 顶部加 `import math`（该文件是纯 stdlib，这是允许的），并在 `BUBBLE_ME_ANGLE` 定义之后加：

```python
# spec §5: AI 气泡描边 = 角色色 22% 透明
AI_BUBBLE_BORDER_ALPHA = 0.22


def bubble_gradient_line(angle_deg: float = BUBBLE_ME_ANGLE) -> tuple:
    """CSS 角度 → QSS qlineargradient 的单位坐标 (x1, y1, x2, y2)

    CSS 约定: 0° 指向上方, 顺时针为正。Qt 的 y 轴向下, 故方向的 y 分量取负
    (等价于取 CSS 角度的负值 —— 但直接按分量算更直白, 免得多一次换算)。
    取过中心、两端各 0.5 单位的线段: 包围盒是单位正方形, 这足以表达方向,
    与 CSS 那种"按包围盒对角线放大到恰好覆盖四角"的取法在视觉上一致。

    纯 stdlib, 无 Qt —— 与 BUBBLE_ME_ANGLE 同文件, 保证角度只有一个真相源。
    """
    rad = math.radians(angle_deg)
    dx, dy = math.sin(rad), -math.cos(rad)
    return (round(0.5 - dx / 2, 4), round(0.5 - dy / 2, 4),
            round(0.5 + dx / 2, 4), round(0.5 + dy / 2, 4))
```

- [ ] **Step 4: 加四个契约**

在 `src/gui/glass_decor.py` 顶部 import 段加：

```python
from .design_tokens import AI_BUBBLE_BORDER_ALPHA, bubble_gradient_line
```

（`glass_decor` 目前模块级零 import 是刻意的 —— 为保持"零 Qt 依赖"。`design_tokens` 是纯 stdlib，所以这条 import **不引入 Qt**，不违反该约定；请在 import 上方加一行注释说明这一点。）

`OBJECT_NAMES` 追加 `"GlassUserBubble"`、`"GlassAiBubble"`、`"GlassBubbleTime"`、`"GlassBubbleName"`；模块 docstring 的契约表同步补这四条。

`glass_qss` 里在「卡片/分组」段之后追加：

```python
    gx1, gy1, gx2, gy2 = bubble_gradient_line()
    me0, me1 = t['bubble_me_stops']
    return f"""
    ...
/* ── 聊天气泡 ── 用户气泡=角色专属色渐变(spec §5: 四角色统一 130°);
   AI 气泡=卡片底 + 角色色 22% 描边; 尖角分别朝右下/左下(spec §5) */
#GlassUserBubble {{
    background: qlineargradient(x1:{gx1}, y1:{gy1}, x2:{gx2}, y2:{gy2},
                                stop:0 {me0}, stop:1 {me1});
    color: {t['bubble_me_text']};
    border: none;
    border-radius: {r['bubble']}px {r['bubble']}px {r['bubble_tail']}px {r['bubble']}px;
    padding: 10px 12px;
}}
#GlassAiBubble {{
    background: {t['bg_card']};
    color: {t['text_primary']};
    border: 1px solid {_rgba_from_hex(p, AI_BUBBLE_BORDER_ALPHA)};
    border-radius: {r['bubble']}px {r['bubble']}px {r['bubble']}px {r['bubble_tail']}px;
    padding: 10px 12px;
}}
#GlassBubbleTime {{ color: {t['text_hint']}; background: transparent; border: none; }}
#GlassBubbleName {{ color: {t['text_secondary']}; background: transparent; border: none; }}
"""
```

（`gx1..gy2` 与 `me0/me1` 那两行放在 `glass_qss` 顶部的 `p` / `r` / `glow` 之后。`return f"""` 之后的内容按现有文件的顺序插入，不要破坏既有段落。）

- [ ] **Step 5: 扩 rgba 白名单**

`tests/test_glass_decor.py::test_qss_uses_accent_from_tokens` 里的 `allowed_rgba` 现在只允许 `_rgba_from_hex(t["primary"], 0.10)`；本任务引入了第二档 alpha：

```python
        allowed_rgba = {v for v in t.values() if isinstance(v, str) and v.startswith("rgba(")} \
                     | {_rgba_from_hex(t["primary"], 0.10),
                        _rgba_from_hex(t["primary"], dt.AI_BUBBLE_BORDER_ALPHA)}
```

- [ ] **Step 6: 跑测试**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `142 passed`（140 + 2）

**若 `test_geometry_values_are_derived_or_whitelisted` 或 `test_non_radius_geometry_is_whitelisted` 变红**：气泡的 `padding: 10px 12px` 与 `border-radius` 用的是令牌，应已通过；若 `10px`/`12px` 不在几何白名单里，把它们加进 `ALLOWED`（该白名单本来就在 P2 为同类值开过口子）。如实报告你改了什么、为什么。

- [ ] **Step 7: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/gui/design_tokens.py src/gui/glass_decor.py tests/ && git commit -m "feat(ui): P3B-2 渐变换算纯函数 + 四个聊天气泡契约"
```

---

### Task 3: 收敛两条渲染路径（纯重构，行为等价）

**Files:**
- Modify: `src/gui/chat_view.py:515-732`（`_add_message`）、`:976-1114`（`_add_message_at_top`）
- Test: `tests/test_chat_glass.py`

**背景:** 两条路径是同一段代码的两份拷贝，差异全是意外分叉。收敛后 `_add_message` / `_add_message_at_top` 变成两行转发。

**⚠️ 本任务是纯重构，不改取色、不改外观** —— 取色迁移在 Task 4。这样"行为是否等价"和"外观是否变了"两个问题可以分开验证。

**已知差异（收敛时按"留住 `_add_message` 的口径"处理，因为它是用户日常走的那条）：**

| 项 | `_add_message`（保留） | `_add_message_at_top`（并入） |
|---|---|---|
| row 边距 | `(16, vm, 20, vm)`，vm=1/5 | `(8,4,8,4)` |
| row 间距 | 8 | 12 |
| 头像列宽/margins | 42 / `(0,2,6,0)` | 48 / `(4,0,4,0)` |
| 头像尺寸 | 34 | 36 |
| inner 间距 | 4 | 12 |
| 宽度公式 | `fontMetrics` + 520 封顶（用户）/ `idealWidth` 探测（AI） | 逐行取 max + 52，560 封顶 |
| 圆角/padding | 10px 圆角、`10px 12px` padding | 18px 圆角、`12px 18px` padding |
| 阴影 | 有 | 无 |
| 贴纸 | 渲染 | （Task 1 已补） |
| 滚动 | 追加后滚到底 | 不滚（保持在当前位置） |

- [ ] **Step 1: 写失败测试（结构等价）**

追加到 `tests/test_chat_glass.py`：

```python
def _row_signature(chat, row_widget):
    """一条消息行的结构指纹: 控件类名 + objectName + 尺寸, 按树序"""
    from PyQt5.QtWidgets import QWidget
    sig = []
    for w in [row_widget] + row_widget.findChildren(QWidget):
        sig.append((type(w).__name__, w.objectName(), w.width(), w.height()))
    return sig


def test_both_entry_points_render_the_same_shape(chat):
    """追加与顶部插入必须产出同构的消息行 —— 收敛前它们是两份拷贝

    差异(边距/头像尺寸/圆角/宽度公式/阴影)全是意外分叉: 同一条消息从
    底部追加与从顶部插入, 长得不一样(有阴影 vs 无阴影, 10px vs 18px 圆角)。
    """
    chat._add_message("user", "同一条消息", "银狼")
    chat._add_message_at_top("user", "同一条消息", "银狼")
    chat.grab()

    # msg_layout 末尾有一个 addStretch（构造后 count 已是 1，加两条消息后是 3），
    # 它对 .widget() 返回 None —— 必须过滤掉
    rows = [chat.msg_layout.itemAt(i).widget() for i in range(chat.msg_layout.count())]
    rows = [r for r in rows if r is not None]
    assert len(rows) >= 2, f"没渲染出两条消息行: {len(rows)}"

    a, b = _row_signature(chat, rows[0]), _row_signature(chat, rows[-1])
    # 尺寸可能因插入位置不同而略有差异, 只比结构(类名+objectName 序列)
    shape_a = [(c, n) for c, n, _, _ in a]
    shape_b = [(c, n) for c, n, _, _ in b]
    assert shape_a == shape_b, f"两条路径的消息行结构不同:\n 追加={shape_a}\n 顶部={shape_b}"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py::test_both_entry_points_render_the_same_shape -q
```
Expected: FAIL（两条路径的控件树结构不同）

- [ ] **Step 3: 抽 `_render_message`**

把 `_add_message` 的整个函数体（515-732）改名为 `_render_message(self, role, content, persona_name=None, timestamp=None, *, at_top=False)`，并做四处改动：

1. **插入位置**（原 731 行）：
```python
        if at_top:
            self.msg_layout.insertWidget(0, row)
        else:
            self.msg_layout.insertWidget(self.msg_layout.count() - 1, row)
            QTimer.singleShot(80, self._scroll_bottom_cached)
```
（顶部插入**不滚动** —— 用户正在看上面的历史，滚动会把他甩走。）

2. **`is_continuation` 与时间分隔线**：`at_top` 时**不做**连续消息合并与 5 分钟分隔判断（那套状态 `_last_msg_role/_last_msg_time/_last_sep_time` 是"顺着往下追加"的语义，顶部插入历史会把它搅乱）：
```python
        is_continuation = False
        if not at_top:
            # …原有的连续消息/时间分隔判断…（原 522-539 行整段搬进来）
```

3. **贴纸渲染**：Task 1 已给两条路径都补上，这里合并成一份（在 `content_col` 建好之后）。

4. **两个入口变成两行转发**：
```python
    def _add_message(self, role, content, persona_name=None, timestamp=None):
        """追加一条消息到底部(发送/收到/同步都用它)"""
        self._render_message(role, content, persona_name, timestamp, at_top=False)

    def _add_message_at_top(self, role, content, persona_name=None, timestamp=None):
        """在顶部插入一条消息(向上滚动加载更早的历史)"""
        self._render_message(role, content, persona_name, timestamp, at_top=True)
```

然后**删除** `_add_message_at_top` 的旧实现（976-1114）。

**保留原有的注释与常量**（`MAX_BUBBLE` / `PAD_H` / `PAD_V` / `_add_shadow` / 右键菜单 / 头像列 / inner 组装 / 左右分支），只在必要处按上面四条改动。

- [ ] **Step 4: 跑测试**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: `3 passed`

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `143 passed`（142 + 1）

- [ ] **Step 5: 目检确认外观没变（纯重构的验收）**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" scripts/preview_main.py silver_wolf dark
```
用视觉核对 `main_silver_wolf_dark.png` 里的聊天区与改动前一致（本任务不该有任何视觉变化；若变了，说明重构把行为改了，回退重做）。把结论写进提交信息。

- [ ] **Step 6: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/gui/chat_view.py tests/test_chat_glass.py && git commit -m "refactor(ui): P3B-3 收敛两条消息渲染路径为 _render_message(纯重构, 外观不变)"
```

---

### Task 4: 气泡换皮（认领契约 + 取色迁令牌）

**Files:**
- Modify: `src/gui/chat_view.py`（`_render_message` 及消息流相关的取色）
- Test: `tests/test_chat_glass.py`

**背景:** 这是 P3B 的视觉交付。迁移清单（旧字段 → 新令牌）：

| 旧 | 新 |
|---|---|
| `t.bubble_user` / `t.bubble_user_text` | 契约 `#GlassUserBubble`（`bubble_me_stops` 渐变 + `bubble_me_text`） |
| `t.bubble_ai` / `t.bubble_ai_text` / `t.bubble_ai_border` | 契约 `#GlassAiBubble`（`bg_card` + 角色色 22% 描边 + `text_primary`） |
| `t.text_hint`（时间戳） | 契约 `#GlassBubbleTime` |

> **⚠️ 订正（P3B-3 实测）**：原表里还有一行 `t.text_secondary（用户名，仅 at_top 路径有）→ #GlassBubbleName` —— **该行已作废**。P3B-3 收敛两条渲染路径时，删掉了只有顶部插入路径才有的"用户名头部行"（理由是三者不可兼得：只在顶插显示 → 两条路径控件树不同构、测试必红；两条路径都显示 → 每条日常消息上方多一行用户名、推翻"外观不变"，且 spec §5 的气泡规格里根本没有用户名元素）。**所以不要去找 `name_label` —— 它不存在了。**
>
> **连带后果：`GlassBubbleName` 契约失去唯一潜在消费方**（Task 2 建它就是为了那个用户名）。本任务必须**同时删掉它**，否则就是第二条 `#GlassDrawerSurface` 式死契约（规则存在、测试断言规则存在、没有任何控件吃它 —— P3A 计划里点名过的反模式）。删除面：`glass_decor.py` 的 `OBJECT_NAMES` + `glass_qss` 里的 `#GlassBubbleName` 规则 + 模块 docstring 契约表条目 + `tests/test_glass_decor.py::test_required_subrules_present` 的 `required` 列表。**删完顺手 grep 确认全仓零引用。**
| `t.neon_cyan`（AI 头像填充） | `tok["primary"]` |
| 硬编码 `#95EC69`（用户头像填充） | `tok["bubble_me_stops"][0]`（"我"的气泡暗端 —— 头像与自己的气泡同色系） |

**设计决定（需在提交信息里写明理由）:** 用户头像原来是微信绿 `#95EC69`，与整体配色无关；改成 `bubble_me_stops[0]` 后，头像与自己的气泡同色系，且随角色变化 —— 这是本次唯一一处**有意改变观感**的地方（其余都是等价迁移）。

**前序审查交接下来的两条（Task 1/1b/2 复审提出）:**

1. **渐变角度在消费点无门禁**（变异实测存活）：`bubble_gradient_line()` 自身单测充分，但**没有任何测试断言 `glass_qss` 真的把 130° 的换算结果写进了 QSS** —— 把消费点改成写死 90° 仍全绿。在 `tests/test_glass_decor.py::test_key_rules_use_the_expected_token` 的双模式循环里补：

```python
        # 气泡渐变的坐标必须来自令牌角度(消费点门禁): 只看函数单测的话,
        # 把 glass_qss 里写成 bubble_gradient_line(90) 仍全绿(审查变异实测存活)
        from src.gui.design_tokens import bubble_gradient_line as _bgl
        _gx1, _gy1, _gx2, _gy2 = _bgl()
        ub = body(qss, "#GlassUserBubble")
        assert f"qlineargradient(x1:{_gx1}, y1:{_gy1}, x2:{_gx2}, y2:{_gy2}" in ub, mode
        assert f"stop:0 {t['bubble_me_stops'][0]}" in ub and \
               f"stop:1 {t['bubble_me_stops'][1]}" in ub, mode
```

2. **时间戳字号**：spec §5 写"时间戳 11px `text.hint`"，契约只给了颜色。认领时一并设字号（从 `FONT_SIZES["hint"]` 取，不要写死 11）：
```python
            ts_label.setFont(mono_font(FONT_SIZES["hint"]))   # spec §5: 11px
```
（`FONT_SIZES` 从 `design_tokens` 取。当前是 `mono_font(9)` —— 这是一处**有意的观感变更**，请在提交信息里写明。）

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_chat_glass.py`：

```python
def _bubble_of(chat, role):
    """取最后一条消息里指定角色的气泡控件"""
    from PyQt5.QtWidgets import QWidget
    want = "GlassUserBubble" if role == "user" else "GlassAiBubble"
    found = chat.findChildren(QWidget, want)
    assert found, f"没有认领 {want} 的气泡"
    return found[-1]


def _px(widget, x, y):
    from PyQt5.QtGui import QColor
    return QColor(widget.grab().toImage().pixel(x, y)).name()


def test_bubbles_claim_the_contracts(chat):
    """气泡必须认领契约 objectName —— 样式由 glass_qss 统一出, 不再内联

    内联 setStyleSheet 会盖掉契约(两者都是替换语义), 所以认领与内联互斥:
    这里同时断言气泡身上没有内联样式表。
    """
    chat._add_message("user", "你好", "银狼")
    chat._add_message("assistant", "你也好", "银狼")
    chat.grab()
    for role in ("user", "assistant"):
        b = _bubble_of(chat, role)
        assert not b.styleSheet(), f"{role} 气泡仍有内联样式表, 会盖掉契约"


def test_user_bubble_uses_the_persona_gradient(chat):
    """用户气泡底必须是角色专属色渐变, 且**随角色变化**

    这条同时锁死三件事: 契约生效、渐变真的画出来了、切角色后跟着变
    (bubble_me_stops 在 P3B 之前零消费, 这是它的首个消费者)。
    """
    from src.gui import styles

    colors = {}
    for persona in ("silver_wolf", "flare"):
        styles.set_persona_accent(persona)
        chat.clear_messages()
        chat._add_message("user", "同一句话", persona)
        chat.grab()
        b = _bubble_of(chat, "user")
        # 取气泡内部两点: 130° 是向右下, 故左上与右下应不同(渐变)
        tl = _px(b, 4, 4)
        br = _px(b, max(b.width() - 5, 1), max(b.height() - 5, 1))
        assert tl != br, f"{persona}: 气泡底不是渐变(两点同色 {tl})"
        colors[persona] = (tl, br)

    assert colors["silver_wolf"] != colors["flare"], \
        "切角色后用户气泡颜色没变 —— 说明用的不是角色专属色"


def test_ai_bubble_border_is_the_persona_accent(chat):
    """AI 气泡 = 卡片底 + 角色色 22% 描边(spec §5)

    描边是 1px, 抗锯齿会让它不满色 —— 只断言"沿边界的像素与中心不同",
    且换角色后边界像素跟着变。
    """
    from src.gui import styles

    edges = {}
    for persona in ("silver_wolf", "flare"):
        styles.set_persona_accent(persona)
        chat.clear_messages()
        chat._add_message("assistant", "回复", persona)
        chat.grab()
        b = _bubble_of(chat, "assistant")
        mid_y = b.height() // 2
        edges[persona] = (_px(b, 0, mid_y), _px(b, 1, mid_y))
        # ⚠️ 底必须真的画出来: AI 气泡是 QTextBrowser(QAbstractScrollArea),
        # 它的**视口**才是实际绘制者 —— P3A-5 的白板缺陷就是同一机制
        # (视口吃调色板 Window 色, 缺 background 规则时深色下是 #efefef)。
        # 取中心点: 那里没有文字, 应等于 bg_card 叠在聊天区底上的合成值。
        center = _px(b, b.width() // 2, max(b.height() // 2, 1))
        assert center != "#efefef", \
            f"{persona}: AI 气泡底露出调色板 Window 色 —— 视口没吃到契约背景"

    assert edges["silver_wolf"] != edges["flare"], \
        "AI 气泡描边没随角色色变化"


def test_timestamp_claims_the_contract(chat):
    """时间戳走 #GlassBubbleTime 契约, 不再内联取旧 Theme"""
    from PyQt5.QtWidgets import QLabel
    chat._add_message("assistant", "带时间戳的消息", "银狼")
    chat.grab()
    times = chat.findChildren(QLabel, "GlassBubbleTime")
    assert times, "时间戳没有认领 #GlassBubbleTime"
    assert not times[-1].styleSheet(), "时间戳仍有内联样式表"


def test_no_legacy_theme_colors_in_message_stream():
    """消息流相关方法里不得再有旧 Theme 取色 —— AST 扫, 不靠肉眼

    P3A-6 的教训: 迁移漏一处属性访问, 肉眼与正则都容易漏(那次漏在
    f-string 的函数实参里)。这里扫的是**方法级**: 消息流的几个方法
    必须零 `theme()` 调用。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "src", "gui", "chat_view.py")
    tree = ast.parse(open(path, encoding="utf-8").read())

    watched = {"_render_message", "_add_message", "_add_message_at_top",
               "_add_time_separator", "_add_load_more_button",
               "_add_milestone_notification"}
    bad = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or fn.name not in watched:
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id == "theme":
                bad.append(f"{fn.name}:{node.lineno}")
    assert not bad, f"消息流里仍有旧 theme() 取色: {bad}"
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: FAIL（气泡没有认领契约、仍有内联样式表）

- [ ] **Step 3: 迁移气泡**

在 `_render_message` 里：

1. 入口的 `t = theme()` 换成 `tok = resolved_tokens()`（`resolved_tokens` 需加进 `src/gui/chat_view.py` 顶部的 styles import 列表）。
2. 删掉用户/AI 气泡那两段内联 `setStyleSheet(...)`，改为在创建后设定 objectName：
```python
            bubble.setObjectName("GlassUserBubble")      # 用户气泡
            ...
            bubble.setObjectName("GlassAiBubble")        # AI 气泡
```
3. 头像填充色：
```python
        avatar_fill = tok["bubble_me_stops"][0] if role == "user" else tok["primary"]
        avatar = AvatarLabel(avatar_text, avatar_fill, 34, avatar_path)
```
4. 时间戳（**只有这一个** —— 用户名行已在 P3B-3 删除，见上文订正）：
```python
            ts_label.setObjectName("GlassBubbleTime")     # 原内联 color 删除
            ts_label.setFont(mono_font(FONT_SIZES["hint"]))   # spec §5: 11px
```
5. **契约样式的下发**：气泡是动态创建的，`glass_qss` 生成的是字符串；在 `_render_message` 末尾（或 `ChatView.__init__` 里一次性）对消息区下发一次：
```python
        # 契约样式只下发一次(在 __init__ 里): 气泡是动态创建的, 但 Qt 的子控件
        # 会继承祖先的样式表(后插入的子控件也会被重新 polish) —— 每个气泡都再
        # 下发一次会白烧 CPU(每条消息重建整份 QSS)且没有任何收益。
```
在 `ChatView.__init__`（或 `init_ui` 末尾）加：
```python
        from .glass_decor import apply_glass
        apply_glass(self.scroll)      # 消息区整棵子树认领契约
```
**并在主题/角色切换时重下发一次** —— 虽然 `apply_theme`/`_animate_persona_transition` 会 `clear_messages()+load_messages()` 重建气泡，但**样式表字符串本身**也需要按新令牌重新生成。在 `clear_messages()` 开头加一次 `apply_glass(self.scroll)`（重建前刷新，重建出来的气泡自然吃到新样式）。

**⚠️ 已知高风险点（务必实测）:** `#GlassAiBubble` 的背景要画在 **`QTextBrowser` 的视口**上。P3A-5 踩过同一个机制 —— `QAbstractScrollArea` 的视口按调色板绘制，样式表写在控件身上需靠 `QStyleSheetStyle` 传导（P3A-5 实测该传导**有效**；而"写给视口本身的后代选择器"在那种情形下**无效**）。所以这里**照 P3A-5 的生效口径**：background 写在契约规则里、挂在 `QTextBrowser` 自己身上，**不要**额外加视口选择器。
Step 1 的 `test_ai_bubble_border_is_the_persona_accent` 里已埋了中心点取样断言（`!= #efefef`）来抓这个 —— 若它红，说明传导没生效，届时按 P3A-5 的结论排查（先确认 `apply_glass` 挂在了消息区祖先上、且没有被内联样式表顶掉）。

6. `_add_time_separator` / `_add_load_more_button` / `_add_milestone_notification` 三处的旧取色一并迁移（`t.border`/`t.text_hint`/`t.neon_cyan`/`t.primary` → 对应令牌）；这三处不在本任务的门禁方法集里吗？——**在**，见 Step 1 的 `watched` 集合，所以必须一起迁完。

- [ ] **Step 4: 跑测试**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: `8 passed`

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `148 passed`

- [ ] **Step 5: 出图目检（**必须自己先看**）**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" scripts/preview_main.py silver_wolf dark
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" scripts/preview_main.py flare light
```
（预览脚本默认渲染的是空聊天区；本步骤要的是**带消息**的图 —— 若脚本没有发消息的开关，就临时写一个 `/tmp` 脚本：构造 `ChatView` → `_add_message` 若干条（用户/AI/连续/贴纸）→ `grab()` 存图。）

**逐张目检并在汇报里写明**：用户气泡是不是角色色渐变、AI 气泡有没有描边、文字对比度够不够（尤其流萤的深色文字 `#03221f` 压在青绿渐变上、以及浅色档）。P3A-5 的教训：交图不看 = 把缺陷交给审查员发现。

- [ ] **Step 6: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/gui/chat_view.py tests/test_chat_glass.py && git commit -m "feat(ui): P3B-4 气泡换皮 —— 认领 Glass{User,Ai}Bubble/Time/Name 契约, 取色迁令牌"
```

---

### Task 5: markdown 渲染器去硬编码 + 修 `is_dark` 死分支

**Files:**
- Modify: `src/utils/markdown_renderer.py`
- Test: `tests/test_chat_glass.py`

**背景（两个既有缺陷）:**
1. `get_theme_markdown_colors()`（30-62）用 `is_dark = t.scanline_enabled`（35 行，注释写着 "night theme has scanline_enabled=True"）—— 而**两套主题的 `scanline_enabled` 都是 `False`**（`styles.py:154/198`，P2 时把扫描线全关了）→ `is_dark` 恒假 → **深色档下 AI 消息的代码块/链接/标题一直用浅色配色**。
2. 该函数返回**全硬编码色**（深色 9 个 Catppuccin 色、浅色 9 个固定银狼紫），完全不随角色/令牌变化；且 `render_markdown` 里 `theme_colors is None` 时还有**第二份逐键相同的深色字典**（79-90）。另有 `#f38ba8`（236，行内 code）与 `#6c7086`（282，代码块语言标签）两处写死。

- [ ] **Step 1: 写失败测试**

追加到 `tests/test_chat_glass.py`：

```python
def test_markdown_colors_come_from_tokens(qapp):
    """markdown 配色必须来自令牌层, 且深浅两档不同、随角色变化"""
    from src.gui import styles
    from src.utils.markdown_renderer import get_theme_markdown_colors

    out = {}
    for mode in ("dark", "light"):
        styles.set_theme_mode(mode)
        out[mode] = get_theme_markdown_colors()
    assert out["dark"] != out["light"], \
        "深浅两档的 markdown 配色相同 —— is_dark 死分支还在(scanline_enabled 恒 False)"

    # 随角色变化: 链接色/标题色应取角色色系
    styles.set_persona_accent("silver_wolf")
    a = get_theme_markdown_colors()
    styles.set_persona_accent("flare")
    b = get_theme_markdown_colors()
    assert a != b, "切角色后 markdown 配色没变(说明仍是写死的银狼紫)"
    styles.set_theme_mode("dark")
    styles.set_persona_accent("silver_wolf")


def test_markdown_renderer_has_no_hardcoded_colors():
    """AST 扫: 渲染器里除令牌取值外不得出现字面色值

    P3B 之前这里有一张 18 个硬编码色的表 + 两处写死的 code 色(#f38ba8/#6c7086),
    浅色档还全是固定银狼紫, 与角色无关。
    """
    import ast
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "src", "utils", "markdown_renderer.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"#[0-9a-fA-F]{6}\b", node.value):
                bad.append(f"{node.lineno}: {node.value[:40]}")
    assert not bad, f"渲染器里仍有字面色值: {bad}"


def test_code_block_text_is_readable(qapp):
    """代码块文字/行内 code 对代码块底 >= 4.5(正文级, 代码是等宽小字);
    链接色按 UI 元素级 >= 3.0

    四角色 × 两模式全跑: 角色主色当代码文字色时, 流萤/凯尔希的浅色档只有
    3.34(实测), 所以行内 code 用 code_text(= text_primary, 全组合 13.5+),
    只有链接用角色色。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS, contrast_ratio
    from src.utils.markdown_renderer import get_theme_markdown_colors

    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                c = get_theme_markdown_colors()
                r = contrast_ratio(c["code_text"], c["code_bg"])
                assert r >= 4.5, \
                    f"{mode}/{persona}: code_text 对 code_bg {r:.2f} < 4.5"
                rl = contrast_ratio(c["link_color"], c["code_bg"])
                assert rl >= 3.0, \
                    f"{mode}/{persona}: link_color 对 code_bg {rl:.2f} < 3.0"
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
```

- [ ] **Step 2: 跑测试确认失败**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/test_chat_glass.py -q
```
Expected: 三条全 FAIL（深浅相同 / 有字面色值 / 对比度未知）

- [ ] **Step 3: 重写 `get_theme_markdown_colors`**

```python
def get_theme_markdown_colors() -> dict:
    """从令牌层生成 Markdown 渲染色值

    P3B 之前这里是两张写死的表(深色 9 个 Catppuccin 色 / 浅色 9 个固定银狼紫),
    且深浅判断用 `t.scanline_enabled` —— 而两套主题该值都是 False(P2 起扫描线全关),
    于是**深色档一直拿浅色配色**。现在改成: 判据用令牌层的模式, 色值全部取自令牌。
    """
    from ..gui import styles
    t = styles.resolved_tokens()
    p = t["primary"]
    return {
        "code_bg": t["bg_input"],
        "code_text": t["text_primary"],
        "code_border": t["border"],
        "link_color": p,
        "quote_border": t["border"],
        "quote_bg": t["bg_hover"],
        "heading_color": p,
        "hr_color": t["border_soft"],
        "list_bullet": p,
    }
```

删除 `render_markdown` 里的第二份深色字典（79-90），改成：

```python
    if theme_colors is None:
        theme_colors = get_theme_markdown_colors()
```

行内 code 的 `#f38ba8`（236）与语言标签的 `#6c7086`（282）两处写死色，**按下表改成走 `theme_colors`**（不留选择余地，避免实施者各取一套）：

| 行 | 原值 | 用途 | 改为 |
|---|---|---|---|
| 236 | `#f38ba8` | 行内 `code` 的文字色 | `theme_colors["code_text"]`（= `text_primary`）——**不要**用 `link_color`，理由见下 |
| 282 | `#6c7086` | 代码块语言标签 | `theme_colors["quote_border"]`（弱化色，不抢正文） |

**为什么行内 code 不用角色色（已实测，别走回头路）:** 角色主色压在 `bg_input` 上**四角色 × 两模式里有 2 组不达标**：

```
深色(bg_input 合成后 #161d2d):  银狼 4.77 | 流萤 10.74 | 凯尔希 9.32 | 普瑞赛斯 6.17
浅色(bg_input #f2f3f8):        银狼 5.00 | 流萤 3.34 ✗ | 凯尔希 3.34 ✗ | 普瑞赛斯 5.62
（对照 text_primary: 深色 14.24 / 浅色 13.51 —— 全组合安全）
```

流萤与凯尔希的浅色主色本身就是中亮度色（为落在浅底上的**大字/UI 元素** ≥3.0 调过的），拿它当代码文字色必然不够。**行内 code 靠背景/边框区分，不靠文字色** —— 这也是通行做法。

链接色仍用 `link_color`（角色色），但按 spec §8 的 **≥3.0**（UI 元素级）设门槛，不是 4.5。

Step 1 的门禁据此写成：

- [ ] **Step 4: 跑测试**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" -m pytest tests/ -q
```
Expected: `151 passed`

- [ ] **Step 5: 出图目检**

渲染一条**含代码块、链接、标题、引用、列表**的 AI 消息（临时 `/tmp` 脚本：`render_markdown(text, get_theme_markdown_colors())` → 塞进 `QTextBrowser` → `grab()`），深浅两档各出一张，目检确认可读、且深色档不再是浅色配色。

- [ ] **Step 6: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add src/utils/markdown_renderer.py tests/test_chat_glass.py && git commit -m "fix(ui): P3B-5 markdown 配色迁令牌层 + 修 is_dark 死分支(深色档曾一直用浅色配色)"
```

---

### Task 6: 预览脚本 + 收尾

**Files:**
- Create: `scripts/preview_chat.py`
- Modify: `模块清单.md`、spec §5

- [ ] **Step 1: 写聊天区预览脚本**

创建 `scripts/preview_chat.py`：渲染**带消息**的聊天区三态（用户+AI+连续消息+贴纸+代码块），四角色 × 深浅。

要求：
- 沙箱口径照 `tests/test_chat_glass.py` 的 `chat` fixture（`ChatManager.__new__` + 临时 `StorageService`，不连真库）
- 用法 `python scripts/preview_chat.py [角色] [dark|light]`，全量模式出 `chat_<角色>_<模式>.png` + 一张 2×2 总览
- `QT_QPA_PLATFORM=windows`（要文字渲染）
- **出图前自己先看**（P3A-5 的教训），把结论写进汇报

- [ ] **Step 2: 跑预览并目检**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && PYTHONIOENCODING=utf-8 "/c/Program Files/Python312/python.exe" scripts/preview_chat.py
```
逐张检查：气泡渐变方向（130° 向右下）、AI 描边、时间戳可读、代码块配色、四角色可区分、深浅两档都对。

- [ ] **Step 3: 文档同步**

- `模块清单.md`：`src/gui/chat_view.py` 条目补一句本阶段变化（气泡走契约、删流式死代码）；测试数更新；契约数 16 → 20
- `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §5：AI 气泡 / 用户气泡两行补上落地的契约名（`#GlassAiBubble` / `#GlassUserBubble`），并注明 130° 由 `bubble_gradient_line()` 换算成 QSS 坐标

- [ ] **Step 4: 提交**

```bash
cd "D:/普瑞塞斯/ai_chat_companion" && git add scripts/preview_chat.py 模块清单.md docs/ && git commit -m "docs(ui): P3B-6 聊天区预览脚本 + 模块清单/规格同步"
```

---

## Self-Review 记录

**1. Spec 覆盖核对（§5 组件规格 / §9 风险表）:**

| spec 要求 | 落在哪个 Task |
|---|---|
| AI 气泡 = `surface` + 角色色 22% 描边、尖角左下 | Task 2（契约）+ Task 4（认领） |
| 用户气泡 = 130° 双色渐变、尖角右下 | Task 2（`bubble_gradient_line` 用 `BUBBLE_ME_ANGLE`）+ Task 4 |
| 气泡文字对渐变两端 ≥3.0 | **已有门禁**（`test_bubble_text_readable_on_both_stops`，P1 时建立）—— Task 4 的门禁补的是"渐变真的画出来了、随角色变" |
| 时间戳 = 11px `text.hint` | Task 2（契约）+ Task 4（认领）。**字号 11px 未落地**（现用 `mono_font(9)`）—— 见下「待澄清」 |
| 输入框 / 输入行 | **P3C**（本计划范围外） |
| Toast / 设置页 / 闪屏 / 宠物 / 波形 | P4 |

**2. 待澄清（不阻塞，Task 6 时一并定）:**
- 时间戳字号：spec §3.3 说"弱 11px"，现实现是 `mono_font(9)`。P3B 的契约只定色不定字号（QSS 里可写 `font-size`）。建议 Task 4 顺手对齐 spec（改成 11px 并从 `FONT_SIZES["hint"]` 取），但这会改变观感 —— 若你（实施者）判断风险大于收益，保持 9px 并在汇报里说明，我来定夺。

**3. 类型/命名一致性:** `bubble_gradient_line(angle_deg=BUBBLE_ME_ANGLE) -> tuple(x1,y1,x2,y2)`；Task 2 用 `gx1, gy1, gx2, gy2 = bubble_gradient_line()` 解包，Task 4 不再调用它（契约已把渐变烘进 QSS）。`_render_message(role, content, persona_name=None, timestamp=None, *, at_top=False)` —— 两个入口的转发签名与之一致。

**4. 已知不做（范围外，避免实施者误扩）:** 气泡阴影策略（现为 `QColor(0,0,0,20)` blur 8，非令牌；spec 的卡片阴影规则针对 P2 卡片，气泡未规定 —— 保持现状，记入 P4）；`WaveformWidget` 换色；输入行四处内联 QSS；快捷键。

**5. 【P3B-4 实测发现的系统性 Qt 行为，记入 P4】中间层样式表截断祖先契约**

P3B-4 的实现代理做 2×2 最小复现，我独立复核确认：

| 场景 | 结果 |
|---|---|
| 中间层**无**样式表 | 契约送达 ✓ |
| 中间层有 `background: transparent` | **契约被挡掉**，退回调色板 Window 色 |
| 中间层有 `background: #00ff00` | 中间层自己的底赢 |
| **控件自身**有样式表（非 background） | 不构成截断 ✓ |

即 **QSS 的样式来源取"最近的、身上有样式表的祖先"，不合并、不按特异度**。这条**推翻了 P2 的一个结论**（当时只测了"子控件自带样式表"，那半句仍对，漏的是"中间层"这一情形）。

**受影响处（P3B-4 实测 + 我的独立复核）:** `src/gui/memory_view.py:61` 的 `container.setStyleSheet("background:transparent;")` 夹在滚动区与卡片之间 → **记忆抽屉的 `#GlassCard` / `#GlassProgress` 契约当前不生效**（我的独立实测：卡片中心 = 抽屉底色 `#0d1117`；渲染出来是一块"平板"，卡片只剩 1px 边框）——P3A-5 的抽屉视口门禁只验了视口，验不到卡片，所以当时没暴露。

**但一行删除修不了（我做了 A/B 实测）:**
- 保留中间层（现状）：抽屉底 `#0d1117` ✓、视口透明 ✓、卡片/进度条没画 → **平板但一致**
- 删掉中间层：卡片画出来了（`bg_card`），**但视口退回 `#efefef` 浅色** → 更糟（等于 P3A-5 那个白板回归）

故**处置为：保留现状，归 P4「记忆视图换皮」一并解决**（那里本来就要重做该视图的皮）。同类写法在 `settings_view.py:169` / `persona_view.py:240` / `main_window.py:892,1193` 也有，**未逐个验证**。

**写新代码的纪律（P3B-4 已按此执行）:** 认领契约的控件链上，**任何中间层都不要挂 `setStyleSheet`**。P3B-4 正是靠清掉消息行链路上 5 处内联 `background: transparent` 才让气泡渐变画出来的。

---

## 为什么 P3B 与 P3C 分开

P3B（本文件）= 聊天区：气泡 + 消息流 + markdown。
P3C（另写）= 输入行 + 键盘：`_style_input_box` / 四个工具按钮 / 字数统计 / 发送键 / `WaveformWidget` / `Ctrl+Enter` / `Ctrl+1..4` / `Esc` 中止朗读 / 断点工具组落地。

理由同 P3A/P3B 的拆分：两者都动 `chat_view.py`，但 P3C 的宿主方法（`init_ui` 137-252、`_style_input_box`）与 P3B 的（`_render_message` 等）**不重叠**，且 P3C 还要动 `main_window.py` 的快捷键表与 `layout_breakpoints` 的消费 —— 那是另一套验收标准（键盘行为、断点行为）。分开后每份计划自身的验收更清晰。
