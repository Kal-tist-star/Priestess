"""随包字体门禁（视觉语言 v2, 2026-11-01 计划书 §3.3 / 批 N0）

钉四件事:
  1. 清单齐盘 + TTF 魔数可解析 + 三份 OFL LICENSE 在场(可分发合规);
  2. 家族常量与 styles 家族候选表**逐字一致** —— 候选表写错一个字母,
     注册成功也不会命中, 回落是静默的, 只有这里能抓;
  3. 注册行为: register_bundled_fonts() 返回的家族集覆盖三主名(需 qapp);
  4. 缺盘必须可见: missing_files() 对空目录报全清单(变异封口 —— 有人往
     清单里加文件却忘了落盘, 或打包漏搬 assets/fonts, 这里红)。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.gui import fonts as ft

_TTF_MAGIC = (b"\x00\x01\x00\x00", b"true", b"OTTO")


def test_bundled_files_present_and_parseable():
    d = ft.font_dir()
    for name in ft.BUNDLED_FONTS:
        path = d / name
        assert path.is_file(), f"随包字体缺盘: {path}"
        with open(path, "rb") as f:
            assert f.read(4) in _TTF_MAGIC, f"{name} 不是可解析的 TTF/OTF"
    for lic in ("LICENSE-LXGWWenKai.txt", "LICENSE-Rajdhani.txt",
                "LICENSE-JetBrainsMono.txt"):
        assert (d / lic).is_file(), f"OFL 授权文本缺盘: {lic}（随包分发必须附）"


def test_missing_files_reports_empty_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ft, "font_dir", lambda: tmp_path)
    assert sorted(ft.missing_files()) == sorted(ft.BUNDLED_FONTS)


def test_family_names_match_style_tables():
    """家族常量 ↔ styles 候选表逐字一致（这是"注册成功却静默回落"的唯一防线）"""
    from src.gui import styles
    assert styles.SANS_FAMILIES[0] == ft.FAMILY_CJK
    assert "LXGW WenKai" in styles.SANS_FAMILIES      # 完整版文楷的回落位
    assert "KaiTi" in styles.SANS_FAMILIES            # 无包时的最后防线(系统楷体)
    assert styles.MONO_FAMILIES[0] == ft.FAMILY_MONO
    assert ft.FAMILY_LATIN == "Rajdhani"              # 品牌字家族名钉死(批 N1 上标题栏)


def test_register_returns_three_families():
    # 会话级 qapp 已由 conftest autouse 建好; 此处幂等重复注册无害
    families = ft.register_bundled_fonts()
    for expected in (ft.FAMILY_CJK, ft.FAMILY_LATIN, ft.FAMILY_MONO):
        assert expected in families, \
            f"注册后未命中 {expected}（实际 {families}）—— TTF 内部名与常量不一致?"


def test_page_font_face_wiring():
    """星图页面的 @font-face 指到随包文件(缺盘时为空串, 不得产出坏 URL)"""
    from src.gui import graph_canvas
    html = graph_canvas._page_html()
    d = ft.font_dir()
    regular = d / "LXGWWenKaiLite-Regular.ttf"
    if regular.is_file():
        assert "@font-face" in html and regular.as_uri() in html
        assert "LXGW WenKai Lite" in html.split("@font-face")[1][:120]
    else:
        assert "@font-face" not in html
    # 正文字族链: 文楷在前, 系统楷体/雅黑兜底在后
    assert 'font-family:"LXGW WenKai Lite"' in html
    assert "KaiTi" in html
