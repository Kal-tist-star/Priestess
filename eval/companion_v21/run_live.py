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
 ("companion_holdout",[
     "在吗",
     "没什么事，就想找你瞎聊两句",
     "今天弄了个记账小程序，界面有点乱",
     "你倒是说实话，这种东西该先改哪儿",
     "对了，今天我买了一盆薄荷",
     "哈哈，你别说，还真挺香",
     "其实刚才同学说我做事太慢，我有点难受",
     "先别帮我出主意，听我讲讲就好",
     "算了，先不聊这个了，晚上看了一部电影",
     "没啥特别的，就是觉得结尾挺有意思",
 ]),
 ("long_companion",[
     "哟，霜璃，你在摸鱼啊",
     "其实我刚做完一个番茄钟软件，按钮全是我瞎选的颜色",
     "你别顺着我说，这种产品光好看有用吗",
     "你这嘴还挺欠，继续说，别客气",
     "好吧好吧，服了。对了我每周三晚上打羽毛球",
     "记住：我喜欢喝桂花乌龙",
     "不对，刚才说错了，我喜欢喝茉莉花茶，不喜欢桂花乌龙",
     "我刚被同学当众说作品烂，有点难受",
     "先别给我建议，我现在只是想说说",
     "算了，不聊这个了，窗外开始下雨了",
     "雨停了，我去买了杯热的",
     "你猜我买的什么？",
     "新开一个聊天：我之前跟你说过我喜欢喝什么吗",
     "所以你觉得我那个软件最该改的是什么？别编我没说过的细节",
     "晚点聊吧，别追问了",
 ]),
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

def run_interactive(key,model="deepseek-flash",limit=18,output=None,config=None,input_fn=input):
    """Adaptive tester: agent writes the next fictional turn after seeing the actual reply."""
    config=config or ModelConfig("https://api.deepseek.com",model,key,True,max_tokens=350)
    entries=[];attempts=0;requests=0;complete=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal requests
        requests+=1
        return complete(*args,**kwargs)
    with tempfile.TemporaryDirectory(prefix="priestess-interactive-") as temp:
        w=Workspace(Path(temp)/"fictional.sqlite3")
        char=w.characters()[0];scope=w.new_conversation(char.character_id,contact_id="fictional");svc=CompanionService(w)
        print("独立虚构对话测试。:new 新会话；:end 结束。请勿输入真实私密信息。",flush=True)
        while attempts<limit:
            try:text=input_fn("虚构用户> ").strip()
            except (EOFError,KeyboardInterrupt):break
            if not text:continue
            if text==":end":break
            if text==":new":
                scope=w.new_conversation(char.character_id,contact_id="fictional")
                print("已打开新会话（同角色的已确认记忆保留）",flush=True)
                continue
            tid,msg=w.begin(scope,text);attempts+=1;start=time.monotonic()
            try:
                with patch.object(OpenAICompatible,"complete",counted):
                    r=svc.respond(scope,tid,msg,config=config,demo=False)
            except Exception as exc:
                from src.core.v2.provider import ProviderError
                error=str(exc)[:160] if isinstance(exc,ProviderError) else "本轮未完成，检查连接或本地应用。"
                entries.append({"user":text,"error":error})
                return finish([{"case":"adaptive","turns":entries}],attempts,requests,model,output,False)
            entries.append({"user":text,"reply":r.text,"elapsed_seconds":round(time.monotonic()-start,2),
                            "mode":r.appraisal.mode,"dialogue_mode":r.dialogue_mode,"quality_flags":r.quality_flags,
                            "memory_context_count":len(r.evidence_ids)})
            print("霜璃> "+r.text,flush=True)
    return finish([{"case":"adaptive","turns":entries}],attempts,requests,model,output,True)

def finish(results,attempts,requests,model,output,ok):
    report={"model":model,"fictional_only":True,"turns_attempted":attempts,"requests_attempted":requests,"transport_completed":ok,
            "human_quality_score":None,"cases":results}
    if output:Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true",help="consent to send fictional cases and incur API cost")
    p.add_argument("--model",choices=["deepseek-flash","deepseek-v4-pro"],default="deepseek-flash")
    p.add_argument("--limit",type=int,default=14,choices=range(1,19));p.add_argument("--output");p.add_argument("--case",action="append",choices=[x[0] for x in CASES]);p.add_argument("--interactive",action="store_true",help="adaptive fictional conversation")
    args=p.parse_args()
    if not args.live:p.error("Real API calls require --live.")
    if args.interactive and args.case:p.error("--interactive and --case are mutually exclusive.")
    key=os.getenv("DEEPSEEK_API_KEY") or getpass.getpass("DeepSeek API Key (not saved): ")
    if not key:raise SystemExit("No key supplied")
    result=run_interactive(key,args.model,args.limit,args.output) if args.interactive else run(key,args.model,args.limit,args.output,selected=args.case)
    sys.exit(0 if result["transport_completed"] else 2)
