"""渲染真实设置面板整页 → PNG (5 页), 用于人工目检玻璃换皮

渲染的是 App 真正使用的 src/gui/settings_panel.py（不是死页 settings_view.py）。
画布 900x660、面板贴在右侧 420px 宽 —— 与 slide_in() 的真实形态一致，
便于深/浅色与不同角色之间逐像素对照。

用法:
    python scripts/preview_panel.py [角色] [dark|light]
输出:
    .superpowers/preview/panel_<页面>_<角色>_<模式>.png

注意: 离屏平台(offscreen)在本机无字体渲染, 预览图会缺文字——
      要看含字图请用 QT_QPA_PLATFORM=windows 运行本脚本（默认）。
"""
import os
import sys
import tempfile

# 文字渲染需要真实平台插件; 已设置则不覆盖
os.environ.setdefault("QT_QPA_PLATFORM", "windows")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication, QWidget
from PyQt6.QtGui import QColor, QPalette

PANELS = ["model", "persona", "voice", "appearance", "cloud"]
CANVAS_W, CANVAS_H = 900, 660
PANEL_W = 420  # 与 SettingsPanel.slide_in() 一致


def main():
    persona = sys.argv[1] if len(sys.argv) > 1 else "silver_wolf"
    mode = sys.argv[2] if len(sys.argv) > 2 else "light"

    app = QApplication([])
    from src.gui import styles
    from src.gui.settings_panel import SettingsPanel
    from src.models.config import ConfigManager

    styles.set_persona_accent(persona)
    styles.set_theme_mode(mode)

    tmp_dir = tempfile.mkdtemp(prefix="puresis_preview_")
    cfg = ConfigManager(os.path.join(tmp_dir, "settings.json"))

    # 画布 = 应用背景; 面板是覆盖其上的右侧抽屉
    canvas = QWidget()
    canvas.resize(CANVAS_W, CANVAS_H)
    pal = canvas.palette()
    pal.setColor(QPalette.ColorRole.Window,
                 QColor(styles.resolved_tokens()["bg_start"]))
    canvas.setPalette(pal)
    canvas.setAutoFillBackground(True)

    panel = SettingsPanel(canvas)
    panel.load_from_config(cfg)
    panel.setGeometry(CANVAS_W - PANEL_W, 0, PANEL_W, CANVAS_H)
    panel.show()

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           ".superpowers", "preview")
    os.makedirs(out_dir, exist_ok=True)

    canvas.show()
    app.processEvents()
    for idx, name in enumerate(PANELS):
        panel.switch_to_page(idx)  # 公开入口: 同步 nav 高亮 + stack
        app.processEvents()
        out = os.path.join(out_dir, f"panel_{name}_{persona}_{mode}.png")
        canvas.grab().save(out)
        print(out)
    panel.close()
    canvas.close()


if __name__ == "__main__":
    main()
