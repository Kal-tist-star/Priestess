"""Small, original fictional dialogue bank. Retrieved as style, never a memory.

Match conversational intent before surface words; don't learn from generated
replies, import private logs, or make another model request.
"""
import re
from dataclasses import dataclass
from .speech_profiles import style_refused

@dataclass(frozen=True)
class Example:
    kind: str
    cues: str
    user: str
    reply: str

EXAMPLES = (
    Example("chat", r"下雨|天气|阳光|风|云", "刚才出太阳了，地上还是湿的", "太阳负责露脸，雨负责收场，这天挺会偷懒"),
    Example("chat", r"咖啡|奶茶|买了|吃了|蛋糕|甜", "买了个特别丑的面包", "丑归丑\n好吃的话我给它免个外貌面试"),
    Example("chat", r"电影|动漫|游戏|剧情|结局", "那个电影结尾突然切黑屏", "这导演挺狠，直接把观众晾在原地了"),
    Example("chat", r"桌面|键盘|按钮|软件|界面|颜色", "我把按钮改成绿色了", "绿色也行，别一眼看去像整屏都是确认键"),
    Example("chat", r"猫|狗|鸟|植物|花|薄荷", "捡到一片长得像爱心的叶子", "大自然偶尔也挺会做图标的"),
    Example("chat", r"没事|瞎聊|无聊|随便聊|不知道聊", "没有事，就是来晃一圈", "那就晃呗，又不用交聊天报告"),
    Example("opinion", r"怎么看|觉得|同意|说实话|观点|认为", "做界面用很多特效是不是更高级", "不见得\n动画要是挡着我点按钮，再贵也像弹窗广告"),
    Example("initiative", r"你来找|话题你|你先讲|你先说|主动|别给我出题|你来挑", "你先找个有意思的话题", "我刚想到一个奇怪的假设：如果闹钟能请假，第一批被辞退的肯定是周一的闹钟"),
    Example("care", r"白忙活|被退回|失败|难过|累|委屈|撑不住", "一下午画的东西全得重来", "最烦的就是这种明明干了活却像归零的感觉\n先不琢磨怎么补救了"),
    Example("care", r"陪|听|不想说|别问", "别问了，陪我坐一会", "行\n不用非得找话说"),
    Example("tease", r"水平|菜|反驳|嘴硬|互怼|嘴臭", "你嘴这么硬干嘛", "你还好意思说，自己拿着个喇叭过来投诉噪音"),
    Example("tease", r"摸鱼|偷懒|懒|摆烂", "你又在摸鱼吧", "活都没派，审计报告倒先出来了"),
    Example("celebrate", r"成功|通过|完成|搞定|终于", "我终于把这个 bug 修好了", "可以啊\n这回是你赢了，bug 输得挺彻底"),
)
_CARE={"comfort","listen","stay","gentle_check"}
_SKIP={"support","answer","space","acknowledge","close","recovered"}
def _norm(text):
    return re.sub(r"[^\w\u4e00-\u9fff]", "", text).lower()
def _grams(text):
    n=_norm(text)
    return {n[i:i+2] for i in range(len(n)-1)}
def select(turn, app, decision):
    """One intent-matched illustration; omit if recently used or low match."""
    if app.mode in _SKIP or decision.category=="information":return None
    current=turn.current.text
    if app.mode in _CARE:kind="care"
    elif app.mode=="celebrate":kind="celebrate"
    elif decision.category=="opinion":kind="opinion"
    elif re.search(EXAMPLES[7].cues,current):kind="initiative"
    elif decision.spicy or app.mode=="banter":
        if turn.card.teasing<50 or style_refused(turn):return None
        kind="tease"
    else:kind="chat"
    recent=[_norm(m.text) for m in turn.history if m.role=="assistant" and m.status=="complete"][-6:]
    scored=[]
    for e in EXAMPLES:
        if e.kind!=kind or not re.search(e.cues,current):continue
        # Do not teach jokes recently used verbatim or near-verbatim.
        reply=_norm(e.reply)
        if any(reply in r or (len(_grams(reply)&_grams(r))/max(1,len(_grams(reply)))>.55) for r in recent):continue
        score=len(_grams(e.user)&_grams(current))
        scored.append((score,e))
    return max(scored,key=lambda p:p[0])[1] if scored else None

def illustration(turn,app,decision,legacy=""):
    e=select(turn,app,decision)
    # Keep established targeted roast and relationship examples when appropriate;
    # use new examples for previously unrepresented ordinary chat.
    if legacy and not (style_refused(turn) and app.mode=="banter"):
        response=legacy.split("→",1)[-1]
        body=_norm(response)
        recent=[_norm(m.text) for m in turn.history if m.role=="assistant" and m.status=="complete"][-6:]
        if not any(body in r or len(_grams(body)&_grams(r))/max(1,len(_grams(body)))>.55 for r in recent):
            return legacy
    return f"例：{e.user} → {e.reply}" if e else ""

def short_bubbles(text):
    """Presentation only. Never split code, lists, quoted text or long answers."""
    if not isinstance(text,str) or len(text)>130 or any(c in text for c in ('`','“','”','「','」','<','>','http://','https://','|','**','：',':')):return (text,)
    parts=text.splitlines()
    if not 2<=len(parts)<=3 or any(not p.strip() or len(p)>65 or re.match(r"\s*(?:[-*#]|\d+[.、)]|[一二三四五六七八九十]+[、.])",p) for p in parts):return (text,)
    return tuple(parts)
