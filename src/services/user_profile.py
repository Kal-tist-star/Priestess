"""用户画像服务 — 从对话中自动提取用户属性

提取维度：
  name      — 用户名字/昵称
  city      — 所在城市
  job       — 职业/工作
  hobbies   — 爱好/兴趣
  age_group — 年龄段（学生/青年/中年）
  personality — 性格特征
  current_state — 当前状态（忙/闲/压力大/开心等）
  topics    — 常聊话题

存储：data/memories/{persona}_user_profile.json
每次对话后增量更新，不是全量替换。
"""

import json
import re
from datetime import datetime
from typing import Dict, List, Optional
from ..utils.path_utils import data_root
from ..utils.contact_ids import persona_scoped_path
from ..utils.logger import get_logger

logger = get_logger(__name__)


# 提取规则
_NAME_PATTERNS = [
    r"(?:我叫|我的名字是|叫我|我是|我名字叫)\s*([^\s，。！？]{1,8})",
    r"^([^\s，。！？]{1,4})(?:在此|报道|来也|上线|来了)",
]

# 名字/城市候选黑名单: 历史翻车句式的最小防御(可增量, 非穷举)。
# 「叫我起床就好」这类请求句式曾被第 3 条模式(叫我X就好)抓成 name="起床" ——
# 该模式已删(真昵称场景被第 1 条的「叫我」交替覆盖), 请求尾巴由 _REQ_TAILS 拦。
_NAME_BLOCKLIST = {
    "起床", "睡觉", "吃饭", "帮忙", "帮忙看看", "等一下", "等等", "看一下",
    "别急", "冷静", "闭嘴", "住手", "过来", "回去", "出来", "闭嘴吧",
    "起床就好", "安静点", "小点声", "别烦我",
}

# 请求句式尾巴: 候选以此收尾 ⇒ 是「叫我做X」不是「叫我X」(结构性判据, 优于穷举)
_REQ_TAILS = ("就好", "就行", "就可以")

# 人称代词: 出现在提取结果里即视为误抓(如 city="道我住在")
_PRONOUNS = ("我", "你", "他", "她", "它")

# 城市候选动词尾: 「我在杭州上班」会抓出「杭州上班」—— 动词尾巴即拒
_CITY_VERB_TAILS = ("上班", "工作", "读书", "上学", "生活", "待着", "住", "出差", "旅游")

# 城市方位/疑问词: 「难道我住在北边」抓出「北边」—— 非地名
_CITY_NONPLACE = ("北边", "南边", "东边", "西边", "哪里", "哪儿", "附近", "哪边")

_CITY_PATTERNS = [
    r"(?:我在|我住在|我来自|我在的|我现在在)\s*([^\s，。！？]{2,6})",
    r"在\s*([^\s，。！？]{2,4})(?:上班|工作|读书|上学|生活|待着)",
    r"([^\s，。！？]{2,4})(?:人|这边|那里|这边的)",
    r"(?:回到|去了|来到|搬到)\s*([^\s，。！？]{2,6})",
]

_JOB_PATTERNS = [
    r"(?:我是|做|干|搞)\s*([^\s，。！？]{2,10}(?:工程师|设计师|医生|老师|程序员|运营|编辑|记者|律师|会计|销售|经理|主管|总监|学生|研究生|博士))",
    r"(?:在|去)\s*([^\s，。！？]{2,8}(?:公司|大学|医院|学校|银行|工厂|工作室))\s*(?:上班|工作|读书|上学)",
    r"(?:上班|工作|上学|读书|加班|摸鱼|内卷|考研|考公|面试|实习)",
]

_HOBBY_KEYWORDS = [
    "游戏", "打游戏", "追剧", "看电影", "听音乐", "看书", "读小说",
    "画画", "摄影", "跑步", "健身", "游泳", "打球", "爬山", "旅行",
    "做饭", "烘焙", "养猫", "养狗", "养鱼", "种花",
    "编程", "写代码", "弹吉他", "弹钢琴", "唱歌", "跳舞",
    "下棋", "打牌", "钓鱼", "骑行", "滑雪", "冲浪",
    "二次元", "动漫", "漫画", "cos", "追番", "看番",
    "刷抖音", "刷B站", "刷微博", "看直播", "看综艺",
]

_AGE_INDICATORS = {
    "学生": ["上学", "上课", "作业", "考试", "期末", "挂科", "室友", "导师", "论文",
              "考研", "考公", "四六级", "毕业", "社团", "学生会", "食堂"],
    "青年": ["上班", "工作", "加班", "摸鱼", "内卷", "996", "打工人", "房租",
              "相亲", "恋爱", "男朋友", "女朋友", "同事", "老板"],
    "中年": ["孩子", "老婆", "老公", "房贷", "车贷", "家长", "学校",
              "辅导", "补习", "中年", "养生"],
}

_PERSONALITY_INDICATORS = {
    "外向": ["哈哈", "笑死", "太逗了", "好玩", "冲", "开黑", "一起", "聚会"],
    "内向": ["一个人", "宅", "不想出门", "社恐", "安静", "独处"],
    "理性": ["分析", "逻辑", "数据", "客观", "实际上", "从数据看"],
    "感性": ["感动", "心疼", "泪目", "暖", "治愈", "温柔", "细腻"],
    "幽默": ["笑死", "绝了", "离谱", "抽象", "乐了", "绷不住"],
    "认真": ["仔细", "详细", "具体", "认真", "负责", "严谨"],
}

_STATE_KEYWORDS = {
    "忙": ["加班", "忙死了", "赶项目", "没时间", "996", "连轴转", "焦头烂额"],
    "闲": ["无聊", "没事干", "摸鱼", "闲着", "躺平", "摆烂"],
    "压力大": ["压力", "焦虑", "紧张", "deadline", "催", "赶"],
    "开心": ["开心", "高兴", "爽", "好耶", "太棒了", "庆祝"],
    "疲惫": ["累", "困", "没精神", "不想动", "疲惫", "乏了"],
    "恋爱中": ["对象", "男朋友", "女朋友", "老公", "老婆", "约会", "在一起"],
    "单身": ["单身", "一个人", "没有对象", "找不到对象"],
}

# 常聊话题
_TOPIC_KEYWORDS = {
    "游戏": ["游戏", "打", "玩", "开黑", "排位", "段位", "上分", "原神", "王者", "LOL", "吃鸡"],
    "工作": ["工作", "上班", "加班", "老板", "同事", "项目", "开会", "摸鱼"],
    "学习": ["学习", "考试", "作业", "课", "大学", "考研", "论文"],
    "感情": ["喜欢", "爱", "分手", "在一起", "暗恋", "表白", "恋爱"],
    "美食": ["吃", "喝", "食堂", "外卖", "做饭", "好吃", "奶茶"],
    "娱乐": ["电影", "音乐", "综艺", "小说", "漫画", "追剧", "B站"],
    "科技": ["手机", "电脑", "代码", "编程", "AI", "数码"],
    "生活": ["天气", "睡觉", "起床", "洗澡", "打扫", "搬家"],
}


class UserProfile:
    """用户画像管理器"""

    def __init__(self, persona: str, path=None, contact_id: str = None):
        """Args:
            persona: 人设名
            path: 显式路径（测试用）。给值时**忽略** contact_id 的路径推导。
            contact_id: 联系人 id（B1 P1）。None 或 `owner:<persona>` → 老文件名
                `{persona}_user_profile.json`；其他联系人 →
                `{persona}_user_profile_qq_12345.json`。老数据不迁移。
        """
        self._persona = persona
        self._contact_id = contact_id
        self._profile: Dict = {
            "name": None,
            "city": None,
            "job": None,
            "hobbies": [],
            "age_group": None,
            "personality": [],
            "current_state": None,
            "topics": {},
            "first_seen": datetime.now().isoformat(),
            "last_updated": datetime.now().isoformat(),
            "exchange_count": 0,
        }
        self._path = path or (data_root() / "memories" / persona_scoped_path(
            "{persona}_user_profile{suffix}.json", persona, contact_id))
        self._load()

    def update_from_message(self, user_msg: str, ai_msg: str = ""):
        """从对话中提取信息并更新画像"""
        updated = False

        # 提取名字
        if not self._profile["name"]:
            name = self._extract_name(user_msg)
            if name:
                self._profile["name"] = name
                updated = True

        # 提取城市
        if not self._profile["city"]:
            city = self._extract_city(user_msg)
            if city:
                self._profile["city"] = city
                updated = True

        # 提取职业
        if not self._profile["job"]:
            job = self._extract_job(user_msg)
            if job:
                self._profile["job"] = job
                updated = True

        # 提取爱好（含包含关系去重: 「游戏」「打游戏」语义重复, 留更短的）
        hobbies = self._extract_hobbies(user_msg)
        for h in hobbies:
            if any(h in existing or existing in h for existing in self._profile["hobbies"]):
                continue
            if h not in self._profile["hobbies"]:
                self._profile["hobbies"].append(h)
                updated = True

        # 提取年龄段
        if not self._profile["age_group"]:
            age = self._extract_age_group(user_msg)
            if age:
                self._profile["age_group"] = age
                updated = True

        # 提取性格
        personality = self._extract_personality(user_msg)
        for p in personality:
            if p not in self._profile["personality"]:
                self._profile["personality"].append(p)
                updated = True

        # 提取当前状态
        state = self._extract_state(user_msg)
        if state:
            self._profile["current_state"] = state
            updated = True

        # 更新话题统计
        topics = self._extract_topics(user_msg)
        for t in topics:
            self._profile["topics"][t] = self._profile["topics"].get(t, 0) + 1
            updated = True

        self._profile["exchange_count"] += 1
        self._profile["last_updated"] = datetime.now().isoformat()

        if updated:
            self._save()

    def get_profile_text(self) -> str:
        """获取画像的自然语言描述（注入 prompt）"""
        p = self._profile
        lines = []

        if p["name"]:
            lines.append(f"他的名字/昵称是「{p['name']}」")
        if p["city"]:
            lines.append(f"他住在{p['city']}")
        if p["job"]:
            lines.append(f"他的职业是{p['job']}")
        if p["age_group"]:
            lines.append(f"他看起来是{p['age_group']}阶段")
        if p["hobbies"]:
            lines.append(f"他的爱好包括：{'、'.join(p['hobbies'][:5])}")
        if p["personality"]:
            lines.append(f"他的性格偏{'、'.join(p['personality'][:3])}")
        if p["current_state"]:
            lines.append(f"他最近的状态：{p['current_state']}")

        # 常聊话题 top3
        if p["topics"]:
            top_topics = sorted(p["topics"].items(), key=lambda x: -x[1])[:3]
            lines.append(f"常聊话题：{'、'.join(t[0] for t in top_topics)}")

        if not lines:
            return ""

        return "## 你对他的了解\n" + "\n".join(f"- {l}" for l in lines)

    @property
    def name(self) -> Optional[str]:
        return self._profile.get("name")

    @property
    def city(self) -> Optional[str]:
        return self._profile.get("city")

    def _extract_name(self, text: str) -> Optional[str]:
        for pattern in _NAME_PATTERNS:
            m = re.search(pattern, text)
            if m:
                name = m.group(1).strip()
                # 过滤掉太长或太短的
                if 1 <= len(name) <= 6 and name not in ("我", "你", "他", "她", "它"):
                    if any(p in name for p in _PRONOUNS):
                        continue
                    # 请求尾巴剥离再判: 「叫我阿狼就好」剥出「阿狼」(真昵称, 接受);
                    # 「叫我起床就好」剥出「起床」(黑名单动词, 拒) —— 结构区分介绍与请求
                    stem = name
                    for tail in _REQ_TAILS:
                        if stem.endswith(tail) and len(stem) > len(tail):
                            stem = stem[:-len(tail)]
                            break
                    if stem in _NAME_BLOCKLIST:
                        continue
                    return stem
        return None

    def _extract_city(self, text: str) -> Optional[str]:
        for pattern in _CITY_PATTERNS:
            m = re.search(pattern, text)
            if m:
                city = m.group(1).strip()
                if 2 <= len(city) <= 4 and city not in ("这里", "那里", "这边", "那边"):
                    if any(p in city for p in _PRONOUNS):
                        continue  # 「道我住在」类误抓: 代词混入即拒
                    if city.endswith(_CITY_VERB_TAILS):
                        continue  # 「杭州上班」类误抓: 动词尾即拒
                    if city in _CITY_NONPLACE:
                        continue  # 「北边」类方位/疑问词: 非地名
                    return city
        return None

    def _extract_job(self, text: str) -> Optional[str]:
        for pattern in _JOB_PATTERNS:
            m = re.search(pattern, text)
            if m:
                job = m.group(1).strip() if m.lastindex else None
                if job and 2 <= len(job) <= 10:
                    return job
        # 简单关键词
        if "上班" in text or "工作" in text:
            return "上班族"
        if "上学" in text or "读书" in text:
            return "学生"
        return None

    def _extract_hobbies(self, text: str) -> List[str]:
        found = []
        for hobby in _HOBBY_KEYWORDS:
            if hobby in text and hobby not in found:
                found.append(hobby)
        return found[:3]  # 每次最多提取3个

    def _extract_age_group(self, text: str) -> Optional[str]:
        for group, keywords in _AGE_INDICATORS.items():
            hits = sum(1 for kw in keywords if kw in text)
            if hits >= 2:
                return group
        return None

    def _extract_personality(self, text: str) -> List[str]:
        found = []
        for trait, keywords in _PERSONALITY_INDICATORS.items():
            if any(kw in text for kw in keywords):
                found.append(trait)
        return found[:2]

    def _extract_state(self, text: str) -> Optional[str]:
        for state, keywords in _STATE_KEYWORDS.items():
            if any(kw in text for kw in keywords):
                return state
        return None

    def _extract_topics(self, text: str) -> List[str]:
        found = []
        for topic, keywords in _TOPIC_KEYWORDS.items():
            if any(kw in text for kw in keywords):
                found.append(topic)
        return found

    def _load(self):
        if not self._path.exists():
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._profile.update(data)
        except Exception:
            pass

    def _save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(self._profile, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
