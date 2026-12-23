"""P3: local calendar facts, opt-in, cancellation, provenance and restart."""
import json, os, tempfile, unittest
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.proactive import Scheduler, Policy
from src.core.v2.event_followups import KIND,reconcile,reconcile_all,projection,cancel,window

class P3(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.w=Workspace(Path(self.tmp.name)/"p3.sqlite3")
        self.c=self.w.characters()[0];self.s=self.w.new_conversation(self.c.character_id)
        self.svc=CompanionService(self.w)
        self.now=datetime.now().astimezone().replace(hour=10,minute=0,second=0,microsecond=0)
        self.due=self.now+timedelta(days=2)
    def send(self,text,scope=None,at=None):
        scope=scope or self.s;at=at or self.now
        tid,msg=self.w.begin(scope,text)
        with self.w.connect() as db:db.execute("UPDATE v2_messages SET created_at=? WHERE id=?",(at.isoformat(),msg.source_id))
        return self.svc.respond(scope,tid,replace(msg,created_at=at.isoformat()),demo=True)
    def plan(self):
        self.send("明天要去面试")
        return next(m for m in self.w.list_memories(self.s) if m.event_state=="open")
    def state(self,mid,scope=None):
        return projection(self.w,scope or self.s).get(mid,{}).get("state")
    def enable(self):self.w.set_option("proactive",True)
    def test_model_assisted_proactive_is_separately_opt_in_and_bounded(self):
        from src.core.v2.provider import ModelConfig,OpenAICompatible,ProviderError
        cfg=ModelConfig("https://example.invalid/v1","test","synthetic",True)
        self.enable()
        sched=self.svc.scheduler
        eid=sched.schedule(self.s,"greeting","今天的日常问候","fixture-1",self.now,self.now+timedelta(hours=10))
        with patch.object(OpenAICompatible,"complete",return_value="过来打个招呼，今天有什么好玩的没？") as call:
            self.assertIsNone(self.svc.proactive_tick(self.s,at=self.now,user_typing=True,config=cfg))
            call.assert_not_called()
            self.assertIn("打个招呼",self.svc.proactive_tick(self.s,at=self.now,config=cfg))
            call.assert_called_once()
            args=call.call_args.args;self.assertNotIn("synthetic",str(args))
            self.assertIn("一对一私聊",args[1])
            self.assertEqual(call.call_args.kwargs["max_wait"],12)
            self.assertIsNone(self.svc.proactive_tick(self.s,at=self.now+timedelta(minutes=1),config=cfg))
        other=sched.schedule(self.s,"greeting","今天的日常问候","fixture-2",self.now,self.now+timedelta(hours=10))
        with patch.object(OpenAICompatible,"complete",side_effect=ProviderError("synthetic failure")) as call:
            self.assertIsNotNone(self.svc.proactive_tick(self.s,at=self.now+timedelta(hours=4),config=cfg));call.assert_called_once()
        with self.w.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM v21_proactive_model_budget").fetchone()[0],2)
        sched.schedule(self.s,"greeting","今天的日常问候","fixture-3",self.now,self.now+timedelta(hours=11))
        with patch.object(OpenAICompatible,"complete") as call:
            self.assertIsNone(self.svc.proactive_tick(self.s,at=self.now+timedelta(hours=8),config=cfg));call.assert_not_called()

    def test_cancellation_at_database_commit_disallows_delayed_proactive(self):
        from threading import Event
        from src.core.v2.provider import ModelConfig,OpenAICompatible
        self.enable();flag=Event()
        cfg=ModelConfig("https://example.invalid/v1","test","synthetic",True)
        eid=self.svc.scheduler.schedule(self.s,"greeting","今天的日常问候","cancel-race",self.now,self.now+timedelta(hours=1))
        real=self.w.append_proactive
        def race(*args,**kwargs):
            flag.set()
            return real(*args,**kwargs)
        with patch.object(OpenAICompatible,"complete",return_value="路过打个招呼。"),patch.object(self.w,"append_proactive",side_effect=race):
            self.assertIsNone(self.svc.proactive_tick(self.s,at=self.now,config=cfg,cancel=flag))
        self.assertFalse(self.w.messages(self.s))
        with self.w.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM proactive_events WHERE id=?",(eid,)).fetchone()[0],"unknown")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM v21_proactive_model_budget").fetchone()[0],1)
    def test_proactive_no_model_for_explicit_reminder_or_local_default(self):
        from src.core.v2.provider import ModelConfig,OpenAICompatible
        cfg=ModelConfig("https://example.invalid/v1","test","synthetic",True)
        self.enable()
        sch=self.svc.scheduler
        sch.schedule(self.s,"appointment","测试约定","fixture-reminder",self.now,self.now+timedelta(hours=1),explicit=True)
        with patch.object(OpenAICompatible,"complete") as call:
            self.assertIn("测试约定",self.svc.proactive_tick(self.s,at=self.now,config=cfg))
            sch.schedule(self.s,"greeting","今天的日常问候","fixture-local",self.now,self.now+timedelta(hours=1))
            self.assertIsNotNone(self.svc.proactive_tick(self.s,at=self.now))
            call.assert_not_called()

    def test_default_off_then_optin(self):
        m=self.plan();self.assertIsNone(self.state(m.id));self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
        self.enable()
        self.assertIn("面试",self.svc.proactive_tick(self.s,at=self.due))
        self.assertEqual(self.state(m.id),"delivered")
        messages=self.w.messages(self.s);meta=json.loads(messages[-1]["metadata"])
        self.assertEqual(meta["memory_source_id"],m.id)
        self.assertEqual(len(self.w.memory_source_messages(self.s,m.id)),1)
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(hours=5)))
    def test_no_early_followup_and_quiet_typing(self):
        self.enable();m=self.plan()
        self.assertEqual(self.state(m.id),"pending")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due-timedelta(minutes=1)))
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due,user_typing=True))
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due.replace(hour=23)))
        self.assertIsNotNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(days=1)))
    def test_pause_resume_no_fee(self):
        self.enable();m=self.plan()
        self.w.set_option("proactive",False)
        with patch("src.core.v2.runtime.OpenAICompatible.complete",side_effect=AssertionError("network")):
            self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
            self.enable();self.assertIsNotNone(self.svc.proactive_tick(self.s,at=self.due))
    def test_expiry_and_restart(self):
        self.enable();m=self.plan()
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(days=2)))
        self.assertEqual(self.state(m.id),"expired")
        self.w=Workspace(self.w.path);self.svc=CompanionService(self.w)
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(days=3)))
    def test_crash_queued_not_replayed(self):
        self.enable();m=self.plan();self.assertIsNotNone(self.svc.scheduler.claim(self.s,Policy(enabled=True),self.due))
        self.w=Workspace(self.w.path);self.svc=CompanionService(self.w)
        self.assertEqual(self.state(m.id),"unknown")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(hours=4)))
    def test_resolution_cancel_and_reschedule(self):
        self.enable();m=self.plan();self.send("面试改到后天")
        old=m;new=next(x for x in self.w.list_memories(self.s) if x.event_state=="open")
        self.assertEqual(self.state(old.id),"cancelled");self.assertEqual(self.state(new.id),"pending")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
        self.send("面试通过了")
        self.assertEqual(self.state(new.id),"cancelled");self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due+timedelta(days=1)))
    def test_explicit_cancellation_does_not_cancel_other_roles(self):
        self.enable();m=self.plan();other=self.w.create_character("另一个")
        bs=self.w.new_conversation(other.character_id);self.send("明天要去面试",bs)
        foreign=self.w.list_memories(bs)[0]
        self.send("面试取消了")
        self.assertEqual(self.state(m.id),"cancelled");self.assertEqual(self.state(foreign.id,bs),"pending")
        self.assertFalse(cancel(self.w,self.s,foreign.id))
    def test_undo_while_disabled_is_durable(self):
        m=self.plan()
        self.assertTrue(cancel(self.w,self.s,m.id));self.enable()
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due));self.assertEqual(self.state(m.id),"cancelled")
    def test_refusal_persisted_atomically_and_explicit_reminder_untouched(self):
        m=self.plan()
        self.send("1分钟后提醒我喝水")
        self.send("面试别再问了")
        self.enable();self.assertEqual(self.state(m.id),"cancelled")
        with self.w.connect() as db:
            self.assertEqual(db.execute("SELECT state FROM proactive_events WHERE kind='appointment'").fetchone()[0],"pending")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
    def test_named_refusal_in_new_conversation(self):
        self.enable();m=self.plan();other=self.w.new_conversation(self.c.character_id)
        self.send("以后不要回访面试",other)
        self.assertEqual(self.state(m.id),"cancelled")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
        self.send("面试改到后天",other)
        updated=next(x for x in self.w.list_memories(self.s) if x.event_state=="open")
        self.assertIsNone(self.state(updated.id))
        self.assertIsNone(self.svc.proactive_tick(other,at=self.due+timedelta(days=1)))
    def test_no_proposals_from_failed_or_unverified_turns(self):
        self.enable();self.send("我明天准备面试")
        self.assertFalse(projection(self.w,self.s))
        tid,msg=self.w.begin(self.s,"明天要答辩");self.w.fail(self.s,tid,"failed")
        self.assertFalse(reconcile(self.w,self.s,self.now))
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
    def test_forget_after_claim_blocks_append(self):
        self.enable();m=self.plan();e=self.svc.scheduler.claim(self.s,Policy(enabled=True),self.due)
        self.w.forget(self.s,m.id)
        self.assertFalse(self.w.append_proactive(self.s,e["id"],"迟到的内容",at=self.due))
        self.assertFalse(projection(self.w,self.s))
    def test_forget_delivered_followup_redacts_projection_and_context(self):
        self.enable();m=self.plan();self.svc.proactive_tick(self.s,at=self.due)
        self.assertTrue(any("后来怎么样" in x.text for x in self.w.context_history(self.s)))
        self.w.forget(self.s,m.id)
        self.assertFalse(any("后来怎么样" in x.text for x in self.w.context_history(self.s)))
        self.assertFalse(any("后来怎么样" in x["text"] for x in self.w.observatory_archive(self.s)))
    def test_cross_conversation_delivery_origin_and_cap(self):
        self.enable();m=self.plan()
        other=self.w.new_conversation(self.c.character_id)
        self.assertIsNone(self.svc.proactive_tick(other,at=self.due))
        self.assertEqual(self.state(m.id),"pending")
        self.assertIn("面试",self.svc.proactive_tick(self.s,at=self.due))
        other_role=self.w.create_character("第二个")
        bs=self.w.new_conversation(other_role.character_id)
        self.w.set_option("daily_limit",1)
        self.svc.scheduler.schedule(bs,"greeting","问候","dummy",self.due,self.due+timedelta(days=1))
        self.assertIsNone(self.svc.proactive_tick(bs,at=self.due+timedelta(hours=4)))
    def test_optin_discovers_inactive_roles(self):
        m=self.plan();other=self.w.create_character("其他角色");bs=self.w.new_conversation(other.character_id)
        self.send("明天要答辩",bs);bm=self.w.list_memories(bs)[0]
        self.assertIsNone(self.state(m.id));self.assertIsNone(self.state(bm.id,bs))
        self.enable();self.assertEqual(reconcile_all(self.w,self.now),2)
        self.assertEqual(self.state(m.id),"pending");self.assertEqual(self.state(bm.id,bs),"pending")
        self.assertEqual(reconcile_all(self.w,self.now),0)
    def test_generic_greeting_yields_to_due_memory(self):
        self.enable();m=self.plan();other=self.w.new_conversation(self.c.character_id)
        self.svc.scheduler.schedule(other,"greeting","问候","dummy",self.due,self.due+timedelta(days=1))
        self.assertIsNone(self.svc.proactive_tick(other,at=self.due))
        self.assertIn("面试",self.svc.proactive_tick(self.s,at=self.due))
    def test_backup_restore_keeps_cancelled_or_delivered_state(self):
        from src.core.v2.backup import export,restore
        self.enable();m=self.plan();self.assertTrue(cancel(self.w,self.s,m.id))
        backup=Path(self.tmp.name)/"p3.p2backup";export(self.w,backup,"fictional-password")
        restored=restore(backup,Path(self.tmp.name)/"restored"/"companion.sqlite3","fictional-password")
        self.w=Workspace(restored);self.svc=CompanionService(self.w)
        self.assertEqual(self.state(m.id),"cancelled")
        self.assertIsNone(self.svc.proactive_tick(self.s,at=self.due))
    def test_contact_isolation_and_last_recalled_context(self):
        self.enable();m=self.plan();self.send("我喜欢咖啡");self.send("记得我喜欢什么吗")
        before=self.w.latest_context_evidence(self.s);self.assertTrue(before)
        other=self.w.new_conversation(self.c.character_id,"different-contact")
        self.assertFalse(projection(self.w,other));self.assertFalse(cancel(self.w,other,m.id))
        self.assertIsNone(self.svc.proactive_tick(other,at=self.due))
        self.assertIsNotNone(self.svc.proactive_tick(self.s,at=self.due))
        self.assertEqual(before,self.w.latest_context_evidence(self.s))
    def test_valid_source_rechecked(self):
        self.enable();m=self.plan();e=self.svc.scheduler.claim(self.s,Policy(enabled=True),self.due)
        with self.w.connect() as db:db.execute("UPDATE v21_memory_meta SET event_state='resolved' WHERE memory_id=?",(m.id,))
        self.assertFalse(self.w.append_proactive(self.s,e["id"],"不应发送",at=self.due))
        self.assertEqual(self.state(m.id),"cancelled")
    def test_unrelated_correction_or_refusal_does_not_cancel_other_conversation(self):
        self.enable();m=self.plan();other=self.w.new_conversation(self.c.character_id)
        self.send("别再问了",other)
        self.assertEqual(self.state(m.id),"pending")


# Native Qt controls, not a browser facsimile.
try:
    os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
    from PyQt6.QtWidgets import QApplication,QComboBox,QPushButton,QTextEdit,QListWidget
    from PyQt6.QtCore import QTimer
    from src.gui.v2_window import V2Window
    from src.gui.v2_galaxy import GalaxyCanvas,memory_group
except ImportError:QApplication=None

@unittest.skipUnless(QApplication is not None,"PyQt6 unavailable")
class P3Qt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
    def test_real_modal_filters_and_cancel_from_star(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"q.sqlite3")
            c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);w.set_option("proactive",True)
            tid,msg=w.begin(s,"明天要去面试");svc.respond(s,tid,msg,demo=True)
            m=w.list_memories(s)[0];self.assertEqual(memory_group(m),"plan")
            self.assertEqual(projection(w,s)[m.id]["state"],"pending")
            gui=V2Window(w,Path(__file__).resolve().parents[1]/"assets/v2");gui.show()
            self.app.processEvents();gui.reload_roles(s.character_id);gui.load_convs(s.character_id,s.conversation_id)
            errors=[]
            def check():
                d=self.app.activeModalWidget()
                try:
                    self.assertIsNotNone(d)
                    canvas=d.findChild(GalaxyCanvas)
                    self.assertIn(m.id,canvas.followups)
                    kinds=d.findChild(QComboBox,"galaxyKind");kinds.setCurrentIndex(kinds.findData("plan"))
                    status=d.findChild(QComboBox,"galaxyStatus");status.setCurrentIndex(status.findData("followup_pending"))
                    self.app.processEvents();self.assertEqual([x.id for x in canvas.records],[m.id])
                    cancel_btn=d.findChild(QPushButton,"galaxyCancelFollowup")
                    self.assertTrue(cancel_btn.isEnabled())
                    cancel_btn.click();self.app.processEvents()
                    self.assertEqual(projection(w,s)[m.id]["state"],"cancelled");self.assertFalse(canvas.followups);self.assertFalse(canvas.records)
                    status.setCurrentIndex(status.findData("followup_closed"));self.app.processEvents()
                    self.assertEqual([x.id for x in canvas.records],[m.id]);self.assertFalse(cancel_btn.isEnabled())
                    self.assertIn("已撤销",d.findChild(QTextEdit).toPlainText())
                except Exception as exc:errors.append(exc)
                finally:
                    if d:d.reject()
            QTimer.singleShot(100,check);gui.expand_graph();gui.close()
            if errors:raise errors[0]

class P3State(unittest.TestCase):
    def test_simulated_mood_follows_clock_and_preserves_recent_interaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"state.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            at=datetime.now().astimezone().replace(hour=14,minute=0,second=0,microsecond=0)
            with w.connect() as db:
                db.execute("UPDATE character_state SET activity='陪你聊天',mood='关心',updated_at=? WHERE character_id=?",((at-timedelta(minutes=5)).isoformat(),c.character_id))
            self.assertFalse(w.refresh_simulated_life(c.character_id,at=at))
            self.assertTrue(w.refresh_simulated_life(c.character_id,at=at+timedelta(minutes=31)))
            self.assertEqual(w.state(s)["mood"],"专注")
            self.assertFalse(w.refresh_simulated_life(c.character_id,at=at+timedelta(minutes=32)))
            self.assertTrue(w.refresh_simulated_life(c.character_id,at=at.replace(hour=23)))
            self.assertEqual(w.state(s)["mood"],"困倦")

if __name__=="__main__":unittest.main()
