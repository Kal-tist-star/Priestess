"""对话摘要服务 — 用 AI 压缩旧对话，避免上下文 token 爆炸

策略：
  - 每 30 轮对话触发一次摘要
  - 将前 20 轮总结为一段简短摘要
  - 保留最近 10 轮原始对话
  - 摘要存储在 session 的 metadata 中，重启后不丢失
"""

import copy
from datetime import datetime
from typing import List
from ..models.chat_message import is_silent_reply
from ..utils.logger import get_logger

logger = get_logger(__name__)

# 触发摘要的最小消息数
SUMMARIZE_THRESHOLD = 30
# 保留最近 N 条原始消息
KEEP_RECENT = 15
# 每次摘要的最大消息数
SUMMARIZE_BATCH = 20


class SummaryService:
    """对话摘要服务"""

    @staticmethod
    def should_summarize(session) -> bool:
        """判断是否需要摘要"""
        if not session or not session.messages:
            return False
        # 已经有摘要的情况下，基于上次摘要后的消息数判断
        summary_offset = session.metadata.get("summary_offset", 0) if session.metadata else 0
        total = len(session.messages)
        uns_summarized = total - summary_offset
        return uns_summarized >= SUMMARIZE_THRESHOLD

    @staticmethod
    async def summarize(session, api_client, persona_manager, persona_name: str, *,
                        storage=None, owner_id=None) -> bool:
        """执行对话摘要

        将旧消息压缩为摘要，存储在 session.metadata["summary_text"] 中。
        返回是否成功。
        """
        if not session or not session.messages:
            return False

        from .memory_feedback import summary_view
        original = session
        prior = {k: (session.metadata or {}).get(k) for k in
                 ("summary_offset", "summary_time", "feedback_version")}
        contact = (session.metadata or {}).get("contact_id") or f"owner:{persona_name}"
        if session.persona_id != persona_name or (owner_id and owner_id != contact):
            return False
        rules = storage.memory_rules(persona_name, contact) if storage is not None else []
        session = summary_view(original, rules)
        messages = session.messages
        total = len(messages)
        summary_offset = session.metadata.get("summary_offset", 0) if session.metadata else 0

        # 本次要摘要的消息（从 summary_offset 到 total - KEEP_RECENT）
        end_idx = total - KEEP_RECENT
        if end_idx <= summary_offset:
            return False

        to_summarize = messages[summary_offset:end_idx]
        if len(to_summarize) < 5:
            return False

        # 构建摘要请求
        convo_lines = []
        for msg in to_summarize:
            if is_silent_reply(msg):
                continue
            role = "他" if msg.role == "user" else "你"
            content = msg.content[:100]
            if content and content != "[图片]":
                convo_lines.append(f"{role}: {content}")

        if not convo_lines:
            return False

        # 已有的摘要
        old_summary = session.metadata.get("summary_text", "") if session.metadata else ""

        summary_prompt = (
            "请用 3-5 句简洁的中文总结以下对话的要点。"
            "重点保留：用户提到的关键信息（人名、地点、事件、偏好、情绪变化）、"
            "你们讨论的核心话题、以及任何未完成的事项。"
            "不要复述原话，要提炼关键信息。"
            "不要用'首先''其次'等结构词。直接说要点。\n\n"
        )
        if old_summary:
            summary_prompt += f"之前的摘要：\n{old_summary}\n\n"

        summary_prompt += "需要总结的对话：\n" + "\n".join(convo_lines[-40:])

        try:
            persona = persona_manager.get_persona(persona_name)
            if not persona:
                return False

            analyst = copy.copy(persona)
            analyst.system_prompt = (
                "你是一个对话摘要助手。用简洁的中文总结对话要点。"
                "像记笔记一样，只保留关键信息。用3-5句话。"
            )
            analyst.temperature = 0.2

            result = await api_client.chat(
                messages=[{"role": "user", "content": summary_prompt}],
                persona=analyst,
                scene="compact",
            )

            if not result or len(result.strip()) < 5:
                return False

            # 模型等待期间可能出现新摘要、用户纠错或会话切换。
            if any((original.metadata or {}).get(k) != v for k, v in prior.items()):
                return False
            update = {"summary_text": result.strip(), "summary_offset": end_idx,
                      "summary_time": datetime.now().isoformat()}
            if rules:
                update["feedback_version"] = session.metadata["feedback_version"]
            if storage is not None:
                if rules != storage.memory_rules(persona_name, contact):
                    return False
                if not storage.save_summary_metadata(original, contact, prior, update):
                    return False
            if original.metadata is None:
                original.metadata = {}
            original.metadata.update(update)
            # 索引失败不能影响已保存的会话摘要。
            if storage is not None:
                try:
                    from .keyword_extractor import extract_keywords
                    from .write_gate import WriteGate
                    payload = dict(persona_id=persona_name, session_id=original.id, user_msg=result.strip(),
                                   category="会话摘要", summary_offset=end_idx,
                                   feedback_version=update.get("feedback_version", ""),
                                   **extract_keywords(result.strip()))
                    _, reason, rid = WriteGate(storage).admit_memory(payload, contact, source="summary")
                    if rid is None:
                        logger.warning("摘要索引未保存: %s", reason)
                except Exception:
                    logger.warning("摘要索引失败，保留会话摘要", exc_info=True)

            logger.info(
                f"对话摘要完成: {len(to_summarize)} 条消息 → {len(result)} 字摘要"
            )
            return True

        except Exception as e:
            logger.warning(f"对话摘要失败: {e}")
            return False

    @staticmethod
    def build_messages_with_summary(session) -> List[dict]:
        """构建带摘要的 API 消息列表

        返回: [摘要系统消息, ...最近原始消息]
        """
        if not session or not session.messages:
            return []

        summary_text = session.metadata.get("summary_text", "") if session.metadata else ""
        summary_offset = session.metadata.get("summary_offset", 0) if session.metadata else 0

        # 最近的原始消息
        recent = session.messages[summary_offset:]
        api_messages = [msg.to_api_format() for msg in recent if not is_silent_reply(msg)]

        if summary_text:
            # 插入摘要作为上下文
            summary_msg = {
                "role": "system",
                "content": f"[以下是之前对话的摘要，供你参考]\n{summary_text}"
            }
            api_messages.insert(0, summary_msg)

        return api_messages
