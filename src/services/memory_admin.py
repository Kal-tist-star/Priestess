# -*- coding: utf-8 -*-
"""记忆管理服务（交付 B1）—— 用户对「她记了什么」的查看/删除出口

设计:
· GUI 无关纯逻辑（可测）; 四类记忆统一接口:
    facts     — 事实蒸馏（SQLite memories 表, ai_msg=FACT_AI_MSG 标记, 批次 3）
    core      — 自编辑认知块（core_blocks.json, 批次 5）
    life      — 生活片段（life.json, 批次 6）
    insights  — 反思洞察（memory_service ai_insights, 批次 8A）
· 删除 = 硬删（用户对自身数据的明确处分权）; 每操作返回 (ok, detail)
  供 GUI 提示; 角色隔离按 persona 参数化 —— 多角色/桌宠等未来接入方
  复用同一接口（交付裁决: 留接口）。
"""

from .fact_extractor import FACT_AI_MSG

CATEGORIES = ("facts", "core", "life", "insights")

_CATEGORY_LABELS = {
    "facts": "事实记忆",
    "core": "认知块",
    "life": "生活片段",
    "insights": "反思洞察",
}


def category_label(cat: str) -> str:
    return _CATEGORY_LABELS.get(cat, cat)


class MemoryAdminService:
    def __init__(self, root=None):
        from ..utils.path_utils import data_root
        self._root_is_injected = root is not None
        self._root = root or data_root()
        # 测试隔离: root 注入时 facts 的 StorageService 也指向 tmp db
        # （无参 StorageService() 走真实 data/chats.db）
        self._db_path = str(self._root / "db.sqlite") if self._root_is_injected else None

    def _storage(self):
        from .storage_service import StorageService
        return StorageService(db_path=self._db_path) if self._db_path else StorageService()

    # ── facts（SQLite）──
    def list_facts(self, persona: str, limit: int = 200) -> list:
        try:
            storage = self._storage()
            with storage._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT id, user_msg, timestamp, significance
                    FROM memories
                    WHERE persona_id = ? AND ai_msg = ?
                    ORDER BY timestamp DESC LIMIT ?
                """, (persona, FACT_AI_MSG, limit))
                return [{"id": r[0], "text": r[1], "time": r[2], "sig": r[3]}
                        for r in cursor.fetchall()]
        except Exception:
            return []

    def delete_fact(self, persona: str, memory_id: int) -> tuple:
        try:
            storage = self._storage()
            with storage._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM memories WHERE id = ? AND persona_id = ? AND ai_msg = ?",
                    (memory_id, persona, FACT_AI_MSG))
                conn.commit()
                return (cursor.rowcount > 0, f"已删除事实 #{memory_id}")
        except Exception as e:
            return (False, f"删除失败: {e}")

    def clear_facts(self, persona: str) -> tuple:
        try:
            storage = self._storage()
            with storage._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM memories WHERE persona_id = ? AND ai_msg = ?",
                    (persona, FACT_AI_MSG))
                conn.commit()
                return (True, f"已清空 {cursor.rowcount} 条事实")
        except Exception as e:
            return (False, f"清空失败: {e}")

    # root 始终是运行时 data 根，与生产者使用同一个 memories 目录。
    def _core_path(self, persona: str):
        return self._root / "memories" / f"{persona}_core_blocks.json"

    def _core(self, persona):
        from .core_memory import CoreMemoryBlocks
        return CoreMemoryBlocks(persona, path=self._core_path(persona))

    def list_core(self, persona: str) -> list:
        try:
            return [{"id": f"{block}:{idx}", "text": text, "block": block}
                    for block, rows in self._core(persona).blocks.items()
                    for idx, text in enumerate(rows)]
        except Exception:
            return []

    def delete_core_line(self, persona: str, block: str, index: int) -> tuple:
        try:
            removed = self._core(persona).delete_line(block, index)
            return (True, f"已删除认知「{removed[:30]}」")
        except Exception as e:
            return (False, f"删除失败: {e}")

    def clear_core(self, persona: str) -> tuple:
        try:
            self._core(persona).clear()
            return (True, "认知块已清空")
        except Exception as e:
            return (False, f"清空失败: {e}")

    def _life_path(self, persona: str):
        return self._root / "memories" / f"{persona}_life.json"

    def _life(self, persona):
        from .life_simulator import LifeSimulator
        return LifeSimulator(persona, path=self._life_path(persona))

    def list_life(self, persona: str) -> list:
        try:
            return [{"id": str(i), "text": event["text"], "time": event.get("ts", "")}
                    for i, event in enumerate(self._life(persona).data["events"])]
        except Exception:
            return []

    def delete_life_entry(self, persona: str, index: int) -> tuple:
        try:
            removed = self._life(persona).delete_entry(index)
            return (True, f"已删除片段「{removed[:30]}」")
        except Exception as e:
            return (False, f"删除失败: {e}")

    def clear_life(self, persona: str) -> tuple:
        try:
            self._life(persona).clear()
            return (True, "生活片段已清空")
        except Exception as e:
            return (False, f"清空失败: {e}")

    # ── insights（反思洞察）──
    def _insights_svc(self):
        from .memory_service import MemoryService
        svc = MemoryService()
        # 测试隔离: root 显式注入时同步覆盖 insights 目录
        # （教训 2026-09-21: 函数级 from-import 的 project_root patch 不可达,
        #   曾致测试写进真实 data/memories/银狼.json —— 一律实例属性覆盖）
        if self._root_is_injected:
            svc._dir = self._root / "memories"
            svc._dir.mkdir(parents=True, exist_ok=True)
            svc._cache = {}
        return svc

    def list_insights(self, persona: str) -> list:
        try:
            items = self._insights_svc().get_ai_insights(persona)
            return [{"id": str(i), "text": it.get("text", ""), "time": it.get("time", "")}
                    for i, it in enumerate(items)]
        except Exception:
            return []

    def delete_insight(self, persona: str, index: int) -> tuple:
        try:
            svc = self._insights_svc()
            data = svc._load(persona)
            items = data.get("ai_insights") or []
            if not (0 <= index < len(items)):
                return (False, "索引越界")
            removed = items.pop(index)
            svc._save(persona, data)
            return (True, f"已删除洞察「{removed.get('text', '')[:30]}」")
        except Exception as e:
            return (False, f"删除失败: {e}")

    def clear_insights(self, persona: str) -> tuple:
        try:
            svc = self._insights_svc()
            data = svc._load(persona)
            n = len(data.get("ai_insights") or [])
            data["ai_insights"] = []
            svc._save(persona, data)
            return (True, f"已清空 {n} 条洞察")
        except Exception as e:
            return (False, f"清空失败: {e}")

    # ── 统一入口（GUI/未来接入方用）──
    def list_category(self, persona: str, category: str) -> list:
        if category == "facts":
            return self.list_facts(persona)
        if category == "core":
            return self.list_core(persona)
        if category == "life":
            return self.list_life(persona)
        if category == "insights":
            return self.list_insights(persona)
        return []

    def delete_entry(self, persona: str, category: str, entry_id: str) -> tuple:
        """entry_id 语义: facts=整数 id; core=block:idx; life/insights=行号"""
        if category == "facts":
            try:
                return self.delete_fact(persona, int(entry_id))
            except ValueError:
                return (False, "非法事实 id")
        if category == "core":
            block, _, idx = entry_id.partition(":")
            try:
                return self.delete_core_line(persona, block, int(idx))
            except ValueError:
                return (False, "非法认知块索引")
        if category == "life":
            return self.delete_life_entry(persona, int(entry_id))
        if category == "insights":
            return self.delete_insight(persona, int(entry_id))
        return (False, f"未知类别: {category}")

    def clear_category(self, persona: str, category: str) -> tuple:
        if category == "facts":
            return self.clear_facts(persona)
        if category == "core":
            return self.clear_core(persona)
        if category == "life":
            return self.clear_life(persona)
        if category == "insights":
            return self.clear_insights(persona)
        return (False, f"未知类别: {category}")
