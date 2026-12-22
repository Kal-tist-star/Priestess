"""Native memory observatory uses real scoped local records and only view-state changes."""
import json,os,tempfile,unittest
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
try:
 from PyQt6.QtWidgets import QApplication,QLineEdit,QComboBox,QListWidget
 from PyQt6.QtCore import Qt,QPoint,QTimer
 from PyQt6.QtTest import QTest
 from src.gui.v2_galaxy import GalaxyCanvas,MAX_STARS
 from src.gui.v2_window import V2Window
except ImportError:QApplication=None
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService

@unittest.skipUnless(QApplication is not None,"PyQt6 unavailable")
class GalaxyTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
    self.w=Workspace(Path(self.tmp.name)/"companion.sqlite3");self.s=self.w.new_conversation(self.w.characters()[0].character_id)
    self.srv=CompanionService(self.w)
 def say(self,text,scope=None):
    scope=scope or self.s;tid,m=self.w.begin(scope,text);return self.srv.respond(scope,tid,m,demo=True)
 def test_provenance_is_real_scoped_and_cited(self):
    self.say("我喜欢咖啡")
    other=self.w.create_character("另一个角色");bs=self.w.new_conversation(other.character_id)
    self.say("我喜欢旅行",bs)
    e=self.w.list_memories(self.s)[0];foreign=self.w.list_memories(bs)[0]
    self.assertEqual(self.w.memory_source_messages(self.s,e.id)[0]["content"],"我喜欢咖啡")
    with self.assertRaises(KeyError):self.w.memory_source_messages(self.s,foreign.id)
    self.say("记得我喜欢什么吗")
    self.assertIn(e.id,self.w.latest_context_evidence(self.s));self.assertNotIn(foreign.id,self.w.latest_context_evidence(self.s))
    self.w.forget(self.s,e.id)
    self.assertFalse(self.w.memory_source_messages(self.s,e.id))
 def test_canvas_interaction_excludes_sensitive_and_keeps_data(self):
    self.say("我喜欢咖啡");self.say("记住：我喜欢小猫");self.say("我明天准备面试");self.say("记住：我的密码是合成数据")
    records=self.w.list_memories(self.s);self.assertEqual(len(records),4)
    g=GalaxyCanvas(role_name="测试");g.resize(800,530);g.show();self.addCleanup(g.close)
    g.set_records(records,[records[0].id]);self.app.processEvents();g.grab()
    self.assertEqual(len(g.points),3)
    self.assertNotIn(next(m.id for m in records if m.sensitive),g.points)
    mid=next(m.id for m in records if m.kind=="preference")
    x,y=g.points[mid];picked=[];g.picked.connect(picked.append)
    QTest.mouseClick(g,Qt.MouseButton.LeftButton,pos=QPoint(int(x),int(y)))
    self.assertEqual(picked,[mid]);self.assertEqual(g.selected_id,mid)
    previous=g.yaw;QTest.mousePress(g,Qt.MouseButton.LeftButton,pos=QPoint(380,270));QTest.mouseMove(g,QPoint(430,285),20);QTest.mouseRelease(g,Qt.MouseButton.LeftButton,pos=QPoint(430,285))
    self.assertNotEqual(g.yaw,previous)
    g.grab();self.assertNotEqual(g.points[mid],(x,y))
    zoom=g.zoom;QTest.keyClick(g,Qt.Key.Key_Plus);self.assertGreater(g.zoom,zoom)
    g.reset_view();self.assertEqual(g.zoom,1.)
    self.assertEqual(self.w.list_memories(self.s),records)
 def test_observatory_modal_filters_and_scope(self):
    self.say("我喜欢咖啡");self.say("我明天准备面试")
    other=self.w.create_character("另一个角色");other_scope=self.w.new_conversation(other.character_id);self.say("我喜欢音乐",other_scope)
    gui=V2Window(self.w,Path(__file__).resolve().parents[1]/"assets/v2");gui.show();self.app.processEvents()
    self.addCleanup(gui.close);gui.reload_roles(self.s.character_id);gui.load_convs(self.s.character_id,self.s.conversation_id)
    errors=[]
    def check():
      dialog=self.app.activeModalWidget()
      try:
       self.assertIsNotNone(dialog)
       canvas=dialog.findChild(GalaxyCanvas);self.assertEqual(len(canvas.records),2)
       search=dialog.findChild(QLineEdit,"galaxySearch");search.setText("咖啡")
       self.app.processEvents();self.assertEqual(len(canvas.records),1);self.assertIn("咖啡",canvas.records[0].text)
       search.clear();kind=dialog.findChild(QComboBox,"galaxyKind");kind.setCurrentIndex(kind.findData("episode"));self.app.processEvents()
       self.assertEqual(len(canvas.records),1);self.assertEqual(canvas.records[0].kind,"episode")
       kind.setCurrentIndex(0);states=dialog.findChild(QComboBox,"galaxyStatus");states.setCurrentIndex(states.findData("unverified"));self.app.processEvents()
       self.assertEqual(len(canvas.records),1);self.assertEqual(canvas.records[0].status,"unverified")
      except Exception as e:errors.append(e)
      finally:
       if dialog:dialog.reject()
    QTimer.singleShot(100,check);gui.expand_graph()
    if errors:raise errors[0]
 def test_bounded_overview_and_select_remaining(self):
    for i in range(MAX_STARS+3):self.w.propose(self.s,f"合成记录 {i}",(str(i),),kind="fact")
    records=self.w.list_memories(self.s)
    g=GalaxyCanvas();g.set_records(records);self.assertEqual(len(g.displayed),MAX_STARS)
    g.select(records[-1].id);self.assertIn(records[-1].id,[m.id for m in g.displayed])
    self.assertEqual(len(g.displayed),MAX_STARS)
if __name__=="__main__":unittest.main()
