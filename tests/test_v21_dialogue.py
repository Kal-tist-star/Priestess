import asyncio,json,tempfile,unittest
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
from src.core.v2.domain import CharacterCard,Scope,Message,TurnContext,Evidence
from src.core.v2.appraisal import assess
from src.core.v2.dialogue import decide,refine,quality_filter,clock_data,explicit_address_ack
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig
from src.core.v2.context import assemble
from src.core.v2.speech_profiles import INTERNET_TSUNDERE

T=datetime(2026,12,23,2,40,tzinfo=timezone(timedelta(hours=8)))
def m(role,text,i=0,at=T):return Message(role,text,str(i),created_at=at.isoformat())
def turn(text,history=(),preferences=(),memories=()):
    c=CharacterCard("c","霜璃",teasing=85,warmth=85,speech_profile=INTERNET_TSUNDERE)
    return TurnContext(Scope("c","owner","s"),"t",c,m("user",text,99),tuple(history),tuple(memories),timestamp=T.isoformat(),dialogue_preferences=tuple(preferences))
def policy(t):
    a=refine(t,assess(t.current,t.history))
    return a,decide(t,a)

class DialogueTests(unittest.TestCase):
    def test_private_context_not_unfounded_group(self):
        t=turn("行吧",[m("assistant","聊两句你自己判断",1)])
        a,d=policy(t)
        system=assemble(t,a,decision=d).system
        self.assertIn("一对一私聊",system)
        self.assertIn("不是群聊",system)
        body,flags=quality_filter("行吧听着像刚进群没想好说啥的。没事，慢慢聊。",t,d)
        self.assertIn("ungrounded_group_scene",flags);self.assertNotIn("进群",body)
        t=turn("我刚进群",[]);a,d=policy(t)
        reply="刚进群先悄悄看两眼消息也行。"
        self.assertEqual(quality_filter(reply,t,d),(reply,()))
        t=turn("行吧",[]);a,d=policy(t)
        reply="假设刚进群的人都要讲一个笑话，那可有意思。"
        self.assertEqual(quality_filter(reply,t,d),(reply,()))

    def test_casual_stall_and_retort_not_customer_service(self):
        h=[m("assistant","来聊点啥",1)]
        t=turn("不知道",h);a,d=policy(t)
        self.assertEqual(d.category,"initiative");self.assertEqual(d.question_limit,0)
        self.assertIn("自己先分享",d.instruction)
        body,flags=quality_filter("不知道就随便聊，闲着也是闲着。",t,d)
        self.assertIn("empty_topic_handoff",flags);self.assertNotIn("随便聊",body)
        h=[m("assistant","不知道就随便扯呗，反正闲着也是闲着",1)]
        t=turn("这不扯淡吗",h);a,d=policy(t)
        self.assertIn("不是让你把原话重新措辞",d.instruction)
        self.assertEqual(d.question_limit,0)
        t=turn("你这不是废话吗",[m("assistant","假设电梯能显示拥挤度，等电梯就方便了",1)])
        a,d=policy(t);self.assertIn("不责怪",d.instruction)
        text,flags=quality_filter("那你是想聊点正事，还是随便聊两句",t,d)
        self.assertIn("empty_topic_handoff",flags);self.assertNotIn("随便聊",text)
        t=turn("我也不知道",[m("assistant","那个接口返回的状态码是什么",1)])
        self.assertNotEqual(policy(t)[1].category,"initiative")

    def test_real_baseline_explicit_listening_and_distress(self):
        t=turn("我刚被同学当众说作品烂，有点难受")
        a,d=policy(t)
        self.assertEqual(a.mode,"comfort")
        t=turn("先别给我建议，我现在只是想说说")
        a,d=policy(t)
        self.assertEqual(a.mode,"listen")
        self.assertEqual(d.question_limit,0)
    def test_casual_companionship_is_not_a_demand_for_a_task(self):
        t=turn("哟，你又摸鱼啊");a,d=policy(t)
        reply,flags=quality_filter("摸鱼？我在这儿待命。没事就别拿我当消遣。",t,d)
        self.assertIn("dismissive_companion",flags)
        self.assertEqual(reply,"摸鱼？我在这儿待命。")
        self.assertIn("不把正常闲聊当打扰",assemble(t,a,decision=d).system)
    def test_casual_new_topic_and_prior_unpunctuated_question(self):
        t=turn("好吧。对了，我今天买了盆薄荷",[m("user","我做了个软件",1),m("assistant","说说都选了啥色",2)])
        a,d=policy(t)
        self.assertIn("不强行把刚才的项目",d.instruction)
        self.assertEqual(d.question_limit,0)
        result,flags=quality_filter("薄荷啊，挺好。你买的什么品种",t,d)
        self.assertIn("consecutive_or_excess_question",flags)
        self.assertEqual(result,"薄荷啊，挺好。")
    def test_suppresses_unsolicited_sleep_without_second_call(self):
        t=turn("你这个AI又摸鱼了吧");a,d=policy(t)
        self.assertFalse(d.show_clock);self.assertNotIn("02:40",clock_data(t,d));self.assertIn("作息",d.suppress_themes)
        result,flags=quality_filter("摸鱼？我这叫低功耗待机。倒是你，半夜还不睡，明天不早起吗？",t,d)
        self.assertEqual(result,"摸鱼？我这叫低功耗待机。")
        self.assertIn("unsolicited_repeated_theme",flags)
    def test_time_and_sleep_questions_preserve_real_answer(self):
        for text,answer in [("现在几点了","02:40，已经凌晨了。"),("我今晚睡不着怎么办","先别看手机，试着放松一会儿。")]:
            t=turn(text);a,d=policy(t)
            self.assertTrue(d.show_clock)
            self.assertEqual(quality_filter(answer,t,d),(answer,()))
            self.assertIn("02:40",assemble(t,a,decision=d).system)
    def test_question_after_previous_question_suppressed(self):
        t=turn("哈哈",[m("user","你又摸鱼",1),m("assistant","不信你考我啊？",2)]);a,d=policy(t)
        self.assertEqual(d.question_limit,0)
        body,flags=quality_filter("你还笑。我可没偷懒。你今天干了什么？",t,d)
        self.assertEqual(body,"你还笑。我可没偷懒。");self.assertIn("consecutive_or_excess_question",flags)
    def test_ambiguous_dismissal_does_not_infer_distress(self):
        t=turn("算了",[m("user","给我讲个笑话",1),m("assistant","今天的笑点休假了",2)])
        a,d=policy(t);self.assertEqual(a.mood,"unknown");self.assertEqual(d.category,"dismiss")
        self.assertEqual(d.question_limit,0)
        t=turn("算了",[m("user","今天真难过",1),m("assistant","这件事不好受",2)])
        a,d=policy(t);self.assertIn(a.mode,("gentle_check","stay"))
        self.assertEqual(d.question_limit,0)
    def test_subtle_cue_is_low_confidence(self):
        t=turn("我今天折腾半天没个结果");a,d=policy(t)
        self.assertEqual(a.confidence,"low");self.assertEqual(a.mode,"gentle_check")
        third=turn("我朋友今天折腾半天没个结果")
        self.assertNotEqual(policy(third)[0].mode,"gentle_check")
    def test_explicit_feedback_and_independent_opinion(self):
        t=turn("你怎么老是问我问题");a,d=policy(t)
        self.assertEqual((a.mode,d.category,d.question_limit),("acknowledge","feedback",0))
        t=turn("你觉得我只要把UI做漂亮就够了吗");a,d=policy(t)
        self.assertEqual(d.category,"opinion");self.assertIn("不盲从",d.instruction)
    def test_unsupported_reason_not_asserted(self):
        t=turn("我今天把方案改了七遍，最后还是被退回");a,d=policy(t)
        body,flags=quality_filter("七遍，确实够折腾。对方最后连个说法都没有。先歇一歇。",t,d)
        self.assertEqual(body,"七遍，确实够折腾。先歇一歇。")
        self.assertIn("unsupported_specific_reason",flags)
        self.assertEqual(quality_filter("如果对方没给理由，可以问清楚。",t,d)[1],())
    def test_temporal_attribution_only_when_unfounded(self):
        h=[m("user","明天面试，有点紧张",1),m("assistant","别太紧张",2)]
        t=turn("面试通过了",h);a,d=policy(t)
        body,flags=quality_filter("昨天还在嘀咕，结果通过了。",t,d)
        self.assertIn("之前还在嘀咕",body);self.assertIn("unsupported_temporal_attribution",flags)
        h=[m("user","明天面试",1,T-timedelta(days=1)),m("assistant","放轻松",2,T-timedelta(days=1))]
        t=turn("面试通过了",h);a,d=policy(t)
        self.assertEqual(quality_filter("昨天还在说面试。",t,d)[1],())
    def test_does_not_treat_unverified_other_scope_as_boundary(self):
        good=Evidence("e","c","owner","以后不要叫我笨蛋",("u",),"confirmed",kind="preference")
        bad=replace(good,id="b",contact_id="other",text="以后不要叫我小孩")
        unverified=replace(good,id="x",status="unverified",text="以后不要叫我大王")
        t=turn("又摸鱼",preferences=(good,bad,unverified));a,d=policy(t)
        self.assertEqual(d.forbidden_names,("笨蛋",))
        system=assemble(t,a,decision=d).system
        self.assertNotIn("以后不要叫我笨蛋",system);self.assertNotIn("小孩",system);self.assertNotIn("大王",system)
        self.assertIn("explicit_address_boundary",quality_filter("笨蛋。嗯，没摸鱼。",t,d)[1])
    def test_guarded_runtime_preview_is_final_only_and_one_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"d.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);calls=[];preview=[]
            def provider(_self,messages,system,**kwargs):
                calls.append((messages,system));raw="我这叫待机省电。半夜怎么还不睡？"
                for char in raw:kwargs["on_delta"](char)
                return raw
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(s,"你又摸鱼了吧")
                r=svc.respond(s,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False,on_preview=preview.append)
            self.assertEqual(len(calls),1);self.assertEqual(r.text,"我这叫待机省电。");self.assertEqual("".join(preview),r.text)
            self.assertIn("unsolicited_repeated_theme",json.loads(w.messages(s)[-1]["metadata"])["quality_flags"])
    def test_dialogue_preference_across_conversations_but_not_contact(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"x.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id);svc=CompanionService(w)
            tid,msg=w.begin(s,"以后不要叫我笨蛋");svc.respond(s,tid,msg,demo=True)
            s2=w.new_conversation(c.character_id);other=w.new_conversation(c.character_id,"other")
            self.assertEqual([e.text for e in w.dialogue_preferences(s2)],["以后不要叫我笨蛋"]);self.assertFalse(w.dialogue_preferences(other))
            def provider(*args,**kwargs):return "笨蛋。行，我没摸鱼。"
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(s2,"你摸鱼了吧")
                r=svc.respond(s2,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False)
            self.assertNotIn("笨蛋",r.text);self.assertIn("explicit_address_boundary",r.quality_flags)
    def test_first_encounter_cannot_fabricate_earlier_apology(self):
        t=turn("以后不要叫我笨蛋");a,d=policy(t)
        self.assertIn("没有之前的伙伴回复",d.instruction)
        clean,flags=quality_filter("行，不叫了。刚才是我嘴欠，这个称呼以后不用。",t,d)
        self.assertEqual(clean,"行，不叫了。");self.assertIn("invented_shared_exchange",flags)
        t=turn("刚才你叫我笨蛋，以后不要这样");a,d=policy(t)
        self.assertNotIn("invented_shared_exchange",quality_filter("抱歉，刚才是我嘴欠。",t,d)[1])
    def test_explicit_listen_and_unpunctuated_question(self):
        t=turn("刚才就是想吐槽，并不需要建议");a,d=policy(t)
        self.assertEqual((a.mode,d.question_limit),("listen",0))
        body,flags=quality_filter("行，我不多嘴。你怎么想呢，是不是很烦",t,d)
        self.assertEqual(body,"行，我不多嘴。");self.assertIn("consecutive_or_excess_question",flags)
    def test_naming_boundary_does_not_invoke_model_or_fake_history(self):
        self.assertIsNone(explicit_address_ack(turn("以后不要叫我笨蛋但你怎么看")))
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"n.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id);svc=CompanionService(w)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=AssertionError("no paid request")):
                tid,msg=w.begin(s,"以后不要叫我笨蛋")
                r=svc.respond(s,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False)
            self.assertEqual(r.text,"行，以后不这么叫你。")
            self.assertEqual(r.dialogue_mode,"explicit_address_boundary")
            self.assertEqual([e.text for e in w.dialogue_preferences(w.new_conversation(c.character_id))],["以后不要叫我笨蛋"])
    def test_help_streaming_and_no_hidden_rewrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"t.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);preview=[]
            def provider(*args,**kwargs):
                for part in ["第一步：","检查接口参数。"]:kwargs["on_delta"](part)
                return "第一步：检查接口参数。"
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider):
                tid,msg=w.begin(s,"帮我分析接口怎么改")
                r=svc.respond(s,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False,on_preview=preview.append)
            self.assertEqual(r.text,"第一步：检查接口参数。");self.assertGreater(len(preview),1)
class BlindEvalTests(unittest.TestCase):
    def test_blind_comparison_aligns_same_cases_and_hides_versions(self):
        from eval.companion_v21.blind_compare import compare
        one={"fictional_only":True,"model":"same","cases":[{"case":"chat","turns":[{"user":"你好","reply":"在呢"}]}]}
        two={"fictional_only":True,"model":"same","cases":[{"case":"chat","turns":[{"user":"你好","reply":"来了啊"}]}]}
        report,key=compare(one,two)
        self.assertIn("方案 A",report);self.assertIn("方案 B",report)
        self.assertNotIn("baseline",report);self.assertNotIn("candidate",report)
        self.assertEqual(set(key["chat"].values()),{"baseline","candidate"})
        with self.assertRaises(ValueError):compare(one,{**two,"model":"different"})

if __name__=="__main__":unittest.main()
