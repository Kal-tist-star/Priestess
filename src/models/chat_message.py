"""聊天消息数据模型"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Any


def is_silent_reply(message) -> bool:
    """识别未发言的助手回合，兼容旧会话里的占位消息。"""
    return (getattr(message, "role", None) == "assistant"
            and (bool((message.metadata or {}).get("silence"))
                 or message.content == "[已读不回]"))


@dataclass
class ChatMessage:
    """聊天消息"""

    role: str  # "user", "assistant", "system"
    content: str
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "role": self.role,
            "content": self.content,
            "timestamp": self.timestamp.isoformat(),
            "metadata": self.metadata
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ChatMessage':
        """从字典创建"""
        return cls(
            role=data["role"],
            content=data["content"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            metadata=data.get("metadata", {})
        )

    def to_api_format(self) -> Dict[str, str]:
        """转换为API需要的格式"""
        content = self.content
        description = (self.metadata or {}).get("image_description")
        if self.role == "user" and description:
            content += f"\n\n[用户图片内容: {description}]"
            meaning = self.metadata.get("sticker_meaning") or {}
            emotions = meaning.get("emotion") if isinstance(meaning, dict) else None
            if isinstance(emotions, list) and emotions:
                content += f"[对方发来的表情包像在表达：{'、'.join(map(str, emotions))}]"
            else:
                content += "[只依据可见内容，看不懂就问，不要装懂]"
        elif self.role == "user" and ((self.metadata or {}).get("image_base64")
                                     or (self.metadata or {}).get("user_sent_image")):
            content += "\n\n[对方发来了图片，但你没看清内容，不要猜测，可以询问]"
        return {"role": self.role, "content": content}

    def __str__(self) -> str:
        """字符串表示"""
        time_str = self.timestamp.strftime("%H:%M:%S")
        return f"[{time_str}] {self.role}: {self.content[:50]}..."


@dataclass
class ChatSession:
    """聊天会话"""

    id: str
    title: str
    persona_id: str
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    messages: list[ChatMessage] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def add_message(self, message: ChatMessage):
        """添加消息"""
        self.messages.append(message)
        self.updated_at = datetime.now()

    def get_last_n_messages(self, n: int = 10) -> list[ChatMessage]:
        """获取最后n条消息"""
        return self.messages[-n:] if self.messages else []

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "title": self.title,
            "persona_id": self.persona_id,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "messages": [msg.to_dict() for msg in self.messages],
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ChatSession':
        """从字典创建"""
        session = cls(
            id=data["id"],
            title=data["title"],
            persona_id=data["persona_id"],
            created_at=datetime.fromisoformat(data["created_at"]),
            updated_at=datetime.fromisoformat(data["updated_at"]),
            metadata=data.get("metadata", {}),
        )
        session.messages = [ChatMessage.from_dict(msg) for msg in data.get("messages", [])]
        return session
