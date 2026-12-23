"""Native offscreen coverage for cache, original art, timing, and controls."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtCore import QPoint, QSize, Qt
    from PyQt6.QtGui import QColor, QPainter, QPixmap
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from src.gui.v2_pet import PetWidget
except ImportError:
    QApplication = None

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets/v2"


@unittest.skipUnless(QApplication is not None, "PyQt6 optional unavailable")
class PetQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def pet(self, folder):
        obj = PetWidget(folder)
        self.addCleanup(obj.close)
        return obj

    def test_fallback_crop_and_dpr_cache(self):
        # A source checkout need not download the private-package HD atlas.
        with tempfile.TemporaryDirectory() as d:
            from shutil import copy2
            folder = Path(d)
            copy2(ASSETS / "pet-row-0.png", folder / "pet-row-0.png")
            p = self.pet(folder)
            low = p._source_frame(0, 0)
            self.assertEqual(low.size(), QSize(96, 104))
            self.assertEqual(p.source_cell_size, QSize(96, 104))
            def pix(dpr):
                px = p._scaled_frame(0, 0, dpr)
                self.assertEqual(px.size(), QSize(round(144*dpr), round(156*dpr)))
                self.assertAlmostEqual(px.devicePixelRatio(), dpr)
                return px
            first = pix(1.0)
            self.assertEqual(first.cacheKey(), pix(1.0).cacheKey())
            self.assertNotEqual(first.cacheKey(), pix(1.5).cacheKey())
            pix(2.0)

    def test_hd_atlas_crop_prefers_native_detail(self):
        # Deliberately synthetic RGBA atlas, not a network or license dependency.
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            atlas = QPixmap(1536, 2288)
            atlas.fill(Qt.GlobalColor.transparent)
            paint = QPainter(atlas)
            paint.fillRect(192*2, 208*3, 192, 208, QColor("#ad5721"))
            paint.end()
            self.assertTrue(atlas.save(str(folder / PetWidget.ATLAS_NAME)))
            p = self.pet(folder)
            frame = p._source_frame(3, 2)
            self.assertEqual(frame.size(), QSize(192, 208))
            self.assertEqual(p.source_cell_size, QSize(192, 208))
            self.assertEqual(frame.toImage().pixelColor(80, 80), QColor("#ad5721"))
            p.set_state("wave")
            px = p._scaled_frame(3, 2, 1.5)
            self.assertEqual(px.size(), QSize(216, 234))
            self.assertEqual(px.toImage().pixelColor(100, 100), QColor("#ad5721"))
            for row in range(5):
                for col in range(8):
                    p._scaled_frame(row, col, 1)
            self.assertLessEqual(len(p._cache), PetWidget.PIXMAPS_LIMIT)

    def test_original_pose_cadence_continuous_idle_and_fixed_working_head(self):
        p = self.pet(ASSETS)
        self.assertEqual(p.timer.interval(), 16)
        self.assertFalse(p.timer.isActive())
        frames = [p.frame_at(i / 60) for i in range(60)]
        self.assertGreaterEqual(len({v[1] for v in frames}), 5)
        self.assertGreater(len({round(v[2], 3) for v in frames}), 30)
        p.set_state("working")
        working = [p.frame_at(i / 60) for i in range(60)]
        self.assertGreaterEqual(len({v[1] for v in working}), 6)
        self.assertTrue(all(v[2] == 0 for v in working))
        p.set_state("right")
        run = [p.frame_at(i / 60) for i in range(60)]
        self.assertEqual(len({v[1] for v in run}), 8)
        p.low_motion = True
        self.assertTrue(all(p.frame_at(i/60) == (1, 0, 0.0) for i in range(60)))

    def test_visibility_reduced_motion_and_right_click(self):
        p = self.pet(ASSETS)
        with patch.object(p, "gaze_frame", return_value=None):
            p.show()
            self.app.processEvents()
            self.assertTrue(p.timer.isActive())
            QTest.qWait(180)
            self.assertFalse(p._current_pix.isNull())
            self.assertGreater(len(p._cache), 0)
            # The real paint path produces an RGBA image on the transparent overlay.
            grab = p.grab().toImage()
            self.assertGreater(grab.width(), 0)
            self.assertTrue(grab.hasAlphaChannel())
            p.low_motion = True
            self.assertFalse(p.timer.isActive())
            self.assertEqual(p._frame_id, (0, 0))
            p.low_motion = False
            self.assertTrue(p.timer.isActive())
            QTest.mouseClick(p, Qt.MouseButton.RightButton, pos=QPoint(70, 75))
            self.assertFalse(p.isVisible())
            self.assertFalse(p.timer.isActive())
            self.assertEqual(len(p._cache), 0)
            self.assertTrue(p._atlas.isNull())

    def test_gaze_directions_and_double_click_wave(self):
        p = self.pet(ASSETS)
        self.assertEqual(p.gaze_frame(0, -100), (9, 0))
        self.assertEqual(p.gaze_frame(100, 0), (9, 4))
        self.assertEqual(p.gaze_frame(0, 100), (10, 0))
        self.assertEqual(p.gaze_frame(-100, 0), (10, 4))
        self.assertIsNone(p.gaze_frame(0, 0))
        p.show()
        self.app.processEvents()
        QTest.mouseDClick(p, Qt.MouseButton.LeftButton, pos=QPoint(70, 75))
        self.assertEqual(p.state, "wave")
        self.assertTrue(p._wave_timer.isActive())
        # A subsequent chat reaction must not be overwritten by stale timeout.
        p.set_state("working")
        self.assertFalse(p._wave_timer.isActive())
        p._finish_wave()
        self.assertEqual(p.state, "working")


if __name__ == "__main__":
    unittest.main()
