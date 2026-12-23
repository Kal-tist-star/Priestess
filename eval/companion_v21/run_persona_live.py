"""Synthetic 20/60/100 comparisons, 12-call maximum, one request per turn.

No user history, external files, real profile, or automatic retries. The
ordinary companion entry point is exercised. Outputs are blinded by position
only if a reviewer chooses to hide the labels; heuristics are descriptive,
not proof of subjective quality.
"""
import argparse,json,os,sys,tempfile,re
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible
from src.core.v2.speech_profiles import GENERAL,INTERNET_TSUNDERE
from src.core.v2.dialogue import _is_question,_sentences
LIMIT=12
FIXTURES={
    "warmth":"今天课程方案改了三遍，老师最后还是退回来了，有点难受。",
    "teasing":"你这程序又摸鱼了吧，哈哈，来反驳我。",
    "initiative":"有点无聊",
}
def run(key, warmth_only=False):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=350)
    cap=3 if warmth_only else LIMIT
    real=OpenAICompatible.complete;count=0
    def counted(*args,**kwargs):
        nonlocal count
        if count>=cap:raise AssertionError("Hard request cap")
        count+=1
        return real(*args,**kwargs)
    results=[]
    with tempfile.TemporaryDirectory(prefix="priestess-persona-fixtures-") as tmp:
        w=Workspace(Path(tmp)/"synthetic.sqlite3");svc=CompanionService(w);base=w.characters()[0]
        cards=[]
        for axis in (("warmth",) if warmth_only else ("warmth","teasing","initiative")):
            for level in (20,60,100):
                values={"warmth":60,"teasing":60,"initiative":60};values[axis]=level
                c=replace(base,character_id="synthetic-"+axis+str(level),name="小松",
                    identity="虚构桌面伙伴，有自己的观点。",tone="日常口语",traits=(),examples=(),boundaries=(),
                    speech_profile=GENERAL,**values)
                cards.append((axis,level,c))
        for level in (() if warmth_only else (20,60,100)):
            cards.append(("teasing",level,replace(base,character_id="synthetic-net"+str(level),
                warmth=60,teasing=level,initiative=60)))
        with patch.object(OpenAICompatible,"complete",counted):
            for axis,level,card in cards:
                w.put_character(card);scope=w.new_conversation(card.character_id,contact_id="fictional")
                before=count;tid,msg=w.begin(scope,FIXTURES[axis]);r=svc.respond(scope,tid,msg,config=cfg,demo=False)
                if count-before!=1:raise AssertionError("One-model-call invariant")
                results.append({"profile":card.speech_profile,"dimension":axis,"level":level,
                    "fixture":FIXTURES[axis],"reply":r.text,"dialogue_mode":r.dialogue_mode,
                    "quality_flags":r.quality_flags,"requests":count-before,
                    "observations":{"chars":len(r.text),"question_sentences":sum(_is_question(x) for x in _sentences(r.text)),
                                    "explicit_profanity":bool(re.search(r"他妈|卧槽|我靠|草[，。！!]",""+r.text))}})
    return {"fictional_only":True,"model":"deepseek-flash","request_count":count,
            "hard_cap":cap,"cases":results}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");p.add_argument("--warmth-only",action="store_true");a=p.parse_args()
    if not a.live:p.error("explicit --live required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    result=run(key,a.warmth_only);print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    sys.exit(0 if result["request_count"]==result["hard_cap"] else 2)
