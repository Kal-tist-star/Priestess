import unittest
from dataclasses import replace
from src.core.v2.voice_examples import short_bubbles,illustration,select
from src.core.v2.speech_profiles import INTERNET_TSUNDERE,SHUANGLI_TONE
from src.core.v2.domain import CharacterCard,Message,Scope,TurnContext,Evidence
from src.core.v2.context import assemble,MAX_SYSTEM_CHARS
from src.core.v2.appraisal import assess
from src.core.v2.dialogue import decide,refine

class VoiceRetrievalTests(unittest.TestCase):
    def turn(self,text,history=(),memories=(),teasing=85,profile=INTERNET_TSUNDERE):
        card=CharacterCard("c","霜璃",tone=SHUANGLI_TONE,teasing=teasing,speech_profile=profile)
        t=TurnContext(Scope("c","owner","conv"),"turn",card,Message("user",text,"u"),history=history,memories=memories)
        a=refine(t,assess(t.current,t.history))
        return t,a,decide(t,a)
    def test_scene_example_is_not_dialogue_or_memory(self):
        t,a,d=self.turn("我买了杯奶茶")
        sample=select(t,a,d)
        self.assertIsNotNone(sample);self.assertEqual(sample.kind,"chat")
        p=assemble(t,a,decision=d)
        self.assertIn(sample.reply,p.system);self.assertEqual(p.evidence_ids,())
        self.assertEqual(p.messages,({"role":"user","content":t.current.text},))
    def test_no_repeat_of_old_joke(self):
        t,a,d=self.turn("我买了杯奶茶")
        e=select(t,a,d)
        t,a,d=self.turn("又买了杯奶茶",history=(Message("assistant",e.reply,"old"),))
        self.assertIsNone(select(t,a,d))
        self.assertEqual(illustration(t,a,d,"例：旧对话 → "+e.reply),"")
    def test_distress_and_technical_do_not_use_banter_examples(self):
        t,a,d=self.turn("我答辩没过，今天真难过")
        e=select(t,a,d)
        self.assertTrue(e is None or e.kind=="care")
        t,a,d=self.turn("请帮我写 Python 代码")
        self.assertIsNone(select(t,a,d))
    def test_custom_profile_has_no_injected_example(self):
        t,a,d=self.turn("今天下雨了",profile="general")
        self.assertNotIn("原创表达示意",assemble(t,a,decision=d).system)
    def test_evidence_priority_and_budget(self):
        es=tuple(Evidence(str(i),"c","owner","我喜欢"+("花草"*90)+str(i),("source"+str(i),),"confirmed",kind="preference") for i in range(5))
        t,a,d=self.turn("今天花草长得不错",memories=es)
        p=assemble(t,a,decision=d)
        self.assertGreaterEqual(len(p.evidence_ids),1);self.assertLessEqual(len(p.system),MAX_SYSTEM_CHARS)
        self.assertIn("日常语感",p.system)
    def test_initiative_is_independent_and_examples_do_not_answer_same_words(self):
        t,a,d=self.turn("话题你来挑",history=(Message("assistant","刚才那个面包好吃","old"),))
        self.assertEqual(d.category,"initiative")
        self.assertEqual(d.question_limit,0)
        self.assertIn("全新话题",assemble(t,a,decision=d).system)
        self.assertIsNone(select(t,a,d))
        self.assertNotIn("原创表达示意",assemble(t,a,decision=d).system)
        t,a,d=self.turn("你倒是说实话，别总顺着我")
        self.assertEqual(d.category,"opinion");self.assertEqual(d.question_limit,0)
        t,a,d=self.turn("我朋友说我作品挺一般，感觉有点沮丧")
        self.assertEqual(a.mode,"gentle_check")
        t,a,d=self.turn("别给建议了，陪我说两句就好")
        self.assertEqual(a.mode,"listen")
        t,a,d=self.turn("这家店的汤碗大得像脸盆，刚买了")
        self.assertIsNone(select(t,a,d))
    def test_bubbles_are_lossless_and_only_explicit_independent_paragraphs(self):
        s="你还真行\n这回有点东西"
        self.assertEqual(short_bubbles(s),(s,))
        self.assertEqual(short_bubbles("行\n\n够了"),("行\n\n够了",))
        s="这个想法有点意思。\n\n另外还有件事值得琢磨。"
        self.assertEqual("\n\n".join(short_bubbles(s)),s)
        self.assertEqual(len(short_bubbles(s)),2)
        for text in ("1. 第一项\n2. 第二项","词：解释\n另一个词：解释","```\ncode\n```","“你好”\n“再见”"):
            self.assertEqual(short_bubbles(text),(text,))

if __name__=="__main__":unittest.main()
