import tempfile, unittest, json
from pathlib import Path
from unittest.mock import patch
from src.core.v2.cognition import ReplyTail, split_reply, candidate, MARKER
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig
class Cognition(unittest.TestCase):
    def test_stream_boundary_every_character(self):
        chunks=[];tail=ReplyTail(chunks.append)
        full="好家伙\n行啊"+MARKER+'{"memory":"我每周三练陶艺"}'
        for x in full:tail.feed(x)
        tail.finish()
        self.assertEqual("".join(chunks),"好家伙\n行啊")
        self.assertEqual(split_reply(full),("好家伙\n行啊","我每周三练陶艺"))
    def test_metadata_invalid_or_extra_ignored(self):
        for x in ['{','{"memory":"x","action":"delete"}','{"memory":1}',' '*801]:
            self.assertEqual(split_reply("好了"+MARKER+x),("好了",""))
    def test_only_literal_complete_user_sentence(self):
        self.assertIsNotNone(candidate("我每周三练陶艺","我每周三练陶艺"))
        for text in ["我朋友每周三练陶艺","我每周三练陶艺吗？","我每周三练陶艺，不要保存","我可能每周三练陶艺","我每周三不练陶艺","我说过：我每周三练陶艺","我每周三练陶艺但实际上不是"]:
            self.assertIsNone(candidate(text,"我每周三练陶艺"),text)
    def test_actual_runtime_proposal_scope_and_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"v.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);calls=[];preview=[]
            def complete(*args,**kwargs):
                calls.append(args);raw="行啊，陶艺还挺有意思"+MARKER+'{"memory":"我在社区学陶艺"}'
                for char in raw:kwargs["on_delta"](char)
                return raw
            with patch("src.core.v2.runtime.OpenAICompatible.complete",complete):
                tid,msg=w.begin(s,"我在社区学陶艺")
                r=svc.respond(s,tid,msg,config=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True),demo=False,on_preview=preview.append)
            self.assertEqual(len(calls),1)
            self.assertEqual(r.text,"行啊，陶艺还挺有意思")
            self.assertEqual("".join(preview),r.text)
            self.assertEqual([x.status for x in w.list_memories(s)],["unverified"])
            self.assertEqual(w.retrieve(s,"陶艺"),[])
            self.assertEqual(w.list_memories(w.new_conversation(c.character_id,"other")),[])
            self.assertNotIn(MARKER,w.messages(s)[-1]["content"])
            w.complete_post(s,tid);self.assertEqual(len(w.list_memories(s)),1)
    def test_non_metadata_keeps_normal_text(self):
        parts=[];p=ReplyTail(parts.append);p.feed("你好\n");p.finish()
        self.assertEqual("".join(parts),"你好\n")
    def test_explicit_boundary_and_new_topic_drops_old_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"v.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w);calls=[]
            def complete(_self,messages,system,**kwargs):
                calls.append((messages,system))
                return "下雨了，记得带伞。"
            cfg=ModelConfig("https://api.deepseek.com","deepseek-flash","dummy",True)
            with patch("src.core.v2.runtime.OpenAICompatible.complete",complete):
                for text in ["我今天方案被退回","别安慰我了，陪我说两句就好","算了，不聊这个了，今天下雨了","雨还挺大的"]:
                    tid,msg=w.begin(s,text);svc.respond(s,tid,msg,config=cfg,demo=False)
            self.assertEqual(len(calls),3)
            for messages,system in calls[1:]:
                self.assertNotIn("退回",str(messages))
                self.assertNotIn("退回",system)
            self.assertIn("不劝了",w.messages(s)[3]["content"])
    def test_literal_weekly_routine_recalled_across_conversations(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"v.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id)
            svc=CompanionService(w)
            tid,msg=w.begin(s,"我每周三晚上练陶艺");svc.respond(s,tid,msg,demo=True)
            s2=w.new_conversation(c.character_id)
            self.assertEqual([m.text for m in w.retrieve(s2,"我周三有什么活动吗")],["我每周三晚上练陶艺"])

    def test_routine_correction(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp)/"v.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id);svc=CompanionService(w)
            for text in ["我每周三晚上练陶艺","我现在每周三晚上不练陶艺了"]:
                tid,msg=w.begin(s,text);svc.respond(s,tid,msg,demo=True)
            self.assertEqual([m.text for m in w.retrieve(s,"我周三练陶艺吗")],["我现在每周三晚上不练陶艺了"])
