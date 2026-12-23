import json,sqlite3,tempfile,threading,unittest,os,time
from pathlib import Path
from datetime import datetime,timedelta,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService,parse_reminder
from src.core.v2.domain import Scope,CharacterCard
from src.core.v2.provider import ModelConfig,OpenAICompatible,ProviderError,Cancelled
from src.core.v2.backup import export,restore
from src.core.v2.migration import import_legacy

class Fixture(BaseHTTPRequestHandler):
    received=[]
    def log_message(self,*_):pass
    def do_POST(self):
        d=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.received.append((self.path,d,self.headers.get("Authorization")))
        if self.path.startswith("/redirect"):
            self.send_response(307);self.send_header("Location","http://127.0.0.1:1/steal");self.end_headers();return
        if self.path.startswith("/error"):
            self.send_response(401);self.end_headers();self.wfile.write(b"PRIVATE secret");return
        if self.path.startswith("/json"):
            data=json.dumps({"choices":[{"message":{"content":"非流式回复"}}]},ensure_ascii=False).encode()
            self.send_response(200);self.send_header("Content-Type","application/json");self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data);return
        self.send_response(200);self.send_header("Content-Type","text/event-stream");self.end_headers()
        if self.path.startswith("/heartbeat"):
            try:
                for _ in range(40):
                    self.wfile.write(b": keepalive\n\n");self.wfile.flush();time.sleep(0.02)
            except (BrokenPipeError,ConnectionResetError):pass
            return
        for chunk in ("今天","发生什么了？"):
            data=json.dumps({"choices":[{"index":0,"delta":{"content":chunk}}]},ensure_ascii=False).encode()
            self.wfile.write(b"data: "+data+b"\n\n");self.wfile.flush()
        if not self.path.startswith("/partial"):self.wfile.write(b"data: [DONE]\n\n");self.wfile.flush()
class MockServer:
    def __enter__(self):
        Fixture.received.clear();self.server=ThreadingHTTPServer(("127.0.0.1",0),Fixture)
        self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
        self.base=f"http://127.0.0.1:{self.server.server_port}";return self
    def __exit__(self,*_):self.server.shutdown();self.server.server_close();self.t.join()

class ProviderTests(unittest.TestCase):
    def test_sse_single_request_and_json(self):
        with MockServer() as s:
            delta=[];config=ModelConfig(s.base+"/v1","mock","test-key",True)
            r=OpenAICompatible(config).complete([{"role":"user","content":"hello"}],"prompt",on_delta=delta.append)
            self.assertEqual(r,"今天发生什么了？");self.assertEqual(delta,["今天","发生什么了？"])
            self.assertEqual(len(Fixture.received),1);self.assertEqual(Fixture.received[0][2],"Bearer test-key")
            self.assertEqual(OpenAICompatible(ModelConfig(s.base+"/json","mock","",True)).complete([],""),"非流式回复")
    def test_heartbeat_does_not_extend_wait_indefinitely(self):
        with MockServer() as s:
            cfg=ModelConfig(s.base+"/heartbeat","mock","",True)
            started=time.monotonic()
            with self.assertRaisesRegex(ProviderError,"响应等待超时"):
                OpenAICompatible(cfg).complete([],"",timeout=1,max_wait=.1)
            self.assertLess(time.monotonic()-started,.8)
    def test_no_consent_no_request(self):
        with MockServer() as s:
            with self.assertRaises(ProviderError):OpenAICompatible(ModelConfig(s.base,"mock")).complete([],"")
            self.assertFalse(Fixture.received)
    def test_no_redirect_and_no_secret_error(self):
        with MockServer() as s:
            with self.assertRaises(ProviderError):OpenAICompatible(ModelConfig(s.base+"/redirect","mock","secret",True)).complete([],"")
            with self.assertRaises(ProviderError) as cm:OpenAICompatible(ModelConfig(s.base+"/error","mock","secret",True)).complete([],"")
            self.assertNotIn("secret",str(cm.exception));self.assertIn("401",str(cm.exception))
    def test_partial_rejected(self):
        with MockServer() as s:
            with self.assertRaises(ProviderError):OpenAICompatible(ModelConfig(s.base+"/partial","mock","",True)).complete([],"")
    def test_insecure_endpoint_cancel(self):
        with self.assertRaises(ValueError):ModelConfig("http://not-local.invalid/v1","mock").endpoint()
        with self.assertRaises(ValueError):ModelConfig("https://user:pass@example.invalid","mock").endpoint()
        with MockServer() as s:
            c=threading.Event();c.set()
            with self.assertRaises(Cancelled):OpenAICompatible(ModelConfig(s.base,"mock","",True)).complete([],"",cancel=c)
            self.assertFalse(Fixture.received)

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.w=Workspace(self.root/"companion.sqlite3");self.s=self.w.new_conversation(self.w.characters()[0].character_id);self.service=CompanionService(self.w)
    def chat(self,text,scope=None,**kw):
        scope=scope or self.s;tid,m=self.w.begin(scope,text);return self.service.respond(scope,tid,m,**kw)
    def test_first_role_create_persist(self):
        self.assertEqual(len(self.w.characters()),1)
        self.chat("今天有点累");m=self.w.messages(self.s);self.assertEqual(len(m),2)
        restored=Workspace(self.w.path);self.assertEqual(restored.messages(self.s),m)
        self.assertEqual(len(restored.characters()),1)
    def test_model_call_commit_actual_mock_http(self):
        with MockServer() as mock:
            cfg=ModelConfig(mock.base,"mock","",True)
            self.chat("今天有点累",config=cfg,demo=False)
            self.assertEqual(self.w.messages(self.s)[-1]["content"],"今天发生什么了？")
            self.assertEqual(len(Fixture.received),1)
            self.assertIn("今天有点累",Fixture.received[0][1]["messages"][-1]["content"])
            system=Fixture.received[0][1]["messages"][0]["content"]
            self.assertIn("角色专属表达",system)
            self.assertIn("禁止挖苦",system)
            self.assertEqual(system.count("原创表达示意"),1)
    def test_memory_updates_and_separation(self):
        self.chat("我喜欢咖啡");m=self.w.list_memories(self.s);self.assertEqual(m[0].status,"confirmed")
        r=self.w.graph(self.s)["revision"];b=self.w.create_character("另一个角色");sb=self.w.new_conversation(b.character_id)
        self.assertFalse(self.w.retrieve(sb,"咖啡"));self.assertEqual(len(self.w.graph(sb)["nodes"]),1)
        self.chat("我不喜欢咖啡");mr=self.w.list_memories(self.s,include_superseded=True)
        self.assertEqual({x.status for x in mr},{"confirmed","superseded"})
        self.assertGreater(self.w.graph(self.s)["revision"],r)
        self.assertNotIn("我喜欢咖啡",[x.text for x in self.w.retrieve(self.s,"咖啡")])
        current=next(x for x in mr if x.status=="confirmed")
        self.w.forget(self.s,current.id)
        self.assertFalse(self.w.retrieve(self.s,"咖啡"))
        h=self.w.context_history(self.s)
        self.assertFalse(any("咖啡" in x.text for x in h))
    def test_unverified_and_sensitive_stay_out_of_retrieval(self):
        self.chat("记住：可能以后去北京")
        e=self.w.list_memories(self.s)[0]
        self.assertEqual(e.status,"unverified");self.assertFalse(self.w.retrieve(self.s,"北京"))
        self.chat("记住：我的密码是测试数据")
        self.assertTrue(any(m.sensitive for m in self.w.list_memories(self.s)))
    def test_cross_conversation_schedule(self):
        other=self.w.new_conversation(self.s.character_id)
        tid,m=self.w.begin(self.s,"1分钟后提醒我喝水");r=self.service.respond(self.s,tid,m)
        self.assertIn("喝水",r.text)
        at=datetime.now().astimezone()+timedelta(minutes=2)
        self.assertIsNone(self.service.proactive_tick(other,at=at))
        self.assertIsNotNone(self.service.proactive_tick(self.s,at=at))
        self.assertIsNone(self.service.proactive_tick(self.s,at=at))
        self.assertIn("喝水",self.w.messages(self.s)[-1]["content"]);self.assertFalse(self.w.messages(other))
    def test_cancel_and_provider_error_no_reply(self):
        tid,m=self.w.begin(self.s,"你好");cancel=threading.Event();cancel.set()
        with self.assertRaises(Cancelled):self.service.respond(self.s,tid,m,cancel=cancel)
        self.assertEqual(len(self.w.messages(self.s)),1)
        with MockServer() as mock:
            with self.assertRaises(ProviderError):self.chat("第二条",config=ModelConfig(mock.base+"/partial","mock","",True),demo=False)
        self.assertFalse(any(m["role"]=="assistant" for m in self.w.messages(self.s)))
    def test_backup_roundtrip_no_replace(self):
        self.chat("记住：我喜欢读书")
        p=self.root/"backup.p2backup";export(self.w,p,"test-password")
        with self.assertRaises(ValueError):restore(p,self.root/"bad.sqlite3","wrong-password")
        new=self.root/"new"/"companion.sqlite3";restore(p,new,"test-password")
        w=Workspace(new);self.assertEqual(w.messages(self.s),self.w.messages(self.s))
        with self.assertRaises(FileExistsError):restore(p,new,"test-password")
    def test_demo_new_role_not_same_identity(self):
        b=self.w.create_character("普瑞赛斯");self.assertNotEqual(b.character_id,self.s.character_id)
        self.w.archive_character(b.character_id);self.assertEqual(len(self.w.characters()),1)
    def test_legacy_safe_import(self):
        p=self.root/"legacy.db";db=sqlite3.connect(p)
        db.executescript("""CREATE TABLE sessions(id TEXT,title TEXT,persona_id TEXT,created_at TEXT,updated_at TEXT,metadata TEXT);
        CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,timestamp TEXT,metadata TEXT);
        CREATE TABLE memories(id INT,persona_id TEXT,owner_id TEXT,user_msg TEXT,kind TEXT,sensitivity INT,proactive_use TEXT,timestamp TEXT);
        CREATE TABLE memory_feedback(persona TEXT, session_id TEXT);""")
        db.executemany("INSERT INTO sessions VALUES(?,?,?,?,?,?)",[("1","old","已导入角色","2026","2026","{}"),("2","other","不导入","2026","2026",'{"contact_id":"qq:other"}'),("3","forgotten","已遗忘角色","2026","2026","{}")])
        db.executemany("INSERT INTO messages VALUES(?,?,?,?,?,?)",[(1,"1","user","合成测试原话","2026","{}"),(2,"2","user","外部联系人秘密","2026","{}"),(3,"3","user","已遗忘内容","2026","{}")])
        db.execute("INSERT INTO memory_feedback VALUES('已遗忘角色','3')")
        db.execute("INSERT INTO memories VALUES(1,'已导入角色','owner:已导入角色','测试旧记忆','utterance',0,'yes','2026')")
        db.commit();db.close();before=p.read_bytes()
        r=import_legacy(self.w,p)
        self.assertEqual(r["characters"],1);self.assertEqual(r["messages"],1);self.assertEqual(r["skipped_sessions"],2);self.assertEqual(r["unverified_memories"],1)
        self.assertEqual(p.read_bytes(),before)
        with self.assertRaises(ValueError):import_legacy(self.w,p)
    def test_role_archive_restore_and_delete(self):
        b=self.w.create_character("测试");bs=self.w.new_conversation(b.character_id)
        self.chat("我喜欢紫色",scope=bs)
        self.w.archive_character(b.character_id);self.assertEqual(len(self.w.archived()),1)
        self.w.restore_character(b.character_id);self.assertEqual(len(self.w.characters()),2)
        self.w.delete_character(b.character_id)
        self.assertEqual(len(self.w.characters()),1)
        with self.assertRaises(KeyError):self.w.scope(bs.conversation_id)
        with self.w.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM memories WHERE character_id=?",(b.character_id,)).fetchone()[0],0)
    def test_bounded_semantic_hybrid_scopes(self):
        from src.core.v2.retrieval import rank
        rows=[{"id":"1","character_id":"a","contact_id":"owner","text":"我喜欢骑自行车","kind":"preference"},
              {"id":"2","character_id":"a","contact_id":"owner","text":"我喜欢咖啡","kind":"preference"}]
        class Fake:
            def rank(self,q,r):return {"1":0.91,"2":0.21,"outside":1.0}
        self.assertEqual(rank("我喜欢的运动是什么",rows,1,Fake())[0]["id"],"1")
        self.assertNotIn("outside",[r["id"] for r in rank("运动",rows,5,Fake())])
    def test_memory_of_role_state_is_simulated(self):
        self.w.refresh_simulated_life(self.s.character_id,datetime(2026,12,23,10,tzinfo=timezone.utc))
        self.assertIn("模拟",self.w.state(self.s)["activity"])
    def test_refuse_unrelated_database(self):
        p=self.root/"old.sqlite3";con=sqlite3.connect(p);con.execute("CREATE TABLE old_data (value TEXT)");con.commit();con.close()
        before=p.read_bytes()
        with self.assertRaises(ValueError):Workspace(p)
        self.assertEqual(p.read_bytes(),before)
    def test_api_key_not_persisted(self):
        with self.assertRaises(ValueError):self.w.set_option("api_key","secret")
    def test_forgotten_reminder_cancelled_by_source(self):
        self.chat("记住：我的计划是写代码")
        m=self.w.list_memories(self.s)[0]
        from src.core.v2.proactive import Scheduler,Policy
        at=datetime.now().astimezone()
        sched=Scheduler(self.w)
        sched.schedule(self.s,"followup","写代码",m.source_ids[0],at,at+timedelta(hours=1))
        self.w.forget(self.s,m.id)
        self.assertIsNone(sched.claim(self.s,Policy(enabled=True,quiet_start=0,quiet_end=0),at))
    def test_reminder_ambiguous(self):
        self.assertEqual(parse_reminder("明天8点提醒我",datetime.now().astimezone())[0],"clarify")
        self.assertEqual(parse_reminder("明天下午3点提醒我",datetime.now().astimezone())[0],"schedule")

if __name__=="__main__":unittest.main()
