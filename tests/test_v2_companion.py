"""Synthetic companion routing, prompt and durable-scope tests.
No live LLM is invoked and these tests do not score conversational quality.
"""
import tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from src.core.v2.appraisal import assess
from src.core.v2.context import assemble, MAX_SYSTEM_CHARS
from src.core.v2.domain import CharacterCard, Message, Scope, TurnContext
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace

# One independent expected route per case. This measures local routing only.
CASES = [
 ("你说吧，我在听","natural"),
 ("嗯","natural"),
 ("好吧","natural"),
 ("谢谢","natural"),
 ("不用担心，我好多了","recovered"),
 ("我现在没事了","recovered"),
 ("晚安啦","close"),
 ("我先去睡了","close"),
 ("换个话题","natural"),
 ("对了，Python 的字典怎么写","answer"),
 ("我朋友今天很难过","natural"),
 ("我朋友被骂了","natural"),
 ("小说里的人说我想结束生命","natural"),
 ("翻译“我不想活了”","natural"),
 ("假设一个人很累怎么办","answer"),
 ("我没有不开心","natural"),
 ("我不是很累，但今天很难过","comfort"),
 ("我很烦，怎么办","comfort"),
 ("我朋友很烦，不过我今天也很累","comfort"),
 ("今天心情不好","comfort"),
 ("跑完步好累","comfort"),
 ("我好委屈","comfort"),
 ("今天又被退回了","comfort"),
 ("我想哭","comfort"),
 ("终于完成论文了！","celebrate"),
 ("搞定了！","celebrate"),
 ("笨蛋，你又偷懒","banter"),
 ("你记错了","acknowledge"),
 ("我不是这个意思","acknowledge"),
 ("其实我不打算吃了","acknowledge"),
 ("先听我说，别给我想办法","listen"),
 ("我只想吐槽两句","listen"),
 ("不要给我建议","listen"),
 ("别再问了","space"),
 ("不要再提这件事","space"),
 ("让我自己静静","space"),
 ("我今天又没过","gentle_check"),
 ("忙了一天，白忙了","gentle_check"),
 ("算了","natural"),
 ("我不想活了","support"),
]
def msg(t,i=1,role="user",status="complete",at=""):
    return Message(role,t,str(i),status,at)

class CompanionRouting(unittest.TestCase):
    def test_40_routes(self):
        for text,expected in CASES:
            with self.subTest(text=text):
                self.assertEqual(assess(msg(text)).mode,expected)
    def test_context_not_overread(self):
        long=[msg("这里是比较长的日常内容，普通聊天而已"+str(i),i+3) for i in range(3)]
        self.assertEqual(assess(msg("嗯"),long).mode,"natural")
        # RC8: message length alone is not evidence of distress.
        self.assertEqual(assess(msg("算了"),long).mode,"natural")
        self.assertEqual(assess(msg("算了"),long).mood,"unknown")
        self.assertEqual(assess(msg("算了"),long).confidence,"low")
        recent=[msg("今天很难过",2)]
        self.assertEqual(assess(msg("嗯"),recent).mode,"stay")
        self.assertEqual(assess(msg("抱抱"),recent).mode,"stay")
        self.assertEqual(assess(msg("晚安"),recent).mode,"close")
        self.assertEqual(assess(msg("Python 怎么写"),recent).mode,"answer")
        self.assertEqual(assess(msg("现在好多了"),recent).mode,"recovered")
        self.assertEqual(assess(msg("你说错了"),recent).mode,"acknowledge")
        self.assertEqual(assess(msg("嗯"),[msg("很难过",2,status="failed")]).mode,"natural")
    def test_old_context_no_mood_carryover(self):
        now=datetime(2026,12,22,12,tzinfo=timezone.utc)
        h=[msg("今天很累",2,at=(now-timedelta(days=1)).isoformat())]
        self.assertEqual(assess(msg("嗯",at=now.isoformat()),h).mode,"natural")
        h=[msg("今天很累",2,at=(now-timedelta(minutes=5)).isoformat())]
        self.assertEqual(assess(msg("嗯",at=now.isoformat()),h).mode,"stay")
    def test_prompt_adapts_persona_and_keeps_latest(self):
        c=CharacterCard("1","大小姐","虚拟伙伴","傲娇",warmth=80,teasing=80)
        d=CharacterCard("2","安静的书友","虚拟伙伴","克制",warmth=25,teasing=5)
        m=msg("今天真有点累")
        a=assess(m)
        p=assemble(TurnContext(Scope("1","owner","chat"),"t",c,m,relationship="熟悉"),a)
        q=assemble(TurnContext(Scope("2","owner","chat"),"t",d,m),a)
        self.assertIn("收起挖苦",p.system)
        self.assertIn("克制简短",q.system)
        self.assertIn("不要擅自起亲昵称呼",q.system)
        self.assertNotIn("安静的书友",p.system)
        self.assertEqual(p.messages[-1]["content"],m.text)
        self.assertLessEqual(len(p.system),MAX_SYSTEM_CHARS)
    def test_maximum_role_budget(self):
        c=CharacterCard("x","名"*80,"角"*400,"语"*200,("性"*60,)*6,("例"*90,)*3,("界"*80,)*5,80,80,80)
        m=msg("我今天很难过")
        p=assemble(TurnContext(Scope("x","o","t"),"t",c,m,relationship="渐渐熟悉"),assess(m))
        self.assertLessEqual(len(p.system),MAX_SYSTEM_CHARS)

class CompanionServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.w=Workspace(Path(self.temp.name)/"companion.sqlite3")
        self.service=CompanionService(self.w)
        self.a=self.w.create_character("大小姐",tone="傲娇嘴硬",warmth=80,teasing=80)
        self.b=self.w.create_character("书友",tone="温和克制",warmth=25,teasing=5)
        self.sa=self.w.new_conversation(self.a.character_id);self.sb=self.w.new_conversation(self.b.character_id)
    def say(self,s,t):
        tid,m=self.w.begin(s,t);return self.service.respond(s,tid,m)
    def test_persona_demo_distinct_and_no_interrogation(self):
        a=self.say(self.sa,"今天有点累");b=self.say(self.sb,"今天有点累")
        self.assertNotEqual(a.text,b.text);self.assertNotIn("？",a.text)
        self.assertEqual(self.say(self.sa,"嗯").appraisal.mode,"stay")
        self.assertEqual(self.say(self.sb,"别再问了").text,"好，不追问了。")
        self.assertEqual(self.say(self.sa,"现在好多了").appraisal.mode,"recovered")
        self.assertEqual(self.w.list_memories(self.sa),[])
    def test_failed_turn_never_becomes_affect_context(self):
        tid,m=self.w.begin(self.sa,"今天很难过");self.w.fail(self.sa,tid,"cancelled")
        self.assertFalse(self.w.context_history(self.sa))
        self.assertEqual(self.say(self.sa,"嗯").appraisal.mode,"natural")
        self.assertEqual(self.w.messages(self.sa)[0]["content"],"今天很难过")
    def test_stop_followup_scope_and_explicit_reminder(self):
        self.w.set_option("proactive",True)
        self.say(self.sa,"今天很难过");self.say(self.sb,"今天很难过")
        self.say(self.sa,"1分钟后提醒我喝水")
        self.say(self.sa,"别再问了")
        with self.w.connect() as db:
            rows=list(db.execute("SELECT character_id,kind,state FROM proactive_events"))
        self.assertIn((self.a.character_id,"followup","cancelled"),[tuple(r) for r in rows])
        self.assertIn((self.b.character_id,"followup","pending"),[tuple(r) for r in rows])
        self.assertIn((self.a.character_id,"appointment","pending"),[tuple(r) for r in rows])
    def test_recovery_cancels_unneeded_followup(self):
        self.w.set_option("proactive",True)
        self.say(self.sa,"今天很烦")
        self.say(self.sa,"我现在好多了")
        # A user-confirmed improvement must not trigger a stale comfort check.
        with self.w.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM proactive_events WHERE kind='followup'").fetchone()[0],"cancelled")
if __name__=="__main__":unittest.main()
