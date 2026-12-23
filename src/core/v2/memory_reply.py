"""Small authoritative response paths for state operations and precise recall.

Natural chat continues to use the provider. Explicit, bounded memory writes
and compound typed recall use the data itself, not an LLM assertion.
"""
import re
from .memory_semantics import address_detail,routine_detail,query_facets,facet_matches,explicit_mutation,taste_facet
from .memory_v21 import preference_detail

def pure_memory_write(text):
    if re.search(r"[？?]|另外.{0,5}(?:帮我|你觉得|讲个)|然后.{0,5}(?:帮我|你觉得)",text):return False
    if re.match(r"^(?:请)?记住[：:，, ]*",text):return True
    routine=routine_detail(text)
    if routine and (routine.previous_day or not routine.active):return True
    if re.match(r"^(?:以后|今后)(?:别|不要)(?:再)?(?:叫我|称呼我)",text):return True
    # A correction to an explicit stated preference is a data operation.
    return explicit_mutation(text) and bool(re.search(r"喜欢|讨厌|爱吃|不爱吃",text))

def committed_memory_text(receipts,source,original,planned_count=0):
    confirmed=[x[0] for x in receipts if x[2]=="confirmed" and not x[0].sensitive]
    if not confirmed:
        return "这条还没成为已确认的记忆。你可以在记忆星海核对。" if receipts else "这次没能确认记忆更新；先不假装记住了。"
    if len(confirmed)<max(len(receipts),planned_count):
        return "明确的部分已记下，其余请在记忆星海核对。"
    parts=[]
    for item in confirmed:
        a=address_detail(item.text)
        routine=routine_detail(item.text)
        if a:
            parts.append(f"以后叫你{a.name}" if a.active else "以后不这么叫你")
        elif routine and routine.previous_day:
            parts.append(f"这项安排改为周{routine.day}，周{routine.previous_day}的旧安排已不再作为当前安排")
        elif routine and not routine.active:
            parts.append("这项旧安排已停用")
        else:
            parts.append("「"+item.text[:100]+"」")
    if len(confirmed)==1:
        item=confirmed[0]
        a=address_detail(item.text);routine=routine_detail(item.text)
        if a:return "行，"+parts[0]+"。"
        if routine and routine.previous_day:
            suffix=f"周{routine.day}{routine.period}{routine.activity}。" if routine.period else f"改到周{routine.day}；具体时段没说，就不乱记。"
            return ("行，"+routine.activity+suffix if not routine.period else "行，"+suffix)+"周"+routine.previous_day+"的旧安排已不再作为当前安排。"
        if routine and not routine.active:return "知道啦，这项旧安排停用了。"
        taste=preference_detail(item.text,allow_elliptic=item.kind=="preference")
        if taste:
            facet=taste_facet(item.text)
            verb="吃" if facet=="food" else "喝" if facet=="drink" else ""
            # Source first person refers to the user, not the fictional
            # partner; never turn an acknowledged taste into our own taste.
            return "记住了，你"+taste[0]+verb+taste[1]+"。"
        return "这条记下了："+parts[0]+"。"
    return "改好了，以这次为准："+"；".join(parts)+"。"

def confirmed_recall(turn):
    """Only a narrow multi-facet memory query or an explicitly dated routine.
    Return (text, cited ids), never just a guess based on unverified history."""
    t=turn.current.text
    facets=query_facets(t)
    if not (("address" in facets and any(x in facets for x in ("food","drink","taste"))) or facets==("routine",)):
        return None
    records=[m for m in (*turn.memories,*turn.dialogue_preferences) if
             m.character_id==turn.scope.character_id and m.contact_id==turn.scope.contact_id and
             m.status=="confirmed" and m.origin=="user" and not m.sensitive and m.source_ids]
    used=[];parts=[]
    if "address" in facets:
        addresses=[(m,address_detail(m.text)) for m in records if address_detail(m.text)]
        blocked={a.name for _,a in addresses if not a.active}
        allowed=next(((m,a) for m,a in addresses if a.active and a.name not in blocked),None)
        if allowed:
            m,a=allowed;used.append(m.id);address_text=f"称呼就用{a.name}"
        elif blocked:
            used.extend(m.id for m,a in addresses if not a.active);address_text="你之前拒绝的称呼就不用了；新称呼你还没指定"
        else:address_text="你还没有指定称呼，我就正常跟你说话"
        for facet in ("food","drink","taste"):
            if facet not in facets:continue
            tastes=[(m,preference_detail(m.text,allow_elliptic=True)) for m in records if facet_matches(facet,m.text,m.kind,m.facet)]
            positives=[(m,d) for m,d in tastes if d and d[0]=="喜欢"]
            if positives:
                used.extend(m.id for m,_ in positives)
                parts.append("你说喜欢"+("吃" if facet=="food" else "喝" if facet=="drink" else "")+"、".join(dict.fromkeys(d[1] for _,d in positives)))
            else:
                negatives=[(m,d) for m,d in tastes if d and d[0]=="不喜欢"]
                if negatives:
                    used.extend(m.id for m,_ in negatives);parts.append("只记得你不喜欢"+"、".join(dict.fromkeys(d[1] for _,d in negatives))+"，还没有确认喜欢什么")
                else:parts.append("这一类喜好我暂时想不起")
        parts.append(address_text)
    else:
        day_match=re.search(r"(?:每周|每星期|周)([一二三四五六日天])",t)
        if not day_match:return None
        day=day_match[1].replace("天","日")
        for m in records:
            r=routine_detail(m.text)
            if not r:continue
            if r.previous_day==day:
                used.append(m.id);parts.append(f"你原来周{day}{r.activity}，后来已经说改成周{r.day}")
            elif r.day==day:
                used.append(m.id);parts.append(f"周{day}{r.period}{r.activity}" if r.active else f"你说周{day}已经不再{r.activity}了")
        if not parts:parts=["我现在没找到周"+day+"的已确认安排，不乱猜"]
        elif not any(routine_detail(m.text) and routine_detail(m.text).day==day and routine_detail(m.text).active for m in records):parts.append("周"+day+"现在有什么新安排，我还不知道")
    return "；".join(dict.fromkeys(parts))+"。",tuple(dict.fromkeys(used))
