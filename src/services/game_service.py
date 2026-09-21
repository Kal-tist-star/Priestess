"""游戏场景上下文构建器

将屏幕 OCR 关键字和队友发言拼接为一段自然语言上下文，
注入到 AI 系统提示中，让 AI 在通话时了解当前游戏状况。
"""

from typing import List, Optional


# ── 游戏知识库联网刷新（批次 10「知识库不过时」）──
_KNOWLEDGE_MAX_AGE_HOURS = 168   # 7 天过期


def _knowledge_path(game_name: str):
    """知识缓存路径: data/game_knowledge/{game}.json"""
    from pathlib import Path
    key = "".join(c for c in game_name if c.isalnum()) or "game"
    d = Path(__file__).resolve().parents[1] / "data" / "game_knowledge"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{key}.json"


def load_game_knowledge(game_name: str, now=None) -> str:
    """读取缓存的版本情报(7 天内新鲜); 过期/缺失返回 ''——同步读文件, 可在主线程"""
    import json
    from datetime import datetime, timedelta
    p = _knowledge_path(game_name)
    if not p.exists():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        updated = datetime.fromisoformat(data.get("updated_at", ""))
        now = now or datetime.now()
        if now - updated > timedelta(hours=_KNOWLEDGE_MAX_AGE_HOURS):
            return ""
        return data.get("content", "")
    except Exception:
        return ""


def knowledge_is_stale(game_name: str, now=None) -> bool:
    """情报是否过期/缺失 —— 调用方据此决定是否后台刷新"""
    import json
    from datetime import datetime, timedelta
    p = _knowledge_path(game_name)
    if not p.exists():
        return True
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        updated = datetime.fromisoformat(data.get("updated_at", ""))
        now = now or datetime.now()
        return now - updated > timedelta(hours=_KNOWLEDGE_MAX_AGE_HOURS)
    except Exception:
        return True


def refresh_game_knowledge(game_name: str) -> str:
    """联网刷新版本情报(Bing 搜索 → 缓存)。阻塞(≤10s)—— 调用方应放后台线程。

    返回情报文本; 失败返回 ''(缓存旧值仍在, 下次再试)。
    """
    from .search_service import search_web
    try:
        raw = search_web(f"{game_name} 最新版本 赛季 更新内容", max_results=5)
        if not raw or "暂时不可用" in raw or "未找到相关结果" in raw:
            return ""
        content = raw[:800]  # 预算控制
        import json
        from datetime import datetime
        p = _knowledge_path(game_name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({
            "game": game_name,
            "content": content,
            "updated_at": datetime.now().isoformat(),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return content
    except Exception:
        return ""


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


# 出厂默认背景指令(代码级默认; 用户 data 文件可覆盖, 再退通用文案)
_BASE_BUILTINS = {
    "三角洲行动烽火模式": (
        "你正在陪伴玩家游玩三角洲行动（烽火模式）。"
        "这是三角洲行动的「烽火模式」——一个高风险高回报的战术撤离玩法。"
        "玩家需要进入战区搜刮物资、击杀敌人、完成任务，然后在限定时间内活着撤离。"
        "死了就全丢，活着带出来就发财。"
        "所以玩家的情绪会跟着战况剧烈波动——搜到好东西会兴奋，被阴了会暴怒，"
        "撤离失败会崩溃。你需要敏锐地察觉并回应这些情绪。"
    ),
}


def load_game_base(game_name: str) -> str:
    """读游戏陪玩背景指令(行为指令层, A 方案外置)。

    优先级: data/game_knowledge/{game}_base.json(用户编辑) >
    出厂默认 _BASE_BUILTINS > 通用文案(不绑具体游戏)。
    —— 换游戏不再错绑三角洲。
    """
    p = _knowledge_path(game_name + "_base")
    if p.exists():
        try:
            import json
            c = json.loads(p.read_text(encoding="utf-8")).get("content", "")
            if c:
                return c
        except Exception:
            pass
    builtin = _BASE_BUILTINS.get(game_name, "")
    if builtin:
        return builtin
    return (f"你正在陪伴玩家游玩{game_name}。留意玩家的情绪随战况起伏——"
            "有好消息会兴奋，有挫折会烦躁。敏锐察觉并回应这些情绪，"
            "保持简洁（1-3句话），有感情、有人味儿。")


def save_game_base(game_name: str, content: str):
    """写/更新游戏的陪玩背景指令(用户可编辑)"""
    import json
    p = _knowledge_path(game_name + "_base")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"game": game_name, "content": content},
                            ensure_ascii=False, indent=2), encoding="utf-8")


def build_game_context(
    game_name: str = "三角洲行动（烽火模式）",
    screen_keywords: Optional[List[str]] = None,
    teammate_speeches: Optional[List[str]] = None,
    ocr_digest: str = "",
    knowledge: str = "",
    vision: str = "",
) -> str:
    """构建游戏上下文字符串，注入到 AI 系统提示

    Args:
        game_name: 游戏名称
        screen_keywords: 画面 OCR 匹配到的关键字列表
        teammate_speeches: 最近队友发言列表（每项 "队友名：内容"）
        ocr_digest: OCR 原文摘要（批次 10—— 打破关键词表范式上限,
            词表覆盖外的英雄名/技能名/聊天文字经此透传给 LLM）
        knowledge: 联网刷新的版本情报（批次 10 知识库不过时——空则略过）

    Returns:
        上下文字符串，直接拼接到 system_prompt 末尾
    """
    screen_keywords = screen_keywords or []
    teammate_speeches = teammate_speeches or []

    parts = ["\n【当前游戏实时信息】"]

    # 游戏背景指令（A 方案外置: data/game_knowledge/{game}_base.json 可编辑;
    # 无配置回落通用文案 —— 换游戏不再错绑三角洲专属内容）
    parts.append(load_game_base(game_name))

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

    # 联网版本情报（批次 10 知识库不过时）: LLM 训练知识可能过时
    if knowledge:
        parts.append(f"【最新版本情报（联网获取，以此为准）】{knowledge}")

    # 视觉理解（批次 10 A 方案）: 本地 VLM 对画面的战况描述 —— 她真正"看见"的部分
    if vision:
        parts.append(f"【画面视觉理解】{vision}")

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
