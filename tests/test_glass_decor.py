"""玻璃 QSS 合成器测试(纯字符串生成, 可无 QApplication 运行)

已知盲区: 三位 hex 与命名色（当前 QSS 不产出）
"""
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
        # 注释里出现的色值不算数(QSS 注释不是样式) —— 否则注释无法引用色号,
        # 且真正的硬编码色可以藏进注释躲过扫描
        body = re.sub(r"/\*.*?\*/", "", qss, flags=re.S)
        # 契约: 只允许 tokens 里的值(不得出现样式函数硬编码的裸露色值)
        hexes = set(re.findall(r"#[0-9a-fA-F]{6}", body))
        allowed = set()
        for v in t.values():
            if isinstance(v, str) and v.startswith("#"):
                allowed.add(v)
            if isinstance(v, tuple):
                allowed.update(x for x in v if isinstance(x, str))
        assert hexes <= allowed, f"{persona}/{mode} 硬编码色: {hexes - allowed}"
        # rgba 盲区: 派生色只允许 token 现值 + 本模块实际派生的那一档 alpha
        found_rgba = set(re.findall(r"rgba?\([^)]*\)", body))
        allowed_rgba = {v for v in t.values() if isinstance(v, str) and v.startswith("rgba(")} \
                     | {_rgba_from_hex(t["primary"], 0.10),
                        _rgba_from_hex(t["primary"], dt.AI_BUBBLE_BORDER_ALPHA)}
        assert found_rgba <= allowed_rgba, f"{persona}/{mode} 硬编码 rgba: {found_rgba - allowed_rgba}"


def test_qss_light_mode_differs():
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    dark = glass_qss(dt.resolve("silver_wolf", "dark"))
    light = glass_qss(dt.resolve("silver_wolf", "light"))
    assert dark != light
    assert dt.LIGHT_BASE.bg_card in light


def test_all_contract_names_present():
    """契约名必须都出现在生成的 QSS 里(P3 复用契约, 防漏)

    双向核对: 正向 每个契约名都得有样式(漏写样式); 反向 QSS 里不得有契约外
    的 #id 选择器(防私增/防 OBJECT_NAMES 被删项后检查集静默缩小)。

    反向检查已从 `#Glass\\w+` 放宽到任意 `#id`: P2-3c 引入的容器契约
    (settingsPanel/panelHeader) 不带 Glass 前缀, 旧正则对它们完全失明。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import CONTAINER_NAMES, OBJECT_NAMES, glass_qss
    qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    for name in OBJECT_NAMES + CONTAINER_NAMES:
        assert f"#{name}" in qss, name
    # 先剥掉色值再收集 #id —— 否则 #ffffff 之类会被当成选择器
    stripped = re.sub(r"#[0-9a-fA-F]{3,8}\b", "", qss)
    used = set(re.findall(r"#([A-Za-z_]\w*)", stripped))
    allowed = set(OBJECT_NAMES) | set(CONTAINER_NAMES)
    assert used <= allowed, f"契约外选择器: {used - allowed}"


def test_required_subrules_present():
    """每条已知子规则必须逐字存在

    P2-3c 封口: 原 test_all_contract_names_present 只看 "#GlassX" 是否出现,
    父规则在就绿 —— 删掉 :focus / ::indicator:checked / ::item:selected 这类
    子规则不会让它变红(变异测试 13 处中 7 处存活, 子规则删除是主因之一)。
    """
    import re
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
        "#GlassScroll QScrollBar::add-line", "#GlassScroll QScrollBar::sub-line",
        "#GlassSlider::groove:horizontal", "#GlassSlider::handle:horizontal",
        "#GlassSlider::sub-page:horizontal",
        # P3A-5: 记忆视图的进度条(原先进度条走旧主题的 get_progress_bar_style)
        "#GlassProgress", "#GlassProgress::chunk",
        "#GlassNav", "#GlassNav::item", "#GlassNav::item:hover",
        "#GlassNav::item:selected",
        "QWidget#settingsPanel", "#panelHeader",
        "#GlassDrawerSurface",
        # P3A-3 图标栏(Rail): 选中态是 :checked(QPushButton), 不是 ::item:selected
        "#GlassRail", "#GlassRailItem",
        "#GlassRailItem:hover", "#GlassRailItem:checked",
        # P3A-6: 抽屉 chrome 标题(四只抽屉统一取令牌 primary)
        "#GlassDrawerTitle",
        # P3B 聊天气泡
        "#GlassUserBubble", "#GlassAiBubble",
        "#GlassBubbleTime",
    ]
    # 必须要求选择器后面紧跟 "{" 或 "," —— 纯子串检查会被前缀碰撞骗过:
    # "#GlassTab QTabBar::tab:selected" 里含有 "#GlassTab QTabBar::tab",
    # 于是把父规则整条删掉测试依然全绿(变异测试实测漏网)。
    missing = [s for s in required if not re.search(re.escape(s) + r"\s*[,{]", qss)]
    assert not missing, f"子规则缺失: {missing}"


def test_geometry_values_are_derived_or_whitelisted():
    """几何量门禁: border-radius 只能取 radius 令牌或明确列出的派生值

    P2-3c 封口: 颜色早有门禁, 几何量此前零防护 —— 变异测试里把 GlassCard
    圆角写死成 8px 全绿存活。两个方向都查: 不得出现未授权数值; 令牌必须真被消费。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    # 派生值: 滚动条槽/条 4, 开关指示器 5, 滑块柄 7(取 14px 手柄之半), groove 2
    DERIVED = {2, 4, 5, 7}
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        qss = glass_qss(t)
        allowed = set(t["radius"].values()) | DERIVED
        found = {int(m) for m in re.findall(r"border-radius:\s*(\d+)px", qss)}
        assert found <= allowed, f"{mode} 圆角出现未授权数值: {sorted(found - allowed)}"
        for key in ("card", "button", "input"):
            assert f"border-radius: {t['radius'][key]}px" in qss, \
                f"{mode} radius[{key}] 令牌未被消费"


def test_non_radius_geometry_is_whitelisted():
    """非圆角几何量(padding/width/height/margin)只能取白名单内的值

    P2-3c 封口: 变异"滚动条 width 8px→20px"、"主按钮 padding 7px 16px→40px"
    此前全绿存活。圆角不在此列 —— 它由上一条以更严的口径单独把关(否则滚动条
    width 的 8px 会把"GlassCard 圆角写死 8px"合法化)。
    要改这里说明你在动设计系统的间距/尺寸, 请连同规格一并更新。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    ALLOWED = {"0", "2px", "4px", "5px", "6px", "7px", "8px", "10px",
               "12px", "14px", "16px", "24px", "-5px"}
    PROPS = ("padding", "width", "height", "margin", "min-height")
    for mode in ("dark", "light"):
        qss = glass_qss(dt.resolve("silver_wolf", mode))
        bad = set()
        for prop in PROPS:
            # (?<![-\w]) 防 "height" 命中 "min-height" 的尾巴
            for m in re.finditer(rf"(?<![-\w]){prop}:\s*([^;]+);", qss):
                for val in re.findall(r"-?\d+px|-?\d+", m.group(1)):
                    if val not in ALLOWED:
                        bad.add(f"{prop}: {val}")
        assert not bad, f"{mode} 未授权几何量: {sorted(bad)}"


def test_key_rules_use_the_expected_token():
    """关键项必须取"预期那个"令牌, 而不是仅仅"某个"令牌

    P2-3c 封口: 变异"次按钮文字 text_secondary→text_primary"此前全绿存活。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss

    def body(qss, sel):
        m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", qss)
        assert m, f"规则缺失: {sel}"
        return m.group(1)

    # 必须双模式都跑: 深色下 bg_container 与 bg_card 同值, 只查深色时"用错令牌"
    # 看不出来(变异测试实测: 把 #GlassSurface 的 bg_container 换成 bg_card 全绿存活)
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        qss = glass_qss(t)
        assert f"background: {t['bg_container']}" in body(qss, "#GlassSurface"), mode
        # 抽屉内容面: 必须不透明 overlay_bg(同 settingsPanel), 边框与圆角朝图标栏那一侧
        # (变异实测: border-right→border-left、圆角翻到左上/左下、overlay_bg→bg_card 全绿存活)
        ds = body(qss, "#GlassDrawerSurface")
        assert f"background: {t['overlay_bg']}" in ds, mode
        assert "border-right:" in ds, mode
        assert f"border-top-right-radius: {t['radius']['drawer']}px" in ds, mode
        assert f"border-bottom-right-radius: {t['radius']['drawer']}px" in ds, mode
        assert f"background: {t['bg_card']}" in body(qss, "#GlassCard"), mode
        assert f"color: {t['text_secondary']}" in body(qss, "#GlassSecondaryBtn"), mode
        assert f"color: {t['text_primary']}" in body(qss, "#GlassSectionTitle"), mode
        assert f"color: {t['text_primary']}" in body(qss, "#GlassSwitch"), mode
        assert f"background: {t['bg_input']}" in body(qss, "#GlassInput"), mode
        assert f"color: {t['text_secondary']}" in body(qss, "#GlassNav::item"), mode
        assert f"color: {t['primary']}" in body(qss, "#GlassNav::item:selected"), mode
        # 图标栏: 分隔线必须在右缘(镜像到左边就成了朝聊天区的一条散线), 选中态的
        # 左缘条必须是角色色 —— 变异"border-right→border-left""角色色→光斑色"实测存活。
        # 必须连值一起钉: 只查 "border-right:" 属性名的话, 把值改成非法串
        # (如 "1px x solid", Qt 会整条丢弃 → 分隔线消失)依然全绿(变异实测存活)。
        rail = body(qss, "#GlassRail")
        assert f"background: {t['bg_container']}" in rail, mode
        assert "border-right: 1px solid" in rail, mode
        assert f"border-left: 2px solid {t['primary']}" in body(qss, "#GlassRailItem:checked"), mode
        # 抽屉根节点必须用不透明的 overlay_bg
        panel_body = body(qss, "QWidget#settingsPanel")
        assert f"background: {t['overlay_bg']}" in panel_body, mode
        assert "rgba" not in panel_body.split("background:")[1].split(";")[0], \
            f"{mode} 抽屉底半透明 —— 下层聊天气泡会透上来(P2-3c 实测回归)"
        # 气泡渐变的坐标必须来自令牌角度(消费点门禁): 只看函数单测的话,
        # 把 glass_qss 里写成 bubble_gradient_line(90) 仍全绿(审查变异实测存活)
        from src.gui.design_tokens import bubble_gradient_line as _bgl
        _gx1, _gy1, _gx2, _gy2 = _bgl()
        ub = body(qss, "#GlassUserBubble")
        assert f"qlineargradient(x1:{_gx1}, y1:{_gy1}, x2:{_gx2}, y2:{_gy2}" in ub, mode
        assert f"stop:0 {t['bubble_me_stops'][0]}" in ub and \
               f"stop:1 {t['bubble_me_stops'][1]}" in ub, mode
        # 字号必须由契约给: 内联 font-size 随换皮删除后, 用户气泡回落到控件字体
        # 13pt(≈17.3px), 而 AI 气泡的文字来自 markdown HTML 的显式 13px ——
        # 同屏并排时用户气泡明显大一圈(P3B-4 实测)
        assert f"font-size: {t['font_sizes']['sub']}px" in ub, mode
        assert f"font-size: {t['font_sizes']['sub']}px" in body(qss, "#GlassAiBubble"), mode


def test_bubble_fonts_scale_from_one_source():
    """两条气泡契约的字号必须同步缩放, 且与聊天区字号出口 styles.chat_font_px() 同值

    P3C-2: 换皮后用户气泡走 QSS 的 13px, AI 气泡的文字走 markdown HTML 的
    显式 px, 时间戳走 QFont —— 三套尺子。这条把契约侧钉到唯一出口上, 并覆盖
    用户字号 10~24 全档(数值上界由 set_base_font_size 自己 clamp)。

    本机离屏平台**没有字体**画不出字也量不到墨迹, 所以断的是**声明值**:
    QSS 里的 font-size 字面量 —— 确定性, 不依赖字体库。

    变异实测: 把 glass_qss 的 scale 写死 1.0(忽略入参) → 本用例红。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui import styles
    from src.gui.glass_decor import glass_qss

    def font_px(qss, sel):
        m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", qss)
        assert m, f"规则缺失: {sel}"
        fm = re.search(r"font-size:\s*(\d+)px", m.group(1))
        assert fm, f"{sel} 没有 font-size"
        return int(fm.group(1))

    t = dt.resolve("silver_wolf", "dark")
    # 默认 scale=1.0 必须保持设计稿原值 —— 默认口径一变, 既有门禁
    # (test_key_rules_use_the_expected_token 的 13px 字面量)整片漂移
    default_qss = glass_qss(t)
    assert font_px(default_qss, "#GlassUserBubble") == dt.FONT_SIZES["sub"]
    assert font_px(default_qss, "#GlassAiBubble") == dt.FONT_SIZES["sub"]

    try:
        for base in range(10, 25):
            styles.set_base_font_size(base)
            want = styles.chat_font_px()
            assert want == dt.scaled_px(t["font_sizes"]["sub"], base), base
            qss = glass_qss(t, styles.get_base_font_size() / dt.DESIGN_BASE_PX)
            u, a = font_px(qss, "#GlassUserBubble"), font_px(qss, "#GlassAiBubble")
            assert u == a == want, \
                f"base={base}: 用户气泡 {u}px / AI 气泡 {a}px / 出口 {want}px 三处不一致"
    finally:
        styles.set_base_font_size(13)


def test_drawer_and_header_are_themed_in_both_modes():
    """抽屉与标题条在深浅两色下都必须有色 —— 缺失即透明穿帮"""
    import re
    from src.gui import design_tokens as dt
    from src.gui.glass_decor import glass_qss
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        qss = glass_qss(t)
        assert re.search(r"QWidget#settingsPanel\s*\{[^}]*background:\s*[^;]+;", qss), mode
        assert re.search(r"#panelHeader\s*\{[^}]*background:\s*[^;]+;", qss), mode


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
        glow = re.search(r"#GlassPrimaryBtn \{\s*background: (rgba?\([^)]+\))", qss)
        assert glow, key
        bg = _blend_over(glow.group(1), dt.LIGHT_BASE.bg_card)
        ratio = dt.contrast_ratio(t["primary"], bg)
        assert ratio >= 3.0, f"{key} light 主按钮文字对比不足: {ratio:.2f} (bg {bg})"

    # 深色模式: 光斑保持令牌原值
    dark_qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    assert dt.ACCENTS["silver_wolf"].primary_glow in dark_qss
