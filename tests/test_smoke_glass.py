"""玻璃系统冒烟测试 —— 在真实 Qt 控件树上验收(P2-4)

与 test_glass_decor.py 的分工: 那个测"生成的 QSS 字符串对不对"(纯字符串,
无 QApplication); 这个测"样式真的落到控件上、真的画出来了没有"——
P2-3c 的抽屉透明缺陷正是字符串层面全绿、渲染层面全错的类型。

需要 QApplication; 用 offscreen 平台, 无需显示器(本机 offscreen 无字体渲染,
但本文件只断言像素色, 不依赖文字)。
"""
import ast
import os
import re
import sys
import tempfile
from functools import lru_cache

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def panel(qapp, tmp_path):
    """真实设置面板实例(每次重建, 避免测试间样式串味)"""
    from src.gui import styles
    from src.gui.settings_panel import SettingsPanel
    from src.models.config import ConfigManager
    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    p = SettingsPanel()
    p.load_from_config(ConfigManager(str(tmp_path / "settings.json")))
    p.resize(420, 660)
    yield p
    p.close()
    p.deleteLater()


def _pixel(widget, x, y):
    from PyQt6.QtGui import QColor
    return QColor(widget.grab().toImage().pixel(x, y)).name()


def _same_color(a, b):
    """两个色号是否同色 —— **大小写不敏感**

    Qt 从像素/调色板读出来的 hex 一律小写(`QColor.name()`), 而令牌层写的是大写
    (`#16181C`)。拿它们直接 `==` 等于在比"谁写的大小写": 令牌换个写法, 门禁就假红
    (v3「台面」重做时 8 条门禁因此一起变红, 而渲染一个像素都没错)。色号是**颜色**
    不是字符串, 判据取不区分大小写的相等; 非字符串照旧严格比, 不吞掉 None。
    """
    if isinstance(a, str) and isinstance(b, str):
        return a.lower() == b.lower()
    return a == b


def _brand_ink(widget):
    """BrandMark 的主色 —— 它自绘，没有 QPalette 可读，只能从像素里捞。

    取"不透明像素里出现最多的那个颜色"：中心节点和环上亮子都是满色 primary，
    环是 45% alpha（被 alpha 门槛筛掉），所以众数就是主色。
    """
    img = widget.grab().toImage()
    counts = {}
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > 200:
                counts[c.name()] = counts.get(c.name(), 0) + 1
    return max(counts, key=counts.get) if counts else ""


# 像素差的门槛: 单通道差 > 24 才算"不一样"
#
# Qt6 下 `setMenu()` / 重新 polish 会让抗锯齿边缘抖 1~7 级色差, 用 `!=` 严格比
# 会在全量顺序里读到几百个"差异"(实测颜色对是 `#eae3f8 -> #eae3ff` 这种单通道
# 7 级抖动), 把抖动误判成缺陷。这个 24 与 `_ink` 判定落墨同一个尺子。
_INK_TOL = 24


def _delta(c1, c2):
    """两个 QColor 的最大单通道差"""
    return max(abs(c1.red() - c2.red()),
               abs(c1.green() - c2.green()),
               abs(c1.blue() - c2.blue()),
               abs(c1.alpha() - c2.alpha()))


def _opaque_pixels(icon, size=20):
    """图标真正落墨的像素数

    QIcon.isNull() 只判"有没有 pixmap" —— _make_icon 把一张全透明 QPixmap 包成
    QIcon 时它照样是"非空"的, 所以画空了的图标能骗过 isNull 断言(变异实测存活)。
    """
    img = icon.pixmap(size, size).toImage()
    return sum(1 for y in range(img.height()) for x in range(img.width())
               if img.pixelColor(x, y).alpha() > 0)


def _icon_signature(icon, size=20):
    """位图指纹: 不透明像素的 (x, y, rgba) 全集

    两个 key 指向同一字形时指纹完全相同 —— paint_map 里指错字形不会报错,
    也不会画空白, 只有指纹能发现"memory 其实是 data"。
    """
    img = icon.pixmap(size, size).toImage()
    return frozenset((x, y, img.pixelColor(x, y).rgba())
                     for y in range(img.height()) for x in range(img.width())
                     if img.pixelColor(x, y).alpha() > 0)


def _stroke_color(icon, size=24):
    """描边墨色 = alpha 最高的那个像素的 RGB

    抗锯齿会沿笔画派生一圈过渡色(都是往透明黑方向混出来的), 只有笔画芯部才是
    纯墨色; 取 alpha 最高的像素即可拿到未经混合的原色。
    """
    img = icon.pixmap(size, size).toImage()
    ink, alpha = None, -1
    for y in range(img.height()):
        for x in range(img.width()):
            c = img.pixelColor(x, y)
            if c.alpha() > alpha:
                ink, alpha = c, c.alpha()
    assert alpha > 0, "图标是空白的"
    return ink.name()


def test_voice_preview_button_shows_progress_and_result(panel, qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    panel._nav.setCurrentRow(2)
    panel.show()
    qapp.processEvents()
    requested = []
    panel.voice_preview_requested.connect(lambda: requested.append(True))
    button = panel._voice_preview_btn
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert requested == [True]
    assert not button.isEnabled()
    assert panel._voice_preview_result.isVisible()
    assert panel._voice_preview_result.text() == "正在准备试听…"
    panel.show_voice_preview_result("试听引擎：CosyVoice。GPT-SoVITS 服务不可达")
    assert button.isEnabled()
    assert "CosyVoice" in panel._voice_preview_result.text()


def test_panel_claims_every_contract(panel):
    """面板认领的 objectName 必须合法, 且该有的契约一个不少

    注意: 不是"每个契约都必须在面板里" —— 契约集是全 App 共用的(P3 才用得上
    GlassPrimaryBtn/GlassTab 等), 面板只用其中一部分。所以两个方向分开查:
    向上的"不得有契约外私增", 与向下的"面板必须用的这几个不能漏"。
    容器契约同理是全 App 注册表(settingsPanel/panelHeader 归面板, inputContainer
    归聊天区输入行) —— 下面按名字钉面板那两只, 不用 `| set(CONTAINER_NAMES)`
    一把梭: 那会让"别处新增一只容器契约"变成面板测试的红灯。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_decor import OBJECT_NAMES

    claimed = {w.objectName() for w in panel.findChildren(QWidget)}
    claimed.add(panel.objectName())

    # 反向: 不得出现契约外的 #Glass* 私增(空 objectName 是合法的"不认领")
    stray = {n for n in claimed if n.startswith("Glass")} - set(OBJECT_NAMES)
    assert not stray, f"契约外的 Glass* 名称: {stray}"

    # 正向: 设置面板实际用到的这些, 一个都不能漏。
    # 容器契约与 OBJECT_NAMES 同理是**全 App 注册表**(P3C-3 起 inputContainer
    # 归聊天区的输入行) —— 所以这里按名字钉面板自己那两只, 而不是 `| set(...)`
    # 一把梭: 后者会让"别处新增一只容器契约"变成面板测试的红灯(走错门)。
    # v3: 面板右上角的 ✕ 从 GlassSecondaryBtn 换成 GlassIconBtn —— ghost 键零
    # padding, 28px 宽的键扣掉旧契约的 7px 16px 后内容区是负的(✕ 被挤成空方块)。
    # GlassSecondaryBtn 仍在 OBJECT_NAMES 注册表里(别处可能用), 但面板已零生产者,
    # 不再是"面板必须认领"的那一只。
    must = {"GlassSurface", "GlassNav", "GlassCard", "GlassInput",
            "GlassSectionTitle", "GlassIconBtn",
            "settingsPanel", "panelHeader"}
    assert must <= claimed, f"面板缺少认领: {must - claimed}"


    # 旧主题时代的 objectName 不得复活(它们已无对应样式, 复活即变成裸控件)
    legacy = {"panelNav", "panelTitle", "panelCloseBtn", "panelDivider",
              "pageSubtitle", "modelInfo", "settingLabel", "settingCheck",
              "settingCombo", "settingInput", "settingSpin", "settingSlider",
              "personaList"}
    assert not (legacy & claimed), f"旧 objectName 复活: {legacy & claimed}"


# ══════════════════════════════════════════════════════════
#  P7-G1: 契约件不得自带内联表(CLAUDE.md:「契约件禁止内联表」)
# ══════════════════════════════════════════════════════════
def _contract_widgets_owning_a_sheet(root):
    """AST 扫一棵源树, 找「认领了契约名、又给自己 setStyleSheet」的**同一个变量**

    返回 [(路径, 变量, 契约名, 行号)]。三个口径:

    - **按函数作用域配对, 不按文件**: 文件级匹配会串台 —— `title` 在这个函数里
      认领契约、在另一个函数里被上样式表, 会被拼成一对假阳性(实测给出 8 处含
      行号倒挂的)。
    - **不下潜嵌套函数**: 内层是一个独立作用域, 它的 `container` 不是外层的那个。
    - **键取自表达式**: `close_btn` 与 `self.close_btn` 是两把不同的键, 但同一把键
      在 `_build_ui` 里前后出现两次就是同一个控件。

    误报口径: `apply_glass(w)` 内部的 `setStyleSheet` 是**契约下发**本身, 不算自带
    (它不在本函数作用域里); 认领契约 + `apply_glass` 的组合因此不会误伤。
    """
    import ast
    from pathlib import Path
    from src.gui.glass_decor import OBJECT_NAMES

    def _key(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            base = _key(node.value)
            return None if base is None else f"{base}.{node.attr}"
        return None

    def _own_scope(fn):
        """fn 自身作用域内的节点(遇到嵌套函数/类就停, 那是别人的作用域)"""
        stack = list(fn.body)
        while stack:
            n = stack.pop()
            yield n
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            stack.extend(ast.iter_child_nodes(n))

    names = set(OBJECT_NAMES)
    hits = []
    for p in sorted(Path(root).rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8-sig"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            claimed, sheets = {}, {}
            for node in _own_scope(fn):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                f = node.func
                if not isinstance(f, ast.Attribute):
                    continue
                k = _key(f.value)
                if k is None:
                    continue
                a0 = node.args[0]
                if (f.attr == "setObjectName" and isinstance(a0, ast.Constant)
                        and a0.value in names):
                    claimed.setdefault(k, (a0.value, node.lineno))
                elif f.attr == "setStyleSheet":
                    sheets.setdefault(k, node.lineno)
            for k, (nm, _ln) in claimed.items():
                if k in sheets:
                    hits.append((p.as_posix(), k, nm, sheets[k]))
    return hits


def test_contract_widgets_carry_no_inline_sheet():
    """P7-G1: 认领了契约名的控件, 不许再给自己挂一份样式表

    CLAUDE.md 的原文规则。机制是**就近级联覆盖**: 控件自己那份表在级联里是最内的
    一层, 它声明的属性会压过契约 —— 哪怕契约的选择器更具体、地位更高。而裸声明
    (没有选择器, 如 `padding: 8px;`) 在本控件子树内等价 `*{...}`, 会连**子孙**一起
    匹配: 设置页 `_add_form_row` 的那一条就把整行子树从契约手里夺走了(P3C 计划的
    B5)。所以本条断的是**结构**("这个控件有没有自己那份表"), 不是"表里写了什么" ——
    后者分辨不出"故意覆盖"与"顺手加的", 也挡不住下一个新写的属性。

    ⚠️ 合法写法: 要覆盖契约, 就在**契约里**加一条变体(先例 `#GlassInputHint
    [over="true"]`), 而不是在控件上就地压。

    变异: 给任一契约件加回 `setStyleSheet(...)` ⇒ 本条红。
    """
    hits = _contract_widgets_owning_a_sheet(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "src"))
    shown = " · ".join(f"{p.split('/')[-1]}:{ln} `{k}` 认领 {n}"
                       for p, k, n, ln in hits)
    assert not hits, (
        f"{len(hits)} 处契约件自带了内联样式表 ⇒ 它声明的属性会压过契约, 裸声明还会"
        f"连子孙一起夺走。要在契约里加变体, 不要在控件上压: {shown}")


def test_contract_inline_sheet_scan_has_teeth(tmp_path):
    """P7-G1 的区分度自检: 扫描必须逮住真违规, 且不许误伤三种合法写法

    - 过松: 同作用域认领 + 上表 ⇒ 必须逮到
    - 过严: `apply_glass` 式下发 / 跨作用域(不同函数里的同名变量) / 只认领不上表
      ⇒ 一个都不许算
    """
    (tmp_path / "a.py").write_text(
        'def build(self):\n'
        '    w = QWidget()\n'
        '    w.setObjectName("GlassCard")\n'
        '    w.setStyleSheet("padding: 8px;")\n'
        '    self._x = w\n', encoding="utf-8")
    (tmp_path / "b.py").write_text(
        'def build(self):\n'
        '    w = QWidget()\n'
        '    w.setObjectName("GlassCard")\n'
        '    apply_glass(w)\n'          # 契约下发, 合法
        '    self._x.setStyleSheet(x)\n'  # 键不同(self._x ≠ w), 不算
        '    v = QWidget()\n'
        '    v.setObjectName("GlassNav")\n', encoding="utf-8")  # 只认领, 合法

    found = [(p.split("/")[-1], k, n) for p, k, n, _ln in
             _contract_widgets_owning_a_sheet(tmp_path)]
    assert found == [("a.py", "w", "GlassCard")], (
        f"该只逮住 a.py 的 w/GlassCard, 实得 {found} —— 要么漏(判据空跑), 要么把"
        f"契约下发/跨作用域同名变量/只认领没上表都算进来了(过严)")


# ── #8 后半: 非契约件自带的表, 每一段选择器都得被 `#objectName` 锚住 ──────────

# 现状快照: **0 处**(2026-09-21 收官笔·叶子全清, 见下)。形态两档: "裸声明"(整张表没有花括号) /
# "裸类型"(有选择器但不是每一段都含 `#`, 如 `QPushButton:hover`、`#A QLabel`)。
# 两向钉住: 新增一处 ⇒ 红; 收口了却不删登记 ⇒ 也红(逼着人来销账)。
#
# 已收口的批次(**留痕**: 免得后来人以为"本来就这么少"):
#   · 第2笔 2026-09-17: 5 处**叶子宿主**(chat_widgets.AvatarLabel + memory_view 四标签),
#     73 → 68 处。叶子无子孙 ⇒ 观感逐字节不变(同进程配对探针 4/4 全 0)。
#   · 第3笔 2026-09-17: 13 处**容器宿主**(chat_view 四 / history_panel 一 /
#     main_window 五 / memory_view 一 / ui_enhancements 二), 68 → **55 处**。
#     容器**有子孙** ⇒ 收口会动观感(近祖先的裸声明原先把远处 `#GlassCard` 这类契约
#     压掉了, 收口后玻璃底重新显形), 属设计面 ⇒ 2026-09-17 用户裁决「全收口, 接受观感变化」。
#     ⚠️ 批准时的口径里数是 **12 处**, 实施时逐处判「有没有子孙/挂没挂布局」实测得
#     **13 处** —— 多的是 `ShortcutPanel` 的 `self`: 那张 `QDialog {{...}}` 挂在对话框
#     **自己**身上, 它当然是容器。
#   · 第4笔 2026-09-21: 4 站点 17 处**对话框皮**(history_panel 三张 QMessageBox
#     确认框 + main_window.closeEvent 退出确认), 55 → **38 处**。⚠️ 实测坑:
#     给 Qt 自建 QLabel setObjectName **本身**就改变其 sizeHint 度量(行高
#     19→13, 框高 142→130, 与样式表内容无关) ⇒ labels 零触碰: 颜色走 palette
#     下发(QSS color 不沿树继承), 字号由根规则 font-size 沿字体继承链下发。
#     同进程配对探针(windows 平台)4/4 全 0 —— offscreen 零字体是假绿(F3 已记)
#     且 QMessageBox 一 show 即段错误, 探针走 adjustSize+grab 直抓。
#   · 收官笔 2026-09-21: 4 文件 15 键 38 处**叶子**全清(chat_view 8 / history_panel 11 /
#     main_window 13 / ui_enhancements 6), 38 → **0 处**, 本表清空 ⇒ 门禁转为**纯前向**:
#     再出现任何非契约件的裸选择器/裸声明 ⇒ 红(历史各笔的锚定形态不再逐一钉住, 由
#     配对探针与各专项测试守)。声明逐字节保留, 只加 objectName + `#名` 锚; 级联侦察:
#     玻璃/抽屉契约表里所有 font-size 都挂在 #GlassXxx 命名段上, 没有任何规则会因
#     这批新名字而新匹配 ⇒ 第4笔的 setObjectName 字号坑无触发条件; 同进程配对探针
#     (windows 平台)13 语境全 0。「改名只改一侧」⇒ 仍绿(has_teeth docstring 边界)。
# 空表不是删表: 断言 dict(bad) == {} 照样两头生效(新增红; 空账没有"收口不销账"向)。
_UNSCOPED_INLINE_SHEETS = {
    # 批 N6 星图窗口: 下拉弹层是 Qt 内部件(QAbstractItemView), 无法挂 objectName ——
    # 后代选择器里那一处裸类型登记为真缺口(弹层底/字色走令牌, 视觉受控)。
    ('src/gui/starmap_window.py', 'StarmapWindow._style_bar', '裸类型'): 1,
}

# 三个叶子像素件的豁免**不是免检**: 处数照样钉住(spec §6.2 的老约定, 见用例 docstring)。
# 2026-11-02 v3「台面」: `NeonBadge` 的内联表已改成 `#objectName` 限定(不再是裸类型),
# 于是这张表**清空** —— 一个豁免件都不剩。豁免清空是好事: 裸选择器在本控件子树里
# 等价于 `*{...}`, 连子孙一起匹配。留空表而不是删掉它, 是为了让"又冒出一处裸类型"
# 时立刻变红, 而不是悄悄滑过。
_EXEMPT_LEAF_SITES = {
}

# 盲区: 实参不是字面量 ⇒ 本判据**看不见它写了什么**, 只能按站点计数。
# 必须计数, 否则"把表挪进函数"就是绕过这条门禁的捷径。
_INDIRECT_INLINE_SHEETS = {
    ("scripts/preview_chibi_fade.py", "main"): 1,
    ("scripts/probe_bar_surface.py", "run_mode"): 2,
    ("src/gui/chat_view.py", "ChatView._show_msg_context_menu"): 1,
    ("src/gui/chat_view.py", "ChatView._show_search"): 1,
    ("src/gui/desktop_overlay.py", "DesktopOverlay._sync_outfit_menu"): 1,
    # 动作菜单(2026-10-31 D-4): 同换装菜单的间接下发形态 —— 顶层弹窗 QSS 按
    # objectName 配对, 这里只记"实参是变量"的盲区站点
    ("src/gui/desktop_overlay.py", "DesktopOverlay._sync_action_menu"): 1,
    ("src/gui/desktop_overlay.py", "DesktopOverlay._add_action_chunk"): 1,
    ("src/gui/desktop_overlay.py", "DesktopOverlay.apply_theme"): 2,
    ("src/gui/glass_decor.py", "apply_glass"): 1,
    # 星图面板: 整窗一份模块级 _QSS(深空底 + 条/下拉/按钮 + 六条 #graph* 作用域规则),
    # 由 __init__ 一次性挂上。选择器全部带 #锚(与 setObjectName 字面量配对, 由 12c 后半
    # 那条门禁管), 这里只是"实参是变量"的已知盲区, 记站点不记内容。
    ("src/gui/graph_panel.py", "GraphPanel.__init__"): 1,
    ("src/gui/history_panel.py", "HistoryPanelMixin._on_history_context_menu"): 1,
    ("src/gui/main_window.py", "MainWindow._create_persona_header"): 4,
    ("src/gui/main_window.py", "MainWindow._create_sidebar"): 1,
    ("src/gui/main_window.py", "MainWindow._create_titlebar"): 1,
    ("src/gui/main_window.py", "MainWindow._make_persona_card"): 1,
    ("src/gui/main_window.py", "MainWindow._refresh_theme_surfaces"): 4,
    ("src/gui/main_window.py", "MainWindow._refresh_titlebar"): 1,
    ("src/gui/main_window.py", "MainWindow.init_tray"): 1,
    ("src/gui/radial_menu.py", "RadialMenuItem.refresh_theme"): 1,
}

# ── AST 配对门禁(12c 前半, 2026-09-21 立) ─────────────────────────────────────
# 上一条门禁的已登记边界:「改名只改一侧」⇒ 仍绿 —— 判据只认「选择器里有没有 #」,
# 不认「表还认不认得这只控件」。本条补那一面: inline sheet **选择器段**里的每个 #锚,
# 都必须有同名的 setObjectName("锚") **字面量**生产点(src + main + scripts 全仓配对)。
# 收官笔变异 INFO-1(删 histNewBtn 的 setObjectName ⇒ 旧门禁绿)就是这条守的形态。
# 边界(如实登记, 别读成"配对已证全绿"):
#   · 盲区表(_INDIRECT_INLINE_SHEETS 的 24 处, 实参非字面量)里的锚看不见 —— 与上一条
#     门禁同一覆盖边界;
#   · 动态名(f"#{{var}}")静态不可判 —— _literal_sheet 会把它还原成 `#?`, 不匹配锚
#     正则, 如实跳过(本仓当前选择器段无此形态);
#   · 「有名无锚」不判(实测 39 个: Glass 契约件的名字由集中契约消费, 不走 inline 表);
#   · 变量名 setObjectName(非字面量)生产点静态看不见 —— 真名若被 #锚引用会误报悬空,
#     那种写法进 _ANCHOR_EXCEPTIONS 并写理由。
# 双向都红: 新悬空锚 ⇒ 红; 登记过的悬空锚不再出现(修好了) ⇒ 不销账也红。
# 读数钉: 锚名去重总数变化 ⇒ 红(逼人过目命名面变动, 同 _SINGLE_PRODUCER_READING 口径;
# 基线 75 = 2026-09-21 勘察读数, 与收官笔之后的 114 名/75 锚/0 悬空现状对账)。
_ANCHOR_EXCEPTIONS = {}   # {悬空锚名: "为什么暂时悬空"}
_ANCHOR_INVENTORY_READING = 105  # 2026-12-11：wechat_controller.py 下线（第 0 批清场），6 个锚随文件删除
# (#GraphModeBtn/#GraphModeSwitch) 随"三档高度动画"一起退场, 另有一处装饰锚随
# NeonDivider/ParticleSystem 删除。**变少 = 命名面收口**, 不是丢了功能: v3 的聊天区
# 不再有"档位"这个概念, 星图退成独立页。以后再减要说明是哪一件。
# 100 → 101（同日）：`#systemNote` 系统回执 —— 她自动发到 QQ 的话要在消息流里
# 留一行说明（用户报障"她要是 qq 发布了信息为什么不和我说"），锚名 +1。
# 101 → 111（2026-12-10）：本轮新增面板与 QQ 接入窗的合法配对 —— 角色见闻
# （`persona_journal.py`）、记忆工作台（`memory_workbench.py`）、回复证据
# （`reply_evidence.py`）各自的 Surface/标题/列表/输入锚，加上 QQ 登录窗三键
# `#qqChooseBtn` / `#qqRenewBtn` / `#qqRetryBtn`（内联表从裸 `QPushButton`
# 收成锚点限定，见 `test_non_contract_inline_sheets_are_name_scoped`）。

# ── 圆角站点登记(待裁决④ → 5B, 2026-09-21) ─────────────────────────────────
# 分工: 标题栏三键由 test_titlebar_button_radius_comes_from_the_radius_catalog 守;
# 本登记管**其余** inline 表里 QPushButton 系规则的**字面** border-radius 站点。
# 勘察基线(2026-09-21 普查): 14 组 —— loadMoreBtn 14 / 头按钮 7·8 / 三张确认框
# Yes-No 8(4b 批次新增) / exitAsk 三键 6(closeEvent 批次) / shortcutCloseBtn 8。
# glass_decor 契约件的半径全部 token 驱动({r[..]}px), 非字面量 ⇒ 天然不在面内
# (「断取值来源」口径的另一面: 拨 radius 目录即可整体变, 这里只钉散落的字面量)。
# 双向: 站点半径值变/新增站点 ⇒ 红; 收口(删掉半径)不销账 ⇒ 也红。
_BUTTON_RADIUS_SITES = {
    ("src/gui/chat_message_theme.py", "QPushButton#loadMoreBtn"): ["14"],
    ("src/gui/history_panel.py", "QPushButton#histClearBtn"): ["7"],
    ("src/gui/history_panel.py", "QPushButton#histCloseBtn"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histNewBtn"): ["7"],
    ("src/gui/history_panel.py", "QPushButton#histClearDlgNo"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histClearDlgYes"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histDelDlgNo"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histDelDlgYes"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histNewDlgNo"): ["8"],
    ("src/gui/history_panel.py", "QPushButton#histNewDlgYes"): ["8"],
    ("src/gui/main_window.py", "QPushButton#exitAskBtnCancel"): ["6"],
    ("src/gui/main_window.py", "QPushButton#exitAskBtnExit"): ["6"],
    ("src/gui/main_window.py", "QPushButton#exitAskBtnTray"): ["6"],
    ("src/gui/ui_enhancements.py", "QPushButton#shortcutCloseBtn"): ["8"],
}

_LEAF_EXEMPT_CLASSES = ("NeonBadge",)


def _qss_judgement():
    """把 `test_toast_pet_surfaces` 那把尺子借过来 —— 判据只许有一份, 不复制

    那两条(`_selectors` / `_is_scoped`)加哨兵(`_BARE`)是 P5 尾巴批次立的, 已经带过
    两轮变异(花括号**之后**的裸声明、`QLabel#X` 被误判过严)。这里复制一遍就是制造
    第二本标准, 迟早漂移。导入放函数里(仓库无跨测试导入的先例, 不新增模块级依赖)。
    """
    from test_toast_pet_surfaces import _BARE, _is_scoped, _selectors
    return _selectors, _is_scoped, _BARE


def _innermost_scope(scopes, lineno):
    """**词法包含**该行的最内层作用域 (起行, 止行, 名, 是类) —— 不是"前面最后一个类"

    后者会把模块级的调用错认成某个类的(那正是 F3 时人工 grep 数不到的坑)。
    """
    cands = [s for s in scopes if s[0] <= lineno <= s[1]]
    return min(cands, key=lambda s: s[1] - s[0]) if cands else None


def _enclosing_class(scopes, inner):
    """包住 `inner` 的最内层类名(没有就是空串)"""
    if inner is None:
        return ""
    if inner[3]:
        return inner[2]
    outer = [s for s in scopes if s[3] and s[0] <= inner[0] and s[1] >= inner[1]]
    return min(outer, key=lambda s: s[1] - s[0])[2] if outer else ""


def _literal_sheet(node):
    """把 `setStyleSheet` 的实参还原成"可判"的 QSS 文本; 认不出来 -> None(盲区)

    `Constant` / f-string / `+` 拼接三种能判; 其余(变量 / 函数调用 / 推导式)判不了。
    f-string 的 `{...}` 还原成 `#?`: 名字是算出来的 ⇒ 意图本来就是 # 锚定。
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join("#?" if isinstance(v, ast.FormattedValue)
                       else (_literal_sheet(v) or "") for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal_sheet(node.left), _literal_sheet(node.right)
        return None if left is None or right is None else left + right
    return None


def _inline_style_sites(root):
    """扫 `root/src` + `root/scripts` 每个 `setStyleSheet(...)` 的实参, 判它的选择器

    返回三张 Counter:
      · 违规: (相对路径, 点号作用域如 `MainWindow.init_ui`, 形态) -> 处数
      · 豁免: 同上 —— 宿主是三个叶子像素件
      · 盲区: (相对路径, 点号作用域) -> 处数 —— 实参不是字面量

    ⚠️ 注释(`/* … */`)先剥(借来的 `_selectors` 里就有), 与 glass_decor /
    chat_theme_switch 同一条口径 —— 否则"表尾跟一句注释"会被误报成裸声明
    ("下发了什么样式" vs "文件里出现过什么字")。
    """
    from collections import Counter
    _selectors, _is_scoped, _BARE = _qss_judgement()

    bad, exempt, blind = Counter(), Counter(), Counter()
    for top in ("src", "scripts"):
        for dirpath, _dirnames, filenames in os.walk(os.path.join(root, top)):
            if "__pycache__" in dirpath:
                continue
            for fn in sorted(filenames):
                if not fn.endswith(".py"):
                    continue
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, root).replace(os.sep, "/")
                with open(path, encoding="utf-8-sig") as fh:
                    tree = ast.parse(fh.read())
                scopes = [(n.lineno, getattr(n, "end_lineno", n.lineno), n.name,
                           isinstance(n, ast.ClassDef))
                          for n in ast.walk(tree)
                          if isinstance(n, (ast.ClassDef, ast.FunctionDef,
                                            ast.AsyncFunctionDef))]
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "setStyleSheet" and node.args):
                        continue
                    inner = _innermost_scope(scopes, node.lineno)
                    cls = _enclosing_class(scopes, inner)
                    scope = inner[2] if inner else ""
                    if scope and cls and not inner[3]:
                        scope = cls + "." + scope
                    sheet = _literal_sheet(node.args[0])
                    if sheet is None:
                        blind[(rel, scope)] += 1
                        continue
                    offenders = [s for s in _selectors(sheet) if not _is_scoped(s)]
                    if not offenders:
                        continue
                    kind = ("裸声明" if all(s.startswith(_BARE) for s in offenders)
                            else "裸类型")
                    bucket = exempt if cls in _LEAF_EXEMPT_CLASSES else bad
                    bucket[(rel, scope, kind)] += len(offenders)
    return bad, exempt, blind


def test_non_contract_inline_sheets_are_name_scoped():
    """#8 后半: 非契约件自带的表, 每一段选择器都必须含 `#`(禁裸类型 / 禁裸声明)

    立论(CLAUDE.md「自带内联表的控件」): 非契约件的内联表必须 `#objectName` 限定 ——
    裸选择器在**本控件子树**内等价 `*{...}`, 会连子孙一起匹配; 而更近一层声明的同名
    属性即使选择器更弱也会赢 ⇒ 远处一个不相干的控件悄悄改了契约件的颜色。判据**逐段**
    看(不是整串含 `#`): `#Toast QLabel` 的后一段是裸类型, 照算违规。

    叶子像素件(`NeonBadge`)是 spec §6.2 的明文
    豁免(`color` 形参自成一体的老约定): 自带表、无子孙、不嵌别的契约件 —— 作用域里
    没有别人可伤。但它们**不是免检**: 处数照样钉在 `_EXEMPT_LEAF_SITES` 里, 免得
    「豁免」被读成「可以随便加」的先例。

    **这张表已清空(2026-09-21 收官笔)**: 第 2 笔收口 **5 处叶子宿主**
    (chat_widgets 的 AvatarLabel + memory_view 的 rel/ms/hint/content 四只标签,
    表就地钉成 `#私有名`), 第 3 笔收口 **13 处容器宿主**(chat_view 四 / history_panel 一 /
    main_window 五 / memory_view 一 / ui_enhancements 二), 第 4 笔收口 **4 站点 17 处
    对话框皮**(history_panel 三张 QMessageBox 确认框 + main_window.closeEvent 退出确认
    —— labels 零触碰: 颜色 palette 下发 + 字号根规则继承, 同进程配对探针 4/4 全 0),
    收官笔收口 **4 文件 15 键 38 处叶子**(chat_view 8 / history_panel 11 / main_window 13 /
    ui_enhancements 6) —— 声明逐字节保留, 只加 objectName + `#名` 锚; 级联里没有会因
    新名字而新匹配的 font-size 规则 ⇒ 第 4 笔的 setObjectName 字号坑无触发条件;
    配对探针 13 语境全 0。#8 后半累计 **73 处全清**。收口方向是给那份表
    钉上名字(`#objectName { … }`, 或按 #8 前半的办法立契约)。另 24 处进不了本判据
    (实参是变量/函数调用) ⇒ 进 `_INDIRECT_INLINE_SHEETS` **按站点计数**: 不计数的话,
    「把表挪进函数」就是绕过这条门禁的捷径; 但**今天仓里真实的违规数无法从这条门禁
    读出**(盲区的表长什么样, 它看不见) —— 这是覆盖面的边界, 别读成「干净」。

    **零变化怎么证(第 2 笔的实测)**: 用**同进程配对探针** —— 旧表/新表并排渲染三
    轮交错, 差异必须 0, 且同码自查(old-old / new-new)也必须 0(否则探针自身不可
    信)。**不许拿跨进程 A/B 当判据**: 实测同码两跑在带字形的表面上差 **66~813 px**
    (字形抗锯齿/回退缓存跨进程随机, 与仓库记过的 `⌨`/`🌱` 同类), 噪声底**大于**任
    何改动量 —— 跨进程那 41 px 曾被误读成"回归", 是这条探针把它定性掉的。

    **容器宿主不是「零变化」, 是「该显形的显形」**(第 3 笔实测): 叶子无子孙 ⇒ 收口必然
    0 px; **容器有子孙** ⇒ 只有当某个子孙靠**更远的契约**取同一个属性时才会变。实测
    `memory_view` 的 L67 一旦收口, 卡片底 `(13,17,23)` → `(27,31,37)`(**177,021 px /
    299,200 ≈ 59%**), 而**逐行比对证明几何一点没动**(同一个 y 上字形像素全同) —— 变的
    正是原先被那层裸声明压掉的 `#GlassCard` 玻璃底。所以这一档的验收判据是「**变的只有
    该显形的那些吗**」, 不是「零变化」。⚠️ 测它**必须 mimic 真挂载**(宿主认领契约名 +
    `show()` 之后 `apply_glass`): 单独渲染被测件会得到 **0 px 的假绿** —— 没有玻璃祖先,
    「近祖先压掉远契约」这条根本无从发生。

    与 G1 的分界: 契约件**不许**有表(`test_contract_widgets_carry_no_inline_sheet`,
    要覆盖就去契约里加变体); 本条管**非契约件**的表钉没钉在名字上。两条别混。

    两向都红: 新增一处 ⇒ 红; 收口了却不删登记 ⇒ 也红(口径同 _UNPRODUCED_CONTRACTS)。
    变异: 任一非豁免件加一句裸声明 / 把 `#name{}` 改成裸类型 / 把表挪进函数(⇒ 进盲区
    表, 键变了) / 修好一处不销账 ⇒ 都红。注释里的裸声明 ⇒ **仍绿**(负控);
    **改名只改一侧**(选择器写成 `#X` 而控件 objectName 不是 X, 或干脆删掉
    `setObjectName`) ⇒ **仍绿** —— 判据只认「选择器里有没有 `#`」, 不认「表还认
    不认得这只控件」(该形态已实测登记为边界)。那一面今天靠配对探针守; 要用门禁
    守得再加一条 AST 对照(setObjectName ↔ `#名` 配对), 属新面, 待裁决。⇒ **已立项**(2026-09-21, 12c 前半, 纯测试): 见

    test_inline_sheet_anchors_have_a_matching_objectname。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bad, exempt, blind = _inline_style_sites(root)
    assert dict(bad) == _UNSCOPED_INLINE_SHEETS, (
        f"非契约件的裸选择器/裸声明集变了: 实测 {len(bad)} 键/{sum(bad.values())} 处, "
        f"登记 {len(_UNSCOPED_INLINE_SHEETS)} 键/{sum(_UNSCOPED_INLINE_SHEETS.values())} 处。"
        f"新增 ⇒ 请改成 `#objectName {{ … }}` 再登记(若是真缺口就登记并写理由); "
        f"变少 ⇒ 去 _UNSCOPED_INLINE_SHEETS 里销账(**不销账也红**)。差异: "
        f"{sorted(set(bad.items()) ^ set(_UNSCOPED_INLINE_SHEETS.items()))[:6]}")
    assert dict(exempt) == _EXEMPT_LEAF_SITES, (
        f"叶子像素件的豁免清单变了: 实测 {sorted(exempt.items())}, 登记 "
        f"{sorted(_EXEMPT_LEAF_SITES.items())} —— 豁免件也**按处数钉住**, 多一处就要有人"
        f"确认它仍是「作用域里没有别人可伤」的形态")
    assert dict(blind) == _INDIRECT_INLINE_SHEETS, (
        f"盲区集变了: 实测 {len(blind)} 键/{sum(blind.values())} 处, 登记 "
        f"{len(_INDIRECT_INLINE_SHEETS)} 键/{sum(_INDIRECT_INLINE_SHEETS.values())} 处。"
        f"把表挪进函数**不是**收口, 是把它移出判据面 ⇒ 要么就地写成 `#name{{}}` 字面量, "
        f"要么更新本登记表。差异: "
        f"{sorted(set(blind.items()) ^ set(_INDIRECT_INLINE_SHEETS.items()))[:6]}")


def _anchor_names_in_sheet(sheet):
    """单张 QSS 表 -> 选择器段里的锚名集合(纯函数, 供区分度自检直测)

    只认**花括号之外**的选择器段(_selectors 同一把尺子, 注释先剥) —— 声明体里的
    #rrggbb 颜色天然不在段里; 段内仍过一道小写 hex 保险丝(3/4/6/8 位全小写 hex
    视为颜色, 如 #abc/#ffffff)。动态名 `#?`(f-string 还原物)首字符非字母 ⇒ 不匹配。
    """
    import re
    anchor_re = re.compile(r"#([A-Za-z_][A-Za-z0-9_-]*)")
    hex_color_re = re.compile(r"^[0-9a-f]{3}$|^[0-9a-f]{4}$"
                              r"|^[0-9a-f]{6}$|^[0-9a-f]{8}$")
    out = set()
    for sel in _qss_judgement()[0](sheet):
        for m in anchor_re.finditer(sel):
            tok = m.group(1)
            if not hex_color_re.match(tok):
                out.add(tok)
    return out


def _inline_sheet_anchors_and_names(root):
    """全仓两本账: (setObjectName 字面量名 -> [(rel, lineno)], #锚 -> [(rel, lineno)])

    与 _inline_style_sites 同一条走地面的口径: src + main(经 _app_source_files,
    BOM 安全) + scripts; setStyleSheet 实参经 _literal_sheet 还原(认不出的盲区
    不进来 —— 那一面由 _INDIRECT_INLINE_SHEETS 按站点钉)。本函数**不做判定**,
    判定与读数归用例 —— 勘察器与判据分离, 自检才能直测。
    """
    import os
    names, anchors = {}, {}
    sources = list(_app_source_files())
    for dirpath, _dirnames, filenames in os.walk(os.path.join(root, "scripts")):
        if "__pycache__" in dirpath:
            continue
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            with open(path, encoding="utf-8-sig", errors="ignore") as fh:
                sources.append((rel, fh.read()))
    for rel, text in sources:
        for node in ast.walk(ast.parse(text)):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)):
                continue
            attr = node.func.attr
            if (attr == "setObjectName" and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                names.setdefault(node.args[0].value, []).append((rel, node.lineno))
            elif attr == "setStyleSheet" and node.args:
                sheet = _literal_sheet(node.args[0])
                if sheet is None:
                    continue
                for tok in _anchor_names_in_sheet(sheet):
                    anchors.setdefault(tok, []).append((rel, node.lineno))
    return names, anchors


def test_inline_sheet_anchors_have_a_matching_objectname():
    """#锚配对门禁(12c 前半): inline 表的每个 #锚都必须有同名字面量生产点

    立论: 上一条门禁 test_non_contract_inline_sheets_are_name_scoped 只判「选择器
    里有没有 #」, 实测登记的边界是「改名只改一侧 ⇒ 仍绿」—— 删 setObjectName /
    改名一侧, 选择器照样含 # , 旧门禁看不见, 表从此打在不存在或别的控件上(静默)
    —— 收官笔变异 INFO-1 当场证了这个洞。本条用 AST 对照补上:
    **选择器段里的每个 #锚, 名字必须能在全仓 setObjectName 字面量里找到**。
    配对面是全仓(src + main + scripts), 不是按文件 —— 勘察实测 0 处跨文件锚,
    但全仓口径不给「挪个文件就不红」留门。

    判据四条款:
      ① 自检哨兵: 扫描器必须看见已知真实配对(收官笔的 loadMoreBtn 双侧在册)
         —— 扫描器空转 = 判据恒绿的假绿, 先修扫描器;
      ② 悬空锚集合 == _ANCHOR_EXCEPTIONS 登记(今天从空表起步: 勘察 114 名/
         75 锚/悬空 0) —— 新悬空 ⇒ 红; 修好的不销账 ⇒ 也红;
      ③ 读数钉: 锚名去重总数 == _ANCHOR_INVENTORY_READING(75) —— 命名面一动
         就红, 逼人过目(新增合法配对 ⇒ 更新读数; 这是有意为之, 同
         _SINGLE_PRODUCER_READING 的「钉读数不是抓缺陷」口径);
      ④ 提取逻辑纯函数直测(② 的判据牙口): 锚抓得到 / hex 颜色不算锚 /
         注释里的锚不算 / 伪类(::item, :hover)不挡 / 裸声明表无锚。

    与配对探针的分界: 探针(同进程并排渲染)证「观感逐字节不变」; 本门禁只证
    「表认不认得控件」(静态可判的那一面)。盲区表 24 处里的锚两边都看不见 ——
    覆盖边界如实继承, 别读成「全绿 = 全配对」。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    names, anchors = _inline_sheet_anchors_and_names(root)
    # ① 自检哨兵: 已知真实配对必须双侧在册
    assert "loadMoreBtn" in names and "loadMoreBtn" in anchors, (
        f"扫描器没看见已知配对 loadMoreBtn(名侧 {len(names)} 个/锚侧 "
        f"{len(anchors)} 个) —— 扫描逻辑坏了, 判据会恒绿(假绿), 先修扫描器")
    # ④ 判据牙口(合成输入直测, 不落盘)
    assert _anchor_names_in_sheet("#A1 { color: red; }") == {"A1"}
    assert _anchor_names_in_sheet(
        "#B2:hover, #C3::item { color: #123456; }") == {"B2", "C3"}
    assert _anchor_names_in_sheet("background: #00e5ff;") == set()
    assert _anchor_names_in_sheet("/* #Ghost { } */ #Real { }") == {"Real"}
    assert _anchor_names_in_sheet("color: red;") == set()
    # ② 悬空锚两向
    dangling = sorted(set(anchors) - set(names) - set(_ANCHOR_EXCEPTIONS))
    assert not dangling, (
        f"悬空锚(有 #锚, 无 setObjectName 字面量生产点): {dangling} —— "
        f"要么补 setObjectName('名')让表认得控件, 要么是真缺口就登记进 "
        f"_ANCHOR_EXCEPTIONS 并写理由。锚侧出处: "
        f"{[(n, sorted(set(anchors[n]))[:2]) for n in dangling]}")
    retired = sorted(n for n in _ANCHOR_EXCEPTIONS if n not in anchors)
    assert not retired, (
        f"登记的悬空锚消失了: {retired} —— 修好了就去 _ANCHOR_EXCEPTIONS 销账"
        f"(不销账也红, 口径同 _UNSCOPED_INLINE_SHEETS)")
    # ③ 读数钉
    total = len(anchors)
    assert total == _ANCHOR_INVENTORY_READING, (
        f"锚名去重总数变了: 实测 {total}, 登记 {_ANCHOR_INVENTORY_READING}。"
        f"新增合法配对 ⇒ 更新读数(命名面变动必须有人过目); 变少 ⇒ 查是谁删了锚"
        f"(删锚不删表 = 表打空, 悬空判据会红; 连表一起删 = 收口, 更新读数并留痕)")


def _button_radius_sites():
    """src/gui 内联表 -> {(rel, 锚名): [字面半径px, ...]}(仅 QPushButton 系选择器)

    与锚配对门禁同一条走地面的口径(src+main, _literal_sheet 认不出的盲区不进来);
    选择器**逐段**判(逗号拆开), 键取段首(去伪类) —— hover/:default 变体与基规则
    归并同站。半径只认**字面数字 px**(按数字位匹配): token 驱动({r[..]}px)不在面内。
    """
    import re
    rule_re = re.compile(r"([^{}]+)\{([^}]*)\}")
    rad_re = re.compile(r"border[\w-]*radius:\s*([^;]+);")
    int_re = re.compile(r"(\d+)px")
    out = {}
    for rel, text in _app_source_files():
        if not rel.startswith("src/gui/"):
            continue
        for node in ast.walk(ast.parse(text)):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "setStyleSheet" and node.args):
                continue
            sheet = _literal_sheet(node.args[0])
            if sheet is None:
                continue
            body_all = re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)
            for m in rule_re.finditer(body_all):
                for piece in m.group(1).split(","):
                    piece = piece.strip()
                    if not ("QPushButton" in piece or "Btn" in piece
                            or "Button" in piece):
                        continue
                    for r in rad_re.finditer(m.group(2)):
                        vals = sorted(set(int_re.findall(r.group(1))))
                        if vals:
                            key = (rel, piece.split(":")[0].split(" ")[0])
                            out.setdefault(key, set()).update(vals)
    return {k: sorted(v) for k, v in out.items()}


def test_inline_button_radius_sites_are_pinned():
    """圆角站点登记(待裁决④ → 5B): inline 表里散落的按钮字面半径, 逐站钉住

    立论: 圆角目录(spec §3.4 的 12/14/9/9/16 阶梯)由令牌层统一供给 —— 标题栏
    三键有专属门禁拨目录验证; 但 inline 表里还散着 14 组按钮自带字面半径
    (7/8/6/14px), 它们当初不进目录是**旧实现惯性**, 本条把现状**登记钉住**:
    值不许漂、站点不许悄悄增员(新按钮想带字面半径 ⇒ 先红, 逼它进目录或进登记)。
    收口方向: 某站迁入目录(改用令牌) ⇒ 普查结果少一站 ⇒ 去登记表销账。

    边界: ① glass_decor 契约件的半径全走 {r[..]} 令牌, 不在本面(那是
    test_titlebar_button_radius_comes_from_the_radius_catalog 的拨目录判据);
    ② 非按钮件(QLabel/QMenu::item/滑槽进度条)的字面半径不登记 —— 它们不是
    「按钮圆角」这个类; ③ 盲区表(实参非字面量)看不见, 与既有门禁同边界。
    """
    got = _button_radius_sites()
    assert got == _BUTTON_RADIUS_SITES, (
        f"按钮字面半径站点集变了: 实测 {len(got)} 组, 登记 "
        f"{len(_BUTTON_RADIUS_SITES)} 组。差异: "
        f"{sorted(set(got.items()) ^ set(_BUTTON_RADIUS_SITES.items()))[:6]} —— "
        f"值变 ⇒ 确认设计意图后更新登记; 新增 ⇒ 进目录(令牌)或进登记并写理由; "
        f"消失 ⇒ 收口了就去 _BUTTON_RADIUS_SITES 销账(不销账也红)")


def test_inline_style_scope_scan_has_teeth(tmp_path):
    """#8 后半的区分度自检: 该逮的一个不落, 合法的一个不许误伤

    过松(必须逮到): 裸声明 / 裸类型 / `#A QLabel`(后一段裸类型 —— 整串含 `#` 不算数)
                    / 豁免件(要进 exempt, 不许混进违规)
    过严(不许算出): `#name{…}` / `QLabel#name` / `#A QLabel#b` / 注释里的裸声明 /
                    f-string 里 `#{var}`(名字是算的, 意图就是 # 锚定)
    盲区(必须计数): `setStyleSheet(build_qss())` —— 不许静默
    """
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text(
        'def build(self, var):\n'
        '    w = QWidget()\n'
        '    w.setStyleSheet("background: transparent;")\n'            # 裸声明 ⇒ 逮
        '    v = QWidget()\n'
        '    v.setStyleSheet("QPushButton:hover { color: red; }")\n'    # 裸类型 ⇒ 逮
        '    u = QWidget()\n'
        '    u.setStyleSheet("#A QLabel { color: red; }")\n'            # 后一段裸 ⇒ 逮
        '    t = QWidget()\n'
        '    t.setStyleSheet("#okname\\n{ color: red; }")\n'            # 合规
        '    s = QWidget()\n'
        '    s.setStyleSheet("QLabel#okname { color: red; }")\n'        # 合规
        '    r = QWidget()\n'
        '    r.setStyleSheet("#A QLabel#b { color: red; }")\n'          # 合规
        '    q = QWidget()\n'
        '    q.setStyleSheet("/* background: transparent; */ #okq {}")\n'   # 注释 ⇒ 合规
        '    p = QWidget()\n'
        '    p.setStyleSheet(f"#{var} {{ color: red; }}")\n'            # 合规(# 锚定)
        '    o = QWidget()\n'
        '    o.setStyleSheet(build_qss())\n'                            # 盲区
        '', encoding="utf-8")
    (tmp_path / "src" / "b.py").write_text(
        'class NeonBadge(QWidget):\n'
        '    def _update_style(self):\n'
        '        self.setStyleSheet("QLabel { color: red; }")\n'        # 豁免件 ⇒ exempt
        '', encoding="utf-8")
    bad, exempt, blind = _inline_style_sites(str(tmp_path))
    assert sorted(bad.items()) == [(("src/a.py", "build", "裸声明"), 1),
                                   (("src/a.py", "build", "裸类型"), 2)], (
        f"该逮住 3 处(1 裸声明 + 2 裸类型), 实得 {sorted(bad.items())} —— 漏了就是判据"
        f"空跑, 多算了就是把合法写法(逐段带 # / 注释 / f-string)算进来了")
    assert sorted(exempt.items()) == [(("src/b.py", "NeonBadge._update_style", "裸类型"), 1)], (
        f"豁免件该单独一档, 实得 {sorted(exempt.items())} —— 混进违规会让三件叶子件天天"
        f"红; 但整个豁免件都不扫, 又会让它变成免检(新加的裸声明没人看见)")
    assert sorted(blind.items()) == [(("src/a.py", "build"), 1)], (
        f"盲区该计数, 实得 {sorted(blind.items())} —— 静默掉的话, 把表挪进函数就能绕过"
        f"整条门禁")


def test_settings_form_rows_are_not_cards(panel):
    """P7-G2: B5 的**行为**判据 —— 表单行不再是卡片, 整行子树收得到契约

    B5 的登记原文有两半(P3C 计划 :528), 一条门禁要把两半都断住:

    1. 「容器挂内联 `padding: 8px` → 整行子树收不到契约」—— 裸声明在本控件子树内
       等价 `*{...}`, 把标签的 `2px 0`、输入框的 `7px 10px` 全夺成 8px。
       这里断**行为**: 行内标签的 sizeHint 里带的 padding 必须等于**契约里写的**
       那个数(从 `glass_qss` 现读, 不写死), 被夺走时它会是 8px×2。
    2. 「每行一个 `GlassCard` 边框, 标签看着像输入框」—— 断**结构**: 每页的
       GlassCard 数远小于该页表单行数。

    变异: `_add_form_row` 里加回 `setObjectName("GlassCard")` ⇒ 第 1 段红;
    加回 `setStyleSheet("padding: 8px;")` ⇒ 第 2 段红。
    """
    from PyQt6.QtWidgets import QLabel, QWidget
    from src.gui.glass_decor import OBJECT_NAMES, glass_qss
    from src.gui.styles import resolved_tokens

    stack = panel._stack

    # ── 结构: 每页一张分组卡(角色页是滚动列表, 没有表单行) ──
    counts = [len(stack.widget(i).findChildren(QWidget, "GlassCard"))
              for i in range(stack.count())]
    assert counts == [1, 0, 1, 1, 1, 1], (
        f"每页的 GlassCard 数 = {counts}(模型/角色/语音/外观/云端/权限), 期望 [1,0,1,1,1,1]。"
        f"某页卡数 == 该页表单行数, 就是 B5 的'每行一个卡片边框'回来了")

    # ── 结构: 契约件零内联表(与 G1 的静态判据同口径, 这里落到真控件上) ──
    owned = [f"{type(w).__name__}#{w.objectName()}"
             for w in [panel] + panel.findChildren(QWidget)
             if w.objectName() in OBJECT_NAMES and w.styleSheet()]
    assert not owned, (
        f"设置页里这些契约件自带了内联表 ⇒ 以更近的级联压过契约: {owned}")

    # ── 行为: 行内标签收到的 padding == 契约声明的那个数 ──
    card = stack.widget(0).findChild(QWidget, "GlassCard")
    assert card is not None, "模型页没有分组卡 —— 判据的前提不成立了"
    labels = [c for c in card.findChildren(QLabel)
              if c.objectName() == "GlassSectionTitle"]
    assert labels, "分组卡里没有 #GlassSectionTitle 标签 —— 判据的前提不成立了"
    lab = labels[0]

    m = re.search(r"#GlassSectionTitle\s*\{[^}]*?padding:\s*([^;}]+)",
                  glass_qss(resolved_tokens()))
    assert m, "契约里 #GlassSectionTitle 没有 `padding:` —— 判据的前提变了"
    # 竖直分量 = 第一个值; 契约写的是 `2px 0`(第二项无单位), 所以按分量取而不是
    # 硬套 `(\d+)px\s+(\d+)px` —— 后者匹配不上, 会把前提误判成"变了"
    pad_v = int(m.group(1).split()[0].rstrip("px"))

    # 基线: 同字体、无契约祖先的同文本 QLabel ⇒ 两者 sizeHint 之差就是 padding
    base = QLabel(lab.text())
    base.setFont(lab.font())
    delta = lab.sizeHint().height() - base.sizeHint().height()
    assert delta == 2 * pad_v, (
        f"行内标签的上下 padding 合计 {delta}px, 契约写的是 {2 * pad_v}px "
        f"(padding: {pad_v}px ...) —— 整行子树又被内联的裸声明夺走了"
        f"(旧写法 `padding: 8px` 会让它是 16px)")


# ══════════════════════════════════════════════════════════
#  契约**生产者的可达性**(P3C-9): 把注释里的结论变成可跟踪的数字
# ══════════════════════════════════════════════════════════
# 生产者 = 真的去认领这个 objectName 的地方(`setObjectName("<契约名>")`, 只认字面量
# 实参)。契约表(glass_qss)是**规格**, 生产者才是**消费方** —— 一条契约可以有名、
# 有规则、有断言却**没有一个控件吃它**(P3A-4 的历史缺陷: 三个抽屉 builder 各写各的
# 内联, 而 #GlassDrawerSurface 那条规则送不到任何控件)。
#
# 口径(定版 —— 两条轴的判据不同, 见用例 docstring 的立论):
#   · **零活生产者 → 红**, 除非该名字在下面的登记表里(逐条带理由 + 计数断言,
#     口径同 test_chat_glass 的 _PANEL_GHOSTS: 新增缺口必须**显式登记**, 而
#     生产者被删/被加回来同样会红)。
#   · **单生产者 → 只报读数**(钉住数字, 不报红): 加消费者是正常演进, 报红会惩罚
#     改善; 但这个读数是 M1「`apply_glass(self)` 的 10KB 契约只有一条可达」的量化,
#     变了必须有人看一眼再更新。
#   · **预览沙箱(`scripts/`)** 不算生产者: 它不是交付形态(认领了也
#     没有用户可见的界面吃到) —— 若把它算进来, `GlassPrimaryBtn` 会显得
#     "有人消费", 而那正是本条要戳破的假象。(原先这里还有一半是"**死文件**也
_DEAD_SOURCE_FILES = ()   # ← P5-T2: 那两件文件已**删掉**, 那半条随之退场

_UNPRODUCED_CONTRACTS = {
    "GlassTab": "唯一生产点原先在死文件 settings_view.py 的选项卡初始化里, **该文件 "
                "P5-T2 已删** ⇒ src/ 整个零生产点; 现役三个面板都没有 QTabWidget(P4/P5)",
}

# 读数(2026-09-17 复核): **26** 条识别契约里 **14 条只有一个生产点**; 连 3 条容器契约
# 一起算是 17/29。数字变了先看方向 —— 变多=契约面变窄(有人删了消费者)**或新增契约自带
# 唯一生产点**, 变少=变宽 —— 再更新这里与用例 docstring。(2026-09-12 首测 13/25;
# 2026-09-17 #8 前半立 `GlassSettingHint` 为契约、它自带唯一生产点 ⇒ 两个数各 +1)
_SINGLE_PRODUCER_READING = 11  # 角色见闻的试聊按钮(package persona_journal)成了 GlassPrimaryBtn 的第二个消费者


def _app_source_files():
    """全 App 源码 (相对路径, 文本) —— 含 main.py 与 src/**/*.py

    ⚠️ 读文件必须 `utf-8-sig`: **main.py 带 BOM**, 裸 utf-8 下 ast.parse 直接
    SyntaxError(本门禁第一版就栽在这上面)。
    """
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    paths = sorted(glob.glob(os.path.join(root, "src", "**", "*.py"), recursive=True))
    paths.append(os.path.join(root, "main.py"))
    out = []
    for p in paths:
        rel = os.path.relpath(p, root).replace(os.sep, "/")
        out.append((rel, open(p, encoding="utf-8-sig", errors="ignore").read()))
    return out


def _object_name_producers(sources):
    """`setObjectName("<契约名>")` 的生产点 → {契约名: ["文件:行", ...]}

    只认**字面量**实参: 变量/拼接出来的名字静态看不见(启发式而非证明, 与
    test_chat_glass 的 pt 门禁同款边界)。真要用变量, 请顺手登记进
    _UNPRODUCED_CONTRACTS 并写理由 —— 那种写法会被算成"零生产者"。
    """
    import ast
    from src.gui.glass_decor import CONTAINER_NAMES, OBJECT_NAMES
    names = set(OBJECT_NAMES) | set(CONTAINER_NAMES)
    out = {}
    for rel, src in sources:
        for node in ast.walk(ast.parse(src)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "setObjectName" and len(node.args) == 1
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                    and node.args[0].value in names):
                out.setdefault(node.args[0].value, []).append(f"{rel}:{node.lineno}")
    return out


@lru_cache(maxsize=512)
def _imported_names(src):
    """按源码内容复用导入名，避免每查一个模块都重建整仓 AST。"""
    names = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[-1])
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(alias.name.split(".")[-1] for alias in node.names)
    return frozenset(names)


def _importers_of(sources, module: str):
    """哪些文件 **import** 了这个模块(按模块基名匹配) —— 注释里提一句不算

    (inventory.py 的"零引用"启发式是纯字符串匹配, 所以它判不出 persona_view 这类
    "只在注释里被点名"的死文件; 这里按 Import/ImportFrom 节点判, 才算数。)
    """
    self_files = {rel for rel, _ in sources
                  if os.path.basename(rel) == module + ".py"}
    return sorted({rel for rel, src in sources
                   if module in _imported_names(src) and rel not in self_files})


def test_every_contract_has_a_reachable_producer():
    """每条契约必须有一个**活得着**的生产者, 否则它只是纸面规则

    立论: 契约表是规格、生产者是消费方, 两者脱钩时**没有任何读数会发现** ——
    P3A-4 就是这么过去的(三条内容面各写各的内联样式表, `#GlassDrawerSurface`
    那条规则一个控件都没吃到, 而契约表、字符串断言、渲染冒烟全绿)。本用例把
    "谁在吃这张表"变成数字:

      · **零活生产者 → 红**(除非在 _UNPRODUCED_CONTRACTS 里登记过 + 带理由)。
        当前只有 `GlassTab` 仍缺少生产点。
        所以必须逐条登记、计数钉住: 新增缺口会红, 缺口被填上(生产者加回来)也会红,
        逼着人来删登记(口径同 test_chat_glass 的 _PANEL_GHOSTS)。
      · **单生产者 → 只报读数**: 11/26(见 _SINGLE_PRODUCER_READING)。它是 M1
        「`apply_glass(self)` 的 10KB 契约在当前这一支只有一条可达」的量化读数;
        数值变了要有人确认方向后更新, 但**不**把"有人加了消费者"判成红。
        (2026-09-17 #8 前半: 立 `GlassSettingHint` 为契约、它自带唯一生产点 ⇒ 13/25 → 14/26;
        方向已确认 = 契约面**变宽**, 不是消费者被删)
        (2026-10-27 权限页: `GlassInput` 多了一个 QCheckBox 消费者 ⇒ 14 → 13;
        方向同样是契约面变宽, 不是删消费者)
        (A2a 草稿重试: `GlassSecondaryBtn` 增加一个消费者 ⇒ 13 → 12)
        (2026-12-10 角色见闻面板: `src/gui/persona_journal.py` 的试聊按钮成为
        `GlassPrimaryBtn` 的第二个消费者 ⇒ 12 → 11; 方向=契约面变宽)
      · **死文件与预览沙箱不算生产者**, 且"死"由本用例自己核(见下) —— 登记表里
        写"零导入"却其实有人导入, 比不登记更糟。
    """
    from src.gui.glass_decor import OBJECT_NAMES

    sources = _app_source_files()

    # 0) 登记表的前提: _DEAD_SOURCE_FILES 必须真的零导入
    for rel in _DEAD_SOURCE_FILES:
        module = os.path.basename(rel)[:-3]
        importers = _importers_of(sources, module)
        assert not importers, (
            f"{rel} 在 _DEAD_SOURCE_FILES 里(当作零导入的死文件), 但被这些文件 "
            f"import 了: {importers} —— 要么它不是死的, 要么把它从登记表里删掉")

    producers = _object_name_producers(sources)
    live = {n: [s for s in producers.get(n, [])
                if s.split(":")[0] not in _DEAD_SOURCE_FILES]
            for n in set(OBJECT_NAMES)}

    zero = {n for n, sites in live.items() if not sites}
    assert zero == set(_UNPRODUCED_CONTRACTS), (
        f"零生产者的契约集变了: 实测 {sorted(zero)}, 登记表 "
        f"{sorted(_UNPRODUCED_CONTRACTS)} —— 新出现的缺口请**登记并写理由**"
        f"(它有规则、没控件吃); 已被填上的(有生产者了)请从登记表删掉")

    single = sorted(n for n, sites in live.items() if len(sites) == 1)
    assert len(single) == _SINGLE_PRODUCER_READING, (
        f"单生产者读数变了: 实测 {len(single)} 条(single={single}), "
        f"钉住的是 {_SINGLE_PRODUCER_READING} —— 变多看是契约面变窄还是有人删了"
        f"消费者, 变少看是不是有人加了消费者; 确认方向后更新本文件的读数与 docstring")


# ══════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════
#  P5 死代码退场: src/ 下不得有**零导入**的模块
# ══════════════════════════════════════════════════════════════════════════
# spec §7 的 P5 验收原文是「无死代码引用, 模块清单同步」—— 本用例把它变成可跑的。
#
# 立论: 死文件**不会自己报错**, 它只会慢慢长出误导。今天两个已证案例都长在这个文件里:
#   · `settings_view.py` 把 `#GlassPrimaryBtn` 当**字符串**列在按钮表里 —— 上面那条契约
#     门禁起初把它算成"有消费者", 差点让 _UNPRODUCED_CONTRACTS 漏登记这条缺口;
#   · `persona_view.py` 的那条 import 是**活的**, 所以它一被删, 连带的
#     `styles.get_scrollable_style` 也跟着变成零引用(见 scripts/preview_main.py docstring)。
# 上一版把死文件**登记在册**(_DEAD_SOURCE_FILES), 但那只保证"登记为死的那几个确实零导入",
# **发现不了新出现的** —— 死文件是会长出来的。本用例反过来: 默认谁都不许是死的。
#
# ⚠️ **被检对象只算 `src/` + `main.py`, 但导入者还要算 `scripts/`**。这条不对称是第一版
#    **实测**出来的: 第一版拿 _app_source_files() 当导入者, 于是把由 `scripts/` 脚本
#    以子进程拉起的服务模块判成死的。契约门禁把 scripts/ 除外是对的(预览沙箱认领了
#    也没有用户可见的界面吃到), 但**模块存活**不是这么回事: 一支被 app 启动的脚本是
#    **进程外的入口**, 不是沙箱。
_ENTRY_MODULES = {
    # 相对路径 → 理由。**新增必须逐条登记并写理由**(口径同 _UNPRODUCED_CONTRACTS)。
    # ⚠️ **登记 ≠ 无罪**: 进了这张表只说明"本轮够不着", 不说明它该活着 —— 它仍然零导入。
    #    放进来是为了让门禁回到绿, 并把"还欠一笔"写在明面上, 而不是把它洗白。
    #
    # 2026-10-22 B2.3: 最后一条 `avatar_gate.py` 已还清 —— `qq_profile_sync.py`
    # 顶层 `from .avatar_gate import AvatarGate` 真吃下了它(尺寸闸门)。表已清空,
    # 这条门禁从"允许欠账"回到"一条都不许有"。以后再出现零导入文件 = 当场红。
    #
    # 2026-10-27: `tools/builtin_self.py` —— 工具层批次留下的**故意空壳**:
    # 「换头像/改签名/收表情包」三件套已由 `builtin_qq.py` 实现, 两份并存会让
    # 注册表出现两组同义工具(模型随机挑一个)。文件里的 docstring 就是警告
    # 「做形象工具去改 builtin_qq」。留壳不删是原作者决定, 欠账记在这。
    "src/tools/builtin_self.py": "故意空壳占位: 防重造 builtin_qq 已有的形象工具",
    # 2026-11-02 v3「台面」: 氛围画布本体退役 —— `graph_cabin` 不再铺一层全幅
    # QPainter 背景, 改为 `_NullCanvas` 替身(0×0、隐藏, 只为 `memory_page_host`
    # 按名 hide/show 时 attribute 不炸)。文件本机 ACL 下删不掉(子进程对项目目录只读),
    # 于是登记为欠账:**下一轮能删时直接删掉, 并把这条一起带上**。
    "src/gui/ambient_canvas.py": "v3 停用氛围底后的孤儿模块(当前零导入); 待删",
    # 2026-11-02 v3「台面」: 星图独立窗退役 —— rail 的「星图」键并入「记忆」
    # (同一份 knowledge_graph、同一个 GraphCanvas, 两个入口通向同一张图)。
    # `graph_cabin` 不再 import 它, 改为直接预加载 QtWebEngineWidgets(WebEngine
    # 必须在 QApplication 之前初始化)。文件零导入, 同样待删。
    "src/gui/starmap_window.py": "v3 星图并入记忆页, 独立窗退役; 待删",
    # 2026-11-12 微信 GUI 半边摘除: `MainWindow` 不再建 `WeChatController`
    # (`_auto_start_wechat` 那处单拍也一并没了), 于是文件零导入。桥接本体
    # (`wechat_bot.py`) 已下线, 但这一半还牵着 8 条主题门禁与标题栏状态灯的
    # 像素基线 —— 整文件删除要连门禁与基线一起动, 留给专批; 本批只登记欠账。
}
_ENTRY_MODULE_COUNT = 3  # 2026-12-11：wechat_controller.py 下线（第 0 批清场），登记表 4→3


def _script_source_files():
    """`scripts/**/*.py` —— **只当导入者**, 不当被检对象(理由见上面那条不对称)"""
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [(os.path.relpath(p, root).replace(os.sep, "/"),
             open(p, encoding="utf-8-sig", errors="ignore").read())
            for p in sorted(glob.glob(os.path.join(root, "scripts", "**", "*.py"),
                                      recursive=True))]


def _unimported_modules(subjects, importers):
    """零导入的模块 → {相对路径, ...}

    `subjects` = 必须有人 import 的模块(=`_app_source_files()`);
    `importers` = 谁的 import 算数(= subjects ∪ `_script_source_files()`)。

    `main.py` 是**入口**(天然没有 import 语句指向它)、`__init__.py` 是包体, 两者都
    不参与本判据; 其余每个模块必须至少被 import 一次。

    边界(启发式, 非证明 —— 与 _object_name_producers 同款声明):
      · 复用 `_importers_of`, 它按**模块基名**匹配, 且把所有同名文件一并当"自己"排除。
        若仓库里存在两份同名模块(PEP 允许, 本仓没有), 其中一份被 import 时另一份会被
        算成"有人用" —— **宁可漏判, 不可误报**: 假红会逼人往白名单里塞条目, 那条单子
        一被塞就废了(和 _UNPRODUCED_CONTRACTS 一个道理)。
      · `sys.path.insert(...)` + **裸名** import(如 `from foo import ...`)静态匹配不到
        —— 只有 `from src.services.foo import ...` 这种带包名的才算。方向同上: **宁可漏判**。
      · 动态加载(`importlib.import_module("x")` / `__import__`)同理看不见。
    """
    out = set()
    for rel, _ in subjects:
        base = os.path.basename(rel)
        if not rel.endswith(".py") or rel == "main.py" or base == "__init__.py":
            continue
        if not _importers_of(importers, base[:-3]):
            out.add(rel)
    return out


def test_no_source_module_is_unimported():
    """src/ 下不得有零导入的模块 —— P5 验收「无死代码引用」的可跑化

    与上面那条契约门禁的分工: 那条问"**契约**有没有人吃", 这条问"**文件**有没有人用"。
    两条是一对: 死文件喂给契约门禁的正是**假生产者**(它的 setObjectName 看着像消费),
    这条把输入端清干净, 那条才能对整个契约集下"零生产者即红"的判断 —— 否则
    _DEAD_SOURCE_FILES 那张补丁式登记表就得一直维护下去。
    """
    subjects = _app_source_files()
    unimported = _unimported_modules(subjects, subjects + _script_source_files())
    reg = set(_ENTRY_MODULES)

    assert len(_ENTRY_MODULES) == _ENTRY_MODULE_COUNT, (
        f"零导入例外表条数变了: 实测 {len(_ENTRY_MODULES)}, 钉住 {_ENTRY_MODULE_COUNT}"
        f" —— 登记表可增可减, 但每增一条都该有人看一眼: 加例外 = 给死代码续命")

    assert unimported == reg, (
        f"零导入的模块集变了。\n"
        f"  实测: {sorted(unimported)}\n"
        f"  登记: {sorted(reg)}\n"
        f"  新出现的(该删; 真要留就登记进 _ENTRY_MODULES + 写理由 + 改 "
        f"_ENTRY_MODULE_COUNT): {sorted(unimported - reg)}\n"
        f"  已被填上的(有人 import 了, 从登记表里删掉): {sorted(reg - unimported)}")


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_drawer_paints_its_own_opaque_background(panel, mode):
    """抽屉根节点必须真的画出不透明底 —— P2-3c 的核心回归哨

    自定义 QWidget 子类不设 WA_StyledBackground 时, 样式表里的 background
    根本不会绘制: 字符串测试全绿, 但渲染出来抽屉全透、下层聊天气泡透上来与
    设置文字重叠。导航列(x<80)无卡片遮挡, 是抽屉底的干净取样点。
    """
    from src.gui import styles
    styles.set_theme_mode(mode)
    panel.apply_theme()
    t = styles.resolved_tokens()

    for pt in ((5, 300), (40, 640)):
        got = _pixel(panel, *pt)
        assert _same_color(got, t["overlay_bg"]), \
            f"{mode} 抽屉底未绘制: {pt} 取到 {got}, 期望 {t['overlay_bg']}"


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_card_is_distinguishable_from_container(panel, mode):
    """卡片必须与它所在的容器层可区分(浅色曾同为 #ffffff, 差值 = 0)"""
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QWidget
    from src.gui import styles
    styles.set_theme_mode(mode)
    panel.apply_theme()
    panel.switch_to_page(2)

    # 先渲染一帧让布局生效: 未布局时 mapTo 给的是陈旧坐标, 采样点会落偏。
    # 实测落偏后深色那条会因恰好取到抽屉底而"假通过", 浅色才暴露出来。
    panel.grab()

    # 必须限定在当前页内找 —— panel.findChild 会搜到隐藏页里的卡片,
    # 那块的坐标被 mapTo 映射过来时会落在容器上, 断言变成假通过/假失败
    page = panel._stack.currentWidget()
    card = page.findChild(QWidget, "GlassCard") or panel.findChild(QWidget, "GlassCard")
    assert card is not None, "面板内没有 GlassCard"
    # 取卡片左下角内侧: 避开卡片内的子控件(标签/开关都在上半部)
    pt = card.mapTo(panel, QPoint(6, card.height() - 6))
    card_px = _pixel(panel, pt.x(), pt.y())
    container_px = _pixel(panel, 400, 650)
    assert card_px != container_px, \
        f"{mode} 卡片与容器同色({card_px}) —— 卡片将只剩边框可辨"


@pytest.mark.smoke
def test_theme_switch_reaches_the_panel(panel):
    """Ctrl+T 走 set_theme() 时, 玻璃面板必须跟着换色(P2-3c 必修项)

    旧 set_theme 只改 styles._current, 令牌层不动 → 面板恒为深色。
    """
    from src.gui import design_tokens as dt
    from src.gui import styles
    styles.set_theme("night")
    panel.apply_theme()
    dark_px = _pixel(panel, 5, 300)
    dark_qss = panel.styleSheet()

    styles.set_theme("day")
    panel.apply_theme()
    light_px = _pixel(panel, 5, 300)
    light_qss = panel.styleSheet()

    try:
        assert dark_px != light_px, f"切浅色后抽屉底没变: 都是 {dark_px}"
        assert _same_color(light_px, dt.LIGHT_BASE.overlay_bg)
        assert dark_qss != light_qss, "切主题后样式表没重新生成"
    finally:
        styles.set_theme("night")


@pytest.mark.fast
def test_persona_switch_reaches_the_panel(panel):
    """切角色时专属色必须进入面板样式(P2-3c 接线项)"""
    from src.gui import design_tokens as dt
    from src.gui import styles

    styles.set_persona_accent("silver_wolf")
    panel.apply_theme()
    silver_qss = panel.styleSheet()

    styles.set_persona_accent("flare")
    panel.apply_theme()
    flare_qss = panel.styleSheet()
    try:
        assert silver_qss != flare_qss, "切角色后样式表没变"
        assert dt.ACCENTS["flare"].primary in flare_qss
        assert dt.ACCENTS["silver_wolf"].primary not in flare_qss
    finally:
        styles.set_persona_accent("silver_wolf")


def test_container_widgets_are_styled_background_aware(panel):
    """容器契约的控件必须设 WA_StyledBackground —— 不变量, 与"今天画得出来"无关

    抽屉根节点(SettingsPanel, 自定义 QWidget 子类)不设就**完全不画**背景;
    panelHeader 今天恰好是裸 QWidget 实例, Qt 自己会处理, 不设也正常 ——
    所以像素断言抓不住它。但 P3 若把容器换成自定义子类就会重踩全透的坑,
    故这里直接钉住属性本身, 而不是依赖"当前恰好能画出来"。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QWidget
    from src.gui.glass_decor import CONTAINER_NAMES

    assert panel.testAttribute(Qt.WidgetAttribute.WA_StyledBackground), "抽屉根节点未设 WA_StyledBackground"
    for name in CONTAINER_NAMES:
        for w in panel.findChildren(QWidget, name):
            assert w.testAttribute(Qt.WidgetAttribute.WA_StyledBackground), \
                f"容器契约控件 {name} 未设 WA_StyledBackground"


@pytest.mark.parametrize("mode", ["dark", "light"])
@pytest.mark.smoke
def test_header_is_themed(panel, mode):
    """抽屉标题条必须画出**自己的**底色, 且下缘留一条 1px 分隔线

    v3「台面」把标题条与角色头部统一成 bg_container —— 它不再像 v2 那样"比内容区
    亮一层", 于是旧判据 `hdr != below` 会把**正确实现**判红。现在守两件事:
      ① 标题条底色 == 令牌 bg_container(不是调色板兜底色, 也不是旧 bg_hover);
      ② 下缘有一条取 border_soft 的 1px 线 —— 同色之后"这里是标题条"全靠这条线,
         它没了标题条与内容区就糊成一片(v3 的分层只靠线, 不靠明度)。
    y=20 是标题行内的空白处(避开文字与关闭键)。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui import styles
    styles.set_theme_mode(mode)
    panel.apply_theme()
    panel.grab()  # 触发布局
    t = styles.resolved_tokens()

    hdr_px = _pixel(panel, 300, 20)
    assert _same_color(hdr_px, t["bg_container"]), \
        f"{mode} 标题条底 {hdr_px} != 令牌 bg_container {t['bg_container']}"

    hdr = panel.findChild(QWidget, "panelHeader")
    assert hdr is not None, "面板里没有 #panelHeader"
    top, h = hdr.mapTo(panel, hdr.rect().topLeft()).y(), hdr.height()
    # 1px 线的落点由样式引擎算: 取最后一行与它外面一行, 任一命中即可 ——
    # 钉死"必须是第 37 行"会把边框盒模型的一次变化读成缺陷。
    edge_hits = [_pixel(panel, 300, top + h - 1), _pixel(panel, 300, top + h)]
    assert any(_same_color(p, t["border_soft"]) for p in edge_hits), \
        f"{mode} 标题条下缘没有 1px 分隔线({edge_hits} 都不等于 " \
        f"border_soft {t['border_soft']}) —— 同色档里它是唯一的层级信号"


def test_drawer_border_separates_panel_from_content(panel):
    """抽屉左边框必须存在 —— 它是面板与主窗口内容的分界"""
    from src.gui import styles
    for mode in ("dark", "light"):
        styles.set_theme_mode(mode)
        panel.apply_theme()
        # x=0 落在 border-left 上(1px), 取到边框色而非抽屉底
        edge = _pixel(panel, 0, 300)
        inner = _pixel(panel, 6, 300)
        assert edge != inner, f"{mode} 抽屉左边框未绘制(edge==inner=={edge})"
    styles.set_theme_mode("dark")


# ══════════════════════════════════════════════════════════════
#  图标栏(Rail)骨架 —— P3A-3 在真实主窗口上的验收
# ══════════════════════════════════════════════════════════════

def _sandbox_memory_dir(monkeypatch, tmp_path):
    """把 MemoryService 的记忆目录指到临时目录

    memory_service._memory_dir() 经 project_root() 拼 <项目根>/data/memories,
    MemoryService() 一构造就 mkdir 真实数据目录(沙箱逃逸), 之后还可能往里写
    <角色>.json。口径与 fixture 里 ConfigManager/StorageService 指向 tmp_path 一致:
    记忆数据只允许落在 tmp 内。
    """
    from src.services import memory_service
    d = tmp_path / "memories"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(memory_service, "_memory_dir", lambda: d)
    return d


# main_window fixture 在构造期记录的 resolved_tokens()["primary"] 序列(只由该 fixture 写)
_CONSTRUCT_TOKEN_PRIMARIES = []

@pytest.fixture
def main_window(qapp, tmp_path, monkeypatch):
    """真实主窗口(离屏) —— 只在验收骨架时用, 不做交互

    能安全构造的原因: __init__ 同步执行的部分不碰网络与外部进程, 健康检查/微信
    桥接/实时信息/库体检都是 QTimer.singleShot 延迟触发。但那些延迟回调一旦真的
    跑起来就是真副作用(起微信桥接线程、打网络、拉天气、写 tmp 之外的 db_state.json),
    而测试会话的时长必然跨过它们的触发点 —— 所以逐个换成空实现。

    注意 findChildren(QTimer) 只停得掉挂在窗口下的子定时器, **管不到
    QTimer.singleShot 的静态定时器** —— 延迟回调只能靠上面这组 monkeypatch 挡。

    不能调 close(): closeEvent 会弹模态 QMessageBox, 离屏下会把测试会话挂死。
    收尾改为 hide + 停子定时器 + 停屏服务线程 + deleteLater。
    """
    import json
    from PyQt6.QtCore import QEvent, QTimer
    from src.core import chat_manager as _chat_manager
    from src.gui import main_window as _mw
    from src.models.config import ConfigManager as _ConfigManager
    from src.services.storage_service import StorageService as _StorageService

    # 配置与聊天库都指向临时目录 —— 冒烟测试不得写用户的 settings.json / chats.db。
    # 另外必须显式关掉游戏模式: 它默认 True, 一开就起 ScreenService 的常驻线程,
    # 而那条线程会对**真实桌面**截图 + 跑 OCR, 且 stop_monitoring() 打断不了
    # 正在进行的那一轮(实测: 线程会活过测试会话, 在解释器收尾时往已关闭的流里写日志)。
    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    monkeypatch.setattr(_mw, "ConfigManager",
                        lambda *a, **k: _ConfigManager(str(tmp_path / "settings.json")))
    monkeypatch.setattr(_chat_manager, "StorageService",
                        lambda *a, **k: _StorageService(str(tmp_path / "chats.db")))
    # 记忆目录同理: 开记忆抽屉会构造 MemoryService(P3A-5), 它会 mkdir 真实 data/memories
    _sandbox_memory_dir(monkeypatch, tmp_path)
    # _db_health_check 必须挡: 它经 project_root() 拼 <项目根>/data/cache/db_state.json
    # —— 不在 tmp 沙箱内; 且该文件超过 7 天时会起真实线程去重写它(日期相关的沙箱逃逸,
    # 实测它确实在会话里跑过: 日志"数据库健康: 0.0MB, 9表")。
    for name in ("_auto_start_qq_bridge", "_check_api_health",
                 "_update_realtime_info", "_db_health_check", "_start_life_clock",
                 "_configure_gpt_runtime"):
        monkeypatch.setattr(_mw.MainWindow, name, lambda self: None)

    # 记录构造期 resolved_tokens() 实际返回的角色色 —— 头像环的断言只能钉
    # "那一刻真的返回了什么"(构造期旧 set_theme 会把模式反复翻动 d/l/d/l, 见
    # test_rail 里那条断言)。_create_sidebar 是 main_window 里第一个调用点。
    _CONSTRUCT_TOKEN_PRIMARIES.clear()
    _real_resolved = _mw.resolved_tokens

    def _spy_resolved():
        tokens = _real_resolved()
        _CONSTRUCT_TOKEN_PRIMARIES.append(tokens["primary"])
        return tokens

    monkeypatch.setattr(_mw, "resolved_tokens", _spy_resolved)

    win = _mw.MainWindow()
    # 子定时器全停: 本测试只查构造出来的静态骨架, 不需要它们跑
    for timer in win.findChildren(QTimer):
        timer.stop()
    # 哨: 屏幕监控线程不得存在于测试里(它会对真实桌面做 OCR)
    assert not getattr(win.chat_manager.screen_service, "is_running", False), \
        "测试里起了屏幕监控线程 —— 它会截图并 OCR 真实桌面"
    yield win
    try:
        win.hide()
        winner = getattr(win, "pet_overlay", None)
        if winner is not None:
            winner.hide()
            # 桌宠是无父顶层窗口: win.findChildren(QTimer) 管不到它的定时器,
            # 那个 8s 情感计时器会活过整个测试会话继续跳
            for timer in winner.findChildren(QTimer):
                timer.stop()
        for timer in win.findChildren(QTimer):
            timer.stop()
        screen_service = getattr(win.chat_manager, "screen_service", None)
        if screen_service is not None:
            screen_service.stop_monitoring()
        # AvatarLabel 的类级共享定时器与实例表都不挂在窗口上, 必须显式停掉。
        # 承重的是 **停表**(P3B 审查四组对照实测): 只 clear 表不停表 → 仍 segfault;
        # 停表则稳。原因是遗留定时器会持续活动、扰乱**后续测试文件**的控件实现时序
        # —— 把 _tick_all 改成完全不碰 Qt 也照样崩, 所以与陈旧对象无关。
        from src.gui.chat_widgets import AvatarLabel
        AvatarLabel._instances.clear()
        if AvatarLabel._shared_timer is not None:
            AvatarLabel._shared_timer.stop()
            AvatarLabel._shared_timer = None
        win.deleteLater()
        # 必须真的派发 DeferredDelete —— 没有事件循环时 processEvents() 不处理它,
        # 每个冒烟测试都会漏掉一整棵 MainWindow(实测 sip.isdeleted(win) 仍为 False)
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except Exception:
        pass


# 三份主窗口沙箱的延迟回调 patch 写法(当前三处逐字同形): 一个只迭代**回调名元组**的
# for 循环, 循环体是 monkeypatch.setattr(_mw.MainWindow, name, lambda self: None)。
# (本注释刻意不逐字写出那个循环头 —— 免得日后被下面的正则当成一处沙箱。)
_SANDBOX_PATCH_RE = (
    r"for name in \(([^)]*)\):\s*\n\s*monkeypatch\.setattr\(_mw\.MainWindow, name,")


def _delayed_callbacks():
    """MainWindow 里 QTimer.singleShot(ms, self.<方法>) 的方法名集合(AST)

    只收 `self.<名字>`(名字是 MainWindow 自己的方法)—— `self.chat_view._scroll_bottom`
    那种是把活派给子控件, 不是"延迟副作用", 不在沙箱的账上。
    """
    import ast
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "src", "gui", "main_window.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "singleShot" and len(node.args) >= 2):
            continue
        target = node.args[1]
        if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                and target.value.id == "self"):
            names.add(target.attr)
    return names


def _files_constructing_main_window(tests_dir):
    """tests/ 下**构造 MainWindow()** 的文件集合(AST)

    "沙箱"的定义就是这个: 谁在测试里把主窗口真建出来, 谁就得把那 4 个延迟回调
    patch 掉(否则真实副作用会在**那个文件**里跑起来)。按构造发现, 而不是按"谁的
    patch 循环长成某个形状"发现 —— 后者只能认出**写法相同**的沙箱: 将来有人用
    patch.multiple / 逐个 setattr / 元组列表循环写第 4 份, 它就扫不到了。
    已知盲区(自曝, 与漏斗门禁同源): 认的是**名字** —— `MainWindow()` /
    `_mw.MainWindow()` 都算, 但 `from ... import MainWindow as MW` 这类**别名**构造
    认不出来(本仓三份都是 `_mw.MainWindow()`, 没踩到)。
    """
    import ast
    found = set()
    for fn in sorted(os.listdir(tests_dir)):
        if not fn.endswith(".py"):
            continue
        tree = ast.parse(open(os.path.join(tests_dir, fn), encoding="utf-8").read())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if (getattr(node.func, "id", None) == "MainWindow"
                    or getattr(node.func, "attr", None) == "MainWindow"):
                found.add(f"tests/{fn}")
                break
    return found


def test_sandbox_patches_every_delayed_callback():
    """**每个构造主窗口的测试文件**的 patch 清单, 都必须覆盖全部延迟回调

    红线(P4 登记项 7): 抽取 tests/_mw_sandbox.py **之前** MainWindow 不得新增第 5 个
    延迟回调。本条把它落成机器可查的形式 —— **新增了不算错, 但每份沙箱都要同时补**
    (按集合相等核); 要防的是"新加一处只补了自己那份": 那会让真实副作用在别人的
    测试里跑起来(起微信桥接线程、打网络、拉天气、写 tmp 之外的数据文件), 而那个
    文件全绿、毫无异常。findChildren(QTimer) 只停得掉挂在窗口下的子定时器,
    **管不到 QTimer.singleShot 的静态定时器** —— 所以这份清单是唯一的防线。

    两条轴各管一段:
      ① **发现轴 = 谁构造 MainWindow()**(AST, 见上) —— 覆盖"第 4 份写法不同"这种;
      ② **比对轴 = patch 清单 vs main_window 里 QTimer.singleShot(ms, self.<方法>)**
         的 AST 集合。清单的**提取**仍按已知写法(逐个 setattr 的 for 循环)—— 换写法
         要同步改 _SANDBOX_PATCH_RE; 但"整个文件漏掉"会被 ① 当场抓住。
    """
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tests_dir = os.path.join(root, "tests")

    constructors = _files_constructing_main_window(tests_dir)
    assert constructors, "tests/ 里没找到构造 MainWindow() 的文件 —— 发现轴失效了?"

    found = {}
    for rel in sorted(constructors):
        src = open(os.path.join(root, rel), encoding="utf-8").read()
        m = re.search(_SANDBOX_PATCH_RE, src)
        if m:
            found[rel] = {n.strip().strip('"\'')
                          for n in m.group(1).split(",") if n.strip()}
    assert set(found) == constructors, (
        f"这些文件构造了 MainWindow 但扫不到延迟回调 patch 清单: "
        f"{sorted(constructors - set(found))} —— 要么补齐沙箱, 要么把新写法加进 "
        f"_SANDBOX_PATCH_RE(别让它裸奔: 那几个 singleShot 会在该文件里真跑起来)")

    real = _delayed_callbacks()
    assert real, "没从 main_window 里找到任何 QTimer.singleShot(ms, self.<方法>)"
    for rel, patched in found.items():
        assert patched == real, (
            f"{rel} 的延迟回调 patch 清单与 main_window 的实际清单不一致 —— "
            f"漏 {sorted(real - patched)} / 多 {sorted(patched - real)}")


@pytest.mark.smoke
def test_rail_is_56px_and_claims_contract(main_window):
    """图标栏 = 56px + #GlassRail/#GlassRailItem 契约 + 头像位 + 五个导航键

    P3A-3 前后: 底栏 72px/裸 QPushButton/旧主题内联样式 → 46px/契约认领。
    v3(2026-11-01)「台面」把 46 放宽到 **56**: 40px 热区 + 两侧各 8px 呼吸 ——
    46 时代图标栏贴窗边太紧, 圆角选中块会顶到窗口圆角上。宽度是布局常量,
    这里钉"常量 + 实测宽度"两处, 单改一处必红。
    键集里没有 "chat": Rail 不再有聊天按钮(回聊天走遮罩/Esc, P3A-4 接线),
    "persona" 也不再是按钮 —— 角色入口是头像, 所以这里同时钉住键集。
    """
    from PyQt6.QtCore import QSize
    from src.gui.layout_breakpoints import RAIL_WIDTH
    from src.gui.main_window import RAIL_ICON_PX

    assert RAIL_WIDTH == 56, "v3 的 rail 宽度是 56(40px 热区 + 8px 呼吸 ×2)"
    assert main_window._sidebar.objectName() == "GlassRail"
    assert main_window._sidebar.width() == RAIL_WIDTH

    # 角色入口是头像位, 点击开角色抽屉
    assert main_window._rail_avatar.objectName() == "GlassRailItem"
    # 头像环色必须取自令牌层。钉"构造那一刻 resolved_tokens() 真返回的值", 不钉
    # 测试里现算的值 —— 构造期旧 set_theme 会把令牌模式反复翻动(实测 dark/light
    # 交替), 现算的值与构造时不是同一个, 会假红。
    # 局限: AvatarLabel 的圆环描边当下写死旧 neon_cyan(paintEvent), 这个构造参数
    # 只影响填充 —— 本断言钉的是"Rail 传进去的是令牌色"这一口径。
    assert _CONSTRUCT_TOKEN_PRIMARIES, "构造期没有记录到 resolved_tokens() 调用"
    assert main_window._rail_avatar._bg_color == _CONSTRUCT_TOKEN_PRIMARIES[0]

    # v3: rail 上的「星图」键已并入「记忆」—— 两个入口通向同一张图（同一份
    # knowledge_graph、同一个 GraphCanvas），一个弹独立窗、一个铺主区。
    assert set(main_window._nav_buttons) == {"history", "memory", "status", "qq", "settings"}
    for key, btn in main_window._nav_buttons.items():
        assert btn.objectName() == "GlassRailItem", key
        assert btn.width() == 36 and btn.height() == 36, key
        assert btn.iconSize() == QSize(RAIL_ICON_PX, RAIL_ICON_PX), key
        # 口径是"真落了墨"而非 isNull: 画空了的图标同样能通过 isNull(见 _opaque_pixels)
        assert _opaque_pixels(btn.icon(), 20) > 0, f"{key} 图标是空白的"

    # memory 图标必须真存在 —— _create_sidebar 用 getattr(icons, key)(...) 无兜底,
    # 缺了会在构造期直接 AttributeError; 画空了则要靠像素口径才抓得住
    from src.gui.icons import IconProvider
    icons = IconProvider.instance(20)
    assert _opaque_pixels(icons.memory(), 20) > 0
    assert _opaque_pixels(icons.memory(active=True), 20) > 0


def test_rail_more_paints_no_platform_menu_indicator(main_window):
    """`⋯`(Rail 溢出键)上不得压着平台默认的那个菜单三角(B6)

    `setMenu()` 会给 QPushButton 挂一个平台样式的指示三角 —— 它画在按钮**右下角**
    并越过按钮下沿(spec §5 的图标栏只有「悬停/选中」两态, 没有这个件)。

    判据 = **差分像素**: 同一棵树连抓两次, 唯一变量是"这个按钮挂没挂菜单"。
      · **不押坐标** —— 落点由平台样式算(实测 `subcontrol-position` 一改就差 24px),
        钉死坐标会把"样式换了落点"读成缺陷;
      · **不断 QSS 文本** —— 那只证明"规则写了什么"(工作纪律 2);
      · **不依赖文字** —— 取样期间把按钮文字清空(见下), 于是按钮矩形里多出来的
        任何一像素**只可能**是指示器。
    与"有没有菜单"无关的那部分两边完全一致, 所以这条也顺带钉住了"别为了遮三角
    把按钮整个改样"。

    ⚠️ Qt6 口径: Qt5 时代 offscreen 不渲字, `⋯` 本来就不落墨, 所以差分能直接比
    "有没有多画东西"。Qt6 的 offscreen 会渲字 —— `setMenu()` 改的是内容区宽度,
    居中后的 `⋯` 因此横移 1px, 差分里混进 36 个**文字位移**像素(实测 over24=36,
    全落在字形笔画上, 与三角无关)。清空文字后同一对照差分为 0, 说明三角确实没画。

    ⚠️ 差值门槛(与 `_ink` 同一把尺子): Qt6 下 `setMenu()` 会触发重新 polish, 抗锯齿
    边缘会抖 1~7 级色差 —— 用 `!=` 严格比像素, 在全量顺序里会读到 470~551 个"差异"
    (实测颜色对全是 `#eae3f8 -> #eae3ff` 这类单通道 7 级抖动), 把抖动误判成三角。
    所以这里只认**单通道差 > 24** 的像素: 真三角(不写 `width: 0` 时)是 71 个 over24
    像素、合成上 104 个, 抖动是 0 个, 两者分得开。
    """
    mw = main_window
    btn = mw._rail_more
    menu = btn.menu()
    assert menu is not None, "前置: ⋯ 今天没挂菜单 —— 本用例失去对象"
    rail = mw._sidebar
    assert rail.objectName() == "GlassRail", "前置: 抓到别的树上了"
    pos = btn.mapTo(rail, btn.rect().topLeft())
    assert (btn.width() > 0 and btn.height() > 0
            and 0 <= pos.x() < rail.width() and 0 <= pos.y() < rail.height()), \
        f"前置: ⋯ 不在抓图范围内(mapTo={pos.x()},{pos.y()}) —— 空 diff 不算绿"

    def _shot():
        _pump(mw, 20)
        return rail.grab().toImage()

    def _ink(img):
        bg = img.pixelColor(0, 0)
        return [(x, y) for y in range(img.height()) for x in range(img.width())
                if _delta(img.pixelColor(x, y), bg) > _INK_TOL]

    # 取样期间清空文字(理由见 docstring 末段: Qt6 offscreen 会渲字, 清空后才只剩
    # 指示器这一项变量)。文字本身由别的用例管, 这里不影响判据。
    _text = btn.text()
    btn.setText("")
    try:
        with_menu = _shot()
        try:
            btn.setMenu(None)
            without = _shot()
        finally:
            btn.setMenu(menu)
    finally:
        btn.setText(_text)

    assert with_menu.size() == without.size(), "两次抓图尺寸不一致"
    assert _ink(with_menu), \
        "整条 Rail 一个落墨像素都没有 —— 抓空了, 这份读数不算数"
    extra = [(x, y) for y in range(with_menu.height())
             for x in range(with_menu.width())
             if _delta(with_menu.pixelColor(x, y), without.pixelColor(x, y)) > _INK_TOL]
    assert not extra, (
        f"⋯ 上多画了 {len(extra)} 个像素(平台菜单三角), 落在 "
        f"x{min(p[0] for p in extra)}..{max(p[0] for p in extra)} "
        f"y{min(p[1] for p in extra)}..{max(p[1] for p in extra)}; "
        f"首几个 {extra[:6]}")


def test_rail_icons_keep_one_size_after_nav_reset(main_window):
    """切导航键换图标后, 仍必须是 Rail 那套 20px 原生位图

    _reset_nav_except 曾用 IconProvider.instance(24): 首次点任意导航键, 三个图标
    全被换成"24px 画好再缩到 20"的另一套位图(实测 6 key×2 态×2 模式全部不同,
    如 history 默认态不透明像素 154→188), 描边立刻变粗变糊; 附带 20↔24 反复
    重建 provider, 缓存整体丢弃。
    availableSizes() 查的是 QIcon 里实际装了哪个尺寸的位图, 显示层缩放骗不过它。
    """
    from PyQt6.QtCore import QSize
    from src.gui.main_window import RAIL_ICON_PX

    main_window._reset_nav_except("history")
    for key, btn in main_window._nav_buttons.items():
        assert btn.icon().availableSizes() == [QSize(RAIL_ICON_PX, RAIL_ICON_PX)], key
        assert btn.iconSize() == QSize(RAIL_ICON_PX, RAIL_ICON_PX), key


def test_rail_more_menu_entries_are_live(main_window):
    """⋯ 菜单两项必须真的接上 —— 死入口不报错, 只是静默什么都不做

    QMenu.addAction(text, callable) 对 bound method 传 **0 个实参**, 所以
    `addAction("数据仪表盘", self._on_nav_data)` 直接 TypeError: 实测装 app 自带
    logger hook 时"面板永不打开", 默认 hook 下会 abort 整个进程(EXIT=127)。
    且删掉 Rail 的数据按钮后, 这里是数据仪表盘唯一入口。

    只 trigger「数据仪表盘」——「新建会话」走 _confirm_new_session() → 模态
    QMessageBox.exec_(), 一 trigger 就把测试会话挂死, 故只验文本与可调用性。
    """
    actions = main_window._rail_more.menu().actions()
    # 2026-10-24 新增「健康自检」: 静默失效(备份挂五个月/日志整链不落盘)不会
    # 喊, 得有一个"主动去问一遍"的入口。三项都保持零参 bound method —— 这是
    # 这条门禁真正在守的东西, 不是菜单项的数量。
    # 2026-10-30 新增「情绪状态」: 内稳态与行为档案接上之后,"她现在什么状态、
    # 这一轮会怎么回"必须有个地方能看, 否则参数算错了也没人发现。
    assert [a.text() for a in actions] == ["数据仪表盘", "情绪状态", "新建会话", "健康自检"]
    # 注意: 不要断言 callable(action) —— QAction 实测不可调用(PyQt5/Qt6 都一样, callable 为
    # False), 触发只能走 trigger()。这里改为断言两项都可用。
    assert all(a.isEnabled() for a in actions)

    assert not hasattr(main_window, "_data_drawer")   # 触发成功才会建抽屉
    actions[0].trigger()
    assert hasattr(main_window, "_data_drawer"), "⋯「数据仪表盘」是死入口(点了没反应)"

    # 「新建会话」不能真 trigger: 它走 _confirm_new_session() → 模态
    # QMessageBox.exec_(), 一 trigger 就把测试会话挂死。改为钉住它能被 addAction
    # 直接接上 —— 处理器必须除 self 外零参, 否则会重蹈 _on_nav_data 那个 TypeError
    # (QMenu.addAction(text, callable) 对 bound method 只传 0 个实参)。
    import inspect
    params = list(inspect.signature(
        type(main_window)._new_session_from_sidebar).parameters.values())
    required = [p for p in params if p.default is p.empty]
    assert required == [params[0]], \
        f"「新建会话」处理器需要额外实参 {[p.name for p in required[1:]]} —— addAction 只传 0 个, 会 TypeError"

    # 同理钉住「健康自检」: 它开的是一只非模态对话框, 不像新建会话那样会挂死
    # 测试, 所以可以真 trigger —— 真点了、面板真建出来, 才算不是死入口。
    params = list(inspect.signature(
        type(main_window)._open_health_panel).parameters.values())
    required = [p for p in params if p.default is p.empty]
    assert required == [params[0]], \
        f"「健康自检」处理器需要额外实参 {[p.name for p in required[1:]]} —— addAction 只传 0 个, 会 TypeError"
    assert not hasattr(main_window, "_health_panel")
    # 2026-10-31 修索引: 「情绪状态」插进菜单(第 1 位)后, 健康自检从 actions[2]
    # 挪到 actions[3] —— 上面那条顺序断言就是证词。索引没跟着改时, actions[2]
    # 是「新建会话」, 真 trigger 走 _confirm_new_session() 的模态框, 整个测试
    # 会话在这里挂死(实测 faulthandler 栈: history_panel._confirm_new_session)。
    actions[3].trigger()
    assert hasattr(main_window, "_health_panel"), "⋯「健康自检」是死入口(点了没反应)"
    main_window._health_panel.close()


def test_rail_width_is_imported_not_hardcoded():
    """Rail 宽度必须来自 layout_breakpoints, 不得写死 46

    不能靠 `width() == RAIL_WIDTH` 判定 —— RAIL_WIDTH 就是 46, 恒等。
    也不能只查"本模块有没有 RAIL_WIDTH = ... 赋值": `setFixedWidth(RAIL_WIDTH)`
    → `setFixedWidth(46)` 这号变异根本不产生赋值语句, 只查赋值实测全绿(存活)。
    所以直接查调用点实参: 不得出现 setFixedWidth(46), 且必须有一处吃 RAIL_WIDTH。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "src", "gui", "main_window.py")
    src = open(path, encoding="utf-8").read()
    assert "from .layout_breakpoints import RAIL_WIDTH" in src
    tree = ast.parse(src)

    # 反向: 自己赋值 RAIL_WIDTH 会遮蔽导入
    assigned = {n.targets[0].id for n in ast.walk(tree)
                if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    assert "RAIL_WIDTH" not in assigned, "main_window 自己写死了 RAIL_WIDTH"

    # 正向+反向: setFixedWidth 不得吃字面量 46, 且必须有一处吃 RAIL_WIDTH
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and n.func.attr == "setFixedWidth" and n.args]
    literal_46 = [n for n in calls
                  if isinstance(n.args[0], ast.Constant) and n.args[0].value == 46]
    assert not literal_46, "Rail 宽度被写死成 46 了(应传 RAIL_WIDTH)"
    assert any(isinstance(n.args[0], ast.Name) and n.args[0].id == "RAIL_WIDTH"
               for n in calls), "没有任何 setFixedWidth 吃 RAIL_WIDTH"


def test_each_icon_key_draws_its_own_glyph():
    """每个 key 必须画自己的字形 —— paint_map 指错不报错, 只会画成别人

    变异"memory 指向 _paint_data"此前存活: 两个 key 都非空、都不是空白。
    用位图指纹(不透明像素的 (x, y, rgba) 全集)两两区分。
    """
    from src.gui import styles
    from src.gui.icons import IconProvider

    styles.set_theme_mode("dark")
    icons = IconProvider(24)
    keys = ("chat", "history", "persona", "data", "memory", "settings")
    sigs = {k: _icon_signature(getattr(icons, k)()) for k in keys}
    blank = [k for k, s in sigs.items() if not s]
    assert not blank, f"空白图标: {blank}"
    dup = [k for k in keys if list(sigs.values()).count(sigs[k]) > 1]
    assert not dup, f"这些 key 画成了同一个字形: {dup}"


def test_icon_ink_comes_from_the_token_layer():
    """12 个图标的两态墨色必须**从令牌层派生** —— 新旧色板混用会在同一栏里显形

    规格审查实测(深色): memory 是令牌层的 #8b949e, 而 history/settings 还是旧
    Theme 的 #4a3870 —— 同一个 Rail 里两种墨色。浅色下旧色板更不搭(它没有浅色档)。

    v2(2026-11-01): 非激活态不再是纯 text_hint, 而是 text_hint 掺 IDLE_TINT
    的主色 —— 整条 rail 纯灰看着像系统自带控件, 掺一点角色色后切角色会跟着
    换气质。判据随之改成"必须等于这两个令牌的固定混合", 仍然钉死:
    IDLE_TINT 改了、或者哪个 key 偷偷用回旧 Theme 色, 这条都会红。
    """
    from PyQt6.QtGui import QColor

    from src.gui import styles
    from src.gui.icons import IDLE_TINT, IconProvider

    def _idle_ink(t):
        base, prim = QColor(t["text_hint"]), QColor(t["primary"])
        k = IDLE_TINT
        return QColor(int(base.red() * (1 - k) + prim.red() * k),
                      int(base.green() * (1 - k) + prim.green() * k),
                      int(base.blue() * (1 - k) + prim.blue() * k))

    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            t = styles.resolved_tokens()
            expect_idle = _idle_ink(t).name()
            # 用新实例而不是 instance(): 单例缓存只按 key/active/size 索引, 不含
            # 模式 —— 切模式后拿到的还是上一模式画好的位图, 断言会假过/假败
            icons = IconProvider(24)
            for key in ("chat", "history", "persona", "data", "memory", "settings"):
                assert _same_color(_stroke_color(getattr(icons, key)()), expect_idle), \
                    f"{mode}/{key} 非激活墨色不是 text_hint×IDLE_TINT 的混合"
                assert _same_color(_stroke_color(getattr(icons, key)(active=True)),
                                   t["primary"]), \
                    f"{mode}/{key} 激活墨色不是令牌层的 primary"
    finally:
        styles.set_theme_mode("dark")


# ══════════════════════════════════════════════════════════════
#  P3A-4: 三个面板改挂 GlassDrawer —— 在真实主窗口上的验收
# ══════════════════════════════════════════════════════════════

# (抽屉属性名, 打开它的导航入口, 宽度) —— 宽度是 _DRAWER_WIDTHS 里的生产口径
# P3A-5 起是四只: 记忆抽屉同样吃这套几何/互斥规则, 一起钉
_DRAWERS = (("_persona_drawer", "_on_nav_persona", 330),
            ("_data_drawer", "_on_nav_data", 420),
            ("_history_drawer", "_on_nav_history", 340),
            ("_qq_drawer", "_on_nav_qq", 380),
            ("_status_drawer", "_on_nav_status", 400))


def _pump(app, ms):
    """真的跑一段事件循环 —— 开合动画只在事件循环里推进(processEvents 不够)"""
    from PyQt6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _click(widget, app):
    """给控件发一次真实的按下事件(遮罩的 eventFilter 也是这样被走到的)"""
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    ev = QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(5, 5),
                     Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(widget, ev)


def _realize(win, app):
    """真正显示窗口并跑一轮事件循环 —— 布局没激活时子控件几何全是 0,
    mapTo 算出来的锚点没有意义(实测: 未 show 时 personaHeader.y() == 0)。
    顺带激活窗口, 好让 QTest 的按键走得到窗口级快捷键。"""
    from PyQt6.QtWidgets import QApplication
    win.show()
    app.processEvents()
    QApplication.setActiveWindow(win)
    app.processEvents()


def _anchors(win):
    """抽屉该贴住的两条边(算法与实现无关: 图标栏右缘+1 / 角色头部下缘+1)

    不调 main_window._drawer_anchor() —— 拿被测实现当期望值是重言式, 锚点错了
    两边一起错。
    """
    rail, hdr = win._sidebar, win._persona_header
    return (rail.mapTo(win, rail.rect().topRight()).x() + 1,
            hdr.mapTo(win, hdr.rect().bottomLeft()).y() + 1)


def test_three_drawers_use_the_shared_geometry_rule(main_window, qapp):
    """三个抽屉必须共用一套几何: 让开标题栏+角色头部, 终点贴图标栏右缘

    历史 bug: titlebar_h 写死 45/46 且没算角色头部 78px —— 滑出后盖住角色头部;
    终点又写 0, 压住 46px 图标栏。三处各写各的, 才有"某一处又写死"的空间。
    锚点值由真实控件现算(见 test_drawer_anchors_on_real_widgets), 不写死魔数。
    """
    from src.gui.glass_drawer import drawer_geometry

    _realize(main_window, qapp)
    left, top = _anchors(main_window)
    for attr, opener, width in _DRAWERS:
        getattr(main_window, opener)(None)
        d = getattr(main_window, attr, None)
        assert d is not None, f"{attr} 没建出来 —— 面板没挂到抽屉上"
        assert d.is_open, f"{attr} 没打开"
        assert d.content.objectName() == "GlassDrawerSurface"
        _pump(qapp, 400)                       # 等滑入动画走完
        g = drawer_geometry(main_window.width(), main_window.height(), width, left, top)
        c = d.content
        assert (c.x(), c.y(), c.width(), c.height()) == (g.end_x, g.end_y, g.width, g.height), \
            f"{attr} 几何与共用规则不符: {(c.x(), c.y(), c.width(), c.height())} != " \
            f"{(g.end_x, g.end_y, g.width, g.height)}"
        # 三个抽屉互斥: 后开的那个必须把前面的收掉(且内容面与遮罩都要藏起来,
        # 只 is_open=False 而遮罩还铺着 = 隐形点击吞噬层)
        for other, _, _ in _DRAWERS:
            if other == attr:
                continue
            o = getattr(main_window, other, None)
            if o is None:
                continue
            assert not o.is_open, f"{attr} 打开时 {other} 还开着"
            assert o.content.isHidden() and o.backdrop.isHidden(), \
                f"{attr} 打开时 {other} 还露着(内容/遮罩没藏)"


def test_drawer_anchors_on_real_widgets(main_window, qapp):
    """抽屉必须贴住角色头部下缘与图标栏右缘, 且内容区真是 v3 的 QHBoxLayout

    旧前置是"实测锚点必须大于常量"(因为 v2 手写几何在标题栏与角色头部之间多留了
    一条 NeonDivider、左右各多 2px 边距)。v3「台面」把 NeonDivider 与手动几何一起
    删掉, 锚点与常量**恰好相等** —— 旧前置于是变成"说明实现错了", 判据作废。
    现在改为钉 v3 的锚定形态本身(结构 + 几何), 抽屉几何仍用 mapTo 现算:
      · content 挂 QHBoxLayout, 直接子项就是 rail 与 ChatCabin(v3 用标准布局);
      · ChatCabin 从 RAIL_WIDTH 起、两块都铺满 content 高(rail 不再浮在画布上);
      · 每只抽屉的顶边/左缘贴着角色头部下缘与 rail 右缘, 一像素都不许露缝/压盖。
    """
    from src.gui.layout_breakpoints import RAIL_WIDTH

    _realize(main_window, qapp)
    hdr, rail = main_window._persona_header, main_window._sidebar
    content = rail.parentWidget()
    lay = content.layout()
    assert lay is not None, "v3 的 content 必须挂 QHBoxLayout(手动几何已退场)"
    assert lay.count() == 2, f"content 布局应只有 rail + cabin 两项, 实测 {lay.count()}"
    assert lay.itemAt(0).widget() is rail, "布局第一项不是 rail —— 左缘不再贴窗"
    cabin = lay.itemAt(1).widget()
    assert cabin is main_window._chat_cabin, \
        "布局第二项不是 _chat_cabin —— 聊天舱没挂在标准布局里"
    assert cabin.x() == RAIL_WIDTH, \
        f"聊天舱起点 {cabin.x()} != RAIL_WIDTH {RAIL_WIDTH}"
    assert rail.height() == content.height() and cabin.height() == content.height(), \
        f"rail/cabin 没铺满 content 高({rail.height()}/{cabin.height()} != " \
        f"{content.height()})"

    want_top = hdr.mapTo(main_window, hdr.rect().bottomLeft()).y() + 1
    want_left = rail.mapTo(main_window, rail.rect().topRight()).x() + 1
    assert want_left == RAIL_WIDTH, \
        f"rail 右缘锚点 {want_left} != RAIL_WIDTH {RAIL_WIDTH} —— 中间多出了边距"

    for attr, opener, _w in _DRAWERS:
        getattr(main_window, opener)(None)
        _pump(qapp, 400)
        c = getattr(main_window, attr).content
        assert c.geometry().top() == want_top, \
            f"{attr} 压住角色头部(顶边 {c.geometry().top()}, 应为 {want_top})"
        assert c.geometry().left() == want_left, \
            f"{attr} 盖住图标栏(左缘 {c.geometry().left()}, 应为 {want_left})"


def test_drawer_widths_match_the_spec(main_window, qapp):
    """四只抽屉的宽度是规格常量(330/420/340/340) —— 之前没有任何断言钉住它

    规格审查实测: 把 _DRAWER_WIDTHS["_persona_drawer"] 从 330 改成 300, 几何测试
    仍全绿(start_y/end_x 与宽度无关) —— 宽度是唯一没被钉住的规格常量。这里拿
    字面量对照, 不做"实现的值跟实现比"(那样改错时两边一起变, 照样绿)。
    """
    spec = {"_persona_drawer": 330, "_data_drawer": 420,
            "_history_drawer": 340, "_memory_drawer": 340,
            "_qq_drawer": 380, "_status_drawer": 400}
    for attr, opener, _w in _DRAWERS:
        getattr(main_window, opener)(None)
        _pump(qapp, 400)
        c = getattr(main_window, attr).content
        assert c.width() == spec[attr], \
            f"{attr} 宽度 {c.width()} != 规格 {spec[attr]}"


def test_drawer_rebuild_disposes_the_old_one(main_window, qapp):
    """重建抽屉必须走 dispose() —— 否则每点一次导航就多留一个全窗隐形遮罩

    遮罩的父是 host 而非抽屉: 只 deleteLater 内容的话, 每点一次导航就遗留一个
    (46, 0, W, H) 的隐形遮罩 + 一个 GlassDrawer(实测 4 次重建后旧对象 3/3 仍存活)。
    """
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QWidget

    old = None
    for _ in range(4):
        main_window._on_nav_history(None)
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if old is not None:
            assert sip.isdeleted(old), "上一只历史抽屉的内容没被销毁"
        old = main_window._history_drawer.content

    backdrops = main_window.findChildren(QWidget, "GlassDrawerBackdrop")
    assert len(backdrops) == 1, f"重建 4 次后残留 {len(backdrops)} 个遮罩(只该留当前这一个)"


@pytest.mark.smoke
def test_rail_is_glassy_at_startup(main_window):
    """启动后 Rail 必须已经有玻璃样式

    _propagate_theme 只在 theme_changed 信号里被调, 而该信号只由 _on_theme_switch
    发出 —— 启动路径两者都不触发, 实测构造完后 _sidebar.styleSheet() 是 '': 没有底、
    没有右缘分隔线, 要等用户切一次主题才出现。
    """
    from src.gui import styles

    qss = main_window._sidebar.styleSheet()
    assert qss, "启动后 Rail 没有样式表(要等切一次主题才出现)"
    assert "#GlassRail" in qss
    assert styles.resolved_tokens()["primary"] in qss, \
        "Rail 样式没按当前角色色生成(#GlassRailItem:checked 会一直用默认角色色)"


def test_rail_refresh_follows_theme_and_persona(main_window):
    """切主题/切角色必须重刷 Rail: 样式表 + 图标墨色 + 头像环色/头像图

    图标必须重画: IconProvider 的缓存键是 f"{key}_{active}_{size}", 不含模式与角色色,
    而 Rail 的图标是 init_ui() 里画的(早于 apply_theme 与 set_persona_accent) ——
    浅色用户会一直看着深色墨画的位图。切角色同理: #GlassRailItem:checked 会一直用旧色。
    """
    from src.gui import styles
    from src.gui.icons import IDLE_TINT
    from src.gui.main_window import RAIL_ICON_PX

    def _idle_ink():
        from PyQt6.QtGui import QColor
        t = styles.resolved_tokens()
        base, prim = QColor(t["text_hint"]), QColor(t["primary"])
        k = IDLE_TINT
        return QColor(int(base.red() * (1 - k) + prim.red() * k),
                      int(base.green() * (1 - k) + prim.green() * k),
                      int(base.blue() * (1 - k) + prim.blue() * k)).name()

    main_window._on_theme_switch("night")        # 起点固定为深色
    dark_qss = main_window._sidebar.styleSheet()
    dark_ink = _stroke_color(main_window._nav_buttons["history"].icon(), RAIL_ICON_PX)
    assert dark_ink == _idle_ink()

    try:
        main_window._on_theme_switch("day")      # Ctrl+T 的真实路径
        assert styles.get_theme_mode() == "light"
        light_ink = _stroke_color(main_window._nav_buttons["history"].icon(), RAIL_ICON_PX)
        assert light_ink == _idle_ink() != dark_ink, \
            "切浅色后图标没重画(还是启动时那份深色墨画的位图)"
        assert main_window._sidebar.styleSheet() != dark_qss, "切主题后 Rail 样式没重新生成"

        before = main_window._sidebar.styleSheet()
        main_window._update_persona_ui("流萤")
        after = main_window._sidebar.styleSheet()
        assert after != before, "切角色后 Rail 样式逐字节相同(#GlassRailItem:checked 会用旧色)"
        assert styles.resolved_tokens()["primary"] in after
        assert main_window._rail_avatar.ring_color() == styles.resolved_tokens()["primary"], \
            "头像环色与实际角色不符"
        assert main_window._rail_avatar._pixmap is not None, \
            "Rail 头像是空圆 —— 没接上人设图"
    finally:
        main_window._on_theme_switch("night")
        styles.set_persona_accent("silver_wolf")


def test_rail_shows_which_drawer_is_open(main_window):
    """抽屉打开时 Rail 必须有激活提示 —— ⋯(数据)勾上, 头像(角色)高亮

    _reset_nav_except("data"/"persona") 会把三个导航键全部取消勾选, 而 ⋯ 不可 check、
    头像又不是 QPushButton(不在 _nav_buttons 里) —— Rail 显示"什么都没开"。
    """
    main_window._on_nav_data(None)
    assert main_window._rail_more.isChecked(), "数据抽屉开着, ⋯ 没有勾选态"
    main_window._on_nav_persona(None)
    assert not main_window._rail_more.isChecked(), "切到角色抽屉后 ⋯ 仍勾着"
    assert main_window._rail_avatar.active, "角色抽屉开着, 头像没有高亮态"
    main_window._on_nav_history(None)
    assert not main_window._rail_avatar.active, "切到历史后头像仍高亮"

    main_window._on_nav_chat(None)               # 回聊天 = 收掉全部抽屉
    assert not any(b.isChecked() for b in main_window._nav_buttons.values())
    assert not main_window._rail_more.isChecked()
    assert not main_window._rail_avatar.active

    # 切主题会拆掉所有抽屉(颜色按主题烘在内容里) —— 激活态必须跟着收, 不能悬空
    main_window._on_nav_persona(None)
    assert main_window._rail_avatar.active
    main_window._on_theme_switch("day")
    try:
        assert not main_window._rail_avatar.active, "角色抽屉被主题切换销毁了, 头像仍高亮"
        assert not hasattr(main_window, "_persona_drawer")
        main_window._on_nav_data(None)
        assert main_window._rail_more.isChecked()
        main_window._on_theme_switch("night")
        assert not hasattr(main_window, "_data_drawer"), "主题切换没拆掉数据抽屉"
        assert not main_window._rail_more.isChecked(), "数据抽屉被拆了, ⋯ 仍勾着"
    finally:
        main_window._on_theme_switch("night")


def test_backdrop_and_escape_return_to_chat(main_window, qapp):
    """遮罩点击 / Esc / 设置键 —— 都要把抽屉收干净, 且不在 Rail 上留勾选态

    _on_nav_chat 是"收掉全部抽屉"的正统入口(遮罩与 Esc 走它); _on_nav_settings
    原先不调 _hide_history, 与其他两个导航键不对称 —— 历史开着点设置会留下历史抽屉。
    """
    main_window._on_nav_data(None)
    assert main_window._data_drawer.is_open and main_window._rail_more.isChecked()
    _click(main_window._data_drawer.backdrop, qapp)
    assert not main_window._data_drawer.is_open, "点遮罩没关掉抽屉"
    assert not main_window._rail_more.isChecked(), "点遮罩关掉抽屉后 ⋯ 仍勾着"

    main_window._on_nav_history(None)
    main_window._esc_shortcut.activated.emit()
    assert not main_window._history_drawer.is_open, "Esc 没收掉历史抽屉"
    assert not any(b.isChecked() for b in main_window._nav_buttons.values())

    main_window._on_nav_history(None)
    main_window._on_nav_settings(None)
    assert not main_window._history_drawer.is_open, "点设置留下了历史抽屉"
    main_window._on_nav_data(None)
    main_window._on_nav_settings(None)
    assert not main_window._data_drawer.is_open, "点设置留下了数据抽屉"


def _ring_pixel(avatar):
    """圆环带(半径 r+0.5 ~ r+2.5)里 alpha 最高的像素

    取在环上: 半径 r 以内是填充/头像图, r+3 以外只剩光晕, 都会把墨色比错。
    """
    img = avatar.grab().toImage()
    cx, cy = avatar.width() / 2, avatar.height() / 2
    r = avatar._size / 2
    best, alpha = None, -1
    for y in range(img.height()):
        for x in range(img.width()):
            d = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
            if not (r + 0.5 <= d <= r + 2.5):
                continue
            c = img.pixelColor(x, y)
            if c.alpha() > alpha:
                best, alpha = c, c.alpha()
    assert alpha > 0, "圆环没画出来"
    return best


def _color_distance(a, b):
    return sum((getattr(a, ch)() - getattr(b, ch)()) ** 2
               for ch in ("red", "green", "blue"))


def test_avatar_ring_comes_from_the_token_layer(qapp):
    """头像圆环必须取令牌层的角色色 —— 曾写死旧主题的 theme().neon_cyan

    构造参数只影响填充: 环色写在 paintEvent 里, 于是 Rail 换到普瑞赛斯(紫)之后,
    头像环还是霓虹青, 且没有任何路径会刷新它。
    """
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.chat_widgets import AvatarLabel
    from src.gui.design_tokens import ACCENTS

    styles.set_theme_mode("dark")
    styles.set_persona_accent("puresis")
    av = AvatarLabel("", "#000000", 30)
    try:
        assert av.ring_color() == styles.resolved_tokens()["primary"] \
            == ACCENTS["puresis"].primary
        idle = _ring_pixel(av)
        assert _color_distance(idle, QColor(ACCENTS["puresis"].primary)) < \
            _color_distance(idle, QColor("#00e5ff")), \
            f"圆环画的是旧主题的霓虹青, 不是角色色(got {idle.name()})"

        av.set_active(True)                      # Rail 头像位的激活态: 环提亮
        assert av.active
        assert _ring_pixel(av).alpha() > idle.alpha(), "激活态的环没有提亮"
        av.set_active(False)
        assert not av.active
    finally:
        AvatarLabel._instances.clear()
        styles.set_persona_accent("silver_wolf")


def test_persona_card_click_switches_persona(main_window, qapp):
    """点角色卡片必须真的切角色 —— 淡出动画不保引用会被当场 GC

    QPropertyAnimation(effect, b"opacity") 的 effect 是 **target 不是 parent**:
    它没有 C++ 父, 局部变量一出栈就被回收, finished 永不触发 —— 于是 persona_id
    不变、_persona_header 上永久留着一个 opacity effect。
    (glass_drawer._animate 里那句"必须留住返回值"是同一个坑。)
    """
    cm = main_window.chat_manager
    current = cm.current_session.persona_id
    others = [p.name for p in main_window.persona_manager.get_all_personas()
              if p.name != current]
    assert others, "前置: 至少要有第二个角色"
    target = others[0]

    main_window._on_persona_card_clicked(target)
    assert cm.current_session.persona_id == current, "前置: 切换是异步的(等淡出走完)"

    _pump(qapp, 800)                      # 100ms 淡出 + 180ms 淡入 + 余量
    assert cm.current_session.persona_id == target, "点卡片没切角色(淡出动画被 GC 了)"
    assert main_window._persona_label.text() == f"// {target}"
    assert main_window._persona_header.graphicsEffect() is None, \
        "淡入结束后没摘掉 opacity effect —— 动画没跑完"


# ── §8.1 那条"250ms"的落地门禁 ────────────────────────────────
# spec §8.1 原文写"250ms 内完成", 而代码从落地第一天起就是 100 + 180 = 280。
# 2026-09-15 用户裁定: **改规格承认 280 + 补门禁**(不是把代码改成 250 —— 280 是
# 实测, 250 是当初拍脑袋写的)。
#
# 下面两条门禁防的都**不是** 250 vs 280 这个数字, 而是以后有人动这条路径:
#   · 把时长写回字面量(值与常量逐字节相同 ⇒ 比对分辨不出来, 只能拨常量看跟不跟);
#   · 往这条路径上再加第三段(段之和会越过预算)。


def _spy_animation_starts(monkeypatch):
    """把 `QPropertyAnimation.start` 换成记账器, 返回记账表(每条 = (目标, 时长))

    **必须按目标分组看**: 同一次 `_pump` 里别的动画也会 start —— 切完角色
    `Toast.info` 就带一条 200ms 的滑入(`toast._slide_anim`), 不分组就会把它
    算进"切换路径"里, 门禁从此常年假红。
    """
    from PyQt6.QtCore import QPropertyAnimation
    started = []
    real_start = QPropertyAnimation.start

    def _record(anim):
        started.append((anim.targetObject(), anim.duration()))
        return real_start(anim)

    monkeypatch.setattr(QPropertyAnimation, "start", _record)
    return started


def _other_persona(main_window):
    cm = main_window.chat_manager
    current = cm.current_session.persona_id
    others = [p.name for p in main_window.persona_manager.get_all_personas()
              if p.name != current]
    assert others, "前置: 至少要有第二个角色"
    return others[0]


def _persona_fade_segments(main_window, qapp, monkeypatch, target):
    """点一次角色卡片, 返回 (头部那只 opacity effect, 作用在它上面的各段时长)

    切换是**同步建动画、异步走完**: 调用一返回, `_persona_header` 上就已经挂着
    这次新建的 effect、两段动画也建好了 —— 所以在 pump 之前抓得住它; 等 pump 完
    `on_fade_in_done` 已经 `setGraphicsEffect(None)` 把引用摘掉了。
    """
    from src.gui import main_window as mw
    started = _spy_animation_starts(monkeypatch)
    main_window._on_persona_card_clicked(target)
    effect = main_window._persona_header.graphicsEffect()
    assert effect is not None, "前置: 点卡片那一下没有同步挂上 opacity effect"
    _pump(qapp, mw.PERSONA_FADE_BUDGET_MS + 500)
    return effect, [ms for obj, ms in started if obj is effect]


def test_persona_fade_durations_come_from_the_named_constants(main_window, qapp, monkeypatch):
    """拨常量, 两段的 duration() 必须跟着走 —— 断取值来源, 不断字面量形式

    把 `setDuration(100)` 写回去, 值比对看不出来(常量就是 100)。拨到 137/211
    再断实际 start 出去的值, 写死字面量的实现当场红。
    """
    from src.gui import main_window as mw
    monkeypatch.setattr(mw, "PERSONA_FADE_OUT_MS", 137)
    monkeypatch.setattr(mw, "PERSONA_FADE_IN_MS", 211)
    _, segs = _persona_fade_segments(main_window, qapp, monkeypatch, _other_persona(main_window))
    assert sorted(segs) == [137, 211], \
        f"两段的时长没跟着常量走(期望 [137, 211], got {sorted(segs)})"


def test_persona_switch_animation_stays_within_budget(main_window, qapp, monkeypatch):
    """切角色路径上, 作用在头部那只 effect 上的段之和 ≤ spec §8.1 的预算

    ⚠️ 本门禁的**面**: 只数"作用在 `_persona_header` 那只 effect 上的段"。第三段
    若被打在别的目标上(比如让头部整体位移), 这里数不到 —— 那条归 §8.4 的
    top-level 几何禁令管。另: 若有人同时改长某一段并把 `PERSONA_FADE_BUDGET_MS`
    一起抬高, 本门禁跟着走 —— 那是一次要同步改 spec §8.1 的可见设计变更,
    不归它拦(它拦的是"悄悄多一段")。
    """
    from src.gui import main_window as mw
    _, segs = _persona_fade_segments(main_window, qapp, monkeypatch, _other_persona(main_window))
    assert len(segs) >= 2, \
        f"区分度自检失败: 只记到 {len(segs)} 段, 那这个'和 ≤ 预算'是空断言"
    assert sum(segs) <= mw.PERSONA_FADE_BUDGET_MS, \
        f"切角色路径上动画段之和 {sum(segs)}ms 超了预算 {mw.PERSONA_FADE_BUDGET_MS}ms"


def test_persona_fade_parts_add_up_to_the_recorded_budget():
    """两段之和就是那个预算值 —— 不让 280 漂成一个与代码无关的数字(纯常量, 不开 Qt)"""
    from src.gui import main_window as mw
    assert mw.PERSONA_FADE_OUT_MS + mw.PERSONA_FADE_IN_MS == mw.PERSONA_FADE_BUDGET_MS, \
        "两段之和对不上总预算 —— 要么改了段长没改预算, 要么改了预算没改段长"


# ── §8.4「顶层窗口几何不做动画」的落地门禁 ──────────────────────
# spec §8.4 的括号写的是"新代码禁用 QPropertyAnimation 于 top-level 窗口几何", 而
# 全仓**一条门禁都没断过这件事**(2026-09-15 收尾对账查出)。这条把它关成**类**:
# 凡"几何属性"的 QPropertyAnimation, 全仓**逐处登记**, 处数对不上就红 ——
# 新增一处红, 删掉一处也红(逼着人来改这张表; 登记 ≠ 无罪)。
#
# 判据的**面**: 只数几何属性(pos/geometry/size/…)。opacity 那类不在此列 ——
# main_window 的角色淡入淡出打在 QGraphicsOpacityEffect 上, 与窗口几何无关。
_GEOM_ANIM_PROPS = {"pos", "geometry", "size", "frameGeometry",
                    "x", "y", "width", "height"}


def _geom_animation_sites():
    """扫 src/ 全树, 返回 Counter{(相对路径, 所在类名或"", 几何属性): 处数}"""
    import ast as _ast
    from collections import Counter
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    found = Counter()

    def scan(node, cls):
        for child in _ast.iter_child_nodes(node):
            name = child.name if isinstance(child, _ast.ClassDef) else cls
            if isinstance(child, _ast.Call) and len(child.args) >= 2:
                fn = child.func
                called = (getattr(fn, "id", None) or getattr(fn, "attr", None))
                prop = child.args[1]
                if called == "QPropertyAnimation" \
                        and isinstance(prop, _ast.Constant) and isinstance(prop.value, bytes) \
                        and prop.value.decode() in _GEOM_ANIM_PROPS:
                    found[(rel, name, prop.value.decode())] += 1
            scan(child, name)

    for dirpath, _dirs, files in os.walk(os.path.join(root, "src")):
        for fname in files:
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            rel = os.path.relpath(path, root).replace("\\", "/")
            with open(path, encoding="utf-8-sig") as fh:
                scan(_ast.parse(fh.read()), "")
    return found


# 每一处几何动画**逐条裁决**。改这张表 = 改口径, 不是改个数字。
_GEOM_ANIM_SITES = {
    # ⚠️ 唯一的真·顶层窗口: toast 是 `FramelessWindowHint | Qt.Tool | WindowStaysOnTopHint`
    #    (toast.py:53, Qt.Tool 本身就是 WindowType) ⇒ 这条**违反**字面条款。
    #    放行的唯一理由是"新代码禁用"——它是首提交 `7752165` 的旧代码。
    #    要清它得把滑入载体换成 toast 的内部子控件(有设计面, 未裁决)。
    ("src/gui/toast.py", "ToastWidget", "pos"): 1,
    # 子控件滑入(两处: 滑出/滑回)。app 里 parent=MainWindow(main_window.py:245)。
    ("src/gui/settings_panel.py", "SettingsPanel", "pos"): 2,
    # 抽屉 content 的位移; GlassDrawer 是 QObject, _content 由调用方给
    # (main_window.py:866 传的是 MainWindow 的子控件)。
    ("src/gui/glass_drawer.py", "GlassDrawer", "pos"): 1,
    # 环形菜单里**子按钮** item(RadialMenuItem)的弹出; 菜单本体才顶层, 且只 move 不动画。
    ("src/gui/radial_menu.py", "RadialMenu", "pos"): 1,
}


def test_no_new_geometry_animation_goes_unregistered():
    """§8.4: 几何动画全仓逐处登记 —— 新增一处就红(关类不关档)

    ⚠️ 本门禁**不判**"这一处打的是不是顶层窗口" —— 那要运行时才知道(同一个
    `SettingsPanel` 在 app 里是子控件、在测试里无父时是顶层)。它判的是"每一处都
    被人**明确裁决过**": 新出现一处 ⇒ 红, 逼着裁决者去看它打在哪、并把理由写进表。
    """
    from collections import Counter
    found = _geom_animation_sites()
    expected = Counter(_GEOM_ANIM_SITES)
    extra = sorted((found - expected).elements())
    missing = sorted((expected - found).elements())
    assert found == expected, (
        "几何动画的登记表对不上了(spec §8.4 要求逐处裁决):\n"
        f"  代码里有、表里没有(新出现或多了几处): {extra}\n"
        f"  表里有、代码里没有(被删了或少了): {missing}\n"
        "  新增的: 先看它打的是不是顶层窗口几何 —— 是就别这么写(改内部子控件载体); "
        "不是就把理由写进 _GEOM_ANIM_SITES。"
    )


# ══════════════════════════════════════════════════════════════
#  动画的**时长**与**载体**（2026-09-15 补的两条关类门禁）
# ══════════════════════════════════════════════════════════════
#  上面那条管的是"每一处几何动画**被人裁决过**", 不管时长。于是仓里躺着两处超时的
#  位置动画而没有任何东西看着(spec §3.5 是**硬约束**: 位置滑入 ≤250ms)。
#  同批还挖出桌宠的淡入淡出是**静默空转** —— 载体选错了, 见下面那条。

_MOTION_MAX_MS = 250

# 有界级联: 逐项递增的错落弹出 —— spec §3.5 的**有界例外**。
# 值 = (级联整体上界ms, **基准段常量名**, 理由)。改这张表 = 改口径, 不是改个数字。
# 基准段为什么要单独点名: 第 0 项那一次**本身就是一次位置滑入**, 仍受 ≤250ms 约束,
# 而"整体上界"那条盖不住它(上界 400 比 250 宽, 把基准抬到 400 也照样绿)。
# 名字写在表里而不是硬写进断言: 常量一旦改名, 门禁当场红, 不会静默失效。
_CASCADE_SITES = {
    ("src/gui/radial_menu.py", "RadialMenu"): (
        400, "CASCADE_BASE_MS",
        "环形菜单的**逐项错落弹出**(基准 + 步进 × 序号)。压平会丢掉错落观感, 故按 "
        "有界例外处理。上界**不是纸面约定**: 源码 `setDuration(min(...))` 真夹住它, "
        "项数再多也越不过 400ms —— 而本模块不假定项数(由调用方 add_item 决定)。"
        "夹子的代价要知道: 基准 250 + 步进 50 ⇒ **第 4 项起全落在 400ms**, 尾部几项"
        "会同时到位(错落感递减到无)。今天调用方只添加 2 项(chat_view.py:544-545), "
        "所以看不到; 真加到 5 项以上就该重新裁决步进 —— 那时不是门禁的事, 是观感的事。"),
}


def _int_consts(tree):
    """模块级 **int 常量**表 —— 字面量时长与 `_CASCADE_SITES` 点名的基准段都查它

    模块级函数, 用的是模块顶上的 `import ast`(各测试里那些 `import ast as _ast`
    是**局部**名, 这里看不见)。
    """
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name) \
                and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, int) \
                and not isinstance(node.value.value, bool):
            out[node.targets[0].id] = node.value.value
    return out


def _motion_duration_sites(root=None):
    """扫 src/ 全树 → {(相对路径, 类名, 函数名, 变量名): 一处几何动画}

    一处 = `{"prop": 几何属性名, "ms": 时长或 None, "names": 时长表达式里的名字,
    "note": 非 None ⇒ 这个构造点**静态看不见**, 直接红}`

    ★ 键里必须带 **变量名**。只按 (文件, 类, 函数) 记账的话, 同一个函数里的两支
      动画会互相顶掉(后写的赢) —— 前一支连同它的 `setDuration` 一起从结果里消失,
      于是"越界的那一支"可以安静地溜过去。同名变量在一个函数里构造两次会带 `#2`
      后缀, 各自成一条。

    ★ **算不出时长 ≠ 看不见构造点**。下面两种形态连"这里有个几何动画"都读不出来,
      它们不是"算不出", 是门禁**以为自己守着、其实什么都没看见** ⇒ 直接红:
        · 构造点归属不到变量(解包 `a, = (QPA(...),)` / 当实参 / 直接 return);
        · 属性名不是 `bytes` 字面量(走变量、形参、工厂)。
      只认直接写法的实现, 会被一层 helper 整片绕开。

    认法: **同一个函数作用域**里 `x = QPropertyAnimation(t, b"<几何属性>")` 配
    `x.setDuration(<expr>)`(注解赋值 `x: QPropertyAnimation = ...` 同样认), 变量名
    归一(`self._anim` 与 `_anim` 同名)。时长**算不出来**的(如 `250 + i * 50` 这种带
    循环变量的)返回 None ⇒ 必须登记。只认 `_GEOM_ANIM_PROPS` 那批属性 —— 与上面那条
    门禁同一个面。

    时长有**两级来源, 都要跟到底**(只认字面量的实现会被第二级绕过去):
      · 模块常量 —— `setDuration(SLIDE_IN_MS)`;
      · **转发形参** —— `_animate(..., ms, ...)` 里 `setDuration(ms)`, 去**调用点**取实参
        (`glass_drawer._animate` 就是这种; 多个调用点取**最大**那个, 任一算不出即 None)。
    """
    import ast as _ast
    from collections import Counter
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = {}

    def norm(node):
        """变量名归一: `Name` → id, `self._x` → `_x`"""
        if isinstance(node, _ast.Name):
            return node.id
        if isinstance(node, _ast.Attribute):
            return node.attr
        return None

    def is_qpa(node):
        """这一处是不是 `QPropertyAnimation(...)` 构造点"""
        return isinstance(node, _ast.Call) and (
            getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        ) == "QPropertyAnimation"

    def prop_of(node):
        """构造点的第二个实参: bytes 字面量给出属性名, 不是字面量则回 None(读不出来)

        ⚠️ "读不出来"与"属性名是 bytes 但**不是几何属性**"是两回事: 后者读得出来、
        只是不在本门禁的面上(main_window 的角色淡入淡出打的是 `b"opacity"`)。两者
        混为一谈会平白多出一堆假红。
        """
        if not (is_qpa(node) and len(node.args) >= 2):
            return None
        p = node.args[1]
        return p.value.decode() if isinstance(p, _ast.Constant) and isinstance(p.value, bytes) else None

    def names_in(expr):
        """时长表达式里引用到的名字 —— 核级联基准段常量时要用(见门禁那段)"""
        if expr is None:
            return frozenset()
        return frozenset(n.id for n in _ast.walk(expr) if isinstance(n, _ast.Name))

    _locals_cache = {}

    def locals_of(fn):
        """本函数**自己绑定**的名字(含形参) —— 用来判"同名遮蔽了模块常量"

        只算这一层(不进嵌套 def/class: 那是另一个作用域), 覆盖全部 `Store` 形态
        (赋值 / 注解赋值 / 自增 / for 目标 / with as / 推导式)。口径是**保守**的:
        名字在这儿被绑过, 就不再敢把它当模块常量 —— 宁可"算不出来"逼登记, 也不拿
        一个别人的值当真值(实测: 局部 `SLIDE_IN_MS = 600` 会被老实读成 250)。
        """
        key = id(fn)
        if key not in _locals_cache:
            names = {a.arg for a in fn.args.args}
            stack = [fn]
            while stack:
                for sub in _ast.iter_child_nodes(stack.pop()):
                    if isinstance(sub, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                        _ast.ClassDef)):
                        continue
                    if isinstance(sub, _ast.Name) and isinstance(sub.ctx, _ast.Store):
                        names.add(sub.id)
                    stack.append(sub)
            _locals_cache[key] = names
        return _locals_cache[key]

    def walk(node, rel, cls, func, consts):
        for child in _ast.iter_child_nodes(node):
            if isinstance(child, _ast.ClassDef):
                walk(child, rel, child.name, "", consts)
            elif isinstance(child, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                builds, durs, opaque = [], {}, []
                built_vars, consumed = set(), set()

                def collect(n):            # 不进嵌套 def/class —— 它们各自记账
                    for sub in _ast.iter_child_nodes(n):
                        if isinstance(sub, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                            _ast.ClassDef)):
                            continue
                        target = value = None
                        if isinstance(sub, _ast.Assign) and len(sub.targets) == 1:
                            target, value = sub.targets[0], sub.value
                        elif isinstance(sub, _ast.AnnAssign):
                            # 注解赋值也是顺手就会写的形态 —— 只认 `Assign` 会把它
                            # 整条漏掉(连"这里有个几何动画"都读不出来)
                            target, value = sub.target, sub.value
                        var = norm(target) if target is not None else None
                        if var and value is not None and is_qpa(value):
                            consumed.add(id(value))
                            built_vars.add(var)
                            prop = prop_of(value)
                            if prop is None:
                                opaque.append((sub.lineno,
                                               f"{var} 的属性名不是 bytes 字面量(走变量/"
                                               f"形参/工厂) —— 静态读不出它是什么动画"))
                            elif prop in _GEOM_ANIM_PROPS:
                                builds.append((sub.lineno, var, prop))
                        # 归属不到变量的构造点: 解包 / 当实参 / 直接 return。它连
                        # setDuration 都跟着一起看不见 ⇒ 必须写成一个变量名
                        if is_qpa(sub) and id(sub) not in consumed:
                            opaque.append((sub.lineno,
                                           "QPropertyAnimation 没落在变量上(解包 / 当"
                                           "实参 / 直接 return) —— 它的 setDuration 一样"
                                           "看不见"))
                        # `x.setDuration(N)` 是 **Expr 不是 Assign** —— 早先按 Assign 找,
                        # 于是三条时长一条都没记下(自检门禁抓出来的, 正是它该干的事)
                        if isinstance(sub, _ast.Expr) and isinstance(sub.value, _ast.Call):
                            call = sub.value
                            if getattr(call.func, "attr", None) == "setDuration" and call.args:
                                var = norm(call.func.value)
                                if var:
                                    durs.setdefault(var, []).append((sub.lineno, call.args[0]))
                        collect(sub)

                collect(child)
                # 没看见构造点、却对着某个变量 setDuration —— 那支动画来自本扫描器
                # 之外(另一个函数/工厂), 它的属性名和载体都没被看过
                for var in sorted(durs):
                    if var not in built_vars:
                        opaque.append((durs[var][0][0],
                                       f"{var}.setDuration(...) 这一处没看见构造点 —— "
                                       f"动画是从别处拿来的?"))
                # 同一个变量在一个函数里被构造两次(复用)也要各自成条, 否则后一处
                # 会把前一处连同时长一起顶掉 —— 那正是"越界的那支安静消失"的成因
                counts = Counter(v for _ln, v, _p in builds)
                seen = Counter()
                for ln, var, prop in builds:
                    seen[var] += 1
                    key = var if counts[var] == 1 else f"{var}#{seen[var]}"
                    after = [e for lno, e in durs.get(var, []) if lno > ln]
                    expr = after[0] if after else None
                    out[(rel, cls, child.name, key)] = {
                        "prop": prop,
                        "ms": resolve_dur(expr, child, consts),
                        "names": names_in(expr),
                        "note": None,
                    }
                for i, (ln, why) in enumerate(opaque):
                    out[(rel, cls, child.name, f"<构造点#{i + 1}>")] = {
                        "prop": None, "ms": None, "names": frozenset(),
                        "note": f"L{ln}: {why}"}
                walk(child, rel, cls, child.name, consts)
            else:
                walk(child, rel, cls, func, consts)

    def resolve(expr, consts, fn=None):
        """时长表达式 → int; 算不出来回 None

        认三种形: 字面量 / 模块常量 / **`min(任意, 常量)`**。第三种是**上界**语义 ——
        级联那种"基准 + 步进 × 序号"算不出定值, 但源码拿 `min(..., CASCADE_MAX_MS)`
        真夹住了, 于是它的时长必然 ≤ 那个常量: 这正是门禁要的那个数(夹不住则回 None,
        逼登记, 不给"猜一个"的机会)。

        `fn` 非空时先过一遍**本函数的绑定**(见 locals_of): 形参和局部量都常与模块
        常量同名, 那时常量值**不是**它的值 —— 只按"名字 → 模块常量"查表的话, 一个
        局部 `CAP = 900` 就足以让夹子被读成 400。
        """
        if isinstance(expr, _ast.Constant) and isinstance(expr.value, int) \
                and not isinstance(expr.value, bool):
            return expr.value
        if isinstance(expr, _ast.Name):
            if fn is not None and expr.id in locals_of(fn):
                return None
            return consts.get(expr.id)
        if isinstance(expr, _ast.Call) and getattr(expr.func, "id", None) == "min" \
                and len(expr.args) == 2:
            cap = resolve(expr.args[1], consts, fn)
            if cap is None:
                return None                 # 夹子本身算不出来 ⇒ 上界未知
            lo = resolve(expr.args[0], consts, fn)
            return cap if lo is None else min(lo, cap)
        return None

    def resolve_dur(expr, fn, consts):
        """先当常量解; 解不出再看它是不是**本函数的形参** —— 是就去调用点取实参"""
        val = resolve(expr, consts, fn)
        if val is not None:
            return val
        if isinstance(expr, _ast.Name):
            params = [a.arg for a in fn.args.args if a.arg != "self"]
            if expr.id in params:
                return via_callers(fn.name, params.index(expr.id), expr.id)
        return None

    def via_callers(method, idx, pname):
        """转发形参: 去调用点取第 idx 个实参(或同名关键字)

        多个调用点取**最大**的 —— 一条路径超时也是超时;
        任一处算不出就整体回 None(逼登记, 不给"猜一个"的机会)。

        ⚠️ 调用点索引**按方法名**建, 不按类: 同名方法在不同类里会互相串台(实测
        夹具里 `_animate` 两处并存时, 一处的不可解实参把另一处也拖成 None)。
        这是**有意的宽松**, 且偏向严的一侧 —— 只会误红(逼人去看), 不会误绿。
        本仓今天只有 `glass_drawer._animate` 一处走这条路。
        """
        vals = []
        for c, call in calls.get(method, []):
            if len(call.args) > idx:
                vals.append(resolve(call.args[idx], c))
            else:
                vals.extend(resolve(kw.value, c)
                            for kw in call.keywords if kw.arg == pname)
        if not vals or any(v is None for v in vals):
            return None
        return max(vals)

    trees = []
    for dirpath, _dirs, files in os.walk(os.path.join(root, "src")):
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            rel = os.path.relpath(path, root).replace("\\", "/")
            with open(path, encoding="utf-8-sig") as fh:
                tree = _ast.parse(fh.read())
            trees.append((rel, tree, _int_consts(tree)))

    # 调用点索引**必须先建全**: 转发形参要跨过当前文件去别处找实参
    calls = {}
    for rel, tree, consts in trees:
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Call):
                name = getattr(node.func, "attr", None) or getattr(node.func, "id", None)
                if name:
                    calls.setdefault(name, []).append((consts, node))

    for rel, tree, consts in trees:
        walk(tree, rel, "", "", consts)
    return out


def test_position_animation_duration_respects_the_motion_bound():
    """spec §3.5 硬约束: 位置滑入 ≤ 250ms —— 全仓逐处, **关类**

    新增一处位置动画而时长超限(或算不出来) ⇒ 红。不靠人记得去改某个常量:
    判据是"**这个类**不许有越界的时长", 不是"那个 300 要改成 250"。

    有界级联走 `_CASCADE_SITES` 逐条登记, 上界写在表里。登记只买一条通道, 不买
    免检: 表里还要点名**基准段常量**, 而且那个常量得**真出现在这一处的时长表达式
    里** —— 只核"表里那个名字存在且 ≤250"的话, 把它写成同文件的另一个常量就能让
    核对恒过, 而真正用的基准段被抬到 400 时整体仍然绿(第 0 项那一次本身就是一次
    位置滑入)。
    """
    problems = []
    cascade_bounds = {}
    for (rel, _cls), (bound, base_const, _why) in sorted(_CASCADE_SITES.items()):
        cascade_bounds[(rel, _cls)] = (bound, base_const)
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            rel.replace("/", os.sep))
        with open(path, encoding="utf-8-sig") as fh:
            consts = _int_consts(ast.parse(fh.read()))
        if base_const not in consts:
            problems.append(
                f"{rel} 的级联登记点名了基准段常量 {base_const}, 但源码里没有它"
                f"(改名了? 那这条核对已经失效, 别让它静默变绿)")
        elif consts[base_const] > _MOTION_MAX_MS:
            problems.append(
                f"{rel} 的级联基准段 {base_const}={consts[base_const]}ms > "
                f"{_MOTION_MAX_MS}ms —— 登记成级联只豁免**整体上界**, 豁免不了"
                f"第 0 项那一次位置滑入")

    for (rel, cls, func, var), site in sorted(_motion_duration_sites().items()):
        where = f"{rel}:{func}:{var}"
        if site["note"]:
            problems.append(f"{where} —— {site['note']}")
            continue
        cascade = cascade_bounds.get((rel, cls))
        if cascade is not None:
            bound, base_const = cascade
            # 光核"表里点名的那个常量存在且 ≤250"是不够的: 把名字换成同文件的另一个
            # 常量(如 CASCADE_STEP_MS=50)就能让那条核对恒过, 而真正用的基准段被抬到
            # 400 时整体仍然绿 —— 所以这里必须核"那个名字**真出现在这一处的时长
            # 表达式里**", 断取值来源而不是断表里写了什么
            if base_const not in site["names"]:
                problems.append(
                    f"{where} 登记成级联, 但它的时长表达式里**没有** {base_const}"
                    f"(引用到的是 {sorted(site['names']) or '空'}) ⇒ 基准段那条核对"
                    f"核的是别人, 恒过")
            elif site["ms"] is None:
                problems.append(f"{where} 登记为级联, 但时长算不出来(拿不到上界)")
            elif site["ms"] > bound:
                problems.append(f"{where} 级联时长 {site['ms']}ms > 登记上界 {bound}ms")
            continue
        if site["ms"] is None:
            problems.append(
                f"{where} 的 {site['prop']} 动画时长算不出来(非常量) —— "
                f"要么写成模块常量, 要么登记进 _CASCADE_SITES 并写上界与理由")
        elif site["ms"] > _MOTION_MAX_MS:
            problems.append(
                f"{where} 的 {site['prop']} 动画 {site['ms']}ms > "
                f"{_MOTION_MAX_MS}ms(spec §3.5 硬约束)")
    assert not problems, (
        "位置/几何动画的时长越界(spec §3.5 是**硬约束**: 位置滑入 ≤250ms):\n  "
        + "\n  ".join(problems) +
        "\n(级联类走 _CASCADE_SITES 登记; 别的类不该存在 —— 要么调回来, 要么先裁决。)")


def test_motion_duration_scanner_has_discrimination(tmp_path):
    """门禁自身的哨: 扫描器对**人为埋入**的越界/非常量必须报警

    没有这条, 扫描器哪天因为 AST 写法变了而失明, 上面那条会静默变绿
    (仓里已有先例: `test_no_shadowed_methods.py` 的同类哨)。

    A–F 防"只看字面量/只看直接写法"的半吊子实现:
      · 越界**字面量**; · **非常量**表达式(该逼登记); · 越界**模块常量**(间接一层就绕过);
      · **`min(任意, 常量)`** —— 级联上界靠它才算得出来, 夹子读不出来就等于没夹;
      · **转发形参** —— `setDuration(ms)` 的实参在**调用点**, 不跟过去就绕过去了
        (而且多个调用点必须取**最大**那个: 一条路径超时也是超时)。

    G–M 是**审出来的六个洞**各钉一颗钉子(每一个都曾能让越界的那支安静溜过去):
      · G 同函数**两支**动画 —— 只按 (文件,类,函数) 记账会让后一支顶掉前一支;
      · H **注解赋值** `h: QPropertyAnimation = QPropertyAnimation(...)` —— 只认 Assign 读不出来;
      · I **归属不到变量**(解包 `x, = (QPA(...),)`)与"没看见构造点的 setDuration" ——
        两种都直接红, 而不是安静地少一条;
      · J **属性名走形参** `QPropertyAnimation(self, prop)` —— 一层 helper 就能整片绕开;
      · K/L **同名遮蔽**(局部 `BASE = 800` / 局部 `CAP = 900`) —— 只按"名字 → 模块
        常量"查表会把 800 读成 100、把 900 的夹子读成 400;
      · M **同一个变量构造两次** —— 各自成条(`m#1` / `m#2`), 否则前一次连时长一起没。
    """
    pkg = tmp_path / "src" / "gui"
    pkg.mkdir(parents=True)
    (pkg / "planted.py").write_text(
        "from PyQt6.QtCore import QPropertyAnimation\n"
        "BAD_LITERAL = 999\n"
        "CAP = 400\n"
        "BASE = 100\n"
        "STEP = 50\n"
        "\n"
        "\n"
        "class A:\n"
        "    def go(self):\n"
        "        a = QPropertyAnimation(self, b'pos')\n"
        "        a.setDuration(300)\n"
        "\n"
        "\n"
        "class B:\n"
        "    def go(self, i):\n"
        "        b = QPropertyAnimation(self, b'pos')\n"
        "        b.setDuration(250 + i * 50)\n"
        "\n"
        "\n"
        "class C:\n"
        "    def go(self):\n"
        "        c = QPropertyAnimation(self, b'pos')\n"
        "        c.setDuration(BAD_LITERAL)\n"
        "\n"
        "\n"
        "class D:\n"
        "    def go(self, i):\n"
        "        d = QPropertyAnimation(self, b'pos')\n"
        "        d.setDuration(min(BASE + i * STEP, CAP))\n"
        "\n"
        "\n"
        "class E:\n"
        "    def _animate(self, ms):\n"
        "        e = QPropertyAnimation(self, b'pos')\n"
        "        e.setDuration(ms)\n"
        "\n"
        "    def go(self):\n"
        "        self._animate(400)\n"
        "        self._animate(120)\n"
        "\n"
        "\n"
        "class F:\n"
        "    def _slide(self, ms):\n"
        "        f = QPropertyAnimation(self, b'pos')\n"
        "        f.setDuration(ms)\n"
        "\n"
        "    def go(self, k):\n"
        "        self._slide(k * 3)\n"
        "\n"
        "\n"
        "class G:\n"
        "    def go(self):\n"
        "        g1 = QPropertyAnimation(self, b'pos')\n"
        "        g1.setDuration(600)\n"
        "        g2 = QPropertyAnimation(self, b'geometry')\n"
        "        g2.setDuration(120)\n"
        "\n"
        "\n"
        "class H:\n"
        "    def go(self):\n"
        "        h: QPropertyAnimation = QPropertyAnimation(self, b'pos')\n"
        "        h.setDuration(600)\n"
        "\n"
        "\n"
        "class I:\n"
        "    def go(self):\n"
        "        x, = (QPropertyAnimation(self, b'pos'),)\n"
        "        x.setDuration(600)\n"
        "\n"
        "\n"
        "class J:\n"
        "    def go(self, prop):\n"
        "        j = QPropertyAnimation(self, prop)\n"
        "        j.setDuration(600)\n"
        "\n"
        "\n"
        "class K:\n"
        "    def go(self):\n"
        "        BASE = 800\n"
        "        k = QPropertyAnimation(self, b'pos')\n"
        "        k.setDuration(BASE)\n"
        "\n"
        "\n"
        "class L:\n"
        "    def go(self, i):\n"
        "        CAP = 900\n"
        "        l = QPropertyAnimation(self, b'pos')\n"
        "        l.setDuration(min(BASE + i * STEP, CAP))\n"
        "\n"
        "\n"
        "class M:\n"
        "    def go(self):\n"
        "        m = QPropertyAnimation(self, b'pos')\n"
        "        m.setDuration(600)\n"
        "        m = QPropertyAnimation(self, b'pos')\n"
        "        m.setDuration(120)\n",
        encoding="utf-8")
    P = "src/gui/planted.py"
    expect = {
        (P, "A", "go", "a"): ("pos", 300, False),
        (P, "B", "go", "b"): ("pos", None, False),
        (P, "C", "go", "c"): ("pos", 999, False),
        (P, "D", "go", "d"): ("pos", 400, False),        # min 的夹子 = 上界
        (P, "E", "_animate", "e"): ("pos", 400, False),  # 调用点取最大
        (P, "F", "_slide", "f"): ("pos", None, False),   # 任一算不出即 None
        (P, "G", "go", "g1"): ("pos", 600, False),       # 同函数两支: 都要在
        (P, "G", "go", "g2"): ("geometry", 120, False),
        (P, "H", "go", "h"): ("pos", 600, False),        # 注解赋值同样认
        (P, "I", "go", "<构造点#1>"): (None, None, True),  # 解包 ⇒ 归属不到变量
        (P, "I", "go", "<构造点#2>"): (None, None, True),  # 没看见构造点的 setDuration
        (P, "J", "go", "<构造点#1>"): (None, None, True),  # 属性名走形参
        (P, "K", "go", "k"): ("pos", None, False),       # 局部遮蔽模块常量
        (P, "L", "go", "l"): ("pos", None, False),       # 夹子被局部遮蔽
        (P, "M", "go", "m#1"): ("pos", 600, False),      # 同名变量构造两次
        (P, "M", "go", "m#2"): ("pos", 120, False),
    }
    raw = _motion_duration_sites(str(tmp_path))
    got = {k: (v["prop"], v["ms"], v["note"] is not None) for k, v in raw.items()}
    assert got == expect, f"扫描器读到的不是这十六种: {got}"
    # 级联基准段那条核对要用的 names 也得真取到(断的是"表达式里引用了谁")
    assert "CAP" in raw[(P, "D", "go", "d")]["names"], \
        "时长表达式引用的名字没被记下来 —— 级联基准段的核对会变成自证"


# 子控件上的 `windowOpacity` 动画是**静默空转**。实测(离屏, 2026-09-15):
#   `setWindowOpacity(0.3)` 之后 `windowOpacity()` **读回仍是 1.0**(Qt 对非顶层直接忽略),
#   抓父控件渲染出来的像素**逐字节不变**; 换 `QGraphicsOpacityEffect` 则真渲染(255→75)。
#   ⚠️ 顶层窗口那条路 `grab()` 看不见(它走合成器)⇒ **不能**靠抓帧给顶层窗口写判据。
# 所以扫的是**载体**这一"类", 不认某一种写法: `QPropertyAnimation(x, b"windowOpacity")`
# 与直调 `self.setWindowOpacity(...)` 都算 —— 仓里两处各占一种(桌宠曾是前者, toast 是后者)。
# 表的值 = **(处数, 理由)**: 理由要写清"这个载体确实是顶层窗口 ⇒ 真生效"。机器验不了
# 这句话, 只能靠"必须写"逼人给出处; 值不带理由的条目会被门禁打回。
_WINDOW_OPACITY_SITES = {
    ("src/gui/toast.py", "ToastWidget", "_fade_tick"): (
        1, "ToastWidget 是真·顶层窗口(toast.py:53 `FramelessWindowHint | Qt.Tool |"
           " WindowStaysOnTopHint` + WA_TranslucentBackground)⇒ setWindowOpacity 真生效, "
           "不是子控件那种静默空转。它是 QTimer 一拍拍改不透明度(30ms×15 拍 ≈450ms), "
           "属**淡出** —— spec §3.5 没给淡入淡出设上界, 只给位置滑入设了。"),
    # 2026-11-12 桌宠气泡: `PetBubble` 也是**真·顶层窗口**(pet_bubble.py:39-42
    # `FramelessWindowHint | WindowStaysOnTopHint | Tool | WindowTransparentForInput`
    # + WA_TranslucentBackground), 所以两处 setWindowOpacity 都真生效。
    # 它画在桌宠旁边、独立于主窗, 不能挂进主窗的 opacity —— 必须自己是一个窗口。
    ("src/gui/pet_bubble.py", "PetBubble", "__init__"): (
        1, "PetBubble 是顶层气泡窗口(见上), 构造时先归零再淡入"),
    ("src/gui/pet_bubble.py", "PetBubble", "say"): (
        1, "同上: 每次说话重新拉起淡入动画, 起点取当前 windowOpacity"),
}


def _window_opacity_sites(root=None):
    """扫 src/ 全树 → {(相对路径, 类名, 函数名): 处数}"""
    import ast as _ast
    root = root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    found = {}

    def bump(rel, cls, fn):
        found[(rel, cls, fn)] = found.get((rel, cls, fn), 0) + 1

    def walk(node, rel, cls, fn):
        for child in _ast.iter_child_nodes(node):
            cls2 = child.name if isinstance(child, _ast.ClassDef) else cls
            if isinstance(child, _ast.Call):
                called = getattr(child.func, "id", None) or getattr(child.func, "attr", None)
                prop = child.args[1] if len(child.args) >= 2 else None
                if called == "QPropertyAnimation" \
                        and isinstance(prop, _ast.Constant) and isinstance(prop.value, bytes) \
                        and prop.value.decode() == "windowOpacity":
                    bump(rel, cls2, fn)
                elif called == "setWindowOpacity":
                    # 直调那条路(拿 QTimer 一拍拍地改不透明度): 载体一模一样, 只认
                    # QPropertyAnimation 形态就会把它整条漏掉 —— 而那正是本门禁
                    # 声明的"类"。仓里 toast 就是这一种。
                    bump(rel, cls2, fn)
            if isinstance(child, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                walk(child, rel, cls2, child.name)
            else:
                walk(child, rel, cls2, fn)

    for dirpath, _dirs, files in os.walk(os.path.join(root, "src")):
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            path = os.path.join(dirpath, fname)
            rel = os.path.relpath(path, root).replace("\\", "/")
            with open(path, encoding="utf-8-sig") as fh:
                tree = _ast.parse(fh.read())
            walk(tree, rel, "", "")       # 逐函数记账, 便于写清是哪一处
    return found


def test_no_window_opacity_animation_goes_unregistered():
    """动画**载体**关类门禁: `windowOpacity` 只对顶层窗口有效, 对子控件静默空转

    ★ 这个缺陷在本仓真发生过(2026-09-15): `chibi_pet.py` 的 `_fade_in`/`_fade_out`
    拿 `QPropertyAnimation(self, b"windowOpacity")` 给一只**入布局的 QLabel** 做淡入淡出。
    两重坏: ①子控件上根本不渲染; ②第一参是 **target 不是 parent** ⇒ 那个局部变量出
    函数即被 GC, `finished` 永不触发 ⇒ **连 `hide()` 都没跑过**(桌宠出现后再不消失)。
    已经把载体换成 `QGraphicsOpacityEffect`(见 `chibi_pet._start_fade`)。
    """
    found = _window_opacity_sites()
    expected = {k: v[0] for k, v in _WINDOW_OPACITY_SITES.items()}
    no_reason = sorted(k for k, v in _WINDOW_OPACITY_SITES.items()
                       if len(v) != 2 or not isinstance(v[1], str) or len(v[1]) < 20)
    assert not no_reason, (
        "登记表里这些条目没写理由 —— 这张表要回答的是「这个载体凭什么是顶层窗口」"
        "(机器验不了那句话, 只能靠必须写来逼人给出处):\n  " + "\n  ".join(map(str, no_reason)))
    assert found == expected, (
        "windowOpacity 的登记表对不上了:\n"
        f"  代码里有、表里没有: {sorted(set(found) - set(expected))}\n"
        f"  表里有、代码里没有: {sorted(set(expected) - set(found))}\n"
        "  (处数对不上也算)  子控件上的 windowOpacity **静默空转**(实测连属性都写不进去, "
        "抓父控件渲染的像素逐字节不变) ⇒ 改用 QGraphicsOpacityEffect(见 "
        "chibi_pet._start_fade); 确实是顶层窗口要用的, 逐条登记进 _WINDOW_OPACITY_SITES "
        "并把「它为什么是顶层窗口」写进理由。")


def test_window_opacity_scanner_has_discrimination(tmp_path):
    """门禁自身的哨: **两种**载体写法都要被抓到(否则哪天扫描器失明, 门禁静默变绿)

    只钉 `QPropertyAnimation(x, b"windowOpacity")` 一种的话, 换成 QTimer 直调
    `setWindowOpacity` 就能整条溜过去 —— 而载体属性一模一样, 那正是本门禁要拦的类。
    """
    pkg = tmp_path / "src" / "gui"
    pkg.mkdir(parents=True)
    (pkg / "planted.py").write_text(
        "from PyQt6.QtCore import QPropertyAnimation\n"
        "\n"
        "\n"
        "class Planted:\n"
        "    def fade(self):\n"
        "        a = QPropertyAnimation(self, b'windowOpacity')\n"
        "        a.start()\n"
        "\n"
        "    def tick(self):\n"
        "        self.setWindowOpacity(0.5)\n",
        encoding="utf-8")
    assert _window_opacity_sites(str(tmp_path)) == {
        ("src/gui/planted.py", "Planted", "fade"): 1,
        ("src/gui/planted.py", "Planted", "tick"): 1,
    }


# ══════════════════════════════════════════════════════════════
#  设置面板「角色管理」页(P4 登记项) —— 那一页从前是只空框
# ══════════════════════════════════════════════════════════════
# 缺陷: settings_panel._make_persona_page 建了一只 self._persona_list(QListWidget),
# **全仓没有任何一处往里加过项** —— 页面上写着"选择你的AI伙伴，点击可切换当前使用的
# AI人设", 画面上却永远是个空框。
#
# 口径(三条):
#   · 卡片**只有一个来源**: MainWindow._make_persona_card(抽屉与设置页共用);
#   · 填充**只有一份**: MainWindow._fill_persona_cards(两个面各调一次);
#   · 高亮挂在 `_update_persona_ui`(**唯一漏斗**)上 —— 不论切换从哪儿发起
#     (抽屉卡片 / 设置页卡片 / Ctrl+1..4 / Ctrl+P 开抽屉再点 / 历史里点一条旧会话),
#     设置页的高亮都跟着走。
# 断言读的是**卡片自己画出来的那个像素**(左色条: 选中 = 角色色实心条, 未选中 =
# 透明 → 透出面板底), 不是"内部变量说了什么"。

# 两个读数门槛(标定口径: `_color_distance` 是 RGB 差的**平方和**, 满量程 195075):
#   · 亮/暗之间 = 角色色条(如 #ffaa00)对页面底(#1b1f25) —— 实测 7.2万~8.7万;
#   · "暗 vs 暗"只差面板六边形纹理(alpha 6)与取样行的位置 —— 实测 < 75;
#   · 跨主题(深 #221840 / 浅 #ffffff)实测 13.9万。
# 取 2000 / 300 两档, 两边都留了数量级的余量。
_LIT = 2000       # 色条"亮起来/熄下去"、或卡片换主题色 的最小差
_DIM = 300        # "同一层底"允许的最大差


def _settings_persona_page(win, app):
    """展开设置面板 → 切到角色页 → 渲染一帧(未布局时 mapTo 给的是陈旧坐标)"""
    _realize(win, app)
    win.settings_panel.slide_in(win.rect())
    _pump(app, 400)                          # 滑入动画 300ms
    win.settings_panel.switch_to_page(1)     # 「角色」页(与左侧导航同一索引)
    app.processEvents()
    win.settings_panel.grab()


def _settings_cards(win):
    """设置页上的角色卡(布局序 == persona_manager 列表序; 末尾那项是 addStretch)"""
    lay = win.settings_panel.persona_cards_layout
    return [lay.itemAt(i).widget() for i in range(lay.count() - 1)]


def _card_bar_color(card, panel):
    """卡片左侧色条的像素 —— 选中 = 角色色实心条, 未选中 = 透明(透出面板底)"""
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    bar = card.layout().itemAt(0).widget()
    assert bar is not None and bar.height() > 0, \
        "卡片左色条没有几何 —— 角色页没布局(前置: 页面没真的展开/切过去?)"
    pt = bar.mapTo(panel, QPoint(1, bar.height() // 2))
    img = panel.grab().toImage()
    return QColor(img.pixel(pt.x(), pt.y()))


def test_settings_persona_page_lists_every_persona(main_window, qapp):
    """结构: 设置页的卡片数 == persona_manager **现取**的条数(不写死 4)

    变异: 把设置页的填充去掉(回到空框) → 这里红, 下面的点击/高亮也红。
    """
    _settings_persona_page(main_window, qapp)
    personas = main_window.persona_manager.get_all_personas()
    cards = _settings_cards(main_window)
    assert len(cards) == len(personas), \
        f"设置面板「角色管理」页有 {len(cards)} 张卡, 角色列表有 {len(personas)} 个" \
        f"(现取 —— 不写死 4)"
    # 不是空框: 每张卡都得真的占位(有几何), 且都排在页面里面
    page = main_window.settings_panel._stack.widget(1)
    for i, card in enumerate(cards):
        assert card.height() > 0 and card.width() > 0, f"第 {i} 张卡没有几何"
        assert card.mapTo(page, card.rect().topLeft()).y() >= 0, f"第 {i} 张卡排到了页面外"


def test_settings_persona_page_does_not_show_the_palette_fallback(main_window, qapp):
    """页面底 = 面板自己的表面色 —— 不得露出 Qt 调色板兜底的 Window 色

    实测踩到的坑(与本用例同批): QScrollArea.setWidget() 会给内容控件**打开**
    autoFillBackground, 于是那块按调色板 Window 色(#efefef, 与模式无关)铺满 ——
    未选中卡片的色条是透明的, 那条 4px 宽的列与卡片间隙就露成一道道浅色带(深色档
    下极显眼)。这与 P3A-5 的抽屉视口是同一个病(smoke 里那条
    test_drawer_viewport_paints_the_contract_not_the_palette_base 的口径)。

    读法是**对照**读法: 取未选中卡的透明色条列, 与同一行上滚动区**外侧**的页边距
    像素比 —— 两处都应当透出同一层表面。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QApplication

    _settings_persona_page(main_window, qapp)
    panel = main_window.settings_panel
    personas = main_window.persona_manager.get_all_personas()
    cards = _settings_cards(main_window)
    names = [p.name for p in personas]
    cur_i = names.index(main_window.chat_manager.current_session.persona_id)
    dim_i = next(i for i in range(len(names)) if i != cur_i)

    bar = cards[dim_i].layout().itemAt(0).widget()
    assert bar.height() > 0, "前置: 页面没布局"
    pt = bar.mapTo(panel, QPoint(1, bar.height() // 2))
    img = panel.grab().toImage()
    got = QColor(img.pixel(pt.x(), pt.y()))
    ref = QColor(img.pixel(pt.x() - 8, pt.y()))     # 同一行, 16px 页边距里

    fallback = QApplication.palette().window().color().name()
    assert got.name() != fallback, \
        f"未选中卡的透明色条列露出了 Qt 调色板的兜底色 {fallback}(内容控件没关掉 " \
        f"autoFillBackground)"
    assert _color_distance(got, ref) < _DIM, \
        f"色条列({got.name()})与同一行的页面底({ref.name()})不是同一层 —— " \
        f"卡片之间的缝隙会露成另一种底色"


def test_settings_persona_cards_follow_the_theme(main_window, qapp):
    """切主题后设置页的卡片必须按新主题重灌 —— 面板是常驻的, 不像抽屉那样被拆掉

    卡片整张(底/描边)是按构造那一刻的旧 Theme 烘死的(见 _make_persona_card), 而
    settings_panel 在 _propagate_theme 里只走 apply_theme()(契约重下发), **内联**
    的那几色不会跟着变 —— 不重灌的话切到浅色档后, 那几行卡片还是深色底。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    from src.gui import styles

    _settings_persona_page(main_window, qapp)
    panel = main_window.settings_panel
    names = [p.name for p in main_window.persona_manager.get_all_personas()]
    cur_i = names.index(main_window.chat_manager.current_session.persona_id)
    dim_i = next(i for i in range(len(names)) if i != cur_i)

    def body_px():
        """未选中卡的**卡片主体**像素(取右下角内侧, 避开头像/文字)"""
        cards = _settings_cards(main_window)
        frame = cards[dim_i].layout().itemAt(1).widget()
        pt = frame.mapTo(panel, QPoint(frame.width() - 6, frame.height() - 6))
        return QColor(panel.grab().toImage().pixel(pt.x(), pt.y()))

    dark = body_px()
    try:
        main_window._on_theme_switch("day")
        qapp.processEvents()
        light = body_px()
        want = styles.resolved_tokens()["bg_card"]
        assert _color_distance(dark, light) > _LIT, \
            f"切浅色档后卡片底没变({dark.name()} → {light.name()}) —— 卡片没重灌"
        assert _same_color(light.name(), want), \
            f"浅色档的卡片底 {light.name()} != 该档的卡片色 {want}"
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        qapp.processEvents()


def test_settings_persona_card_click_switches_and_moves_the_highlight(main_window, qapp):
    """设置页点第 N 张卡 → 真切角色 + 高亮只留在那张卡上(旧卡取消高亮)

    点的是卡片自己(压它身上的 mousePressEvent, 与角色抽屉同一个落点), 不是直接调
    `_on_persona_card_clicked` —— 接线断了要能红。切换是异步的(100ms 淡出 → 落库 →
    180ms 淡入), 所以要跑事件循环, 且**刷新会重建卡片**: 旧引用已 deleteLater, 重新
    取一遍布局里的卡(不是拿旧对象读)。
    """
    _settings_persona_page(main_window, qapp)
    personas = main_window.persona_manager.get_all_personas()
    names = [p.name for p in personas]
    assert len(names) >= 3, "前置: 至少三个角色(要挑出 当前 / 目标 / 旁观 三张卡)"
    cards = _settings_cards(main_window)
    assert len(cards) == len(names), "前置: 设置页没填上(见上一条用例)"

    cm = main_window.chat_manager
    page = main_window.settings_panel
    old_i = names.index(cm.current_session.persona_id)
    target_i = next(i for i, n in enumerate(names) if i != old_i)
    other_i = next(i for i in range(len(names)) if i not in (target_i, old_i))

    before = {i: _card_bar_color(cards[i], page) for i in (target_i, old_i, other_i)}

    _click(cards[target_i], qapp)          # 真的按下去(卡片自己的 mousePressEvent)
    assert cm.current_session.persona_id == names[old_i], \
        "前置: 切换是异步的(等淡出走完)"
    _pump(qapp, 800)                       # 100ms 淡出 + 180ms 淡入 + 余量
    assert cm.current_session.persona_id == names[target_i], \
        "点设置页里的角色卡没切角色"

    cards = _settings_cards(main_window)   # 刷新重建过, 旧引用不能再用
    after = {i: _card_bar_color(cards[i], page) for i in (target_i, old_i, other_i)}

    assert _color_distance(after[target_i], before[target_i]) > _LIT, \
        f"第 {target_i} 张卡没亮起来({before[target_i].name()} → " \
        f"{after[target_i].name()})"
    assert _color_distance(after[old_i], before[old_i]) > _LIT, \
        f"旧角色({names[old_i]})的卡没取消高亮({before[old_i].name()} → " \
        f"{after[old_i].name()})"
    for i in (old_i, other_i):             # 高亮**只**在新卡上
        assert _color_distance(after[target_i], after[i]) > _LIT, \
            f"高亮不止在新卡上: 卡 {target_i} {after[target_i].name()} 与卡 {i} " \
            f"{after[i].name()} 几乎同色"
    assert _color_distance(after[old_i], after[other_i]) < _DIM, \
        f"两张未选中的卡读数不该差这么多: {after[old_i].name()} vs " \
        f"{after[other_i].name()}(旧卡没真的回到未选中态)"


def test_settings_highlight_follows_a_switch_from_elsewhere(main_window, qapp):
    """从**别处**换角色(Ctrl+1..4 那条既有路), 设置页的高亮也必须跟上

    变异: 只在构造时"填充过一次"而不挂到刷新点上 → 设置页永远停在上一个角色上
    → 这里红(两个方向各断一次: 新卡没亮 + 旧卡没熄)。
    """
    _settings_persona_page(main_window, qapp)
    personas = main_window.persona_manager.get_all_personas()
    names = [p.name for p in personas]
    cm = main_window.chat_manager
    page = main_window.settings_panel
    old_i = names.index(cm.current_session.persona_id)
    target_i = next(i for i, n in enumerate(names) if i != old_i)

    cards = _settings_cards(main_window)
    assert len(cards) == len(names), "前置: 设置页没填上(见结构用例)"
    before = {i: _card_bar_color(cards[i], page) for i in (old_i, target_i)}

    # Ctrl+1..4 的那条路(快捷键表直接指到它); 它内部落到 _on_persona_card_clicked
    main_window._switch_persona_by_index(target_i)
    _pump(qapp, 800)
    assert cm.current_session.persona_id == names[target_i], \
        "前置: 别处的切换没生效(本用例就无从谈起)"

    cards = _settings_cards(main_window)
    after = {i: _card_bar_color(cards[i], page) for i in (old_i, target_i)}
    assert _color_distance(after[target_i], before[target_i]) > _LIT, \
        f"从别处切到 {names[target_i]} 后, 设置页那张卡没亮({before[target_i].name()}" \
        f" → {after[target_i].name()})"
    assert _color_distance(after[old_i], before[old_i]) > _LIT, \
        f"从别处切走后, 设置页还停在旧角色 {names[old_i]} 的高亮上"


def test_persona_cards_have_one_builder(main_window, qapp, monkeypatch):
    """角色卡片只有**一个**构造器: 抽屉与设置页共用 _make_persona_card

    立论: 本仓对"两个来源"零容忍 —— 设置页若自己再写一套卡片构造, 两处的卡(头像/
    角色色/选中态)就会各自漂移。这里数的是**构造器的调用次数**: 唯一漏斗刷一轮,
    应当给两处卡片面各灌一轮 = 2 × 角色数; 谁再写第二份构造器, 这个数就对不上
    (那一轮不走 `_make_persona_card`), "设置页根本没填"同样对不上。

    抽屉那一面要先开一次 —— 内容面是开抽屉那一刻才建的(`_persona_list_layout`),
    且抽屉开着时唯一漏斗会重开它(内容按角色烘死, 不重开就跟不上), 于是两处各一轮。
    """
    seen = []
    real = type(main_window)._make_persona_card

    def spy(self, name, is_active):
        seen.append((name, is_active))
        return real(self, name, is_active)

    monkeypatch.setattr(type(main_window), "_make_persona_card", spy)
    personas = main_window.persona_manager.get_all_personas()
    cur = main_window.chat_manager.current_session.persona_id

    main_window._show_persona_panel()        # 抽屉那一面(内容面 + 卡片)
    _pump(qapp, 400)
    assert getattr(main_window, "_persona_drawer", None) is not None, "前置: 抽屉没开"

    seen.clear()
    main_window._update_persona_ui(cur)      # 切角色路径的权威刷新函数(唯一漏斗)
    assert len(seen) == 2 * len(personas), \
        f"一次刷新应为两处卡片面各构造一轮 = 2 × {len(personas)} 张, 实测 {len(seen)}" \
        f"(少了 = 有一处没走同一个构造器 / 没被刷新)"
    assert [n for n, is_active in seen if is_active] == [cur, cur], \
        f"两处卡片面各应恰好把当前角色({cur})标成选中态一次, 实测 {seen}"


def test_ctrl_h_opens_the_history_drawer(main_window, qapp):
    """Ctrl+H 必须真的打开历史抽屉

    QAbstractButton.toggle() 只发 toggled 不发 clicked —— 旧写法按下去按钮变勾选,
    但抽屉根本没建、图标还是 inactive 那份(_reset_nav_except 没跑)。P3A-3 修过的
    Ctrl+P 是同一个坑。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    _realize(main_window, qapp)
    QTest.keyClick(main_window, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    _pump(qapp, 400)

    d = getattr(main_window, "_history_drawer", None)
    assert d is not None, "Ctrl+H 没打开历史抽屉(按键只把按钮 toggle 了一下)"
    assert d.is_open and d.content.isVisible()
    assert main_window._nav_buttons["history"].isChecked()


def test_resize_relayouts_drawers_and_updates_mode(main_window, qapp):
    """窗口缩放必须重排开着的抽屉 + 更新断点档位

    审查变异实测: 挖掉 resizeEvent 里的 d.relayout(...), 全量仍全绿 —— 该路径零覆盖。
    遮罩不跟着铺满时, 新露出的那块点下去落到 chat_view, "点空白关抽屉"就失效了。
    """
    from src.gui.layout_breakpoints import layout_mode

    _realize(main_window, qapp)
    main_window._on_nav_data(None)
    _pump(qapp, 400)
    d = main_window._data_drawer
    left, top = _anchors(main_window)
    assert d.backdrop.x() == left, "开抽屉时遮罩左缘就没跟内容面同一口径"

    for w, h in ((1000, 700), (1500, 900)):
        main_window.resize(w, h)
        _pump(qapp, 200)
        left, top = _anchors(main_window)
        assert d.content.height() == main_window.height() - top, \
            f"{main_window.width()}x{main_window.height()} 后抽屉高度没跟着窗口"
        assert d.content.x() == left
        assert d.backdrop.x() == left and d.backdrop.width() == main_window.width() - left, \
            "遮罩没铺满窗口 —— 新露出的那块点不进去, 点空白关不掉抽屉"
        assert main_window._layout_mode == layout_mode(main_window.width())

    assert layout_mode(1000) == "mid" and layout_mode(1500) == "wide"   # 档位真换过


def test_resize_drives_the_tool_breakpoints_and_the_pet_key(main_window, qapp):
    """主窗口 resizeEvent 必须把宽度档位**转达**给输入行工具组 + 宠物键真开合浮层

    P3C-4 的转达点就在 resizeEvent(取宽度 → 问档位 → 转达), 而工具组自己**不**监听
    自己的 resize —— 所以"档位算对了但没转达"是这条路径上最可能的断法(chat_view
    侧的门禁只查 _relayout_tools 的行为, 查不出"没人调它")。

    窄档这里要先把下界清掉: init_ui 的 setMinimumSize(900, 600) 让真实窗口**拖不到
    800 以下**, 800 断点在交付形态下不可达(已登记 —— 要么降下界要么把断点抬到
    900, 属 spec 口径变更, 本轮不动) —— 靠 setFixedWidth(700) 才造得出。
    """
    from src.gui import layout_breakpoints as lb

    cv = main_window.chat_view
    # **构造期**这一发必须在 show 之前就生效: 隐藏窗口收不到 resizeEvent(Qt 探针实测:
    # processEvents 与 sendPostedEvents 都不投递, show() 才投一次) —— 所以这条只能
    # 在 _realize() **之前**断, show 之后再断就分不清"__init__ 转达过"与"resizeEvent
    # 兜的底"了。变异: 拿掉 main_window.__init__ 里那行 _relayout_tools → 这里红。
    assert cv._tools_mode == main_window._layout_mode, \
        (f"构造期没把档位转达给工具组(_tools_mode={cv._tools_mode!r}, "
         f"档位={main_window._layout_mode!r}) —— 别指望 show 之后的 resizeEvent 兜底")

    _realize(main_window, qapp)

    def shown():
        # isHidden() 而不是 isVisible(): 这里断的是"档位把哪些键显示出来了"
        return {k for k, w in cv._tool_buttons.items() if not w.isHidden()}

    assert set(cv._tool_buttons) == {"mic", "call", "game", "pet", "more", "send"}, \
        f"工具键表变了: {sorted(cv._tool_buttons)}"
    assert cv.pet_btn.isChecked() and main_window.pet_overlay.isVisible(), \
        "启动态: 宠物键与浮层的可见性必须一致, 否则第一次点击是个空点"
    for width, height, mode in ((1500, 900, lb.MODE_WIDE), (1000, 700, lb.MODE_MID)):
        main_window.resize(width, height)
        _pump(qapp, 100)
        assert main_window._layout_mode == mode, f"{width}px 的档位算错了"
        assert shown() == set(lb.visible_input_tools(mode)), \
            f"{width}px: 窗口缩放没转达到工具组({sorted(shown())})"
    # 用 setFixedWidth 而不是 setMinimumSize(0,0): 显式下界为 0 时, Qt 仍会
    # 取布局的最小尺寸(qSmartMinSize 回落 minimumSizeHint)。页眉「现在」那格
    # 是 life_simulator 随机挑的生活状态, 文字一长(实测 27 字)就把布局最小宽
    # 顶到 806, 把 700 夹回去、档位停在 mid —— 那是随机内容带来的假红。
    # 定宽只影响本用例, 不改产品的最小窗宽(交付形态仍是 900, 窄档不可达)。
    main_window.setFixedWidth(700)
    main_window.resize(700, 600)
    _pump(qapp, 100)
    assert main_window._layout_mode == lb.MODE_NARROW
    assert shown() == {"mic", "send"}, f"窄档没收工具组: {sorted(shown())}"

    # 宠物键 = 桌宠第一个双向入口(右键菜单里只有"隐藏")
    cv.pet_btn.setChecked(False)
    assert not main_window.pet_overlay.isVisible(), "宠物键关不掉浮层"
    cv.pet_btn.setChecked(True)
    assert main_window.pet_overlay.isVisible(), "宠物键打不开浮层"


def test_rail_has_one_divider_and_a_styled_more_menu(main_window):
    """Rail 右缘的分隔线由 #GlassRail 的 border-right 提供, 不能再插一条 QFrame

    旧 sidebar_divider 取色自旧 Theme(theme().divider), 与 #GlassRail 的
    border-right 叠成双线。⋯ 菜单也必须下发样式, 否则浅色模式下脱离配色
    (chat_view / history_panel / tray 三处的菜单都会 setStyleSheet(get_menu_style()))。

    v3(2026-11-01)「台面」再改判据: NeonDivider 与手动几何一起退场, content 现在
    挂标准 QHBoxLayout、rail 是它的第一个直接子项 —— 旧判据"content 不许挂布局"
    是把 v2 的实现细节当成了规格。现在守三件事:
      ① rail 右缘**真有**一条 1px 线, 且取令牌 border_soft(像素口径: 契约没下发
        就整条消失, 同色的 bg_container 与 cabin 之间没有别的东西替你分层);
      ② content 的直接子件里没有 QFrame(旧分隔线的类) —— 双线回来立刻红;
      ③ ⋯ 菜单仍下发样式。
    """
    from PyQt6.QtWidgets import QFrame, QHBoxLayout

    from src.gui import styles
    from src.gui.styles import get_menu_style

    content = main_window._sidebar.parentWidget()
    lay = content.layout()
    assert isinstance(lay, QHBoxLayout), \
        f"v3 的 content 必须挂 QHBoxLayout(标准布局), 实测 {lay!r}"
    assert lay.itemAt(0).widget() is main_window._sidebar, \
        "rail 不是 content 布局的第一项 —— 左缘不再贴窗"
    for w in content.children():
        if isinstance(w, QFrame):
            raise AssertionError("内容区出现了 QFrame —— 双分隔线回来了")

    tok = styles.resolved_tokens()
    rail = main_window._sidebar
    img = rail.grab().toImage()
    edge = img.pixelColor(rail.width() - 1, img.height() // 2).name()
    assert _same_color(edge, tok["border_soft"]), \
        f"rail 右缘分隔线没画出来(取到 {edge}, 期望 border_soft {tok['border_soft']}) —— " \
        f"#GlassRail 的 border-right 被谁压掉了"

    assert main_window._rail_more.menu().styleSheet() == get_menu_style(), \
        "⋯ 菜单没有下发样式(浅色模式下会脱离配色)"


# ══════════════════════════════════════════════════════════════
#  P3A-5: 记忆视图接进图标栏 + 内容面走 #GlassDrawerSurface 契约
# ══════════════════════════════════════════════════════════════


def test_memory_view_builds_and_uses_tokens(qapp, tmp_path, monkeypatch):
    """记忆视图可构建, 且不再引用旧 COLORS 硬编码色(它此前从未被实例化过)"""
    import re
    _sandbox_memory_dir(monkeypatch, tmp_path)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "src", "gui", "memory_view.py"), encoding="utf-8").read()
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
    v.deleteLater()


def test_memory_key_opens_the_workbench_without_a_covering_drawer(main_window, qapp):
    """记忆键必须真的开记忆抽屉, 且与历史/设置互斥

    P3A-4 质量审查实测: _on_nav_memory 当时是 pass —— 历史抽屉开着点"记忆",
    历史仍开着, 且 _nav_buttons 里 history 与 memory **同时 checked**
    (按钮自翻转, _reset_nav_except 没跑)。
    """
    _realize(main_window, qapp)
    main_window._on_nav_history(None)
    _pump(qapp, 400)
    assert main_window._history_drawer.is_open

    main_window._on_nav_memory(None)
    _pump(qapp, 400)
    d = getattr(main_window, "_memory_drawer", None)
    assert d is None or not d.is_open
    page = main_window._memory_page
    page.focus_directory()
    qapp.processEvents()
    search = page._search
    assert main_window.childAt(search.mapTo(main_window, search.rect().center())) is search
    assert not main_window._history_drawer.is_open, "开记忆时历史抽屉还开着"
    assert main_window._nav_buttons["memory"].isChecked()
    assert not main_window._nav_buttons["history"].isChecked(), \
        "历史键还勾着 —— 两个导航键同时 checked(_reset_nav_except 没跑)"

    # 反向: 开历史要把记忆收掉(两只是否互斥的另一半)
    main_window._on_nav_history(None)
    _pump(qapp, 400)
    assert not page.isVisible()

    # 设置面板开着时点记忆 —— 设置也要收(否则两块浮层叠在一起)
    main_window._on_nav_settings(None)
    _pump(qapp, 400)
    assert main_window.settings_panel.is_expanded, "前置: 设置面板没打开"
    main_window._on_nav_memory(None)
    _pump(qapp, 400)
    assert not main_window.settings_panel.is_expanded, "开记忆时设置面板还开着"


def test_memory_drawer_follows_the_persona(main_window, qapp):
    """记忆按角色存储 —— 切角色后开着的记忆抽屉要重取"""
    from src.gui import styles

    _realize(main_window, qapp)
    main_window._show_memory_drawer()
    _pump(qapp, 400)
    cur = main_window.chat_view._current_persona
    assert main_window._memory_view.persona_name == cur
    try:
        main_window._update_persona_ui("流萤")
        assert main_window._memory_view.persona_name == "流萤"
    finally:
        styles.set_persona_accent("silver_wolf")


def test_drawer_content_uses_the_glass_surface_contract(main_window):
    """四只抽屉的内容面必须走 #GlassDrawerSurface 契约(apply_glass), 不再各自内联

    P3A-4 起三条内容面各自内联 `QWidget#GlassDrawerSurface{{background:
    bg_gradient_start; border-right: ...}}`, 而 glass_decor 那条同名契约规则
    **送不到任何控件**(apply_glass 只下发给了 _sidebar 与设置面板) —— 契约有名、
    有规则、有断言, 但没有控件吃它。收口后内容面的底由契约给(不透明 overlay_bg +
    朝图标栏那侧的圆角)。
    """
    from src.gui import styles
    from src.gui.glass_decor import glass_qss

    styles.set_theme_mode("dark")
    t = styles.resolved_tokens()
    for attr, opener, _w in _DRAWERS:
        getattr(main_window, opener)(None)
        qss = getattr(main_window, attr).content.styleSheet()
        assert f"background: {t['overlay_bg']}" in qss, \
            f"{attr} 内容面的底不是契约的 overlay_bg"
        # 内容面的样式表必须**就是** apply_glass 下发的那一份(一字不差): 内联规则
        # 会整份盖掉契约(setStyleSheet 是替换不是合并), 而内联那份的底是
        # 旧主题的 bg_gradient_start + 无圆角, 与契约值不同 —— 外观变更, 不是纯重构。
        # P3C-2: 字号随用户设置缩放(本机 config 默认 font_size=12), 期望值按同一个
        # 出口算 —— apply_glass 若不传 scale, 这里量到的是 13px 而期望是 12px, 仍红。
        from src.gui.design_tokens import DESIGN_BASE_PX
        assert qss == glass_qss(t, styles.get_base_font_size() / DESIGN_BASE_PX), \
            f"{attr} 内容面没走 apply_glass 的整份契约"


def test_drawer_refreshers_survive_a_disposed_drawer(main_window, qapp):
    """切主题 dispose() 掉抽屉后, 再调 _refresh_* 不得抛 RuntimeError

    P3A-4 质量审查实测: hasattr 守卫挡不住"死壳" —— 属性名还在, C++ 对象已删,
    一碰布局就 `RuntimeError: wrapped C/C++ object of type QVBoxLayout has been
    deleted`。当前 UI 手势不可达(卡片随内容一起被删), 但记忆抽屉的 refresher 是
    同一个陷阱 —— 必须用 sip.isdeleted / 控件是否还在做真守卫。
    """
    from PyQt6.QtCore import QEvent

    refreshers = {"_persona_drawer": "_refresh_persona_list",
                  "_data_drawer": "_refresh_data_panel",
                  "_history_drawer": "_refresh_history_list",
                  "_memory_drawer": "_refresh_memory_view",
                  "_qq_drawer": "_refresh_qq_panel",
                  "_status_drawer": "_refresh_status_panel_qss"}
    for attr, opener, _w in _DRAWERS:
        getattr(main_window, opener)(None)
        assert getattr(main_window, attr, None) is not None, attr

        main_window._on_theme_switch("day")        # _propagate_theme 会 dispose 所有抽屉
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not hasattr(main_window, attr), f"{attr} 没被主题切换拆掉"

        getattr(main_window, refreshers[attr])()   # 旧实现: RuntimeError
        main_window._on_theme_switch("night")


def _drawer_viewport_probe(main_window, attr):
    """(滚动视口控件, 视口内部的取样点[内容面坐标系])

    取样点必须落在**视口内部**: P3A-5 上一轮的探针取的是内容面左下角 —— 那是布局
    的 16px 边距, 正好在视口之外, 于是"视口按调色板 Base 画成 #efefef"这个缺陷
    整个漏掉了(规格审查实测: 深色抽屉 82% 面积 #efefef, 正文对比度 1.04:1)。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QAbstractScrollArea

    content = getattr(main_window, attr).content
    scroll = content.findChild(QAbstractScrollArea, "GlassScroll") \
        or content.findChild(QAbstractScrollArea)
    assert scroll is not None, f"{attr} 里没有滚动区"
    vp = scroll.viewport()
    top_left = vp.mapTo(content, vp.rect().topLeft())
    return scroll, QPoint(top_left.x() + 4, top_left.y() + 4)


# 走 #GlassScroll 契约的抽屉(历史抽屉的滚动件是 QListWidget#historyList,
# 它自带的旧主题皮肤属 P4「历史视图新皮」, 本轮只钉"不是调色板 Base + 可读")
_VIEWPORT_CONTRACT_DRAWERS = ("_memory_drawer", "_persona_drawer", "_data_drawer")


def test_drawer_viewport_paints_the_contract_not_the_palette_base(main_window, qapp):
    """抽屉滚动视口必须是契约底(overlay_bg)且正文可读 —— 不得露出调色板兜底色

    规格审查实测(深色): 记忆抽屉 82% 面积是 #efefef, 文字 #e6edf3 → 对比度 1.04:1,
    卡片标题/事实列表/提示全糊在一起(浅色版 13.1:1)。根因: QAbstractScrollArea 让
    viewport 按**调色板 Window 色**绘制(P3A-6 复核: 兜底值是 Window 不是 Base, 与
    深浅档无关), 而 QSS 的 background 必须写在**滚动区自己**身上 —— QStyleSheetStyle
    会把它传导给视口。所以契约给 #GlassScroll 补背景规则, persona/data 的滚动区
    也从"内联旧主题 #1a1035"改成认领 #GlassScroll。
    (函数名里的 palette_base 是 P3A-5 的旧叫法, 保留以免改名增加无谓 churn。)
    """
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QApplication
    from src.gui import styles
    from src.gui.design_tokens import contrast_ratio

    _realize(main_window, qapp)
    problems = []
    # 视口的**兜底色** = 应用调色板的 Window 色(实测 #efefef), 在运行时取而不是
    # 写死字面量 —— 字面量绑死在"当前调色板默认值"上, 将来调色板被主题化(或换
    # 平台样式)后门禁会静默失效。
    # 注意不能换成 viewport.palette().window(): QStyleSheetStyle 会把滚动区的 QSS
    # background 同步进视口调色板(实测 historyList 的 palette.window() 就是它自己
    # 画的那个 #1a1035), 那样比对恒真, 这道门禁就废了。
    default_bg = QApplication.palette().window().color().name()
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            t = styles.resolved_tokens()
            for attr, opener, _w in _DRAWERS:
                getattr(main_window, opener)(None)
                _pump(qapp, 400)
                d = getattr(main_window, attr)
                scroll, pt = _drawer_viewport_probe(main_window, attr)
                got = QColor(d.content.grab().toImage().pixel(pt.x(), pt.y())).name()

                if got == default_bg:
                    problems.append(f"{attr}/{mode} 视口露出 Qt 调色板 Window 兜底色({got})")
                if attr in _VIEWPORT_CONTRACT_DRAWERS:
                    # 换成令牌层的那三个滚动区: 底必须**是**契约的 overlay_bg, 且
                    # 正文(令牌 text_primary)在它上面可读。历史抽屉的滚动件还是旧
                    # 主题皮肤(P4「历史视图新皮」才换), 拿令牌正文色去比会得到假红,
                    # 对它只钉"不露调色板 Base"。
                    if scroll.objectName() != "GlassScroll":
                        problems.append(f"{attr}/{mode} 滚动区没认领 #GlassScroll(内联旧主题底)")
                    elif not _same_color(got, t["overlay_bg"]):
                        problems.append(
                            f"{attr}/{mode} 视口底 {got} != 契约 overlay_bg({t['overlay_bg']})")
                    elif contrast_ratio(t["text_primary"], got) < 3.0:
                        problems.append(
                            f"{attr}/{mode} 视口底 {got} 与正文 {t['text_primary']} "
                            f"对比度 {contrast_ratio(t['text_primary'], got):.2f} < 3.0")
    finally:
        styles.set_theme_mode("dark")
    assert not problems, "抽屉滚动视口缺陷: " + "; ".join(problems)


def test_memory_refresher_actually_rereads_the_persona(main_window, qapp, tmp_path):
    """_refresh_memory_view 必须真的**重取数据** —— 只改名不重取的实现也得变红

    守卫(死壳)已被 test_drawer_refreshers_survive_a_disposed_drawer 钉住。
    只钉 persona_name 是不够的: 把 refresher 实现成"只写 self.persona_name 不重取"
    (或视图的 refresh 只改字段不重建)时 `persona_name == "流萤"` 照样成立 —— 实测
    该变异在旧断言下全绿。所以这里在新角色的沙箱记忆文件里放一份**可辨别**的内容,
    断言刷新后视图里真的出现它(视图真的重读了那个角色的记忆文件)。
    """
    import json
    from PyQt6.QtWidgets import QLabel

    marker = "砂箱事实-7f3a"
    mem = tmp_path / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    # 记忆按角色分文件(memory_service._path → <dir>/<角色>.json), 沙箱目录由
    # main_window fixture 指到 tmp_path/memories —— 只可能从这份文件读出来
    (mem / "流萤.json").write_text(json.dumps({
        "persona": "流萤", "bond": 42, "total_exchanges": 7,
        "facts": [{"text": marker, "count": 3}],
    }, ensure_ascii=False), encoding="utf-8")

    _realize(main_window, qapp)
    main_window._show_memory_drawer()
    _pump(qapp, 400)
    view = main_window._memory_view
    assert not any(marker in lbl.text() for lbl in view.findChildren(QLabel)), \
        "前置: 新角色的沙箱记忆还没被读进来"

    main_window.chat_view._current_persona = "流萤"
    main_window._refresh_memory_view()
    assert view.persona_name == "流萤", \
        "refresher 没重取记忆(函数体是 pass 也能过)"
    assert any(marker in lbl.text() for lbl in view.findChildren(QLabel)), \
        "refresher 只改了角色名, 没重读新角色的记忆文件(视图里看不到那份内容)"


# ══════════════════════════════════════════════════════════════
#  P3A-6 收口: 阶段整合终审的五项必修
# ══════════════════════════════════════════════════════════════

def _label_ink(widget, role):
    """控件某个色角色的**最终下发值** —— 取调色板而不是字形像素

    QSS 的 `color` 会被 QStyleSheetStyle 写进控件的调色板(QPushButton →
    ButtonText, QLabel → WindowText), 取它既能拿到"真的落到控件上"的值, 又与
    字体渲染无关(本机 ff 平台的字形像素受抗锯齿影响, 纯墨像素可能只有几个)。
    """
    from PyQt6.QtGui import QPalette
    pal = {QPalette.ColorRole.ButtonText: QPalette.ColorRole.ButtonText,
           QPalette.ColorRole.WindowText: QPalette.ColorRole.WindowText}[role]
    return widget.palette().color(pal).name()


def _face_under(win, widget, img, inset=3):
    """控件矩形里出现最多的颜色 = **合成后**的真实底色

    控件自己的 grab() 只有字形不透明(Rail 项的背景是 transparent), 拿不到底;
    必须从整窗合成图上取 —— 深色档 Rail 的底是半透明白纱叠在窗口渐变上
    (rgba(255,255,255,0.06) 叠出来是 #292143), 不是任何单个令牌值。
    """
    import collections
    from PyQt6.QtCore import QPoint
    r = widget.geometry()
    # 必须 mapTo(win, QPoint(0,0)) —— geometry() 是**父坐标**下的矩形, 拿它当
    # 控件局部坐标去 mapTo 会把偏移算两遍(实测落到窗口外, 取回一个无效像素色,
    # 让门禁以"另一个颜色"变红而不是因为真缺陷)。
    tl = widget.mapTo(win, QPoint(0, 0))
    assert 0 <= tl.x() and 0 <= tl.y() and \
        tl.x() + r.width() <= win.width() and tl.y() + r.height() <= win.height(), \
        f"{widget.toolTip()!r} 的矩形 {tl.x()},{tl.y()} {r.width()}x{r.height()} 落在窗口外"
    box = collections.Counter()
    for y in range(tl.y() + inset, tl.y() + r.height() - inset):
        for x in range(tl.x() + inset, tl.x() + r.width() - inset):
            box[img.pixel(x, y)] += 1
    from PyQt6.QtGui import QColor
    return QColor(box.most_common(1)[0][0]).name()


def test_rail_text_is_readable_on_its_own_background(main_window, qapp):
    """Rail 上**带文字**的控件必须可读 —— #GlassRailItem 缺 color 时回落调色板黑

    P3A-6 终审实测(深色): 契约没有 color 规则, ⋯ 的文字回落到
    palette ButtonText = #000000, 而按钮底合成后是 #2b2344 → 1.43:1, 视觉 API
    独立确认"几乎看不见"。⋯ 是「数据仪表盘」与「新建会话」的**唯一入口**。
    三个导航键是纯图标无文字, 所以门禁必须至少命中一个带文字的控件, 否则它
    就是空跑的 —— ⋯ 的文字是 Rail 上唯一的文字。
    """
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QPushButton
    from src.gui import styles
    from src.gui.design_tokens import contrast_ratio

    _realize(main_window, qapp)
    hits = 0
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            main_window._refresh_rail()
            _pump(qapp, 60)
            for checked in (False, True):        # 勾选态的底是角色色光斑, 也要过
                main_window._rail_more.setChecked(checked)
                _pump(qapp, 60)
                img = main_window.grab().toImage()
                for btn in main_window._sidebar.findChildren(QPushButton):
                    if not btn.text():
                        continue
                    hits += 1
                    ink = _label_ink(btn, QPalette.ColorRole.ButtonText)
                    bg = _face_under(main_window, btn, img)
                    ratio = contrast_ratio(ink, bg)
                    assert ratio >= 3.0, \
                        f"{mode}/checked={checked} Rail 文字不可读: 墨 {ink} 底 {bg} " \
                        f"{ratio:.2f}:1 < 3.0(⋯ 的菜单是数据/新建会话的唯一入口)"
        assert hits, "Rail 上没有带文字的控件 —— 本门禁空跑了"
    finally:
        main_window._rail_more.setChecked(False)
        styles.set_theme_mode("dark")


def test_history_header_icons_are_drawn_at_their_display_size(main_window, qapp):
    """历史抽屉头部的图标必须"原生画多大就显示多大"

    P3A-6 终审实测: 图标按 22px 画(IconProvider.instance(22))却 setIconSize(18,18)
    —— 与 P3A-3 在 Rail 上修过的同类(24 画 / 20 显示, 描边变粗变糊)。实测原生 18
    显示 18 有 36 个纯墨像素, 原生 22 显示 18 则是 **0 个纯墨**(全被抗锯齿糊掉)。
    availableSizes() 查的是 QIcon 里实际装了哪个尺寸的位图, 显示层缩放骗不过它。
    """
    from PyQt6.QtWidgets import QPushButton

    _realize(main_window, qapp)
    main_window._on_nav_history(None)
    _pump(qapp, 400)
    content = main_window._history_drawer.content
    btns = [b for b in content.findChildren(QPushButton) if not b.icon().isNull()]
    assert len(btns) >= 2, f"历史抽屉头部的图标按钮少于 2 个: {len(btns)}"
    for b in btns:
        assert b.icon().availableSizes() == [b.iconSize()], \
            f"图标按钮 {b.toolTip()!r} 原生 {b.icon().availableSizes()} != " \
            f"显示 {b.iconSize()} —— 位图被缩放, 描边会糊"


def test_open_drawers_follow_the_theme(main_window, qapp):
    """抽屉标题色必须**随主题**重下发 —— v3 里它取 text_primary, 不再吃角色色

    v2 的判据是"切角色后标题色 == 新角色 primary"(抽屉标题当时染角色色)。v3
    「台面」把抽屉标题收回 text_primary, 取舍是明确的:
      · 抽屉是**中性容器**; 同一屏里 rail 选中态、数据卡左色条、输入行已经在承担
        角色色, 标题再染一次, 一只抽屉里会出现三处同色高饱和块;
      · 标题是"栏目名"(角色/数据/记忆), 它该跟**主题**变, 不该跟"现在聊谁"变。
    判据换成 v3 的真相, 同时仍守住旧病(色是构造期烘死的, 不重下发就停在旧档):
      ① 四只抽屉都认领 #GlassDrawerTitle(口径一致, 不靠各自内联表);
      ② 该档标题色 == 该档 text_primary;
      ③ 两档必须不同(dark != light), 否则"重下发"这件事根本没被守住。
    角色色跟随由 test_data_drawer_cards_use_the_token_accent 与 rail 选中态守。
    """
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QLabel

    from src.gui import styles

    _realize(main_window, qapp)
    seen = {}
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            t = styles.resolved_tokens()
            for attr, opener, _w in _DRAWERS:
                getattr(main_window, opener)(None)
                _pump(qapp, 400)
                assert getattr(main_window, attr).is_open, f"前置: {attr} 没开"
                lbl = getattr(main_window, attr).content.findChild(
                    QLabel, "GlassDrawerTitle")
                assert lbl is not None, \
                    f"{attr} 里没有 #GlassDrawerTitle 标题 —— 四只抽屉的口径不一致"
                got = _label_ink(lbl, QPalette.ColorRole.WindowText)
                assert _same_color(got, t["text_primary"]), \
                    f"{attr}/{mode} 标题色 {got} != 令牌 text_primary {t['text_primary']}"
                seen.setdefault(attr, {})[mode] = got
        for attr, pair in seen.items():
            assert not _same_color(pair["dark"], pair["light"]), \
                f"{attr} 两档标题同色({pair['dark']}) —— 切主题没重下发(构造期烘死的色)"
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


def test_new_session_from_sidebar_hides_every_drawer(main_window, qapp, monkeypatch):
    """⋯「新建会话」必须收掉**全部**抽屉 —— 手写三行 hide 漏了数据与记忆

    P3A-6 终审实测: _new_session_from_sidebar 手写 _hide_settings/_hide_history/
    _hide_persona_panel, 数据抽屉开着点「新建会话」不会被收 —— 正是
    _hide_other_drawers docstring 要根除的"加一只抽屉要改五处"。
    确认框必须挡掉: _confirm_new_session() 走 QMessageBox.exec_(), 一弹就把测试挂死。
    """
    from PyQt6.QtCore import QEvent

    _realize(main_window, qapp)
    monkeypatch.setattr(type(main_window), "_confirm_new_session", lambda self: True)
    for attr, opener, _w in _DRAWERS:
        getattr(main_window, opener)(None)
        _pump(qapp, 400)
        assert getattr(main_window, attr).is_open, f"前置: {attr} 没开"

        main_window._new_session_from_sidebar()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for other, _o, _ww in _DRAWERS:
            d = getattr(main_window, other, None)
            if d is not None:
                assert not d.is_open, f"新建会话后 {other} 还开着(漏收)"
        assert not main_window.settings_panel.is_expanded, "新建会话后设置面板还开着"


def test_titlebar_gear_is_exclusive_with_drawers(main_window, qapp):
    """标题栏 ⚙ 与抽屉必须互斥, 并且要复位 Rail 的勾选态

    P3A-6 终审实测: 历史抽屉开着点 ⚙ → 历史未被收, 且 Rail 的 history 键一直勾着。
    根因: _toggle_settings 只做 slide_in/slide_out, 而 _on_nav_settings 才调
    _hide_other_drawers(None) + _reset_nav_except("settings")。
    """
    _realize(main_window, qapp)
    main_window._on_nav_history(None)
    _pump(qapp, 400)
    assert main_window._history_drawer.is_open, "前置: 历史抽屉没开"

    main_window._toggle_settings()
    _pump(qapp, 400)
    assert main_window.settings_panel.is_expanded, "⚙ 没打开设置面板"
    assert not main_window._history_drawer.is_open, "⚙ 打开设置时历史抽屉还开着"
    assert main_window._nav_buttons["settings"].isChecked(), "设置开着, 设置键没勾上"
    assert not main_window._nav_buttons["history"].isChecked(), \
        "设置开着, 历史键还勾着(Rail 勾选态没复位)"

    main_window._toggle_settings()
    _pump(qapp, 400)
    assert not main_window.settings_panel.is_expanded, "⚙ 再按一次没收起设置"
    assert not any(b.isChecked() for b in main_window._nav_buttons.values()), \
        "设置收起后 Rail 上还留着勾选态"
    assert not main_window._rail_more.isChecked() and not main_window._rail_avatar.active


# ══════════════════════════════════════════════════════════════
#  P3A-6 复审收口: 迁移残留 / 全收语义 / 抽屉表同步
# ══════════════════════════════════════════════════════════════

def _resolved_tokens_alias_violations(path):
    """扫描一个文件里"拿到 dict 却按属性访问"的残留

    形如 `t = resolved_tokens()` 之后又写 `t.error` —— 求值即
    `AttributeError: 'dict' object has no attribute 'error'`。只扫**同一个函数体**
    内的别名, 所以 `t = theme()`(旧 Theme 是真对象)不受影响。

    首版只认 `X = resolved_tokens()` 这一形态, 实测有**三个盲区**(都真的会在
    运行时抛 AttributeError, 但门禁全绿 —— 用临时探针文件验证过):
      ① 链式不赋值: `color_alpha(resolved_tokens().error, 8)`
      ② 限定名调用: `t = styles.resolved_tokens()` 之后 `t.error`
      ③ 别名导入:   `from .styles import resolved_tokens as rt` 之后 `t = rt()`
    这三条正是"迁移到令牌层"时最容易写出的形态(P3B 要迁聊天区/输入行),
    所以本函数按**名字可达性**判定, 不按书写形态。

    口径说明: 落在令牌别名上的**任何**属性访问都算违规 —— 本项目约定就是
    `tokens["key"]`, 连 `.get()` 都禁用(见 模块清单.md), 故无合法属性访问。
    """
    import ast
    tree = ast.parse(open(path, encoding="utf-8").read())

    # 名字可达性: 哪些名字最终指向 resolved_tokens
    tokens_names = {"resolved_tokens"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name == "resolved_tokens":
                    tokens_names.add(a.asname or a.name)

    def _is_tokens_call(node):
        """`resolved_tokens()` / `rt()` / `styles.resolved_tokens()` 都算"""
        if not isinstance(node, ast.Call):
            return False
        f = node.func
        if isinstance(f, ast.Name):
            return f.id in tokens_names
        if isinstance(f, ast.Attribute):
            return f.attr == "resolved_tokens"
        return False

    bad = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        aliases = {tgt.id
                   for node in ast.walk(fn) if isinstance(node, ast.Assign)
                   and _is_tokens_call(node.value)
                   for tgt in node.targets if isinstance(tgt, ast.Name)}
        for node in ast.walk(fn):
            if not isinstance(node, ast.Attribute):
                continue
            v = node.value
            if _is_tokens_call(v):                       # 盲区①: 链式
                bad.append(f"{os.path.basename(path)}:{node.lineno} <链式>.{node.attr}")
            elif isinstance(v, ast.Name) and v.id in aliases:   # 盲区②③: 别名
                bad.append(f"{os.path.basename(path)}:{node.lineno} {v.id}.{node.attr}")
    return bad


def test_no_attribute_style_access_on_the_token_dict():
    """令牌 dict 不得被按属性访问 —— 全 src/gui 机械扫, 不靠肉眼与正则

    P3A-6 收口把 history_panel 从旧 `Theme` 迁到 `resolved_tokens()` 时漏了一处
    `color_alpha(t.error, 8)`: 它在 f-string 里是**函数实参**而不是 `{t.error}`,
    所以按 `{t.xxx}` 的正则扫不到, 全量测试也照样全绿 —— 结果是「清空聊天记录」
    的两个入口(抽屉头部清空键 / 列表右键「清空记录」)点下去什么都不发生,
    确认框根本没弹(异常抛在 exec_ 之前)。
    """
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    bad = []
    for path in sorted(glob.glob(os.path.join(root, "src", "gui", "*.py"))):
        bad += _resolved_tokens_alias_violations(path)
    assert not bad, "令牌 dict 被按属性访问(求值即 AttributeError): " + "; ".join(bad)


def test_clear_all_messages_opens_the_confirm_dialog(main_window, qapp, monkeypatch):
    """「清空聊天记录」必须真的弹框并真的清 —— 不能在半路 AttributeError

    复审实测: 迁移残留那处 `t.error` 让本方法在 `exec_` **之前**就抛, 两个入口
    点下去都毫无反应(静默, 没有报错弹窗)。所以这里断言 exec_ 真的被调到, 再让
    用户点"是", 断言消息真的被清掉并落库。
    """
    from PyQt6.QtWidgets import QMessageBox

    _realize(main_window, qapp)
    session = main_window.chat_manager.current_session
    assert session is not None, "前置: 没有当前会话"
    session.messages.append(object())            # 一条假消息, 只验证"被清掉"
    saved = []

    def _fake_save(s, incremental=True):
        # 真契约: 实现要求 save_session 返回真值才继续清内存(先落库再动内存)。
        # 旧桩只 `saved.append(s)`、隐式返回 None ⇒ 实现走"清空失败"分支、
        # 消息原样留着 —— 门禁红得对, 是桩没跟上契约。
        saved.append((s, incremental))
        return True

    monkeypatch.setattr(main_window.chat_manager.storage, "save_session", _fake_save)
    asked = []
    monkeypatch.setattr(QMessageBox, "exec",
                        lambda self: (asked.append(self), QMessageBox.StandardButton.Yes)[1])

    main_window._clear_all_messages()

    assert asked, "确认框根本没弹出来(路径在半路抛异常, 与迁移残留同一签名)"
    assert session.messages == [], "确认后消息没有被清空"
    # 清空路径上还有别的保存(切会话/刷新视图都会增量落库), 所以只挑全量那次看:
    # 门禁要钉的是"清空确实以 incremental=False 落了一次空消息表"。
    full = [(s, inc) for s, inc in saved if inc is False]
    assert len(full) == 1, f"清空必须且只走一次全量落库, 实际 {len(full)} 次(全部保存: {saved})"
    # 落库的是 `copy(session)` 的副本(先改副本再动内存), 比 id 与内容, 不比身份。
    assert full[0][0].id == session.id, "落库的必须是同一个会话"
    assert full[0][0].messages == [], "落库的那份必须是空消息表, 否则旧消息还在库里"


def test_delete_session_confirm_is_tokenized(main_window, qapp, monkeypatch):
    """列表右键「删除会话」的确认框也要走令牌层 —— 三个对话框必须同源

    复审: `_delete_session` 用的是 `QMessageBox.question(...)` 静态入口, 拿不到
    实例也就发不下样式表, 深色档会走系统原生配色, 与另两个对话框不同源。
    """
    from PyQt6.QtWidgets import QMessageBox
    from src.gui import styles

    _realize(main_window, qapp)
    styles.set_theme_mode("dark")
    t = styles.resolved_tokens()
    seen = {}

    def _spy(self):
        seen["qss"] = self.styleSheet()
        return QMessageBox.StandardButton.No                  # 不真删

    monkeypatch.setattr(QMessageBox, "exec", _spy)
    main_window._delete_session("no-such-session", None)
    assert seen, "删除确认框没弹出来"
    assert f"background: {t['bg_card']}" in seen["qss"], \
        "删除确认框没有下发令牌样式(深色档会走系统原生配色)"


def test_exit_confirm_is_tokenized(main_window, qapp, monkeypatch):
    """退出确认框必须走令牌层 —— 它是 P3A-6 漏掉的**第四处**

    P3A-6 把另外三处确认框(history_panel 的 删会话/新建/清空)迁到了令牌层,
    `closeEvent` 里这个内联 `QMessageBox` 是漏网的第四处: 它走旧 `Theme`,
    hover 取 `t.neon_cyan`(#00e5ff, **与角色无关**, 切角色纹丝不动)。

    判据断**取值来源**、不断字面量形式: 同一个对话框在两个角色下各出一次图,
    每次的 hover 色都必须等于**那一刻**的 `resolved_tokens()["primary"]`。
    旧写法两次都出 #00e5ff ⇒ 两次相同 ⇒ 红。
    """
    from PyQt6.QtGui import QCloseEvent
    from PyQt6.QtWidgets import QMessageBox
    from src.gui import styles

    try:
        _realize(main_window, qapp)
        styles.set_theme("night")

        shots = []
        for slug in ("silver_wolf", "flare"):
            styles.set_persona_accent(slug)
            seen = {}

            def _spy(self):
                seen["qss"] = self.styleSheet()
                return QMessageBox.StandardButton.No       # 三个自定义键都不是它 ⇒ 落 else: event.ignore()

            monkeypatch.setattr(QMessageBox, "exec", _spy)
            main_window.closeEvent(QCloseEvent())

            assert seen, f"{slug}: 退出确认框没弹出来(路径在半路抛异常)"
            shots.append((styles.resolved_tokens(), seen["qss"]))

        (tok_a, qss_a), (tok_b, qss_b) = shots
        assert tok_a["primary"] != tok_b["primary"], \
            "前置: 两个角色色应当不同, 否则本条没有区分度"
        assert qss_a != qss_b, (
            "切了角色, 退出确认框的样式表却一模一样 —— 它没从令牌层取色"
            "(旧写法 hover 恒为 t.neon_cyan, 与角色无关)")
        for tok, qss in shots:
            # 逐点钉死**取值来源与键的对应**: 期望值现算 resolved_tokens(),
            # 于是"换个令牌键"(bg_card 写成 bg_hover)也活不下来。
            for want in (f"background: {tok['bg_card']}",        # 对话框底
                         f"color: {tok['text_primary']}",        # 正文
                         f"background: {tok['bg_hover']}",       # 按钮底
                         f"border: 1px solid {tok['border']}",   # 按钮描边
                         f"border-color: {tok['primary']}",      # hover 描边 = 角色色
                         f"color: {tok['primary']}"):            # hover 文字 = 角色色
                assert want in qss, \
                    f"退出确认框缺少 {want!r} —— 取值来源/键的对应不对"
    finally:
        styles.set_persona_accent("silver_wolf")


def test_exit_confirm_buttons_do_what_they_say(main_window, qapp, monkeypatch):
    """退出确认框三只键的**行为**契约 —— 此前这条路径一条门禁都没有

    P5-B1 动的就是这个函数, 顺带把契约钉住:
      · 「隐藏到托盘」= 藏起来但**不关**(`event.ignore()`) —— 若写成 accept,
        程序会真退出, 托盘图标跟着没, 与按钮文字承诺的相反;
      · 「退出程序」= 真关(`event.accept()`);
      · 「取消」= 什么都不做(窗口照旧可见)。

    ⚠️ 不能调 `close()`: `closeEvent` 会弹**模态**框, 离屏下把测试会话挂死
    (`main_window` 夹具的 docstring 记着这条)。这里把 `exec_` 与 `clickedButton`
    一起换掉, 直接调 `closeEvent`, 把"用户点了哪只键"喂进去 —— 于是被断言的
    仍是**真实**的那段分支代码, 不是复制品。
    """
    from PyQt6.QtGui import QCloseEvent
    from PyQt6.QtWidgets import QMessageBox, QPushButton

    hole = {"label": None}

    def _spy(self):
        btns = {b.text(): b for b in self.findChildren(QPushButton)}
        assert hole["label"] in btns, \
            f"确认框里没有 {hole['label']!r} 这只键(现有 {sorted(btns)})"
        hole["btns"] = btns
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "exec", _spy)
    monkeypatch.setattr(QMessageBox, "clickedButton",
                        lambda self: hole["btns"][hole["label"]])

    for label, want_visible, want_accepted in (("隐藏到托盘", False, False),
                                               ("退出程序", True, True),
                                               ("取消", True, False)):
        # 每轮复位成"窗口可见" —— 上一轮可能刚把它藏了
        main_window.show()
        qapp.processEvents()
        assert main_window.isVisible(), f"{label}: 前置, 窗口本来就不可见"

        hole["label"] = label
        event = QCloseEvent()
        main_window.closeEvent(event)

        assert main_window.isVisible() == want_visible, \
            f"「{label}」之后窗口可见性不对(要 {want_visible})"
        assert event.isAccepted() == want_accepted, \
            f"「{label}」之后 event 的接受态不对(要 {want_accepted}) —— " \
            f"「隐藏到托盘」若 accept 就等于真退出, 与按钮文字承诺的相反"

def test_new_session_from_sidebar_resets_the_rail(main_window, qapp, monkeypatch):
    """⋯→新建会话 = 「全收」: 抽屉全关 **且** Rail 勾选态全复位、头像不高亮

    复审实测: 只调 _hide_other_drawers(None) 时抽屉确实收了, 但 ⋯ 还勾着、
    记忆键还勾着、头像位还高亮 —— 与正统"全收"入口 _on_nav_chat 的口径不一致
    (那条路径会 _reset_nav_except("chat"))。四种开法各验一次。
    """
    from PyQt6.QtCore import QEvent

    _realize(main_window, qapp)
    monkeypatch.setattr(type(main_window), "_confirm_new_session", lambda self: True)
    for opener in ("_on_nav_data", "_on_nav_memory", "_on_nav_history", "_on_nav_persona"):
        getattr(main_window, opener)(None)
        _pump(qapp, 400)
        assert any(getattr(main_window, a).is_open for a, _o, _w in _DRAWERS
                   if getattr(main_window, a, None) is not None) or \
            main_window.settings_panel.is_expanded or getattr(main_window, "_memory_open", False), f"前置: {opener} 没打开任何东西"

        main_window._new_session_from_sidebar()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for attr, _o, _w in _DRAWERS:
            d = getattr(main_window, attr, None)
            if d is not None:
                assert not d.is_open, f"{opener} 后新建会话, {attr} 还开着"
        assert not any(b.isChecked() for b in main_window._nav_buttons.values()), \
            f"{opener} 后新建会话, Rail 上还留着勾选态"
        assert not main_window._rail_more.isChecked(), f"{opener} 后新建会话, ⋯ 还勾着"
        assert not main_window._rail_avatar.active, f"{opener} 后新建会话, 头像位还高亮"
        assert not main_window.settings_panel.is_expanded, f"{opener} 后新建会话, 设置面板还开着"


def test_drawer_tables_are_keyed_alike(main_window):
    """两张抽屉表 + 测试里的第三份副本必须同键集 —— 漏一行会让 A3 静默失效

    `_DRAWER_WIDTHS`(宽度 / resize 重排 / 切主题拆抽屉)与 `_DRAWER_OPENERS`
    (切角色重开还开着的那只)是两张手工维护的表, 职责不同(**不合并**: 宽度是
    几何常量, opener 是方法名, 混在一张表里两类信息会互相污染), 但键集必须一致
    —— 加第五只抽屉时只补一张, "切角色跟随"就静默失效, 没有任何断言会红。
    测试里的 `_DRAWERS` 是第三份副本, 一并钉住。
    """
    widths = set(type(main_window)._DRAWER_WIDTHS)
    openers = set(type(main_window)._DRAWER_OPENERS)
    assert widths == openers, \
        f"两张抽屉表键集不一致: 只在宽度表 {widths - openers}, 只在打开表 {openers - widths}"
    assert {a for a, _o, _w in _DRAWERS} == widths - {"_memory_drawer"}, \
        "测试里的 _DRAWERS 副本与生产表不同步(加抽屉时容易只改一处)"
    for attr, opener in type(main_window)._DRAWER_OPENERS.items():
        assert callable(getattr(main_window, opener, None)), \
            f"{attr} 的 opener {opener!r} 不存在 —— 切角色时这只抽屉不会重开"


# ══════════════════════════════════════════════════════════
#  样式来源的机制: **就近级联覆盖** ≠ 截断(P3C-7d 口径改准)
# ══════════════════════════════════════════════════════════
# 本项目此前到处写着"Qt 的样式来源是最近的、身上有样式表的祖先 ⇒ 中间层挂了样式表,
# 祖先契约整棵子树都到不了(截断/替换语义)"。规格审查读 Qt 5.15.2 的
# qstylesheetstyle.cpp 判定**它错了**, 并在合成控件树上给了下面这张判别表 ——
# 这条口径是本项目最容易被写错的一条(它决定了"链上能不能挂中间层样式表"这条纪律的
# 判据), 所以逐行钉住。真实出事的现场有两条: P3B-4 的气泡底全透、P3C-7 之前
# thinking_row 那行 `background: transparent` 压掉 STOP 键 :pressed 的实心底。
_CASCADE_MID = "#ff00ff"          # 中间层侧色(与契约色/标记色都不同)
_CASCADE_CONTRACT_BG = "#123456"  # 契约侧背景(背景那条用)
_CASCADE_MARKER = "#00ff00"       # 预填画布色


def _cascade_tree(qapp, mid_qss):
    """合成树 root → mid → target: 契约挂在 root(远处 ID 选择器), 样式表挂在 mid

    契约色取**当前令牌**(不写死角色/模式); target 是认领控件(有 objectName)。
    """
    from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

    from src.gui import styles
    contract = styles.resolved_tokens()["primary"]
    root = QWidget()
    lay = QVBoxLayout(root)
    mid = QWidget()
    mid.setObjectName("cascadeMid")
    mid_lay = QVBoxLayout(mid)
    tgt = QLabel("")
    tgt.setObjectName("CascadeTarget")
    mid_lay.addWidget(tgt)
    lay.addWidget(mid)
    root.setStyleSheet(
        f"#CascadeTarget {{ color: {contract}; background: {_CASCADE_CONTRACT_BG}; }}")
    if mid_qss:
        mid.setStyleSheet(mid_qss)
    root.show()
    qapp.processEvents()
    tgt.grab()                        # 渲染一帧: 保证 polish 与布局归位
    return root, tgt, contract


def _cascade_dispose(root, qapp):
    from PyQt6.QtCore import QEvent
    root.hide()
    root.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _center_px_on_marker(widget, marker=_CASCADE_MARKER):
    """把控件渲到**预填已知底色**的画布上, 取**中心像素色号**(flags=0: 不画窗口底)

    裸 grab() 的画布是未初始化的(裸控件没有底), 于是"契约背景到底画没画"只能靠
    与噪声比大小; 预填标记色之后, 透出标记 = 背景被压成透明, 是可以逐字节断的。

    (与 tests/test_chat_glass.py 的 _render_on_marker 同名不同约: 那个返回整幅
     QImage 且会改控件尺寸, 这个返回一个色号字符串、不动尺寸 —— 改名对齐事实。)
    """
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QWidget
    img = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(marker))
    widget.render(img, flags=QWidget.RenderFlag(0))
    return QColor(img.pixel(widget.width() // 2, widget.height() // 2)).name()


# 判别表: (场景, 中间层样式表模板({{M}} = 中间层侧色), 墨色该由谁给)
_CASCADE_ROWS = (
    ("中间层无样式表", None, "契约"),
    ("中间层裸声明(无选择器 → 解析成 *)", "color: {M};", "中间层"),
    ("中间层 QPushButton{color}(不匹配子孙)", "QPushButton {{ color: {M}; }}", "契约"),
    ("中间层 QWidget#unrelated{color}(不匹配子孙)", "QWidget#unrelated {{ color: {M}; }}", "契约"),
    ("中间层 QWidget#cascadeMid{color}(只匹配自己)", "QWidget#cascadeMid {{ color: {M}; }}", "契约"),
    ("中间层 QWidget{color}(类型选择器匹配子孙)", "QWidget {{ color: {M}; }}", "中间层"),
    ("中间层 #CascadeTarget{color}(ID 选择器匹配子孙)", "#CascadeTarget {{ color: {M}; }}", "中间层"),
    # 另一半判据: 只压它**声明了的**属性 —— 这里只声明 padding(契约没声明 padding),
    # 于是没声明的 color 照常从契约来。plan 的原话"恰好 background 出事、padding
    # 不出事"就是这一行。
    ("中间层只声明 padding(不碰 color)", "padding: 2px;", "契约"),
)


def test_midlayer_stylesheet_is_near_cascade_not_truncation(qapp):
    """判别表: 中间层的样式表不是"截断送达", 是**就近级联覆盖** —— 八行 + 背景一条

    Qt 5.15.2 的实际行为(审查读 qstylesheetstyle.cpp + 合成树实测, 本用例逐行复现):
      · `styleRules(obj)` 沿 `parentObject()` **合并所有祖先的样式表**, 与本层有没有
        样式表无关 ⇒ "祖先规则到不了子树"不成立;
      · 合并时按位置赋 `depth`: **越近的层优先级越高, 且先于选择器特异度** ——
        第 6 行就是它(近处的 **类型**选择器压过远处的 **ID** 选择器);
      · 无选择器的裸声明被解析成 `* {…}` ⇒ 匹配整棵子树(第 2 行 + 背景那条)。
    ⇒ 危险判据是「**中间层声明了契约也声明的属性, 且选择器匹配到认领控件**」;
    **没声明的属性照常从契约来** —— 这正是"恰好 background 出事、padding 不出事"的原因。
    纪律不变(认领控件的链上别写中间层样式表), **理由与判据换掉**。

    观测方式: 墨色读控件调色板(QSS 的 color 会写进 WindowText); 背景读预填标记色的
    画布(裸声明把契约背景压成透明 ⇒ 标记原样透出)。期望值一律从两条来源现算,
    不写死"应该等于哪个色号"。
    """
    from PyQt6.QtGui import QPalette

    try:
        for name, mid_tpl, who in _CASCADE_ROWS:
            mid_qss = mid_tpl.format(M=_CASCADE_MID) if mid_tpl else None
            root, tgt, contract = _cascade_tree(qapp, mid_qss)
            try:
                want = _CASCADE_MID if who == "中间层" else contract
                got = tgt.palette().color(QPalette.ColorRole.WindowText).name()
                assert _same_color(got, want), (
                    f"{name}: 墨色 {got}, 期望{who}的 {want} —— 判据变了, 先复核 "
                    f"qstylesheetstyle 的合并规则")
            finally:
                _cascade_dispose(root, qapp)

        # 背景那条: 旧口径下真实出事的属性(裸声明 → `*` → depth 更近 → 压掉契约)
        root, tgt, _c = _cascade_tree(qapp, None)
        try:
            base = _center_px_on_marker(tgt)
            assert base == _CASCADE_CONTRACT_BG, (
                f"基线: 契约背景没画出来({base} != {_CASCADE_CONTRACT_BG}) —— "
                f"本用例前提不成立(flags=0 是否会漏画 QSS 背景)")
        finally:
            _cascade_dispose(root, qapp)
        root, tgt, _c = _cascade_tree(qapp, "background: transparent;")
        try:
            covered = _center_px_on_marker(tgt)
            assert covered == _CASCADE_MARKER, (
                f"裸声明没压过契约背景(像素 {covered}, 期望透出标记 "
                f"{_CASCADE_MARKER}) —— 这条正是 thinking_row 那行样式表压掉 STOP 键 "
                f":pressed 实心底的机制")
        finally:
            _cascade_dispose(root, qapp)
    finally:
        from PyQt6.QtCore import QEvent
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


# ── P4-1: 角色卡取色改走令牌层(两套色板并存的最后一处主要现场) ──────────────

@pytest.mark.parametrize("persona_name", ["银狼", "普瑞赛斯"])
def test_persona_card_accent_is_the_token_accent(main_window, qapp, persona_name):
    """选中卡左色条 = **令牌层**里该角色的主色(按模式折叠), 不是旧霓虹串

    P4-1 之前这里读 `_PERSONA_INFO[...]["color"]` —— 银狼 #00e5ff(霓虹青) /
    普瑞赛斯 #ffaa00(琥珀), 而令牌层是电光蓝紫 #6f7bff / 幽紫 #a98cf0。两套色板
    并存, 于是同一个角色在卡片上与在气泡/发送键上**不是一个颜色**。
    变异: 把 accent 改回 info["color"] → 本条红(深色档 #00e5ff != #6f7bff)。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor

    from src.gui import styles
    from src.gui.design_tokens import resolve

    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            card = main_window._make_persona_card(persona_name, True)
            card.resize(240, 72)
            card.show()
            qapp.processEvents()
            img = card.grab().toImage()
            got = QColor(img.pixel(1, img.height() // 2))       # 左色条(4px 宽实心)
            want = resolve(persona_name, mode)["primary"]
            card.deleteLater()
            assert _same_color(got.name(), want), (
                f"{mode} 档 {persona_name} 卡左色条 {got.name()} != 令牌层主色 {want} "
                f"—— 卡片还在用旧霓虹串?")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        qapp.processEvents()


def test_persona_card_bases_come_from_the_token_layer(main_window, qapp):
    """卡片的底/描边也必须走令牌层 —— 不能还是旧 palette 的 #221840/#2e2050

    "两套色板并存"的另一半: 换皮前这里取旧 `theme()` 的 bg_card/border, 而它与
    令牌层在**两档都不是同一组值**(实测旧 bg_card 恒为 #221840; 令牌层深色是
    rgba(255,255,255,0.06)、浅色是 #ffffff)。
    判据落在卡片样式表的**取色来源**上; 像素那一半(切主题后卡片底 == 该档
    bg_card)由 test_settings_persona_cards_follow_the_theme 守着。
    """
    from src.gui import styles
    from src.gui.styles import resolved_tokens, theme

    try:
        styles.set_theme_mode("dark")
        card = main_window._make_persona_card("银狼", False)
        body = card.layout().itemAt(1).widget()             # 卡片主体 QFrame
        qss = body.styleSheet()
        tok = resolved_tokens()
        old = theme().bg_card
        assert old != tok["bg_card"], "前置: 旧 palette 与令牌层这次恰好同值, 判据无区分度"
        assert tok["bg_card"] in qss and tok["border"] in qss, \
            f"卡片底/描边没走令牌层: {qss!r}"
        assert old not in qss, f"卡片仍带着旧 palette 的 {old}: {qss!r}"
    finally:
        styles.set_theme_mode("dark")


# ── P4-2: 角色色残留收口(头部风格标签 / 抽屉数据卡 / _PERSONA_INFO 去色) ──────

def test_persona_names_round_trip_through_the_token_layer():
    """人设名必须在令牌层**命中原色** —— 拼错一个字会静默回落默认角色

    现场(2026-09-12, P4-2 返工被变异测试逼出来): 测试里把「普瑞赛斯」写成
    「普瑞塞斯」, `resolve_accent` 未命中 → 回落到 silver_wolf, 而门禁的期望值用的是
    **同一个**错误输入 → 两边同错, **自洽地假通过**(那条参数化等于一直在测"回落路径",
    一次都没测到普瑞赛斯)。中文名拼错不会报错, 只会换色 —— 所以必须有一条门禁钉住。
    判据两条: ① 每个 accent 的 label 都能解析回它自己; ② 人设表里的名字都在令牌层里。
    变异: 把人设表的「普瑞赛斯」改成「普瑞塞斯」→ 本条红。
    """
    from src.gui.design_tokens import ACCENTS, resolve_accent
    from src.gui.history_panel import HistoryPanelMixin

    for key, accent in ACCENTS.items():
        assert resolve_accent(accent.label).key == key, \
            f"label {accent.label!r} 解析不回 {key}"
    labels = {a.label for a in ACCENTS.values()}
    unknown = sorted(n for n in HistoryPanelMixin._PERSONA_INFO if n not in labels)
    assert not unknown, (
        f"这些人设名不在令牌层: {unknown} —— resolve_accent 会**静默回落**默认角色, "
        f"界面不报错只是换个颜色(令牌层现有: {sorted(labels)})")


def test_persona_info_has_no_color_key():
    """`_PERSONA_INFO` 里不得再有 `"color"` —— 角色色唯一真源是令牌层

    P4-2 之前四个角色各带一条旧霓虹串(银狼 #00e5ff / 凯尔希 #00ff88 /
    流萤 #ff6b9d / 普瑞赛斯 #ffaa00), 与令牌层**不是同一组值** —— 于是头部标签
    与数据卡是霓虹色、而气泡/发送键是令牌色。删键而不是留而不用: 留着就会被下一个
    `info.get("color")` 悄悄捡回去。
    变异: 往任一角色里塞回 "color" → 本条红。
    """
    from src.gui.history_panel import HistoryPanelMixin

    info = HistoryPanelMixin._PERSONA_INFO
    assert info, "前置: 人设表空了"
    offenders = [n for n, d in info.items() if "color" in d]
    assert not offenders, (
        f"{offenders} 还带着 \"color\" 键 —— 角色色必须走 "
        "design_tokens.resolve(角色, 模式)[\"primary\"](见 main_window._resolve_persona_accent)")


@pytest.mark.parametrize("persona_name", ["银狼", "普瑞赛斯"])
@pytest.mark.smoke
def test_persona_header_badge_follows_the_token_accent(main_window, qapp, persona_name):
    """头部**风格标签**的色 = 令牌层该角色的主色(按模式折叠), 不是旧霓虹串

    P4-2 之前这里是 `info.get("color", theme().neon_cyan)`: 银狼标签恒为霓虹青
    #00e5ff, 而紧挨着它的气泡/发送键是电光蓝紫 #6f7bff —— 同一个角色在同一个界面
    里两个颜色, 且浅色档也不变(旧串与模式无关)。
    判据在 v3(2026-11-01)换了一层: NeonBadge 被重写成"透明底 + 只有彩色文字"的
    叶子像素件(18px 高、10px mono), 像素取样会落在透明区取到 #000000 —— 那不是
    "色错了", 是"它根本没有底"。所以这里断它**存着**的色(`_color`, set_color 的
    唯一真源)与它下发的那条内联表(`color: <accent>`), 并断"没有不透明底色"
    (v3 口径: 头部不出现底色块)。"这个色到底上没上屏"由下面那条渲染门禁守。
    变异: 把 accent 改回 info["color"] → 本条红。
    """
    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    badge = main_window._header_style_badge
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            main_window._update_persona_ui(persona_name)
            qapp.processEvents()
            want = resolve(persona_name, mode)["primary"]
            assert _same_color(badge._color, want), (
                f"{mode} 档 {persona_name} 头部标签色 {badge._color} != 令牌层主色 {want} "
                f"—— 标签还在用旧霓虹串?")
            sheet = badge.styleSheet().lower()
            assert want.lower() in sheet, \
                f"{mode} 档标签的内联表里没有 {want}: {badge.styleSheet()!r}"
            assert "background: transparent" in sheet, \
                f"v3 的 NeonBadge 是透明底(不再有底色块): {badge.styleSheet()!r}"
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


@pytest.mark.smoke
def test_persona_header_badge_ink_reaches_the_widget(main_window, qapp):
    """渲染门禁: 标签的色必须真的落进调色板(内联表的选择器得匹配到自己)

    v3 把 badge 改成"透明底 + 彩色文字"之后, 色只走**控件自己的**内联表一条路
    —— 表里的选择器写的是 `#{objectName}`, 于是"有没有 objectName"直接决定这个
    色是否生效。没有它时 Qt 用不上这条规则, WindowText 落回默认黑, 而"色对了"的
    字符串/存储值断言全绿 —— 这正是本条存在的理由(它断的是**上屏值**)。
    """
    from PyQt6.QtGui import QPalette

    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    try:
        main_window._on_theme_switch("night")
        main_window._update_persona_ui("银狼")
        qapp.processEvents()
        want = resolve("银狼", "dark")["primary"]
        got = _label_ink(main_window._header_style_badge, QPalette.ColorRole.WindowText)
        assert _same_color(got, want), (
            f"头部标签的上屏墨色 {got} != 令牌主色 {want} —— 它的内联表没生效"
            f"(选择器匹配不到自己, 见 main_window.py:535)")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


def _restore_persona(win, app):
    """把角色色归位到**当前会话**的角色 —— 本文件里改过令牌层角色的用例收尾用

    (既有约定是 hardcode `set_persona_accent("silver_wolf")`; 这里改成按会话归位,
    因为 P4-2 这几条会切到别的角色, 硬编码谁都会漏。)走 `_update_persona_ui` = 走
    唯一漏斗, 头部标签/规则/输入行/卡片一次性都回位。
    """
    sess = win.chat_manager.current_session
    if sess:
        win._update_persona_ui(sess.persona_id)
    app.processEvents()


@pytest.mark.parametrize("persona_name", ["银狼", "普瑞赛斯"])
def test_persona_header_badge_follows_a_theme_switch(main_window, qapp, persona_name):
    """只切主题(**不**重调 _update_persona_ui)标签色也要跟 —— 它随模式折叠

    标签色是 set_color() 烘进控件**自己**样式表的, 不落在 _refresh_theme_surfaces
    那几条 QSS 的覆盖范围里; 而 P4-2 之前它又是模式无关的旧霓虹串, 所以"切主题不刷"
    一直看不出来。改成令牌层后不补这个钩子, 浅色档会留着深色档的色。
    v3 起判据读 `_color` 存储值(不是 palette): NeonBadge 现在是透明底叶子件,
    palette 是否被那条内联表写中取决于它的 objectName(那条路径另有渲染门禁守着),
    而"切主题有没有重下发"这件事的真源就是 set_color 存进去的值。
    参数化的第二个角色是必须的: 只测一个角色时, 钩子里把角色名写死成那一个也全绿
    (质量审查实测的盲区)。
    变异: 删掉 _refresh_theme_surfaces 里那段 set_color → 本条红。
    """
    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    try:
        main_window._on_theme_switch("night")
        main_window._update_persona_ui(persona_name)
        qapp.processEvents()
        badge = main_window._header_style_badge
        dark = badge._color

        main_window._on_theme_switch("day")            # 只动主题, 不重下发角色
        qapp.processEvents()
        light = badge._color

        want_dark = resolve(persona_name, "dark")["primary"]
        want_light = resolve(persona_name, "light")["primary"]
        assert want_dark != want_light, "前置: 该角色两档同色, 本条无区分度"
        assert _same_color(dark, want_dark), f"深色档标签 {dark} != {want_dark}"
        assert _same_color(light, want_light), (
            f"切浅色后标签 {light} 没跟到 {want_light} —— 切主题没重下发角色色")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


@pytest.mark.parametrize("persona_name", ["银狼", "普瑞赛斯"])
def test_persona_header_avatar_fallback_uses_the_token_accent(main_window, qapp, persona_name):
    """**无立绘**时头部头像圆盘 = 令牌层该角色的主色(按模式折叠)

    P4-2 之前这里是 `AvatarLabel("", t.neon_cyan, 36)`: 有立绘时看不见(走 _pixmap),
    一旦人设不在 AvatarLabel.PERSONA_AVATARS(自定义人设)或 assets/avatars 缺图,
    `_update_persona_header` 把 _pixmap 置 None → paintEvent 用 `_bg_color` 画圆盘
    填充与光晕 → 一个纯霓虹青 #00e5ff 的圆盘, 但同屏的圆环已是令牌角色色。
    判据是**像素**: 圆盘是不透明 fillRect, 中心像素就该是那个色(文字为空, 不会盖住)。
    变异: 去掉 _update_persona_header 里 `_bg_color = accent` 那行 → 浅色档红
    (构造期那发停在深色档的值)。
    """
    from PyQt6.QtGui import QColor

    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            main_window._update_persona_ui(persona_name)
            qapp.processEvents()
            avatar = main_window._header_avatar
            saved = avatar._pixmap
            avatar._pixmap = None                     # 强制走"无立绘"那一支
            try:
                img = avatar.grab().toImage()
                got = QColor(img.pixel(img.width() // 2, img.height() // 2)).name()
            finally:
                avatar._pixmap = saved
            want = resolve(persona_name, mode)["primary"]
            assert _same_color(got, want), (
                f"{mode} 档 {persona_name} 无立绘头像圆盘 {got} != 令牌层主色 {want} "
                f"—— 还是构造期的旧霓虹青?")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


def test_data_card_bases_come_from_the_token_layer(main_window, qapp):
    """抽屉数据卡的底/描边/文字走令牌层, 且选择器按 objectName 限定

    P4-2 之前取旧 `theme()` 的 bg_card/border/text_primary(与角色卡同一个病: 两档
    都不是同一组值), 选择器还是裸 `QFrame {{…}}` —— 类型选择器会匹配整棵子树
    (P4-1 在角色卡上修过同一个坑 —— **QLabel 继承自 QFrame**, 所以旧写法真的把左色条
    与描边漏在每个条目文字的左缘上, 不是"侥幸没穿帮")。
    """
    from PyQt6.QtWidgets import QLabel

    from src.gui import styles
    from src.gui.styles import resolved_tokens, theme

    try:
        styles.set_theme_mode("dark")
        tok = resolved_tokens()
        card = main_window._make_data_card("关系状态", ["阶段  朋友"], tok["primary"])
        qss = card.styleSheet()
        old = theme().bg_card
        assert old != tok["bg_card"], "前置: 旧 palette 与令牌层这次恰好同值, 判据无区分度"
        assert tok["bg_card"] in qss and tok["border"] in qss, \
            f"卡片底/描边没走令牌层: {qss!r}"
        assert old not in qss, f"卡片仍带着旧 palette 的 {old}: {qss!r}"
        assert "#DataCard" in qss and "QFrame {" not in qss, \
            f"选择器没按 objectName 限定(裸类型选择器会匹配整棵子树): {qss!r}"
        inks = [l.styleSheet() for l in card.findChildren(QLabel)]
        assert any(tok["text_primary"] in s for s in inks), \
            f"条目文字没走令牌层: {inks!r}"
        # 标题墨色也必须跟传入的 accent —— 质量审查实测: 把它换成 theme().neon_cyan
        # 时全量 251 条全绿(左色条有像素门禁, 标题没有), 这条补上那个盲区。
        titles = [l for l in card.findChildren(QLabel) if l.text() == "关系状态"]
        assert titles, "前置: 没找到标题标签"
        assert tok["primary"] in titles[0].styleSheet(), \
            f"标题墨色没跟 accent: {titles[0].styleSheet()!r}"
    finally:
        styles.set_theme_mode("dark")


def test_data_drawer_cards_use_the_token_accent(main_window, qapp):
    """抽屉数据卡的左色条 = 令牌层**当前角色**的主色(按模式折叠)

    P4-2 之前 accent 取 `info.get("color")` 的旧霓虹串, 且与模式无关 —— 切浅色也
    不变。判据落在**像素**上: 卡的 `border-left: 3px solid accent`, x=1 必落在边框里。
    变异: accent 改回 info["color"] → 深色档红(#00e5ff != #6f7bff)。
    """
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QFrame

    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    session = main_window.chat_manager.current_session
    persona_name = session.persona_id if session else ""
    assert persona_name, "前置: 夹具没有当前会话"
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)      # 抽屉会被拆掉 → 每轮重开
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            main_window._on_nav_data(None)
            _pump(qapp, 400)
            drawer = main_window._data_drawer
            assert drawer.is_open, "前置: 数据抽屉没开"
            cards = drawer.content.findChildren(QFrame, "DataCard")
            assert cards, "数据抽屉里没有 #DataCard(构造器没跑, 或选择器没限定)"
            img = cards[0].grab().toImage()
            got = QColor(img.pixel(1, img.height() // 2)).name()
            want = resolve(persona_name, mode)["primary"]
            assert _same_color(got, want), (
                f"{mode} 档数据卡左色条 {got} != 令牌层主色 {want} —— 还在用旧霓虹串?")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


# ── P4-3: 标题栏角色色收口(◆ logo / ⚙ ✕ 的 hover / v4 徽记) ──────────────────
#
# 标题栏整条原先只把**底色**收在 get_titlebar_style() 里, 条内那几件各写各的内联表
# (◆ logo 与 ⚙ hover 取旧 Theme 的 neon_cyan、✕ hover 取 neon_pink、三只键基色取旧
# text_hint), 色是构造期烘死的、且与角色无关。而切主题与切角色都只重发那一份
# #titleBar QSS —— 条内这几件一个都不跟着走: 浅色档留着深色档那支霓虹青, 切了角色
# 也还是那支与角色无关的霓虹青。收敛后条内色由**条**统一下发(认领 objectName),
# 控件身上零内联表。
#
# ⚠️ NeonBadge 是 QLabel 的**子类**, 且它自带的样式表用的是裸 `QLabel{...}` ——
# 所以这里的标尺一律 `#titleBarXxx`: 用裸类型选择器会连着徽记一起**匹配**(整棵子树)。
# 但别把后果也写满: 复核实测"**匹配**得到"≠"会被染色" —— 徽记自带样式表落在更近的
# 一层, 条上挂裸 `QLabel{color:#ff0000}` 后它的调色板仍是自己的色(没被染)。真正会
# 被染的只有**没有自带表**的子件。要点是"裸类型不可控", 不是"徽记一定会变色"。
# ⚠️ hover 的**填充**另有一条像素门禁, 在 test_chat_theme_switch.py 里(那个文件有
# 合成/取样工具)。这里只断 hover 的**声明**, 因为 :hover 的**字形墨色**在离屏平台
# 既画不出来也不写进调色板(实测 Enter 前后 ButtonText 相同) —— 别以为这两个文件
# 里的 hover 断言是重复的, 它们各自守一半。


def _qss_rule(qss: str, selector: str) -> str:
    """取 QSS 里某条规则的声明体

    两个已知的边界:
      · 只对"整条选择器"或**逗号组里的最后一项**有效 —— 组内前几项后面跟的是逗号
        而不是 `{`, 正则匹配不到, 于是**响亮地**断言失败(不是静默取错块);
      · 同名规则出现两次时取第一个。
    用途仅限 hover 的**声明**那一半(墨色画不出来), 其余的面一律走 _label_ink / 像素。
    """
    import re
    m = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", qss)
    assert m, f"QSS 里没有 {selector} 这条规则"
    return m.group(1)


def _contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 对比度 —— 用来断 spec §8.2 的"可读 ≥3:1"底线

    口径与仓里既有的一致(0-255 直方图无关, 用相对亮度公式); 逐档算, 不写死比值。
    """
    def _lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        ch = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        ch = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    l1, l2 = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def _titlebar_button(win, obj_name):
    from PyQt6.QtWidgets import QPushButton
    btn = win._titlebar.findChild(QPushButton, obj_name)
    assert btn is not None, f"标题栏里没有 {obj_name}(objectName 被改掉了?)"
    return btn


def test_titlebar_accented_widgets_have_no_inline_sheet(main_window, qapp):
    """条上带角色色的那几件: 认领 objectName + **零内联表**, 色由条下发

    两条都要: 只断"条上有规则"是不够的 —— 控件自己的内联表落在更近的一层, 会
    压过条上那份(就近级联覆盖, P4-2 在抽屉数据卡上刚吃过)。
    变异: 给 logo 挂回内联 `color: #00e5ff` → 本条红; ✕ 的 hover 改回
    theme().neon_pink → 本条红。
    """
    from PyQt6.QtWidgets import QLabel, QWidget

    from src.gui import styles

    _realize(main_window, qapp)
    bar_qss = main_window._titlebar.styleSheet()
    tok = styles.resolved_tokens()

    # v3(2026-11-01): logo 从 QLabel("◆") 换成自绘的 BrandMark —— 按 QWidget 找
    logo = main_window._titlebar.findChild(QWidget, "titleBarLogo")
    assert logo is not None, "品牌标记没认领 #titleBarLogo"
    assert logo.styleSheet() == "", \
        f"品牌标记自带内联表, 会压过条上那份: {logo.styleSheet()!r}"
    assert "#titleBarLogo" in bar_qss, "条上没有 #titleBarLogo 这条规则"

    # 名字 ↔ 字形 的对应(复核补)。上面所有判据都是"按名字找控件 → 比这个名字应得的
    # 色", 两边用同一个名字, 所以**自洽**; 名字↔角色这一段全仓原本无人守 —— 实测把
    # titleBarSettings 与 titleBarClose 两个名字**互换**、槽与字形都不动, 7 条标题栏
    # 门禁**全绿**(换完 ✕ 悬停亮角色色、⚙ 悬停亮 error 红, 是用户一眼可见的错)。
    for name, glyph in (("titleBarSettings", "⚙"), ("titleBarMin", "─"),
                        ("titleBarClose", "✕")):
        btn = _titlebar_button(main_window, name)
        assert btn.text() == glyph, \
            f"#{name} 的字形是 {btn.text()!r}, 该是 {glyph!r} —— 名字与控件对不上了"
        assert btn.styleSheet() == "", f"{name} 自带内联表: {btn.styleSheet()!r}"
        # 锚成 `,` 或 `{`: 基色那条是**逗号组**, 组内前几项后面跟逗号 —— 子串断言
        # (`f"#{name}" in bar_qss`)连 `#titleBarClose2` 都判真, 毫无区分度(实测)。
        assert re.search(rf"#{name}\s*[,{{]", bar_qss), f"条上没有 #{name} 这条规则"

    # v3(2026-11-01): 标题条**不再显示角色名** —— 与下方 #personaHeader 重复。
    # 控件保留(objectName 仍是 titleBarPersona: _update_persona_ui 按名找它改文字),
    # 但已 hide() 且**不在布局里**: 不占位、不参与最小宽度、也不上屏。
    # 旧判据"条上必须有这个控件 + 它零内联表 + 达对比度"因此全部作废 —— 不是它错了,
    # 是 v3 把这一件从"上屏元素"降级成"隐藏的状态载体"。
    persona = main_window._persona_label
    assert persona is not None, "v3 仍保留 _persona_label(只是隐藏)"
    assert persona.objectName() == "titleBarPersona"
    assert persona.isHidden(), "v3 标题条不放角色名 —— 它必须保持隐藏"
    assert main_window._titlebar.layout().indexOf(persona) == -1, \
        "角色名不该在标题条布局里(隐藏了也仍会占位/参与最小宽度计算)"
    assert re.search(r"#titleBarPersona\s*[,{]", bar_qss), \
        "条上仍应保留 #titleBarPersona 规则(控件是隐藏态, 不是删掉)"

    # 现役的两件纯文字
    for name in ("titleBarTitle",):
        lbl = main_window._titlebar.findChild(QLabel, name)
        assert lbl is not None, f"条上没有认领 #{name}"
        assert lbl.styleSheet() == "", f"{name} 自带内联表: {lbl.styleSheet()!r}"
        assert re.search(rf"#{name}\s*[,{{]", bar_qss), f"条上没有 #{name} 这条规则"

    # v5 徽记是 NeonBadge: **叶子像素件**, 按 CLAUDE.md 的豁免自带一条内联表
    # (色在构造参数/ set_color 里给)。所以这里断"色对不对 + 有没有不透明底",
    # 而不是"有没有表" —— 拿契约件的规矩去要求它会把 v3 的正确实现判红。
    badge = main_window._titlebar_version_badge
    assert _same_color(badge._color, tok["primary"]), \
        f"v5 徽记的色 {badge._color} != 令牌 primary {tok['primary']}"
    assert "background: transparent" in badge.styleSheet().lower(), \
        f"v3 徽记是透明底(不再有底色块): {badge.styleSheet()!r}"
    assert re.search(r"#titleBarVersion\s*[,{]", bar_qss), "条上没有 #titleBarVersion 规则"

    # hover(声明面): v3 三键统一"提亮成 text_primary + 16% 白底", 唯一例外是 ✕ ——
    # 它是破坏性动作, hover 整块压成令牌 error 底 + 白字。v2 的分工(⚙ = 角色色、
    # ✕ = error 墨色)已作废, 拿旧口径写会把 v3 的正确实现判红。
    hover_gear = _qss_rule(bar_qss, "QPushButton#titleBarSettings:hover")
    hover_min = _qss_rule(bar_qss, "QPushButton#titleBarMin:hover")
    hover_close = _qss_rule(bar_qss, "QPushButton#titleBarClose:hover")
    for glyph, rule in (("⚙", hover_gear), ("─", hover_min)):
        assert tok["text_primary"].lower() in rule.lower(), \
            f"{glyph} 的 hover 墨色没取令牌 text_primary: {rule!r}"
    assert tok["error"].lower() in hover_close.lower(), \
        f"✕ 的 hover 没取令牌 error 底: {hover_close!r}"
    assert "#ffffff" in hover_close.lower(), \
        f"✕ 的 hover 是 error 实色块, 字必须转白: {hover_close!r}"


def test_titlebar_button_ink_meets_the_contrast_floor(main_window, qapp):
    """三只键的基色 = 令牌 `text_hint`, 且对条底 ≥3:1(spec §8.2) —— 两档都断

    P4-3 之前基色是构造期烘死的旧 `Theme.text_hint`, 它**两档都不达标**: 深色档
    #4a3870 对 #1c1230 只有 1.77:1、浅色档 #9999b0 对 #ede4ff 2.27:1。浅色那条改前
    看不见 —— 基色烘死在**深色档**、切浅色不重发, 深墨压浅底反而是"错色高对比"的
    8.20:1; 一旦让它跟着主题走(P4-3 做的), 旧值的 2.27:1 才露出来。所以本轮把基色
    一并换到令牌层, 两档都过线: P4-3 当时条底还是旧 #ede4ff → 深 5.79 / 浅 3.01;
    **P5-A 条底迁到令牌后复算 → 深 ≈6.0 / 浅 3.23**(浅色那格从"只高于线 0.4%"松到
    7.7%, 与 `模块清单` 里那条贴线值登记同一个出口)。
    这条同时钉"取色来源"与"可读性底线" —— 换回旧 Theme、或换成任何更暗的一支都会红。
    变异: `tok['text_hint']` → `t.text_hint` → 本条红(两档都不达标)。
    """
    from PyQt6.QtGui import QPalette

    from src.gui import styles

    from PyQt6.QtWidgets import QLabel

    _realize(main_window, qapp)
    bad = []
    seen_bg = {}
    try:
        for mode, switch in (("dark", "night"), ("light", "day")):
            main_window._on_theme_switch(switch)
            qapp.processEvents()
            assert styles.get_theme_mode() == mode, "前置: 模式没切过去"
            tok = styles.resolved_tokens()
            # 条底(P5-A): 量**真实那一格像素**, 不按模型合成 —— 条底现在是令牌
            # bg_container 压在窗口渐变上(深色档是 6% 白纱, 浅色档实色 #f7f8fc),
            # 而 grab 出来的整窗合成结果就是用户看到的那一格。旧写法取
            # styles.theme().header_bg 是过渡态遗留: 它算出来的浅色值 #ede4ff 已经
            # 不是条底了(#f7f8fc 才是), 于是这条门禁量的是一块**不存在的底**。
            under = main_window.childAt(600, 20)
            bar = main_window._titlebar
            assert under is not None and (under is bar or bar.isAncestorOf(under)), \
                f"前置: 采样点 (600,20) 不在标题条上(其上是 {under}) —— 量到的不是条底"
            bar_bg = _pixel(main_window, 600, 20)
            seen_bg[mode] = bar_bg
            # 条上所有**文字面**的期望墨色: 按钮基色与两件 hint 文字同取 text_hint,
            # 标题取 text_primary。逐件比对 + 逐件算对比度。
            # PURESIS 这一件是复核补的: 收口前它取的是**构造期烘死**的旧
            # Theme.text_primary ⇒ 浅色档启动时墨色停在深色档的 #f0e8ff、对条底
            # #ede4ff 只有 **1.03:1**(字形照画, 等于看不见)。旧门禁只断三只键,
            # 量不到它。
            # v3(2026-11-01): titleBarPersona 不再上屏(角色名与下方角色头部重复),
            # 它已 hide() 且不在布局里 —— 从本表移除; 它的"必须隐藏"由
            # test_titlebar_accented_widgets_have_no_inline_sheet 钉住。
            for name, key in (("titleBarSettings", "text_hint"),
                              ("titleBarMin", "text_hint"),
                              ("titleBarClose", "text_hint"),
                              ("titleBarTitle", "text_primary")):
                w = main_window._titlebar.findChild(QLabel, name) or \
                    _titlebar_button(main_window, name)
                role = (QPalette.ColorRole.ButtonText if w.inherits("QPushButton")
                        else QPalette.ColorRole.WindowText)
                ink = _label_ink(w, role)
                if not _same_color(ink, tok[key]):
                    bad.append(f"{mode}: {name} 墨色 {ink} != 令牌 {key} "
                               f"{tok[key]}")
                got = _contrast_ratio(ink, bar_bg)
                if got < 3.0:
                    bad.append(f"{mode}: {name} 墨色 {ink} 对条底 {bar_bg} 只有 "
                               f"{got:.2f}:1")
        # 前置: 两档**必须**是两档 —— 否则就是"同一档测了两遍", 浅色那条的
        # 3.012:1 根本没被守住(本仓"判据无区分度"的老毛病)。
        assert seen_bg.get("dark") != seen_bg.get("light"), \
            f"前置: 两档条底相同({seen_bg}), 浅色那一档等于没测"
        assert not bad, "; ".join(bad)
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")


@pytest.mark.parametrize("persona_name", ["银狼", "普瑞赛斯"])
@pytest.mark.smoke
def test_titlebar_accent_follows_a_theme_switch(main_window, qapp, persona_name):
    """只切主题(**不**重调 _update_persona_ui)条上的角色色也要跟

    ◆ logo 的色在条上那份 QSS 里, 切主题时**本来**就会被重设(只要没人挂内联表);
    v4 徽记是例外 —— NeonBadge.set_color() 把色烘进控件**自己**的样式表, 不单独
    重发就停在深色档。这条把两者一起钉住。
    参数化两个角色: 只测一个的话, 把色写死成那一个也全绿(P4-2 实测的盲区)。
    变异: _refresh_theme_surfaces 改回只设条样式(不调 _refresh_titlebar) → 本条
    在徽记那半变红; 条上 #titleBarLogo 的色写死 #00e5ff → 也在本条变红。
    """
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QWidget

    from src.gui import styles
    from src.gui.design_tokens import resolve

    _realize(main_window, qapp)
    want_dark = resolve(persona_name, "dark")["primary"]
    want_light = resolve(persona_name, "light")["primary"]
    assert want_dark != want_light, "前置: 该角色两档主色相同, 本条无区分度"
    try:
        main_window._on_theme_switch("night")
        main_window._update_persona_ui(persona_name)
        qapp.processEvents()
        logo = main_window._titlebar.findChild(QWidget, "titleBarLogo")
        got_logo_dark = _brand_ink(logo)
        got_badge_dark = _label_ink(main_window._titlebar_version_badge, QPalette.ColorRole.WindowText)

        main_window._on_theme_switch("day")      # 只动主题, 不重下发角色
        qapp.processEvents()
        got_logo_light = _brand_ink(logo)
        got_badge_light = _label_ink(main_window._titlebar_version_badge, QPalette.ColorRole.WindowText)

        assert _same_color(got_logo_dark, want_dark), \
            f"深色档 品牌标记 {got_logo_dark} != {want_dark}"
        assert _same_color(got_logo_light, want_light), (
            f"切浅色后 品牌标记 {got_logo_light} 没跟到 {want_light} —— "
            f"它在自己 paintEvent 里现取令牌, 没 update() 就还是旧色")
        assert _same_color(got_badge_dark, want_dark), \
            f"深色档 v5 徽记 {got_badge_dark} != {want_dark}"
        assert _same_color(got_badge_light, want_light), (
            f"切浅色后 v5 徽记 {got_badge_light} 没跟到 {want_light} —— 徽记的色是"
            f"烘进自己样式表的, 不单独重发就不动")
    finally:
        main_window._on_theme_switch("night")
        styles.set_theme_mode("dark")
        _restore_persona(main_window, qapp)


@pytest.mark.smoke
def test_titlebar_accent_follows_a_persona_switch(main_window, qapp):
    """切角色(不切主题)条上的角色色要跟着换 —— 它挂在 _update_persona_ui 唯一漏斗上

    P4-3 之前这里是构造期烘死的 neon_cyan/neon_pink: 切到流萤/普瑞赛斯后同屏的
    Rail、输入行、角色头部都换好了, 条上还亮着上一个角色的色(P3C-3 同款病)。
    变异: 删掉 _update_persona_ui 里的 self._refresh_titlebar() → 本条红。
    """
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QWidget

    from src.gui import styles
    from src.gui.design_tokens import ACCENTS, resolve

    _realize(main_window, qapp)
    here = main_window.chat_manager.current_session
    here_name = here.persona_id if here else ""
    assert here_name, "前置: 夹具没有当前会话"
    mode = styles.get_theme_mode()
    want_here = resolve(here_name, mode)["primary"]
    # 目标角色**从令牌层的角色表里挑**(不写死名字): 夹具的会话角色是随人设配置变的,
    # 写死谁都会在某个人的机器上变成"前置不成立"; 顺带避开"两个角色同色"的无区分度。
    others = [a.label for a in ACCENTS.values()
              if a.label != here_name and resolve(a.label, mode)["primary"] != want_here]
    assert others, f"前置: 没有与 {here_name}({want_here}) 在主色上不同的角色"
    other, want_other = others[0], resolve(others[0], mode)["primary"]
    try:
        main_window._update_persona_ui(here_name)
        qapp.processEvents()
        logo = main_window._titlebar.findChild(QWidget, "titleBarLogo")
        badge = main_window._titlebar_version_badge
        assert _same_color(_brand_ink(logo), want_here), \
            "前置: 起点就不是当前角色色"

        main_window._update_persona_ui(other)
        qapp.processEvents()
        got_logo = _brand_ink(logo)
        got_badge = _label_ink(badge, QPalette.ColorRole.WindowText)
        assert _same_color(got_logo, want_other), \
            f"切角色后 品牌标记 仍是 {got_logo}, 应为 {want_other}"
        assert _same_color(got_badge, want_other), \
            f"切角色后 v5 徽记仍是 {got_badge}, 应为 {want_other}"
    finally:
        _restore_persona(main_window, qapp)


def test_status_drawer_exposes_every_backend_section(main_window, qapp):
    """「她的状态」必须把六类后端状态真的摊开 —— 不是六张空卡

    验收口径直接查值：18 个字段都有文案（`—` 也算"取数失败但可见"），
    六张卡的标题全部认领 #GlassSectionTitle 契约。
    """
    from PyQt6.QtWidgets import QLabel

    main_window._on_nav_status(None)
    _pump(qapp, 400)
    panel = main_window._status_panel

    assert len(panel._values) == 18, sorted(panel._values)
    empty = [k for k, lab in panel._values.items() if not lab.text()]
    assert not empty, f"这些字段没有渲染出任何文案: {empty}"

    titles = [lab.text() for lab in panel.findChildren(QLabel)
              if lab.objectName() == "GlassSectionTitle"]
    assert set(titles) == {"生活时钟", "心情", "主动性", "关系", "记忆", "屏幕监控", "回复参数"}, titles


def test_status_panel_degrades_to_dash_instead_of_raising(qapp):
    """后端全坏时观测窗只能显示 `—`，不得把主界面带崩"""
    from PyQt6.QtWidgets import QWidget

    from src.gui.status_panel import build_status_panel

    class BrokenManager:
        def __getattr__(self, name):
            raise RuntimeError(f"service {name} is broken")

    host = QWidget()
    panel = build_status_panel(host, BrokenManager(), "银狼")
    panel.refresh()
    assert len(panel._values) == 18
    # 走 mock 的字段必须兜成 `—`；_life_next 读的是静态日程表，本来就取得到值
    for key in ("_life_now", "_mood_now", "_proactive_bias", "_relationship_stage",
                "_memory_long_term", "_screen_state"):
        assert panel._values[key].text() == "—", (key, panel._values[key].text())
    assert all(lab.text() for lab in panel._values.values()), \
        [(k, lab.text()) for k, lab in panel._values.items()]

