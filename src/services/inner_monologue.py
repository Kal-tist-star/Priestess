"""根据本地规则生成用于提示词的内心独白。"""

from dataclasses import dataclass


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
    """根据情绪、心情和驱动力推断角色当下的反应。"""

    def generate(self, user_msg: str, user_emotion, mood: str,
                 relationship_stage: str, recalled_memory: str,
                 topic_context: str, drive_state: dict = None) -> InnerThought:
        thought = InnerThought()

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
