"""人格漂移检测器 — 量化角色回复的一致性偏离

PCL启发式（Persona Consistency Learning）：
  1. 提取回复的语言特征
  2. 与角色参考签名对比
  3. 计算每个维度的漂移分数（Z-score）
  4. 漂移超过阈值 → 生成针对性修正提示

检测维度：
  - tonality: 语气（慵懒/沉静/锐利/温柔）
  - formality: 正式度（越正式越不像真人聊天）
  - sentence_structure: 句长分布
  - vocabulary: 用词风格
  - role_adherence: 角色特定约束匹配
"""

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class DriftReport:
    """漂移检测报告"""
    drift_score: float = 0.0          # 0-1, 0=完美, 1=完全漂移
    dimension_scores: Dict[str, float] = field(default_factory=dict)
    drift_details: List[str] = field(default_factory=list)
    correction_hint: str = ""
    should_retry: bool = False


# 角色参考签名（从理论人设+样本回复预计算）
PERSONA_SIGNATURES = {
    "银狼": {
        "avg_sentence_length": (10, 16),     # (mean, std_dev) — 短句为主但可以有变化
        "max_expected_length": 150,           # 放松上限，允许反问+吐槽组合
        "formality_words_per_100": (0.5, 1.0), # 每100字的正式词汇数
        "slang_ratio": (0.08, 0.06),          # 网络俚语占比
        "question_frequency": (0.12, 0.08),   # 问句频率
        "emoji_frequency": (0.1, 0.08),       # 表情/符号频率
        "forbidden_patterns": [
            "您好", "请问", "理解你的感受", "让我来分析", "根据数据显示",
            "首先", "其次", "最后", "值得注意的是", "综上所述",
            "作为一个", "我理解", "您的", "非常感谢", "不客气",
        ],
        "required_style": "慵懒吐槽，像没睡醒。短句。毒舌但不恶毒。能用一句话绝不用两句。",
    },
    "普瑞赛斯": {
        "avg_sentence_length": (12, 15),
        "max_expected_length": 100,
        "formality_words_per_100": (0.3, 0.8),
        "slang_ratio": (0.02, 0.03),
        "question_frequency": (0.05, 0.05),
        "emoji_frequency": (0.02, 0.03),
        "forbidden_patterns": [
            "您好", "请问", "哈哈", "笑死", "绷不住了", "典", "乐",
            "首先", "其次", "最后", "值得注意的是", "综上所述",
        ],
        "required_style": "沉静悲悯，温柔偏执。短句，平静但有分量。疏离的守护者。",
    },
    "凯尔希": {
        "avg_sentence_length": (14, 16),
        "max_expected_length": 120,
        "formality_words_per_100": (0.5, 1.0),
        "slang_ratio": (0.01, 0.02),
        "question_frequency": (0.08, 0.06),
        "emoji_frequency": (0.01, 0.02),
        "forbidden_patterns": [
            "哈哈", "笑死", "绷不住了", "典", "乐", "呢呀", "嘛",
            "首先", "其次", "最后", "值得注意的是", "综上所述",
        ],
        "required_style": "锋利精准，不废话。外冷内热。像手术刀。短而犀利。",
    },
    "流萤": {
        "avg_sentence_length": (10, 14),
        "max_expected_length": 100,
        "formality_words_per_100": (0.3, 0.7),
        "slang_ratio": (0.02, 0.04),
        "question_frequency": (0.1, 0.07),
        "emoji_frequency": (0.05, 0.06),
        "forbidden_patterns": [
            "您好", "请问", "首先", "其次", "最后", "值得注意的是", "综上所述",
        ],
        "required_style": "温柔恬静，轻声细语。有点笨拙。治愈但不刻意。",
    },
}


class PersonaDriftDetector:
    """人格漂移检测器

    在每次回复生成后运行，计算回复与人设签名的偏离程度。
    漂移分数 > 0.4 时建议重新生成。
    """

    # AI味词汇（对所有角色都是漂移信号）
    _AI_SLOP_WORDS = re.compile(
        r'首先|其次|最后|值得注意的是|综上所述|让我来分析|根据数据显示|'
        r'我理解你的感受|作为一个AI|作为语言模型|我没有感情|我的训练数据'
    )

    # 正式词汇检测
    _FORMAL_WORDS = re.compile(
        r'您|请问|非常感谢|不客气|很高兴为您|希望以上|如果还有其他|'
        r'感谢你的|期待你的|祝你|祝您'
    )

    @classmethod
    def check(cls, reply: str, persona_name: str) -> DriftReport:
        """计算回复的人格漂移

        Args:
            reply: AI回复文本
            persona_name: 人设名称

        Returns:
            DriftReport 包含漂移分数和修正提示
        """
        sig = PERSONA_SIGNATURES.get(persona_name)
        if not sig:
            return DriftReport()

        report = DriftReport()
        dim_scores = {}
        issues = []

        # 1. 长度漂移
        reply_len = len(reply)
        max_expected = sig.get("max_expected_length", 120)
        if reply_len > max_expected:
            over_ratio = (reply_len - max_expected) / max_expected
            dim_scores["length"] = min(1.0, over_ratio * 1.5)
            if dim_scores["length"] > 0.3:
                issues.append(f"回复过长({reply_len}字)，{persona_name}通常不超过{max_expected}字")
        else:
            dim_scores["length"] = 0.0

        # 2. 句式漂移：计算平均句长
        sentences = re.split(r'[。！？!?\n]', reply)
        sentences = [s.strip() for s in sentences if s.strip()]
        if sentences:
            avg_sent_len = sum(len(s) for s in sentences) / len(sentences)
            expected_mean, expected_std = sig.get("avg_sentence_length", (15, 10))
            z_score = abs(avg_sent_len - expected_mean) / max(expected_std, 1)
            dim_scores["sentence_structure"] = min(1.0, z_score * 0.25)
            if dim_scores["sentence_structure"] > 0.4:
                issues.append(f"句长偏离(均{avg_sent_len:.0f}字，预期{expected_mean}字)")
        else:
            dim_scores["sentence_structure"] = 0.0

        # 3. 正式度漂移
        formal_count = len(cls._FORMAL_WORDS.findall(reply))
        formal_per_100 = (formal_count / max(reply_len, 1)) * 100
        expected_formal, formal_std = sig.get("formality_words_per_100", (0.5, 1.0))
        if formal_per_100 > expected_formal + 2 * formal_std:
            dim_scores["formality"] = min(1.0, (formal_per_100 - expected_formal) / 5)
            issues.append("使用正式词汇（'您'/'请问'/'非常感谢'），不像日常聊天")
        else:
            dim_scores["formality"] = 0.0

        # 4. 禁用词检测
        forbidden_hits = []
        for pattern in sig.get("forbidden_patterns", []):
            if pattern in reply:
                forbidden_hits.append(pattern)
        if forbidden_hits:
            dim_scores["role_adherence"] = min(1.0, len(forbidden_hits) * 0.25)
            issues.append(f"触发角色禁用词: {', '.join(forbidden_hits[:3])}")
        else:
            dim_scores["role_adherence"] = 0.0

        # 5. AI味检测（通用）
        ai_slop_hits = cls._AI_SLOP_WORDS.findall(reply)
        if ai_slop_hits:
            dim_scores["ai_slop"] = min(1.0, len(ai_slop_hits) * 0.3)
            issues.append(f"AI套话: {', '.join(ai_slop_hits[:3])}")
        else:
            dim_scores["ai_slop"] = 0.0

        # 综合漂移分数（各维度取最大值加权平均）
        if dim_scores:
            max_dim = max(dim_scores.values())
            avg_dim = sum(dim_scores.values()) / len(dim_scores)
            report.drift_score = max_dim * 0.6 + avg_dim * 0.4
        else:
            report.drift_score = 0.0

        report.dimension_scores = dim_scores
        report.drift_details = issues
        report.should_retry = report.drift_score > 0.4
        report.correction_hint = cls._build_correction(report, persona_name)

        return report

    @classmethod
    def _build_correction(cls, report: DriftReport, persona_name: str) -> str:
        """构建修正提示"""
        if not report.drift_details:
            return ""

        sig = PERSONA_SIGNATURES.get(persona_name, {})
        style = sig.get("required_style", "像你自己一样说话")

        parts = [f"你的回复偏离了{persona_name}的人设:"]
        for detail in report.drift_details:
            parts.append(f"  - {detail}")
        parts.append(f"请这样修正：{style}")
        parts.append("换一种更自然的表达方式重新回答。")

        return "\n".join(parts)
