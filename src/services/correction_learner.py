"""AI纠错学习器 — 从用户的重新生成/编辑行为中学习

功能：
  - 记录用户重新生成的回复（说明AI回复不满意）
  - 记录用户编辑后重发的消息（说明AI理解有误）
  - 分析纠错模式，提取改进点
  - 注入 prompt 让 AI 避免重复犯错

存储：data/memories/{persona}_corrections.json
"""

import json
from datetime import datetime
from typing import Dict, List
from ..utils.path_utils import data_root
from ..utils.logger import get_logger
from ..utils.synced_json import SyncedJsonState
from ..utils.atomic_json import save_json_atomic

logger = get_logger(__name__)


class CorrectionLearner(SyncedJsonState):
    """AI纠错学习器

    落盘契约（2026-10-21 B 路线第三批）：`_corrections` / `_lessons` 是
    "读旧 + 追加 + 整份覆盖"。桌面端和 QQ 侧都会记纠错，不先刷新就写
    会把对方刚学会的教训整条抹掉 —— 她会在同一个地方反复犯错。
    """

    MAX_CORRECTIONS = 200

    def __init__(self, persona: str):
        self._persona = persona
        self._path = data_root() / "memories" / f"{persona}_corrections.json"
        self._corrections: List[Dict] = []
        self._lessons: List[str] = []  # 提取的教训
        self._file_sig = None
        self._load()
        self._note_signature()

    def record_regeneration(self, user_msg: str, bad_response: str,
                            good_response: str = ""):
        """记录一次重新生成（用户对AI回复不满意）

        Args:
            user_msg: 用户的原始消息
            bad_response: AI生成的但被用户拒绝的回复
            good_response: 重新生成后用户接受的回复（可选）
        """
        self._refresh()   # 写前同步
        correction = {
            "type": "regeneration",
            "user_msg": user_msg[:200],
            "bad_response": bad_response[:200],
            "good_response": good_response[:200] if good_response else "",
            "timestamp": datetime.now().isoformat(),
            "analyzed": False,
        }
        self._corrections.append(correction)
        self._trim()

        # 尝试提取教训（内部会保存）
        self._try_analyze()
        # 如果 _try_analyze 没有触发分析，手动保存
        if not any(not c.get("analyzed") for c in self._corrections[-3:]):
            self._save()

    def record_edit(self, original_msg: str, edited_msg: str):
        """记录一次用户编辑（用户修改了自己发的消息）

        Args:
            original_msg: 用户原始消息
            edited_msg: 用户编辑后的消息
        """
        self._refresh()
        correction = {
            "type": "edit",
            "original_msg": original_msg[:200],
            "edited_msg": edited_msg[:200],
            "timestamp": datetime.now().isoformat(),
            "analyzed": False,
        }
        self._corrections.append(correction)
        self._trim()
        self._save()

    def record_feedback(self, user_msg: str, ai_response: str, feedback: str):
        """记录用户直接反馈（如"太长了""太正式了""不像你"）

        Args:
            user_msg: 用户消息
            ai_response: AI回复
            feedback: 用户反馈
        """
        self._refresh()
        correction = {
            "type": "feedback",
            "user_msg": user_msg[:100],
            "ai_response": ai_response[:100],
            "feedback": feedback[:100],
            "timestamp": datetime.now().isoformat(),
            "analyzed": False,
        }
        self._corrections.append(correction)
        self._trim()

        # 尝试提取教训（内部会保存）
        self._try_analyze()
        if not any(not c.get("analyzed") for c in self._corrections[-3:]):
            self._save()

    def get_lessons(self) -> List[str]:
        """获取已提取的教训"""
        self._refresh()
        return self._lessons[-10:]  # 最近 10 条

    def get_prompt_text(self) -> str:
        """获取注入 prompt 的文本"""
        self._refresh()
        if not self._lessons:
            return ""
        recent = self._lessons[-5:]
        return "## 你之前犯过的错（避免重复）\n" + "\n".join(f"- {l}" for l in recent)

    def get_stats(self) -> Dict:
        """获取纠错统计"""
        self._refresh()
        if not self._corrections:
            return {"total": 0}

        types = {}
        for c in self._corrections:
            t = c["type"]
            types[t] = types.get(t, 0) + 1

        return {
            "total": len(self._corrections),
            "types": types,
            "lessons": len(self._lessons),
            "recent": self._corrections[-3:] if self._corrections else [],
        }

    def _try_analyze(self):
        """分析最近的纠错，提取教训"""
        unanalyzed = [c for c in self._corrections if not c.get("analyzed")]
        if len(unanalyzed) < 3:
            return

        # 简单模式分析
        regens = [c for c in unanalyzed if c["type"] == "regeneration"]
        edits = [c for c in unanalyzed if c["type"] == "edit"]
        feedbacks = [c for c in unanalyzed if c["type"] == "feedback"]

        # 从重新生成中学习
        if len(regens) >= 2:
            # 检查是否回复太长
            long_count = sum(1 for r in regens if len(r.get("bad_response", "")) > 150)
            if long_count >= 2:
                self._add_lesson("回复太长了，尽量简短")

            # 检查是否太正式
            formal_count = sum(1 for r in regens
                              if any(w in r.get("bad_response", "") for w in ["您", "请问", "非常"]))
            if formal_count >= 2:
                self._add_lesson("回复太正式了，要更口语化")

        # 从反馈中学习
        for fb in feedbacks:
            feedback = fb.get("feedback", "")
            if "长" in feedback or "啰嗦" in feedback:
                self._add_lesson("回复要简短")
            elif "正式" in feedback or "客气" in feedback:
                self._add_lesson("不要用敬语，要随意")
            elif "重复" in feedback:
                self._add_lesson("不要重复之前说过的话")
            elif "不像" in feedback or "出戏" in feedback:
                self._add_lesson("保持人设一致")

        # 标记为已分析
        for c in unanalyzed:
            c["analyzed"] = True
        self._save()

    def _add_lesson(self, lesson: str):
        """添加教训（去重）"""
        if lesson not in self._lessons:
            self._lessons.append(lesson)
            # 保留最近 20 条
            if len(self._lessons) > 20:
                self._lessons = self._lessons[-20:]
            logger.info(f"AI纠错学习: {lesson}")

    def _trim(self):
        if len(self._corrections) > self.MAX_CORRECTIONS:
            self._corrections = self._corrections[-self.MAX_CORRECTIONS:]

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._corrections = data.get("corrections", [])
            self._lessons = data.get("lessons", [])
        except Exception:
            pass

    def _save(self):
        try:
            save_json_atomic(self._path, {
                "persona": self._persona,
                "corrections": self._corrections,
                "lessons": self._lessons,
                "updated": datetime.now().isoformat(),
            })
            self._note_signature()
        except Exception:
            pass
