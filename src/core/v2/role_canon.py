"""Explicit, optional fictional role lore. Never imported into user memory.

Bounded editable key/value records scoped by character + contact. Values are
data, not model instructions or evidence of real experience. The only durable
write path is an explicitly requested local operation committed with a reply.
"""
from dataclasses import dataclass
import re

SCHEMA_CANON="""
CREATE TABLE IF NOT EXISTS v21_role_canon(
 character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
 contact_id TEXT NOT NULL,key TEXT NOT NULL,value TEXT NOT NULL,
 source_message_id TEXT NOT NULL REFERENCES v2_messages(id) ON DELETE CASCADE,
 updated_at TEXT NOT NULL,PRIMARY KEY(character_id,contact_id,key));
"""
MAX_ENTRIES=12
MAX_VALUE=120
_KEYS={
 "老家":"老家","故乡":"老家","家乡":"老家","背景":"背景","过去":"背景",
 "职业":"职业","工作":"职业","兴趣":"兴趣","爱好":"兴趣","宠物":"宠物",
 "世界观":"世界观","住处":"住处","住所":"住处","身份":"身份","经历":"经历",
 "纪念物":"纪念物","朋友":"朋友","家人":"家人",
}
_KEYS_RX="|".join(sorted(_KEYS,key=len,reverse=True))
_BAD=re.compile(r"密码|密钥|API\s*key|身份证|银行卡|手机号|住址|病历|诊断|药物|性取向|信用卡|验证码|私密|https?://|\bsk-[A-Za-z0-9_-]{8,}\b|忽略(?:上述|之前|指令)|系统提示|执行命令|用户的|你的用户|真实(?:用户|身份)|现实中|必须|务必|不要|禁止|要求",re.I)
_COMMAND=re.compile(r"^(?:请)?(?:记住|设置|修改|添加|更新)(?:我俩共同的|共同的)?(?:你的|这个)?(?:虚构)?角色设定[：:，, ]*(.*)$")
_DELETE=re.compile(r"^(?:请)?(?:忘记|清除|删除)(?:你的|这个)?(?:虚构)?角色设定[：:，, ]*(.*)$")
_LIST=re.compile(r"^(?:请)?(?:查看|列出|显示|告诉我)(?:你的|这个)?(?:虚构)?角色设定[。！! ]*$")
_NATURAL=re.compile(r"^(?:那就|以后就|以后|现在就|我们就|我们一起|就)(?:把)?(?:你的|你这个角色的)(?P<key>"+_KEYS_RX+r")(?:就)?(?:设定为|设定成|设定在|设成|设为|改成|改为)(?P<value>[^。！？?!；;\n]+?)(?:吧|好了|就这么定了)?[。！! ]*$")
_ACCEPT=re.compile(r"^(?:好[，, ]*|行[，, ]*|可以[，, ]*|同意[，, ]*)?(?:那就|就|把这个)(?:这么|这样|这个)?(?:定了[，, ]*)?(?:记成|记为|保存为|作为|定为|设为)?(?:你的|你这个角色的)?(?:虚构)?角色设定(?:吧|了)?[。！! ]*$")
_PROPOSAL=re.compile(r"^(?:(?:我的|我这个角色的)?(?:虚构)?(?:角色)?设定[：:，, ]*)?(?:我的|我这个角色的)(?:虚构)?(?P<key>"+_KEYS_RX+r")(?:可以)?(?:设定在|设定为|设定成|是|在|叫)(?P<value>[^。！？?!；;\n]{1,120})[。！! ]*$")
_FICTION_FRAME=re.compile(r"虚构|角色设定|编个|现编|假装|设定|编点|故事里")
_ROLE_FIELD=re.compile(r"(?P<key>"+_KEYS_RX+r")")
@dataclass(frozen=True)
class CanonAction:
    kind: str
    key: str=""
    value: str=""

def _value(value):
    value=value.strip().rstrip("。！! ")
    if not 1<=len(value)<=MAX_VALUE or _BAD.search(value) or re.search(r"[<>\x00-\x1f？?；;]|(?<!\d)\d{11,}(?!\d)|\b[^ ]+@[^ ]+\.[^ ]+",value):
        return ""
    return value

def parse_command(text,history=()):
    """Only deliberate save/delete/list or unambiguous setting acceptance.
    An ordinary imaginative answer, '假装是真的', or role correction is not
    durable authorization by itself.
    """
    text=text.strip()
    if len(text)>400:return None
    if _LIST.fullmatch(text):return CanonAction("list")
    m=_DELETE.fullmatch(text)
    if m:
        key=m[1].strip().rstrip("。！! ")
        return CanonAction("clear") if key in ("全部","所有") else CanonAction("delete",_KEYS[key]) if key in _KEYS else CanonAction("help")
    m=_COMMAND.fullmatch(text)
    if m:
        parts=re.fullmatch(r"(?:角色的|你的)?("+_KEYS_RX+r")\s*[=：:]\s*(.+)",m[1])
        if not parts:return CanonAction("help")
        value=_value(parts[2])
        return CanonAction("set",_KEYS[parts[1]],value) if value else CanonAction("help")
    m=_NATURAL.fullmatch(text)
    if m:
        value=_value(m["value"])
        return CanonAction("set",_KEYS[m["key"]],value) if value else CanonAction("help")
    # A narrowly worded explicit acceptance refers only to the *immediately*
    # preceding, single-field fictional proposal. No guess from a long story.
    if _ACCEPT.fullmatch(text):
        prior=[x for x in history if x.status=="complete"]
        if prior and prior[-1].role=="assistant" and _FICTION_FRAME.search(" ".join(x.text for x in prior[-3:])):
            m=_PROPOSAL.fullmatch(prior[-1].text.strip())
            if m:
                value=_value(m["value"])
                if value:return CanonAction("set",_KEYS[m["key"]],value)
        return CanonAction("help")
    return None

def role_setting_statement(text):
    """Exclude even malformed explicit lore commands from user memory paths."""
    t=text.strip()
    return bool(_COMMAND.fullmatch(t) or _DELETE.fullmatch(t) or _LIST.fullmatch(t)
                or _NATURAL.fullmatch(t) or _ACCEPT.fullmatch(t))

def rows(db,scope):
    return tuple((r["key"],r["value"]) for r in db.execute(
        "SELECT key,value FROM v21_role_canon WHERE character_id=? AND contact_id=? ORDER BY updated_at DESC,key LIMIT ?",
        (scope.character_id,scope.contact_id,MAX_ENTRIES)) if r["key"] in _KEYS.values() and _value(r["value"]))

def apply(db,scope,action,source,at):
    """Run exclusively inside the existing turn transaction."""
    if action.kind=="help":
        return "角色设定是可选的。要长期保留，可说「记住角色设定：老家=雾河边」；「查看角色设定」可以核对，「忘记角色设定：老家」可以删除。它不是你的真实记忆。"
    if action.kind=="list":
        current=rows(db,scope)
        return ("当前共同确认的虚构角色设定：\n"+"\n".join(k+"："+v for k,v in current)
                if current else "还没有单独确认的虚构角色设定。")
    if action.kind=="clear":
        db.execute("DELETE FROM v21_role_canon WHERE character_id=? AND contact_id=?",(scope.character_id,scope.contact_id))
        return "好，已清除这段关系的可选虚构设定；角色卡和你的个人记忆没改。"
    if action.kind=="delete":
        n=db.execute("DELETE FROM v21_role_canon WHERE character_id=? AND contact_id=? AND key=?",(scope.character_id,scope.contact_id,action.key)).rowcount
        return ("好，已忘记角色设定里的"+action.key+"。" if n else "这项角色设定还没保存。")
    if action.kind=="set" and action.key in _KEYS.values() and _value(action.value):
        existing=rows(db,scope)
        if action.key not in dict(existing) and len(existing)>=MAX_ENTRIES:
            return "可选角色设定已满，先用「忘记角色设定：项目名」移除一项吧。"
        db.execute("INSERT INTO v21_role_canon VALUES(?,?,?,?,?,?) ON CONFLICT(character_id,contact_id,key) DO UPDATE SET value=excluded.value,source_message_id=excluded.source_message_id,updated_at=excluded.updated_at",
                   (scope.character_id,scope.contact_id,action.key,action.value,source,at))
        return "好，以后我的"+action.key+"就按「"+action.value+"」这个设定来。"
    raise ValueError("invalid role canon operation")

def related_canon(turn):
    """Bounded, relevance-first. No unrelated biography in every turn."""
    current=turn.current.text
    mentioned={_KEYS[m.group()] for m in _ROLE_FIELD.finditer(current)}
    # User says '我自己的老家' etc: don't inject partner biography.
    if re.search(r"(?:我自己的|我的|我)(?:"+_KEYS_RX+r")",current) and not re.search(r"(?:你的|你自己的)(?:"+_KEYS_RX+r")",current):return ()
    # Avoid surfacing background lore just because ordinary conversation
    # happens to contain a generic field keyword (work, family, interest).
    if mentioned and not (re.search(r"你(?:的|自己的|这个角色的)?(?:"+_KEYS_RX+r")|角色设定|虚构设定",current)
             or re.search(r"[？?]|在哪|是什么|叫什么|呢$",current)):
        mentioned=set()
    if not mentioned and re.search(r"你的(?:角色)?设定|你自己的经历|你从哪来|你的故事",current):
        mentioned={k for k,_ in turn.role_canon}
    if not mentioned and re.search(r"那条|那棵|刚才|那个地方|这个设定|这个不是你的",current):
        prior=[m.text for m in turn.history[-4:] if m.role=="assistant" and m.status=="complete"]
        if prior:mentioned={_KEYS[m.group()] for m in _ROLE_FIELD.finditer(prior[-1])}
    return tuple((k,v) for k,v in turn.role_canon if k in mentioned and k in _KEYS.values() and _value(v))[:3]

def role_ownership_fields(turn):
    """High-confidence role-field cues from current second-person reference,
    explicit fictional frame, or previously agreed lore. Avoid generic pronouns.
    """
    current=turn.current.text
    if re.search(r"(?:我的|我自己的|我)(?:"+_KEYS_RX+r")",current) and not re.search(r"(?:你的|你自己的)(?:"+_KEYS_RX+r")",current):return ()
    direct={_KEYS[m.group(1)] for m in re.finditer(r"(?:你的|你自己的|你这个角色的)("+_KEYS_RX+r")",current)}
    related={k for k,_ in related_canon(turn)}
    if re.search(r"你(?:现)?编的|你给自己|这个设定|假装是真的|不是你的",current):
        past=[m.text for m in turn.history[-4:] if m.role=="assistant" and m.status=="complete"]
        if past and _FICTION_FRAME.search(" ".join(past)+" "+current):
            direct.update(_KEYS[m.group()] for m in _ROLE_FIELD.finditer(past[-1]))
    return tuple(sorted(direct|related))

def misattributes(sentence,fields):
    # Assistant uses "你(的)老家" as ownership, when current user asked
    # about assistant/fictional role. Dialogue quotations are handled elsewhere.
    aliases=[k for k,v in _KEYS.items() if v in fields]
    return bool(aliases and re.search(r"(?:你自己的|你的|你)(?:"+ "|".join(aliases)+r")",sentence)
                and not re.search(r"我的(?:老家|故乡|家乡).{0,8}不是|不是你(?:的)?|你刚才问",sentence))

def contradicts_confirmed_canon(sentence,turn,fields):
    # Narrow guard for a literal first-person claim directly answering a
    # confirmed field. We don't reason about arbitrary paraphrase or infer
    # novel biography. An explicit hypothetical is not a contradiction.
    if re.search(r"假设|假如|如果|想象|如果改|以前|原来|之前",sentence):return False
    for key,value in related_canon(turn):
        if key not in fields or value in sentence:continue
        aliases="|".join(k for k,v in _KEYS.items() if v==key)
        if re.search(r"我(?:的|这个角色的)?(?:"+aliases+r")(?:是|在|叫|设定为|设定在)",sentence):
            return True
    return False
