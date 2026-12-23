"""Evaluate harness mechanics with synthetic provider; never real key or real calls."""
import io, unittest, contextlib
from unittest.mock import patch
from eval.companion_v21.run_live import run_interactive,run,CASES
from src.core.v2.provider import ModelConfig,OpenAICompatible

class LiveEvaluationTests(unittest.TestCase):
    def test_adaptive_budget_and_fictional_session(self):
        prompts=iter(["我喜欢喝茶",":new","你记得我喜欢什么吗","不应该再执行"])
        with patch.object(OpenAICompatible,"complete",return_value="喜欢喝茶啊。") as provider:
            with contextlib.redirect_stdout(io.StringIO()):
                report=run_interactive("",limit=2,config=ModelConfig("http://127.0.0.1:1","mock","",True),input_fn=lambda _:next(prompts))
        self.assertTrue(report["fictional_only"])
        self.assertEqual(report["turns_attempted"],2)
        self.assertEqual(report["requests_attempted"],2)
        self.assertEqual(provider.call_count,2)
        self.assertIsNone(report["human_quality_score"])
        self.assertEqual(len(report["cases"][0]["turns"]),2)
    def test_long_companion_scenario_is_bounded(self):
        sequence=dict(CASES)["long_companion"]
        self.assertEqual(len(sequence),15)
        with patch.object(OpenAICompatible,"complete",return_value="嗯，先听你说。"):
            with contextlib.redirect_stdout(io.StringIO()):
                report=run("",limit=3,config=ModelConfig("http://127.0.0.1:1","mock","",True),selected=["long_companion"])
        self.assertEqual(report["turns_attempted"],3)
        self.assertLessEqual(report["requests_attempted"],3)
        self.assertIsNone(report["human_quality_score"])
