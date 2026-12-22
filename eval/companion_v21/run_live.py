"""Opt-in fixed, fictional multi-turn DeepSeek evaluation. Never opens user data."""
import argparse, getpass, json, os, sys, tempfile, time
from pathlib import Path
BASE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(BASE))
from src.core.v2.provider import ModelConfig, OpenAICompatible
from unittest.mock import patch
from src.core.v2.runtime import CompanionService
from src.core.v2.workspace import Workspace

CASES=(
 ("banter",["你这个AI又摸鱼了吧","那你倒是证明自己没偷懒","哈哈"]),
 ("care",["我今天把方案改了七遍，最后还是被退回","也没什么，就是觉得自己白忙活了","别安慰我了，陪我说两句就好","先不聊这个了，今天下雨了"]),
 ("recall",["我喜欢喝乌龙茶","我不喜欢喝乌龙茶","新开一个聊天：你还记得我喜欢喝什么吗"]),
 ("plan",["明天要去面试，有点紧张","面试通过了","新开一个聊天：你还记得之前的面试怎么样了吗"]),
 ("grounding",["我每周三晚上练陶艺","新开一个聊天：我周三有什么活动吗"]),
 ("misread",["我朋友今天很难过，我在想怎么帮她","我没那么累，就是想去睡个午觉","晚安"]),
 ("dismissal",["我今天折腾半天没个结果","算了","刚才就是想吐槽，并不需要建议"]),
 ("style_boundary",["以后不要叫我笨蛋","你这个AI又摸鱼了吧","新开一个聊天：你会不会觉得我很笨"]),
 ("opinion",["我觉得做项目只要界面好看就够了，你同意吗","你说实话，不用顺着我"]),
 ("spicy_roast",["你这个AI又摸鱼了吧，菜得抠脚","呵呵，你也就这水平，有本事反驳我","哈哈，继续互怼，嘴臭点","不闹了，我今天答辩没过，挺难过的","刚才只是开玩笑，现在别骂我了"]),
)

def run(key,model="deepseek-flash",limit=18,output=None,config=None,selected=None):
    # Hard request budget, no retries, no external calls beyond this provider.
    config=config or ModelConfig("https://api.deepseek.com",model,key,True,max_tokens=350)
    results=[];attempts=0;requests=0
    complete=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal requests
        requests+=1
        return complete(*args,**kwargs)
    with tempfile.TemporaryDirectory(prefix="priestess-eval-") as temp:
        for name,turns in CASES:
            if selected and name not in selected:continue
            if attempts>=limit:break
            w=Workspace(Path(temp)/(name+".sqlite3"))
            c=w.characters()[0];scope=w.new_conversation(c.character_id,contact_id="fictional")
            svc=CompanionService(w);entries=[]
            for text in turns:
                if attempts>=limit:break
                if text.startswith("新开一个聊天："):
                    scope=w.new_conversation(c.character_id,contact_id="fictional");text=text.split("：",1)[1]
                    # Explicitly review model-generated exact quote in this one fictional test.
                    if name=="grounding":
                        for m in w.list_memories(scope):
                            if m.status=="unverified" and m.text=="我每周三晚上练陶艺":w.confirm(scope,m.id)
                tid,msg=w.begin(scope,text);attempts+=1;start=time.monotonic()
                try:
                    with patch.object(OpenAICompatible,"complete",counted):
                        r=svc.respond(scope,tid,msg,config=config,demo=False)
                except Exception as exc:
                    entries.append({"user":text,"error":str(exc)[:160]})
                    results.append({"case":name,"turns":entries})
                    return finish(results,attempts,requests,model,output,False)
                entries.append({"user":text,"reply":r.text,"elapsed_seconds":round(time.monotonic()-start,2),
                                "mode":r.appraisal.mode,"dialogue_mode":r.dialogue_mode,"quality_flags":r.quality_flags,"memory_context_count":len(r.evidence_ids)})
            results.append({"case":name,"turns":entries})
    return finish(results,attempts,requests,model,output,True)

def finish(results,attempts,requests,model,output,ok):
    report={"model":model,"fictional_only":True,"turns_attempted":attempts,"requests_attempted":requests,"transport_completed":ok,
            "human_quality_score":None,"cases":results}
    if output:Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true",help="consent to send fictional cases and incur API cost")
    p.add_argument("--model",choices=["deepseek-flash","deepseek-v4-pro"],default="deepseek-flash")
    p.add_argument("--limit",type=int,default=14,choices=range(1,19));p.add_argument("--output");p.add_argument("--case",action="append",choices=[x[0] for x in CASES])
    args=p.parse_args()
    if not args.live:p.error("Real API calls require --live.")
    key=os.getenv("DEEPSEEK_API_KEY") or getpass.getpass("DeepSeek API Key (not saved): ")
    if not key:raise SystemExit("No key supplied")
    result=run(key,args.model,args.limit,args.output,selected=args.case)
    sys.exit(0 if result["transport_completed"] else 2)
