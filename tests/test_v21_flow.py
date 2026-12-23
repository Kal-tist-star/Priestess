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

    def test_rc7_replay_emotional_disclosure_preserves_specific_empathy(self):
        t,a,d=route("我改了好几遍，最后还是没过，挺难受的",warmth=95)
        bad="改了好几遍还卡着，确实憋屈。不是那种“再调调就好了”的烦，是反复投入却看不见进展的累。\n\n停一下，把“没过”具体卡在哪说清楚，是布局看着乱，还是自己总觉得差点意思——这俩解法完全不一样。"
        result,flags=quality_filter(bad,t,d)
        self.assertIn("unsolicited_advice",flags);self.assertIn("确实憋屈",result)
        self.assertNotIn("说清楚",result);self.assertNotIn("解法",result)
        self.assertEqual(d.question_limit,0)
        for value in ("我们先把原因列出来。","把问题具体卡在哪里说清楚。","先看看哪里有问题。"):
            self.assertIn("unsolicited_advice",quality_filter(value,t,d)[1],value)
        good="嗯，我听着。难过不用急着说清楚，也不用马上好起来，想坐一会儿就坐一会儿。"
        self.assertEqual(quality_filter(good,t,d),(good,()))
        t,a,d=route("我改了好几遍，没过，很难受。帮我分析怎么办")
        good="停一下，把具体卡在哪说清楚。"
        self.assertEqual(quality_filter(good,t,d),(good,()))
    def test_rc7_replay_banter_will_not_turn_into_debate(self):
        h=(msg("user","你叫什么名字来着",1,5),msg("assistant","霜璃。",2,4),
           msg("user","怎么听着像我家狗的名字",3,3),msg("assistant","又不是抢狗盆。",4,2),
           msg("user","啧，你还不服气呢",5,1),msg("assistant","摊上这起名水平。",6,1))
        t,a,d=route("你说的一点道理都没有，重来",h)
        self.assertTrue(d.flow.short_banter)
        bad="行，重来就重来。霜璃这俩字，一个是冷，一个是硬，跟你家狗那种摇尾巴的活物根本不是一个物种，拿去当狗名属于跨界乱用；旺财才叫专业对口，喊一声都带肉香味。"
        self.assertIn("overlong_banter",quality_filter(bad,t,d)[1])
        # Do not shorten a substantive debate or a legitimate request.
        for value in ("我觉得只要界面好看就够了，你必须同意我","请解释这段代码为什么不对"):
            self.assertFalse(route(value,h)[2].flow.short_banter)
        self.assertFalse(route("我好难过，重来",h)[2].flow.short_banter)
    def test_rc7_bounded_repair_preview_and_commit(self):
        long="我服的是你家狗，起名还得考虑音节、含义和性格，名字有多种不同的意思，而且不能靠一点巧合就把两个物种划等号，仔细解释起来还可以从很多不同的角度分析，最后想想你是不是也得 reconsider 一下。"
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"c.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            preview=[]
            with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=[long,"它叫旺财，你可别来跟它抢狗盆。"]) as call:
                tid,m=w.begin(scope,"就这水平？来反驳我，别客气")
                r=svc.respond(scope,tid,m,config=cfg,demo=False,on_preview=preview.append)
            self.assertEqual(call.call_count,2);self.assertIn("banter_repair_succeeded",r.quality_flags)
            self.assertEqual("".join(preview),r.text);self.assertNotIn("reconsider",r.text)
            self.assertEqual(len(w.messages(scope)),2)
            tid,m=w.begin(scope,"就这水平？再来")
            with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value=long) as call:
                r=svc.respond(scope,tid,m,config=cfg,demo=False)
            self.assertLessEqual(call.call_count,2)
    def test_rc7_proactive_sensory_grounding_replay(self):
        from src.core.v2.flow import invented_physical_experience
        bad="今天窗外的光很柔和，像给所有东西都盖了一层薄薄的暖色。"
        for value in (bad,"我这边外面在下雨。","我刚听见外面有鸟叫。","如果天空会写信，那很好玩。今天窗外的光很柔和。"):
            self.assertTrue(invented_physical_experience(value),value)
        for value in ("假如窗外的光变成糖果，那会是什么样。","我看到你说的那件事了。","我喜欢雨天这个设定。","下雨天的电影适合慢慢看。"):
            self.assertFalse(invented_physical_experience(value),value)
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"p.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            w.set_option("proactive",True);w.set_option("quiet_start",0);w.set_option("quiet_end",0)
            now=datetime.now(timezone.utc);svc.scheduler.schedule(scope,"greeting","今天的日常问候","fixture",now-timedelta(seconds=1),now+timedelta(hours=1))
            with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value=bad) as call:
                text=svc.proactive_tick(scope,at=now,config=cfg)
                self.assertIn("本地时段",str(call.call_args))
            self.assertEqual(call.call_count,1);self.assertNotIn("窗外",text)
    def test_rc7_no_invented_habit_on_first_contact(self):
        t,a,d=route("刚吃完夜宵，想过来坐一会儿")
        text,flags=quality_filter("行啊，坐下唠。夜宵吃的啥，别告诉我又是一碗泡面糊弄事。",t,d)
        self.assertIn("unsupported_repeat_assumption",flags)
        self.assertNotIn("又是",text);self.assertIn("泡面",text)
        self.assertEqual(quality_filter("又见面啦。",t,d)[0],"又见面啦。")

    def test_rc7_filtered_topic_preamble_is_not_a_premise(self):
        t,a,d=route("我现在好多了，聊点别的",H)
        # Actual displayed failure plus a synthetic reconstruction of the
        # removed interrogative premise; raw upstream draft was not logged.
        actual="那换个轻松点的。当然调度上大概会乱成一团，但想想还挺有意思的。"
        reconstructed="那换个轻松点的。假设公交车可以随时更换路线，你觉得会怎么样？当然调度上大概会乱成一团，但想想还挺有意思的。"
        for value in (actual,reconstructed,"好，换个话题。"):
            reply,flags=quality_filter(value,t,d)
            self.assertIn("local_safe_fallback",flags,value)
            self.assertIn("orphan_topic_fragment",flags,value)
            self.assertNotIn("当然调度",reply)
        good="行，那就翻篇。假如公交车可以根据乘客投票改变路线，乘车就像一场小型协商游戏。"
        self.assertEqual(quality_filter(good,t,d),(good,()))
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"p.sqlite3");scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            preview=[]
            with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=[reconstructed,good]) as call:
                tid,m=w.begin(scope,"我现在好多了，聊点别的");r=svc.respond(scope,tid,m,config=cfg,demo=False,on_preview=preview.append)
            self.assertEqual(call.call_count,2);self.assertIn("topic_repair_succeeded",r.quality_flags)
            self.assertEqual("".join(preview),r.text);self.assertIn("公交车",r.text);self.assertNotIn("当然调度",r.text)
if __name__=="__main__":unittest.main()
