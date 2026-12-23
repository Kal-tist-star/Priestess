"""Regression of real RC5 dialogue failures; ordinary flow is one request."""
import json,tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from src.core.v2.domain import *
from src.core.v2.appraisal import assess
from src.core.v2.dialogue import refine,decide,quality_filter
from src.core.v2.context import assemble
from src.core.v2.cognition import topic_cut
from src.core.v2.flow import explicit_open_topic
from src.core.v2.memory_v21 import collect
from src.core.v2.provider import ModelConfig,ProviderError
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace
AT=datetime.now(timezone.utc)
def msg(role,text,i,mins=0):return Message(role,text,str(i),created_at=(AT-timedelta(minutes=mins)).isoformat())
def route(text,history=(),**kw):
    c=CharacterCard("c","小晴",teasing=90,initiative=50,**kw)
    t=TurnContext(Scope("c","o","s"),"t",c,msg("user",text,99),tuple(history),timestamp=AT.isoformat())
    a=refine(t,assess(t.current,t.history));return t,a,decide(t,a)
H=(msg("user","我家的猫叫豆包",1,4),msg("assistant","猫也叫豆包，真巧",2,3))
class FlowTests(unittest.TestCase):
    def test_explicit_delegation_and_recovered_topic_switch(self):
        for s in ("说点有意思的吧，我也不知道聊啥","其实我现在好很多了，换个话题","你来找点有意思的","换个话题","说点别的"):
            self.assertTrue(explicit_open_topic(s),s);self.assertEqual(topic_cut(s),"")
            t,a,d=route(s,H);self.assertEqual(d.category,"initiative")
            self.assertEqual(d.question_limit,0);self.assertTrue(d.flow.open_topic)
            ctx=assemble(t,a,decision=d)
            self.assertEqual(ctx.messages,({"role":"user","content":s},))
            self.assertNotIn("豆包",ctx.system)
        self.assertFalse(explicit_open_topic("我朋友说换个话题"))
        self.assertFalse(explicit_open_topic("换个话题，今天下雨了"))
        self.assertEqual(topic_cut("换个话题，今天下雨了"),"今天下雨了")
    def test_hollow_replies_and_host_intros(self):
        t,a,d=route("说点有意思的吧，我也不知道聊啥",H)
        body,flags=quality_filter("那就换。你说聊哪块，我跟着。",t,d)
        self.assertIn("empty_topic_handoff",flags);self.assertIn("local_safe_fallback",flags);self.assertNotIn("你说聊",body)
        reply,flags=quality_filter("那我出个题：假如电梯有自己的心情，它可能最讨厌被人连按十次按钮。",t,d)
        self.assertNotIn("出个题",reply)
    def test_recent_turn_not_a_long_absence(self):
        t,a,d=route("你好",H)
        self.assertEqual(d.flow.gap,"recent")
        body,flags=quality_filter("终于想起这儿还有个活人了。今天有啥趣事。",t,d)
        self.assertIn("ungrounded_absence_or_guilt",flags);self.assertNotIn("活人",body)
        self.assertNotIn("好久没聊",quality_filter("好久没聊了。",t,d)[0])
        self.assertEqual(quality_filter("假设小说里角色说“好久没聊了”",t,d)[1],())
    def test_repeated_openers_and_banter_effort(self):
        h=(msg("user","你好",1,4),msg("assistant","好家伙，你又来了",2,3),msg("user","你还挺会说",3,2),msg("assistant","好家伙，话可真多",4,1))
        t,a,d=route("就这水平？来反驳我，别客气",h)
        self.assertIn("好家伙",d.flow.avoid_openers);self.assertTrue(d.flow.short_banter)
        prompt=assemble(t,a,decision=d).system
        self.assertIn("一记具体反击",prompt);self.assertIn("近几轮重复开场",prompt)
    def test_listener_not_advice_and_no_invented_public_scene(self):
        t,a,d=route("我今天答辩失败，被老师批评了，有点难过")
        body,flags=quality_filter("被当众批评，确实难受。先别急着推翻方案。",t,d)
        self.assertIn("unsupported_public_setting",flags);self.assertIn("unsolicited_advice",flags)
        self.assertNotIn("当众",body);self.assertNotIn("推翻",body)
        t,a,d=route("帮我分析怎么办")
        self.assertEqual(quality_filter("先把问题分开。",t,d),("先把问题分开。",()))
    def test_question_refusal_carries_locally_but_factual_help_remains(self):
        h=(msg("user","先别总问我问题",1,3),msg("assistant","好",2,2))
        t,a,d=route("今天喝了茶",h)
        self.assertEqual(d.question_limit,0)
        t,a,d=route("怎么解决接口错误",h)
        self.assertEqual(d.question_limit,-1)
    def test_weekly_preference_is_literal_not_a_schedule(self):
        items=collect("我平时周六喜欢去逛书店",AT.isoformat())
        self.assertEqual([(x.kind,x.status,x.text) for x in items],[("preference","confirmed","我平时周六喜欢去逛书店")])
        self.assertFalse(collect("我朋友平时周六喜欢去逛书店",AT.isoformat()))
    def test_bounded_repair_real_entrypoint_and_topic_stop(self):
        with tempfile.TemporaryDirectory() as d:
            w=Workspace(Path(d)/"c.sqlite3");s=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            replies=iter(["那你说聊哪块，我跟着。","有些地图软件该设计一个避开所有红绿灯的散步路线。"])
            calls=[];preview=[]
            def provider(_,messages,system,**kw):
                calls.append((messages,system));return next(replies)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,m=w.begin(s,"说点有意思的吧，我也不知道聊啥")
                r=svc.respond(s,tid,m,config=cfg,demo=False,on_preview=preview.append)
                self.assertEqual(len(calls),2);self.assertIn("topic_repair_succeeded",r.quality_flags)
                self.assertEqual("".join(preview),r.text);self.assertIn("散步路线",r.text)
                tid,m=w.begin(s,"不聊这个了");r=svc.respond(s,tid,m,config=cfg,demo=False)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(w.messages(s)),4)
    def test_repair_has_hard_cap_and_no_partial_reply(self):
        with tempfile.TemporaryDirectory() as d:
            w=Workspace(Path(d)/"c.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            calls=[]
            def provider(_,messages,system,**kw):
                calls.append(system);return "你说聊哪块，我跟着。"
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,m=w.begin(scope,"换个话题")
                r=svc.respond(scope,tid,m,config=cfg,demo=False)
            self.assertEqual(len(calls),2);self.assertIn("topic_repair_exhausted",r.quality_flags)
            self.assertNotIn("你说聊",r.text);self.assertEqual(len(w.messages(scope)),2)
    def test_scope_memory_receipt_and_informal_preference(self):
        with tempfile.TemporaryDirectory() as d:
            w=Workspace(Path(d)/"c.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value="逛书店是挺舒服的。"):
                tid,m=w.begin(scope,"我平时周六喜欢去逛书店");r=svc.respond(scope,tid,m,config=cfg,demo=False)
            self.assertEqual(len(r.memory_receipts),1);self.assertEqual(r.memory_receipts[0][1],"confirmed")
            self.assertEqual(w.list_memories(scope)[0].text,"我平时周六喜欢去逛书店")
    def test_safety_and_role_refusal_take_priority(self):
        for text in ("我不想活了，换个话题","别再问了","先不聊了","我朋友说换个话题"):
            t,a,d=route(text,H)
            self.assertFalse(d.flow.open_topic,text)
        t,a,d=route("好吧",H)
        self.assertFalse(d.flow.open_topic)
    def test_question_removal_cannot_leave_orphan_new_topic(self):
        t,a,d=route("我现在好多了，聊点别的",H)
        bad="假如街上的木牌会说话，你觉得会发生什么？于是整条街的木牌连起来像一本摊开的日记。"
        body,flags=quality_filter(bad,t,d)
        self.assertIn("orphan_topic_fragment",flags)
        self.assertIn("local_safe_fallback",flags)
        self.assertNotIn("于是整条街",body)
        t,a,d=route("别让我来挑，你先讲个好玩的东西",H)
        self.assertTrue(d.flow.open_topic);self.assertEqual(assemble(t,a,decision=d).messages,({"role":"user","content":t.current.text},))
    def test_continue_without_questions_is_not_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"dialogue.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=["有个假想小镇把日记画在路牌上。","路牌也会留下邻居们不同的生活小习惯。"]) as provider:
                for u in ("说点有意思的吧，我也不知道聊啥","你刚才的想法听上去挺有趣的，不用问我，接着讲"):
                    tid,m=w.begin(scope,u);r=svc.respond(scope,tid,m,config=cfg,demo=False)
            self.assertEqual(provider.call_count,2);self.assertIn("邻居",r.text)
            self.assertNotEqual(r.dialogue_mode,"explicit_boundary")
        t,a,d=route("不用问我，接着讲",H)
        self.assertEqual(d.question_limit,0)
        t,a,d=route("不用问我了，我想静静",H)
        self.assertEqual(a.mode,"space")
    def test_proactive_virtual_character_cannot_claim_physical_walk(self):
        from src.core.v2.flow import invented_physical_experience
        bad="今天路过一片开得正好的花，忽然觉得，能停下来看一会儿就挺满足的。"
        self.assertTrue(invented_physical_experience(bad))
        self.assertFalse(invented_physical_experience("假如路过一片花田，那应该很舒服。"))
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"p.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            w.set_option("proactive",True);w.set_option("quiet_start",0);w.set_option("quiet_end",0)
            now=datetime.now(timezone.utc);svc.scheduler.schedule(scope,"greeting","今天的日常问候","synthetic",now-timedelta(seconds=1),now+timedelta(hours=1))
            with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value=bad) as provider:
                text=svc.proactive_tick(scope,at=now,config=cfg)
            self.assertEqual(provider.call_count,1);self.assertNotIn("路过",text)
if __name__=="__main__":unittest.main()
