"""关键词/话题/实体提取器 — 从对话中提取可检索的关键词和分类实体

用于记忆数据库的索引，让 AI 能在用户提到相关话题时"回忆"起之前的对话。

分类体系：
  人名 — 朋友、家人、同事、偶像
  地名 — 城市、地点、场所
  爱好 — 兴趣、运动、游戏
  偏好 — 喜欢/讨厌的东西
  事件 — 重要生活事件
  习惯 — 日常习惯、作息
  食物 — 吃喝相关
  娱乐 — 影音、综艺、小说
  学习 — 考试、课程
  工作 — 职业相关
  感情 — 情感关系
  健康 — 身体、心理
  科技 — 数码、编程
  日常 — 其他日常对话
"""

import re
from typing import Dict, List, Set


# 停用词（不作为关键词索引）
_STOP_WORDS = set(
    "的了是在我你他她它们吗呢吧啊哦嗯呀嘛啦这那就都也很还有没不大能会"
    "可以可是但是因为所以如果虽然而且或者一个这个那个什么怎么为什么"
    "多少几哪些怎样怎么样"
)

# ── 分类实体提取模式 ────────────────────────────────

# 人名提取模式
_NAME_PATTERNS = [
    # "我朋友/同事/同学 + 名字"
    r'(?:我(?:的)?(?:朋友|同事|同学|室友|闺蜜|兄弟|哥们|姐们|领导|老板|老师|师傅|邻居|亲戚|表[哥姐弟妹]|堂[哥姐弟妹]|师兄|师姐|师弟|师妹|学长|学姐|师傅)[叫是名叫]*[：:]?\s*)([^\s，。！？,.]{1,4})',
    # "XX说/做了什么" — 人名 + 动词
    r'(?:^|[，,。！？\s])([^\s，。！？,.]{1,3})(?:说|问|发|来|去|在|做|买|送|请|帮|打|告诉|推荐|介绍)',
    # 带引号的名字
    r'[「""]([^\s，。！？"]{1,4})?[」""](?:说|问|发|来)',
    # 英文名
    r'(?:叫|叫作|名字是)\s*([A-Z][a-z]{1,10})',
]

# 地名提取模式
_PLACE_PATTERNS = [
    # 城市/地点
    r'(?:在|去|到|来|住在|搬到|来自)\s*([^\s，。！？]{2,6}(?:市|省|区|县|镇|村|城|大学|学校|公司|商场|广场|公园|医院|机场|车站|酒店|饭店|餐厅|咖啡|网吧|健身房|超市|图书馆))',
    # 具体地点名
    r'(?:在|去|到)\s*([^\s，。！？]{2,8}(?:路|街|巷|号|楼|层))',
    # 国家/地区
    r'(?:去|到|来自|在|住在)\s*(中国|美国|日本|韩国|英国|法国|德国|泰国|新加坡|澳大利亚|加拿大|台湾|香港|澳门|北京|上海|广州|深圳|成都|重庆|杭州|武汉|西安|南京|长沙|天津|苏州|厦门|青岛|大连|郑州|合肥|昆明|南宁|贵阳|兰州|太原|石家庄|哈尔滨|长春|沈阳|济南|福州|南昌|珠海|佛山|东莞|无锡|宁波|温州|泉州|海口|三亚)',
]

# 爱好/兴趣提取模式
_HOBBY_PATTERNS = [
    r'(?:喜欢|爱好|兴趣|经常|爱|迷|热衷|擅长)\s*([一-鿿]{2,8})',
    r'(?:打|玩|学|练|弹|画|唱|跳|跑|游|骑|爬|钓|下|拍)\s*([一-鿿]{1,6}(?:球|棋|琴|画|歌|舞|步|泳|车|山|鱼|棋|照)?)',
]

# 偏好提取模式
_PREFERENCE_PATTERNS = [
    (r'喜欢([^。！？\n,，;；]{2,15})', "喜欢"),
    (r'爱([^。！？\n,，;；]{2,15})', "喜欢"),
    (r'讨厌([^。！？\n,，;；]{2,15})', "讨厌"),
    (r'不喜欢([^。！？\n,，;；]{2,15})', "不喜欢"),
    (r'受不了([^。！？\n,，;；]{2,15})', "讨厌"),
    (r'擅长([^。！？\n,，;；]{2,15})', "擅长"),
    (r'习惯([^。！？\n,，;；]{2,15})', "习惯"),
    (r'想(?:要|做|去|学|买|吃|玩)([^。！？\n,，;；]{2,15})', "想做"),
    (r'不(?:想|愿意|喜欢)([^。！？\n,，;；]{2,15})', "不想"),
]

# 事件关键词
_EVENT_KEYWORDS = [
    "分手", "离婚", "结婚", "怀孕", "去世", "死了", "离开",
    "辞职", "被开除", "失业", "入职", "新工作", "面试",
    "搬家", "出国", "回来", "毕业", "退学",
    "生病", "住院", "手术", "确诊",
    "表白", "在一起", "复合", "吵架",
    "生日", "周年", "纪念",
    "梦想", "目标", "决定", "下定决心",
    "买了", "入手", "退款",
    "考试", "成绩", "挂科", "过了",
    "旅行", "出差",
]

# 话题词典 — 关键词 → 分类
_TOPIC_TO_CATEGORY = {
    # 爱好/游戏
    "游戏": "爱好", "打游戏": "爱好", "开黑": "爱好", "排位": "爱好",
    "电竞": "爱好", "手游": "爱好", "端游": "爱好", "网游": "爱好",
    "steam": "爱好", "王者": "爱好", "英雄联盟": "爱好", "吃鸡": "爱好",
    "原神": "爱好", "崩铁": "爱好", "崩坏": "爱好", "绝区零": "爱好",
    "鸣潮": "爱好", "三角洲": "爱好", "瓦洛兰特": "爱好",
    # 工作
    "工作": "工作", "上班": "工作", "加班": "工作", "老板": "工作",
    "同事": "工作", "项目": "工作", "开会": "工作", "工资": "工作",
    "辞职": "工作", "面试": "工作", "入职": "工作", "实习": "工作",
    # 学习
    "学习": "学习", "考试": "学习", "作业": "学习", "课": "学习",
    "大学": "学习", "考研": "学习", "高考": "学习", "毕业": "学习",
    "论文": "学习", "复习": "学习", "备考": "学习",
    # 感情
    "喜欢": "感情", "爱": "感情", "分手": "感情", "在一起": "感情",
    "暗恋": "感情", "表白": "感情", "对象": "感情", "男朋友": "感情",
    "女朋友": "感情", "结婚": "感情", "离婚": "感情", "恋爱": "感情",
    # 食物
    "吃": "食物", "喝": "食物", "食堂": "食物", "外卖": "食物",
    "做饭": "食物", "火锅": "食物", "烧烤": "食物", "奶茶": "食物",
    "咖啡": "食物", "蛋糕": "食物",
    # 娱乐
    "电影": "娱乐", "音乐": "娱乐", "综艺": "娱乐", "小说": "娱乐",
    "漫画": "娱乐", "追剧": "娱乐", "动漫": "娱乐", "演唱会": "娱乐",
    "直播": "娱乐", "b站": "娱乐", "抖音": "娱乐",
    # 健康
    "累": "健康", "困": "健康", "生病": "健康", "医院": "健康",
    "运动": "健康", "健身": "健康", "失眠": "健康", "焦虑": "健康",
    "抑郁": "健康", "压力": "健康",
    # 科技
    "手机": "科技", "电脑": "科技", "代码": "科技", "编程": "科技",
    "AI": "科技", "软件": "科技", "显卡": "科技",
}

# 分类优先级（数字越小越优先，用于搜索排序时加权）
_CATEGORY_PRIORITY = {
    "人名": 5,
    "地名": 4,
    "事件": 4,
    "爱好": 3,
    "偏好": 3,
    "习惯": 3,
    "食物": 2,
    "娱乐": 2,
    "感情": 2,
    "健康": 2,
    "学习": 2,
    "工作": 2,
    "科技": 2,
    "日常": 1,
}

# ── 主提取函数 ────────────────────────────────

ENTITY_TYPES = ("人名", "地名", "事物", "事件")
_GENERIC = frozenset("""
    人名 地名 事物 事件 关键词 用户 主人 朋友 同事 同学 助手 大家 你们 我们 他们 她们 它们 自己
    我 你 他 她 它 谁 这 那 今天 昨天 明天 这里 那里 去了 然后 还是 他说 她说 我说
    这个 那个 这些 那些 什么 事情 东西 最近 时候 以后 之前 现在
    可能 应该 已经 准备 打算 其实 真的 知道 就是 可以 这个人 那个人
""".split())


def meaningful_entity(value, category=None):
    """丢掉空类别、代词、时间泛词和明显被截断的词组。"""
    minimum = 1 if category == "事物" else 2
    return (isinstance(value, str) and minimum <= len(value) <= 40 and value not in _STOP_WORDS
            and value not in _GENERIC and not re.search(r"[,，。！？\n]", value)
            and not value.endswith(("准备去", "打算去", "想要", "说要", "的", "了")))


def dialogue_keywords(text):
    """供后台补充原话索引，未安装 jieba 时保留原有规则结果。"""
    try:
        from jieba.analyse import extract_tags
        words = extract_tags(text, topK=8, allowPOS=("n", "nr", "ns", "nt", "nz", "eng"))
        return list(dict.fromkeys(w for w in words if meaningful_entity(w) and w in text))[:8]
    except (ImportError, OSError, RuntimeError):
        return []


def extract_keywords(text: str) -> Dict[str, object]:
    """从文本中提取关键词、话题和实体分类

    Args:
        text: 用户消息文本

    Returns:
        {
            "keywords": ["关键词1", "关键词2", ...],
            "topics": ["话题1", "话题2", ...],
            "entities": {"人名": [...], "地名": [...], "爱好": [...], "偏好": [...]}
        }
    """
    if not text or len(text.strip()) < 2:
        return {"keywords": [], "topics": [], "entities": {}}

    keywords: Set[str] = set()
    topics: Set[str] = set()
    entities: Dict[str, Set[str]] = {}

    # 1. 分类实体提取
    # 人名
    names = _extract_names(text)
    if names:
        entities["人名"] = names
        keywords.update(names)

    # 地名
    places = _extract_places(text)
    if places:
        entities["地名"] = places
        keywords.update(places)

    # 爱好/兴趣
    hobbies = _extract_hobbies(text)
    if hobbies:
        entities["爱好"] = hobbies
        keywords.update(hobbies)

    # 偏好
    prefs = _extract_preferences(text)
    if prefs:
        entities["偏好"] = prefs
        keywords.update(prefs)

    # 事件
    events = _extract_events(text)
    if events:
        entities["事件"] = events
        keywords.update(events)

    # 2. 话题词典匹配
    text_lower = text.lower()
    for topic_word, category in _TOPIC_TO_CATEGORY.items():
        if topic_word in text_lower:
            topics.add(category)
            keywords.add(topic_word)

    # 2b. 常见地名直接匹配（不需要"在/去"前缀）
    _COMMON_PLACES = [
        "北京", "上海", "广州", "深圳", "成都", "重庆", "杭州", "武汉", "西安",
        "南京", "长沙", "天津", "苏州", "厦门", "青岛", "大连", "郑州", "合肥",
        "昆明", "南宁", "贵阳", "兰州", "太原", "石家庄", "哈尔滨", "长春", "沈阳",
        "济南", "福州", "南昌", "珠海", "佛山", "东莞", "无锡", "宁波", "温州",
        "泉州", "海口", "三亚", "东京", "首尔", "纽约", "伦敦", "巴黎", "曼谷",
    ]
    for place in _COMMON_PLACES:
        if place in text:
            keywords.add(place)
            if "地名" not in entities:
                entities["地名"] = set()
            entities["地名"].add(place)
            topics.add("地名")

    # 3. 提取有意义的中文词组（2-3字，避免过长子串产生垃圾）
    cleaned = re.sub(r'[^一-鿿\w]', ' ', text)
    segments = cleaned.split()
    for seg in segments:
        cn_parts = re.findall(r'[一-鿿]{2,3}', seg)
        for part in cn_parts:
            if part not in _STOP_WORDS and len(part) >= 2:
                # 过滤掉含常见虚词的子串
                if not any(c in part for c in "的了是在有要会能来去在过着"):
                    keywords.add(part)

    # 口语常把话题放在动作前面，例如“我吉他练得怎么样”。
    # 按动作边界提取完整话题，避免“我吉他”占掉两个字的检索词。
    spoken_topics = re.findall(
        r"(?:^|[，。！？、\s])(?:我|你)(?:的)?([一-鿿]{2,8}?)(?:练|学|弹|打|做|写|画|用)得", text)
    keywords.update(spoken_topics)

    # 4. 英文实体
    for match in re.finditer(r'[A-Z][a-zA-Z]{1,10}', text):
        keywords.add(match.group().lower())

    # 限制数量 —— 排序后再截：①确定性（set 迭代序随进程哈希种子漂，
    # 不排序的话同一段文本每次抽出的关键词列表顺序都不同，检索的 [:8]
    # 截断拿到的子集跟着变 —— 同一句话这次搜得到下次搜不到，2026-10-27
    # 模糊题门禁实测抓到）；②长词优先（更专一，截断丢的是短泛词）。
    spoken = set(spoken_topics)
    keyword_list = sorted(keywords, key=lambda k: (k not in spoken, -len(k), k))[:15]
    topic_list = sorted(topics)[:5]
    entity_dict = {k: sorted(v)[:5] for k, v in entities.items() if v}

    return {"keywords": keyword_list, "topics": topic_list, "entities": entity_dict}


def _extract_names(text: str) -> Set[str]:
    """提取人名"""
    names = set()

    # 排除的常见非人名词
    _EXCLUDE = {
        "我", "你", "他", "她", "它", "我们", "你们", "他们", "她们",
        "什么", "怎么", "为什么", "哪里", "那个", "这个", "这些", "那些",
        "准备", "想要", "想", "打算", "应该", "可以", "可能", "已经",
        "我住", "住在", "最近", "每天", "然后", "所以", "但是", "而且",
        "特别", "其实", "突然", "终于", "果然", "居然", "竟然",
    }

    # "我朋友/同事/同学 + 名字" — 最可靠的模式
    for pattern in [
        r'我(?:的)?(?:朋友|同事|同学|室友|闺蜜|兄弟|哥们|姐们|领导|老板|老师|师傅|邻居|亲戚|表[哥姐弟妹]|堂[哥姐弟妹]|师兄|师姐|师弟|师妹|学长|学姐)[叫是名叫]*[：:]?\s*([^\s，。！？,最近今天明天昨天很也都不就还都已会能要]{2,4})',
    ]:
        for match in re.finditer(pattern, text):
            name = match.group(1)
            if name and 2 <= len(name) <= 4 and name not in _STOP_WORDS and name not in _EXCLUDE:
                names.add(name)

    # "XX说/问/做/在" — 仅限2-3字且不在排除列表中
    for match in re.finditer(r'(?:^|[，,。\s])([^\s，。！？,\d]{2,3})(?:说|问|告诉|推荐|介绍|在|做|去|来|发|买|送|请|帮|打|拉)', text):
        name = match.group(1)
        if name not in _STOP_WORDS and name not in _EXCLUDE and len(name) >= 2:
            # 额外检查：不含常见虚词
            if not any(c in name for c in "想有要是的了过着能会"):
                names.add(name)

    return {name for name in names if meaningful_entity(name)}


def _extract_places(text: str) -> Set[str]:
    """提取地名"""
    places = set()
    for pattern in _PLACE_PATTERNS:
        for match in re.finditer(pattern, text):
            place = match.group(1) if match.lastindex else match.group(0)
            if place and len(place) >= 2:
                places.add(place)
    return {place for place in places if meaningful_entity(place)}


def _extract_hobbies(text: str) -> Set[str]:
    """提取爱好/兴趣"""
    hobbies = set()
    # "喜欢/爱好/擅长 + XX"
    for match in re.finditer(r'(?:喜欢|爱好|擅长|热衷于|迷上?)\s*([一-鿿\w]{2,10})', text):
        hobby = match.group(1).strip()
        if len(hobby) >= 2 and hobby not in _STOP_WORDS:
            hobbies.add(hobby)
    # "打/玩/学 + XX"
    for match in re.finditer(r'(?:打|玩|学|练|弹|画|唱)\s*([一-鿿]{1,8})', text):
        hobby = match.group(1).strip()
        if len(hobby) >= 2:
            hobbies.add(hobby)
    return hobbies


def _extract_preferences(text: str) -> Set[str]:
    """提取偏好"""
    prefs = set()
    for pattern, _ in _PREFERENCE_PATTERNS:
        for match in re.finditer(pattern, text):
            val = match.group(1).strip()[:15]
            if len(val) >= 2 and val not in _STOP_WORDS:
                prefs.add(val)
    return prefs


def _extract_events(text: str) -> Set[str]:
    """提取事件"""
    events = set()
    for kw in _EVENT_KEYWORDS:
        if kw in text:
            # 取关键词周围的上下文作为事件描述
            idx = text.index(kw)
            start = max(0, idx - 5)
            end = min(len(text), idx + len(kw) + 10)
            context = text[start:end].strip()
            if len(context) >= 3:
                events.add(context[:20])
    return events


# ── 工具函数 ────────────────────────────────

def keywords_to_string(keywords: List[str]) -> str:
    """关键词列表转为逗号分隔字符串"""
    return ",".join(keywords)


# 子串兜底时不许参与的单字：都是高频虚字/代词，放进来等于把整个库捞出来。
_SUBSTR_STOP = frozenset(
    "的了是在我你他她它们吗呢吧啊哦嗯呀嘛啦这那就都也很还不没么什怎样些个和有要会能"
)


def string_to_keywords(s: str) -> List[str]:
    """逗号分隔字符串转为关键词列表"""
    if not s:
        return []
    return [k.strip() for k in s.split(",") if k.strip()]


def match_score(query_keywords: List[str], memory_keywords: str,
                query_entities: Dict[str, List[str]] = None,
                memory_category: str = "") -> float:
    """计算查询关键词与记忆关键词的匹配分数

    Args:
        query_keywords: 当前用户消息的关键词列表
        memory_keywords: 记忆记录的关键词字符串（逗号分隔）
        query_entities: 当前用户消息的实体分类（可选，用于分类加权）
        memory_category: 记忆的主分类（可选，用于分类加权）

    Returns:
        匹配分数 0.0~1.0
    """
    if not query_keywords or not memory_keywords:
        return 0.0

    mem_set = set(string_to_keywords(memory_keywords))
    query_set = set(query_keywords)

    if not mem_set or not query_set:
        return 0.0

    # 关键词交集
    intersection = query_set & mem_set
    # 2026-12-10 修：keywords 列存的是 n-gram 片段（"个面包"/"早上出"/"门太急"），
    # 查询词常常只是其中一段（"面包"、"手机"）。纯集合交集要求两边**完全相等**，
    # 于是 SQL 明明捞到了行，这里判 0 分把整行丢掉 —— 实测：库里
    # `keywords like '%面包%'` 命中 11 行，`search_memories` 返回 0 条。
    # 补一条子串通道；单字查询不参与（"的""了"会把整个库都捞进来）。
    if not intersection:
        # 单字也收（"脚" ⊂ "脚底磨"），但虚字必须排除，否则一条 "的" 能把整个库捞进来。
        # 反向也认（`m in q`）：记忆片段是 n-gram，查询词可能是它的超串。
        intersection = {
            q for q in query_set
            if q and q not in _SUBSTR_STOP
            and any(q in m or m in q for m in mem_set)
        }
    if not intersection:
        # 单字共享不在这里兜：会给纯指代查询（"那个东西"）造出假命中，
        # `test_fuzzy_bare_lexical_misses_is_expected` 守的就是这条。
        # 真正的兜底放在 storage_memory 的 LIKE 路径（SQL 已证明字面命中，
        # 才不丢行），打分保持严格。
        return 0.0

    # 基础分：匹配数 / 查询关键词数
    base_score = len(intersection) / min(len(query_set), 3)

    # 分类加权：如果查询和记忆属于同一分类，加分
    category_bonus = 0.0
    if query_entities and memory_category:
        for cat, entity_list in query_entities.items():
            if cat == memory_category:
                category_bonus = 0.2
                break
            # 交叉匹配：查询中的人名匹配记忆中的人名分类
            if cat in ("人名", "地名") and any(e in mem_set for e in entity_list):
                category_bonus = 0.3
                break

    return min(base_score + category_bonus, 1.0)


def determine_category(entities: Dict[str, Set[str]], topics: Set[str]) -> str:
    """根据提取的实体和话题确定记忆的主分类

    优先级：实体分类 > 话题分类 > "日常"
    """
    # 优先用实体分类（更精确）
    for cat in ["人名", "地名", "事件", "爱好", "偏好", "习惯"]:
        if cat in entities and entities[cat]:
            return cat

    # 再用话题分类
    for cat in ["感情", "食物", "娱乐", "健康", "学习", "工作", "科技"]:
        if cat in topics:
            return cat

    return "日常"
