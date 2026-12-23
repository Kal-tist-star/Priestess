import json,tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from dataclasses import replace
from unittest.mock import patch
from src.core.v2.domain import CharacterCard,Message,Scope,TurnContext
from src.core.v2.dialogue import decide,refine,quality_filter
from src.core.v2.appraisal import assess
from src.core.v2.context import assemble,MAX_SYSTEM_CHARS
from src.core.v2.persona_policy import persona_policy,style_axes
from src.core.v2.role_canon import parse_command
from src.core.v2.memory_v21 import collect
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace
from src.core.v2.provider import ModelConfig
from src.core.v2.orchestrator import TurnResult
from src.core.v2.speech_profiles import GENERAL,INTERNET_TSUNDERE

AT=datetime(2026,12,24,9,0,tzinfo=timezone(timedelta(hours=8)))
def msg(role,text,i):return Message(role,text,str(i),created_at=AT.isoformat())
def turn(text,history=(),canon=(),profile=GENERAL,**values):
    card=CharacterCard("c","小丘",speech_profile=profile,**values)
    t=TurnContext(Scope("c","owner","s"),"turn",card,msg("user",text,"now"),tuple(history),timestamp=AT.isoformat(),role_canon=tuple(canon))
    a=refine(t, assess(t.current,t.history));d=decide(t,a)
    return t,a,d

class PersonalityTests(unittest.TestCase):
    def test_sliders_independent_and_cross_preset(self):
        for profile in (GENERAL,INTERNET_TSUNDERE):
            for axis,term in (("warmth","温柔"),("teasing","调侃"),("initiative","主动")):
                for value,label in ((20,"低"),(60,"中"),(100,"高")):
                    p={"warmth":60,"teasing":60,"initiative":60};p[axis]=value
                    t,a,d=turn("今天天气不错",profile=profile,**p)
                    prompt=assemble(t,a,decision=d).system
                    self.assertIn(term+label,prompt)
                    self.assertLessEqual(len(prompt),MAX_SYSTEM_CHARS)
                    for other,other_term in (("warmth","温柔"),("teasing","调侃"),("initiative","主动")):
                        if other!=axis:self.assertIn(other_term+"中",prompt)
    def test_high_warmth_comfort_is_not_an_interview(self):
        fixture="今天课程方案改了三遍，老师最后还是退回来了，有点难受。"
        for level in (20,60,100):
            t,a,d=turn(fixture,warmth=level,initiative=60)
            self.assertEqual(a.mode,"comfort")
            self.assertEqual(d.question_limit,0 if level==100 else 1)
            if level==100:
                body,flags=quality_filter("改三次还被退，确实难受。是老师没有说清楚吗？",t,d)
                self.assertEqual(body,"改三次还被退，确实难受。")
                self.assertIn("consecutive_or_excess_question",flags)
        t,a,d=turn("老师退回了方案，有点难受，帮我想想怎么办",warmth=100,initiative=60)
        self.assertEqual(d.question_limit,-1)

    def test_initiative_changes_behavior_not_only_text(self):
        for profile in (GENERAL,INTERNET_TSUNDERE):
            for level,category,questions in ((20,"chat",0),(60,"chat",1),(100,"initiative",0)):
                t,a,d=turn("有点无聊",profile=profile,initiative=level)
                self.assertEqual((d.category,d.question_limit),(category,questions))
            t,a,d=turn("你来挑个话题",profile=profile,initiative=20)
            self.assertEqual(d.category,"initiative")
            t,a,d=turn("我也不知道",[msg("assistant","接口返回的状态码是什么",1)],profile=profile,initiative=100)
            self.assertNotEqual(d.category,"initiative")
            t,a,d=turn("别再问了",profile=profile,initiative=100)
            self.assertEqual(d.question_limit,0)
    def test_high_tease_and_warmth_do_not_override_distress(self):
        for profile in (GENERAL,INTERNET_TSUNDERE):
            t,a,d=turn("我今天答辩没过，真的很难过",profile=profile,teasing=100,warmth=20,initiative=100)
            self.assertFalse(d.spicy)
            self.assertIn("调侃停用",assemble(t,a,decision=d).system)
            clean,flags=quality_filter("你就是个废物。先休息一下吧。",t,d)
            self.assertNotIn("废物",clean);self.assertIn("hostile_attack_outside_banter",flags)
    def test_subject_consistency_not_persistence_by_default(self):
        h=[msg("user","给你自己编点东西",1),
           msg("assistant","那我编了：老家在雾河边，门口有棵树。",2)]
        t,a,d=turn("不用强调是你现编的，我假装是真的",h)
        self.assertIn("老家",d.role_fields)
        self.assertIn("绝不说成用户",assemble(t,a,decision=d).system)
        clean,flags=quality_filter("行，那以后有人问你老家在哪，就说在雾河边。",t,d)
        self.assertNotIn("你老家",clean);self.assertIn("role_subject_mismatch",flags)
        self.assertIsNone(parse_command(t.current.text,t.history))
        t,a,d=turn("我的老家在山里",canon=(("老家","雾河边"),))
        self.assertNotIn("雾河边",assemble(t,a,decision=d).system)
        t,a,d=turn("你的老家呢",canon=(("老家","雾河边"),("职业","木匠")))
        system=assemble(t,a,decision=d).system
        self.assertIn("雾河边",system);self.assertNotIn("木匠",system)
        self.assertIn("非用户记忆",system)
        clean,flags=quality_filter("我老家在海边。",t,d)
        self.assertIn("雾河边",clean);self.assertIn("role_canon_mismatch",flags)
        t,a,d=turn("我老家在山里",canon=(("老家","雾河边"),))
        self.assertNotIn("雾河边",assemble(t,a,decision=d).system)
    def test_retort_fallback_does_not_switch_to_stock_topic(self):
        t,a,d=turn("这不是废话吗",[msg("assistant","假设我今天说个故事",1)],teasing=80)
        clean,flags=quality_filter("那换你起个头。",t,d)
        self.assertNotIn("起个头",clean);self.assertIn("empty_topic_handoff",flags)
        self.assertIn("抓到把柄",clean)

class CanonTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.path=Path(temporary.name)/"p.sqlite3";self.w=Workspace(self.path);self.svc=CompanionService(self.w)
        self.card=self.w.characters()[0];self.scope=self.w.new_conversation(self.card.character_id)
        self.cfg=ModelConfig("https://example.invalid/v1","fake","",True)
    def say(self,text,scope=None,demo=False):
        scope=scope or self.scope;tid,m=self.w.begin(scope,text)
        return self.svc.respond(scope,tid,m,config=self.cfg,demo=demo)
    def test_explicit_local_canon_lifecycle_scope_and_no_user_memory(self):
        with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=AssertionError("no paid call")):
            r=self.say("记住角色设定：老家=雾河边")
            self.assertIn("我的老家",r.text);self.assertEqual(r.dialogue_mode,"role_canon")
            s2=self.w.new_conversation(self.card.character_id)
            self.assertEqual(Workspace(self.path).role_canon(s2),(("老家","雾河边"),))
            self.assertFalse(self.w.role_canon(self.w.new_conversation(self.card.character_id,"other")))
            new=self.w.create_character("小叶");self.assertFalse(self.w.role_canon(self.w.new_conversation(new.character_id)))
            self.assertEqual(self.w.list_memories(s2),[])
            self.assertIn("雾河边",self.say("查看角色设定",s2).text)
            self.say("以后就把你的老家设定为红树湾吧",s2)
            self.assertEqual(self.w.role_canon(s2),(("老家","红树湾"),))
            self.say("忘记角色设定：老家",s2)
            self.assertFalse(self.w.role_canon(s2))
            self.assertFalse(any("红树湾" in x.text for x in self.w.context_history(s2)))
    def test_explicit_mutual_acceptance_and_ambiguous_imagination(self):
        tid,m=self.w.begin(self.scope,"虚构角色设定怎么写")
        self.w.finish(self.scope,tid,TurnResult("我的虚构老家设定在雾河边。",assess(m),(),0))
        # Exact acceptance of one explicit field, not generic agreement.
        with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=AssertionError("local confirmation")):
            self.say("好，就这么记成你的角色设定吧")
        self.assertEqual(self.w.role_canon(self.scope),(("老家","雾河边"),))
        self.assertFalse(collect("记住你的老家在雾河边",AT.isoformat()))
        with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value="那我设想一棵有紫叶子的树。"):
            self.say("你给自己编点东西")
        self.assertEqual(self.w.role_canon(self.scope),(("老家","雾河边"),))
    def test_relevance_and_model_request_scope(self):
        self.say("记住角色设定：老家=雾河边")
        self.say("记住角色设定：宠物=虚构的小鸟")
        other=self.w.new_conversation(self.card.character_id)
        def provider(_self,messages,system,**kwargs):
            self.assertIn("雾河边",system);self.assertNotIn("虚构的小鸟",system)
            return "我老家在雾河边。"
        with patch("src.core.v2.runtime.OpenAICompatible.complete",provider) as patched:
            r=self.say("你的老家在哪里",other)
        self.assertEqual(r.text,"我老家在雾河边。")
        self.assertFalse(self.w.list_memories(other))
    def test_cancelled_turn_no_canon_and_role_delete(self):
        import threading
        c=self.w.create_character("小树");s=self.w.new_conversation(c.character_id)
        tid,m=self.w.begin(s,"记住角色设定：职业=木匠")
        flag=threading.Event();flag.set()
        from src.core.v2.provider import Cancelled
        with self.assertRaises(Cancelled):self.svc.respond(s,tid,m,cancel=flag,demo=True)
        self.assertFalse(self.w.role_canon(s))
        self.say("记住角色设定：职业=木匠",s)
        self.w.delete_character(c.character_id)
        with self.w.connect() as db:self.assertFalse(db.execute("SELECT 1 FROM v21_role_canon WHERE character_id=?",(c.character_id,)).fetchone())
    def test_background_greeting_delay_respects_levels(self):
        self.w.set_option("proactive",True)
        for level,mins in ((20,240),(60,90),(100,20)):
            c=self.w.create_character(str(level),initiative=level);s=self.w.new_conversation(c.character_id)
            self.say("嗨",s,demo=True)
            self.svc.daily_candidate(s,at=AT)
            with self.w.connect() as db:
                r=db.execute("SELECT due_at FROM proactive_events WHERE character_id=? AND kind='greeting'",(c.character_id,)).fetchone()
            self.assertEqual(datetime.fromisoformat(r[0]),AT+timedelta(minutes=mins))
        self.w.set_option("proactive",False)
        c=self.w.create_character("disabled",initiative=100);s=self.w.new_conversation(c.character_id)
        self.say("嗨",s,demo=True);self.svc.daily_candidate(s,at=AT)
        with self.w.connect() as db:self.assertFalse(db.execute("SELECT 1 FROM proactive_events WHERE character_id=?",(c.character_id,)).fetchone())

if __name__=="__main__":unittest.main()
