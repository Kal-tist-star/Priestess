"""玻璃 QSS 合成器测试（v3「台面」口径）

v3 换了整套视觉语言（实心面 / 单主色 / 无渐变 / 无光晕 / 两档圆角），
旧版这一整个文件是 **v2 配方快照**：逐字断言渐变角度、气泡尖角、双缘描边、
光斑表达式。那些规格已经不存在了，断言留在那儿只会锁住一个被废弃的设计。

重写后保留的是**意图**，不是旧数值：
  1. 契约名齐全（一条都不能少 —— 少了控件就掉回原生样式）；
  2. 两条气泡/输入行/图标栏的色**来自令牌**，且深浅两档都跑（深色下
     bg_container 与 bg_card 同值，只查一档看不出"用错令牌"）；
  3. 几何量受控（圆角只取 radius 令牌或明确列出的派生值；padding/width
     也在白名单内 —— 变异"把 7px 16px 改成 40px"必须红）；
  4. 字号必须由契约下发，且气泡与 markdown 正文同一个档（body 15）。

已知盲区：三位 hex 与命名色（当前 QSS 不产出）。
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _strip_qss_comments(qss):
    """去掉 QSS 注释 —— **注释不是样式**，不该被门禁当成声明扫

    历史教训（保留）：`width:` 的正则会一路吞到下一个分号，于是注释里一句
    "那 20 个像素"被读成 `width: 20` 假红。门禁扫的是"下发了什么样式"，
    不是"文件里出现过什么字"。
    """
    return re.sub(r"/\*.*?\*/", "", qss, flags=re.S)


def _body(qss, sel):
    m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", qss)
    assert m, f"规则缺失: {sel}"
    return m.group(1)


def test_qss_uses_accent_from_tokens():
    """双组合（flare/dark + kelsier/light）覆盖 hex 与 rgba 两个盲区"""
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    for persona, mode in (("flare", "dark"), ("kelsier", "light")):
        t = dt.resolve(persona, mode)
        qss = glass_qss(t)
        assert t["primary"] in qss, f"{persona}/{mode} 角色色没进 QSS"
        # 用户气泡的实心底就是角色色本身（v3：两档 stop 同色，气泡是实心色块）
        assert t["bubble_me_stops"][0] in qss, f"{persona}/{mode} 气泡底没取角色色"


def test_qss_light_mode_differs():
    """浅色档必须真的换一套值 —— 不是把深色的 half-alpha 调一调"""
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    dark = glass_qss(dt.resolve("silver_wolf", "dark"))
    light = glass_qss(dt.resolve("silver_wolf", "light"))
    assert dark != light
    assert dt.resolve("silver_wolf", "dark")["bg_start"] not in light


def test_all_contract_names_present():
    """所有契约 objectName 至少出现一次（少一条 = 那个控件掉回原生样式）"""
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import CONTAINER_NAMES, OBJECT_NAMES, glass_qss
    qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    missing = [n for n in OBJECT_NAMES if f"#{n}" not in qss]
    missing += [n for n in CONTAINER_NAMES if f"#{n}" not in qss]
    assert not missing, f"契约名缺失: {missing}"


def test_required_subrules_present():
    """每条已知子规则必须逐字存在

    只看父规则会漏掉 `::handle:hover` / `::indicator:checked` 这类子规则 ——
    删掉它们父规则仍在，测试照样绿（v2 变异测试 13 处中 7 处这样存活）。
    选择器后面必须紧跟 `{` 或 `,`，否则 "#GlassTab QTabBar::tab" 会被
    "…tab:selected" 前缀碰撞骗过。
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    required = [
        "#GlassSurface", "#GlassCard", "#GlassSectionTitle",
        "#GlassPrimaryBtn", "#GlassPrimaryBtn:hover",
        "#GlassSecondaryBtn", "#GlassSecondaryBtn:hover",
        "#GlassInput", "#GlassInput:focus", "#GlassInput QAbstractItemView",
        "#GlassSwitch", "#GlassSwitch::indicator", "#GlassSwitch::indicator:checked",
        "#GlassTab::pane", "#GlassTab QTabBar::tab", "#GlassTab QTabBar::tab:selected",
        "#GlassScroll", "#GlassScroll QScrollBar:vertical",
        "#GlassScroll QScrollBar::handle:vertical",
        "#GlassScroll QScrollBar::handle:vertical:hover",
        "#GlassScroll QScrollBar::add-line", "#GlassScroll QScrollBar::sub-line",
        "#GlassSlider::groove:horizontal", "#GlassSlider::handle:horizontal",
        "#GlassSlider::sub-page:horizontal",
        "#GlassProgress", "#GlassProgress::chunk",
        "#GlassNav", "#GlassNav::item", "#GlassNav::item:hover",
        "#GlassNav::item:selected",
        "QWidget#settingsPanel", "#panelHeader",
        "#GlassDrawerSurface",
        "#GlassRail", "#GlassRailItem",
        "#GlassRailItem:hover", "#GlassRailItem:checked",
        "#GlassDrawerTitle",
        "#GlassUserBubble", "#GlassAiBubble",
        "#GlassBubbleTime",
        "#inputContainer",
        "#GlassIconBtn", "#GlassIconBtn:hover", "#GlassIconBtn:checked",
        "#GlassSendBtn", "#GlassSendBtn:hover",
        "#GlassInputHint", '#GlassInputHint[over="true"]',
        "#GlassCallStatus", "#GlassThinkingLabel",
        "#GlassStopBtn", "#GlassStopBtn:hover", "#GlassStopBtn:pressed",
    ]
    missing = [s for s in required if not re.search(re.escape(s) + r"\s*[,{]", qss)]
    assert not missing, f"子规则缺失: {missing}"


def test_geometry_values_are_derived_or_whitelisted():
    """几何量门禁：border-radius 只能取 radius 令牌或明确列出的派生值

    两个方向都查：不得出现未授权数值；令牌必须真被消费（否则"规则整条删掉、
    只在注释里留一句 border-radius: 12px"就能假绿）。
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    # 派生值：滚动条槽/条 3、开关指示器 4、滑块柄 7（14px 手柄之半）、
    # groove 2、气泡尖角 3（bubble_tail）、min-height 32（滚动拇指）
    DERIVED = {2, 3, 4, 7}
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        qss = _strip_qss_comments(glass_qss(t))
        allowed = set(t["radius"].values()) | DERIVED
        found = {int(m) for m in re.findall(r"border-radius:\s*(\d+)px", qss)}
        assert found <= allowed, f"{mode} 圆角出现未授权数值: {sorted(found - allowed)}"
        for key in ("card", "button", "input"):
            assert f"border-radius: {t['radius'][key]}px" in qss, \
                f"{mode} radius[{key}] 令牌未被消费"


def test_non_radius_geometry_is_whitelisted():
    """非圆角几何量（padding/width/height/margin）只能取白名单内的值

    变异"滚动条 width 8px→20px"、"主按钮 padding 7px 16px→40px"必须红。
    圆角不在此列 —— 它由 test_geometry_values_are_derived_or_whitelisted
    以更严的口径单独把关（否则滚动条 width 的 8px 会合法化"GlassCard 圆角写死 8"）。
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    ALLOWED = {"0", "1px", "2px", "3px", "4px", "5px", "6px", "7px", "8px",
               "9px", "10px", "12px", "13px", "14px", "16px", "18px", "20px",
               "24px", "28px", "32px", "-5px", "-6px"}
    PROPS = ("padding", "width", "height", "margin", "min-height")
    for mode in ("dark", "light"):
        qss = _strip_qss_comments(glass_qss(dt.resolve("silver_wolf", mode)))
        bad = set()
        for prop in PROPS:
            # (?<![-\w]) 防 "height" 命中 "min-height" 的尾巴
            for m in re.finditer(rf"(?<![-\w]){prop}:\s*([^;]+);", qss):
                for val in re.findall(r"-?\d+px|-?\d+", m.group(1)):
                    if val not in ALLOWED:
                        bad.add(f"{prop}: {val}")
        assert not bad, f"{mode} 未授权几何量: {sorted(bad)}"


def test_key_rules_use_the_expected_token():
    """关键项必须取"预期那个"令牌，而不是仅仅"某个"令牌

    变异"次按钮文字 text_secondary→text_primary"必须红。
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss

    # 必须双模式都跑（深色下 bg_container 与 bg_card 同值，只查一档看不出用错令牌）
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        qss = glass_qss(t)

        assert f"background: {t['bg_container']}" in _body(qss, "#GlassSurface"), mode
        # 抽屉内容面：不透明 overlay_bg，边框朝图标栏那一侧
        ds = _body(qss, "#GlassDrawerSurface")
        assert f"background: {t['overlay_bg']}" in ds, mode
        assert "border-right:" in ds, mode
        assert f"background: {t['bg_card']}" in _body(qss, "#GlassCard"), mode
        assert f"color: {t['text_secondary']}" in _body(qss, "#GlassSecondaryBtn"), mode
        assert f"color: {t['text_primary']}" in _body(qss, "#GlassSectionTitle"), mode
        assert f"color: {t['text_primary']}" in _body(qss, "#GlassSwitch"), mode
        assert f"background: {t['bg_input']}" in _body(qss, "#GlassInput"), mode
        assert f"color: {t['text_secondary']}" in _body(qss, "#GlassNav::item"), mode
        assert f"color: {t['text_primary']}" in _body(qss, "#GlassNav::item:selected"), mode

        # 图标栏：分隔线在右缘（镜像到左边就成了朝聊天区的一条散线）
        rail = _body(qss, "#GlassRail")
        assert f"background: {t['bg_container']}" in rail, mode
        assert "border-right: 1px solid" in rail, mode
        # v3：选中态是"淡角色色底 + 角色色图标"，**没有**左缘 2px 光条
        checked = _body(qss, "#GlassRailItem:checked")
        assert f"color: {t['primary']}" in checked, mode
        assert "border-left" not in checked, f"{mode} v3 不该有左缘光条"

        # 滚动条拇指悬停取提示色（不是角色色 —— 角色色留给"当前项"）
        assert f"background: {t['text_hint']}" in \
            _body(qss, "#GlassScroll QScrollBar::handle:vertical:hover"), mode

        # 抽屉根节点必须不透明的 overlay_bg（半透明的话下层气泡会透上来）
        panel_body = _body(qss, "QWidget#settingsPanel")
        assert f"background: {t['overlay_bg']}" in panel_body, mode
        assert "rgba" not in panel_body.split("background:")[1].split(";")[0], \
            f"{mode} 抽屉底半透明 —— 下层聊天气泡会透上来"

        # 气泡：v3 是**实心底**，没有渐变、没有尖角
        ub = _body(qss, "#GlassUserBubble")
        assert f"background: {t['bubble_me_stops'][0]}" in ub, mode
        assert f"color: {t['bubble_me_text']}" in ub, mode
        assert "qlineargradient" not in ub, f"{mode} v3 气泡不该有渐变"
        # 两条气泡同一档字号（body）；v2 的 sub 档会让用户气泡比 AI 小一圈
        assert f"font-size: {t['font_sizes']['body']}px" in ub, mode
        assert f"font-size: {t['font_sizes']['body']}px" in _body(qss, "#GlassAiBubble"), mode

        # 发送键 = 角色色实心 + 对白字
        sb = _body(qss, "#GlassSendBtn")
        assert f"background: {t['bubble_me_stops'][0]}" in sb, mode
        assert f"color: {t['bubble_me_text']}" in sb, mode

        # 工具键：幽灵键（透明底 + 提示色），hover 才出底
        ib = _body(qss, "#GlassIconBtn")
        assert "background: transparent" in ib, mode
        assert f"color: {t['text_hint']}" in ib, mode
        assert f"background: {t['bg_hover']}" in _body(qss, "#GlassIconBtn:hover"), mode
        assert f"color: {t['text_primary']}" in _body(qss, "#GlassIconBtn:hover"), mode

        # 输入行容器：容器面 + 顶缘分隔线，**没有**圆角（它是一条通栏）
        ic = _body(qss, "#inputContainer")
        assert f"background: {t['bg_container']}" in ic, mode
        assert "border-top:" in ic, mode
        assert "border-radius" not in ic, f"{mode} v3 输入条不该有圆角"

        # 字数统计：提示档；超限走动态属性选择器切 error
        assert f"color: {t['text_hint']}" in _body(qss, "#GlassInputHint"), mode
        assert f"color: {t['error']}" in _body(qss, '#GlassInputHint[over="true"]'), mode


def test_bubble_fonts_scale_from_one_source():
    """两条气泡契约的字号必须同步缩放，且随 scale 一起变

    v3 起 markdown 正文与气泡契约同为 body 档（`markdown_renderer.
    _get_base_font_size()` 走 chat_font_px(FONT_SIZES["body"])）—— 那边若退回
    sub 档，AI 气泡会比用户气泡小一圈、而且宽度会按 15px 量、按 13px 排。
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    t = dt.resolve("silver_wolf", "dark")

    def _fs(qss, sel):
        m = re.search(r"font-size:\s*(\d+)px", _body(qss, sel))
        assert m, f"{sel} 没有由契约下发字号"
        return int(m.group(1))

    base = glass_qss(t, 1.0)
    big = glass_qss(t, 1.25)
    # 两条气泡必须**同一个**字号（v2 的两档是 13/15，同屏并排一眼就看出大小差）
    assert _fs(base, "#GlassUserBubble") == _fs(base, "#GlassAiBubble")
    # 且必须跟着 scale 一起变（钉死绝对值会让"改成写死 15px"这种退化蒙混过关）
    assert _fs(big, "#GlassUserBubble") > _fs(base, "#GlassUserBubble")
    assert _fs(big, "#GlassUserBubble") == _fs(big, "#GlassAiBubble")
    # 缩放后的字号必须落在 body 档的合理邻域（15 * 1.25 附近，允许取整差 1）
    body = t["font_sizes"]["body"]
    for scale in (1.0, 1.25):
        want = body * scale
        got = _fs(base if scale == 1.0 else big, "#GlassUserBubble")
        assert abs(got - want) <= 1, f"scale={scale} 字号 {got} 偏离 body 档 {want}"

    # markdown 正文与契约同源
    from src.utils.markdown_renderer import _get_base_font_size
    from src.gui.styles import chat_font_px
    assert _get_base_font_size() == chat_font_px(dt.FONT_SIZES["body"])


def test_drawer_and_header_are_themed_in_both_modes():
    """抽屉面与角色头部必须跟着主题走"""
    from src.gui import design_tokens as dt
    from src.gui.styles import get_persona_header_style, get_titlebar_style, set_theme
    for mode in ("dark", "light"):
        set_theme("day" if mode == "light" else "night")
        t = dt.resolve("silver_wolf", mode)
        assert t["bg_container"] in get_persona_header_style(), mode
        assert t["bg_container"] in get_titlebar_style(), mode


def test_primary_surfaces_readable_in_light_mode():
    """浅色档下"角色色实心 + 白字"的对比度必须过 4.5:1

    v3 的气泡/发送键/主按钮全部是实心底 —— 白字落在浅色角色色上是最容易
    掉到 3:1 的地方（v2 有渐变与描边兜着，v3 没有）。
    """
    from src.gui import design_tokens as dt
    for key in dt.ACCENTS:
        t = dt.resolve(key, "light")
        for surface, ink in ((t["bubble_me_stops"][0], t["bubble_me_text"]),):
            ratio = dt.contrast_ratio(surface, ink)
            assert ratio >= 4.5, f"{key} 浅色气泡 {surface} on {ink} = {ratio:.2f}"


def test_no_gradient_or_glow_in_the_contract():
    """v3 的硬约束：整个契约里不许出现渐变/阴影/光晕

    这是"一屏一个主张"最容易被一点点加回来的地方 —— 每次都说"就一处".
    """
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    for mode in ("dark", "light"):
        qss = _strip_qss_comments(glass_qss(dt.resolve("silver_wolf", mode)))
        for banned in ("qlineargradient", "box-shadow", "text-shadow", "drop-shadow"):
            assert banned not in qss, f"{mode} 契约里出现了 {banned}"
