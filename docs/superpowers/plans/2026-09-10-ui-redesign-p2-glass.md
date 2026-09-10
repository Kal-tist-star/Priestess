# UI 重设计 · P2 玻璃组件 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 P1 令牌层变成看得见的界面——新建玻璃 QSS 合成器 `glass_decor.py`，在**设置页**完成首个试点换皮（零逻辑改动），并产出可查看的离屏渲染图。

**Architecture:** 组件以"**选择器契约 + QSS 合成函数**"实现（Qt 无真毛玻璃，半透明+渐变+细边框+圆角即为实现口径）；`glass_qss()` 从 `styles.resolved_tokens()` 取色生成整页样式表，控件通过 `objectName` 认领样式。设置页试点=调用一次 `setStyleSheet` + 给关键控件补 objectName，**不改任何业务逻辑**。

**Tech Stack:** PyQt5 QSS · 离屏渲染（`QT_QPA_PLATFORM=offscreen`）· pytest

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §3/§5/§6.2；token 用法约定见 `模块清单.md`（**只用 `tokens["key"]`，禁用 `.get()`**）

---

## File Structure

- Modify: `src/gui/design_tokens.py` — 浅色 `text_hint` 提亮 + `__all__` 补 `DEFAULT_PERSONA/DEFAULT_MODE`（终审 M-5）
- Modify: `tests/test_design_tokens.py` — 加固门禁（3 条 Important + 1 条 M-4）
- Create: `src/gui/glass_decor.py` — 玻璃 QSS 合成器与选择器契约（纯函数，可测）
- Create: `tests/test_glass_decor.py` — 合成器门禁 + 离屏 widget smoke
- Modify: `src/gui/settings_view.py` — 应用 glass_qss + objectName 契约（只加样式调用与 setObjectName）
- Create: `scripts/preview_glass.py` — 离屏渲染设置页/组件样例为 PNG
- Modify: `模块清单.md` / spec（§6.1、§9 过时段落同步）

---

### Task 1: 终审加固批（门禁 + 浅色 text_hint）

**Files:** `src/gui/design_tokens.py`、`tests/test_design_tokens.py`、`docs/superpowers/specs/2026-09-10-ui-redesign-design.md`

- [ ] **Step 1: 写失败测试**（追加到 `tests/test_design_tokens.py`）

```python
def test_bases_pinned_and_gates_derived():
    """底座关键色钉值 + 门禁锚点改为派生自底座(不再硬编码字面量)"""
    # 深色底座钉值(此前仅 bg_start 被钉, 终审 I-1/I-2)
    assert dt.DARK_BASE.bg_end == "#151c2c"
    assert dt.DARK_BASE.text_primary == "#e6edf3"
    assert dt.DARK_BASE.text_secondary == "#b6c2cf"
    assert dt.DARK_BASE.text_hint == "#8b949e"
    # 浅色底座钉值(含本轮调整后的 text_hint)
    assert dt.LIGHT_BASE.bg_end == "#e9ecf5"
    assert dt.LIGHT_BASE.text_primary == "#23272f"
    assert dt.LIGHT_BASE.text_secondary == "#4b5563"
    assert dt.LIGHT_BASE.text_hint == "#7a8698"
    # 门禁锚点改为派生: 角色主色对真实卡片底(深=bg_end, 浅=bg_card)
    for key, a in dt.ACCENTS.items():
        assert dt.contrast_ratio(a.primary, dt.DARK_BASE.bg_end) >= 3.0, key
        assert dt.contrast_ratio(a.light_primary, dt.LIGHT_BASE.bg_card) >= 3.0, key


def test_text_hierarchy_readable():
    """文字三档对各自常见底色的对比度门禁(终审 I-2/I-3)"""
    # 深色: text_* 对 bg_end / bg_input
    for name in ("text_primary", "text_secondary", "text_hint"):
        v = getattr(dt.DARK_BASE, name)
        assert dt.contrast_ratio(v, dt.DARK_BASE.bg_end) >= 3.0, f"dark {name}"
    # 浅色: text_* 对 bg_input / bg_card / bg_end 三锚点 (placeholder 属 text_hint, 必须过 3.0)
    for name in ("text_primary", "text_secondary", "text_hint"):
        v = getattr(dt.LIGHT_BASE, name)
        assert dt.contrast_ratio(v, dt.LIGHT_BASE.bg_input) >= 3.0, f"light {name} on input"
        assert dt.contrast_ratio(v, dt.LIGHT_BASE.bg_card) >= 3.0, f"light {name} on card"
        assert dt.contrast_ratio(v, dt.LIGHT_BASE.bg_end) >= 3.0, f"light {name} on bg_end"


def test_emphasis_text_readable_on_all_stops():
    """EMPHASIS_TEXT 对全部 8 组强调件停靠点 >= 3.0(终审 M-4: 把 P2 的复核提前为门禁)"""
    for key, a in dt.ACCENTS.items():
        for stops in (a.emphasis_stops, a.light_emphasis_stops):
            for stop in stops:
                r = dt.contrast_ratio(dt.EMPHASIS_TEXT, stop)
                assert r >= 3.0, f"{key} {dt.EMPHASIS_TEXT} on {stop}: {r:.2f}"
```

- [ ] **Step 2: 跑测试确认失败**（浅色 text_hint 仍是 `#8a93a6` → `test_text_hierarchy_readable` 的 `light text_hint on input` 必 FAIL）

- [ ] **Step 3: 实现**
  - `design_tokens.py`：`LIGHT_BASE.text_hint` `#8a93a6` → `#7f8a9c`（实测对 `#f2f3f8` = 3.15，对 `#ffffff` = 3.49）
  - `__all__` 补 `"DEFAULT_PERSONA", "DEFAULT_MODE"`（终审 M-5；`styles.py` 已消费它们）
  - spec §3.3 浅色 hint 值同步为 `#7f8a9c`，并在 §9 记一行"浅色 text_hint 对 bg_input 2.78→3.15（P2 加固）"

- [ ] **Step 4: 全绿**：`tests/test_design_tokens.py -q` → **27 passed**；`tests/ -q` → **46 passed**

- [ ] **Step 5: 提交** `fix(ui): P2-1 终审加固(底座钉值/派生锚点/文字门禁/强调件门禁/浅色hint提亮)`

> **本任务同批修复（P2-1 质量审查 2 条 Minor，先于 Step 4 执行）**:
> ①删除被取代的旧门禁 `test_accent_primary_readable_on_dark_card` / `test_accent_light_primary_readable_on_light_card`（新 `test_bases_pinned_and_gates_derived` 为同语义超集；旧测试含硬编码锚点，底座改动后会假绿）
> ②浅色 `text_hint` 再压一档 `#7f8a9c` → `#7a8698`（对 `bg_end` 3.125），`test_text_hierarchy_readable` 浅色循环**增补 `bg_end` 锚点**；spec §3.3/§9 同步（§9 两行旧记录合并为一行）

---

### Task 2: `glass_decor.py` —— 玻璃 QSS 合成器

**Files:** Create `src/gui/glass_decor.py`、`tests/test_glass_decor.py`

**选择器契约（objectName，P3 复用）**：`GlassCard` `GlassSectionTitle` `GlassPrimaryBtn` `GlassSecondaryBtn` `GlassInput` `GlassSwitch` `GlassTab` `GlassScroll`

- [ ] **Step 1: 写失败测试**（`tests/test_glass_decor.py`，首部同款 sys.path 引导）

```python
"""玻璃 QSS 合成器测试(纯字符串生成, 可无 QApplication 运行)"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_qss_uses_accent_from_tokens():
    """双组合(flare/dark + kelsier/light)覆盖 hex 与 rgba 两个盲区"""
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import _rgba_from_hex, glass_qss
    for persona, mode in (("flare", "dark"), ("kelsier", "light")):
        t = dt.resolve(persona, mode)
        qss = glass_qss(t)
        assert t["primary"] in qss                  # 角色色进入样式
        assert "GlassPrimaryBtn" in qss and "GlassCard" in qss
        # 契约: 只允许 tokens 里的值(不得出现样式函数硬编码的裸露色值)
        hexes = set(re.findall(r"#[0-9a-fA-F]{6}", qss))
        allowed = set()
        for v in t.values():
            if isinstance(v, str) and v.startswith("#"):
                allowed.add(v)
            if isinstance(v, tuple):
                allowed.update(x for x in v if isinstance(x, str))
        assert hexes <= allowed, f"{persona}/{mode} 硬编码色: {hexes - allowed}"
        # rgba 盲区: 派生色只允许 token 现值 + 本模块实际派生的那一档 alpha
        found_rgba = set(re.findall(r"rgba\([^)]*\)", qss))
        allowed_rgba = {v for v in t.values() if isinstance(v, str) and v.startswith("rgba(")} \
                     | {_rgba_from_hex(t["primary"], 0.10)}
        assert found_rgba <= allowed_rgba, f"{persona}/{mode} 硬编码 rgba: {found_rgba - allowed_rgba}"


def test_qss_light_mode_differs():
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    dark = glass_qss(dt.resolve("silver_wolf", "dark"))
    light = glass_qss(dt.resolve("silver_wolf", "light"))
    assert dark != light
    assert dt.LIGHT_BASE.bg_card in light


def test_all_contract_names_present():
    """8 个选择器契约名必须都出现在生成的 QSS 里(P3 复用契约, 防漏)

    双向核对: 正向 每个契约名都得有样式(漏写样式); 反向 QSS 里不得有契约外
    的 Glass* 选择器(防私增/防 OBJECT_NAMES 被删项后检查集静默缩小)。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import OBJECT_NAMES, glass_qss
    qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    for name in OBJECT_NAMES:
        assert f"#{name}" in qss, name
    used = set(re.findall(r"#(Glass\w+)", qss))
    assert used <= set(OBJECT_NAMES), f"契约外选择器: {used - set(OBJECT_NAMES)}"


def test_primary_button_readable_in_light_mode():
    """浅色模式: 主按钮文字(primary)对光斑叠卡面(glow over bg_card) >= 3.0 (4 角色全过)

    深色模式: 光斑必须仍是令牌原值(零回归)。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss

    def _blend_over(css_rgba: str, bg_hex: str):
        m = re.fullmatch(r"rgba\((\d+),(\d+),(\d+),([0-9.]+)\)", css_rgba)
        assert m, css_rgba
        r, g, b = (int(m.group(i)) for i in (1, 2, 3))
        a = float(m.group(4))
        br, bg_, bb = (int(bg_hex[i:i + 2], 16) for i in (1, 3, 5))
        mix = lambda c, bgc: round(a * c + (1 - a) * bgc)
        return "#%02x%02x%02x" % (mix(r, br), mix(g, bg_), mix(b, bb))

    for key, a in dt.ACCENTS.items():
        t = dt.resolve(key, "light")
        qss = glass_qss(t)
        glow = re.search(r"#GlassPrimaryBtn \{\s*background: (rgba\([^)]+\))", qss)
        assert glow, key
        bg = _blend_over(glow.group(1), dt.LIGHT_BASE.bg_card)
        ratio = dt.contrast_ratio(t["primary"], bg)
        assert ratio >= 3.0, f"{key} light 主按钮文字对比不足: {ratio:.2f} (bg {bg})"

    # 深色模式: 光斑保持令牌原值
    dark_qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    assert dt.ACCENTS["silver_wolf"].primary_glow in dark_qss
```

- [ ] **Step 2: 确认失败**（模块不存在）

- [ ] **Step 3: 实现 `glass_decor.py`**（完整代码）

```python
"""玻璃组件样式合成器 — 从令牌层生成 QSS(选择器契约见下)

Qt 无真毛玻璃: 半透明面 + 细边框 + 圆角 + 渐变即为"玻璃"实现口径。
所有色值来自 styles.resolved_tokens(), 本模块不得硬编码色值。
控件认领样式: setObjectName("GlassCard") 等。

选择器契约(OBJECT_NAMES, P3 复用):
  GlassCard         卡片/分组容器
  GlassSectionTitle 分组标题
  GlassPrimaryBtn   主按钮(角色色)
  GlassSecondaryBtn 次按钮
  GlassInput        输入框(placeholder 色由 P2-3 经 QPalette 设置, QSS 无法表达)
  GlassSwitch       勾选框/开关
  GlassTab          QTabWidget(QTabWidget.setObjectName + QSS 里 #GlassTab::pane / QTabBar)
  GlassScroll       滚动容器(QScrollArea 等)
"""
OBJECT_NAMES = ("GlassCard", "GlassSectionTitle", "GlassPrimaryBtn",
                "GlassSecondaryBtn", "GlassInput", "GlassSwitch",
                "GlassTab", "GlassScroll")


def _rgba_from_hex(hex_color: str, alpha: float) -> str:
    """#RRGGBB → rgba(r,g,b,alpha); 供浅色光斑/半透明描边派生使用"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def glass_qss(t: dict) -> str:
    """按令牌合成整页玻璃样式表。t = styles.resolved_tokens()"""
    p = t["primary"]                    # 角色主色(已按模式折叠)
    r = t["radius"]
    # 浅色模式的光斑从"已折叠的 primary(即 light_primary)"派生(P1 指派);
    # 深色模式保持令牌原值, 零回归。
    # 浅色光斑上限实测(b725562 后, 对 bg_card): flare 0.17 / kelsier 0.19,
    # 取 0.10 留余量并保持可见
    glow = t["primary_glow"] if t["mode"] == "dark" else _rgba_from_hex(p, 0.10)
    return f"""
/* ── 卡片/分组 ── */
#GlassCard {{
    background: {t['bg_card']};
    border: 1px solid {t['border']};
    border-radius: {r['card']}px;
}}
#GlassSectionTitle {{
    color: {t['text_primary']};
    background: transparent;
    padding: 2px 0;
}}
/* ── 按钮 ── */
#GlassPrimaryBtn {{
    background: {glow};
    color: {p};
    border: 1px solid {p};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassPrimaryBtn:hover {{ background: {p}; color: {t['emphasis_text']}; }}
#GlassSecondaryBtn {{
    background: {t['bg_hover']};
    color: {t['text_secondary']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassSecondaryBtn:hover {{ color: {t['text_primary']}; }}
/* ── 输入 ── */
#GlassInput {{
    background: {t['bg_input']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    border-radius: {r['input']}px;
    padding: 7px 10px;
    selection-background-color: {p};
}}
#GlassInput:focus {{ border: 1px solid {p}; }}
/* ── 开关(勾选框即轻量开关) ── */
#GlassSwitch {{ color: {t['text_primary']}; spacing: 8px; }}
#GlassSwitch::indicator {{
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid {t['border']};
    background: {t['bg_input']};
}}
#GlassSwitch::indicator:checked {{ background: {p}; border: 1px solid {p}; }}
/* ── 页签 ── */
#GlassTab::pane {{ border: 1px solid {t['border_soft']}; border-radius: {r['card']}px; }}
#GlassTab QTabBar::tab {{
    color: {t['text_secondary']};
    background: transparent;
    padding: 6px 14px;
    border-bottom: 2px solid transparent;
}}
#GlassTab QTabBar::tab:selected {{ color: {p}; border-bottom: 2px solid {p}; }}
/* ── 滚动条 ── */
#GlassScroll QScrollBar:vertical {{
    background: {t['scrollbar_bg']}; width: 8px; border-radius: 4px;
}}
#GlassScroll QScrollBar::handle:vertical {{
    background: {t['scrollbar_thumb']}; border-radius: 4px; min-height: 24px;
}}
#GlassScroll QScrollBar::add-line, #GlassScroll QScrollBar::sub-line {{ height: 0; }}
"""


def apply_glass(widget):
    """给控件(或其子树)施加玻璃样式; 每次调用按当前角色×模式令牌刷新"""
    from . import styles as _styles
    widget.setStyleSheet(glass_qss(_styles.resolved_tokens()))
```

- [ ] **Step 4: 全绿**：`tests/test_glass_decor.py -q` → **2 passed**；`tests/ -q` → **48 passed**

- [ ] **Step 5: 提交** `feat(ui): P2-2 玻璃QSS合成器(选择器契约/令牌取色零硬编码)`

> **本任务收尾（P2-2 规格/质量审查带出，先于 Step 4 一并落地）**:
> ① 删除未用导入 `_dt`；docstring 的 placeholder 声明改为"由 P2-3 经 QPalette 设置"（QSS 无法表达）
> ② 浅色光斑派生：`glow = t["primary_glow"] if dark else _rgba_from_hex(p, alpha)`；alpha 以"4 角色浅色主按钮对比度 ≥3.0"为准选定（实测上限受凯尔希压至 0.05，取 0.04 留余量）；`#GlassInput:focus` 边框改 40% 角色色（spec §5）
> ③ 新增 `test_primary_button_readable_in_light_mode`（光斑叠卡面 compositing + 对比度门禁；深色模式断言光斑保持令牌原值）
> ④ 浅色 `light_primary` 对**页面底**达标：逐角色实测三锚点（bg_card/bg_start/bg_end），kelsier 等不达标者压暗（保色相）；`test_bases_pinned_and_gates_derived` 浅色角色门禁从单锚点扩为三锚点

---

### Task 3: 设置页试点换皮 + 离屏预览

**Files:** Modify `src/gui/settings_panel.py`（**真实设置页**——main_window.py:27 导入 SettingsPanel；settings_view.py 为死页不碰）、Create `scripts/preview_glass.py`

> ⚠️ 重要更正（P2-3 执行中发现）：App 实际使用 `settings_panel.py`；`settings_view.py` 全仓零实例化（死页，P5 清理）。本任务全部换皮工作以 settings_panel.py 为准。

- [ ] **Step 1: 设置页接线（零逻辑改动）**
  1. 在设置页根控件创建完成后调用一次：`from .glass_decor import apply_glass; apply_glass(self)`（找设置页类的 `__init__` 末尾）
  2. 按契约补 objectName（逐控件一行，不改行为）：
     - 各分组卡片框（QFrame/QGroupBox 容器）→ `GlassCard`
     - 各分组标题 QLabel → `GlassSectionTitle`
     - 主按钮（保存/测试连接）→ `GlassPrimaryBtn`；次按钮 → `GlassSecondaryBtn`
     - 输入框（QLineEdit/QComboBox）→ `GlassInput`
     - QCheckBox（开关类）→ `GlassSwitch`
     - QTabWidget → `GlassTab`；QScrollArea → `GlassScroll`
  3. 删除设置页内现存的**硬编码色** inline `setStyleSheet`（被 glass_qss 接管的部分）；保留图标/特殊渲染例外并在文件内注明 `# 白名单: 图标绘制不经令牌`

- [ ] **Step 2: 离屏预览脚本**（`scripts/preview_glass.py`，完整代码）

```python
"""离屏渲染玻璃组件样例 → PNG (不需显示器)

用法: QT_QPA_PLATFORM=offscreen python scripts/preview_glass.py 角色 [dark|light]
输出: .superpowers/preview/glass_<角色>_<模式>.png
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QPushButton, QLineEdit, QCheckBox)


def main():
    persona = sys.argv[1] if len(sys.argv) > 1 else "silver_wolf"
    mode = sys.argv[2] if len(sys.argv) > 2 else "dark"
    app = QApplication([])
    from src.gui import styles
    from src.gui.glass_decor import apply_glass
    styles.set_persona_accent(persona)
    styles.set_theme_mode(mode)

    w = QWidget()
    w.resize(460, 320)
    w.setObjectName("PreviewRoot")
    lay = QVBoxLayout(w)
    card = QWidget(); card.setObjectName("GlassCard")
    cl = QVBoxLayout(card)
    title = QLabel(f"{styles.resolved_tokens()['label']} · 设置预览 ({mode})")
    title.setObjectName("GlassSectionTitle")
    cl.addWidget(title)
    edit = QLineEdit("输入框示例"); edit.setObjectName("GlassInput")
    cl.addWidget(edit)
    chk = QCheckBox("启用语音合成"); chk.setObjectName("GlassSwitch")
    cl.addWidget(chk)
    row = QHBoxLayout()
    b1 = QPushButton("保存设置"); b1.setObjectName("GlassPrimaryBtn")
    b2 = QPushButton("恢复默认"); b2.setObjectName("GlassSecondaryBtn")
    row.addWidget(b1); row.addWidget(b2)
    cl.addLayout(row)
    lay.addWidget(card)
    apply_glass(w)

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           ".superpowers", "preview")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"glass_{persona}_{mode}.png")
    w.show()
    app.processEvents()
    w.grab().save(out)
    print(out)


if __name__ == "__main__":
    main()
```

- [ ] **Step 3: 生成 8 张预览**（4 角色 × 深浅）：
  `for p in silver_wolf flare kelsier puresis; do for m in dark light; do QT_QPA_PLATFORM=offscreen "…/python.exe" scripts/preview_glass.py $p $m; done; done`
  确认 8 个 PNG 生成且非空白（文件 > 5KB）

- [ ] **Step 4: 提交** `feat(ui): P2-3 设置页试点换皮(glass_qss+objectName契约) + 离屏预览脚本`

---

### Task 4: 测试与收尾

**Files:** `tests/test_glass_decor.py`（补离屏 smoke）、`模块清单.md`、spec

- [ ] **Step 1: 离屏 smoke 测试**（追加；无显示器可跑）

```python
def test_offscreen_widget_smoke():
    """离屏构造玻璃控件不抛错, 且样式可应用(功能烟测)"""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication, QPushButton
    from src.gui import styles
    from src.gui.glass_decor import apply_glass
    app = QApplication.instance() or QApplication([])
    b = QPushButton("x"); b.setObjectName("GlassPrimaryBtn")
    apply_glass(b)
    assert "GlassPrimaryBtn" in b.styleSheet()
```

- [ ] **Step 2: 全量回归**：`tests/ -q` → **49 passed**（另跑 `compileall src/`）
- [ ] **Step 3: 文档同步**：`模块清单.md` 补 `glass_decor.py` 条目 + 选择器契约一行；spec §6.1 改为实现口径（独立模块+resolve，删除 BaseTheme/primary_soft 描述）、§9 删去 `#f7f9fc` 行（已被 P1 收敛）
- [ ] **Step 4: 提交** `test+docs(ui): P2-4 离屏smoke/模块清单/规格口径同步`

---

## Self-Review 记录

- **Spec 覆盖**：§3（令牌消费）、§5（组件基调：卡片/按钮/输入/开关/页签/滚动条）→ Task 2；§6.2（glass_decor 试点）→ Task 2/3；§3.5（无逐帧动画：本计划纯 QSS，零 QPropertyAnimation）✓；终审 3 条 Important + M-4/M-5 → Task 1。
- **占位符**：无 TBD；QSS 与脚本为完整代码；设置页 objectName 清单为枚举式指令。
- **类型一致**：`glass_qss(t: dict)` 消费 `resolved_tokens()` 的键（P1 已 keyset 钉死）；`apply_glass(widget)` 两处调用一致。
- **范围**：Rail/抽屉/主窗口 = P3；splash/toast/宠物 = P4。Task 3 的预览脚本同时为 P3 的组件验证提供基础。
