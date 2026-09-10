"""玻璃系统冒烟测试 —— 在真实 Qt 控件树上验收(P2-4)

与 test_glass_decor.py 的分工: 那个测"生成的 QSS 字符串对不对"(纯字符串,
无 QApplication); 这个测"样式真的落到控件上、真的画出来了没有"——
P2-3c 的抽屉透明缺陷正是字符串层面全绿、渲染层面全错的类型。

需要 QApplication; 用 offscreen 平台, 无需显示器(本机 offscreen 无字体渲染,
但本文件只断言像素色, 不依赖文字)。
"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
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
    from PyQt5.QtGui import QColor
    return QColor(widget.grab().toImage().pixel(x, y)).name()


def test_panel_claims_every_contract(panel):
    """面板认领的 objectName 必须合法, 且该有的契约一个不少

    注意: 不是"每个契约都必须在面板里" —— 契约集是全 App 共用的(P3 才用得上
    GlassPrimaryBtn/GlassTab 等), 面板只用其中一部分。所以两个方向分开查:
    向上的"不得有契约外私增", 与向下的"面板必须用的这几个不能漏"。
    """
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_decor import CONTAINER_NAMES, OBJECT_NAMES

    claimed = {w.objectName() for w in panel.findChildren(QWidget)}
    claimed.add(panel.objectName())

    # 反向: 不得出现契约外的 #Glass* 私增(空 objectName 是合法的"不认领")
    stray = {n for n in claimed if n.startswith("Glass")} - set(OBJECT_NAMES)
    assert not stray, f"契约外的 Glass* 名称: {stray}"

    # 正向: 设置面板实际用到的这些, 一个都不能漏
    must = {"GlassSurface", "GlassNav", "GlassCard", "GlassInput",
            "GlassSectionTitle", "GlassSecondaryBtn"} | set(CONTAINER_NAMES)
    assert must <= claimed, f"面板缺少认领: {must - claimed}"

    # 旧主题时代的 objectName 不得复活(它们已无对应样式, 复活即变成裸控件)
    legacy = {"panelNav", "panelTitle", "panelCloseBtn", "panelDivider",
              "pageSubtitle", "modelInfo", "settingLabel", "settingCheck",
              "settingCombo", "settingInput", "settingSpin", "settingSlider",
              "personaList"}
    assert not (legacy & claimed), f"旧 objectName 复活: {legacy & claimed}"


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
        assert got == t["overlay_bg"], \
            f"{mode} 抽屉底未绘制: {pt} 取到 {got}, 期望 {t['overlay_bg']}"


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_card_is_distinguishable_from_container(panel, mode):
    """卡片必须与它所在的容器层可区分(浅色曾同为 #ffffff, 差值 = 0)"""
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QWidget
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
        assert light_px == dt.LIGHT_BASE.overlay_bg
        assert dark_qss != light_qss, "切主题后样式表没重新生成"
    finally:
        styles.set_theme("night")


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
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QWidget
    from src.gui.glass_decor import CONTAINER_NAMES

    assert panel.testAttribute(Qt.WA_StyledBackground), "抽屉根节点未设 WA_StyledBackground"
    for name in CONTAINER_NAMES:
        for w in panel.findChildren(QWidget, name):
            assert w.testAttribute(Qt.WA_StyledBackground), \
                f"容器契约控件 {name} 未设 WA_StyledBackground"


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_header_is_themed(panel, mode):
    """抽屉标题条必须真的画出底色(bg_hover)

    y=20 是标题行内的空白处(避开文字与关闭键), y=60 在标题行下方(内容区)。
    """
    from src.gui import styles
    styles.set_theme_mode(mode)
    panel.apply_theme()
    panel.grab()  # 触发布局

    hdr_px = _pixel(panel, 300, 20)
    below_px = _pixel(panel, 300, 60)
    assert hdr_px != below_px, f"{mode} 标题条未绘制(与内容区同为 {hdr_px})"
    if mode == "light":
        # 浅色 bg_hover 不透明, 可直接钉住取值; 深色是半透明白纱需合成, 只查差异
        assert hdr_px == styles.resolved_tokens()["bg_hover"]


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
