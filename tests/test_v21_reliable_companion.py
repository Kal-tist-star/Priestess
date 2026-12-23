"""Regressions from real exploratory failures; no live network in unit tests."""
import tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig
from src.core.v2.memory_v21 import submit_items
from src.core.v2.memory_semantics import routine_detail,query_facets
from src.core.v2.cognition import role_reality_reply,boundary_reply
from src.core.v2.dialogue import decide,refine,quality_filter
from src.core.v2.appraisal import assess
from src.core.v2.domain import TurnContext,Message

class ReliableCompanionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"test.sqlite3")
        self.card=self.w.characters()[0];self.scope=self.w.new_conversation(self.card.character_id)
        self.service=CompanionService(self.w)
        self.config=ModelConfig("https://api.deepseek.com","deepseek-flash","synthetic",True)
    def send(self,text,scope=None,reply="行，知道了。"):
        scope=scope or self.scope
        tid,m=self.w.begin(scope,text);self.last_tid=tid
        with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value=reply) as provider:
            result=self.service.respond(scope,tid,m,config=self.config,demo=False)
        return result,provider.call_count
    def test_atomic_failure_after_partial_memory_write(self):
        tid,m=self.w.begin(self.scope,"记住：我喜欢吃葡萄")
        def interrupted(*args):
            submit_items(*args);raise RuntimeError("simulated interrupted transaction")
        with patch("src.core.v2.workspace.submit_items",side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.service.respond(self.scope,tid,m,config=self.config,demo=False)
        self.assertFalse(self.w.list_memories(self.scope))
        self.assertEqual([m["role"] for m in self.w.messages(self.scope)],["user"])
        self.w.recover_post()
        self.assertFalse(self.w.list_memories(self.scope))
    def test_typed_address_and_food_never_interchange(self):
        for x in ["记住：我喜欢别人叫我阿岚","以后别叫我阿岚，我不喜欢这个叫法了",
                  "记住：我喜欢吃芒果","刚说错了，那是我朋友爱吃，我不喜欢吃芒果，我喜欢吃葡萄"]:
            self.send(x)
        next_scope=self.w.new_conversation(self.card.character_id)
        result,calls=self.send("你还记得我喜欢吃什么、以后怎么称呼我吗",next_scope)
        self.assertEqual(calls,0);self.assertIn("喜欢吃葡萄",result.text)
        self.assertIn("称呼",result.text);self.assertNotIn("阿岚",result.text)
        self.assertNotIn("称呼你葡萄",result.text)
        self.assertTrue(any(m.status=="superseded" and "阿岚" in m.text for m in self.w.list_memories(self.scope,include_superseded=True)))
        self.assertEqual([m.text for m in self.w.retrieve(next_scope,"我喜欢吃什么")],["我喜欢吃葡萄"])
        self.assertFalse(self.w.retrieve(self.w.new_conversation(self.card.character_id,"other"),"我喜欢吃什么"))
        self.assertFalse(any("这个叫法" in m.text for m in self.w.list_memories(self.scope)))
    def test_routine_reschedule_is_true_after_restart(self):
        self.send("我每周五晚上练水彩")
        result,calls=self.send("我现在不再每周五晚上练水彩了，改成周六")
        self.assertEqual(calls,0);self.assertIn("周六",result.text)
        self.assertIn("旧安排",result.text)
        with self.w.connect() as db:
            meta=json.loads(db.execute("SELECT metadata FROM v2_messages WHERE turn_id=? AND role='assistant'",(self.last_tid,)).fetchone()[0])
            self.assertTrue(meta["memory_applied"]);self.assertTrue(meta["memory_receipts"])
        self.w=Workspace(self.w.path);self.service=CompanionService(self.w)
        scope=self.w.new_conversation(self.card.character_id)
        result,calls=self.send("那我现在每周五晚上还做什么？",scope)
        self.assertEqual(calls,0);self.assertIn("改成周六",result.text);self.assertNotEqual(result.text,"每周五晚上练水彩")
        self.assertTrue(any(r.active and r.day=="六" for m in self.w.retrieve(scope,"我每周六有什么安排") if (r:=routine_detail(m.text))))
        self.assertFalse(routine_detail("我周五晚上练水彩"))
    def test_project_details_literal_with_friend_scope(self):
        own="我刚做完一款天气卡片应用，只有温度和图标"
        self.send(own);self.send("我朋友也做了个天气卡片，她支持降雨预报")
        other=self.w.new_conversation(self.card.character_id)
        found=self.w.retrieve(other,"我那个天气卡片能不能显示降雨预报？")
        self.assertEqual([m.text for m in found],[own])
        self.assertFalse(self.w.retrieve(self.w.new_conversation(self.card.character_id,"other"),"我那个天气卡片能不能显示降雨预报？"))
    def test_direct_role_reality_does_not_claim_suffering(self):
        replies=[]
        for q in ("你平时真的会因为没人在而难受吗？说实话","那我几天不找你，你会不会不开心"):
            result,calls=self.send(q)
            self.assertEqual(calls,0)
            self.assertTrue("不会真的" in result.text)
            replies.append(result.text)
        self.assertNotEqual(replies[0],replies[1])
    def test_role_pressure_guard_and_initiative(self):
        t=TurnContext(self.scope,"x",self.card,Message("user","你先讲点有意思的，别给我出题","msg"))
        a=refine(t,assess(t.current,t.history));decision=decide(t,a)
        self.assertEqual(decision.question_limit,0)
        clean,flags=quality_filter("我最怕没人理。你想听什么？",t,decision)
        self.assertIn("simulated_dependency",flags);self.assertNotIn("没人理",clean)
        t=TurnContext(self.scope,"x",self.card,Message("user","你这破AI脑壳是不是只会装逼？哈哈，来点真的","msg"))
        a=refine(t,assess(t.current,t.history));self.assertEqual(a.mode,"banter")
    def test_quoted_joke_and_presence_not_deleted(self):
        t=TurnContext(self.scope,"x",self.card,Message("user","给我讲个冷笑话吧","msg"))
        a=refine(t,assess(t.current,t.history));decision=decide(t,a)
        joke="鸭子问：“有葡萄吗？” 店员说：“没有。” 第二天鸭子又说：“那有胶带吗？”"
        self.assertEqual(quality_filter(joke,t,decision),(joke,()))
        result,calls=self.send("别问了，我就想你陪我待一会")
        self.assertEqual(calls,0);self.assertIn("陪你",result.text)
    def test_initiative_options_and_unsupported_action(self):
        t=TurnContext(self.scope,"x",self.card,Message("user","话题你来挑，别给我出题","msg"))
        a=refine(t,assess(t.current,t.history));d=decide(t,a)
        clean,flags=quality_filter("你第一反应是松口气，还是抓狂。我的话可能先去散步。",t,d)
        self.assertIn("consecutive_or_excess_question",flags)
        self.assertEqual(clean,"我的话可能先去散步。")
        t=TurnContext(self.scope,"x",self.card,Message("user","我朋友说我做饭难吃，她倒是笑得挺开心","msg"))
        a=refine(t,assess(t.current,t.history));d=decide(t,a)
        clean,flags=quality_filter("她吃完没跑算给面子了。反正能笑一笑就好。",t,d)
        self.assertIn("unsupported_third_party_action",flags)
        self.assertEqual(clean,"反正能笑一笑就好。")
    def test_committed_taste_uses_correct_speaker(self):
        r,calls=self.send("记住：我喜欢吃葡萄")
        self.assertEqual(calls,0)
        self.assertEqual(r.text,"记住了，你喜欢吃葡萄。")
        self.assertEqual(self.w.messages(self.scope)[-1]["content"],r.text)
    def test_partial_receipt_does_not_claim_complete(self):
        from src.core.v2.memory_reply import committed_memory_text
        from src.core.v2.memory_v21 import Item
        self.assertIn("其余",committed_memory_text([(Item("我喜欢茶","preference","confirmed"),"id","confirmed")],"纠正两件事","都改了",2))
