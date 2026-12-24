"""RC8 focused replay: synthetic app-path inputs, not real human conversation."""
import json,tempfile,unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from test_v21_flow import route,msg
from src.core.v2.dialogue import quality_filter
from src.core.v2.grounding import capability_disclaimer,unsupported_mind_reading
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace
from src.core.v2.provider import ModelConfig
from src.core.v2.memory_v21 import collect,submit_items
from test_v21_memory import T
import test_v21_memory

class GroundingTests(unittest.TestCase):
    def test_no_unnecessary_capability_disclaimer_preserve_content(self):
        samples=(
            ("哈哈，刚喝完茶","我没有味觉也喝不了茶。红茶配点心应该挺合适。","红茶配点心应该挺合适。"),
            ("窗外下雨了","作为AI，我其实看不见窗外。雨声很适合把节奏放慢。","雨声很适合把节奏放慢。"),
            ("你觉得雨天怎么样","我无法感知现实世界，但雨天读书确实有种氛围。","雨天读书确实有种氛围。"),
        )
        for user,model,expected in samples:
            t,a,d=route(user)
            r,flags=quality_filter(model,t,d)
            self.assertEqual(r,expected,user)
            self.assertIn("unneeded_capability_disclaimer",flags)
    def test_capability_identity_and_explicit_image_questions_preserved(self):
        for user,answer in (
            ("你可以看见我房间吗","我看不见你的房间，除非你给我图片。"),
            ("你是AI吗","作为AI，我没有身体。"),
            ("这张图怎么样","我看不见你的图片。"),
            ("你有味觉吗","我没有味觉。"),
            ("翻译这句","“我看不见窗外。”"),
            ("假设你是一个故事角色","我没有身体，但我是一团星光。")):
            self.assertEqual(capability_disclaimer(answer,user),(answer,False),user)
        self.assertEqual(capability_disclaimer("我喜欢雨天的设计。","下雨了"),("我喜欢雨天的设计。",False))
    def test_unsupported_third_party_motives_dont_erase_empathy(self):
        t,a,d=route("我今天面试没过，有点难过")
        r,flags=quality_filter("面试没过挺难受的。对方一定是觉得你能力不足。",t,d)
        self.assertIn("unsupported_third_party_motive",flags)
        self.assertEqual(r,"面试没过挺难受的。")
        self.assertEqual(unsupported_mind_reading("她肯定喜欢你，可能今天下雨了。","她回了个哈哈"),"unsupported_third_party_motive")
        t,a,d=route("我朋友回了个哈哈")
        self.assertEqual(a.mood,"unknown")
        r,flags=quality_filter("她肯定对你有好感，逗你玩呢。",t,d)
        self.assertIn("unsupported_third_party_motive",flags)
        self.assertNotIn("好感",r)
    def test_reported_motive_and_uncertainty_preserved(self):
        for out,current in (
            ("她可能对你有好感。","我朋友笑了一下"),
            ("他肯定喜欢你？","我朋友说了这个"),
            ("他一定是喜欢你的。","他亲口告诉我他喜欢我"),
            ("假如他就是故意的，那再考虑。","他回了个哈哈"),
            ("她说“你肯定很难过”。","写一段虚构对话"),
            ("你肯定很难过。","我今天很难过")):
            self.assertFalse(unsupported_mind_reading(out,current),(out,current))
    def test_neutral_sigh_not_an_emotional_diagnosis(self):
        h=tuple(msg("user",text,i,i+1) for i,text in enumerate((
            "我做的是基于桌面的原型项目，还有一些交互需要验证",
            "界面状态保存本地数据文件，主要使用SQLite",
            "除此之外我们还打算增加易操作的颜色设置"),1))
        t,a,d=route("唉",h)
        self.assertEqual(a.mood,"unknown")
        r,flags=quality_filter("你一定很绝望。",t,d)
        self.assertIn("unsupported_emotion_inference",flags)
        self.assertNotIn("绝望",r)
        t,a,d=route("唉",(msg("user","我今天没过，真的很难过",1,1),))
        self.assertEqual(a.mode,"gentle_check")
    def test_runtime_single_request_and_only_final_text_previewed(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"r.sqlite3")
            scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            preview=[];calls=[]
            raw="作为AI，我没有味觉。红茶配点心，挺舒服的。"
            def provider(_,messages,system,**kw):
                calls.append(system)
                for ch in raw:kw["on_delta"](ch)
                return raw
            with patch("src.core.v2.runtime.OpenAICompatible.complete",provider) as _:
                tid,m=w.begin(scope,"我刚喝完茶")
                r=svc.respond(scope,tid,m,config=cfg,demo=False,on_preview=preview.append)
            self.assertEqual(len(calls),1)
            self.assertEqual(r.text,"红茶配点心，挺舒服的。")
            self.assertEqual("".join(preview),r.text)
            self.assertEqual(len(w.messages(scope)),2)
            self.assertIn("unneeded_capability_disclaimer",json.loads(w.messages(scope)[-1]["metadata"])["quality_flags"])
    def test_proactive_disclaimer_uses_local_fallback(self):
        from datetime import datetime,timezone
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"p.sqlite3")
            scope=w.new_conversation(w.characters()[0].character_id)
            svc=CompanionService(w);cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            w.set_option("proactive",True);w.set_option("quiet_start",0);w.set_option("quiet_end",0)
            at=datetime.now(timezone.utc);svc.scheduler.schedule(scope,"greeting","今天的日常问候","fixture",at-timedelta(seconds=1),at+timedelta(hours=1))
            with patch("src.core.v2.runtime.OpenAICompatible.complete",return_value="我看不见窗外，不过想跟你打个招呼。") as call:
                r=svc.proactive_tick(scope,config=cfg,at=at)
            self.assertEqual(call.call_count,1)
            self.assertIsNotNone(r);self.assertNotIn("看不见",r)

# Importing the old unittest subclass above would also cause discovery to run
# all of its tests twice; use the fixture via composition instead.
class MemoryChronologyTests(unittest.TestCase):
    def setUp(self):
        self.fixture=test_v21_memory.V21Memory();self.fixture.setUp()
        self.addCleanup(self.fixture.tmp.cleanup)
        self.w=self.fixture.w;self.scope=self.fixture.s
    def send(self,text,at):
        return self.fixture.send(text,at=at)
    def recalled(self,at):
        return [x.text for x in self.w.retrieve(self.scope,"咖啡",at=at)]
    def test_statement_order_independent_of_processing_clock(self):
        # All messages processed today, source dates deliberately days earlier.
        for i,word in enumerate(("我喜欢咖啡","我不喜欢咖啡","我喜欢咖啡","我不喜欢咖啡","我喜欢咖啡")):
            at=T-timedelta(days=30-i)
            self.send(word,at)
            self.assertEqual(self.recalled(at),[word])
        self.assertEqual(len(self.w.list_memories(self.scope,include_superseded=True)),5)
    def test_redacted_source_replay_cannot_resurrect_old_preference(self):
        self.send("我喜欢咖啡",T)
        self.send("我不喜欢咖啡",T+timedelta(days=1))
        old=next(x for x in self.w.list_memories(self.scope,include_superseded=True) if x.text=="我喜欢咖啡")
        with self.w.connect() as db:
            # Even a replay with a newer supplied clock cannot be a new source.
            items=collect(old.text,(T+timedelta(days=2)).isoformat())
            r=submit_items(self.w,db,self.scope,old.source_ids[0],(T+timedelta(days=2)).isoformat(),old.text,items)
        self.assertFalse(r)
        self.assertEqual(self.recalled(T+timedelta(days=2)),["我不喜欢咖啡"])
        self.send("我喜欢咖啡",T+timedelta(days=2))
        self.assertEqual(self.recalled(T+timedelta(days=2)),["我喜欢咖啡"])
    def test_out_of_order_source_does_not_override_newer_correction(self):
        self.send("我喜欢咖啡",T)
        self.send("我不喜欢咖啡",T+timedelta(days=2))
        self.send("我喜欢咖啡",T+timedelta(days=1))
        self.assertEqual(self.recalled(T+timedelta(days=3)),["我不喜欢咖啡"])

