import os,sys,unittest
from pathlib import Path
from unittest.mock import patch
import run_v2
class Portable(unittest.TestCase):
    def test_source_default_stays_isolated(self):
        with patch.object(sys,"frozen",False,create=True),patch.dict(os.environ,{"LOCALAPPDATA":"some-local-root"}):
            self.assertEqual(run_v2.default_data_dir(),Path("some-local-root")/"PriestessV21")
    def test_frozen_default_beside_binary_not_localappdata(self):
        exe=Path.cwd()/"portable-candidate"/"PriestessV21.exe"
        with patch.object(sys,"frozen",True,create=True),patch.object(sys,"executable",str(exe)),patch.dict(os.environ,{"LOCALAPPDATA":"old-location"}):
            self.assertEqual(run_v2.default_data_dir(),exe.parent.resolve()/"PriestessV21-userdata")
    def test_soak_requires_explicit_isolated_directory(self):
        with patch.object(sys,"argv",["run_v2.py","--smoke-seconds","1"]),patch.dict(os.environ,{"QT_QPA_PLATFORM":"offscreen"}):
            with self.assertRaises(SystemExit):run_v2.main()
    def test_packaged_font_required(self):
        from src.gui.v2_fonts import install_portable_font
        with self.assertRaises(RuntimeError):
            install_portable_font(None,Path("nonexistent-fixture-fonts"),required=True)
        self.assertIsNone(install_portable_font(None,Path("nonexistent-fixture-fonts")))
    def test_font_glyphs(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtGui import QRawFont,QFont
        from src.gui.v2_fonts import install_portable_font,FONT_FILE
        assets=Path(run_v2.__file__).parent/"assets/v2"
        if not (assets/"fonts"/FONT_FILE).is_file():self.skipTest("optional source font not prepared")
        app=QApplication.instance() or QApplication([])
        family=install_portable_font(app,assets,required=True)
        raw=QRawFont.fromFont(QFont(family,10))
        for c in "普瑞赛斯霜璃ABC"+chr(0x25c6)+chr(0x2197)+chr(0x25c9)+chr(0x25cc):
            self.assertTrue(raw.supportsCharacter(ord(c)),c)
if __name__=="__main__":unittest.main()
