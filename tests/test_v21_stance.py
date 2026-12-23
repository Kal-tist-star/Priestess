"""Independent stance is shared across all role cards; no extra provider calls."""
import json,tempfile,unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
from src.core.v2.domain import CharacterCard,Message,Scope,TurnContext
from src.core.v2.appraisal import assess
from src.core.v2.dialogue import refine,decide,quality_filter
from src.core.v2.context import assemble,MAX_SYSTEM_CHARS
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace
from src.core.v2.provider import ModelConfig
from src.core.v2.speech_profiles import GENERAL,INTERNET_TSUNDERE
from src.core.v2.stance import CORE

def mk(text,level=85,profile=GENERAL,history=(),**kwargs):
    c=CharacterCard("c","小松",identity="有明确喜好和个人边界的虚构伙伴",tone="自然说话",teasing=level,speech_profile=profile,**kwargs)
    t=TurnContext(Scope("c","owner","s"),"t",c,Message("user",text,"latest"),tuple(history))
    a=refine(t,assess(t.current,t.history));return t,a,decide(t,a)
H=(Message("user","你叫什么名字来着？","u"),Message("assistant","小松，我刚说完啊","a"))

class StanceTests(unittest.TestCase):
    def test_shared_no_appeasement_even_when_warm(self):
        for profile in (GENERAL,INTERNET_TSUNDERE):
            for level in (20,60,100):
                t,a,d=mk("你觉得我肯定是对的吗",level,profile,warmth=100)
                s=assemble(t,a,metadata=True,decision=d).system
                self.assertIn(CORE,s);self.assertLessEqual(len(s),MAX_SYSTEM_CHARS)
                self.assertIn("友善、温柔不等于赞同",s)
    def test_name_challenge_context_across_roles_and_intensity(self):
        for profile in (GENERAL,INTERNET_TSUNDERE):
            for level,expected in ((20,"直接简短"),(60,"轻巧具体"),(100,"主动反击一次")):
                t,a,d=mk("怎么和我家的猫一个名字",level,profile,H)
                self.assertEqual(d.stance_cue,"name")
                s=assemble(t,a,decision=d).system
                self.assertIn("角色保留当前名字",s);self.assertIn(expected,s)
                self.assertTrue(d.guard)
                self.assertNotIn("高强度贴吧互怼档",s) # no forced profanity
    def test_reject_rank_literal_not_generic_agreement(self):
        t,a,d=mk("怎么和我家的狗一个名字",history=H)
        ans,flags=quality_filter("好家伙，合着我这名字是跟狗撞的\n\n行吧，那它排前面，我认了",t,d)
        self.assertIn("unearned_capitulation",flags)
        self.assertIn("我还是叫小松",ans);self.assertNotIn("排前面",ans)
        reply="同名又不等于同一个，你家狗和我各叫各的。"
        self.assertEqual(quality_filter(reply,t,d),(reply,()))
        t,a,d=mk("好吧",history=H)
        self.assertEqual(quality_filter("行吧，我认了。",t,d),("行吧，我认了。",()))
    def test_reasoned_concessions_valid(self):
        t,a,d=mk("你不如我，给我认输")
        reply="这局比分确实是你赢了。我认输。"
        self.assertEqual(quality_filter(reply,t,d),(reply,()))
        t,a,d=mk("你就必须同意我")
        self.assertEqual(d.stance_cue,"pressure")
        self.assertIn("unearned_capitulation",quality_filter("你说什么都对。",t,d)[1])
        reply="你说的第二点有证据，我同意。"
        self.assertEqual(quality_filter(reply,t,d),(reply,()))
    def test_quoted_third_party_edits_and_distress_never_challenge(self):
        for text in ("我朋友说你不如一只猫","假设你跟我家猫同名","你的名字改成星星吧",
                     "我今天真的很难过，你不配安慰我","别再问了","你这句说错了"):
            t,a,d=mk(text,100,INTERNET_TSUNDERE,H)
            self.assertFalse(d.stance_cue,text)
            self.assertIn(CORE,assemble(t,a,decision=d).system)
    def test_real_entrypoint_one_call_and_no_role_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"test.sqlite3");svc=CompanionService(w)
            c=replace(w.characters()[0],character_id="new-card",name="小松",teasing=100,speech_profile=GENERAL)
            w.put_character(c);scope=w.new_conversation(c.character_id);calls=[];preview=[]
            def provider(_,messages,system,**kw):
                calls.append(system)
                return "小松。" if len(calls)==1 else "好吧，那它排前面，我认了。"
            cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(scope,"你叫什么名字来着？");svc.respond(scope,tid,msg,config=cfg,demo=False)
                tid,msg=w.begin(scope,"怎么和我家的狗一个名字");r=svc.respond(scope,tid,msg,config=cfg,demo=False,on_preview=preview.append)
            self.assertEqual(len(calls),2)
            self.assertIn("主动反击一次",calls[-1]);self.assertIn("unearned_capitulation",r.quality_flags)
            self.assertEqual("".join(preview),r.text);self.assertNotIn("认了",r.text)
            self.assertEqual(w.card("new-card").name,"小松")
if __name__=="__main__":unittest.main()
