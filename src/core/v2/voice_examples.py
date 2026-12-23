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
    Example("chat", r"下雨|天气|阳光|风|云", "早晨风刮得伞都翻了", "这风是真懂反向收伞\n省了你一步手动操作"),
    Example("chat", r"咖啡|奶茶|买了|吃了|蛋糕|甜", "这家店的汤碗大得像脸盆", "这份量是真有诚意\n老板再放个小黄鸭就齐活了"),
    Example("chat", r"电影|动漫|游戏|剧情|结局", "游戏最后一关的门居然锁着", "策划给自己留的下班门吧\n玩家钥匙都不给"),
    Example("chat", r"桌面|键盘|按钮|软件|界面|颜色", "我把按钮改成绿色了", "绿色也行，别一眼看去像整屏都是确认键"),
    Example("chat", r"猫|狗|鸟|植物|花|薄荷", "捡到一片长得像爱心的叶子", "大自然偶尔也挺会做图标的"),
    Example("chat", r"没事|瞎聊|无聊|随便聊|不知道聊", "没有事，就是来晃一圈", "那就晃呗，又不用交聊天报告"),
    Example("opinion", r"怎么看|觉得|同意|说实话|观点|认为", "做界面用很多特效是不是更高级", "不见得\n动画要是挡着我点按钮，再贵也像弹窗广告"),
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
    elif decision.category=="initiative":return None  # Never hand the model an entire joke to copy.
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
        overlap=len(_grams(e.user)&_grams(current))/max(1,len(_grams(e.user)))
        if overlap>.45:continue
        scored.append((-overlap,e))
    return max(scored,key=lambda p:p[0])[1] if scored else None

def illustration(turn,app,decision,legacy=""):
    if decision.category=="initiative":return ""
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
    # A normal single newline is just formatting, not a second sent message.
    # Only separate complete paragraphs with explicit blank lines qualify.
    parts=re.split(r"\n[ \t]*\n",text)
    if any("\n" in p or len(p.strip())<7 for p in parts):return (text,)
    if not 2<=len(parts)<=3 or any(not p.strip() or len(p)>65 or re.match(r"\s*(?:[-*#]|\d+[.、)]|[一二三四五六七八九十]+[、.])",p) for p in parts):return (text,)
    return tuple(parts)
