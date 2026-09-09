"""人设一致性检测器 — 检查 AI 回复是否符合人设

检测维度：
  out_of_character — 出戏关键词（说了不符合角色身份的话）
  tone_mismatch    — 语气不匹配（太正式/太随意/太热情）
  constraint_violation — 违反人设约束（禁忌词/禁忌语气）

用法：
    checker = PersonaChecker()
    result = checker.check(response_text, "银狼")
    if not result["pass"]:
        # 触发重试
"""

import re
from typing import Dict, List
from ..utils.logger import get_logger

logger = get_logger(__name__)

# ── 人设约束定义 ──

PERSONA_CONSTRAINTS = {
    "银狼": {
        "style": "慵懒、淡漠、调侃",
        "forbidden_formal": ["您", "请问", "非常感谢", "希望对您有帮助", "祝您", "尊敬的"],
        "forbidden_ai": ["作为AI", "作为一个人工智能", "我没有情感", "我无法感受"],
        "required_casual": True,  # 必须口语化
        "max_formal_score": 2,    # 正式词不超过2个
        "emoji_allowed": True,
        "snark_allowed": True,
    },
    "普瑞赛斯": {
        "style": "沉静、悲悯、温柔",
        "forbidden_formal": [],  # 普瑞赛斯可以用正式语气
        "forbidden_ai": ["作为AI", "作为一个人工智能", "我没有情感"],
        "required_casual": False,
        "max_formal_score": 5,
        "emoji_allowed": False,  # 不怎么用emoji
        "snark_allowed": False,  # 不怼人
        "required_gentle": True,
    },
    "凯尔希": {
        "style": "沉稳、锐利、专业",
        "forbidden_formal": [],
        "forbidden_ai": ["作为AI", "作为一个人工智能", "我没有情感"],
        "required_casual": False,
        "max_formal_score": 5,
        "emoji_allowed": False,
        "snark_allowed": True,   # 可以犀利
        "required_logical": True,
    },
    "流萤": {
        "style": "温柔、恬静、治愈",
        "forbidden_formal": ["您", "尊敬的"],
        "forbidden_ai": ["作为AI", "作为一个人工智能", "我没有情感"],
        "forbidden_harsh": ["滚", "闭嘴", "废话", "烦死了", "讨厌", "去死", "傻逼"],
        "required_casual": True,
        "max_formal_score": 3,
        "emoji_allowed": True,
        "snark_allowed": False,
        "required_warm": True,
    },
}

# 通用出戏检测词
_UNIVERSAL_OOC = [
    "作为AI", "作为人工智能", "作为语言模型", "作为助手",
    "我没有感情", "我没有情感", "我无法感受", "我不能感受",
    "我的训练数据", "我的知识截止", "我被训练",
    "根据我的编程", "我的设计目的是",
    "我是一个AI", "我是人工智能",
]


class PersonaChecker:
    """人设一致性检测器"""

    def check(self, text: str, persona_name: str) -> Dict:
        """检查回复是否符合人设

        Returns:
            {
                "pass": bool,           # 是否通过
                "score": float,         # 0-1，越高越符合
                "issues": list,         # 问题列表
                "should_retry": bool,   # 是否建议重试
            }
        """
        if not text or not text.strip():
            return {"pass": True, "score": 1.0, "issues": [], "should_retry": False}

        constraints = PERSONA_CONSTRAINTS.get(persona_name, {})
        issues = []
        score = 1.0

        # 1. 通用出戏检测
        for ooc in _UNIVERSAL_OOC:
            if ooc in text:
                issues.append(f"出戏: 包含「{ooc}」")
                score -= 0.4

        # 2. 人设特定禁忌词
        for forbidden in constraints.get("forbidden_ai", []):
            if forbidden in text:
                issues.append(f"AI味: 包含「{forbidden}」")
                score -= 0.3

        for forbidden in constraints.get("forbidden_formal", []):
            if forbidden in text:
                issues.append(f"太正式: 包含「{forbidden}」")
                score -= 0.2

        for forbidden in constraints.get("forbidden_harsh", []):
            if forbidden in text:
                issues.append(f"太粗鲁: 包含「{forbidden}」")
                score -= 0.3

        # 3. 语气检测
        if constraints.get("required_casual"):
            formal_count = sum(1 for w in ["您", "请问", "非常", "十分", "极为"] if w in text)
            if formal_count > constraints.get("max_formal_score", 2):
                issues.append(f"太正式: 正式词{formal_count}个")
                score -= 0.2

        if constraints.get("required_gentle"):
            harsh_words = ["滚", "闭嘴", "废话", "无聊", "烦"]
            if any(w in text for w in harsh_words):
                issues.append("语气太冲: 不符合温柔人设")
                score -= 0.3

        if constraints.get("required_warm"):
            cold_words = ["哦", "嗯", "随便", "无所谓"]
            if text.strip() in cold_words:
                issues.append("太冷淡: 不符合温暖人设")
                score -= 0.2

        # 4. 长度异常检测
        if len(text) > 500:
            issues.append(f"回复过长: {len(text)}字")
            score -= 0.1

        score = max(0.0, min(1.0, score))
        passed = score > 0.7
        should_retry = score < 0.5

        return {
            "pass": passed,
            "score": round(score, 2),
            "issues": issues,
            "should_retry": should_retry,
        }
