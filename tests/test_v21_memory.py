import tempfile,unittest,json,sqlite3
from datetime import datetime,timedelta,timezone
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.domain import Scope,TurnContext,Message
from src.core.v2.appraisal import assess
from src.core.v2.context import assemble
from src.core.v2.memory_v21 import collect,parse_date,rank_v21,weight
from src.core.v2.backup import export,restore

T=datetime(2026,12,22,15,0,tzinfo=timezone(timedelta(hours=8)))
class V21Memory(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"companion.sqlite3")
        self.c=self.w.characters()[0];self.s=self.w.new_conversation(self.c.character_id)
        self.svc=CompanionService(self.w)
    def send(self,text,at=T,scope=None):
        scope=scope or self.s;tid,m=self.w.begin(scope,text)
        with self.w.connect() as db:db.execute("UPDATE v2_messages SET created_at=? WHERE id=?",(at.isoformat(),m.source_id))
        self.svc.respond(scope,tid,replace(m,created_at=at.isoformat()),demo=True)
        return tid
    def event(self,at=T,scope=None):return self.w.event_memories(scope or self.s,at)
    def test_user_stated_plan_is_date_anchored(self):
        self.send("明天要去面试，有点紧张")
        r=self.event()[0]
        self.assertEqual((r['topic'],r['event_state'],r['event_date'],r['status']),('面试','open','2026-12-23','confirmed'))
        self.assertEqual(r["text"],"明天要去面试")
        self.assertEqual(self.w.memory_source_messages(self.s,r["memory_id"])[0]["content"],"明天要去面试，有点紧张")
    def test_short_cross_day_context_ambiguous_outcome(self):
        self.send("明天面试")
        s2=self.w.new_conversation(self.c.character_id)
        ev=self.w.retrieve(s2,"过了",at=T+timedelta(days=1))
        self.assertEqual(len(ev),1);self.assertEqual(ev[0].event_state,"open")
        current=Message("user","过了","current",created_at=(T+timedelta(days=1)).isoformat())
        turn=TurnContext(s2,"t",self.c,current,memories=tuple(ev))
        system=assemble(turn,assess(current)).system
        self.assertIn("用户曾计划，结果未核实",system)
        self.assertIn("2026-12-23",system)
        # A bare result is not sufficient to rewrite the event's factual status.
        self.send("过了",at=T+timedelta(days=1),scope=s2)
        self.assertEqual(self.event(T+timedelta(days=1))[0]["event_state"],"open")
    def test_explicit_resolution(self):
        self.send("明天有面试")
        self.send("面试通过了",at=T+timedelta(days=1))
        rows=self.event(T+timedelta(days=1))
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]["event_state"],"resolved")
        self.assertEqual(rows[0]["text"],"面试通过了")
        self.assertEqual([m.text for m in self.w.retrieve(self.s,"面试",at=T+timedelta(days=1))],["面试通过了"])
        self.assertNotIn("明天有面试","\n".join(m.text for m in self.w.context_history(self.s)))
    def test_reschedule_hides_old_date(self):
        self.send("明天参加答辩")
        self.send("答辩改到本周五",at=T+timedelta(hours=1))
        rows=self.event();self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["event_date"],"2026-12-25")
        self.assertEqual(len(self.w.list_memories(self.s,include_superseded=True)),2)
    def test_many_pending_events_do_not_guessed_resolution(self):
        self.send("明天参加面试")
        self.send("后天也有面试",at=T+timedelta(minutes=1))
        self.send("面试改到本周五",at=T+timedelta(minutes=2))
        self.assertEqual(len(self.event()),2)
        self.assertTrue(any(r.status=="unverified" for r in self.w.list_memories(self.s)))
    def test_two_due_topics_ambiguity(self):
        self.send("明天要面试")
        self.send("明天有答辩",at=T+timedelta(minutes=1))
        self.assertFalse(self.w.retrieve(self.s,"过了",at=T+timedelta(days=1)))
    def test_event_cancel(self):
        self.send("明天要面试")
        self.send("面试取消了",at=T+timedelta(minutes=1))
        self.assertEqual(self.event()[0]["event_state"],"cancelled")
        self.assertFalse(self.w.retrieve(self.s,"过了",at=T+timedelta(days=1)))
    def test_expired_plan_not_injected_but_not_deleted(self):
        self.send("明天参加考试")
        later=T+timedelta(days=40)
        self.assertFalse(self.w.retrieve(self.s,"考试",at=later))
        self.assertFalse(self.event(later));self.assertTrue(self.w.list_memories(self.s))
    def test_repeat_literal_different_date_is_separate_occurrence(self):
        self.send("明天面试")
        self.send("明天面试",at=T+timedelta(days=7))
        self.assertEqual({r['event_date'] for r in self.event(T+timedelta(days=7))},{"2026-12-23","2026-12-30"})
    def test_preference_reversed_and_one_time_choice(self):
        self.send("我喜欢咖啡")
        self.send("咖啡我现在不喜欢了",at=T+timedelta(days=1))
        ev=self.w.retrieve(self.s,"我喜欢什么",at=T+timedelta(days=1))
        self.assertIn("咖啡我现在不喜欢了",[e.text for e in ev])
        self.assertNotIn("我喜欢咖啡",[e.text for e in ev])
        self.send("我今天不想喝咖啡",at=T+timedelta(days=2))
        self.assertEqual(len(self.w.list_memories(self.s,include_superseded=True)),2)
    def test_quoted_third_person_uncertain_none(self):
        for i,t in enumerate(["我朋友明天面试","假设我明天有面试","明天可能要面试","“我明天要面试”","不要记录，明天我要面试","今天我朋友考试结束了","我喜欢咖啡吗？"]):
            self.send(t,at=T+timedelta(minutes=i))
        self.assertEqual(self.w.list_memories(self.s),[])
    def test_sensitive_not_sent(self):
        self.send("记住：我的 API key 是 sk-abcdefgh1234567")
        self.assertTrue(self.w.list_memories(self.s)[0].sensitive)
        self.assertFalse(self.w.retrieve(self.s,"API key"))
    def test_scope_hard_barrier_cross_contact_and_role(self):
        self.send("明天有面试")
        other=self.w.new_conversation(self.c.character_id,"not-owner")
        c2=self.w.create_character("其他");s2=self.w.new_conversation(c2.character_id)
        for scope in (other,s2):
            self.assertFalse(self.event(scope=scope))
            self.assertFalse(self.w.retrieve(scope,"面试",at=T))
        with self.assertRaises(ValueError):self.w.retrieve(Scope(self.c.character_id,"not-owner",self.s.conversation_id),"面试")
    def test_forget_removes_event_and_future_recall(self):
        self.send("明天有面试")
        m=self.event()[0]
        self.w.forget(self.s,m["memory_id"])
        self.assertFalse(self.event())
        self.assertFalse(self.w.retrieve(self.s,"面试",at=T))
        self.send("明天有面试",at=T+timedelta(minutes=1))
        self.assertFalse(self.event());self.assertFalse(self.w.retrieve(self.s,"面试",at=T))
    def test_completed_turn_replay_idempotent(self):
        tid=self.send("我喜欢读书")
        self.w.complete_post(self.s,tid);self.w.recover_post()
        self.assertEqual(len(self.w.list_memories(self.s)),1)
        self.assertEqual(self.w.state(self.s)["interactions"],1)
    def test_failed_turn_does_not_create(self):
        tid,_=self.w.begin(self.s,"明天有答辩");self.w.fail(self.s,tid,"cancelled");self.w.complete_post(self.s,tid)
        self.assertFalse(self.event())
    def test_rollback_does_not_publish_memory_success_or_replay(self):
        tid,m=self.w.begin(self.s,"记住：我喜欢咖啡")
        from src.core.v2.provider import ModelConfig
        with patch("src.core.v2.workspace.submit_items",side_effect=RuntimeError("synthetic interruption")):
            with self.assertRaises(RuntimeError):
                self.svc.respond(self.s,tid,m,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False)
        self.assertFalse(self.w.list_memories(self.s))
        self.assertEqual([x["role"] for x in self.w.messages(self.s)],["user"])
        self.assertIsNone(self.w.pending_post(self.s,tid))
        self.w.recover_post()
        self.assertFalse(self.w.list_memories(self.s))
        self.assertEqual(self.w.state(self.s)["interactions"],0)
    def test_old_recovery_does_not_override_newer(self):
        # Simulate a pre-atomic build's committed reply with incomplete
        # memory postprocessing, not an artificial crash in the new path.
        tid=self.send("我喜欢咖啡",at=T)
        with self.w.connect() as db:
            db.execute("DELETE FROM v2_fact_index")
            db.execute("DELETE FROM v21_memory_meta")
            db.execute("DELETE FROM memories")
            row=db.execute("SELECT metadata FROM v2_messages WHERE turn_id=? AND role='assistant'",(tid,)).fetchone()
            meta=json.loads(row[0]);meta.pop("memory_applied",None)
            db.execute("UPDATE v2_messages SET metadata=? WHERE turn_id=? AND role='assistant'",(json.dumps(meta),tid))
            db.execute("UPDATE v2_turns SET post_done=0 WHERE turn_id=?",(tid,))
        self.send("我不喜欢咖啡",at=T+timedelta(days=1))
        self.w.recover_post()
        self.assertEqual([r.text for r in self.w.retrieve(self.s,"咖啡",at=T+timedelta(days=1))],["我不喜欢咖啡"])
    def test_reopen_and_encrypted_backup(self):
        self.send("明天有答辩")
        old=Workspace(self.w.path)
        self.assertEqual(len(old.event_memories(self.s,T)),1)
        p=Path(self.tmp.name)/"export.p2backup";export(self.w,p,"test-password")
        dst=Path(self.tmp.name)/"restore.sqlite3";restore(p,dst,"test-password")
        b=Workspace(dst)
        self.assertEqual(b.event_memories(self.s,T)[0]["event_date"],"2026-12-23")
    def test_additive_schema_2_0_database(self):
        path=self.w.path
        self.send("我喜欢奶茶")
        with self.w.connect() as db:
            db.execute("DROP TABLE v21_memory_meta");db.execute("DROP TABLE v21_redaction_kind")
        w=Workspace(path)
        self.assertTrue(w.retrieve(self.s,"奶茶",at=T))
        self.assertEqual(len(w.list_memories(self.s)),1)
    def test_explicit_preference_query_context_included_counts_once(self):
        self.send("我喜欢奶茶")
        m=self.w.list_memories(self.s)[0]
        tid=self.send("你还记得我喜欢什么吗？",at=T+timedelta(minutes=1))
        rows=self.w.retrieve(self.s,"奶茶",at=T)
        self.assertEqual(rows[0].id,m.id);self.assertEqual(rows[0].recall_count,1)
        self.w.complete_post(self.s,tid)
        self.assertEqual(self.w.retrieve(self.s,"奶茶",at=T)[0].recall_count,1)
    def test_date_anchor_and_ambiguous_time(self):
        self.assertEqual(parse_date("昨天下雨",T),"2026-12-21")
        self.assertEqual(parse_date("下周一",T),"2026-12-28")
        self.assertEqual(parse_date("明天或后天",T),"")
    def test_relevance_gate_and_strength(self):
        old={"id":"old","text":"我喜欢跑步","kind":"preference","source_at":"2025-01-01T00:00:00+08:00","importance":.5}
        new={"id":"new","text":"我喜欢跑步","kind":"preference","source_at":T.isoformat(),"importance":.5}
        bad={"id":"bad","text":"我喜欢蛋糕","kind":"preference","tier":"core","source_at":T.isoformat()}
        self.assertGreater(weight(new,T),weight(old,T))
        rows=rank_v21("跑步",[old,new,bad],T)
        self.assertEqual([r['id'] for r in rows],["new","old"])
    def test_manual_secret_and_history_are_not_context(self):
        mid=self.w.propose(self.s,"sk-not-real-1234567",("manual:demo",))
        self.w.confirm(self.s,mid)
        self.assertTrue(self.w.list_memories(self.s)[0].sensitive)
        self.assertFalse(self.w.retrieve(self.s,"sk-not-real",at=T))
        self.send("记住：API key sk-fake-1234567890")
        self.assertFalse(any("sk-fake" in m.text for m in self.w.context_history(self.s)))
        self.send("API Key 是什么？",at=T+timedelta(minutes=1))
        self.assertTrue(any("API Key 是什么" in m.text for m in self.w.context_history(self.s)))
    def test_context_anchors_previous_day_and_preserves_current(self):
        current=Message("user","怎么样","now",created_at=(T+timedelta(days=1)).isoformat())
        prior=Message("user","明天要面试","prev",created_at=T.isoformat())
        turn=TurnContext(self.s,"t",self.c,current,history=(prior,))
        messages=assemble(turn,assess(current)).messages
        self.assertIn("历史消息 2026-12-22",messages[0]["content"])
        self.assertEqual(messages[-1]["content"],"怎么样")
    def test_mock_provider_sees_user_stated_plan_once(self):
        from test_v2_runtime import MockServer,Fixture
        from src.core.v2.provider import ModelConfig
        local=datetime.now().astimezone()
        self.send("明天要面试",at=local)
        with MockServer() as mock:
            tid,m=self.w.begin(self.s,"你还记得我的面试吗")
            cfg=ModelConfig(mock.base,"mock","",True)
            self.svc.respond(self.s,tid,m,config=cfg,demo=False)
            self.assertEqual(len(Fixture.received),1)
            system=Fixture.received[0][1]["messages"][0]["content"]
            self.assertIn("用户曾计划，结果未核实",system)
            self.assertIn("面试",system)
    def test_prepare_future_remains_unverified_until_confirmed(self):
        self.send("我明天准备面试")
        m=self.w.list_memories(self.s)[0]
        self.assertEqual(m.status,"unverified")
        self.assertFalse(self.event())
        self.w.confirm(self.s,m.id)
        self.assertEqual(self.event()[0]["event_state"],"open")
    def test_explicit_restate_superseded_preference(self):
        self.send("我喜欢咖啡",at=T)
        self.send("我不喜欢咖啡",at=T+timedelta(days=1))
        self.send("我喜欢咖啡",at=T+timedelta(days=2))
        self.assertEqual([r.text for r in self.w.retrieve(self.s,"咖啡",at=T+timedelta(days=2))],["我喜欢咖啡"])
        self.assertEqual(len(self.w.list_memories(self.s,include_superseded=True)),3)
    def test_old_relevant_fact_beyond_recent_window(self):
        import hashlib
        self.send("我喜欢星际观测",at=T)
        with self.w.connect() as db:
            rows=[]
            for i in range(2600):
                txt=f"虚构其他记录 {i}"
                rows.append((f"fixture-{i}",self.s.character_id,self.s.contact_id,txt,json.dumps([f"synthetic-{i}"]),"fact","user","confirmed",0,(T+timedelta(days=10)).isoformat(),(T+timedelta(days=10)).isoformat(),None,hashlib.sha256(txt.encode()).hexdigest()))
            db.executemany("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",rows)
        self.assertIn("我喜欢星际观测",[m.text for m in self.w.retrieve(self.s,"星际观测",at=T+timedelta(days=11))])
    def test_real_baseline_elliptic_preference_correction(self):
        self.send("记住：我喜欢喝桂花乌龙",at=T)
        self.send("不对，刚才说错了，我喜欢喝茉莉花茶，不喜欢桂花乌龙",at=T+timedelta(minutes=1))
        next_scope=self.w.new_conversation(self.c.character_id)
        tastes=self.w.retrieve(next_scope,"我之前跟你说过我喜欢喝什么吗",at=T+timedelta(minutes=2))
        self.assertEqual([e.text for e in tastes],["我喜欢喝茉莉花茶"])
        self.assertEqual([e.text for e in self.w.retrieve(next_scope,"我不喜欢喝什么",at=T)],["不喜欢桂花乌龙"])
        self.assertEqual([e.text for e in self.w.retrieve(next_scope,"桂花乌龙",at=T)],["不喜欢桂花乌龙"])
        current=Message("user","我喜欢喝什么","query",created_at=T.isoformat())
        system=assemble(TurnContext(next_scope,"turn",self.c,current,memories=tuple(tastes)),assess(current)).system
        self.assertIn('"偏好方向":"喜欢"',system)
        self.assertNotIn("桂花乌龙",system)
        recent=(Message("user","雨停了，我去买了杯热的","recent",created_at=T.isoformat()),)
        guess=self.w.retrieve(next_scope,"你猜我买的什么？",at=T,history=recent)
        self.assertEqual([m.text for m in guess],["我喜欢喝茉莉花茶"])
        self.assertTrue(any(e.status=="superseded" and e.text=="我喜欢喝桂花乌龙" for e in self.w.list_memories(self.s,include_superseded=True)))
        self.assertFalse(collect("我朋友喜欢茶，不喜欢咖啡",T.isoformat()))
        self.assertEqual(len(collect("我喜欢茶。不喜欢咖啡",T.isoformat())),1)
    def test_fix_legacy_remember_preference_stored_as_fact(self):
        self.send("记住：我喜欢喝桂花乌龙",at=T)
        old=self.w.list_memories(self.s)[0]
        with self.w.connect() as db:
            db.execute("UPDATE memories SET kind='fact' WHERE id=?",(old.id,))
            db.execute("DELETE FROM v2_fact_index WHERE memory_id=?",(old.id,))
        self.send("我不喜欢桂花乌龙",at=T+timedelta(minutes=1))
        self.assertEqual([m.text for m in self.w.retrieve(self.s,"桂花乌龙",at=T)],["我不喜欢桂花乌龙"])
    def test_user_project_literal_recall_and_privacy(self):
        words="其实我刚做完一个番茄钟软件，按钮全是我瞎选的颜色"
        self.send(words,at=T)
        other_convo=self.w.new_conversation(self.c.character_id)
        memories=self.w.retrieve(other_convo,"我那个软件最该改什么",at=T+timedelta(minutes=1))
        self.assertEqual([m.text for m in memories],[words])
        self.assertFalse(self.w.retrieve(self.w.new_conversation(self.c.character_id,"other"),"软件",at=T))
        self.assertFalse(collect("我朋友刚做完一个番茄钟软件",T.isoformat()))
        self.assertFalse(collect("我刚做完一个番茄钟软件，别保存",T.isoformat()))
    def test_holdout_dataset_frozen(self):
        p=Path(__file__).resolve().parents[1]/"eval/companion_v21/scenarios.json"
        import hashlib
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),"0d29a23494aa901e01240f23d7bee97f12899a34d8f4d413e604fda3ca3d48c4")
        cases=json.loads(p.read_text())["cases"]
        self.assertEqual(len(cases),100);self.assertEqual(len({x["id"] for x in cases}),100)
        self.assertEqual(sum(x["split"]=="holdout" for x in cases),30)
        self.assertTrue(all(x["real_model_result"] is None for x in cases))
    def test_no_candidate_on_ambiguous_and_multi_clause(self):
        self.assertFalse(collect("我可能明天会面试",T.isoformat()))
        self.assertFalse(collect("我今天不想吃咖啡",T.isoformat()))
        self.assertEqual(len(collect("我喜欢奶茶，我喜欢小说，我喜欢跑步，我喜欢咖啡",T.isoformat())),3)

if __name__=="__main__":unittest.main()
