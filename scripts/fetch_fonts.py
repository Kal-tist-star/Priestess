# -*- coding: utf-8 -*-
"""拉取随包字体（视觉语言 v2, 批 N0）

assets/fonts 在 .gitignore 里（~29MB 二进制不进 git）—— 新机器/新克隆跑一次
本脚本即补齐, tests/test_fonts_bundled.py 的清单门禁随之转绿。三族均
SIL OFL / OFL 1.1, 可自由分发（LICENSE 一并拉取）。

用法: python scripts/fetch_fonts.py
"""
import sys
import urllib.request
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"

# 与 src/gui/fonts.py BUNDLED_FONTS 保持同一清单（此处重复是刻意的:
# 本脚本必须能在无 src 依赖的环境独立跑）。
FILES = {
    "LXGWWenKaiLite-Regular.ttf":
        "https://github.com/lxgw/LxgwWenKai-Lite/releases/download/v1.530/LXGWWenKaiLite-Regular.ttf",
    "LXGWWenKaiLite-Medium.ttf":
        "https://github.com/lxgw/LxgwWenKai-Lite/releases/download/v1.530/LXGWWenKaiLite-Medium.ttf",
    # Rajdhani 用 ITF 官方 OTF —— google/fonts 的 TTF 被 DirectWrite 拒收(批 N0 实测)
    "Rajdhani-Regular.otf":
        "https://raw.githubusercontent.com/itfoundry/rajdhani/master/build/Rajdhani-Regular.otf",
    "Rajdhani-SemiBold.otf":
        "https://raw.githubusercontent.com/itfoundry/rajdhani/master/build/Rajdhani-SemiBold.otf",
    "JetBrainsMono-Regular.ttf":
        "https://raw.githubusercontent.com/JetBrains/JetBrainsMono/v2.304/fonts/ttf/JetBrainsMono-Regular.ttf",
    "JetBrainsMono-Medium.ttf":
        "https://raw.githubusercontent.com/JetBrains/JetBrainsMono/v2.304/fonts/ttf/JetBrainsMono-Medium.ttf",
    "JetBrainsMono-Bold.ttf":
        "https://raw.githubusercontent.com/JetBrains/JetBrainsMono/v2.304/fonts/ttf/JetBrainsMono-Bold.ttf",
    "LICENSE-LXGWWenKai.txt":
        "https://raw.githubusercontent.com/lxgw/LxgwWenKai-Lite/v1.530/OFL.txt",
    "LICENSE-Rajdhani.txt":
        "https://raw.githubusercontent.com/google/fonts/main/ofl/rajdhani/OFL.txt",
    "LICENSE-JetBrainsMono.txt":
        "https://raw.githubusercontent.com/JetBrains/JetBrainsMono/v2.304/OFL.txt",
}

_TTF_MAGIC = (b"\x00\x01\x00\x00", b"true", b"OTTO")


def main() -> int:
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    failed = []
    for name, url in FILES.items():
        dest = FONT_DIR / name
        if dest.is_file() and dest.stat().st_size > 4096:
            print(f"[skip] {name} 已在盘上")
            continue
        print(f"[get ] {name} <- {url}")
        try:
            urllib.request.urlretrieve(url, dest)
        except Exception as e:  # noqa: BLE001 —— 网络类异常统一报告, 不中断其余文件
            print(f"       失败: {e}")
            failed.append(name)
            continue
        data = dest.read_bytes()
        if name.endswith((".ttf", ".otf")) and data[:4] not in _TTF_MAGIC:
            print(f"       警告: 内容不是可解析的字体(前 4 字节 {data[:4]!r})")
            failed.append(name)
    if failed:
        print(f"\n未完成 {len(failed)} 个: {failed} —— 重跑本脚本只补缺的")
        return 1
    print("\n全部就位, 可跑 tests/test_fonts_bundled.py 验收")
    return 0


if __name__ == "__main__":
    sys.exit(main())
