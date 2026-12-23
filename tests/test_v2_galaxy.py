"""Native memory observatory uses real scoped local records and only view-state changes."""
import json,os,tempfile,unittest
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
try:
 from PyQt6.QtWidgets import QApplication,QLineEdit,QComboBox,QListWidget,QSlider,QPushButton,QTextEdit,QLabel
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
       rotate=dialog.findChild(QPushButton,"galaxyRotate");self.assertEqual(rotate.text(),"暂停旋转")
       yaw=canvas.yaw;QTest.qWait(90);self.assertNotEqual(canvas.yaw,yaw)
       QTest.mouseClick(rotate,Qt.MouseButton.LeftButton);self.assertEqual(rotate.text(),"开始旋转")
       tier=dialog.findChild(QComboBox,"galaxyTier");mark=dialog.findChild(QPushButton,"galaxyApplyTier")
       rows=dialog.findChild(QListWidget,"galaxyRecords")
       confirmed=next(m for m in canvas.records if m.status=="confirmed")
       row=next(i for i in range(rows.count()) if rows.item(i).data(Qt.ItemDataRole.UserRole)==confirmed.id)
       rows.setCurrentRow(row);self.assertTrue(tier.isEnabled())
       tier.setCurrentIndex(tier.findData("ordinary"));QTest.mouseClick(mark,Qt.MouseButton.LeftButton)
       self.assertEqual(self.w.memory_tiers(self.s)[confirmed.id],"ordinary")
       search=dialog.findChild(QLineEdit,"galaxySearch");search.setText("咖啡")
       self.app.processEvents();self.assertEqual(len(canvas.records),1);self.assertIn("咖啡",canvas.records[0].text)
       search.clear();kind=dialog.findChild(QComboBox,"galaxyKind");kind.setCurrentIndex(kind.findData("episode"));self.app.processEvents()
       self.assertEqual(len(canvas.records),1);self.assertEqual(canvas.records[0].kind,"episode")
       kind.setCurrentIndex(0);states=dialog.findChild(QComboBox,"galaxyStatus");states.setCurrentIndex(states.findData("unverified"));self.app.processEvents()
       self.assertEqual(len(canvas.records),1);self.assertEqual(canvas.records[0].status,"unverified")
       states.setCurrentIndex(0)
       slider=dialog.findChild(QSlider,"galaxyTimeline")
       slider.setValue(0);self.app.processEvents();self.assertFalse(canvas.records);self.assertFalse(canvas.archive)
       slider.setValue(slider.maximum());self.app.processEvents();self.assertEqual(len(canvas.records),2);self.assertEqual(len(canvas.archive),4)
       rows=dialog.findChild(QListWidget,"galaxyRecords");count=rows.count()
       slider.setSliderDown(True);slider.setValue(0);self.app.processEvents()
       self.assertEqual(rows.count(),count);self.assertEqual(canvas._replay_ids,set())
       slider.setSliderDown(False);self.app.processEvents();self.assertEqual(rows.count(),0)
       slider.setValue(slider.maximum());kind.setCurrentIndex(kind.findData("archive"));self.app.processEvents()
       self.assertTrue(rows.count());rows.setCurrentRow(0)
       source=dialog.findChild(QPushButton,"galaxySource");self.assertTrue(source.isEnabled());self.assertFalse(tier.isEnabled());self.assertEqual(tier.currentIndex(),-1)
       detail=dialog.findChild(QTextEdit,"galaxyDetail");self.assertIn("只有已确认记忆",detail.toPlainText())
       self.assertTrue(source.isVisibleTo(dialog))
       def close_source():
        src=self.app.activeModalWidget()
        if src and src is not dialog:src.reject()
       QTimer.singleShot(30,close_source);QTest.mouseClick(source,Qt.MouseButton.LeftButton)

      except Exception as e:errors.append(e)
      finally:
       if dialog:dialog.reject()
    QTimer.singleShot(100,check);gui.expand_graph()
    if errors:raise errors[0]
 def test_archive_actual_history_filters_and_core_flags(self):
    self.say("我喜欢咖啡");e=self.w.list_memories(self.s)[0]
    self.assertEqual(self.w.memory_tiers(self.s)[e.id],"important")
    self.w.set_memory_tier(self.s,e.id,"core");self.assertEqual(self.w.memory_tiers(self.s)[e.id],"core")
    self.assertEqual(Workspace(self.w.path).memory_tiers(self.s)[e.id],"core")
    from src.core.v2.backup import export,restore
    backup=Path(self.tmp.name)/"tier.p2backup";export(self.w,backup,"synthetic-password")
    restored=restore(backup,Path(self.tmp.name)/"restored"/"companion.sqlite3","synthetic-password")
    self.assertEqual(Workspace(restored).memory_tiers(self.s)[e.id],"core")
    self.say("我明天准备面试");unverified=next(m for m in self.w.list_memories(self.s) if m.status=="unverified")
    with self.assertRaises(ValueError):self.w.set_memory_tier(self.s,unverified.id,"core")
    self.say("记住：我的密码是合成数据")
    tid,m=self.w.begin(self.s,"不要显示失败轮内容");self.w.fail(self.s,tid,"failed")
    other=self.w.create_character("隔离");other_scope=self.w.new_conversation(other.character_id);self.say("另外角色的聊天",other_scope)
    self.assertEqual(len(self.w.observatory_archive(self.s)),4)
    self.assertFalse(any("另外角色" in r["text"] or "密码" in r["text"] or "失败轮" in r["text"] for r in self.w.observatory_archive(self.s)))
    self.w.forget(self.s,e.id);self.assertNotIn(e.id,self.w.memory_tiers(self.s));self.assertEqual(len(self.w.observatory_archive(self.s)),2)
 def test_raw_stars_are_real_selectable_and_bounded(self):
    for i in range(4):self.say(f"今天聊天第{i}条")
    rows=self.w.observatory_archive(self.s)
    self.assertEqual(len(rows),8)
    g=GalaxyCanvas();g.resize(800,530);g.show();self.addCleanup(g.close);g.set_archive(rows);self.app.processEvents();g.grab()
    self.assertEqual(set(g.raw_points),{r["id"] for r in rows})
    result=[];g.archive_picked.connect(result.append)
    mid=rows[0]["id"];x,y=g.raw_points[mid];QTest.mouseClick(g,Qt.MouseButton.LeftButton,pos=QPoint(round(x),round(y)))
    self.assertEqual(result,[mid])
    g.set_archive(rows[:3]);g.grab();self.assertEqual(len(g.raw_points),3)
 def test_bounded_overview_and_select_remaining(self):
    for i in range(MAX_STARS+3):self.w.propose(self.s,f"合成记录 {i}",(str(i),),kind="fact")
    records=self.w.list_memories(self.s)
    g=GalaxyCanvas();g.set_records(records);self.assertEqual(len(g.displayed),MAX_STARS)
    g.select(records[-1].id);self.assertIn(records[-1].id,[m.id for m in g.displayed])
    self.assertEqual(len(g.displayed),MAX_STARS)
if __name__=="__main__":unittest.main()
