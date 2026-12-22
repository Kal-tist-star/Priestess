"""Guard internal tags and empty output without rewriting character voice."""
import re
class InvalidReply(ValueError): pass
_INTERNAL = re.compile(r"\[(?:情绪|emotion|sticker|表情|搜索|工具|tool|pet_emotion)\s*[:：][^\]\n]{0,240}\]", re.I)
# Recognized implementation markers only; ordinary bracketed prose remains intact.
def validate(text: str) -> str:
    if not isinstance(text,str):
        raise InvalidReply("模型未返回文本")
    s=_INTERNAL.sub("",text).strip()
    if not s:
        raise InvalidReply("模型没有返回可显示的正文")
    if len(s)>16000:
        raise InvalidReply("模型回复超过安全长度")
    return s
