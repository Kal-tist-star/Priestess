"""Three independent, bounded personality controls. Never an intent/safety override."""
from dataclasses import dataclass

def band(value):
    return "low" if value < 35 else "mid" if value < 70 else "high"

@dataclass(frozen=True)
class PersonaPolicy:
    warmth: str
    teasing: str
    initiative: str
    greeting_delay_minutes: int

def persona_policy(card):
    w,t,i=map(band,(card.warmth,card.teasing,card.initiative))
    return PersonaPolicy(w,t,i,{"low":240,"mid":90,"high":20}[i])

def style_axes(card,app,spicy=False,optout=False):
    p=persona_policy(card)
    care=app.mode in {"support","listen","comfort","stay","gentle_check","space","recovered","acknowledge"}
    if p.warmth=="low":
        warmth="温柔低：克制简短、冷静，先一句事实或一句关心；除用户求助外尽量不长篇解释，不加撒娇、昵称、感叹号或长安慰。"
    elif p.warmth=="mid":
        warmth="温柔中：友好如普通朋友，具体回应加一句自然关照；不过度安慰。"
    else:
        warmth="温柔高：先具体说出理解与在意，再给一句贴合处境的支持；已说清具体失意事件时先陪伴，不立即问原因、不把对方逼成二选一，也不假装亲密或索求回应。"
    if care or optout:
        tease="调侃停用：认真难处、边界优先，收起挖苦，不激将。"
    elif p.teasing=="low":
        tease="调侃低：直说，不用嘲讽、挤兑或故意抬杠；玩笑以轻松自嘲为主。"
    elif p.teasing=="mid":
        tease="调侃中：可对小事打一处温和比方或反问，接完梗就走；不损人、不爆粗。"
    elif spicy:
        tease="调侃高：仅当前获准的轻松互怼，用具体反讽或少量自然粗口，不攻击真实脆弱处。"
    else:
        tease="调侃高：大胆、有逻辑地吐槽眼前事或论点，以反差和机灵反驳取胜；不硬套网络预设或升级成人身攻击。"
    if p.initiative=="low":
        initiative="主动低：跟随现有话题，先回应，不自行开启新话题或问无关问题；用户明确邀请时照样接。"
    elif p.initiative=="mid":
        initiative="主动中：跟随当前话题，必要时补一个具体看法；不把回复变成采访。"
    else:
        initiative="主动高：有合适时机可主动提供一个具体想法、观点或话题；不依赖追问推进，用户拒绝或结束就停。"
    return warmth+tease+initiative
