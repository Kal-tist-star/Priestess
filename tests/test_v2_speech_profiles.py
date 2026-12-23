"""Synthetic preset/identity/transport and persistence checks; no live AI."""
import json,tempfile,unittest
from pathlib import Path
from dataclasses import replace,asdict
from unittest.mock import patch
from src.core.v2.workspace import Workspace
from src.core.v2.domain import CharacterCard,Scope,Message,TurnContext,Evidence
from src.core.v2.context import assemble,MAX_SYSTEM_CHARS
from src.core.v2.appraisal import assess
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig
from src.core.v2.speech_profiles import INTERNET_TSUNDERE,GENERAL

class SpeechTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.w=Workspace(Path(d.name)/"demo.sqlite3");self.c=self.w.characters()[0]
        self.s=self.w.new_conversation(self.c.character_id);self.service=CompanionService(self.w)
    def prompt(self, text, card=None, relation="熟悉", memories=()):
        card=card or self.c
        m=Message("user",text,"latest")
        t=TurnContext(Scope(card.character_id,"owner","test"),"turn",card,m,memories=memories,relationship=relation)
        return assemble(t,assess(m))
    def say(self, text, scope=None):
        scope=scope or self.s
        tid,m=self.w.begin(scope,text)
        return self.service.respond(scope,tid,m)
    def test_default_identity_and_profile_persist(self):
        self.assertEqual(self.c.name,"霜璃")
        self.assertEqual(self.c.speech_profile,INTERNET_TSUNDERE)
        self.assertEqual(Workspace(self.w.path).card(self.c.character_id),self.c)
        self.assertEqual(self.w.list_memories(self.s),[])
        self.assertFalse(self.w.option("proactive",False))
    def test_old_card_without_field_keeps_name_and_no_preset(self):
        d=asdict(self.c);d.pop("speech_profile");d["name"]="用户自定义角色"
        with self.w.connect() as db:
            db.execute("UPDATE characters SET card_json=? WHERE id=?",(json.dumps(d,ensure_ascii=False),self.c.character_id))
        again=Workspace(self.w.path).card(self.c.character_id)
        self.assertEqual(again.name,"用户自定义角色")
        self.assertEqual(again.speech_profile,GENERAL)
    def test_profile_isolated_from_same_named_custom_character(self):
        custom=self.w.create_character("霜璃",tone="温和")
        a=self.prompt("你是不是担心我",self.c)
        b=self.prompt("你是不是担心我",custom)
        self.assertIn("角色专属表达",a.system)
        self.assertIn("饭吃了没",a.system)
        self.assertNotIn("角色专属表达",b.system)
        self.assertNotIn("饭吃了没",b.system)
    def test_dynamic_sample_not_replayed_or_in_history(self):
        for t,expected,forbidden in [
            ("你是不是关心我","饭吃了没","节约算力"),
            ("笨蛋，你又偷懒","节约算力","饭吃了没"),
            ("我今天很难过","想说我就听着","饭吃了没"),
            ("感觉自己今天好废","想说我就听着","节约算力")]:
            with self.subTest(text=t):
                p=self.prompt(t)
                self.assertEqual(p.system.count("原创表达示意"),1)
                self.assertIn(expected,p.system);self.assertNotIn(forbidden,p.system)
                self.assertEqual(p.messages,({"role":"user","content":t},))
                self.assertLessEqual(len(p.system),MAX_SYSTEM_CHARS)
        p=self.prompt("今天天气不错")
        self.assertIn("原创表达示意",p.system)
        self.assertIn("太阳负责露脸",p.system)
        self.assertNotIn("饭吃了没",p.system)
    def test_boundaries_and_safety_precede_style(self):
        for text in ("我不想活了","别再问了","你记错了","帮我写 Python"):
            with self.subTest(text=text):
                p=self.prompt(text);self.assertNotIn("原创表达示意",p.system)
                self.assertNotIn("饭吃了没",p.system)
        p=self.prompt("你是不是关心我",replace(self.c,teasing=10))
        self.assertNotIn("饭吃了没",p.system)
        p=self.prompt("今天难过",self.c)
        self.assertIn("禁止挖苦",p.system)
    def test_no_example_memory_and_latest_unchanged(self):
        e=Evidence("e",self.c.character_id,"owner","我喜欢咖啡",("actual",),"confirmed")
        p=self.prompt("你还记得我喜欢什么吗",memories=(e,))
        self.assertEqual(p.evidence_ids,("e",))
        self.assertIn("我喜欢咖啡",p.system)
        self.assertNotIn("饭吃了没",p.system)
    def test_actual_service_uses_one_model_request_with_style(self):
        captured=[]
        def model_complete(_self,messages,system,**kwargs):
            captured.append((messages,system));return "行啊\n这回确实有点东西"
        with patch("src.core.v2.runtime.OpenAICompatible.complete",model_complete):
            tid,m=self.w.begin(self.s,"终于完成论文了！")
            result=self.service.respond(self.s,tid,m,config=ModelConfig("https://example.invalid/v1","fake","",True),demo=False)
        self.assertEqual(len(captured),1)
        self.assertIn("角色专属表达",captured[0][1])
        self.assertIn("这回确实有点东西",captured[0][1])
        self.assertEqual(captured[0][0][-1]["content"],"终于完成论文了！")
        self.assertEqual(result.text,"行啊\n这回确实有点东西")
        self.assertEqual(len(self.w.messages(self.s)),2)
        self.assertEqual(self.w.list_memories(self.s),[])
    def test_offline_banter_contrast_and_boundary(self):
        for _ in range(5):self.say("你好")
        r=self.say("你是不是关心我");self.assertIn("饭吃了没",r.text)
        r=self.say("今天有点累");self.assertIn("不是生产线",r.text)
        self.assertNotIn("贴金",r.text)
        r=self.say("我感觉自己今天好废")
        self.assertEqual(r.appraisal.mode,"gentle_check")
        self.assertNotIn("贴金",r.text)
        self.assertEqual(self.say("别再问了").text,"好，不追问了。")
        self.assertEqual(self.w.list_memories(self.s),[])
    def test_invalid_preset_rejected(self):
        with self.assertRaises(ValueError):
            CharacterCard("id","foo",speech_profile="untrusted")
