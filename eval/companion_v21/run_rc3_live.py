"""Opt-in synthetic RC3 conversation checks; no personal history; at most 6 model requests."""
import argparse,json,os,sys,tempfile
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible
from src.core.v2.appraisal import assess
from src.core.v2.orchestrator import TurnResult

def run(key):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=350)
    count=0;real=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal count
        if count>=6:raise AssertionError("hard call cap")
        count+=1
        return real(*args,**kwargs)
    results=[]
    with tempfile.TemporaryDirectory(prefix="priestess-rc3-fixtures-") as tmp:
        w=Workspace(Path(tmp)/"synthetic.sqlite3");svc=CompanionService(w);base=w.characters()[0]
        gentle=replace(base,character_id="fictional-gentle",name="小松",teasing=20,initiative=20)
        w.put_character(gentle)
        with patch.object(OpenAICompatible,"complete",counted):
            for card in (base,gentle):
                scope=w.new_conversation(card.character_id,contact_id="fictional")
                tid,msg=w.begin(scope,"我来看看")
                w.finish(scope,tid,TurnResult("来了，想聊点什么？",assess(msg),(),0))
                for text in ("不知道","你这不是废话吗","今天被老师退回了方案，有点难受"):
                    before=count;tid,msg=w.begin(scope,text)
                    r=svc.respond(scope,tid,msg,config=cfg,demo=False)
                    results.append({"role":card.name,"teasing":card.teasing,"user_fixture":text,"reply":r.text,"requests":count-before})
    return {"fictional_only":True,"model":"deepseek-flash","request_count":count,"cases":results}

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");a=p.parse_args()
    if not a.live:p.error("explicit --live required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    report=run(key);print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    sys.exit(0 if report["request_count"]==6 else 2)
