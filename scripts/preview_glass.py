"""离屏渲染玻璃组件样例 → PNG (不需显示器)

用法: python scripts/preview_glass.py [角色] [dark|light]
输出: .superpowers/preview/glass_<角色>_<模式>.png
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QPushButton, QLineEdit, QCheckBox)
from PyQt6.QtGui import QColor, QPalette


def main():
    persona = sys.argv[1] if len(sys.argv) > 1 else "silver_wolf"
    mode = sys.argv[2] if len(sys.argv) > 2 else "dark"
    app = QApplication([])
    from src.gui import styles
    from src.gui.glass_decor import apply_glass
    styles.set_persona_accent(persona)
    styles.set_theme_mode(mode)

    w = QWidget()
    w.resize(460, 340)
    lay = QVBoxLayout(w)
    card = QWidget(); card.setObjectName("GlassCard")
    cl = QVBoxLayout(card)
    title = QLabel(f"{styles.resolved_tokens()['label']} · 设置预览 ({mode})")
    title.setObjectName("GlassSectionTitle")
    cl.addWidget(title)
    edit = QLineEdit(); edit.setPlaceholderText("输入框示例"); edit.setObjectName("GlassInput")
    cl.addWidget(edit)
    chk = QCheckBox("启用语音合成"); chk.setObjectName("GlassSwitch")
    cl.addWidget(chk)
    row = QHBoxLayout()
    b1 = QPushButton("保存设置"); b1.setObjectName("GlassPrimaryBtn")
    b2 = QPushButton("恢复默认"); b2.setObjectName("GlassSecondaryBtn")
    row.addWidget(b1); row.addWidget(b2)
    cl.addLayout(row)
    lay.addWidget(card)
    apply_glass(w)

    # 离屏平台默认浅色底, 深色令牌会因此不可见: 用令牌页面底色填充预览底
    pal = w.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor(styles.resolved_tokens()["bg_start"]))
    w.setPalette(pal)
    w.setAutoFillBackground(True)

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           ".superpowers", "preview")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"glass_{persona}_{mode}.png")
    w.show()
    app.processEvents()
    w.grab().save(out)
    print(out)


if __name__ == "__main__":
    main()
