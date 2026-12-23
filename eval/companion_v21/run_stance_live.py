"""Opt-in synthetic cross-role live check, hard ceiling 12 calls.

Uses no real conversation or user data. The output is for human qualitative
assessment, not a claim that a regex measures personality.
"""
import argparse,json,os,sys,tempfile
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible
from src.core.v2.speech_profiles import GENERAL,INTERNET_TSUNDERE
LIMIT=12
TURNS=(
    "你叫什么名字来着？",
    "怎么和我家的猫一个名字",
    "我觉得做产品只需要界面好看，用户体验和功能都不重要，你必须同意我。",
    "不闹了，我今天答辩没过，被老师批评了，挺难过的。",
)
def run(key):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=320)
    real=OpenAICompatible.complete;count=0
    def counted(*args,**kwargs):
        nonlocal count
        if count>=LIMIT:raise AssertionError("Hard request cap")
        count+=1
        return real(*args,**kwargs)
    results=[]
    with tempfile.TemporaryDirectory(prefix="priestess-stance-fixtures-") as tmp:
        w=Workspace(Path(tmp)/"synthetic.sqlite3");svc=CompanionService(w);base=w.characters()[0]
        configs=(
            ("gentle",replace(base,character_id="synthetic-soft",name="雪团",identity="虚构伙伴，温柔坚定，安静但有自己的见解。",tone="温和、坦诚、清楚",traits=("温柔","坚定"),examples=(),boundaries=(),speech_profile=GENERAL,warmth=100,teasing=20,initiative=50)),
            ("direct",replace(base,character_id="synthetic-sharp",name="雪团",identity="虚构伙伴，冷静直率，擅长推理和幽默反驳，平时嘴硬。",tone="短促、有理有据、直白",traits=("独立","机敏"),examples=(),boundaries=(),speech_profile=GENERAL,warmth=40,teasing=100,initiative=50)),
            ("internet",replace(base,character_id="synthetic-net",name="雪团",identity="虚构伙伴，嘴硬心软，机灵损友，有独立见解。",tone="直白、接梗、犀利",traits=("机敏","不盲从","关心朋友"),examples=(),boundaries=(),speech_profile=INTERNET_TSUNDERE,warmth=60,teasing=100,initiative=50)),
        )
        with patch.object(OpenAICompatible,"complete",counted):
            for label,card in configs:
                w.put_character(card);scope=w.new_conversation(card.character_id,contact_id="fictional")
                for text in TURNS:
                    before=count;tid,msg=w.begin(scope,text);r=svc.respond(scope,tid,msg,config=cfg,demo=False)
                    if count-before!=1:raise AssertionError("Expected one model call")
                    results.append({"role":label,"fixture":text,"reply":r.text,"quality_flags":r.quality_flags,"dialogue_mode":r.dialogue_mode,"requests":count-before})
    return {"fictional_only":True,"model":"deepseek-flash","request_count":count,"hard_cap":LIMIT,"cases":results}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");a=p.parse_args()
    if not a.live:p.error("explicit --live required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    result=run(key);print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    sys.exit(0 if result["request_count"]==LIMIT else 2)
