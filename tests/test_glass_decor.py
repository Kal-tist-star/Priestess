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
        found_rgba = set(re.findall(r"rgba?\([^)]*\)", qss))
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
        glow = re.search(r"#GlassPrimaryBtn \{\s*background: (rgba?\([^)]+\))", qss)
        assert glow, key
        bg = _blend_over(glow.group(1), dt.LIGHT_BASE.bg_card)
        ratio = dt.contrast_ratio(t["primary"], bg)
        assert ratio >= 3.0, f"{key} light 主按钮文字对比不足: {ratio:.2f} (bg {bg})"

    # 深色模式: 光斑保持令牌原值
    dark_qss = glass_qss(dt.resolve("silver_wolf", "dark"))
    assert dt.ACCENTS["silver_wolf"].primary_glow in dark_qss
