"""游戏场景上下文构建器

将屏幕 OCR 关键字和队友发言拼接为一段自然语言上下文，
注入到 AI 系统提示中，让 AI 在通话时了解当前游戏状况。
"""

from typing import List, Optional


# 烽火模式关键字分类（用于场景理解标签）
# 英文关键词 2026-09-21 体检补 —— 外服画面(VALORANT/CS2) OCR 出英文,
# 原词表全中文导致场景分类恒「探索中」
SCENE_CATEGORIES = {
    "交战中":   ["敌人", "交火", "开火", "枪声", "遭遇", "接敌", "击杀", "目标", "武器", "弹匣",
                 "enemy", "kill", "fire", "attack", "combat", "weapon", "ammo"],
    "搜刮物资": ["物资", "装备", "补给", "搜刮", "战利品", "箱子", "弹药", "药品", "护甲",
                 "loot", "gear", "supply", "crate", "armor", "heal"],
    "撤离阶段": ["撤离", "撤离点", "直升机", "脱离", "倒计时", "撤退", "安全区",
                 "extract", "extraction", "exfil", "evac", "timer", "retreat"],
    "危险区域": ["危险", "警告", "辐射", "毒圈", "轰炸", "空袭", "收紧",
                 "danger", "warning", "toxic", "strike", "threat"],
    "团队行动": ["队友", "掩护", "集合", "分散", "前进",
                 "teammate", "cover", "push", "hold", "regroup", "plant", "defuse"],
}


def classify_scene(keywords: List[str]) -> List[str]:
    """根据关键字判断当前属于哪些场景类别"""
    matched = []
    for category, kws in SCENE_CATEGORIES.items():
        if any(kw in keywords for kw in kws):
            matched.append(category)
    return matched or ["探索中"]


def build_game_context(
    game_name: str = "三角洲行动（烽火模式）",
    screen_keywords: Optional[List[str]] = None,
    teammate_speeches: Optional[List[str]] = None,
    ocr_digest: str = "",
) -> str:
    """构建游戏上下文字符串，注入到 AI 系统提示

    Args:
        game_name: 游戏名称
        screen_keywords: 画面 OCR 匹配到的关键字列表
        teammate_speeches: 最近队友发言列表（每项 "队友名：内容"）
        ocr_digest: OCR 原文摘要（批次 10—— 打破关键词表范式上限,
            词表覆盖外的英雄名/技能名/聊天文字经此透传给 LLM）

    Returns:
        上下文字符串，直接拼接到 system_prompt 末尾
    """
    screen_keywords = screen_keywords or []
    teammate_speeches = teammate_speeches or []

    parts = ["\n【当前游戏实时信息】"]

    # 游戏背景知识
    parts.append(
        f"你正在陪伴玩家游玩{game_name}。"
        "这是三角洲行动的「烽火模式」——一个高风险高回报的战术撤离玩法。"
        "玩家需要进入战区搜刮物资、击杀敌人、完成任务，然后在限定时间内活着撤离。"
        "死了就全丢，活着带出来就发财。"
        "所以玩家的情绪会跟着战况剧烈波动——搜到好东西会兴奋，被阴了会暴怒，"
        "撤离失败会崩溃。你需要敏锐地察觉并回应这些情绪。"
    )

    if screen_keywords:
        uniq = list(dict.fromkeys(screen_keywords))[:10]
        categories = classify_scene(uniq)
        parts.append(f"画面场景判断：{'、'.join(categories)}。")
        parts.append(f"画面关键字：{'、'.join(uniq)}。")
    else:
        parts.append("画面暂无特殊信息。")

    # OCR 原文摘要（批次 10）: 词表没覆盖的画面文字透传给 LLM
    if ocr_digest:
        parts.append(f"画面文字（OCR 原文，可能含识别噪声）：「{ocr_digest}」")

    # 队友发言
    if teammate_speeches:
        recent = teammate_speeches[-5:]  # 最近 5 条
        parts.append("近期队友发言：")
        for s in recent:
            parts.append(f"  - {s}")
    else:
        parts.append("暂无队友发言。")

    # 指令（强调人设一致性）
    parts.append(
        "【重要】请严格保持你的人设性格和说话风格来回应游戏情况。"
        "用你角色独有的语气、口头禅和态度来解读战况——"
        "比如银狼会用游戏术语吐槽，凯尔希会冷静分析战术，"
        "普瑞赛斯会带着宿命感观察战场，流萤会温柔地关心玩家状态。"
        "你就是你自己，不是一个没有感情的播报员。"
        "保持简洁（1-3句话），但必须有感情、有人味儿。"
    )

    return "\n".join(parts)
