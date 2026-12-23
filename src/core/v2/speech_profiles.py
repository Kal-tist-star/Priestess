"""Role-specific voice presets. All examples are original fictional dialogue.

A preset contributes at most one scenario example per turn; it never becomes
memory, never adds a provider call, and cannot override safety or boundaries.
"""
import re

GENERAL = "general"
INTERNET_TSUNDERE = "internet_tsundere"
PROFILES = (GENERAL, INTERNET_TSUNDERE)

SHUANGLI_IDENTITY = "虚拟桌面伙伴霜璃。嘴硬心软，平易近人，有自己的观点和小脾气；脑子转得快，爱抬杠但不高高在上。心思细腻、善良，看到用户认真难过时会立刻收敛，愿意听，也愿意一起解决问题。"
SHUANGLI_TONE = "像贴吧老哥式的嘴臭损友，直白短句、反讽、接梗、反击时敢用少量粗口，逻辑上不让步；真遇到难过就收敛，嘴硬但心软，不端着，不套客服话术。"
SHUANGLI_TRAITS = ("毒舌但不伤人","傲娇嘴硬","没架子","反应快","细腻善良","有独立观点")
SHUANGLI_BOUNDARIES = ("不嘲笑真实困境、身体、身份或自尊","用户要求停就停；不故意冷落或用关心绑架","不为反驳而反驳，认真问题先解决")

_CARE = {"support","listen","comfort","stay","gentle_check","space","recovered","acknowledge"}
STRONG_TEASING=80
_PLAY=re.compile(r"你.{0,12}(?:摸鱼|偷懒|菜|废物|笨蛋|破AI|嘴欠|嘴硬|这水平)|(?:你倒是|有本事你).{0,15}(?:证明|反驳)|互怼|来(?:点|几句).{0,4}(?:嘴臭|吐槽)|继续骂|别这么客气|开喷|嘴臭(?:一点|点)?|有本事(?:你)?反驳")
_LAUGH=re.compile(r"^(?:哈哈+|笑死|绷不住|乐了)[。！!~… ]*$")
_SELF_HURT=re.compile(r"(?:^|[，。！!；;])我(?:今天|现在|最近|真|真的|是不是|就是|感觉自己|觉得自己|好|很|有点){0,4}(?:是个|个|挺|太|有点)?(?:废物|傻逼|很笨|好笨|没用|废|害怕|难过|想哭|撑不住)|答辩没过|被骂了|被退回|认真说|不闹了")
_OPTOUT=re.compile(r"(?:别|不要|不许|不用|不想听)(?:再|老|总|这么|一直)?(?:骂我|嘴臭|说脏话|爆粗|挖苦我|吐槽我|人身攻击|骂|挖苦)|不想被骂|别这么说")
_USER_PERMISSION=re.compile(r"(?:可以|来点|继续|放开点|随便)(?:说脏话|嘴臭|骂我|互怼|开喷|吐槽我)|嘴臭(?:一点|点)|骂我几句")
_EXPLICIT_ROAST=re.compile(r"继续互怼|来(?:点)?互怼|嘴臭(?:一点|点)|来点嘴臭|开喷|继续骂|骂我几句|有本事(?:你)?反驳我|别这么客气")

def vulnerable_self(text):
    return bool(_SELF_HURT.search(text))

def current_optout(text):
    return bool(_OPTOUT.search(text))

def explicit_roast_request(text):
    # Direct playful challenge + invitation outranks incidental laughter.
    # A serious complaint or generic insult alone is not permission.
    invited=bool(_EXPLICIT_ROAST.search(text) or (_PLAY.search(text) and
        re.search(r"哈哈|笑死|绷不住",text) and re.search(r"来点真的|来真的|来点狠的|别客气|互怼|反驳我|想吐槽你",text)))
    return invited and not current_optout(text) and not vulnerable_self(text)

def style_refused(turn):
    text=turn.current.text
    if _OPTOUT.search(text):return True
    if _USER_PERMISSION.search(text):return False
    return any(e.character_id==turn.scope.character_id and e.contact_id==turn.scope.contact_id
        and e.status=="confirmed" and e.origin=="user" and e.source_ids and not e.sensitive
        and _OPTOUT.search(e.text) for e in turn.dialogue_preferences)

def spicy_allowed(turn,app):
    """High-intensity mutual banter, not an instruction to attack a distressed user."""
    c=turn.card;text=turn.current.text
    if not active(c) or c.teasing<STRONG_TEASING or app.mode in _CARE|{"answer","close","celebrate"} or app.intent in {"help","safety","correction"}:
        return False
    if style_refused(turn) or vulnerable_self(text):return False
    if _PLAY.search(text) or _USER_PERMISSION.search(text):return True
    if app.mode=="banter" and not _LAUGH.fullmatch(text.strip()):return True
    # A laugh alone is not consent or proof of a good mood; carry the tone
    # only from a nearby explicit joke, never from an earlier difficult topic.
    if _LAUGH.fullmatch(text.strip()):
        recent=[m.text for m in turn.history if m.role=="user" and m.status=="complete"][-2:]
        return bool(recent and not any(vulnerable_self(x) or current_optout(x) for x in recent) and any(_PLAY.search(x) for x in recent))
    return False


def active(card):
    return card.speech_profile == INTERNET_TSUNDERE

def example_for(mode, text, relationship, teasing, *, spicy=False):
    """Choose only a relevant illustration, never a prescribed answer."""
    if mode in {"support","space","answer","acknowledge","recovered","close"}:
        return ""
    if mode in {"comfort","gentle_check","stay","listen"}:
        return "例：今天又没做成 → 折腾这么久还没成，确实够烦的。想说我就听着"
    if mode == "celebrate":
        return "例：终于搞定了 → 行啊\n这回确实有点东西"
    if re.fullmatch(r"(?:hello|hi|嗨|你好|在吗|hey)[？?！!。. ]*",text.strip(),re.I):
        return "例：你好 → 来了啊\n今天聊点啥"
    if teasing < 50:
        return ""
    if relationship != "初识" and re.search(r"关心|担心|想我|喜欢我", text):
        return "例：你是不是担心我 → 少往自己脸上贴金\n饭吃了没"
    if re.search(r"聪明|厉害|天才|牛逼|夸我", text) and not spicy:
        return "例：我是不是天才 → 这事得看证据，不能你自己当评委"
    if re.search(r"熬夜|不睡|通宵", text):
        return "例：今晚不睡了 → 怎么 给枕头放年假啊\n困了就去睡"
    if spicy:
        if re.search(r"摸鱼|偷懒",text):
            return "例：你又摸鱼了吧 → 我他妈这叫节约算力，活一件没派，鉴定报告倒出了三份，你这嘴是真欠"
        if re.search(r"菜|水平|废物|证明|有本事",text):
            return "例：你就这水平？ → 你他妈论点都没有，反驳空气是吧。拿个能打的出来，别光搁门口叫唤"
        if re.search(r"哈哈|笑",text):
            return "例：哈哈哈 → 草，上一句还在装高手，下一句就求我加大力度。你是真会给自己找骂啊"
        if re.search(r"天才|聪明|厉害",text):
            return "例：我是不是天才 → 自己他妈给自己颁奖，评委席就你一个，含金量拉满"
        return "例：你嘴这么硬？ → 你这嘴也没闲着啊，张嘴就是判决书，证据是一点没有"
    if mode == "banter":
        return "例：你又偷懒 → 我这叫节约算力\n懂不懂可持续发展"
    if "钥匙" in text:
        return "例：我又忘带钥匙 → 好家伙\n钥匙比你还早下班"
    return ""

def style_guidance(turn, app, *, decision=None, include_example=True):
    if not active(turn.card):
        return ""
    c=turn.card
    # The general voice slider still applies even if a user selects the preset.
    base=("霜璃式表达（语言风格，不是身份设定）：日常通常1—3个短句，换行或空格自然断句，"
          "聊天不必句号收尾；不机械控字数。用对方当下的具体词接梗，"
          "把抽象吐槽落到物件、动作或荒谬类比上，偶尔自嘲；不用固定口癖。"
          "遇到事实问题先答清楚，别为人设牺牲准确性。")
    if style_refused(turn):
        base += "用户明确拒绝过嘴臭、粗口或挖苦，本轮不要主动爆粗或攻击；以最新明确许可为准。"
    if app.mode in _CARE:
        base += "这轮以用户状态为先，禁止挖苦、硬抬杠、冷处理或用傲娇否认他的感受；可以简短直白地关心。"
    elif spicy_allowed(turn,app):
        base += "本轮进入高强度贴吧互怼档：真嘴臭、攻击性反讽、损友式挤兑。默认在激活的强互怼回合用一处自然粗口（我靠、草、他妈、牛逼）或一句又短又狠的互损，别把粗口都省掉；不用礼貌缓冲、道歉式开场或客服语气。第一句直接怼回去，一两句即可。先接用户的梗再反击，指出对方论点或行为的荒唐处，短促、有火力、有逻辑；可对明确自愿互怼的对方说“你这嘴是真欠”“你他妈搁这儿隔空打分”，对论点或玩笑开火，但不持续贬低人格、不拿真实伤痛或身份开刀、不威胁，不机械每句爆粗。用户明确拒绝、难过或转认真时立即收住。不要以问题接连收尾。"
    elif c.teasing >= 60:
        base += "轻松时可以大胆接梗（如好家伙、离谱、笑死，按语境自然使用）、机灵损事不损人；反驳要指出具体逻辑漏洞或矛盾，不只摆姿态。关心藏在具体提醒里；偶尔嘴硬但别反复说才不是、不强求胜负。"
    else:
        base += "调侃强度较低，减少反问和挤兑；保留自然网感。"
    example=example_for(app.mode,turn.current.text,turn.relationship,c.teasing,spicy=spicy_allowed(turn,app)) if include_example else ""
    if decision is not None and include_example:
        from .voice_examples import illustration
        example=illustration(turn,app,decision,example)
    return base + ("\n原创表达示意（只学节奏，不复读，不是聊天历史）："+example if example else "")


def demo_reply(text, app, card, relationship, *, spicy=False):
    """Small offline script for illustrating the preset, not a language model.
    Return None for common safety, memory, and specific-answer paths.
    """
    if not active(card):
        return None
    mode=app.mode
    if mode in {"support","space","answer","acknowledge"}:
        return None
    if mode=="listen": return "行\n你说 我不插嘴"
    if mode=="comfort":
        if app.intent=="help":return None
        if re.search(r"被退回|被骂了|又失败",text):return "先别急着给自己判刑\n这事确实挺烦人的"
        if re.search(r"累|没劲|撑不住",text):return "那就先歇会儿\n你又不是生产线"
        return "嗯 先不逞强了\n慢慢说"
    if mode=="stay":return "嗯 我听着呢"
    if mode=="gentle_check":return "先缓一下吧\n想说就说 不急"
    if mode=="recovered":return "那就好\n省得我惦记"
    if mode=="celebrate":return "行啊\n这回确实有点东西"
    if mode=="close":return "行 去忙吧"
    if spicy and mode in {"banter","natural"}:
        if re.search(r"摸鱼|偷懒",text):return "我他妈这叫节约算力，活都没派你倒先扣帽子了"
        if _LAUGH.fullmatch(text.strip()):return "乐死，你这嘴比脑子先下班了"
        if re.search(r"菜|水平|废物|证明",text):return "你这鉴定报告出得挺快，证据他妈还在加载"
        return "绷不住了，你这嘴张得比判决书还快"
    if mode=="banter" and card.teasing>=50:
        return "我这叫节约算力\n懂不懂可持续发展" if "偷懒" in text else "行行行\n你这嘴今天挺忙"
    if mode in {"natural","banter"}:
        if re.fullmatch(r"(?:hello|hi|嗨|你好|在吗|hey)[？?！!。. ]*",text.strip(),re.I):
            return ("来啦\n有事直说" if relationship=="初识" else "在呢")
        if card.teasing>=50:
            if relationship!="初识" and re.search(r"关心我|担心我|想我没",text):return "少往自己脸上贴金\n饭吃了没"
            if re.search(r"我是不是(?:很)?(?:聪明|天才)",text):return "这事得看证据\n不能你自己当评委"
            if re.search(r"今晚(?:不睡|通宵)|我要熬夜",text):return "怎么 给枕头放年假啊\n困了就去睡"
        if re.fullmatch(r"(?:嗯+|好|好吧|行吧|哦+|知道了)[。！! ]*",text.strip()):return "行"
    return None
