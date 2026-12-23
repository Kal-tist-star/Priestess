"""Opt-in one-request synthetic proactive greeting; never opens user data."""
import argparse,json,os,sys,tempfile
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible

def run(key):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=100)
    calls=0;real=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal calls
        if calls:raise AssertionError("One-call cap")
        calls+=1
        return real(*args,**kwargs)
    with tempfile.TemporaryDirectory(prefix="priestess-proactive-fixture-") as tmp:
        w=Workspace(Path(tmp)/"synthetic.sqlite3");s=w.new_conversation(w.characters()[0].character_id,contact_id="fictional")
        svc=CompanionService(w);w.set_option("proactive",True);w.set_option("quiet_start",0);w.set_option("quiet_end",0)
        now=datetime.now().astimezone().replace(hour=10,minute=0,second=0,microsecond=0)
        svc.scheduler.schedule(s,"greeting","今天的日常问候","synthetic-day",now,now+timedelta(hours=1))
        with patch.object(OpenAICompatible,"complete",counted):
            reply=svc.proactive_tick(s,at=now,config=cfg)
            assert svc.proactive_tick(s,at=now,config=cfg) is None
        messages=w.messages(s)
        return {"synthetic":True,"requests":calls,"reply":reply,"generated":bool(messages and json.loads(messages[-1]["metadata"]).get("proactive_model"))}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");a=p.parse_args()
    if not a.live:p.error("--live required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    result=run(key);print(json.dumps(result,ensure_ascii=False),flush=True)
    sys.exit(0 if result["requests"]==1 and result["generated"] else 2)
