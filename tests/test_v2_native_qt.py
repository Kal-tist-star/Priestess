"""Actual PyQt6 offscreen click/worker/graph tests. Linux offscreen is not Windows real-device."""
import os,tempfile,unittest,time,threading,json
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
try:
    from PyQt6.QtWidgets import QApplication,QTabWidget,QDialogButtonBox
    from PyQt6.QtCore import Qt,QTimer
    from PyQt6.QtTest import QTest
    from src.gui.v2_window import V2Window,SettingsDialog,CardDialog,LifeDialog
except ImportError:QApplication=None
from src.core.v2.workspace import Workspace
from src.core.v2.provider import ModelConfig
class DelayedHandler(BaseHTTPRequestHandler):
    received=threading.Event()
    release=threading.Event()
    requests=[]
    status=200
    def log_message(self,*_):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append((body,self.headers.get("Authorization")))
        self.received.set();self.release.wait(5)
        self.send_response(self.status);self.send_header("Content-Type","text/event-stream");self.end_headers()
        if self.status!=200:return
        try:
            obj=json.dumps({"choices":[{"delta":{"content":"我在听。"},"index":0}]},ensure_ascii=False).encode()
            self.wfile.write(b"data: "+obj+b"\n\ndata: [DONE]\n\n");self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError):pass
@unittest.skipUnless(QApplication is not None,"PyQt6 optional unavailable")
class NativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"companion.sqlite3")
        self.gui=V2Window(self.w,Path(__file__).resolve().parents[1]/"assets/v2")
        self.gui.show();self.app.processEvents();self.addCleanup(self.close)
    def close(self):
        if self.gui.worker:
            self.gui.stop();self.wait_pred(lambda:self.gui.worker is None,10)
        self.gui.force_quit=True;self.gui.close();self.app.processEvents()
    def wait_pred(self,fn,limit=5):
        deadline=time.monotonic()+limit
        while not fn() and time.monotonic()<deadline:
            self.app.processEvents();QTest.qWait(15)
        self.assertTrue(fn())
    def send(self,text):
        self.gui.input.setPlainText(text);QTest.mouseClick(self.gui.send_btn,Qt.MouseButton.LeftButton)
        self.wait_pred(lambda:self.gui.worker is None)
    def test_close_cancels_pending_resize_refresh(self):
        self.gui.resize(920,650);self.app.processEvents()
        self.assertIsNotNone(self.gui._resize_timer)
        self.gui._resize_timer.start(140)
        self.assertTrue(self.gui._resize_timer.isActive())
        self.gui.force_quit=True;self.gui.close()
        self.assertFalse(self.gui._resize_timer.isActive())
        with patch.object(self.w,"messages",wraps=self.w.messages) as read:
            QTest.qWait(200);self.app.processEvents()
            self.assertFalse(read.called)
    def test_native_chat_memory_and_theme(self):
        self.assertEqual(self.gui.roles.count(),1)
        self.send("今天有点累");self.assertIn("关心",self.gui.mood.text())
        self.send("我喜欢喝咖啡");self.assertEqual(self.gui.memories.count(),1)
        self.assertGreater(self.w.graph(self.gui.scope)["revision"],0)
        self.assertGreater(len(self.gui.graph.scene().items()),2)
        self.gui.toggle_theme();self.assertEqual(self.w.option("theme"),"light")
        self.assertTrue(self.gui.room.isHidden())
        self.gui.toggle_room();self.assertFalse(self.gui.room.isHidden())
        self.gui.toggle_room();self.assertTrue(self.gui.room.isHidden())
        self.gui.toggle_pet();self.app.processEvents();self.assertTrue(self.gui.pet.isVisible())
        self.gui.toggle_pet();self.assertFalse(self.gui.pet.isVisible())
        self.assertEqual(len(self.w.messages(self.gui.scope)),4)
        if os.environ.get("PURESIS_TEST_SCREENSHOT_DIR"):
            p=Path(os.environ["PURESIS_TEST_SCREENSHOT_DIR"]);p.mkdir(parents=True,exist_ok=True)
            self.gui.apply_theme("dark");self.app.processEvents();self.gui.grab().save(str(p/"desktop-v2-dark.png"))
            self.gui.apply_theme("light");self.app.processEvents();self.gui.grab().save(str(p/"desktop-v2-light.png"))
    def test_short_partner_messages_render_once_and_commit_once(self):
        self.send("你好")
        messages=self.w.messages(self.gui.scope)
        self.assertEqual(len(messages),2)
        self.assertIn("\n",messages[-1]["content"])
        with patch.object(self.gui,"add_bubble",wraps=self.gui.add_bubble) as render:
            self.gui.refresh_chat()
            rendered=[args[0][1] for args in render.call_args_list if args[0][0]=="assistant"]
        self.assertEqual(len(rendered),1)
        self.assertEqual("\n".join(rendered),messages[-1]["content"])
    def test_all_stepper_buttons_and_composer_ime(self):
        from PyQt6.QtGui import QInputMethodEvent
        from src.gui.v2_window import conversational_pause
        for theme in ("dark","light"):
            self.gui.apply_theme(theme)
            for d,tab,fields in ((CardDialog(self.gui),1,("warm","tease","init")),(SettingsDialog(self.gui),1,("quiet1","quiet2","cap")),(LifeDialog(self.gui,self.gui.scope),None,("budget",))):
                d.show()
                if tab is not None:d.findChild(QTabWidget).setCurrentIndex(tab)
                self.app.processEvents()
                for field in fields:
                    control=getattr(d,field);control.setValue(control.minimum()+1)
                    before=control.value()
                    QTest.mouseClick(control.plus_button,Qt.MouseButton.LeftButton)
                    self.assertEqual(control.value(),before+1,(theme,field))
                    QTest.mouseClick(control.minus_button,Qt.MouseButton.LeftButton)
                    self.assertEqual(control.value(),before,(theme,field))
                    control.setValue(control.maximum())
                    self.assertFalse(control.plus_button.isEnabled())
                d.reject()
            from PyQt6.QtGui import QFocusEvent
            from PyQt6.QtCore import QEvent
            role=CardDialog(self.gui);role.show();self.app.processEvents()
            settings=SettingsDialog(self.gui);settings.show();self.app.processEvents()
            from src.gui.v2_window import HintLineEdit,HintTextEdit
            search=HintLineEdit();search.setPlaceholderText("搜索记忆")
            rich=HintTextEdit();rich.setPlaceholderText("多行测试")
            for inp in (self.gui.input,role.name,role.identity,role.tone,role.traits,role.examples,settings.model,search,rich):
                inp.clear()
                # Explicit native focus events make the test independent of
                # desktop focus policy and work on the Windows offscreen runner.
                QApplication.sendEvent(inp,QFocusEvent(QEvent.Type.FocusOut,Qt.FocusReason.OtherFocusReason))
                hint=inp.placeholderText();self.assertTrue(hint)
                QApplication.sendEvent(inp,QFocusEvent(QEvent.Type.FocusIn,Qt.FocusReason.MouseFocusReason))
                self.assertEqual(inp.placeholderText(),"",type(inp).__name__)
                QApplication.sendEvent(inp,QInputMethodEvent("dafeiyu",[]))
                self.assertEqual(inp.placeholderText(),"")
                self.assertTrue(inp._preedit)
                commit=QInputMethodEvent();commit.setCommitString("大肥鱼")
                QApplication.sendEvent(inp,commit)
                value=inp.toPlainText() if hasattr(inp,"toPlainText") else inp.text()
                self.assertEqual(value,"大肥鱼");self.assertFalse(inp._preedit)
                inp.clear();self.assertEqual(inp.placeholderText(),"")
                QApplication.sendEvent(inp,QFocusEvent(QEvent.Type.FocusOut,Qt.FocusReason.OtherFocusReason))
                self.assertEqual(inp.placeholderText(),hint)
                self.assertEqual(inp.accessibleDescription(),hint)
            role.reject();settings.reject()
        import random
        rng=random.Random(42)
        pauses=[conversational_pause("不知道",rng) for _ in range(10)]
        self.assertGreater(min(pauses),0);self.assertGreater(max(pauses)-min(pauses),.3)
        self.assertEqual(conversational_pause("帮我解决这个问题",rng),0)

    def test_exploration_dialog_real_worker_remains_local(self):
        self.w.set_option("quiet_start",0);self.w.set_option("quiet_end",0)
        dialog=LifeDialog(self.gui,self.gui.scope)
        dialog.show();self.app.processEvents()
        self.assertFalse(dialog.enabled.isChecked());self.assertFalse(dialog.online.isChecked())
        dialog.enabled.setChecked(True)
        QTest.mouseClick(dialog.run_btn,Qt.MouseButton.LeftButton)
        self.wait_pred(lambda:self.gui.life_worker is None,8)
        dialog.refresh()
        self.assertEqual(dialog.items.count(),1)
        record=self.gui.service.life.entries(self.gui.scope)[0]
        self.assertEqual(record["kind"],"local")
        self.assertEqual(len(self.w.messages(self.gui.scope)),0)
        self.assertIn("近期探索",dialog.profile.text())
        dialog.accept();self.app.processEvents()
    def test_native_reflection_authorization_and_budget_controls(self):
        self.w.set_option("quiet_start",0);self.w.set_option("quiet_end",0)
        self.gui.demo=False
        self.gui.config=ModelConfig("https://example.invalid/v1","fake","synthetic",True)
        dialogue=LifeDialog(self.gui,self.gui.scope);dialogue.show();self.app.processEvents()
        self.assertFalse(dialogue.reflect.isChecked());self.assertEqual(dialogue.budget.value(),3)
        self.assertEqual(dialogue.budget.maximum(),10)
        dialogue.enabled.setChecked(True);dialogue.reflect.setChecked(True);dialogue.budget.setValue(6)
        valid=json.dumps({"view":"我觉得这件事的取舍不只在外观，还要看误操作是否能撤销。","question":"能否让退回一步变得明显？","next_topic":"设计"},ensure_ascii=False)
        with patch("src.gui.v2_window.confirm",return_value=True),patch("src.core.v2.reflection.OpenAICompatible.complete",return_value=valid) as call:
            QTest.mouseClick(dialogue.run_btn,Qt.MouseButton.LeftButton)
            self.wait_pred(lambda:self.gui.life_worker is None,8)
            self.assertEqual(call.call_count,1)
        dialogue.refresh();self.assertEqual(dialogue.items.count(),1)
        self.assertIn("有日记",dialogue.items.item(0).text());self.assertIn("1/6",dialogue.usage.text())
        self.assertEqual(len(self.w.list_memories(self.gui.scope)),0)
        dialogue.accept();self.app.processEvents()
    def test_native_compact_layout_and_dialog_tabs(self):
        self.gui.resize(920,650);self.app.processEvents();QTest.qWait(200)
        self.send("我喜欢喝茶")
        self.assertIn("已确认",self.gui.memories.item(0).text())
        self.assertEqual(self.gui.scroll.horizontalScrollBar().maximum(),0)
        self.gui.apply_theme("light");self.app.processEvents()
        self.assertIn("已确认 1 条",self.gui.memory_count.text())
        settings=SettingsDialog(self.gui)
        tabs=settings.findChild(QTabWidget);self.assertEqual(tabs.count(),3)
        self.assertTrue(settings.demo.isChecked());self.assertFalse(settings.proactive.isChecked())
        settings.reject()
        role=CardDialog(self.gui,self.w.card(self.gui.scope.character_id))
        self.assertEqual(role.findChild(QTabWidget).count(),2)
        self.assertEqual(role.data(self.gui.scope.character_id).name,"霜璃")
        self.assertEqual(role.data(self.gui.scope.character_id).speech_profile,"internet_tsundere")
        role.speech_profile.setCurrentIndex(0)
        self.assertEqual(role.data(self.gui.scope.character_id).speech_profile,"general")
        role.reject()
    def test_model_settings_token_controls_and_preset(self):
        for theme in ("light","dark"):
            with self.subTest(theme=theme):
                self.gui.apply_theme(theme)
                d=SettingsDialog(self.gui);d.show();self.app.processEvents()
                try:
                    self.assertTrue(d.demo.isChecked())
                    self.assertIn("离线演示",d.mode_hint.text())
                    d.max_tok.setValue(347)
                    QTest.mouseClick(d.token_plus,Qt.MouseButton.LeftButton)
                    self.assertEqual(d.max_tok.value(),397)
                    QTest.mouseClick(d.token_minus,Qt.MouseButton.LeftButton)
                    self.assertEqual(d.max_tok.value(),347)
                    d.max_tok.lineEdit().setFocus();d.max_tok.lineEdit().selectAll()
                    QTest.keyClicks(d.max_tok.lineEdit(),"512")
                    self.assertEqual(d.max_tok.value(),512)
                    d.max_tok.setValue(2020);QTest.mouseClick(d.token_plus,Qt.MouseButton.LeftButton)
                    self.assertEqual(d.max_tok.value(),2048);self.assertFalse(d.token_plus.isEnabled())
                    d.max_tok.setValue(32);self.assertFalse(d.token_minus.isEnabled())
                    QTest.mouseClick(d.deepseek_preset_btn,Qt.MouseButton.LeftButton)
                    self.assertFalse(d.demo.isChecked());self.assertEqual(d.max_tok.value(),350)
                    self.assertIn("确认授权",d.mode_hint.text())
                    self.assertTrue(self.gui.demo);self.assertIsNone(self.gui.config)
                    d.demo.setChecked(True);self.assertIn("离线演示",d.mode_hint.text())
                finally:d.reject();self.app.processEvents()
    def test_model_settings_requires_confirmation_and_keeps_token_value(self):
        def choose_real():
            d=QApplication.activeModalWidget()
            self.assertIsInstance(d,SettingsDialog)
            QTest.mouseClick(d.deepseek_preset_btn,Qt.MouseButton.LeftButton)
            d.key.setText("  synthetic-not-a-real-key  ")
            d.max_tok.setValue(512)
            QTest.mouseClick(d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok),Qt.MouseButton.LeftButton)
        with patch("src.gui.v2_window.confirm",return_value=False) as confirm:
            QTimer.singleShot(40,choose_real);self.gui.settings()
            self.assertTrue(self.gui.demo);self.assertIsNone(self.gui.config);confirm.assert_called_once()
        with patch("src.gui.v2_window.confirm",return_value=True) as confirm:
            QTimer.singleShot(40,choose_real);self.gui.settings()
            self.assertFalse(self.gui.demo);self.assertTrue(self.gui.config.consent)
            self.assertEqual(self.gui.config.max_tokens,512);self.assertEqual(self.w.option("max_tokens"),512)
            self.assertEqual(self.gui.config.api_key,"synthetic-not-a-real-key")
            self.assertIn("已授权模型",self.gui.model_status.text());confirm.assert_called_once()
    def test_settings_pause_proactive_timer_and_live_persona_bands(self):
        from datetime import datetime,timedelta
        from src.core.v2.provider import OpenAICompatible
        self.gui.demo=False;self.gui.config=ModelConfig("https://example.invalid/v1","test","synthetic",True)
        self.gui.proactive_ai=True;self.w.set_option("proactive",True);self.w.set_option("quiet_start",0);self.w.set_option("quiet_end",0)
        now=datetime.now().astimezone()
        self.gui.service.scheduler.schedule(self.gui.scope,"greeting","今天的日常问候","modal-guard",now-timedelta(seconds=1),now+timedelta(hours=1))
        def simulated_dialog(dialog):
            self.assertTrue(self.gui._settings_open);self.gui.tick();QTest.qWait(80);self.assertIsNone(self.gui.proactive_worker)
            return 0
        with patch.object(SettingsDialog,"exec",simulated_dialog),patch.object(OpenAICompatible,"complete") as provider:
            self.gui.settings();provider.assert_not_called()
        self.assertFalse(self.gui._settings_open)
        role=CardDialog(self.gui);role.warm.setValue(20);role.tease.setValue(60);role.init.setValue(100)
        self.assertIn("克制",role.axis_summary.text());self.assertIn("温和接梗",role.axis_summary.text());self.assertIn("主动提供话题",role.axis_summary.text())
        role.reject()

    def test_proactive_ai_separate_consent_and_async_native_tick(self):
        from datetime import datetime,timedelta
        from src.core.v2.provider import OpenAICompatible
        def choose():
            d=QApplication.activeModalWidget()
            self.assertIsInstance(d,SettingsDialog)
            self.assertFalse(d.proactive_ai.isChecked())
            d.deepseek_preset_btn.click();d.key.setText("synthetic")
            d.proactive.setChecked(True);d.proactive_ai.setChecked(True)
            d.quiet1.setValue(0);d.quiet2.setValue(0)
            d.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        with patch("src.gui.v2_window.confirm",return_value=True) as approval:
            QTimer.singleShot(40,choose);self.gui.settings()
            self.assertEqual(approval.call_count,2);self.assertTrue(self.gui.proactive_ai)
        now=datetime.now().astimezone()
        self.gui.service.scheduler.schedule(self.gui.scope,"greeting","今天的日常问候","mock-native",now-timedelta(seconds=1),now+timedelta(hours=1))
        with patch.object(OpenAICompatible,"complete",return_value="路过打个招呼，今天还顺利吗？") as provider:
            self.gui.tick()
            self.wait_pred(lambda:self.gui.proactive_worker is None,8)
            provider.assert_called_once()
        msg=self.w.messages(self.gui.scope)[-1]
        self.assertIn("路过打个招呼",msg["content"])
        self.assertTrue(json.loads(msg["metadata"])["proactive_model"])
        self.gui.toggle_proactive();self.assertFalse(self.gui.proactive_ai)

    def test_connection_diagnosis_actual_dialog_click(self):
        # Seed private history to prove the independent probe doesn't access it.
        self.send("我喜欢秘密测试饮料")
        before=self.w.messages(self.gui.scope)
        saved=self.w.option("model","")
        d=SettingsDialog(self.gui);d.show();self.app.processEvents()
        self.assertFalse(d.test_btn.isEnabled())
        QTest.mouseClick(d.deepseek_preset_btn,Qt.MouseButton.LeftButton)
        self.assertTrue(d.test_btn.isEnabled())
        DelayedHandler.requests.clear();DelayedHandler.received.clear();DelayedHandler.release.clear()
        DelayedHandler.status=200
        srv=ThreadingHTTPServer(("127.0.0.1",0),DelayedHandler)
        t=threading.Thread(target=srv.serve_forever,daemon=True);t.start()
        try:
            d.url.setText(f"http://127.0.0.1:{srv.server_port}")
            d.key.setText("synthetic-not-real-key")
            with patch("src.gui.v2_window.confirm",return_value=False):
                QTest.mouseClick(d.test_btn,Qt.MouseButton.LeftButton)
                self.assertFalse(DelayedHandler.received.is_set())
                self.assertIsNone(d.test_worker)
            with patch("src.gui.v2_window.confirm",return_value=True):
                QTest.mouseClick(d.test_btn,Qt.MouseButton.LeftButton)
            self.wait_pred(DelayedHandler.received.is_set)
            self.assertFalse(d.key.isEnabled());self.assertTrue(d.test_btn.isEnabled())
            self.assertFalse(d.test_worker.isFinished())
            self.assertIn("正在连接",d.test_status.text())
            d.accept();self.assertTrue(d.isVisible())
            DelayedHandler.release.set()
            self.wait_pred(lambda:d.test_worker is None)
            self.assertIn("连接成功",d.test_status.text())
            body,auth=DelayedHandler.requests[0]
            self.assertEqual(auth,"Bearer synthetic-not-real-key")
            self.assertEqual(body["max_tokens"],64)
            self.assertEqual(body["messages"][-1]["content"],"回复 OK。")
            self.assertNotIn("秘密测试饮料",json.dumps(body,ensure_ascii=False))
            self.assertEqual(self.w.messages(self.gui.scope),before)
            self.assertEqual(self.w.option("model",""),saved)
            self.assertTrue(self.gui.demo);self.assertIsNone(self.gui.config)
            for code,expected in [(401,"认证失败"),(402,"账户余额不足"),(429,"请求限流")]:
                DelayedHandler.status=code
                with patch("src.gui.v2_window.confirm",return_value=True):
                    QTest.mouseClick(d.test_btn,Qt.MouseButton.LeftButton)
                self.wait_pred(lambda:d.test_worker is None)
                self.assertIn(expected,d.test_status.text())
                self.assertNotIn("synthetic-not-real-key",d.test_status.text())
            d.key.setText("different")
            self.assertIn("配置已变化",d.test_status.text())
            self.assertEqual(len(DelayedHandler.requests),4)
        finally:
            DelayedHandler.release.set();DelayedHandler.status=200
            if d.test_worker:self.wait_pred(lambda:d.test_worker is None,12)
            d.reject();srv.shutdown();srv.server_close();t.join()
    def test_native_switch_during_real_mock_stream(self):
        a=self.gui.scope
        b=self.w.create_character("傲娇测试角色");self.gui.reload_roles(a.character_id)
        DelayedHandler.received.clear();DelayedHandler.release.clear()
        srv=ThreadingHTTPServer(("127.0.0.1",0),DelayedHandler)
        t=threading.Thread(target=srv.serve_forever,daemon=True);t.start()
        try:
            self.gui.demo=False;self.gui.config=ModelConfig(f"http://127.0.0.1:{srv.server_port}","synthetic-model","",True)
            self.gui.input.setPlainText("最近有点烦");self.gui.send()
            self.wait_pred(DelayedHandler.received.is_set)
            self.gui.reload_roles(b.character_id);bs=self.gui.scope
            self.assertEqual(bs.character_id,b.character_id)
            DelayedHandler.release.set();self.wait_pred(lambda:self.gui.worker is None,10)
            self.assertEqual(self.w.messages(a)[-1]["content"],"我在听。")
            self.assertEqual(self.w.messages(bs),[])
        finally:
            DelayedHandler.release.set();srv.shutdown();srv.server_close();t.join()
if __name__=="__main__":unittest.main()
