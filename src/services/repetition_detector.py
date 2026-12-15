"""反重复回复检测器 — 检测 AI 是否在说类似的话

功能：
  - 维护最近 20 条 AI 回复的指纹
  - 检测重复模式（相同开头、相同句式、相同关键词）
  - 检测到重复时返回修改建议

存储：内存（每次启动重建）
"""

import re
from typing import List, Dict, Optional, Set
from ..utils.logger import get_logger

logger = get_logger(__name__)


class RepetitionDetector:
    """反重复回复检测器"""

    HISTORY_SIZE = 20

    def __init__(self):
        self._history: List[str] = []  # 最近的 AI 回复
        self._fingerprints: List[Set[str]] = []  # 每条回复的指纹

    def check(self, response: str, *, record: bool = True, action_threshold: float = .8) -> Dict:
        """检查回复是否重复

        Returns:
            {
                "is_repetitive": bool,
                "similarity": float,     # 与最近回复的最大相似度 0-1
                "pattern": str | None,   # 重复模式描述
                "suggestion": str | None, # 修改建议
            }
        """
        if not response or len(response) < 3:
            if record and response:
                self.remember(response)
            return {"is_repetitive": False, "similarity": 0, "pattern": None,
                    "suggestion": None, "opening_pattern": None, "actionable": False}

        fp = self._extract_fingerprint(response)

        # 与最近的回复比较
        max_sim = 0
        worst_pattern = None

        recent_fps = self._fingerprints[-10:]
        recent_hists = self._history[-10:]
        for i, hist_fp in enumerate(recent_fps):
            sim = self._jaccard_similarity(fp, hist_fp)
            if sim > max_sim:
                max_sim = sim
                worst_pattern = self._detect_pattern(response, recent_hists[i])

        # 也检查开头模式
        opening_pattern = self._check_opening_pattern(response)

        is_repetitive = max_sim > 0.6 or opening_pattern is not None

        suggestion = None
        if is_repetitive:
            suggestion = self._generate_suggestion(response, worst_pattern or opening_pattern)

        if record:
            self.remember(response)

        return {
            "is_repetitive": is_repetitive,
            "similarity": round(max_sim, 4),
            "opening_pattern": opening_pattern,
            "actionable": max_sim > max(.75, min(.85, action_threshold)) or opening_pattern is not None,
            "pattern": worst_pattern or opening_pattern,
            "suggestion": suggestion,
        }

    def remember(self, response: str):
        """生成链路在正式落库后仅记录一次；短答也会打断连续开头。"""
        self._history.append(response)
        self._fingerprints.append(self._extract_fingerprint(response))
        del self._history[:-self.HISTORY_SIZE]
        del self._fingerprints[:-self.HISTORY_SIZE]

    def _extract_fingerprint(self, text: str) -> Set[str]:
        """提取文本指纹（2-gram 集合）"""
        # 清理标点和空格
        clean = re.sub(r'[，。！？、\s…~]+', '', text)
        if len(clean) < 2:
            return {clean}

        # 2-gram
        grams = set()
        for i in range(len(clean) - 1):
            grams.add(clean[i:i+2])

        # 关键词
        keywords = set()
        for word in ["嗯", "哈哈", "哦", "好吧", "呢", "吧", "啊", "嘛"]:
            if word in text:
                keywords.add(word)

        return grams | keywords

    def _jaccard_similarity(self, set1: Set, set2: Set) -> float:
        """Jaccard 相似度"""
        if not set1 or not set2:
            return 0.0
        intersection = len(set1 & set2)
        union = len(set1 | set2)
        return intersection / union if union > 0 else 0.0

    def _detect_pattern(self, current: str, historical: str) -> Optional[str]:
        """检测重复模式"""
        if not historical:
            return None

        # 相同开头（前5个字）
        if current[:5] == historical[:5] and len(current) > 5:
            return f"开头重复: 「{current[:5]}...」"

        # 相同句式（都是以"嗯"开头，都是以"……"结尾等）
        if current.startswith(("嗯", "哦", "啊")) and historical.startswith(("嗯", "哦", "啊")):
            return "语气词开头重复"

        if current.endswith("……") and historical.endswith("……"):
            return "省略号结尾重复"

        # 相同关键词组合
        curr_kw = set(re.findall(r'[一-鿿]{2,4}', current))
        hist_kw = set(re.findall(r'[一-鿿]{2,4}', historical))
        overlap = curr_kw & hist_kw
        if len(overlap) >= 3:
            return f"关键词重复: {'、'.join(list(overlap)[:3])}"

        return None

    def _check_opening_pattern(self, response: str) -> Optional[str]:
        """检查是否连续使用相同开头"""
        recent = self._history[-2:] + [response]
        if len(recent) == 3 and all(len(t) >= 3 for t in recent):
            if all(t[0] in "嗯哦啊呢吧嘛" for t in recent):
                return "连续以语气词开头"
            if len({t[:3] for t in recent}) == 1:
                return "连续以相同短语开头"
        return None

    def _generate_suggestion(self, response: str, pattern: str) -> str:
        """生成修改建议"""
        if not pattern:
            return "换一种说法"

        if "开头重复" in pattern:
            return "换一种开头方式，不要用同样的前几个字"
        elif "语气词开头" in pattern:
            return "不要以语气词开头，直接说内容"
        elif "省略号结尾" in pattern:
            return "不要用省略号结尾，给个明确的回答"
        elif "关键词重复" in pattern:
            return "换一组关键词，不要重复用同样的词"
        elif "连续以" in pattern:
            return "换一种开头方式，不要连续用同样的字开头"
        return "换一种说法，保持意思不变但表达方式不同"
