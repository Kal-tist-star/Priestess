"""Register bundled OFL font at application startup, including Windows offscreen."""
from pathlib import Path
from PyQt6.QtGui import QFont,QFontDatabase,QRawFont
FONT_FILE="NotoSansCJKsc-Regular.otf"
def install_portable_font(app,assets,*,required=False):
    path=Path(assets)/"fonts"/FONT_FILE
    if not path.is_file():
        if required:raise RuntimeError("便携字体资源缺失，请完整解压。")
        return None
    index=QFontDatabase.addApplicationFont(str(path))
    families=QFontDatabase.applicationFontFamilies(index) if index>=0 else []
    if not families:raise RuntimeError("无法加载内置中文字体。")
    font=QFont(families[0],10);raw=QRawFont.fromFont(font)
    if not raw.isValid() or not raw.supportsCharacter(ord("普")) or not raw.supportsCharacter(ord("A")):
        raise RuntimeError("中文字体引擎不可用。")
    app.setFont(font)
    return families[0]
