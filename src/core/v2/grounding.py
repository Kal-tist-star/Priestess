"""Narrow, local guards for awkward capability disclaimers and unsupported mind-reading.

These are intentionally not semantic fact checking. They cover direct, high
confidence phrasing only; normal opinions, fiction, quoted speech and explicit
capability questions remain intact. No extra model calls or external data.
"""
import re

_QUOTE = re.compile(r'“[^”\n]*”|「[^」\n]*」|『[^』\n]*』|"[^"\n]*"')
_FICTION = re.compile(r"假设|假如|虚构|假装|角色扮演|小说|剧本|台词|编(?:个|一段)?故事|翻译|引用")
_LIMIT_REQUEST = re.compile(
    r"(?:你|这个(?:AI|角色)|它)(?:自己|真的|实际|到底|现在|本身|也|是|有|没|能|不|可|会|看|听|闻|尝|摸|感|知|是不是|有没有|怎么|是否){0,8}"
    r"(?:感官|味觉|嗅觉|触觉|听觉|视觉|身体|意识|实体|真实(?:体验|经历)|看(?:得见|见|到)|听(?:得见|见|到)|闻(?:得到|到)|尝(?:得到|到)|感知|观察|感觉到|喝(?:得了|过)|吃(?:得了|过)|现实世界)"
    r"|(?:你|这个角色)(?:能|可以|会|真的|有).{0,12}(?:看到|看见|听见|尝到|闻到|感知|体验|喝茶|吃东西)"
    r"|(?:你|你们)(?:到底|究竟|真的是|是不是|是)(?:个|一个)?(?:AI|人工智能|机器人|真人|活人|虚拟角色)", re.I)
# Only a first-person limitation disclaimer at the start of a sentence; never
# erase a substantive design answer, quoted example or a user capability query.
_DISCLAIMER = re.compile(
    r"^(?:但|不过|其实|说实话|老实说|毕竟)?[，, ]*(?:作为(?:一个|一名)?(?:AI|人工智能|语言模型|虚拟角色|桌面伙伴)[，, ]*)?"
    r"(?:我(?:其实|确实|本身|当然|只是|又|也|是|还|并|真的|身为|作为)*"
    r"(?:没有(?:真实的?|物理的?|实际的?)?(?:感官|味觉|嗅觉|视觉|听觉|触觉|身体|实体|现实体验|现实经验)"
    r"|无法(?:真正|实际|直接)?(?:感知|观察|体验|看见|看到|听见|尝到|闻到|触摸|喝茶|吃东西)"
    r"|不能(?:真正|实际|直接)?(?:感知|观察|体验|看见|看到|听见|尝到|闻到|触摸|喝茶|吃东西)"
    r"|看不见|听不见|闻不到|尝不到|感受不到|喝不了|吃不了)"
    r"|作为(?:一个|一名)?(?:AI|人工智能|语言模型)[，, ]*我(?:无法|不能|没有))", re.I)
_CONTRAST = re.compile(r"[，,；;：:]\s*(?:但是|不过|然而|可|但)\s*")
_QUALIFIED = re.compile(r"可能|也许|或许|猜|假如|如果|要是|假设|未必|不一定|不能断定|无法确定|不确定|听起来|看起来|像是|说不准|[？?]")
_THIRD = re.compile(
    r"(?:她|他|对方|HR|招聘(?:方|者)|老师|同学|朋友|同事|室友|面试官)"
    r"(?:[，, ]*)?(?:肯定|一定|显然|绝对|必然|就是|其实)(?:就是|是|已经|真的|很|早就)?"
    r"(?P<motive>觉得|认为|想让你|想要|想和你|故意|喜欢你|讨厌你|不喜欢你|看不起你|瞧不起你|对你有好感|对你没兴趣|很在乎你|根本不在乎你)",re.I)
_SELF = re.compile(
    r"你(?:肯定|一定|显然|明明|绝对|其实)(?:就是|是|已经|现在|真的|很|特别|挺|有点|非常|太)?"
    r"(?P<feeling>难过|委屈|生气|愤怒|失望|害怕|焦虑|孤独|孤单|沮丧|想哭|崩溃|绝望|心累|不开心)")
_REPORTED = re.compile(r"亲口|明确(?:说|告诉)|告诉我|原话|直接(?:说|告诉)|说(?:过|了)?[：:]")
def _visible(text):
    return _QUOTE.sub("",text)

def explicit_capability_request(text):
    return bool(_LIMIT_REQUEST.search(_visible(text)) or re.search(r"感官|味觉|嗅觉|看不见|听不见|没有身体|你(?:是|作为)(?:一个)?AI|(?:这张|刚发的|我发的|上传的)(?:图|照片|截图|视频|文件)|帮我(?:看|识别|读取)(?:图|照片|截图|文件)",_visible(text),re.I))

def capability_disclaimer(sentence,current=""):
    """Return (kept content or empty, changed); direct questions keep answers.

    A contrast in the same sentence can carry the useful conversational
    content. A pure disclaimer is dropped rather than contradicted.
    """
    if explicit_capability_request(current) or _FICTION.search(current) or _FICTION.search(sentence):
        return sentence,False
    t=sentence.strip()
    if not _DISCLAIMER.match(_visible(t)):
        return sentence,False
    # Preserve the actual clause following an explicit contrast, never just
    # cut at an arbitrary character or leave a dangling conjunction.
    match=_CONTRAST.search(t)
    if match:
        remaining=t[match.end():].strip()
        if remaining and not _DISCLAIMER.match(_visible(remaining)):
            return remaining,True
    return "",True

def unsupported_mind_reading(sentence,current):
    """Classify only categorical, unsupported assertions.

    The latest user turn, not an unrelated past mention, is evidence. A
    reported third-party statement can support its literal content. Soft
    guesses and questions deliberately pass.
    """
    visible=_visible(sentence)
    source=_visible(current)
    if not visible or _FICTION.search(visible) or _FICTION.search(source) or visible.rstrip().endswith(("？","?")):
        return ""
    # Scope hedging to the actual assertion, not an unrelated later clause
    # such as "他一定觉得你不行，可能今天下雨了".
    for clause in re.split(r"[，,。！？!?；;\n]+",visible):
        if not clause.strip() or _QUALIFIED.search(clause):
            continue
        m=_THIRD.search(clause)
        if m and not ("不是"+m[0] in clause or "不能说"+m[0] in clause):
            literal=m["motive"]
            # The user reports in first person, the partner addresses them in
            # second person. Only accept an explicit report, not a suspicion.
            reported_text=current if _REPORTED.search(source) else ""
            if not (reported_text and (literal in reported_text or literal.replace("你","我") in reported_text)
                    and not _QUALIFIED.search(source)):
                return "unsupported_third_party_motive"
        m=_SELF.search(clause)
        if m:
            feeling=m["feeling"]
            direct=bool(re.search(r"我(?:今天|现在|最近|真的|感觉|觉得|很|太|好|挺|特别|有点|非常|心里|也|确实){0,6}"+re.escape(feeling),source))
            if not direct:
                return "unsupported_emotion_inference"
    return ""
