"""人格自检器 — PCL式LLM自问检查

用独立API调用询问模型：
  '这个回复像[角色]说出来的话吗？1-5评分'

成本管理：只在 relationship >= friend 且每5轮运行一次（~20%频率）。
"""

from typing import Optional
from ..utils.logger import get_logger

logger = get_logger(__name__)


class PersonaSelfCheck:
    """LLM自问式人设一致性检查（PCL方法）

    与PersonaDriftDetector互补：
      - DriftDetector: 基于规则的快速检查（每轮都跑）
      - SelfCheck: LLM驱动的语义检查（每5轮跑一次，捕获规则检测不到的语义漂移）
    """

    CHECK_PROMPT = (
        "你正在检查一条回复是否符合角色人设。不要客气，客观评分。\n\n"
        "角色：{persona_description}\n\n"
        "回复：「{reply}」\n\n"
        "这个回复像这个角色说出来的话吗？\n"
        "1-5评分（1=完全不像，5=非常像），并说出不符合的地方（如果有的话）。\n"
        "直接给分数和理由，不要多余的话。"
    )

    @staticmethod
    def should_check(exchange_count: int, relationship_stage: str) -> bool:
        """决定本轮是否运行自检（成本管理）

        只在关系发展到一定程度后启用，约20%频率。
        """
        if relationship_stage not in ("friend", "close", "bestie"):
            return False
        return exchange_count % 5 == 0

    @classmethod
    async def check(cls, reply: str, persona_name: str,
                    persona_description: str, api_client) -> Optional[dict]:
        """运行LLM自检

        Args:
            reply: AI回复文本
            persona_name: 人设名称
            persona_description: 人设描述文本（用于prompt）
            api_client: APIClient实例

        Returns:
            {"score": int, "issues": str} 或 None（失败时）
        """
        prompt = cls.CHECK_PROMPT.format(
            persona_description=persona_description[:500],
            reply=reply[:300],
        )

        try:
            from ..models.persona import Persona
            check_persona = Persona(
                name="checker",
                description="consistency checker",
                system_prompt="你是一个角色人设一致性检查器。回复简洁直接。",
                temperature=0.2,
                max_tokens=150,
            )

            result = await api_client.chat_compact(
                messages=[{"role": "user", "content": prompt}],
                persona=check_persona,
            )

            if not result:
                return None

            # 解析评分
            score = 3  # 默认中间值
            issues = ""

            import re
            score_match = re.search(r'([1-5])\s*分', result)
            if score_match:
                score = int(score_match.group(1))
            elif re.search(r'评分[：:]\s*([1-5])', result):
                score = int(re.search(r'评分[：:]\s*([1-5])', result).group(1))

            # 提取不符合之处
            if score < 4:
                issues = result[:200]

            return {"score": score, "issues": issues}

        except Exception as e:
            logger.debug(f"PCL自检失败: {e}")
            return None
