# UI 重设计 · P1 令牌层 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 落地 UI 重设计的第一阶段——纯 Python 设计令牌层（深/浅双主题底座 + 四角色专属色），并提供 `styles.py` 上的切换 API，旧界面保持原样（零视觉回归）。

**Architecture:** 新建 `src/gui/design_tokens.py`（无 Qt 依赖的纯数据 + 工具函数），`styles.py` 作为消费层新增 `set_persona_accent / set_theme_mode / resolved_tokens` API；既有 `Theme/COLORS/get_*_style` 全部不动，后续阶段再逐组件迁移。

**Tech Stack:** Python 3.12 · dataclasses · pytest（现有测试在 `tests/`，运行命令 `"/c/Program Files/Python312/python.exe" -m pytest tests/ -q`）

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md`（§2.1 配色定盘、§3 令牌规格）

---

## File Structure

- Create: `src/gui/design_tokens.py` — 令牌数据与合并逻辑（纯 Python，无 Qt）
- Create: `tests/test_design_tokens.py` — 令牌单元测试
- Modify: `src/gui/styles.py` — 文件头部新增导入与新 API（旧内容不动）
- Modify: `模块清单.md` — 记录新模块（最终任务）

---

### Task 1: 令牌数据骨架（底座 + 角色色）

**Files:**
- Create: `src/gui/design_tokens.py`
- Test: `tests/test_design_tokens.py`

- [ ] **Step 1: Write the failing test**

```python
"""设计令牌层测试（纯 Python，不依赖 Qt）"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import design_tokens as dt


def test_bases_exist_and_differ():
    assert dt.DARK_BASE.bg_start == "#0b0f16"
    assert dt.LIGHT_BASE.bg_start == "#f2f4f9"
    for field in ("bg_start", "bg_end", "bg_card", "text_primary", "border"):
        assert getattr(dt.DARK_BASE, field) != getattr(dt.LIGHT_BASE, field)


def test_four_accents_present_with_project_slugs():
    # 键与项目 slug 一致(kelsier, 非 kaltsit)
    assert set(dt.ACCENTS) == {"silver_wolf", "flare", "kelsier", "puresis"}
    # 显示名齐全 —— 接入层按 label 做中文名容错映射时依赖它
    assert {a.label for a in dt.ACCENTS.values()} == {"银狼", "流萤", "凯尔希", "普瑞赛斯"}


def test_primary_values_pinned():
    assert dt.ACCENTS["silver_wolf"].primary == "#6f7bff"
    assert dt.ACCENTS["flare"].primary == "#2ee6d6"
    assert dt.ACCENTS["kelsier"].primary == "#b9c2c9"
    assert dt.ACCENTS["puresis"].primary == "#a98cf0"
    # 浅色加深版(凯尔希为对比度修正后的值, 见 spec §9)
    assert dt.ACCENTS["silver_wolf"].light_primary == "#4f5bd5"
    assert dt.ACCENTS["flare"].light_primary == "#0e9d90"
    assert dt.ACCENTS["kelsier"].light_primary == "#86929f"
    assert dt.ACCENTS["puresis"].light_primary == "#6a48c8"


def test_identity_fields_pinned():
    """角色身份区分字段(非 primary 部分)定点钉死, 防复制粘贴串色"""
    w, f, k, p = (dt.ACCENTS[s] for s in ("silver_wolf", "flare", "kelsier", "puresis"))
    assert w.secondary == "#4dd2ff" and w.tertiary == "#e2e8f0"
    assert f.secondary == "#d0b070" and f.tertiary is None
    assert k.secondary == "#2fae7a" and k.tertiary == "#c9a961"
    assert p.secondary == "#ffffff" and p.tertiary is None
    assert w.emphasis_stops == ("#6f7bff", "#9fa8ff")
    assert f.emphasis_stops == ("#2ee6d6", "#e9f8f5")
    assert k.emphasis_stops == ("#8b98a5", "#c9d2d9")
    assert p.emphasis_stops == ("#a98cf0", "#ffffff")
    assert w.light_bubble_me_stops == ("#4f5bd5", "#7b6ff0")
    assert f.light_bubble_me_stops == ("#18a99c", "#5fd8cb")
    assert k.light_bubble_me_stops == ("#5f6f7a", "#93a2ae")
    assert p.light_bubble_me_stops == ("#6a48c8", "#a98cf0")
    assert k.light_emphasis_stops == ("#5f6f7a", "#86929f")
    assert w.light_emphasis_stops == ("#4f5bd5", "#8a7cf0")
    assert f.light_emphasis_stops == ("#0e9d90", "#8fe8dd")
    assert p.light_emphasis_stops == ("#6a48c8", "#c9b6ff")
    # 用户气泡渐变与文字色(四角色全钉, 防串色)
    assert w.bubble_me_stops == ("#4a3fd0", "#6f7bff") and w.bubble_me_text == "#ffffff"
    assert f.bubble_me_stops == ("#1f8f86", "#3fc9b8") and f.bubble_me_text == "#03221f"
    assert k.bubble_me_stops == ("#4a5a63", "#7d8f99") and k.bubble_me_text == "#ffffff"
    assert p.bubble_me_stops == ("#5b3fb0", "#a98cf0") and p.bubble_me_text == "#ffffff"


def test_only_puresis_has_bg_override():
    assert [key for key, a in dt.ACCENTS.items() if a.bg_override] == ["puresis"]
    assert dt.ACCENTS["puresis"].bg_override == ("#0d0820", "#171034")


def test_every_accent_complete_and_key_consistent():
    for key, a in dt.ACCENTS.items():
        assert a.key == key
        assert a.bubble_me_stops[0].startswith("#") and a.bubble_me_stops[1].startswith("#")
        assert a.emphasis_stops[0].startswith("#") and a.emphasis_stops[1].startswith("#")
        assert a.light_primary.startswith("#")
        assert a.primary_glow.startswith("rgba(")  # 契约: glow 恒为 rgba
        assert a.label


def test_shape_constants_pinned():
    assert dt.RADIUS == {"card": 12, "bubble": 14, "bubble_tail": 4,
                         "button": 9, "input": 9, "drawer": 16}
    assert dt.SPACING == (4, 8, 12, 16, 24, 32)
    assert dt.FONT_SIZES == {"body": 15, "sub": 13, "hint": 11}
    assert dt.BUBBLE_ME_ANGLE == 130
    assert dt.BG_ANGLE == 140
    assert dt.EMPHASIS_TEXT == "#0b0f16"


def test_color_format_contract():
    """格式契约: 色值只能是 #RRGGBB 或 rgba(...); 并钉死各底座中为 rgba 的字段

    注: 两套底座的格式分布不对称是规格本意 —— 深色 surface/border 为半透明 rgba
    玻璃, 浅色为不透明 hex(spec §3.2: surface #ffffff + 边框 #e3e7f0)。
    """
    is_hex = lambda c: isinstance(c, str) and c.startswith("#") and len(c) == 7
    is_rgba = lambda c: isinstance(c, str) and c.startswith("rgba(")

    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        # 不得出现第三种写法(QColor 对非法色串会静默画成黑色)
        for name, value in vars(base).items():
            assert is_hex(value) or is_rgba(value), f"{name}={value!r} 格式非法"
        # #RRGGBB 可交 QColor
        assert is_hex(base.bg_start) and is_hex(base.bg_end) and is_hex(base.overlay_bg)
        assert is_hex(base.text_primary) and is_hex(base.text_hint)

    # rgba 字段集合钉死(深色为玻璃质感, 浅色仅阴影)
    assert {n for n, v in vars(dt.DARK_BASE).items() if is_rgba(v)} == {
        "bg_card", "bg_hover", "bg_input", "border", "border_soft",
        "scrollbar_bg", "scrollbar_thumb", "overlay_shadow"}
    assert {n for n, v in vars(dt.LIGHT_BASE).items() if is_rgba(v)} == {"overlay_shadow"}

    for a in dt.ACCENTS.values():
        assert is_hex(a.primary) and is_hex(a.secondary) and is_hex(a.light_primary)
        assert is_rgba(a.primary_glow)


def test_readonly_containers():
    import dataclasses
    import pytest
    for container in (dt.BASES, dt.ACCENTS, dt.RADIUS, dt.FONT_SIZES):
        with pytest.raises(TypeError):
            container["x"] = 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        dt.DARK_BASE.bg_start = "#000000"


def test_accent_format_full_scan():
    """accent 色值字段全扫描(None 与元组元素均覆盖), 防止新增色字段时漏检

    注: key/label 是身份元数据(str), 非色值, 须排除; 新增的色值字段会自动被扫描覆盖,
    新增的非色字段则会因本断言失败而强制显式登记到 NON_COLOR(即有意识地漏检)。
    """
    NON_COLOR = {"key", "label"}
    is_hex = lambda c: isinstance(c, str) and c.startswith("#") and len(c) == 7
    is_rgba = lambda c: isinstance(c, str) and c.startswith("rgba(")

    def ok(v):
        if v is None:
            return True
        if isinstance(v, tuple):
            return all(is_hex(x) or is_rgba(x) for x in v)
        return is_hex(v) or is_rgba(v)

    for a in dt.ACCENTS.values():
        fields = vars(a)
        assert NON_COLOR <= set(fields), "NON_COLOR 含未知字段"
        for name, value in fields.items():
            if name in NON_COLOR:
                continue
            assert ok(value), f"{a.key}.{name}={value!r} 格式非法"


def test_primary_glow_derives_from_primary():
    """glow 必须是由 primary 派生的 rgba(同 RGB, alpha∈(0,1)) —— 不变量而非硬钉"""
    import re
    for a in dt.ACCENTS.values():
        m = re.fullmatch(r"rgba\((\d+),(\d+),(\d+),([0-9.]+)\)", a.primary_glow)
        assert m, f"{a.key} glow 非法: {a.primary_glow}"
        derived = "#%02x%02x%02x" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        assert derived == a.primary, f"{a.key}: glow {derived} != primary {a.primary}"
        assert 0 < float(m.group(4)) < 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: FAIL（模块缺失导致的收集错误，报 `ImportError: cannot import name 'design_tokens'` 或 `ModuleNotFoundError: No module named 'src.gui.design_tokens'` 均可）

- [ ] **Step 3: Write minimal implementation**

```python
"""设计令牌层 — 深空玻璃重设计（纯数据, 无 Qt 依赖）

规格来源: docs/superpowers/specs/2026-09-10-ui-redesign-design.md

颜色格式契约（消费方必读）:
  - "#RRGGBB"  → 可交给 QColor / 需要具体色的场景
  - "rgba(...)" → 仅用于 QSS 字符串插值; QColor("rgba(...)") 无效且不报错,
    直接使用会静默画成黑色。需要带 alpha 的 QColor 时, 用 styles.color_alpha()
    从 #hex 主色派生。
  - 常量容器(BASES/ACCENTS/RADIUS/FONT_SIZES)为只读(MappingProxyType),
    禁止就地修改。
  卡片阴影不纳入令牌: 深色卡片无阴影(靠边框), 浅色卡片微影
  0 2px 8px rgba(30,40,90,0.06) —— 见 spec §3.2/§3.4。
"""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

__all__ = ["BasePalette", "PersonaAccent", "DARK_BASE", "LIGHT_BASE",
           "BASES", "ACCENTS", "RADIUS", "SPACING", "FONT_SIZES",
           "BUBBLE_ME_ANGLE", "BG_ANGLE", "EMPHASIS_TEXT"]


@dataclass(frozen=True)
class BasePalette:
    """主题底座（深/浅两套）"""
    bg_start: str
    bg_end: str
    bg_card: str          # surface: 卡片/气泡底
    bg_hover: str         # surface.hi
    bg_input: str
    overlay_bg: str       # 抽屉/浮层底
    overlay_shadow: str
    text_primary: str
    text_secondary: str
    text_hint: str
    border: str
    border_soft: str
    scrollbar_bg: str
    scrollbar_thumb: str
    error: str
    success: str
    warning: str


@dataclass(frozen=True)
class PersonaAccent:
    """角色专属色（切换角色时全 UI 联动的部分）"""
    key: str
    label: str
    primary: str              # 深色模式主点缀色
    primary_glow: str         # 柔光（低透明度的 primary）
    light_primary: str        # 浅色模式加深版（对比度保障）
    secondary: str            # 次级点缀（挑染/眼部色等）
    tertiary: Optional[str]   # 第三色（金微线/星点等，可空）
    bubble_me_stops: Tuple[str, str]       # 用户气泡 130° 渐变
    bubble_me_text: str                     # 气泡文字色
    emphasis_stops: Tuple[str, str]         # 强调件（按钮/徽记）渐变
    bg_override: Optional[Tuple[str, str]]  # 底色变体（仅普瑞赛斯；仅深色模式生效，浅色忽略）
    light_bubble_me_stops: Tuple[str, str]
    light_emphasis_stops: Tuple[str, str]


# ── 深色底座（spec §3.1）──
DARK_BASE = BasePalette(
    bg_start="#0b0f16", bg_end="#151c2c",
    bg_card="rgba(255,255,255,0.06)", bg_hover="rgba(255,255,255,0.10)",
    bg_input="rgba(255,255,255,0.06)",
    overlay_bg="#0d1117", overlay_shadow="rgba(0,0,0,0.40)",
    text_primary="#e6edf3", text_secondary="#b6c2cf", text_hint="#8b949e",
    border="rgba(255,255,255,0.12)", border_soft="rgba(255,255,255,0.08)",
    scrollbar_bg="rgba(255,255,255,0.04)", scrollbar_thumb="rgba(255,255,255,0.16)",
    error="#ff5f72", success="#3fd08a", warning="#e8b34b",
)

# ── 浅色底座（spec §3.2）──
LIGHT_BASE = BasePalette(
    bg_start="#f2f4f9", bg_end="#e9ecf5",
    bg_card="#ffffff", bg_hover="#f4f6fb",
    bg_input="#f2f3f8",
    overlay_bg="#ffffff", overlay_shadow="rgba(30,40,90,0.16)",
    text_primary="#23272f", text_secondary="#4b5563", text_hint="#8a93a6",
    border="#e3e7f0", border_soft="#eceff5",
    scrollbar_bg="#eef0f6", scrollbar_thumb="#c9cfdb",
    error="#d93a52", success="#1e9e63", warning="#b97f18",
)

BASES: Mapping[str, BasePalette] = MappingProxyType({"dark": DARK_BASE, "light": LIGHT_BASE})

# ── 角色专属色（spec §2.1, 经用户逐角色确认）──
ACCENTS: Mapping[str, PersonaAccent] = MappingProxyType({
    "silver_wolf": PersonaAccent(
        key="silver_wolf", label="银狼",
        primary="#6f7bff", primary_glow="rgba(111,123,255,0.25)",
        light_primary="#4f5bd5",
        secondary="#4dd2ff", tertiary="#e2e8f0",
        bubble_me_stops=("#4a3fd0", "#6f7bff"), bubble_me_text="#ffffff",
        emphasis_stops=("#6f7bff", "#9fa8ff"),
        bg_override=None,
        light_bubble_me_stops=("#4f5bd5", "#7b6ff0"),
        light_emphasis_stops=("#4f5bd5", "#8a7cf0"),
    ),
    "flare": PersonaAccent(
        key="flare", label="流萤",
        primary="#2ee6d6", primary_glow="rgba(46,230,214,0.22)",
        light_primary="#0e9d90",
        secondary="#d0b070", tertiary=None,
        bubble_me_stops=("#1f8f86", "#3fc9b8"), bubble_me_text="#03221f",
        emphasis_stops=("#2ee6d6", "#e9f8f5"),
        bg_override=None,
        light_bubble_me_stops=("#18a99c", "#5fd8cb"),
        light_emphasis_stops=("#0e9d90", "#8fe8dd"),
    ),
    "kelsier": PersonaAccent(
        key="kelsier", label="凯尔希",
        primary="#b9c2c9", primary_glow="rgba(185,194,201,0.22)",
        light_primary="#86929f",   # 对比度修正: 对白底 3.17:1 (原 #8b98a5 仅 2.94)
        secondary="#2fae7a", tertiary="#c9a961",
        bubble_me_stops=("#4a5a63", "#7d8f99"), bubble_me_text="#ffffff",
        emphasis_stops=("#8b98a5", "#c9d2d9"),
        bg_override=None,
        light_bubble_me_stops=("#5f6f7a", "#93a2ae"),
        light_emphasis_stops=("#5f6f7a", "#86929f"),   # 浅色加深版(原 #8b98a5 对白底仅 2.94 不达标)
    ),
    "puresis": PersonaAccent(
        key="puresis", label="普瑞赛斯",
        primary="#a98cf0", primary_glow="rgba(169,140,240,0.25)",
        light_primary="#6a48c8",
        secondary="#ffffff", tertiary=None,
        bubble_me_stops=("#5b3fb0", "#a98cf0"), bubble_me_text="#ffffff",
        emphasis_stops=("#a98cf0", "#ffffff"),
        bg_override=("#0d0820", "#171034"),
        light_bubble_me_stops=("#6a48c8", "#a98cf0"),
        light_emphasis_stops=("#6a48c8", "#c9b6ff"),
    ),
})

# ── 形状常量（spec §3.4）──
BUBBLE_ME_ANGLE = 130    # 用户气泡渐变角度(唯一真相源, 消费方换算为 QSS x1,y1,x2,y2)
BG_ANGLE = 140           # 主底渐变角度(唯一真相源)
EMPHASIS_TEXT = "#0b0f16"  # 强调件(渐变徽记)文字色: 对四角色两模式浅端均 >=3.0
RADIUS = MappingProxyType({"card": 12, "bubble": 14, "bubble_tail": 4, "button": 9, "input": 9, "drawer": 16})
SPACING = (4, 8, 12, 16, 24, 32)
FONT_SIZES = MappingProxyType({"body": 15, "sub": 13, "hint": 11})
```

> 实现注：`BASES`/`ACCENTS` 就地用 `MappingProxyType({...})` 包装字面量（如上代码块）；`resolve()`（Task 3）返回的 dict 中直接引用这些只读对象。

- [ ] **Step 4: Run test to verify it passes**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: `11 passed`

- [ ] **Step 5: Commit**

```bash
git add src/gui/design_tokens.py tests/test_design_tokens.py
git commit -m "feat(ui): 设计令牌层骨架(深/浅底座+四角色专属色)"
```

---

### Task 2: 对比度工具与可读性保障

**Files:**
- Modify: `src/gui/design_tokens.py`（文件末尾追加）
- Modify: `tests/test_design_tokens.py`（追加测试）

- [ ] **Step 1: Write the failing test**（追加到 `tests/test_design_tokens.py` 末尾）

```python
def test_contrast_known_pairs():
    # 白对黑 = 21
    assert round(dt.contrast_ratio("#ffffff", "#000000")) == 21
    # 相邻灰对比低
    assert dt.contrast_ratio("#888888", "#8a8a8a") < 1.2


def test_accent_primary_readable_on_dark_card():
    """深色模式下, 角色主色对"卡片底"的对比度 >= 3（点缀色可用性下限）"""
    for key, a in dt.ACCENTS.items():
        ratio = dt.contrast_ratio(a.primary, "#151c2c")
        assert ratio >= 3.0, f"{key} 深色主色对比不足: {ratio:.2f}"


def test_accent_light_primary_readable_on_light_card():
    for key, a in dt.ACCENTS.items():
        ratio = dt.contrast_ratio(a.light_primary, "#ffffff")
        assert ratio >= 3.0, f"{key} 浅色主色对比不足: {ratio:.2f}"


def test_bubble_text_readable_on_both_stops():
    """气泡文字对渐变两端均 >= 3.0 (AA 大字号底线; 15px 正文理想值 4.5)"""
    for key, a in dt.ACCENTS.items():
        for stops in (a.bubble_me_stops, a.light_bubble_me_stops):
            for stop in stops:
                ratio = dt.contrast_ratio(a.bubble_me_text, stop)
                assert ratio >= 3.0, f"{key} {a.bubble_me_text} on {stop}: {ratio:.2f}"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: FAIL with `AttributeError: module 'src.gui.design_tokens' has no attribute 'contrast_ratio'`

- [ ] **Step 3: Write minimal implementation**（追加到 `design_tokens.py` 末尾）

```python
def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _hex_rgb(hex_color: str) -> Tuple[float, float, float]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def relative_luminance(hex_color: str) -> float:
    r, g, b = (_srgb_to_linear(c) for c in _hex_rgb(hex_color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """WCAG 对比度, 1.0 ~ 21.0"""
    la, lb = relative_luminance(hex_a), relative_luminance(hex_b)
    lo, hi = min(la, lb), max(la, lb)
    return (hi + 0.05) / (lo + 0.05)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: `15 passed`
（若有断言 `<3.0`：调对应色值后重跑，直至全过——**不要放宽断言**。已知需要调整三处（`#a98cf0` 同时出现在普瑞赛斯深/浅两套气泡渐变亮端）：①普瑞赛斯 `bubble_me_stops` 亮端 `#a98cf0`→`#8f6fd8`；②普瑞赛斯 `light_bubble_me_stops` 亮端 `#a98cf0`→`#8f6fd8`；③凯尔希 `light_bubble_me_stops` 亮端 `#93a2ae`→`#7b8a97`——保持色相压暗亮端即可（实测 2.73→3.87 / 2.62→3.54）。**量化提示**：白字 ≥3.0 要求停靠点亮度 ≤0.30，上述两点亮度为 0.3346/0.3508，需压暗约一档（非微调），实质是压缩渐变两端亮度跨度。改完同步更新 Task 1 的钉死断言与 spec §9。同时顺手做本任务内的两个 Minor 修复：①`test_accent_format_full_scan` 增加 None 白名单守卫（`{v is None 的字段名} <= {"tertiary", "bg_override"}`），修正 docstring 的过度承诺；②`test_readonly_containers` 中对 frozen 的断言改用局部构造实例，避免变异场景下污染模块级对象）

- [ ] **Step 5: Commit**

```bash
git add src/gui/design_tokens.py tests/test_design_tokens.py
git commit -m "feat(ui): 令牌层对比度工具+四角色可读性校验"
```

---

### Task 3: 主题合成 `resolve()`（底座 × 角色 × 模式）

**Files:**
- Modify: `src/gui/design_tokens.py`（追加）
- Modify: `tests/test_design_tokens.py`（追加）

- [ ] **Step 1: Write the failing test**（追加）

```python
def test_resolve_merges_base_and_accent():
    t = dt.resolve("silver_wolf", "dark")
    assert t["primary"] == "#6f7bff"
    assert t["bg_start"] == "#0b0f16"
    assert t["mode"] == "dark"
    assert t["persona"] == "silver_wolf"


def test_puresis_overrides_background_only():
    t_p = dt.resolve("puresis", "dark")
    t_w = dt.resolve("silver_wolf", "dark")
    assert t_p["bg_start"] == "#0d0820"      # 紫黑星空变体(仅深色)
    assert t_w["bg_start"] == "#0b0f16"      # 其余角色不受影响
    t_pl = dt.resolve("puresis", "light")
    assert t_pl["bg_start"] == "#f2f4f9" and t_pl["bg_end"] == "#e9ecf5"  # 浅色不得套用紫黑变体


def test_light_mode_swaps_base_and_primary():
    t = dt.resolve("silver_wolf", "light")
    assert t["bg_start"] == "#f2f4f9"
    assert t["primary"] == "#4f5bd5"
    assert t["bubble_me_stops"] == ("#4f5bd5", "#7b6ff0")


def test_resolve_accepts_chinese_label():
    """GUI 侧流动的是中文显示名, 必须可直接传入"""
    assert dt.resolve("凯尔希", "dark")["persona"] == "kelsier"
    assert dt.resolve("银狼", "dark")["primary"] == "#6f7bff"
    assert dt.resolve_accent("流萤").key == "flare"


def test_unknown_inputs_fall_back():
    t = dt.resolve("nobody", "sepia")
    assert t["persona"] == "silver_wolf" and t["mode"] == "dark"
    assert dt.resolve_accent("不存在") .key == "silver_wolf"
    assert dt.resolve("银狼", [])["mode"] == "dark"            # 不可哈希输入也回落而非抛错
    assert dt.resolve("银狼", [])["bg_start"] == "#0b0f16"      # 底座选择同步回落(与 mode 一致)
    assert dt.resolve_accent([]).key == "silver_wolf"          # 身份解析同样容错非 str 输入


def test_resolve_keyset_pinned():
    """返回键集合由 dataclass 字段派生(非硬编码快照): dataclass 新增字段而 resolve()
    忘记透传时会真被拦住 —— 硬编码快照对此方向无感(假绿灯)。"""
    import dataclasses
    COLLAPSE = {"key": "persona", "light_primary": "primary",
                "light_bubble_me_stops": "bubble_me_stops",
                "light_emphasis_stops": "emphasis_stops", "bg_override": None}
    names = (f.name for f in dataclasses.fields(dt.PersonaAccent))
    derived = ({f.name for f in dataclasses.fields(dt.BasePalette)}
               | {COLLAPSE.get(n, n) for n in names if COLLAPSE.get(n, n)}
               | {"mode", "radius", "spacing", "font_sizes", "emphasis_text"})
    for persona, mode in (("silver_wolf", "dark"), ("puresis", "light")):
        assert set(dt.resolve(persona, mode)) == derived
    # 直通值也钉住: 常量对象与 emphasis_text 必须原样透传
    t = dt.resolve("silver_wolf", "dark")
    assert t["radius"] is dt.RADIUS and t["spacing"] is dt.SPACING
    assert t["font_sizes"] is dt.FONT_SIZES and t["emphasis_text"] == dt.EMPHASIS_TEXT


def test_hex_input_guard():
    """对比度工具只接受 #RRGGBB; 非法格式必须响亮失败(静默给错答案更糟)

    背景: color_hex_alpha() 会产出 #RRGGBBAA(8位), rgba(...) 也在本模块格式契约内,
    两者传入若不报错即为静默错误。
    """
    import pytest
    for bad in ("#fff", "#a98cf", "#a98cf08", "ABCDEF", "rgba(255,255,255,0.06)"):
        with pytest.raises(ValueError):
            dt.contrast_ratio(bad, "#ffffff")


def test_contrast_midtone_anchor():
    """中间调锚点: 对 sRGB 线性化与亮度系数都敏感(2.73 冒烟测试抓不到的公式漂移在这里会现形)"""
    assert round(dt.contrast_ratio("#767676", "#ffffff"), 2) == 4.54
```

- [ ] **Step 2: Run test to verify it fails**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: FAIL with `AttributeError: ... has no attribute 'resolve'`

- [ ] **Step 3: Write minimal implementation**

先给对比度工具加输入守门（M1 修复，就地改 `_hex_rgb` 与其上方新增编译期正则；并给 `relative_luminance` 补 docstring）：

```python
import re as _re

_HEX6 = _re.compile(r"#[0-9a-fA-F]{6}")
```
（`import` 放文件顶部 import 区；`_HEX6` 放 `_hex_rgb` 上方）
```python
def _hex_rgb(hex_color: str) -> Tuple[float, float, float]:
    if not _HEX6.fullmatch(hex_color):
        raise ValueError(f"仅支持 #RRGGBB 格式: {hex_color!r}")
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255)


def relative_luminance(hex_color: str) -> float:
    """WCAG 相对亮度(输入须为 #RRGGBB, 否则 ValueError)"""
    r, g, b = (_srgb_to_linear(c) for c in _hex_rgb(hex_color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
```

然后追加 `resolve` 实现，并**把 `resolve` 加入 `__all__`**（与 `resolve_accent` 同为公开 API）：

```python
DEFAULT_PERSONA = "silver_wolf"
DEFAULT_MODE = "dark"


def resolve_accent(key_or_label: str) -> PersonaAccent:
    """接受 slug(silver_wolf/…) 或中文显示名(银狼/…); 均未命中回落默认角色。

    项目存在两套 id 空间(GUI 侧流动中文名, 语音侧流 slug), 容错收在这一个边界上。
    """
    if isinstance(key_or_label, str) and key_or_label in ACCENTS:
        return ACCENTS[key_or_label]
    for accent in ACCENTS.values():
        if accent.label == key_or_label:
            return accent
    return ACCENTS[DEFAULT_PERSONA]


def resolve(persona_key: str, mode: str) -> dict:
    """合成最终令牌: 底座字段 + 角色点缀字段(按模式挑选), 非法输入回落默认"""
    accent = resolve_accent(persona_key)
    base = BASES[mode] if isinstance(mode, str) and mode in BASES else BASES[DEFAULT_MODE]
    is_light = base is LIGHT_BASE
    bg_start, bg_end = base.bg_start, base.bg_end
    if accent.bg_override and not is_light:
        bg_start, bg_end = accent.bg_override
    return {
        "persona": accent.key, "mode": (mode if isinstance(mode, str) and mode in BASES else DEFAULT_MODE),
        "label": accent.label,
        # 底座
        "bg_start": bg_start, "bg_end": bg_end,
        "bg_card": base.bg_card, "bg_hover": base.bg_hover, "bg_input": base.bg_input,
        "overlay_bg": base.overlay_bg, "overlay_shadow": base.overlay_shadow,
        "text_primary": base.text_primary, "text_secondary": base.text_secondary,
        "text_hint": base.text_hint,
        "border": base.border, "border_soft": base.border_soft,
        "scrollbar_bg": base.scrollbar_bg, "scrollbar_thumb": base.scrollbar_thumb,
        "error": base.error, "success": base.success, "warning": base.warning,
        # 角色点缀
        "primary": accent.light_primary if is_light else accent.primary,
        "primary_glow": accent.primary_glow,
        "secondary": accent.secondary, "tertiary": accent.tertiary,
        "bubble_me_stops": accent.light_bubble_me_stops if is_light else accent.bubble_me_stops,
        "bubble_me_text": accent.bubble_me_text,
        "emphasis_stops": accent.light_emphasis_stops if is_light else accent.emphasis_stops,
        "emphasis_text": EMPHASIS_TEXT,
        # 形状
        "radius": RADIUS, "spacing": SPACING, "font_sizes": FONT_SIZES,
    }
```

> **本任务同批修复（来自 P1-3 质量审查）**:
> ①`test_four_accents_present_with_project_slugs` 末尾补一行 label 唯一性断言:
> `assert len({a.label for a in dt.ACCENTS.values()}) == len(dt.ACCENTS)  # label 唯一, 中文名解析无歧义`
> ②`PersonaAccent.primary_glow` 字段注释更新为:
> `# 柔光（低透明度的 primary）; 为深色模式设计 —— 浅色模式如需光斑由 P2 从 light_primary 派生(暂不单设字段)`
> ③keyset 测试改为 dataclass 字段派生式（见上）+ 直通值钉死 + 浅色不得套紫黑底断言 + `_HEX6` 用 `fullmatch` 与显式三元组返回（见 Step 3 内说明）
> ④`mode` 标签取自请求值并防御不可哈希输入；`base` 查询同样前置 `isinstance` 守卫（否则 `.get` 先于返回字典抛 TypeError）；`resolve_accent` 的 dict 查询同样守 `isinstance(key_or_label, str)`。测试端补三行断言（mode 回落 / 底座回落 / 身份解析容错）
> 提交信息相应改为 `feat(ui): 主题合成 resolve()+对比度输入守门`

- [ ] **Step 4: Run test to verify it passes**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: `23 passed`

- [ ] **Step 5: Commit**

```bash
git add src/gui/design_tokens.py tests/test_design_tokens.py
git commit -m "feat(ui): 主题合成 resolve()+对比度输入守门(中文名容错/派生式keyset)"
```

---

### Task 4: `styles.py` 接入 API（旧界面零回归）

**Files:**
- Modify: `src/gui/styles.py`（仅在文件头部追加，不改动既有内容）
- Test: `tests/test_design_tokens.py`（追加）

- [ ] **Step 1: Write the failing test**（追加）

```python
def test_styles_api_persona_and_mode():
    from src.gui import styles
    assert styles.get_persona_accent() == "silver_wolf"
    styles.set_persona_accent("flare")
    assert styles.resolved_tokens()["primary"] == "#2ee6d6"
    styles.set_theme_mode("light")
    assert styles.resolved_tokens()["mode"] == "light"
    styles.set_persona_accent("nobody")       # 非法 → 回落
    assert styles.resolved_tokens()["persona"] == "silver_wolf"
    # GUI 侧流动的中文显示名必须可直接用; 容器内保存归一化 slug
    styles.set_persona_accent("凯尔希")
    assert styles.get_persona_accent() == "kelsier"
    assert styles.resolved_tokens()["persona"] == "kelsier"
    # 模式非法值回落分支(变异①的封口; 注意须读 get_theme_mode 本身 —— resolve() 有二次兜底,
    # 只断言 resolved_tokens()["mode"] 会是空断言)
    styles.set_theme_mode("sepia")
    assert styles.get_theme_mode() == "dark"       # 状态本身已回落(resolve 的二次兜底不算数)
    assert styles.resolved_tokens()["mode"] == "dark"
    styles.set_theme_mode([])                      # 不可哈希同样回落而非抛错
    assert styles.get_theme_mode() == "dark"
    assert styles.resolved_tokens()["mode"] == "dark"
    # 复原, 避免影响其它测试
    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")


def test_legacy_theme_untouched():
    """兼容性: 旧 API 仍可用且返回旧主题对象(钉 2 个值防误改, 不做整表快照)"""
    from src.gui import styles
    t = styles.theme()
    assert t.primary == "#00e5ff" and t.bubble_ai == "#2a1d50"


def test_set_persona_accent_reports_fallback(caplog):
    """M5: 回落必须是可见的(debug 日志), 不改变 resolve() 契约; 非 str 输入同样记日志"""
    import logging
    from src.gui import styles
    with caplog.at_level(logging.DEBUG):
        styles.set_persona_accent("nobody")
        assert any("回落" in r.getMessage() for r in caplog.records)
        caplog.clear()
        styles.set_persona_accent(None)          # 非 str 输入也必须记日志(M5 诊断完整性)
        assert any("回落" in r.getMessage() for r in caplog.records)
    styles.set_persona_accent("silver_wolf")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: FAIL with `AttributeError: module 'src.gui.styles' has no attribute 'get_persona_accent'`

- [ ] **Step 3: Write minimal implementation**

在 `src/gui/styles.py` **顶部 import 区之后**追加（不动其他任何内容）：

```python
# ============================================================
#  新令牌层接入 (P1) — 旧 Theme/COLORS 全部保留, 此处只加新 API
# ============================================================
from . import design_tokens as _dt

_persona_accent = _dt.DEFAULT_PERSONA
_theme_mode = _dt.DEFAULT_MODE

_accent_logger = logging.getLogger(__name__)


def set_persona_accent(key: str):
    """切换角色专属色; 接受 slug 或中文显示名; 未命中回落默认角色并记 debug 日志(M5)。

    注意: 传入中文名时容器内保存的是 slug(如 "凯尔希" -> "kelsier")。
    """
    global _persona_accent
    resolved = _dt.resolve_accent(key)
    if not (isinstance(key, str) and (key in _dt.ACCENTS or key == resolved.label)):
        _accent_logger.debug("set_persona_accent(%r) 未命中, 回落 %s", key, resolved.key)
    _persona_accent = resolved.key


def get_persona_accent() -> str:
    return _persona_accent


def set_theme_mode(mode: str):
    """切换深色/浅色（非法值回落到 dark; 非 str/不可哈希同样回落, 与 resolve 边界一致）"""
    global _theme_mode
    _theme_mode = mode if isinstance(mode, str) and mode in _dt.BASES else _dt.DEFAULT_MODE


def get_theme_mode() -> str:
    return _theme_mode


def resolved_tokens() -> dict:
    """当前角色 × 当前模式 的合成令牌（P2 起各组件从这里取色）"""
    return _dt.resolve(_persona_accent, _theme_mode)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/test_design_tokens.py -q`
Expected: `26 passed`

> **本任务同批修复（来自 P1-3 收口复核的 3 条 Minor）**:
> ①`resolve()` 中重复的 mode 条件结构化：`mode_key = mode if isinstance(mode, str) and mode in BASES else DEFAULT_MODE; base = BASES[mode_key]`，返回字典用 `"mode": mode_key`（消除"标签与底座各判各的"脱钩风险）
> ②`test_hex_input_guard` 的 bad 元组末尾加 `"#a98cf0\n"`（尾随换行必须被拒绝）
> ③`test_puresis_overrides_background_only` 中注释改为 `# 紫黑星空变体(仅深色)`（与计划口径一致）

- [ ] **Step 5: 全量回归（确认旧界面逻辑未被碰坏）**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/ -q`
Expected: `45 passed`（原 19 + 新 26）

- [ ] **Step 6: Commit**

```bash
git add src/gui/styles.py tests/test_design_tokens.py
git commit -m "feat(ui): styles.py 接入令牌 API(角色/模式切换), 旧主题零改动"
```

---

### Task 5: 模块清单与记忆同步（收尾）

**Files:**
- Modify: `模块清单.md`（第三节 GUI 表格追加一行）

- [ ] **Step 1: 更新模块清单**

在 `模块清单.md` 的「四、GUI / 桌宠 / 游戏」表格中追加一行：

```markdown
| `src/gui/design_tokens.py` | ✅ 新增(P1) | 重设计令牌层: 深/浅底座 + 四角色专属色 + resolve 合成; styles.py 暴露 set_persona_accent/set_theme_mode |
```

- [ ] **Step 2: 运行测试确认无回归**

Run: `"/c/Program Files/Python312/python.exe" -m pytest tests/ -q`
Expected: `45 passed`

- [ ] **Step 3: Commit**

```bash
git add 模块清单.md
git commit -m "docs: 模块清单补充设计令牌层"
```

---

## Self-Review 记录

- **Spec 覆盖**：本计划仅覆盖 spec 的 **P1 令牌** 阶段（§3 全部令牌 + §2.1 配色定盘 + §6.1 令牌层）。spec 其余章节（§4 布局、§5 组件、§6.2-6.4、P2-P5）**故意不在本计划内**，将分别产出后续计划（见下）。
- **占位符扫描**：无 TBD/TODO；每个代码步骤均为完整可执行代码。
- **类型一致性**：`PersonaAccent` 字段名（`light_primary / bubble_me_stops / emphasis_stops / bg_override`）在 Task 1 定义、Task 3/4 使用一致；`resolve()` 键名与测试断言一致。

## 后续阶段（各自独立成计划，待 P1 落地后编写）

- **P2 玻璃组件**：`glass_decor.py`（GlassCard/GlassButton/GlassInput/RailItem/GlassDrawer）+ 设置页试点迁移；此时 `get_*_style` 系列开始从 `resolved_tokens()` 取色。
- **P3 主窗口**：Rail(46px) + 抽屉化三个滑板 + 输入工具组 + 聊天气泡新皮 + 800/1200px 断点。
- **P4 周边**：splash / toast / 宠物底色 / 历史与记忆视图。
- **P5 清理**：停用扫描线/网格默认渲染、旧霓虹组件引用收敛、文档与截图对照。
