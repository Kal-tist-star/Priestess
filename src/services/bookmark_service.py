"""对话书签服务 — 标记重要消息为书签

功能：
  - 为消息添加/删除书签
  - 按书签筛选消息
  - 搜索书签内容
  - 书签列表导出

存储：data/memories/{persona}_bookmarks.json
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from ..utils.path_utils import project_root
from ..utils.logger import get_logger

logger = get_logger(__name__)


class BookmarkService:
    """对话书签服务"""

    MAX_BOOKMARKS = 500

    def __init__(self, persona: str):
        self._persona = persona
        self._path = project_root() / "data" / "memories" / f"{persona}_bookmarks.json"
        self._bookmarks: List[Dict] = []
        self._load()

    def add(self, message_id: str, content: str, role: str,
            session_id: str = "", note: str = "") -> Dict:
        """添加书签

        Args:
            message_id: 消息ID（可以是时间戳或索引）
            content: 消息内容（截取前200字）
            role: 消息角色（user/assistant）
            session_id: 会话ID
            note: 用户备注

        Returns:
            书签对象
        """
        # 检查是否已存在
        for bm in self._bookmarks:
            if bm["message_id"] == message_id:
                return bm

        bookmark = {
            "id": f"bm_{len(self._bookmarks) + 1}_{datetime.now().strftime('%H%M%S')}",
            "message_id": message_id,
            "content": content[:200],
            "role": role,
            "session_id": session_id,
            "note": note,
            "created_at": datetime.now().isoformat(),
            "tags": self._auto_tag(content),
        }

        self._bookmarks.append(bookmark)

        # 容量管理
        if len(self._bookmarks) > self.MAX_BOOKMARKS:
            self._bookmarks = self._bookmarks[-self.MAX_BOOKMARKS:]

        self._save()
        return bookmark

    def remove(self, bookmark_id: str) -> bool:
        """删除书签"""
        before = len(self._bookmarks)
        self._bookmarks = [b for b in self._bookmarks if b["id"] != bookmark_id]
        if len(self._bookmarks) < before:
            self._save()
            return True
        return False

    def remove_by_message(self, message_id: str) -> bool:
        """按消息ID删除书签"""
        before = len(self._bookmarks)
        self._bookmarks = [b for b in self._bookmarks if b["message_id"] != message_id]
        if len(self._bookmarks) < before:
            self._save()
            return True
        return False

    def is_bookmarked(self, message_id: str) -> bool:
        """检查消息是否已收藏"""
        return any(b["message_id"] == message_id for b in self._bookmarks)

    def get_all(self, limit: int = 50) -> List[Dict]:
        """获取所有书签（按时间倒序）"""
        return sorted(self._bookmarks, key=lambda x: x["created_at"], reverse=True)[:limit]

    def search(self, query: str) -> List[Dict]:
        """搜索书签内容"""
        query = query.lower()
        results = []
        for bm in self._bookmarks:
            if query in bm["content"].lower() or query in bm.get("note", "").lower():
                results.append(bm)
        return results

    def get_by_tag(self, tag: str) -> List[Dict]:
        """按标签筛选书签"""
        return [bm for bm in self._bookmarks if tag in bm.get("tags", [])]

    def get_stats(self) -> Dict:
        """获取书签统计"""
        if not self._bookmarks:
            return {"total": 0}

        tags = {}
        for bm in self._bookmarks:
            for tag in bm.get("tags", []):
                tags[tag] = tags.get(tag, 0) + 1

        return {
            "total": len(self._bookmarks),
            "user_bookmarked": sum(1 for b in self._bookmarks if b["role"] == "user"),
            "ai_bookmarked": sum(1 for b in self._bookmarks if b["role"] == "assistant"),
            "top_tags": sorted(tags.items(), key=lambda x: -x[1])[:5],
        }

    def _auto_tag(self, content: str) -> List[str]:
        """自动标签"""
        tags = []
        topic_keywords = {
            "游戏": ["游戏", "打", "玩", "开黑"],
            "工作": ["工作", "上班", "加班", "项目"],
            "感情": ["喜欢", "爱", "分手", "在一起"],
            "美食": ["吃", "喝", "好吃", "奶茶"],
            "学习": ["学习", "考试", "作业", "考研"],
            "健康": ["累", "困", "生病", "失眠"],
        }
        for topic, keywords in topic_keywords.items():
            if any(kw in content for kw in keywords):
                tags.append(topic)
        return tags[:3]

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._bookmarks = data.get("bookmarks", [])
        except Exception:
            pass

    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump({
                    "persona": self._persona,
                    "bookmarks": self._bookmarks,
                    "updated": datetime.now().isoformat(),
                }, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
