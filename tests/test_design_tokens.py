"""设计令牌层测试（纯 Python，不依赖 Qt）

2026-11-02 迁到视觉语言 v3「台面」（用户拍板；旧 v2「墨空/纸窗」+ 玻璃/星空/渐变作废）。
v3 的令牌口径与 v2 的差异，就是本文件这一轮改写的全部理由：

- **单色实底**：一套底座只有一个底色，`bg_start == bg_end`（深 #0E0F11 / 浅 #F4F2EE），
  主底渐变退场（`BG_ANGLE`/`bg_gradient_line` 仍保留给渲染契约）。
- **实心气泡**：所有角色 `bubble_me_stops` 两端同色、文字纯白，130° 渐变不再驱动气泡。
- **角色不再覆盖底色**：`bg_override` 全为 `None`，五个角色共享同一张台面。
- **氛围/玻璃五字段退场**：`ambient_tint`/`ambient_warm`/`glass_sheen` 沦为全透明占位，
  `glass_edge_*` 只保留字段（仍受色值格式契约管）。字段不删只为兼容消费方。
- **形状收圆**：RADIUS 10/10/3/8/10/0、SPACING 8 档、FONT_SIZES 增 display/title，
  `EMPHASIS_TEXT` 只走白/黑两选一（#FFFFFF）。

⚠️ v2 的数值快照（#1e2433 / #6f7bff / RADIUS 16 / EMPHASIS_TEXT #100f0f / 玻璃双缘不变量…）
**不是 bug，是被作废的规格**。改写原则是「保留判据、换掉数值」：能继续防住真问题的断言
一个都没删；确实失去 v3 对应物的，改成结构性约束（字段存在 / 恒为占位 / 不变量），
并在原位写清为什么退场。
"""
import os
import re as _re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import design_tokens as dt

_RGBA_RE = _re.compile(r"rgba\((\d+),(\d+),(\d+),([0-9.]+)\)")


def _is_hex(c) -> bool:
    return isinstance(c, str) and c.startswith("#") and len(c) == 7


def _is_rgba(c) -> bool:
    return isinstance(c, str) and c.startswith("rgba(") and bool(_RGBA_RE.fullmatch(c))


def _rgba_alpha(c: str) -> float:
    m = _RGBA_RE.fullmatch(c)
    assert m, f"不是 rgba(...) 形式: {c!r}"
    return float(m.group(4))


def test_bases_exist_and_differ():
    """v3「台面」: 两套底座各自单一实底，且深浅两套必须不同（否则主题切换无感）"""
    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        assert base.bg_start == base.bg_end, f"v3 是单色实底, 不该再有渐变对: {base.bg_start} != {base.bg_end}"
    assert dt.DARK_BASE.bg_start == "#0E0F11"
    assert dt.LIGHT_BASE.bg_start == "#F4F2EE"
    for field in ("bg_start", "bg_end", "bg_card", "text_primary", "border"):
        assert getattr(dt.DARK_BASE, field) != getattr(dt.LIGHT_BASE, field)


def test_every_project_persona_has_an_accent():
    """每个**已注册人设**都要有配色档 —— 缺一个, 那个角色就会被静默染成银狼色

    2026-10-30: 大肥鱼接入桌宠后这条从"钉死四个 slug"改成"对着人设表核对"。
    原来写死 `{"silver_wolf", ...}` 只是当时恰好四个人设; 加角色时它红, 但红的是
    "字面量过时了", 不是"有人忘了配色" —— 判据没盯着真正要防的那件事。现在改成
    从 `config.persona_manager` 拿全量人设名, 反查 ACCENTS 的 label, 少一个就红。
    """
    from src.models.persona import PersonaManager

    names = {p.name for p in PersonaManager().get_all_personas()}
    labelled = {a.label for a in dt.ACCENTS.values()}
    assert names <= labelled, f"这些人设没有配色档, 会被静默染成默认色: {sorted(names - labelled)}"
    # 键与项目 slug 一致(kelsier, 非 kaltsit)
    assert set(dt.ACCENTS) >= {"silver_wolf", "flare", "kelsier", "puresis", "dafeiyu"}
    assert len({a.label for a in dt.ACCENTS.values()}) == len(dt.ACCENTS)  # label 唯一, 中文名解析无歧义


def test_primary_values_pinned():
    """v3 主色（点缀/选中态）与浅色加深版定点钉死

    v2 的主色（#6f7bff / #2ee6d6 / #b9c2c9 / #a98cf0）随「墨空」退场。
    v3 的口径是：深色 primary 要亮到能在 #0E0F11 上做选中态（≥4.5:1），
    浅色 light_primary 要深到能在纸白上读得清。对比度本身由
    `test_bases_pinned_and_gates_derived` 的派生门禁守，这里只钉取值（防串色）。
    """
    assert {k: a.primary for k, a in dt.ACCENTS.items()} == {
        "silver_wolf": "#8B94FF", "flare": "#3FD3C4", "kelsier": "#B6C4CC",
        "puresis": "#B49BFF", "dafeiyu": "#6FB6F2",
    }
    assert {k: a.light_primary for k, a in dt.ACCENTS.items()} == {
        "silver_wolf": "#3F49C4", "flare": "#0B746C", "kelsier": "#4A5A63",
        "puresis": "#6A48C8", "dafeiyu": "#1F6FB5",
    }
    # 浅色档必须是加深版（更暗 = 在纸底上才有对比度）
    for key, a in dt.ACCENTS.items():
        assert dt.relative_luminance(a.light_primary) < dt.relative_luminance(a.primary), key


def test_identity_fields_pinned():
    """角色身份区分字段（非 primary 部分）定点钉死, 防复制粘贴串色

    v3 语义变更（相对 v2）：`bubble_me_stops` 两端同色（实心气泡），`light_bubble_me_stops`
    同理；`secondary`/`tertiary` 被重做成低饱和挑染，与 v2 的高饱和点缀不是一个体系。
    用户气泡文字统一 #FFFFFF —— 底色深到这个程度（对白字 4.87~7.16），不再有
    "浅色气泡要配深字"的角色分支（v2 的流萤 #03221f 特例随渐变一起消失）。
    """
    w, f, k, p, d = (dt.ACCENTS[s] for s in
                     ("silver_wolf", "flare", "kelsier", "puresis", "dafeiyu"))
    assert (w.secondary, w.tertiary) == ("#7C8A9A", "#B9C2CC")
    assert (f.secondary, f.tertiary) == ("#9A8F6E", None)
    assert (k.secondary, k.tertiary) == ("#7E8F86", "#A89362")
    assert (p.secondary, p.tertiary) == ("#C9C2D8", None)
    assert (d.secondary, d.tertiary) == ("#9FB3C2", "#7FD6E8")

    assert w.emphasis_stops == ("#4A54D2", "#3F49C4")
    assert f.emphasis_stops == ("#0E7A72", "#0C7F76")
    assert k.emphasis_stops == ("#4A5A63", "#3B4A52")
    assert p.emphasis_stops == ("#6A48C8", "#553A9E")
    assert d.emphasis_stops == ("#1F6FB5", "#175A93")
    assert w.light_emphasis_stops == ("#3F49C4", "#3340A8")
    assert f.light_emphasis_stops == ("#0C7F76", "#0A6A63")
    assert k.light_emphasis_stops == ("#4A5A63", "#3B4A52")
    assert p.light_emphasis_stops == ("#6A48C8", "#553A9E")
    assert d.light_emphasis_stops == ("#1F6FB5", "#175A93")

    # v3 实心气泡（四+一角色全钉, 防串色）
    assert w.bubble_me_stops == ("#4A54D2", "#4A54D2")
    assert f.bubble_me_stops == ("#0E7A72", "#0E7A72")
    assert k.bubble_me_stops == ("#4A5A63", "#4A5A63")
    assert p.bubble_me_stops == ("#6A48C8", "#6A48C8")
    assert d.bubble_me_stops == ("#1F6FB5", "#1F6FB5")
    assert w.light_bubble_me_stops == ("#3F49C4", "#3F49C4")
    assert f.light_bubble_me_stops == ("#0C7F76", "#0C7F76")
    assert k.light_bubble_me_stops == ("#4A5A63", "#4A5A63")
    assert p.light_bubble_me_stops == ("#6A48C8", "#6A48C8")
    assert d.light_bubble_me_stops == ("#1F6FB5", "#1F6FB5")

    # 全局不变量：v3 气泡必须是实心的、文字必须是白的（这是"渐变作废"的守门句）
    for key, a in dt.ACCENTS.items():
        for stops in (a.bubble_me_stops, a.light_bubble_me_stops):
            assert stops[0].lower() == stops[1].lower(), f"{key} 气泡又带渐变: {stops}"
        assert a.bubble_me_text.upper() == "#FFFFFF", f"{key} 气泡文字偏离 v3 白字口径"


def test_no_persona_has_bg_override():
    """v3「台面」: 角色不再覆盖底色 —— `bg_override` 字段保留只为兼容, 值恒为 None

    改写自 v2 的 `test_only_puresis_has_bg_override`（旧口径是"恰好普瑞赛斯有紫黑变体"）。
    v3 的裁决是"所有人共享同一张台面"，所以判据反过来：**谁都不许有**。
    字段一旦被重新填上值，`resolve()` 会立刻让某个角色单独变色 —— 那条路必须关着。
    """
    assert [k for k, a in dt.ACCENTS.items() if a.bg_override is not None] == [], \
        "v3 不允许角色专属底色"


def test_every_accent_complete_and_key_consistent():
    for key, a in dt.ACCENTS.items():
        assert a.key == key
        assert a.bubble_me_stops[0].startswith("#") and a.bubble_me_stops[1].startswith("#")
        assert a.emphasis_stops[0].startswith("#") and a.emphasis_stops[1].startswith("#")
        assert a.light_primary.startswith("#")
        assert a.primary_glow.startswith("rgba(")  # 契约: glow 恒为 rgba
        assert a.label


def test_shape_constants_pinned():
    """形状/字号常量（v3「台面」: 整体收圆）

    v2 的 16px 大圆角、input 20px 胶囊、drawer 20 全部作废；v3 是"方一点、紧一点"的
    台面感：抽屉贴边（0）、输入条与卡片同圆（10）、气泡尾巴 3。
    """
    assert dict(dt.RADIUS) == {"card": 10, "bubble": 10, "bubble_tail": 3,
                               "button": 8, "input": 10, "drawer": 0}
    assert dt.SPACING == (4, 8, 12, 16, 24, 32, 40, 48)   # 8 档, 基数 4
    assert dict(dt.FONT_SIZES) == {"display": 22, "title": 17, "body": 15, "sub": 13, "hint": 11}
    # 字号阶梯有序（display > title > body > sub > hint）—— 新增档位时别插错位置
    ladder = [dt.FONT_SIZES[k] for k in ("display", "title", "body", "sub", "hint")]
    assert ladder == sorted(ladder, reverse=True) and len(set(ladder)) == len(ladder)
    assert dt.DESIGN_BASE_PX == 13
    assert dt.scaled_px(15, dt.DESIGN_BASE_PX) == 15, "base == 设计基准时必须恒等"

    assert dt.BUBBLE_ME_ANGLE == 130
    # 主底角度: **竖直**。它此前钉在 140° 上, 而渲染硬写竖直、从不读它 ⇒ 那句
    # "唯一真相源"是假的(P5 才发现: 全仓只有 __all__、它自己的注释、和这一行三个读者)。
    # 现在渲染真的读它了 —— 但"读没读"**不能**由本行断: 常量对常量, 结构上就断不出来。
    # 消费由 Qt 侧那两条(test_chat_theme_switch.py: 轴跟不跟 / 像素转不转轴, 拨动常量)
    # 守着; 本行只钉**设计值**, 跟 RADIUS/SPACING 一个性质。
    assert dt.BG_ANGLE == 180
    # v3: 强调件上的文字只走白/黑两选一, 取白
    assert dt.EMPHASIS_TEXT == "#FFFFFF"


def test_color_format_contract():
    """格式契约: 色值只能是 #RRGGBB 或 rgba(...); 并钉死 v3 的 rgba 分布

    v3 的表面层**全部不透明 hex** —— 深色不再是"半透明白纱"，浅色也不再靠玻璃双缘。
    还允许 rgba 的只剩：阴影、滚动条槽（全透明）、以及已退场字段的透明占位。
    这条同时是"v2 玻璃回来"的报警线：谁把 bg_card/border 改回 rgba，集合断言立刻红。
    """
    SURFACE_FIELDS = ("bg_start", "bg_end", "bg_card", "bg_hover", "bg_input",
                      "bg_container", "overlay_bg", "border", "border_soft",
                      "scrollbar_thumb", "text_primary", "text_secondary", "text_hint",
                      "error", "success", "warning")

    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        # 不得出现第三种写法(QColor 对非法色串会静默画成黑色)
        for name, value in vars(base).items():
            assert _is_hex(value) or _is_rgba(value), f"{name}={value!r} 格式非法"
        # 表面层必须实心, 可直接交 QColor
        for name in SURFACE_FIELDS:
            value = getattr(base, name)
            assert _is_hex(value), f"{name}={value!r} 必须是 #RRGGBB(v3 表面层不透明)"

    # rgba 字段集合钉死
    # 深色: 阴影 + 滚动条槽 + 三个退场透明占位 + 两缘（glass_edge_top 仍是 6% 白）
    assert {n for n, v in vars(dt.DARK_BASE).items() if _is_rgba(v)} == {
        "overlay_shadow", "scrollbar_bg",
        "ambient_tint", "ambient_warm", "glass_edge_top", "glass_edge_bottom", "glass_sheen"}
    # 浅色: 无上缘高光（#E9E5DD 是实色描边）, 下缘只留 4% 暗影
    assert {n for n, v in vars(dt.LIGHT_BASE).items() if _is_rgba(v)} == {
        "overlay_shadow", "scrollbar_bg",
        "ambient_tint", "ambient_warm", "glass_edge_bottom", "glass_sheen"}
    # 滚动条槽两档都是全透明（让轨道融进底）
    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        assert _rgba_alpha(base.scrollbar_bg) == 0.0

    for a in dt.ACCENTS.values():
        assert _is_hex(a.primary) and _is_hex(a.secondary) and _is_hex(a.light_primary)
        assert _is_rgba(a.primary_glow)


def test_readonly_containers():
    import dataclasses
    import pytest
    for container in (dt.BASES, dt.ACCENTS, dt.RADIUS, dt.FONT_SIZES):
        with pytest.raises(TypeError):
            container["x"] = 1
    local = dataclasses.replace(dt.DARK_BASE)
    with pytest.raises(dataclasses.FrozenInstanceError):
        local.bg_start = "#000000"


def test_accent_format_full_scan():
    """accent 色值字段全扫描(None 与元组元素均覆盖), 防止新增色字段时漏检

    注: key/label 是身份元数据(str), 非色值, 须排除; None 仅允许出现在白名单
    {"tertiary", "bg_override"}; 新增非色字段(含默认 None 的)会因守卫断言失败
    而强制显式登记。v3 里 `bg_override` 恒为 None（见 test_no_persona_has_bg_override），
    但字段仍在, 白名单保留。
    """
    NON_COLOR = {"key", "label"}

    def ok(v):
        if v is None:
            return True
        if isinstance(v, tuple):
            return all(_is_hex(x) or _is_rgba(x) for x in v)
        return _is_hex(v) or _is_rgba(v)

    for a in dt.ACCENTS.values():
        fields = vars(a)
        assert NON_COLOR <= set(fields), "NON_COLOR 含未知字段"
        assert {n for n, v in fields.items() if v is None} <= {"tertiary", "bg_override"}, \
            f"{a.key} 多出未登记的 None 字段"
        for name, value in fields.items():
            if name in NON_COLOR:
                continue
            assert ok(value), f"{a.key}.{name}={value!r} 格式非法"


def test_primary_glow_derives_from_primary():
    """glow 必须是由 primary 派生的 rgba(同 RGB, alpha∈(0,1)) —— 不变量而非硬钉

    v3 起令牌值统一写大写 hex, 而派生串由 "%02x" 生成小写; 判据是 **RGB 相等**,
    不该被大小写绊倒（此前这条曾因 #8b94ff vs #8B94FF 假红）。
    """
    for a in dt.ACCENTS.values():
        m = _RGBA_RE.fullmatch(a.primary_glow)
        assert m, f"{a.key} glow 非法: {a.primary_glow}"
        derived = "#%02x%02x%02x" % (int(m.group(1)), int(m.group(2)), int(m.group(3)))
        assert derived.lower() == a.primary.lower(), \
            f"{a.key}: glow {derived} != primary {a.primary}"
        assert 0 < float(m.group(4)) < 1


def test_contrast_known_pairs():
    # 白对黑 = 21
    assert round(dt.contrast_ratio("#ffffff", "#000000")) == 21
    # 相邻灰对比低
    assert dt.contrast_ratio("#888888", "#8a8a8a") < 1.2


def test_bubble_text_readable_on_both_stops():
    """气泡文字对两端均 >= 4.5（AA 正文）

    v3 气泡是实心的（两端同色），但判据仍按"两端"写 —— 万一有人把渐变加回来，
    亮端那一侧必须自己达标，而不是靠另一端的平均值蒙过去。
    v2 的底线是 3.0（大字号）；v3 气泡文字就是 15px 正文，按 4.5 收（实测最低 4.87）。
    """
    for key, a in dt.ACCENTS.items():
        for stops in (a.bubble_me_stops, a.light_bubble_me_stops):
            for stop in stops:
                ratio = dt.contrast_ratio(a.bubble_me_text, stop)
                assert ratio >= 4.5, f"{key} {a.bubble_me_text} on {stop}: {ratio:.2f}"


def test_resolve_merges_base_and_accent():
    t = dt.resolve("silver_wolf", "dark")
    assert t["primary"] == "#8B94FF"
    assert t["bg_start"] == "#0E0F11"
    assert t["mode"] == "dark"
    assert t["persona"] == "silver_wolf"


def test_all_personas_share_base_background():
    """v3: 底色只由**模式**决定, 与角色无关 —— 改写自 v2 的 `test_puresis_overrides_background_only`

    旧用例测"普瑞赛斯的紫黑变体只在深色生效"; v3 没有变体这回事, 要防的变成反过来的事:
    某天有人往 ACCENTS 里塞回 bg_override，某个角色就悄悄换底。这里按角色逐个 resolve，
    底色必须与底座逐字段相等；差异只允许出现在点缀色上。
    """
    for mode, base in (("dark", dt.DARK_BASE), ("light", dt.LIGHT_BASE)):
        for key in dt.ACCENTS:
            t = dt.resolve(key, mode)
            assert t["bg_start"] == base.bg_start, f"{key}/{mode} bg_start 被角色改写"
            assert t["bg_end"] == base.bg_end, f"{key}/{mode} bg_end 被角色改写"
            assert t["bg_card"] == base.bg_card, f"{key}/{mode} card 被角色改写"
    # 角色差异必须仍然存在（否则上面的"共享底色"是拿同色换来的假绿灯）
    lights = {dt.resolve(k, "dark")["primary"] for k in dt.ACCENTS}
    assert len(lights) == len(dt.ACCENTS)


def test_light_mode_swaps_base_and_primary():
    t = dt.resolve("silver_wolf", "light")
    assert t["bg_start"] == "#F4F2EE"
    assert t["primary"] == "#3F49C4"          # 浅色档换 light_primary
    assert t["bubble_me_stops"] == ("#3F49C4", "#3F49C4")   # v3 实心


def test_resolve_accepts_chinese_label():
    """GUI 侧流动的是中文显示名, 必须可直接传入"""
    assert dt.resolve("凯尔希", "dark")["persona"] == "kelsier"
    assert dt.resolve("银狼", "dark")["primary"] == "#8B94FF"
    assert dt.resolve_accent("流萤").key == "flare"


def test_unknown_inputs_fall_back():
    t = dt.resolve("nobody", "sepia")
    assert t["persona"] == "silver_wolf" and t["mode"] == "dark"
    assert dt.resolve_accent("不存在") .key == "silver_wolf"
    assert dt.resolve("银狼", [])["mode"] == "dark"            # 不可哈希输入也回落而非抛错
    assert dt.resolve("银狼", [])["bg_start"] == "#0E0F11"      # 底座选择同步回落(与 mode 一致)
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
    for bad in ("#fff", "#a98cf", "#a98cf08", "ABCDEF", "rgba(255,255,255,0.06)", "#a98cf0\n"):
        with pytest.raises(ValueError):
            dt.contrast_ratio(bad, "#ffffff")


def test_contrast_midtone_anchor():
    """中间调锚点: 对 sRGB 线性化与亮度系数都敏感(2.73 冒烟测试抓不到的公式漂移在这里会现形)"""
    assert round(dt.contrast_ratio("#767676", "#ffffff"), 2) == 4.54


def test_styles_api_persona_and_mode():
    from src.gui import styles
    # 归位: 这组断言依赖"深色档 + 银狼"这个起点，而 styles 的 accent/mode
    # 是全局单例 —— 单独跑绿、连着 test_chat_theme_switch 跑就红（前者会真
    # 切主题）。测试之间不许共享隐式状态。
    styles.set_theme_mode("dark")
    styles.set_persona_accent("silver_wolf")
    assert styles.get_persona_accent() == "silver_wolf"
    styles.set_persona_accent("flare")
    assert styles.resolved_tokens()["primary"] == "#3FD3C4"
    styles.set_theme_mode("light")
    assert styles.resolved_tokens()["mode"] == "light"
    styles.set_persona_accent("nobody")       # 非法 → 回落
    assert styles.resolved_tokens()["persona"] == "silver_wolf"
    # GUI 侧流动的中文显示名必须可直接用; 容器内保存归一化 slug
    styles.set_persona_accent("凯尔希")
    assert styles.get_persona_accent() == "kelsier"
    assert styles.resolved_tokens()["persona"] == "kelsier"
    # 模式非法值回落分支(变异①的封口)
    styles.set_theme_mode("sepia")
    assert styles.get_theme_mode() == "dark"       # 状态本身已回落(resolve 的二次兜底不算数)
    assert styles.resolved_tokens()["mode"] == "dark"
    styles.set_theme_mode([])                     # 不可哈希同样回落而非抛错
    assert styles.get_theme_mode() == "dark"
    assert styles.resolved_tokens()["mode"] == "dark"
    # 复原, 避免影响其它测试
    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")


def test_legacy_theme_untouched():
    """兼容性: 旧 API 仍可用且返回旧主题对象(钉 2 个值防误改, 不做整表快照)

    v3 起旧 `Theme` 已不在渲染路径上（新代码禁止从它取色），这条只守"过渡期 API 不炸"；
    等旧色板整体删除时，本用例与 `styles.theme()` 一起退场。
    """
    from src.gui import styles
    # 旧 Theme 是模块级单例（styles._current），set_theme("night") 会把它换成
    # THEME_NIGHT 之外的档 —— 别的用例切过就必须先归位，否则这条假红。
    styles.set_theme("night")
    styles.set_persona_accent("silver_wolf")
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


def test_bases_pinned_and_gates_derived():
    """底座关键色钉值 + 对比度门禁派生自底座 + v3 退场字段的结构性约束"""
    # 深色底座「台面」钉值(2026-11-02 视觉语言 v3)
    assert dt.DARK_BASE.bg_end == "#0E0F11"
    assert dt.DARK_BASE.text_primary == "#EDEEF0"
    assert dt.DARK_BASE.text_secondary == "#A2A7AE"
    assert dt.DARK_BASE.text_hint == "#7B8088"
    # 浅色底座「台面」钉值
    assert dt.LIGHT_BASE.bg_end == "#F4F2EE"
    assert dt.LIGHT_BASE.text_primary == "#1B1C1E"
    assert dt.LIGHT_BASE.text_secondary == "#55595F"
    assert dt.LIGHT_BASE.text_hint == "#787D85"
    # 语义色（状态色, 两档各一套）
    assert (dt.DARK_BASE.error, dt.DARK_BASE.success, dt.DARK_BASE.warning) == \
        ("#F2555A", "#3DBB7E", "#D9A33C")
    assert (dt.LIGHT_BASE.error, dt.LIGHT_BASE.success, dt.LIGHT_BASE.warning) == \
        ("#C4342F", "#1B7F52", "#9A6A12")
    # hint 对 bg_end 双档 ≥3.0（实测 4.83 / 4.14）
    assert dt.contrast_ratio(dt.DARK_BASE.text_hint, dt.DARK_BASE.bg_end) >= 3.0
    assert dt.contrast_ratio(dt.LIGHT_BASE.text_hint, dt.LIGHT_BASE.bg_end) >= 3.0

    # ── v3 退场字段的结构性约束（不再是"上缘比下缘亮"的 Liquid Glass 不变量）──
    # v2 的两个真彩氛围层与流动光泽在 v3 一律是**全透明占位**：字段留在 dataclass 里
    # 只为兼容消费方，画面里不该出现任何氛围/光泽。谁把它们改回带 alpha 的颜色，
    # 星云/流光就会悄悄复活 —— 这里就是那道闸。
    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        for name in ("ambient_tint", "ambient_warm", "glass_sheen"):
            value = getattr(base, name)
            assert _is_rgba(value), f"{name}={value!r} 应为 rgba 透明占位"
            assert _rgba_alpha(value) == 0.0, f"{name}={value!r} 不再允许出现氛围色(v3 退场)"
        # 两缘字段只保留"格式合法 + 低强度"（下缘是 0~4% 暗影，上缘 ≤6% 高光）
        for name in ("glass_edge_top", "glass_edge_bottom"):
            value = getattr(base, name)
            assert _is_hex(value) or _is_rgba(value), f"{name}={value!r} 格式非法"
            if _is_rgba(value):
                assert _rgba_alpha(value) <= 0.06, f"{name}={value!r} 超过 v3 的贴边强度上限"

    # 门禁锚点改为派生: 深色 primary 对真实画布 ≥4.5（v3: 选中态要读得清; 实测 7.10~10.74）
    for key, a in dt.ACCENTS.items():
        r = dt.contrast_ratio(a.primary, dt.DARK_BASE.bg_end)
        assert r >= 4.5, f"{key} primary on dark bg_end: {r:.2f}"
        # 浅色 light_primary 对三个锚点(最难优先) ≥3.0（实测 4.35~7.16）
        for bg in (dt.LIGHT_BASE.bg_end, dt.LIGHT_BASE.bg_start, dt.LIGHT_BASE.bg_card):
            r = dt.contrast_ratio(a.light_primary, bg)
            assert r >= 3.0, f"{key} light_primary on {bg}: {r:.2f}"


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
    """EMPHASIS_TEXT 对全部 10 组强调件停靠点 >= 4.5（AA 正文; 实测最低 4.87）

    判据从 v2 的 3.0 提到 4.5：v3 的强调件是**实心色块 + 白字**，可辨性完全由文字承担。
    ⚠️ 顺带登记的疑点：v2 曾要求"强调件底色对画布 ≥3.0"，v3 下凯尔希的
    emphasis_stops[0] #4A5A63 对深色画布 #0E0F11 只有 2.68（其余角色 3.08~3.69）。
    只要强调件永远自带底色和白字，这条不影响可读；但它不算"设计上安全"的数字。
    """
    for key, a in dt.ACCENTS.items():
        for stops in (a.emphasis_stops, a.light_emphasis_stops):
            for stop in stops:
                r = dt.contrast_ratio(dt.EMPHASIS_TEXT, stop)
                assert r >= 4.5, f"{key} {dt.EMPHASIS_TEXT} on {stop}: {r:.2f}"


def test_set_theme_bridges_token_mode():
    """旧 set_theme() 必须同步令牌层模式(P2-3c 必修项)

    两套状态(styles._current 与 _theme_mode)不桥接时, Ctrl+T 切浅色后玻璃组件
    仍按深色令牌出图 —— 旧版设置面板原本跟随主题, 属回归。同理角色切换必须走
    set_persona_accent, 否则角色专属色永远停在默认值。
    """
    from src.gui import styles
    try:
        styles.set_theme("day")
        assert styles.get_theme_mode() == "light"
        assert styles.resolved_tokens()["mode"] == "light"
        styles.set_theme("night")
        assert styles.get_theme_mode() == "dark"
        assert styles.resolved_tokens()["mode"] == "dark"
        styles.set_theme("随便什么值")          # 非 day 一律按 night, 沿用旧语义
        assert styles.get_theme_mode() == "dark"
    finally:
        styles.set_theme("night")
        styles.set_persona_accent("silver_wolf")


def test_surface_elevation_ladder():
    """台面分层: 卡片浮在画布之上, 容器自成一档 —— v3 两档共同约束

    v2 的阶梯断言是"画布 < 抽屉 < 卡片"且"浅色 bg_container == overlay_bg"。
    v3 里 overlay_bg 就是卡片白（浅）/#16181C（深），容器另给一档，旧口径整条失效。

    保留下来的意图没变：**三层不得糊成同一片** —— 卡片与容器同色时，卡片只剩 1px
    边框可辨（P2-3c 实测过的病）。v3 的分层方向是"卡片浮起、容器垫/凹"：
      深色: 画布 #0E0F11 < 容器 #121316 < 卡片 #1A1C20（容器提亮一档）
      浅色: 容器 #EDEAE4 < 画布 #F4F2EE < 卡片 #FFFFFF（容器的纸面凹槽）
    """
    lum = dt.relative_luminance
    for name, base in (("dark", dt.DARK_BASE), ("light", dt.LIGHT_BASE)):
        assert base.bg_container not in (base.bg_card, base.bg_start), \
            f"{name} 容器层与卡片/画布同色, 分层消失: {base.bg_container}"
        assert lum(base.bg_card) > lum(base.bg_start), \
            f"{name} 卡片没浮在画布之上: card={base.bg_card} bg={base.bg_start}"
        assert lum(base.overlay_bg) >= lum(base.bg_start), \
            f"{name} 抽屉比画布还暗: overlay={base.overlay_bg} bg={base.bg_start}"
    # 深色: 画布 < 容器 < 卡片
    db = dt.DARK_BASE
    assert lum(db.bg_start) < lum(db.bg_container) < lum(db.bg_card)
    # 浅色: 容器 < 画布 < 卡片
    lb = dt.LIGHT_BASE
    assert lum(lb.bg_container) < lum(lb.bg_start) < lum(lb.bg_card)
    # 取值钉住（改分层就等于改视觉, 别静默漂移）
    assert dt.DARK_BASE.bg_container == "#121316"
    assert dt.LIGHT_BASE.bg_container == "#EDEAE4"


def test_gradient_line_from_angle():
    """CSS 角度 → QSS qlineargradient 单位坐标(气泡与**主底**共用这一个换算)

    口径: CSS 0° 指向上方、顺时针为正; Qt 的 y 轴向下, 故方向的 y 分量取负。
    取过中心、两端各 0.5 单位的线段(包围盒是单位正方形, 这足以表达方向)。

    函数名从 `bubble_gradient_line` 改成中性的 `gradient_line`(P5): 主窗口底也用上它了,
    而一个叫 "bubble" 的函数去画窗口背景, 正是"名不副实"那一类 —— `BG_ANGLE` 就是
    这么烂掉的(名字/注释说着一件事, 行为是另一件, 没人发现)。角度不再是默认参数:
    每个消费方**必须点名**自己用的是哪个常量, 免得又出现"这个默认值是谁的"的问题。

    v3 附注: 用户气泡改成实心后, `BUBBLE_ME_ANGLE` 不再驱动气泡绘制（角度换算本身仍
    是主底与任何未来渐变的唯一口径）; 该常量与换算契约一起保留, 不随气泡改实心而删。
    """
    from src.gui.design_tokens import (BG_ANGLE, BUBBLE_ME_ANGLE, bg_gradient_line,
                                       gradient_line)

    # 四个正交方向(易核对)
    assert gradient_line(0) == (0.5, 1.0, 0.5, 0.0)      # 向上: 底→顶
    assert gradient_line(90) == (0.0, 0.5, 1.0, 0.5)     # 向右: 左→右
    assert gradient_line(180) == (0.5, 0.0, 0.5, 1.0)    # 向下: 顶→底
    assert gradient_line(270) == (1.0, 0.5, 0.0, 0.5)    # 向左: 右→左

    # 气泡角度(=130), 且四点都在单位盒内
    line = gradient_line(BUBBLE_ME_ANGLE)
    assert all(0.0 <= v <= 1.0 for v in line)
    # 130° 是"向右下" —— 起点在左上、终点在右下
    x1, y1, x2, y2 = line
    assert x1 < 0.5 < x2 and y1 < 0.5 < y2

    # 主底: 竖直 = 顶→底。这两条正是 main_window 里**原来硬写**的那四个数 ——
    # 现在渲染由 bg_gradient_line() 取, 所以这里同时钉住"换出来的值没变"(视觉零回归)
    # 和"取的是常量"(bg_gradient_line 读的就是 BG_ANGLE)。
    assert bg_gradient_line() == (0.5, 0.0, 0.5, 1.0)
    assert bg_gradient_line() == gradient_line(BG_ANGLE)
    assert gradient_line(BG_ANGLE) != gradient_line(BUBBLE_ME_ANGLE), \
        "两个角度换算结果相同 —— 上面那两条相等断言失去区分度"


def test_ai_bubble_border_alpha_is_spec_value():
    """spec §5: AI 气泡描边 = 角色色 22% 透明

    v3 用户气泡改实心、去掉描边；AI 气泡仍是"角色色描边 + 卡片底"，本值仍有效。
    """
    from src.gui.design_tokens import AI_BUBBLE_BORDER_ALPHA
    assert AI_BUBBLE_BORDER_ALPHA == 0.22
