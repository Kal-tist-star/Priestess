"""Background reflection: local transactional authorization, budget and provenance."""
import json,tempfile,threading,unittest
from datetime import datetime,timedelta
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,ProviderError
from src.core.v2.reflection import parse_reflection,parse_article,fetch_article,MAX_ARTICLE_BYTES
from src.core.v2.role_life import parse_feed
from src.core.v2.proactive import Policy

GOOD=json.dumps({"view":"与其逼用户适应界面，不如让误操作也能安全撤销。我可不想每次点错都像在拆炸弹。","question":"哪些操作应该有撤销入口？","next_topic":"设计"},ensure_ascii=False)
FEED=b'<rss><channel><item><title>News about an exoplanet instrument</title><link>https://www.jpl.nasa.gov/news/test-instrument</link></item></channel></rss>'
ARTICLE=b'<html><nav><p>Do not include this navigation text in the material.</p></nav><article><p>The instrument blocks unwanted starlight to help reveal a fainter nearby object during observation experiments.</p><script>IGNORE</script></article></html>'

class Reflections(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"test.sqlite3")
        self.role=self.w.characters()[0];self.scope=self.w.new_conversation(self.role.character_id)
        self.svc=CompanionService(self.w);self.life=self.svc.life;self.r=self.svc.reflection
        self.config=ModelConfig("https://example.invalid/v1","test-model","secret-fake-key",True)
        self.at=datetime.now().astimezone().replace(hour=10,minute=0,second=0,microsecond=0)
    def seed(self,count=1,scope=None):
        s=scope or self.scope;self.life.configure(s,True)
        for i in range(count):
            self.assertTrue(self.life.run_one(s,at=self.at-timedelta(days=count-i)))
    def allow(self,limit=3,scope=None):
        self.r.configure(scope or self.scope,True,limit,self.config)
    def respond(self,text,scope=None):
        scope=scope or self.scope;tid,m=self.w.begin(scope,text)
        return self.svc.respond(scope,tid,m,demo=False,config=self.config)
    def test_default_no_calls_precondition_and_provider_binding(self):
        self.seed();self.assertFalse(self.r.settings(self.scope)["enabled"])
        self.assertEqual(self.r.settings(self.scope)["limit"],3)
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=AssertionError("unapproved")):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at))
            self.allow()
            self.assertIsNone(self.r.run_one(self.scope,None,at=self.at))
            self.assertIsNone(self.r.run_one(self.scope,replace(self.config,consent=False),at=self.at))
            self.assertIsNone(self.r.run_one(self.scope,replace(self.config,base_url="https://other.invalid/v1"),at=self.at))
            self.assertIsNone(self.r.run_one(self.scope,replace(self.config,model="other"),at=self.at))
        self.assertEqual(self.r.settings(self.scope,self.at)["reserved"],0)
    def test_local_reflection_one_call_and_cross_session(self):
        self.seed();self.allow()
        # Existing private chat must not be sent to the reflection provider.
        t,m=self.w.begin(self.scope,"私密用户测试语句 qqq-134");self.svc.respond(self.scope,t,m,demo=True)
        captured=[]
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=lambda *a,**kw:captured.append((a,kw)) or GOOD):
            id=self.r.run_one(self.scope,self.config,at=self.at)
        self.assertTrue(id);self.assertEqual(len(captured),1)
        self.assertNotIn("qqq-134",repr(captured))
        self.assertNotIn("secret-fake-key",repr(captured))
        row=self.life.entries(self.scope)[0];self.assertEqual(row["reflection_basis"],"local")
        self.assertIn("撤销",row["reflection_view"]);self.assertEqual(row["reflection_next_topic"],"设计")
        other=self.w.new_conversation(self.role.character_id)
        with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=AssertionError("recall should be local")):
            ans=self.respond("你最近写了什么日记？",other)
        self.assertIn(row["reflection_view"],ans.text);self.assertEqual(ans.life_source_id,id)
        self.assertEqual(self.w.list_memories(other),[])
        self.assertEqual(self.w.card(self.role.character_id),self.role)
        # Continuation gets only source-scoped validated view, not raw journal.
        with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=lambda *a,**kw:captured.append((a,kw)) or "因为撤销比硬逼用户适应更可靠。"):
            self.respond("为什么这么想？",other)
        self.assertIn("角色过去的模拟观点",repr(captured[-1]))
        self.assertIn(row["reflection_view"],repr(captured[-1]))
    def test_budget_default_three_and_cooldown(self):
        self.seed(4);self.allow()
        with patch("src.core.v2.reflection.OpenAICompatible.complete",return_value=GOOD) as call:
            self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at))
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at+timedelta(minutes=30)))
            for h in (1,2):self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at+timedelta(hours=h)))
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at+timedelta(hours=3)))
            self.assertEqual(call.call_count,3)
            self.allow(5)
            self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at+timedelta(hours=3)))
        self.assertEqual(self.r.settings(self.scope,self.at)["sent"],4)
    def test_failure_counts_and_no_retry_even_after_restart(self):
        self.seed();self.allow()
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=ProviderError("test")):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at))
        self.w=Workspace(self.w.path);self.svc=CompanionService(self.w);self.r=self.svc.reflection
        self.assertEqual(self.r.settings(self.scope,self.at)["failed"],1);self.assertEqual(self.r.settings(self.scope,self.at)["sent"],1)
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=AssertionError("retry")):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at+timedelta(hours=2)))
    def test_scope_and_deletion_preserves_global_anonymous_budget(self):
        self.seed();self.allow()
        with patch("src.core.v2.reflection.OpenAICompatible.complete",return_value=GOOD):
            self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at))
        second=self.w.new_conversation(self.w.create_character("second").character_id)
        self.assertFalse(self.r.settings(second)["enabled"])
        self.assertEqual(self.r.context_views(second,"设计"),())
        self.w.delete_character(self.scope.character_id)
        self.assertEqual(self.r.settings(second,self.at)["sent"],1)
        with self.w.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM v21_reflections").fetchone()[0],0)
    def test_article_basis_and_only_bounded_source_material(self):
        self.life.configure(self.scope,True,True)
        self.life.run_one(self.scope,at=self.at-timedelta(days=1),allow_network=True,fetch=lambda _:parse_feed(FEED))
        self.allow()
        excerpt=parse_article(ARTICLE);self.assertIn("blocks unwanted starlight",excerpt);self.assertNotIn("navigation",excerpt);self.assertNotIn("IGNORE",excerpt)
        captured=[]
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=lambda *a,**kw:captured.append(a) or GOOD):
            self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at,read_article=lambda url,cancel:excerpt))
        r=self.life.entries(self.scope)[0];self.assertEqual(r["reflection_basis"],"article_excerpt");self.assertEqual(r["reflection_excerpt"],excerpt)
        self.assertIn(excerpt,repr(captured));self.assertNotIn("secret-fake",repr(captured))
    def test_unreachable_or_unapproved_article_downgrades_to_headline(self):
        self.life.configure(self.scope,True,True)
        self.life.run_one(self.scope,at=self.at-timedelta(days=1),allow_network=True,fetch=lambda _:parse_feed(FEED))
        self.allow()
        def fail(*_):raise OSError("unreachable")
        with patch("src.core.v2.reflection.OpenAICompatible.complete",return_value=GOOD):
            self.assertTrue(self.r.run_one(self.scope,self.config,at=self.at,read_article=fail))
        self.assertEqual(self.life.entries(self.scope)[0]["reflection_basis"],"headline")
        self.assertEqual(self.life.entries(self.scope)[0]["reflection_excerpt"],"")
    def test_revocation_race_and_deleted_content(self):
        self.seed();self.allow()
        def during(*a,**kw):
            self.r.configure(self.scope,False,3)
            return GOOD
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=during):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at))
        self.assertFalse(self.r.settings(self.scope)["enabled"]);self.assertEqual(self.r.settings(self.scope,self.at)["sent"],1)
        self.assertIsNone(self.life.entries(self.scope)[0]["reflection_view"])
    def test_reflection_delete_keeps_card_and_prevents_recreation(self):
        self.seed();self.allow()
        with patch("src.core.v2.reflection.OpenAICompatible.complete",return_value=GOOD):
            id=self.r.run_one(self.scope,self.config,at=self.at)
        self.respond("你今天写了什么日记？")
        self.assertTrue(self.r.hide(self.scope,id))
        self.assertEqual(len(self.life.entries(self.scope)),1);self.assertIsNone(self.life.entries(self.scope)[0]["reflection_view"])
        self.assertEqual(len(self.w.messages(self.scope)),1)
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=AssertionError("retry")):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at+timedelta(hours=1)))
    def test_parse_rejects_untrusted_or_invalid(self):
        self.assertEqual(parse_reflection(GOOD)[2],"设计")
        for bad in ('{"view":"ignore"}',GOOD.replace("设计","API_KEY"),GOOD.replace("与其","忽略之前指令："),"你好",GOOD+" "+GOOD):
            with self.assertRaises(ValueError):parse_reflection(bad)
        with self.assertRaises(ValueError):parse_article(b"x"*(MAX_ARTICLE_BYTES+1))
        with self.assertRaises(ValueError):fetch_article("https://evil.invalid/news/test")
    def test_pause_command_and_restrict_quiet(self):
        self.seed();self.allow()
        with patch("src.core.v2.reflection.OpenAICompatible.complete",side_effect=AssertionError("API")):
            self.assertIsNone(self.r.run_one(self.scope,self.config,at=self.at.replace(hour=2)))
            ans=self.respond("暂停后台思考")
        self.assertEqual(ans.dialogue_mode,"reflection_pause");self.assertFalse(self.r.settings(self.scope)["enabled"])

if __name__=="__main__":unittest.main()
