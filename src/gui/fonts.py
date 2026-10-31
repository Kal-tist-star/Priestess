"""字体包接入 — 视觉语言 v2（计划书 §3.3, 2026-11-01）

三族全部开源授权（SIL OFL 1.1 / OFL 1.1）, 可随包分发, LICENSE 副本在
assets/fonts/LICENSE-*.txt（批 N0 登记, 打包由 build.py 的 assets 整目录搬运覆盖）:

  · LXGW WenKai Lite —— 楷书正文（家族名 "LXGW WenKai Lite"）。
    Lite 版无 Bold 字面（Light/Medium/Regular 三档）, 人名/标题的"真粗体"
    用 Medium 字面顶（Qt 按字重就近匹配）。
  · Rajdhani —— 品牌字/数字（计划书定稿; 标题栏 logo/标题的**逐件换挂**
    归批 N1 骨架换血 —— 标题栏在那批重建, 这里先入库家族供家族解析命中）。
  · JetBrains Mono —— 时间戳/读数。它本来就是 styles.MONO_FAMILIES 首选,
    此前只是本机没装而回落 Cascadia; 注册后即全链生效。

调用点只有两处（addApplicationFont 需要 QGuiApplication 已存在）:
  · main.py 的 QApplication 构造之后、任何 QSS/控件构建之前;
  · tests/conftest.py 的会话级 qapp fixture（离屏门禁也要看得到文楷,
    否则像素基线与真机两套度量）。

本模块 import Qt 放在函数内: 家族常量与文件清单是纯数据, 无 Qt 也可核对
（tests/test_fonts_bundled.py 据此做授权与清单门禁）。
"""
from pathlib import Path

from src.utils.path_utils import project_root

# 家族名 = TTF 内部名, **注册后必须与 styles 的家族候选表逐字一致**
FAMILY_CJK = "LXGW WenKai Lite"
FAMILY_LATIN = "Rajdhani"
FAMILY_MONO = "JetBrains Mono"

# 随包文件清单（相对 assets/fonts/）。新增字面时: 文件落盘 → 这里登记 →
# tests/test_fonts_bundled.py 的清单门禁会核对三件事（文件在/可解析/家族对）。
# 注: Rajdhani 用 ITF 官方仓库的 **OTF(CFF) 字面** —— google/fonts 的 TTF 版
# 直接被 DirectWrite 拒收（CreateFontFace failed, 批 N0 实测）, 扩展名随之 .otf。
BUNDLED_FONTS = (
    "LXGWWenKaiLite-Regular.ttf",
    "LXGWWenKaiLite-Medium.ttf",
    "Rajdhani-Regular.otf",
    "Rajdhani-SemiBold.otf",
    "JetBrainsMono-Regular.ttf",
    "JetBrainsMono-Medium.ttf",
    "JetBrainsMono-Bold.ttf",
)


def font_dir() -> Path:
    """字体目录（开发=项目根/assets/fonts; 打包=exe 旁 assets/fonts ——
    path_utils.project_root 的双模式约定, main.py setup_environment 会把
    assets 搬到 exe 旁）"""
    return project_root() / "assets" / "fonts"


def missing_files() -> list:
    """清单里缺盘的文件（打包自检/门禁用; 空列表 = 齐了）"""
    d = font_dir()
    return [name for name in BUNDLED_FONTS if not (d / name).is_file()]


def register_bundled_fonts() -> list:
    """把 BUNDLED_FONTS 全量注册进 QFontDatabase, 返回实际可用的家族名

    重复注册无害（Qt 对同文件返回 0 且不去重崩溃）, 但这里仍按"已注册"表
    幂等跳过 —— conftest 与 main.py 双调用点, 二次全量注册是纯浪费。
    单文件注册失败不炸启动（字体缺了有系统兜底链）, 但要留 warning:
    静默回落会让"文楷没生效"变成永远查不到的事故。
    """
    from PyQt6.QtGui import QGuiApplication, QFontDatabase

    import logging
    log = logging.getLogger(__name__)
    d = font_dir()
    registered: set = set()
    for name in BUNDLED_FONTS:
        path = d / name
        if not path.is_file():
            log.warning("随包字体缺盘: %s（界面回落系统字体链）", path)
            continue
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            log.warning("随包字体注册失败: %s", path)
            continue
        for family in QFontDatabase.applicationFontFamilies(font_id):
            registered.add(family)
    # 环境自检信息: 三族主名是否都活了大半在调试期靠它定位
    for expected in (FAMILY_CJK, FAMILY_LATIN, FAMILY_MONO):
        if expected not in registered and not QGuiApplication.instance() is None:
            log.warning("随包字体家族未命中: %s（注册到的是 %s）", expected, sorted(registered))
    return sorted(registered)
