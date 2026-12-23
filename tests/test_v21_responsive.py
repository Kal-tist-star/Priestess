"""Native Qt geometry and DPI simulation, with optional screenshots.

Run each factor in a fresh process so Qt applies its scale at startup:
  QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.25 python -m unittest discover -s tests -p test_v21_responsive.py -v
This tests logical geometry and Qt's device pixel ratio, not a real monitor's DPI.
"""
import os,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
try:
    from PyQt6.QtWidgets import QApplication,QTabWidget,QDialogButtonBox,QScrollArea
    from PyQt6.QtCore import QPoint,QRect,Qt
    from PyQt6.QtTest import QTest
    from src.gui.v2_window import V2Window,SettingsDialog,CardDialog
except ImportError:
    QApplication=None
from src.core.v2.workspace import Workspace

ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(QApplication is not None,"optional PyQt6 unavailable")
class ResponsiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"responsive.sqlite3")
        self.gui=V2Window(self.w,ROOT/"assets/v2");self.gui.show();self.app.processEvents()
        self.addCleanup(self._close)
    def _close(self):
        if self.gui.worker:
            self.gui.stop();self._wait(lambda:self.gui.worker is None,10)
        self.gui.force_quit=True;self.gui.close();self.app.processEvents()
    def _wait(self,fn,timeout=5):
        end=time.monotonic()+timeout
        while not fn() and time.monotonic()<end:QTest.qWait(15)
        self.assertTrue(fn())
    def _send(self,text):
        self.gui.input.setPlainText(text);self.gui.send()
        self._wait(lambda:self.gui.worker is None)
    def _settle(self):
        QTest.qWait(170);self.app.processEvents()
        self._wait(lambda:not self.gui._resize_timer or not self.gui._resize_timer.isActive(),2)
    def _rect(self,w):
        return QRect(w.mapTo(self.gui,QPoint(0,0)),w.size())
    def test_hybrid_bubbles_keep_exact_selectable_plain_text(self):
        from src.gui.v2_bubble import make_chat_bubble,CompactBubble,DocumentBubble
        short="霜璃，你好！<b>不是HTML</b>\n换行"
        url="https://example.invalid/"+("abc"*30)
        for text,provisional,expected in ((short,False,CompactBubble),(url,False,DocumentBubble),("正在想……",True,DocumentBubble)):
            b=make_chat_bubble(text,provisional=provisional)
            self.assertIsInstance(b,expected)
            b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
            self.assertTrue(b.textInteractionFlags()&Qt.TextInteractionFlag.TextSelectableByMouse)
            self.assertEqual(b.text(),text);self.assertEqual(b.toPlainText(),text)
            b.deleteLater()
    def test_layout_and_proportions_at_multiple_sizes_and_scale(self):
        g=self.gui
        short="你好"
        long="布局测试："+"这是用于检查聊天区域长文本自动换行和宽度比例的合成消息。"*10
        url="https://example.invalid/"+("abcdefghijklmnopqrstuvwxyz"*18)
        for text in (short,long,url):self._send(text)
        self._settle()
        dpr=float(g.devicePixelRatioF())
        if os.environ.get("PURESIS_VERIFY_DPI")=="1":
            expected=float(os.environ.get("QT_SCALE_FACTOR","1"))
            self.assertAlmostEqual(dpr,expected,delta=.06)
        screens=os.environ.get("PURESIS_RESPONSIVE_SCREENSHOT_DIR")
        if screens:Path(screens).mkdir(parents=True,exist_ok=True)
        for room in (False,True):
            if room==g.room.isHidden():g.toggle_room()
            for width,height in ((850,470),(1024,680),(1440,900),(1920,1080),(2560,1080),(3440,1440)):
                with self.subTest(room=room,width=width,height=height,dpr=dpr):
                    g.resize(width,height);self._settle()
                    self.assertEqual(g.size().width(),width)
                    self.assertEqual(g.size().height(),height)
                    sizes=g.split.sizes()
                    self.assertGreaterEqual(sizes[0],172);self.assertLessEqual(sizes[0],320)
                    self.assertGreaterEqual(sizes[1],360)
                    if room:self.assertTrue(245<=sizes[2]<=450)
                    else:self.assertEqual(sizes[2],0)
                    vw=g.scroll.viewport().width()
                    lane=g.chat_content.width()
                    self.assertLessEqual(lane,vw)
                    self.assertLessEqual(lane,1800)
                    self.assertGreaterEqual(lane,min(vw,1140))
                    # The native Windows fractional-DPI viewport may round a
                    # wide (1000+ logical pixel) lane by a few pixels while
                    # the non-native styled scrollbar settles. Six logical
                    # pixels is <0.6% of width; compact and integral-DPI
                    # layouts still require the tighter two-pixel constraint.
                    tolerance=6 if lane>=1000 and abs(dpr-round(dpr))>.01 else 2
                    self.assertLessEqual(abs(g.composer_lane.width()-lane),tolerance)
                    chat_left=self._rect(g.chat_content).left()+g.chat_layout.contentsMargins().left()
                    chat_right=self._rect(g.chat_content).right()-g.chat_layout.contentsMargins().right()
                    card=self._rect(g.compose)
                    self.assertLessEqual(abs(card.left()-chat_left),tolerance)
                    self.assertLessEqual(abs(card.right()-chat_right),tolerance)
                    self.assertEqual(g.scroll.horizontalScrollBar().maximum(),0)
                    self.assertEqual(g.sidebar_scroll.horizontalScrollBar().maximum(),0)
                    for control in (g.input,g.send_btn,g.stop_btn,g.room_toggle,g.roles,g.convs):
                        self.assertTrue(control.isVisible())
                        # Sidebar lists may scroll below its viewport but are
                        # laid out at their full useful height, not clipped.
                        self.assertGreater(control.height(),24)
                    self.assertTrue(card.contains(self._rect(g.send_btn)))
                    self.assertTrue(card.contains(self._rect(g.input)))
                    self.assertTrue(card.contains(self._rect(g.stop_btn)))
                    for bubble,column,_ in g._bubble_items:
                        self.assertLessEqual(bubble.width(),column.width()+1)
                        self.assertLessEqual(bubble.width(),880)
                        self.assertGreaterEqual(bubble.height(),bubble.heightForWidth(bubble.width())-1)
                        self.assertEqual(bubble.toPlainText(),bubble.text())
                    self.assertTrue(any(b.text()==url for b,_,_ in g._bubble_items))
                    self.assertTrue(any(b.text()==long for b,_,_ in g._bubble_items))
                    print(f"responsive DPR={dpr:g} room={room} logical={width}x{height} split={sizes} viewport={vw} lane={lane} composer={g.composer_lane.width()} left_delta={card.left()-chat_left}")
                    if screens and (width,room) in {(850,True),(1920,False),(2560,True)}:
                        g.grab().save(str(Path(screens)/f"rc4-dpr{dpr:g}-{width}x{height}-room{int(room)}.png"))
    def test_compact_dialogs_scroll_instead_of_hiding_save(self):
        g=self.gui
        for dialog_type,controls in (
            (SettingsDialog,(("demo","url","model","deepseek_preset_btn","key","max_tok","token_minus","token_plus","test_btn","test_status"),("proactive","proactive_ai","quiet1","quiet2","cap","pet","voice","pace","motion","tray"),())),
            (CardDialog,(("name","identity","tone","traits","avatar"),("speech_profile","examples","warm","tease","init"))),
        ):
            d=dialog_type(g);d.show();self.app.processEvents()
            bounds=d.screen().availableGeometry()
            self.assertLessEqual(d.width(),max(420,bounds.width()-28))
            self.assertLessEqual(d.height(),max(350,bounds.height()-56))
            # Deliberately exercise a viewport narrower than the Windows
            # 150% DPI regression (455 logical px), even on large displays.
            d.resize(min(455,d.width()),min(470,d.height()));QTest.qWait(75)
            tabs=d.findChild(QTabWidget);buttons=d.findChild(QDialogButtonBox)
            save=buttons.button(QDialogButtonBox.StandardButton.Ok)
            self.assertTrue(d.rect().contains(QRect(save.mapTo(d,QPoint(0,0)),save.size())))
            for i,names in enumerate(controls):
                with self.subTest(dialog=dialog_type.__name__,tab=i):
                    tabs.setCurrentIndex(i);QTest.qWait(45)
                    scroll=tabs.currentWidget();self.assertIsInstance(scroll,QScrollArea)
                    self.assertLessEqual(scroll.widget().width(),scroll.viewport().width()+1)
                    for name in names:
                        control=getattr(d,name)
                        bar=scroll.verticalScrollBar();target=control.mapTo(scroll.widget(),QPoint(0,0)).y()+control.height()//2-scroll.viewport().height()//2
                        bar.setValue(target);QTest.qWait(10)
                        visible=QRect(control.mapTo(scroll.viewport(),QPoint(0,0)),control.size())
                        self.assertTrue(scroll.viewport().rect().contains(visible),f"{name}: {visible} exceeds {scroll.viewport().rect()}")
                    self.assertTrue(d.rect().contains(QRect(save.mapTo(d,QPoint(0,0)),save.size())))
            QTest.mouseClick(save,Qt.MouseButton.LeftButton);self.assertEqual(d.result(),1)
            print(f"compact dialog DPR={d.devicePixelRatioF():g} {dialog_type.__name__} logical={d.width()}x{d.height()}, save reachable")
    def test_reflow_keeps_widgets_and_does_not_read_history(self):
        self._send("给你发一条测试内容")
        g=self.gui;self._settle()
        bubbles=tuple(b for b,_,_ in g._bubble_items)
        self.assertTrue(bubbles)
        with patch.object(self.w,"messages",wraps=self.w.messages) as read:
            g.resize(900,520);self._settle();g.resize(1680,1000);self._settle()
            self.assertFalse(read.called)
        self.assertEqual(tuple(b for b,_,_ in g._bubble_items),bubbles)
        self.assertEqual(g.scroll.horizontalScrollBar().maximum(),0)

if __name__=="__main__":unittest.main()
