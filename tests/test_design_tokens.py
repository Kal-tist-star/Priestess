"""设计令牌层测试（纯 Python，不依赖 Qt）

2026-11-01 底座整体迁到视觉语言 v2（用户六轮预览拍板, 计划书 §3.1）：
深色「墨空」bg #3a3e45/#292c32、墨 #edeff4/#bcc3cf/#8e96a4；浅色「纸窗」
bg #faf5e8/#efe9d8、墨 #33302a/#6a6252/#8a8168；普瑞赛斯紫黑变体
#34313f/#282533。EMPHASIS_TEXT 换 Flexoki ink #100f0f。新增氛围/玻璃五字段
（ambient_tint/ambient_warm/glass_edge_top/glass_edge_bottom/glass_sheen）。
旧"静水"深色档（#0b0912 系）作废。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import design_tokens as dt


def test_bases_exist_and_differ():
    assert dt.DARK_BASE.bg_start == "#3a3e45"
    assert dt.LIGHT_BASE.bg_start == "#faf5e8"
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
    assert dt.ACCENTS["silver_wolf"].primary == "#6f7bff"
    assert dt.ACCENTS["flare"].primary == "#2ee6d6"
    assert dt.ACCENTS["kelsier"].primary == "#b9c2c9"
    assert dt.ACCENTS["puresis"].primary == "#a98cf0"
    # 浅色加深版(凯尔希/流萤为对比度修正后的值: 对 bg_end 达标, 见 spec §9)
    assert dt.ACCENTS["silver_wolf"].light_primary == "#4f5bd5"
    assert dt.ACCENTS["flare"].light_primary == "#0d9589"
    assert dt.ACCENTS["kelsier"].light_primary == "#7b8692"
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
    assert k.light_bubble_me_stops == ("#5f6f7a", "#7b8a97")   # 亮端对比度修正(见 §9)
    assert p.light_bubble_me_stops == ("#6a48c8", "#8f6fd8")  # 亮端对比度修正(见 §9)
    assert k.light_emphasis_stops == ("#5f6f7a", "#86929f")
    assert w.light_emphasis_stops == ("#4f5bd5", "#8a7cf0")
    assert f.light_emphasis_stops == ("#0d9589", "#8fe8dd")
    assert p.light_emphasis_stops == ("#6a48c8", "#c9b6ff")
    # 用户气泡渐变与文字色(四角色全钉, 防串色)
    assert w.bubble_me_stops == ("#4a3fd0", "#6f7bff") and w.bubble_me_text == "#ffffff"
    assert f.bubble_me_stops == ("#1f8f86", "#3fc9b8") and f.bubble_me_text == "#03221f"
    assert k.bubble_me_stops == ("#4a5a63", "#7d8f99") and k.bubble_me_text == "#ffffff"
    assert p.bubble_me_stops == ("#5b3fb0", "#8f6fd8") and p.bubble_me_text == "#ffffff"  # 亮端对比度修正(见 §9)


def test_only_puresis_has_bg_override():
    assert [key for key, a in dt.ACCENTS.items() if a.bg_override] == ["puresis"]
    assert dt.ACCENTS["puresis"].bg_override == ("#34313f", "#282533")


def test_every_accent_complete_and_key_consistent():
    for key, a in dt.ACCENTS.items():
        assert a.key == key
        assert a.bubble_me_stops[0].startswith("#") and a.bubble_me_stops[1].startswith("#")
        assert a.emphasis_stops[0].startswith("#") and a.emphasis_stops[1].startswith("#")
        assert a.light_primary.startswith("#")
        assert a.primary_glow.startswith("rgba(")  # 契约: glow 恒为 rgba
        assert a.label


def test_shape_constants_pinned():
    assert dt.RADIUS == {"card": 16, "bubble": 16, "bubble_tail": 6,
                         "button": 10, "input": 20, "drawer": 20}   # input 20 = 40px 输入条的一半 → 胶囊
    assert dt.SPACING == (4, 8, 12, 16, 24, 32)
    assert dt.FONT_SIZES == {"body": 15, "sub": 13, "hint": 11}
    assert dt.BUBBLE_ME_ANGLE == 130
    # 主底角度: **竖直**。它此前钉在 140° 上, 而渲染硬写竖直、从不读它 ⇒ 那句
    # "唯一真相源"是假的(P5 才发现: 全仓只有 __all__、它自己的注释、和这一行三个读者)。
    # 现在渲染真的读它了 —— 但"读没读"**不能**由本行断: 常量对常量, 结构上就断不出来。
    # 消费由 Qt 侧那两条(test_chat_theme_switch.py: 轴跟不跟 / 像素转不转轴, 拨动常量)
    # 守着; 本行只钉**设计值**, 跟 RADIUS/SPACING 一个性质。
    assert dt.BG_ANGLE == 180
    assert dt.EMPHASIS_TEXT == "#100f0f"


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

    # rgba 字段集合钉死(深色为玻璃质感, 浅色卡片仍实心但氛围/玻璃层是 rgba)
    # P2-3d: bg_container —— 深色与 bg_card 同为半透明白纱(逐层叠加提亮, 零回归),
    # 浅色为不透明 hex(必须比卡片暗)。故它只出现在深色集合里。
    # v2(2026-11-01): 两底座新增氛围层(ambient_tint/ambient_warm)与 Liquid Glass
    # 三件(edge_top/edge_bottom/sheen), 全为 rgba —— 浅色的玻璃质感靠双缘高光与
    # 光泽, 不靠卡片半透明(浅色"不得半透明"裁定不变, bg_card 仍 hex)。
    assert {n for n, v in vars(dt.DARK_BASE).items() if is_rgba(v)} == {
        "bg_card", "bg_hover", "bg_input", "bg_container", "border", "border_soft",
        "scrollbar_bg", "scrollbar_thumb", "overlay_shadow",
        "ambient_tint", "ambient_warm", "glass_edge_top", "glass_edge_bottom", "glass_sheen"}
    assert {n for n, v in vars(dt.LIGHT_BASE).items() if is_rgba(v)} == {
        "overlay_shadow", "ambient_tint", "ambient_warm",
        "glass_edge_top", "glass_edge_bottom", "glass_sheen"}

    for a in dt.ACCENTS.values():
        assert is_hex(a.primary) and is_hex(a.secondary) and is_hex(a.light_primary)
        assert is_rgba(a.primary_glow)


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
    而强制显式登记。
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
        assert {n for n, v in fields.items() if v is None} <= {"tertiary", "bg_override"}, \
            f"{a.key} 多出未登记的 None 字段"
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


def test_contrast_known_pairs():
    # 白对黑 = 21
    assert round(dt.contrast_ratio("#ffffff", "#000000")) == 21
    # 相邻灰对比低
    assert dt.contrast_ratio("#888888", "#8a8a8a") < 1.2


def test_bubble_text_readable_on_both_stops():
    """气泡文字对渐变两端均 >= 3.0 (AA 大字号底线; 15px 正文理想值 4.5)"""
    for key, a in dt.ACCENTS.items():
        for stops in (a.bubble_me_stops, a.light_bubble_me_stops):
            for stop in stops:
                ratio = dt.contrast_ratio(a.bubble_me_text, stop)
                assert ratio >= 3.0, f"{key} {a.bubble_me_text} on {stop}: {ratio:.2f}"


def test_resolve_merges_base_and_accent():
    t = dt.resolve("silver_wolf", "dark")
    assert t["primary"] == "#6f7bff"
    assert t["bg_start"] == "#3a3e45"
    assert t["mode"] == "dark"
    assert t["persona"] == "silver_wolf"


def test_puresis_overrides_background_only():
    t_p = dt.resolve("puresis", "dark")
    t_w = dt.resolve("silver_wolf", "dark")
    assert t_p["bg_start"] == "#34313f"      # 墨空底上的紫黑变体(仅深色)
    assert t_w["bg_start"] == "#3a3e45"      # 其余角色不受影响
    t_pl = dt.resolve("puresis", "light")
    assert t_pl["bg_start"] == "#faf5e8" and t_pl["bg_end"] == "#efe9d8"  # 浅色不得套用紫黑变体


def test_light_mode_swaps_base_and_primary():
    t = dt.resolve("silver_wolf", "light")
    assert t["bg_start"] == "#faf5e8"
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
    assert dt.resolve("银狼", [])["bg_start"] == "#3a3e45"      # 底座选择同步回落(与 mode 一致)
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


def test_bases_pinned_and_gates_derived():
    """底座关键色钉值 + 门禁锚点改为派生自底座(不再硬编码字面量)"""
    # 深色底座「墨空」钉值(2026-11-01 视觉语言 v2)
    assert dt.DARK_BASE.bg_end == "#292c32"
    assert dt.DARK_BASE.text_primary == "#edeff4"
    assert dt.DARK_BASE.text_secondary == "#bcc3cf"
    assert dt.DARK_BASE.text_hint == "#8e96a4"
    # 浅色底座「纸窗」钉值
    assert dt.LIGHT_BASE.bg_end == "#efe9d8"
    assert dt.LIGHT_BASE.text_primary == "#33302a"
    assert dt.LIGHT_BASE.text_secondary == "#6a6252"
    assert dt.LIGHT_BASE.text_hint == "#8a8168"
    # v2 回归线: hint 对 bg_end 双档 ≥3.0(旧静水深色 #746b8e 只有 2.83, v2 修复)
    assert dt.contrast_ratio(dt.DARK_BASE.text_hint, dt.DARK_BASE.bg_end) >= 3.0
    assert dt.contrast_ratio(dt.LIGHT_BASE.text_hint, dt.LIGHT_BASE.bg_end) >= 3.0
    # Liquid Glass 不变量: 上缘高光合成后必须比下缘暗缘**亮**(厚度感的来源),
    # 两档都是 —— 谁把 edge_top/edge_bottom 写反或写平, 这里红
    import re
    def _lum_over(hex_bg, rgba_fg):
        m = re.fullmatch(r"rgba\((\d+),(\d+),(\d+),([0-9.]+)\)", rgba_fg)
        assert m, rgba_fg
        a = float(m.group(4))
        h = hex_bg.lstrip("#")
        bg = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        fg = tuple(int(m.group(i)) for i in (1, 2, 3))
        comp = tuple(round(f * a + b * (1 - a)) for f, b in zip(fg, bg))
        return dt.relative_luminance("#%02x%02x%02x" % comp)
    for base in (dt.DARK_BASE, dt.LIGHT_BASE):
        top = _lum_over(base.bg_end, base.glass_edge_top)
        bot = _lum_over(base.bg_end, base.glass_edge_bottom)
        assert top > bot, f"{base.bg_start}: edge_top {top:.4f} <= edge_bottom {bot:.4f}"
    # 门禁锚点改为派生: 角色主色对真实卡片底(深=bg_end, 浅=三锚点, 最难优先)
    for key, a in dt.ACCENTS.items():
        assert dt.contrast_ratio(a.primary, dt.DARK_BASE.bg_end) >= 3.0, key
        # 实测(墨空 bg_end #292c32): silver_wolf 3.97 / flare 8.93 / kelsier 7.75
        # / puresis 5.13 / dafeiyu 4.96
        assert dt.contrast_ratio(a.emphasis_stops[0], dt.DARK_BASE.bg_end) >= 3.0, \
            f"{key} dark emphasis_stops[0] on bg_end"
        for bg in (dt.LIGHT_BASE.bg_end, dt.LIGHT_BASE.bg_start, dt.LIGHT_BASE.bg_card):
            r = dt.contrast_ratio(a.light_primary, bg)
            assert r >= 3.0, f"{key} light_primary on {bg}: {r:.2f}"
            r = dt.contrast_ratio(a.light_emphasis_stops[0], bg)
            assert r >= 3.0, f"{key} light_emphasis_stops[0] on {bg}: {r:.2f}"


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


def test_light_elevation_ladder():
    """浅色抬升阶梯: 画布底 < 抽屉底 < 卡片底

    P2-3c: 浅色 bg_card(#ffffff) 与抽屉底同为纯白时, 卡片与容器同色,
    只剩 1px 边框可辨(实测两处像素均为 #ffffff)。深色不存在该问题:
    其 bg_card 是半透明白纱, 会在抽屉底之上提亮。
    """
    lum = dt.relative_luminance
    lb = dt.LIGHT_BASE
    assert lum(lb.bg_start) < lum(lb.overlay_bg) < lum(lb.bg_card), \
        f"浅色阶梯断裂: bg_start={lb.bg_start} overlay_bg={lb.overlay_bg} bg_card={lb.bg_card}"
    # 页面容器表面与抽屉同档, 但必须比卡片暗 —— 浅色卡片靠明度分层, 不靠边框
    assert lb.bg_container == lb.overlay_bg, f"浅色容器层应与抽屉同档: {lb.bg_container}"
    assert lum(lb.bg_container) < lum(lb.bg_card), f"浅色容器与卡片同色: {lb.bg_container}"
    # 深色零回归: bg_container 取 bg_card 原值, 半透明白纱逐层叠加自行提亮
    assert dt.DARK_BASE.bg_container == dt.DARK_BASE.bg_card, \
        f"深色 bg_container 必须等于 bg_card: {dt.DARK_BASE.bg_container} != {dt.DARK_BASE.bg_card}"


def test_gradient_line_from_angle():
    """CSS 角度 → QSS qlineargradient 单位坐标(气泡与**主底**共用这一个换算)

    口径: CSS 0° 指向上方、顺时针为正; Qt 的 y 轴向下, 故方向的 y 分量取负。
    取过中心、两端各 0.5 单位的线段(包围盒是单位正方形, 这足以表达方向)。

    函数名从 `bubble_gradient_line` 改成中性的 `gradient_line`(P5): 主窗口底也用上它了,
    而一个叫 "bubble" 的函数去画窗口背景, 正是"名不副实"那一类 —— `BG_ANGLE` 就是
    这么烂掉的(名字/注释说着一件事, 行为是另一件, 没人发现)。角度不再是默认参数:
    每个消费方**必须点名**自己用的是哪个常量, 免得又出现"这个默认值是谁的"的问题。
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
    """spec §5: AI 气泡描边 = 角色色 22% 透明"""
    from src.gui.design_tokens import AI_BUBBLE_BORDER_ALPHA
    assert AI_BUBBLE_BORDER_ALPHA == 0.22
