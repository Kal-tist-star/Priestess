"""内心独白生成器 — 回复前的私人思考

在生成回复之前，先用一个小型/快速的API调用生成内心独白：
  - 他怎么理解用户的话和情绪？
  - 他内心有什么感觉？
  - 他想通过回复达到什么？

内心独白不会被用户看到，而是作为上下文注入到主系统提示词中，
让LLM在生成回复时有一个更清晰的情境理解。

使用 temperature=0.4（低于回复温度，确保准确的情境感知）。
失败时优雅降级（返回None，不影响主流程）。
"""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class InnerThought:
    """内心独白结果"""
    situational_read: str = ""       # 情境理解
    emotional_response: str = ""     # 内心情感反应
    conversational_goal: str = ""    # 对话目标
    confidence: float = 0.5          # 置信度 0-1

    def to_prompt_text(self) -> str:
        """转换为可注入系统提示词的文本"""
        parts = []
        if self.situational_read:
            parts.append(f"你心想：{self.situational_read}")
        if self.emotional_response:
            parts.append(f"你的感觉：{self.emotional_response}")
        if self.conversational_goal:
            parts.append(f"你想通过这次回复：{self.conversational_goal}")
        return "\n".join(parts) if parts else ""


class InnerMonologueGenerator:
    """内心独白生成器

    使用compact API调用（max_tokens=200，低温度）生成内心独白。
    输入压缩为~400 tokens的上下文。
    """

    PROMPT_TEMPLATE = (
        "你正在进行内心独白。这不是回复用户，而是你在脑中的自言自语。\n\n"
        "情境：\n"
        "- 用户刚才说：{user_msg}\n"
        "- 用户情绪：{user_emotion}\n"
        "- 你的心情：{mood}\n"
        "- 你们的关系：{relationship}\n"
        "- 最近的记忆：{memory_context}\n"
        "- 当前话题：{topic}\n\n"
        "请在脑中进行3句话以内的内心独白（中文），不要加「我觉得」「我认为」前缀：\n"
        "1. 你怎么理解他刚才说的话和情绪？（1句）\n"
        "2. 你内心有什么感觉？（1句）\n"
        "3. 你想通过这次回复达到什么效果？（1句）\n\n"
        "直接写内心想法，就像脑中自言自语。"
    )

    def __init__(self):
        pass

    def generate(self, user_msg: str, user_emotion, mood: str,
                 relationship_stage: str, recalled_memory: str,
                 topic_context: str, drive_state: dict = None) -> InnerThought:
        """生成内心独白（同步版本——返回结构但不调用API）

        实际的API调用在 chat_manager 中异步完成。
        这里只构建prompt，由调用方执行API调用后解析结果。

        Returns:
            InnerThought 对象，字段填充为None表示需要异步调用填充
        """
        thought = InnerThought()

        # 压缩用户消息
        short_msg = user_msg[:200]

        # 基础情境理解（基于规则的快速判断）
        emotion_text = getattr(user_emotion, 'discrete', '中性') if user_emotion else '中性'
        valence = getattr(user_emotion, 'valence', 0.0) if user_emotion else 0.0

        # 快速情境阅读
        if valence < -0.3:
            thought.situational_read = "他心情不太好，不是在冲我来，但需要我接住"
        elif valence > 0.3:
            thought.situational_read = "他心情不错，可以一起开心"
        else:
            thought.situational_read = "他看起来普普通通，正常聊"

        # 情感反应
        if mood == "happy":
            thought.emotional_response = "心情还行，想多聊两句"
        elif mood == "annoyed":
            thought.emotional_response = "有点烦，不太想说话"
        elif mood == "cold":
            thought.emotional_response = "没什么感觉，随便回"
        elif mood == "lonely":
            thought.emotional_response = "终于有人来了，想多缠一会"
        else:
            thought.emotional_response = "平静，该怎样就怎样"

        # 对话目标
        if drive_state:
            if drive_state.get("curiosity", 0) > 0.6:
                thought.conversational_goal = "多了解他一些"
            if drive_state.get("playfulness", 0) > 0.6:
                thought.conversational_goal = "想逗他一下"
            if drive_state.get("protectiveness", 0) > 0.6:
                thought.conversational_goal = "想让他感觉好一点"

        if not thought.conversational_goal:
            thought.conversational_goal = "自然地接住他的话，像朋友聊天一样"

        thought.confidence = 0.7  # 基于规则的置信度
        return thought

    def build_prompt(self, user_msg: str, user_emotion, mood: str,
                     relationship_stage: str, recalled_memory: str,
                     topic_context: str, drive_state: dict = None) -> str:
        """构建内心独白的API prompt（供LLM驱动的更深层独白）"""
        emotion_text = getattr(user_emotion, 'discrete', '中性') if user_emotion else '中性'
        rel_map = {"stranger": "刚认识", "acquaintance": "有点熟了", "friend": "朋友",
                   "close": "很亲密", "bestie": "无话不谈"}
        rel_text = rel_map.get(relationship_stage, relationship_stage)

        drive_text = ""
        if drive_state:
            bits = []
            if drive_state.get("curiosity", 0) > 0.6:
                bits.append("很好奇")
            if drive_state.get("playfulness", 0) > 0.6:
                bits.append("想逗他")
            if drive_state.get("protectiveness", 0) > 0.6:
                bits.append("想保护他")
            drive_text = "，".join(bits) if bits else "平常心"

        return self.PROMPT_TEMPLATE.format(
            user_msg=user_msg[:300],
            user_emotion=emotion_text,
            mood=mood,
            relationship=rel_text,
            memory_context=recalled_memory[:200] if recalled_memory else "无特别记忆",
            topic=topic_context[:100] if topic_context else "无特定话题",
        )
