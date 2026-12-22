"""Application service used by the real desktop entry point. No Qt dependency."""
import asyncio,re,threading
from datetime import datetime,timedelta
from .domain import TurnContext,Appraisal
from .orchestrator import generate,TurnResult
from .appraisal import assess
from .provider import OpenAICompatible,Cancelled,ProviderError
from .proactive import Scheduler,Policy

def _demo(text,a,card,memories):
    # Explicitly labelled demonstration, never marketed as a real model reply.
    if a.mode=="support":return "先确认一下，你现在安全吗？如果你可能伤害自己，请联系身边可信的人或当地紧急支持，我愿意先听你说。"
    if a.mode=="listen":return "好，我先听你说。你不用急着解决。"
    if a.mode=="comfort":return "听起来今天真的不好过。愿意跟我讲讲发生什么了吗？"
    if a.mode=="gentle_check":return "你今天话好像少了一点。是累了，还是只想安静待会儿？"
    if a.mode=="acknowledge":return "嗯，听你的，以你刚说的为准。"
    if text.startswith(("记住","请记住")):return "好，我会整理这条记忆。你可以在记忆星图里核对或撤回。"
    if memories:return "我找到了你之前确认过的记录："+memories[0].text
    if a.mode=="celebrate":return "做到了！这次真的值得庆祝。"
    if a.mode=="close":return "好，去忙吧。回头见。"
    if a.mode=="banter" and card.teasing>=40:return "哼，你又来逗我。真拿你没办法。"
    if a.mode=="answer":return "这是离线演示回应。配置并授权模型 API 后，我才能真正帮你分析。"
    return "我在听呢。"

_REMINDER = re.compile(r"(?:提醒我|记得(?:来)?问我|到(?:时|点)问我|过来问我)")
def parse_reminder(text,at):
    """Only clear, future local times. Ambiguous times are not silently guessed."""
    if not _REMINDER.search(text):return None,None
    m=re.search(r"([1-9]\d{0,2})\s*(分钟|小时)后",text)
    if m:
        due=at+timedelta(**({"minutes":int(m[1])} if m[2]=="分钟" else {"hours":int(m[1])}))
    else:
        m=re.search(r"(今天|明天|后天)?\s*(上午|中午|下午|晚上|凌晨)?\s*(\d{1,2})(?:点(?:(\d{1,2})分?)?|[:：](\d{2}))",text)
        if not m:return "clarify",None
        day,part,h,minute1,minute2=m.groups();h=int(h);minute=int(minute1 or minute2 or 0)
        if not 0<=h<=23 or not 0<=minute<=59:return "clarify",None
        if part in ("下午","晚上") and 1<=h<=11:h+=12
        if part=="凌晨" and h==12:h=0
        if h<=12 and not part and ":" not in m[0] and "：" not in m[0]:return "clarify",None
        due=(at+timedelta(days={"明天":1,"后天":2}.get(day,0))).replace(hour=h,minute=minute,second=0,microsecond=0)
        if due<=at:return "clarify",None
    # keep explicit topic, not arbitrary external operation
    return "schedule",due

class CompanionService:
    def __init__(self,workspace):
        self.w=workspace;self.scheduler=Scheduler(workspace)
        self.w.recover_post()
    def respond(self,scope,tid,current,*,config=None,cancel=None,on_preview=None,demo=True):
        cancel=cancel or threading.Event()
        card=self.w.card(scope.character_id);state=self.w.state(scope)
        history=self.w.context_history(scope,current.source_id)
        evidence=tuple(self.w.retrieve(scope,current.text))
        turn=TurnContext(scope,tid,card,current,history,evidence,state["relationship"],state["mood"])
        a=assess(current,history)
        at=datetime.now().astimezone()
        reminder,due=parse_reminder(current.text,at)
        event_id=None
        try:
            if cancel.is_set():raise Cancelled()
            if reminder=="clarify":
                r=TurnResult("你想让我几点提醒你？说清楚日期和时间，我就能记下来。",a,(),0)
            elif reminder=="schedule":
                topic=re.split(r"提醒我|记得(?:来)?问我|到(?:时|点)问我|过来问我",current.text,maxsplit=1)[-1].strip(" ，。！？")
                topic=topic[:200] or "问问你的近况"
                event_id=self.scheduler.schedule(scope,"appointment",topic,current.source_id,due,due+timedelta(hours=24),explicit=True)
                r=TurnResult(f"记下了。{due.strftime('%m月%d日 %H:%M')}（本机时间），我会提醒你：{topic}。电脑关闭时需要等程序重新运行。",a,(),0)
            else:
                def preview(chunk):
                    if cancel.is_set():raise Cancelled()
                    if on_preview:on_preview(chunk)
                async def provider(messages,system):
                    if demo:
                        return _demo(current.text,a,card,evidence)
                    if config is None:raise ProviderError("请先配置模型")
                    return await asyncio.to_thread(OpenAICompatible(config).complete,messages,system,cancel=cancel,on_delta=preview)
                r=asyncio.run(generate(turn,provider))
            if cancel.is_set():raise Cancelled()
            if not self.w.finish(scope,tid,r):
                raise Cancelled()
        except Cancelled:
            self.w.fail(scope,tid,"cancelled")
            if event_id:self.scheduler.settle(scope,event_id,"cancelled",at)
            raise
        except Exception:
            self.w.fail(scope,tid,"failed")
            if event_id:self.scheduler.settle(scope,event_id,"cancelled",at)
            raise
        # No side effect for failed/cancelled turns. Explicit user-stated memory writes are local.
        try:
            self.w.complete_post(scope,tid)
            if (self.w.option("proactive",False) and a.mode=="comfort" and a.confidence=="high"
                and not re.search(r"别再问|别问了|不想再提|到此为止",current.text)):
                due=at+timedelta(hours=3)
                # Generic, avoids persisting sensitive inferred emotion or replaying intimate text.
                self.scheduler.schedule(scope,"followup","刚才你提到的事",current.source_id,due,due+timedelta(hours=16))
        except Exception:
            # Durable post_done stays pending for replay; completed reply is still valid.
            pass
        return r
    def proactive_tick(self,scope,*,user_typing=False,at=None):
        at=at or datetime.now().astimezone()
        p=Policy(enabled=bool(self.w.option("proactive",False)),
            quiet_start=int(self.w.option("quiet_start",23)),quiet_end=int(self.w.option("quiet_end",8)),
            maximum_daily=int(self.w.option("daily_limit",2)))
        e=self.scheduler.claim(scope,p,at,user_typing=user_typing)
        if not e:return None
        card=self.w.card(scope.character_id)
        if e["kind"]=="appointment":text=f"到你约好的时间啦，还记得这件事吗：{e['topic']}。"
        elif e["kind"]=="followup":
            text=("喂，刚才那件事后来怎么样了？不想说也没关系。" if card.teasing>=50 else "刚才聊到的那件事，后来还好吗？不急着回答。")
        else:text=("哼，今天过得怎样？" if card.teasing>=50 else "今天过得怎么样？有空的话，想听你说说。")
        return text if self.w.append_proactive(scope,e["id"],text) else None
    def daily_candidate(self,scope,at=None):
        if not self.w.option("proactive",False):return
        at=at or datetime.now().astimezone()
        if not self.w.messages(scope,limit=1):return
        # One local greeting candidate per role/day, due later; does not cause a model call.
        due=at+timedelta(minutes=20)
        self.scheduler.schedule(scope,"greeting","今天的日常问候","local-day:"+at.date().isoformat(),
            due,due+timedelta(hours=12))
