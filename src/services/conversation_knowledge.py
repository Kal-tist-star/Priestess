"""按当前对话选择可用的公开资料和群聊用语。"""

import logging
import re

from .slang_learner import matching_group_slang

logger = logging.getLogger(__name__)

_MAX_PUBLIC_TOPICS = 3
_MAX_GROUP_TERMS = 2


def build_knowledge_context(persona_name, query, storage, group_id):
    """返回本轮背景及注入的群记忆行，供回复后的记忆使用对账。"""
    sections = []
    group_rows = []
    if not query:
        return "", group_rows

    if storage and group_id:
        try:
            group_rows = [row for row in matching_group_slang(storage, persona_name, group_id, query)
                          if row["proactive_use"] != "no" and not row["sensitivity"]][:_MAX_GROUP_TERMS]
        except Exception as exc:
            logger.warning("群聊用语检索失败: %s", exc)
        if group_rows:
            lines = "\n".join(f"- {row['ai_msg']}" for row in group_rows)
            sections.append(f"### 本群用语\n{lines}")

    if persona_name == "大肥鱼":
        from config.dafeiyu_knowledge import TOPICS

        text = query.casefold()
        matched = []
        for topic in TOPICS:
            if any(re.search(re.escape(trigger.casefold()) +
                             (r"(?![a-z0-9])" if trigger[-1].isascii() else ""), text)
                   for trigger in topic.triggers):
                matched.append(f"- {topic.date} {topic.note} 来源 {topic.source}")
        if matched:
            sections.append("### 公开资料\n" + "\n".join(matched[:_MAX_PUBLIC_TOPICS]))

    if not sections:
        return "", group_rows
    return (
        "## 当前话题背景\n"
        "下面是参考资料。群里用这词时优先按本群语境理解。闲聊顺着对方这句话接，不背例句；"
        "只问意思就一句话说清，出处、围观和额外玩笑能省就省。讲事实用资料里的日期，有需要可给来源。"
        "别把资料说成自己刚看过的内容，也别给群词加上资料里没有的规则。\n"
        + "\n".join(sections), group_rows
    )
