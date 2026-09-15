"""文本清理工具 —— 去掉动作描写，保留情绪和纯对话。"""

import logging
import re
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


# ── 桌宠情绪的**封闭词表** ────────────────────────────────────────────────
# 模型只许从这 8 个词里挑一个写进 `[情绪:xxx]`; 值是 DesktopOverlay.EMOTIONS 的键
# (英文档名)。封闭的理由: 桌宠只有那几档素材, 开放词表必然出现"模型写了一个没有
# 素材的情绪" ⇒ 静默回落待机, 而日志里一切正常。门禁钉死两侧对齐
# (tests/test_pet_emotion.py 的 E1)。
#
# ⚠️ 形态必须是**方括号**: `strip_actions` 的圆括号正则会把括号里的内容按情绪
#    关键词表决定去留, 而 `(思考)`/`(爱)`/`(喜欢)` 恰好不在那张表里 —— 实测 16 键 ×
#    2 种括号有 6 组被整段吃掉 ⇒ 沿用括号的话 `thinking`/`love` 先天不可达。
# ⚠️ `idle` **不在**表里: 它是闲置档不是表情(desktop_overlay.ANIM_FOR_EMOTION 里
#    是特例), 模型不该被允许把桌宠拨回待机。
PET_EMOTION_WORDS = {
    "开心": "happy", "得意": "smug", "思考": "thinking", "惊讶": "surprised",
    "生气": "angry", "伤心": "sad", "害羞": "shy", "爱": "love",
}

# 形态上留了四种宽容(2026-09-15 扩, 理由都是"宁可多剥"):
#   · 前后 `\s*` —— 防模型写成 `[情绪: 开心 ]`
#   · 方括号收全角 —— `【情绪:开心】` / `［情绪:伤心］` 实测原先**原样漏进正文**
#   · 词长 `{0,8}` 而不是 `{1,8}` —— 空词 `[情绪:]` 实测原先漏网
#   · `[^…\n]` 不跨行 —— 防某个漏了右括号的标记把后面一整段吞掉
# ⚠️ 已知边界(实测复核过, 属"尽力而为"口径 —— 不是缺陷, 但也别以为它全包):
#   缺右括号(`[情绪:开心`) / 词超过 8 字 / 括号被别的字符隔开(如 `([情绪:x])`
#   会留下空壳 `()`)。上界**刻意**保持 8: 放宽会把正常句子当标记吃掉, 那比漏剥
#   更糟。负控(不误吃)是干净的: `[系统: …]` / `[AI回复为空]` / `[图片]` /
#   `[搜索: 天气]` / `[sticker:happy]` 一个字节都不动。
_PET_EMOTION_RE = re.compile(
    r'[【\[［]\s*情绪\s*[：:]\s*([^】\]\n］]{0,8}?)\s*[】\]］]')


def extract_pet_emotion(text: str) -> Tuple[str, Optional[str]]:
    """抽出 `[情绪:xxx]` 并**从正文里移除** ⇒ (干净正文, 情绪键 或 None)

    · **认不得的词照样剥离**, 只是给不出情绪键 —— 指令是给机器看的, 漏进气泡就是
      穿帮, 而它又长得像正文, 肉眼扫过去不一定看得见。
    · 出现多次时取**第一个认得的**(认不得的跳过但不连坐), 其余一并抹掉。
    · 剥离之后再收一下两侧空格(模型爱写成 `你好 [情绪:开心] 呀`)。
    · 没有标记时**原样返回**, 连首尾空白都不动 —— 这条路上不该有副作用。

    调用点:`chat_manager.get_ai_response` 在 `strip_actions` **之后**、入库**之前**。
    放在写入前(而不是像 `[sticker:xxx]` 那样显示时解析)是因为 DB 被微信端读, 而
    那边不许改: 这样 DB/历史/导出/记忆全程干净, 微信一行都不用动。
    """
    if not text:
        return text, None

    first = [None]
    seen = [0]

    def _repl(m):
        seen[0] += 1
        if first[0] is None:
            first[0] = PET_EMOTION_WORDS.get(m.group(1).strip())
        return ''

    out = _PET_EMOTION_RE.sub(_repl, text)
    if seen[0]:
        out = re.sub(r'[ \t]{2,}', ' ', out).strip()
    return out, first[0]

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


def clean_for_storage(text: str) -> Tuple[str, Optional[str]]:
    """**入库正文的唯一出口** —— `strip_actions` → `extract_pet_emotion` → 兜底

    返回 (要写进 `messages.content` 的正文, 情绪键或 None)。

    ⚠️ 兜底那一步也**必须**过 `extract_pet_emotion`: 原先它写的是 `text.strip()`,
    那是**未清洗的原文** —— 于是"整条回复只剩动作描写 + 一个情绪标记"这种输入
    会让 `[情绪:开心]` 直接落进 DB, 而 `metadata["pet_emotion"]` 同一时刻已经是
    `happy` ⇒ "元数据正确、正文带标记"的不一致态。标记是**绝不该被用户看见**的
    东西(它会出现在气泡 / 微信同步 / 导出里), 实测输入:
    `（拿起手机）（打开门）[情绪:开心]`。

    兜底**保留动作描写**是有意的(总比给用户一个空气泡强), 但标记不是"内容"。

    顺序也是口径的一部分: 先 `strip_actions` 再剥标记 —— 反过来的话, "标记里夹了
    动作"这种畸形串就失去被清理的机会了。
    """
    body, emotion = extract_pet_emotion(strip_actions(text))
    if body.strip():
        return body, emotion
    logger.warning("[TextCleaner] 清理后回复为空, 原始回复: %r", text[:100])
    return extract_pet_emotion(text)[0].strip() or "[AI回复为空]", emotion
