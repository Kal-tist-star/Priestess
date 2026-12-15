"""只核对实际装配的指令，不用规则匹配代替主观评审。"""
import pytest

from config.default_personas import DEFAULT_PERSONAS
from src.core.prompt_builder import PromptBuilder


@pytest.mark.parametrize("name", ["普瑞赛斯", "银狼", "大肥鱼", "凯尔希", "流萤"])
def test_prompt_persona_voice(name):
    base = next(p["system_prompt"] for p in DEFAULT_PERSONAS if p["name"] == name)
    rule = ("动作跟着情境走。能让人更懂你此刻的反应时，可以顺手写一句符合你性格的括号动作。"
            "只说话就够时，直接说。对方要成稿、要答案或在纠正事实时，先把话说准，不加动作。")
    for query in ("我有点难过，陪我坐一会儿。", "周五才去，你记反了。",
                  "我跟闹钟谈判失败了。", "只给我一句催稿文案。"):
        prompt = PromptBuilder.build(base, name, user_query=query, allow_stickers=False)
        assert prompt.count(rule) == 1
        assert "长段舞台剧式动作描写" not in prompt
        assert "能一个字解决的绝不说一句话" not in prompt
        assert "沿用对方需要的格式" in prompt
