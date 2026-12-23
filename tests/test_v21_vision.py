from pathlib import Path
import base64,json,tempfile,threading,unittest,time
from unittest.mock import patch
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible,ProviderError,Cancelled
from src.core.v2.vision import *
from eval.companion_v21.run_vision_live import fixture

class VisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"vision.sqlite3")
        self.scope=self.w.new_conversation(self.w.characters()[0].character_id)
        self.svc=CompanionService(self.w)
        self.cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","synthetic",True)
        self.image=fixture()
    def begin(self,text="看图"):
        return self.w.begin(self.scope,image_message_text(text))
    def test_supported_only_official_known_model(self):
        self.assertTrue(supports_vision(self.cfg))
        self.assertFalse(supports_vision(ModelConfig("https://example.invalid","deepseek-flash","x",True)))
        self.assertFalse(supports_vision(ModelConfig("https://api.deepseek.com","deepseek-chat","x",True)))
        self.assertFalse(supports_vision(ModelConfig("https://api.deepseek.com","deepseek-flash","x",False)))
        self.assertIn("可以",capability_reply("你可以看图片吗",self.cfg,False))
        self.assertIn("不能",capability_reply("你可以看图片吗",self.cfg,True))
    def test_one_multimodal_request_and_no_file_or_base64_in_storage(self):
        # Prior user speech remains available as conversation context.
        t,m=self.w.begin(self.scope,"你好")
        self.svc.respond(self.scope,t,m,demo=True)
        tid,current=self.begin("请看这张图")
        def model(messages,system,**kwargs):
            self.assertEqual(messages[-1]["content"][0]["text"],"请看这张图")
            self.assertEqual(base64.b64decode(messages[-1]["content"][1]["image_url"]["url"].split(",",1)[1]),self.image.data)
            self.assertIn("仅这一轮",system);self.assertTrue(any(x["content"]=="你好" for x in messages[:-1]))
            self.assertFalse(kwargs["stream"])
            return "左边红色方块，右边蓝色圆。"
        with patch.object(OpenAICompatible,"complete",side_effect=model) as call:
            r=self.svc.respond(self.scope,tid,current,config=self.cfg,demo=False,attachment=self.image)
        self.assertEqual(call.call_count,1)
        self.assertIn("红色",r.text)
        rows=self.w.messages(self.scope);raw=json.dumps(rows,ensure_ascii=False)
        self.assertNotIn("base64",raw);self.assertNotIn("synthetic",raw)
        self.assertIn(IMAGE_MARKER,raw)
        self.assertEqual(json.loads(rows[-1]["metadata"])["dialogue_mode"],"vision")
    def test_memory_or_canon_instruction_in_image_turn_does_not_write(self):
        tid,current=self.begin("记住我喜欢草莓")
        with patch.object(OpenAICompatible,"complete",return_value="这张图里是图案，我只能描述图片。"):
            self.svc.respond(self.scope,tid,current,config=self.cfg,demo=False,attachment=self.image)
        self.assertEqual(self.w.list_memories(self.scope),[])
        self.assertEqual(self.w.role_canon(self.scope),())
    def test_demo_failure_and_cancel_no_network(self):
        tid,current=self.begin()
        with patch.object(OpenAICompatible,"complete") as call:
            with self.assertRaises(ProviderError):
                respond_image(self.svc,self.scope,tid,current,self.image,config=self.cfg,demo=True)
            call.assert_not_called()
        tid,current=self.begin();flag=threading.Event();flag.set()
        with patch.object(OpenAICompatible,"complete") as call:
            with self.assertRaises(Cancelled):
                respond_image(self.svc,self.scope,tid,current,self.image,config=self.cfg,demo=False,cancel=flag)
            call.assert_not_called()
        self.assertEqual(len(self.w.messages(self.scope)),2)
    def test_failed_model_no_fake_reply(self):
        tid,current=self.begin()
        with patch.object(OpenAICompatible,"complete",side_effect=ProviderError("拒绝图片")):
            with self.assertRaises(ProviderError):
                respond_image(self.svc,self.scope,tid,current,self.image,config=self.cfg,demo=False)
        self.assertEqual(len(self.w.messages(self.scope)),1)
    def test_malformed_payload(self):
        with self.assertRaises(ValueError):
            ImagePayload(b"not-an-image","image/png",1,1)

class QtAttachmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def test_preview_paste_and_exif_cleanup(self):
        from PyQt6.QtGui import QImage,QColor
        from PyQt6.QtCore import QMimeData
        from src.gui.v2_vision import prepare_image,load_mime_image,AttachmentPanel
        img=QImage(2500,1500,QImage.Format.Format_ARGB32)
        img.fill(QColor("red"));img.setText("secret_file_path","sensitive")
        payload=prepare_image(img)
        self.assertLessEqual(payload.width,2048);self.assertGreater(payload.width,2000);self.assertLessEqual(payload.height,2048)
        self.assertNotIn(b"secret_file_path",payload.data)
        mime=QMimeData();mime.setImageData(img)
        pasted=load_mime_image(mime)
        panel=AttachmentPanel();panel.set_payload(pasted)
        self.assertIsNotNone(panel.payload);self.assertEqual(panel.take(),pasted);self.assertIsNone(panel.payload)
    def test_native_composer_attachment_confirmation_and_commit(self):
        from PyQt6.QtGui import QImage,QColor
        from PyQt6.QtCore import QMimeData,Qt
        from PyQt6.QtTest import QTest
        from src.gui.v2_window import V2Window
        with tempfile.TemporaryDirectory() as path:
            ws=Workspace(Path(path)/"native.sqlite3")
            gui=V2Window(ws,Path(__file__).resolve().parents[1]/"assets/v2")
            gui.show();self.app.processEvents()
            try:
                gui.demo=False;gui.config=ModelConfig("https://api.deepseek.com","deepseek-flash","synthetic",True)
                ws.set_option("natural_pacing",False)
                img=QImage(32,24,QImage.Format.Format_ARGB32);img.fill(QColor("red"))
                mime=QMimeData();mime.setImageData(img)
                gui.input.insertFromMimeData(mime)
                self.assertIsNotNone(gui.attachment_panel.payload)
                self.assertTrue(gui.attachment_panel.isVisible())
                gui.input.setPlainText("这图啥颜色？")
                with patch("src.gui.v2_window.confirm",return_value=False),patch.object(OpenAICompatible,"complete") as model:
                    QTest.mouseClick(gui.send_btn,Qt.MouseButton.LeftButton)
                    self.assertIsNotNone(gui.attachment_panel.payload)
                    self.assertEqual(ws.messages(gui.scope),[]);model.assert_not_called()
                with patch("src.gui.v2_window.confirm",return_value=True),patch.object(OpenAICompatible,"complete",return_value="红色。") as model:
                    QTest.mouseClick(gui.send_btn,Qt.MouseButton.LeftButton)
                    deadline=time.monotonic()+5
                    while gui.worker is not None and time.monotonic()<deadline:
                        self.app.processEvents();QTest.qWait(10)
                    self.assertIsNone(gui.worker)
                    self.assertIsNone(gui.attachment_panel.payload)
                    self.assertEqual(model.call_count,1)
                    self.assertIn("红色",ws.messages(gui.scope)[-1]["content"])
                gui.input.insertFromMimeData(mime)
                self.assertIsNotNone(gui.attachment_panel.payload)
                gui.new_conv();self.assertIsNone(gui.attachment_panel.payload)
            finally:
                if gui.worker:
                    gui.stop()
                    deadline=time.monotonic()+5
                    while gui.worker is not None and time.monotonic()<deadline:
                        self.app.processEvents();QTest.qWait(10)
                gui.force_quit=True;gui.close();self.app.processEvents()
    def test_local_file_and_url_refusal(self):
        from PyQt6.QtCore import QMimeData,QUrl
        from src.gui.v2_vision import load_image,load_mime_image
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"fixture.dat";p.write_bytes(fixture().data)
            img=load_image(p);self.assertEqual((img.width,img.height),(360,180))
            mime=QMimeData();mime.setUrls([QUrl("https://example.invalid/a.png")])
            with self.assertRaises(ValueError):load_mime_image(mime)

if __name__=="__main__":unittest.main()
