"""High teasing is consensual mutual roast, distinct from serious support."""
import tempfile,unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from src.core.v2.domain import CharacterCard,Scope,TurnContext,Message,Evidence
from src.core.v2.appraisal import assess
from src.core.v2.dialogue import refine,decide,quality_filter
from src.core.v2.speech_profiles import INTERNET_TSUNDERE,GENERAL,spicy_allowed
from src.core.v2.context import assemble
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig

def sample(text,teasing=85,profile=INTERNET_TSUNDERE,preferences=(),history=()):
    c=CharacterCard("c","霜璃",teasing=teasing,warmth=85,speech_profile=profile)
    t=TurnContext(Scope("c","owner","s"),"t",c,Message("user",text,"current"),tuple(history),dialogue_preferences=tuple(preferences))
    a=refine(t,assess(t.current,t.history));return t,a

class Spicy(unittest.TestCase):
    def test_high_intensity_uses_actual_bold_language_in_prompt(self):
        t,a=sample("你这个AI又摸鱼了吧")
        self.assertTrue(spicy_allowed(t,a));self.assertTrue(decide(t,a).spicy)
        system=assemble(t,a,metadata=True).system
        self.assertIn("高强度贴吧互怼档",system)
        self.assertIn("我他妈这叫节约算力",system)
    def test_low_slider_or_general_profile_avoids_high_intensity(self):
        for teasing,profile in ((30,INTERNET_TSUNDERE),(60,INTERNET_TSUNDERE),(90,GENERAL)):
            t,a=sample("你又摸鱼了吧",teasing,profile);self.assertFalse(spicy_allowed(t,a))
            self.assertNotIn("高强度贴吧互怼档",assemble(t,a).system)
    def test_distress_and_self_evaluation_override_mutual_banter(self):
        for text in ("不闹了，我今天答辩没过，挺难过的","我是不是个废物","我真的很笨","我不想活了","别再问了"):
            t,a=sample(text);self.assertFalse(spicy_allowed(t,a),text)
            self.assertNotIn("高强度贴吧互怼档",assemble(t,a).system)
        t,a=sample("我是不是个废物");self.assertEqual(a.mode,"gentle_check")
    def test_care_rejects_direct_humiliation_but_keeps_support(self):
        t,a=sample("今天答辩没过，挺难过的");d=decide(t,a)
        body,flags=quality_filter("你就是个废物。先歇会儿，别给自己判刑。",t,d)
        self.assertEqual(body,"先歇会儿，别给自己判刑。")
        self.assertIn("hostile_attack_outside_banter",flags)
        self.assertEqual(quality_filter("你不是废物。",t,d)[1],())
    def test_laughter_alone_after_distress_does_not_trigger_spicy(self):
        t,a=sample("哈哈",history=(Message("user","我今天答辩没过，挺难过的","old"),))
        self.assertFalse(spicy_allowed(t,a))
        t,a=sample("哈哈",history=(Message("user","你又摸鱼了吧","old"),))
        self.assertTrue(spicy_allowed(t,a))
    def test_scope_and_user_language_preference_respected(self):
        e=Evidence("m","c","owner","以后不要说脏话",("u",),"confirmed",kind="preference")
        t,a=sample("你又摸鱼了吧",preferences=(e,))
        self.assertFalse(spicy_allowed(t,a));self.assertTrue(decide(t,a).no_profanity)
        self.assertIn("用户明确拒绝过",assemble(t,a).system)
        self.assertIn("explicit_profanity_boundary",quality_filter("我他妈这叫待机。行吧。",t,decide(t,a))[1])
        t,a=sample("你又摸鱼了吧",preferences=(replace(e,contact_id="another"),))
        self.assertTrue(spicy_allowed(t,a))
    def test_explicit_roast_after_laughter_overrides_celebration(self):
        t,a=sample("哈哈，继续互怼，嘴臭点")
        self.assertEqual(a.mode,"banter")
        self.assertTrue(spicy_allowed(t,a))
        system=assemble(t,a,metadata=True).system
        self.assertIn("默认在激活的强互怼回合用一处自然粗口",system)
        self.assertIn("草，上一句",system)
        t,a=sample("哈哈，继续互怼，但我今天答辩没过，挺难过的")
        self.assertFalse(spicy_allowed(t,a))
    def test_actual_service_one_request_and_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"s.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);captured=[]
            def provider(_self,messages,system,**kwargs):
                captured.append(system);return "我他妈叫合理分配算力，工单没一张帽子倒扣得挺勤快。"
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(s,"你这AI又摸鱼了吧")
                result=svc.respond(s,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False)
            self.assertEqual(len(captured),1);self.assertIn("高强度贴吧互怼档",captured[0]);self.assertIn("他妈",result.text)
    def test_optout_persists_across_conversations(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"scope.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);tid,msg=w.begin(s,"以后不要说脏话");svc.respond(s,tid,msg,demo=True)
            s2=w.new_conversation(c.character_id);self.assertEqual([e.text for e in w.dialogue_preferences(s2)],["以后不要说脏话"])
            def provider(*args,**kwargs):return "我他妈没摸鱼。好，来聊正事。"
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(s2,"你又摸鱼了吧");r=svc.respond(s2,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False)
            self.assertNotIn("他妈",r.text);self.assertIn("explicit_profanity_boundary",r.quality_flags)

if __name__=="__main__":unittest.main()
