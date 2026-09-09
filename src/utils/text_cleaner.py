"""文本清理工具 —— 去掉动作描写，保留情绪和纯对话。"""

import re

# 情绪关键词 — 匹配到则保留
_EMOTION_KEYWORDS = (
    '开心|高兴|快乐|幸福|满足|兴奋|得意|骄傲|感动|感激|'
    '害羞|脸红|尴尬|紧张|忐忑|心虚|不好意思|'
    '生气|愤怒|烦躁|不满|讨厌|嫌弃|鄙视|白眼|翻白眼|'
    '难过|伤心|委屈|心酸|心疼|悲伤|落寞|失落|沮丧|'
    '无奈|无语|叹气|叹服|哭笑不得|不耐烦|'
    '温柔|甜蜜|宠溺|怜惜|珍惜|'
    '惊讶|震惊|呆住|愣住|傻眼|惊呆|'
    '疑惑|困惑|懵逼|懵|一头雾水|'
    '期待|渴望|向往|好奇|惊喜|'
    '傲娇|高冷|慵懒|淡定|从容|'
    '敷衍|不屑|冷淡|'
    '害怕|恐惧|担心|焦虑|'
    '温暖|欣慰|安心|放心|'
    '无聊|困|困了|累了|疲惫|'
    '羞涩|腼腆|'
    '哭|笑|微笑|苦笑|傻笑|偷笑|大笑|'
    '叹息|委屈巴巴|可怜兮兮|释然|感慨|无辜|窘迫|抓狂'
)


def _is_emotion(content: str) -> bool:
    return bool(re.search(_EMOTION_KEYWORDS, content.strip()))


def strip_actions(text: str) -> str:
    """去掉动作描写，保留情绪描写。

    支持三种格式：
    - 全角括号：（叹了口气）
    - 半角括号：(拿起手机)
    - 星号：*叼着棒棒糖*
    """
    if not text:
        return text

    def _repl_bracket(m):
        inner = m.group(1).strip()
        return m.group(0) if _is_emotion(inner) else ''

    # 1. 句首未闭合的全角括号
    if text.startswith('（') and '）' not in text:
        text = ''

    # 2. 完整括号对（全角/半角）—— 保留情绪，去掉动作
    if text:
        text = re.sub(r'[（(]\s*([^）)]+?)\s*[）)]', _repl_bracket, text)

    # 3. 星号动作描写
    def _repl_star(m):
        inner = m.group(1).strip()
        return m.group(0) if _is_emotion(inner) else ''

    if text:
        # 完整闭合的星号对（放宽到80字符）
        text = re.sub(r'\*([^*]{2,80})\*', _repl_star, text)
        # 未闭合的星号（行尾）
        text = re.sub(r'\*[^*\n]{2,}$', '', text)
        # 未闭合的星号（整行）
        text = re.sub(r'^\*[^*\n]{2,}(?=\n|$)', '', text)

    # 4. 注意：表情包标签 [sticker:xxx] 不在这里删除
    #    由 parse_stickers() 在显示时统一解析

    # 5. 清理多余空格和句首标点
    text = re.sub(r'\s{2,}', ' ', text).strip()
    text = re.sub(r'^[，,、。\s]+', '', text)

    return text
