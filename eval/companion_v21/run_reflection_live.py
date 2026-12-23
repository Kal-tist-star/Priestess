"""Opt-in DeepSeek evaluation in a fresh synthetic workspace, maximum 3 model requests."""
import argparse,json,os,sys,tempfile
from datetime import datetime,timedelta
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible
from src.core.v2.role_life import parse_feed

# Public title verified from NASA/JPL's RSS in prior evaluation; this is a fixed
# test fixture, not a claim that RSS was fetched during this test.
PUBLIC=b"""<rss><channel><item><title>NASA's Roman Successfully Masks Glare of Nearby Star Beta Carinae</title><link>https://www.jpl.nasa.gov/news/nasas-roman-successfully-masks-glare-of-nearby-star-beta-carinae</link></item></channel></rss>"""

def run(key):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=350)
    calls=0;real=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal calls
        if calls>=3:raise AssertionError("Hard test request cap")
        calls+=1
        return real(*args,**kwargs)
    report={"fixture_only":True,"model":"deepseek-flash","requests":0,"cases":[]}
    at=datetime.now().astimezone().replace(hour=10,minute=0,second=0,microsecond=0)
    with tempfile.TemporaryDirectory(prefix="priestess-reflection-eval-") as tmp:
        w=Workspace(Path(tmp)/"synthetic.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id,contact_id="fictional")
        svc=CompanionService(w);svc.life.configure(s,True,False);svc.life.adjust(s,"技术",1);svc.life.adjust(s,"技术",1)
        svc.reflection.configure(s,True,3,cfg)
        with patch.object(OpenAICompatible,"complete",counted):
            svc.life.run_one(s,at=at-timedelta(days=2))
            first=svc.reflection.run_one(s,cfg,at=at)
            row=svc.life.entries(s)[0]
            report["cases"].append({"name":"local_card","success":bool(first),"title":row["title"],"basis":row.get("reflection_basis"),"view":row.get("reflection_view"),"question":row.get("reflection_question"),"next_topic":row.get("reflection_next_topic")})
            svc.life.configure(s,True,True)
            svc.life.run_one(s,at=at-timedelta(days=1),allow_network=True,fetch=lambda _:parse_feed(PUBLIC))
            second=svc.reflection.run_one(s,cfg,at=at+timedelta(hours=1))
            row=svc.life.entries(s)[0]
            report["cases"].append({"name":"public_headline_fixture_with_optional_real_article","success":bool(second),"title":row["title"],"basis":row.get("reflection_basis"),"source":row["source_url"],"excerpt_chars":len(row.get("reflection_excerpt") or ""),"view":row.get("reflection_view"),"question":row.get("reflection_question"),"next_topic":row.get("reflection_next_topic")})
            if second:
                other=w.new_conversation(c.character_id,contact_id="fictional")
                prior_calls=calls
                tid,msg=w.begin(other,"你最近写了什么日记？");r=svc.respond(other,tid,msg,config=cfg,demo=False)
                recalled=r.life_source_id==second and calls==prior_calls and row["reflection_view"] in r.text
                tid,msg=w.begin(other,"为什么这么想？");r=svc.respond(other,tid,msg,config=cfg,demo=False)
                report["cases"].append({"name":"cross_session_followup","success":recalled,"local_recall":recalled,"reply":r.text})
        report["requests"]=calls
        report["budget"]=svc.reflection.settings(s,at)
        report["user_memory_count"]=len(w.list_memories(s))
        report["completed"]=calls==3 and all(x["success"] for x in report["cases"])
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");a=p.parse_args()
    if not a.live:p.error("Explicit real API consent required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    report=run(key);print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    sys.exit(0 if report["completed"] else 2)
