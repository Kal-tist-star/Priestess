"""表情包服务 V3 — 支持官方表情包 + 内置表情包

表情包来源优先级：
  1. assets/stickers/{人设目录}/ 下的官方表情包（用户安装）
  2. assets/chibi/ 下的内置 PPG 表情包（兜底）

用户可以随时添加新的官方表情包，程序自动识别。
"""

import os
import re
import random
from typing import Optional, Tuple, List, Dict
from ..utils.path_utils import project_root
from ..utils.logger import get_logger

logger = get_logger(__name__)

CHIBI_DIR = project_root() / "assets" / "chibi"
STICKERS_DIR = project_root() / "assets" / "stickers"

# ── 内置表情包（已全部迁移到 assets/stickers/ 目录）──
# 不再需要内置兜底，所有表情包都在 assets/stickers/ 下

_BUILTIN_STICKERS = {}

# 人设 → 目录名映射
PERSONA_DIR_MAP = {
    "银狼": "silver_wolf",
    "流萤": "firefly",
    "普瑞赛斯": "silver_wolf",
    "凯尔希": "silver_wolf",
}

# ── 情绪标签映射 ──

EMOTION_TO_STICKER = {
    # 开心系
    "开心": "happy", "高兴": "happy", "快乐": "happy", "满足": "happy",
    "兴奋": "happy", "爽": "happy", "好耶": "happy", "太棒了": "happy",
    "庆祝": "happy", "成功": "happy", "赢了": "happy", "点赞": "happy",
    # 得意系
    "得意": "smug", "骄傲": "smug", "酷": "smug", "嚣张": "smug",
    "不屑": "smug", "淡定": "smug", "无所谓": "smug", "切": "smug",
    "6": "smug", "666": "smug", "nb": "smug",
    # 思考系
    "思考": "thinking", "疑惑": "thinking", "困惑": "thinking",
    "懵": "thinking", "emmm": "thinking", "额": "thinking",
    "不知道": "thinking", "让我想想": "thinking",
    # 惊讶系
    "惊讶": "surprised", "震惊": "surprised", "没想到": "surprised",
    "卧槽": "surprised", "天哪": "surprised", "不是吧": "surprised",
    "真的假的": "surprised", "离谱": "surprised", "逆天": "surprised",
    # 生气系
    "生气": "angry", "愤怒": "angry", "烦躁": "angry",
    "气死": "angry", "讨厌": "angry", "烦": "angry",
    "滚": "angry", "无语": "angry", "服了": "angry",
    # 难过系
    "难过": "sad", "伤心": "sad", "委屈": "sad", "失落": "sad",
    "哭": "sad", "想哭": "sad", "心酸": "sad", "心疼": "sad",
    "唉": "sad", "累了": "sad", "疲惫": "sad",
    # 害羞系
    "害羞": "shy", "脸红": "shy", "不好意思": "shy",
    "羞涩": "shy", "腼腆": "shy", "紧张": "shy",
    "忐忑": "shy", "尴尬": "shy",
    # 心动系
    "心动": "love", "喜欢": "love", "爱": "love", "甜蜜": "love",
    "想你": "love", "爱你": "love", "抱抱": "love", "贴贴": "love",
    "么么哒": "love", "晚安": "love",
    # 扩展标签
    "打招呼": "greet", "你好": "greet", "嗨": "greet", "在吗": "greet",
    "再见": "bye", "拜拜": "bye", "下次见": "bye",
    "困了": "sleep", "睡觉": "sleep", "睡了": "sleep",
    "饿了": "eat", "吃": "eat", "好吃": "eat",
    "玩": "play", "游戏": "play", "开黑": "play",
    "冲": "fight", "加油": "fight", "战斗": "fight",
    "输了": "dead", "寄了": "dead", "倒了": "dead",
    "笑死": "laugh", "哈哈哈": "laugh", "笑不活了": "laugh",
    "厉害": "cool", "帅": "cool", "牛逼": "cool",
    "真的吗": "doubt", "不信": "doubt", "假的吧": "doubt",
    "求求": "plead", "拜托": "plead", "可怜": "plead",
}

# 场景 → 贴纸标签
CONTEXT_TO_STICKER = {
    "问候": "greet", "告别": "bye", "早安": "greet", "晚安": "sleep",
    "吃饭": "eat", "睡觉": "sleep", "起床": "greet",
    "调侃": "smug", "怼人": "smug", "回怼": "angry",
    "安慰": "sad", "关心": "love", "撒娇": "shy",
    "分享": "happy", "吐槽": "angry", "惊讶": "surprised",
    "赢了": "happy", "输了": "sad", "MVP": "cool",
    "抽卡": "surprised", "出金": "happy", "歪了": "sad",
    "表白": "love", "在一起": "love", "分手": "sad",
    "吵架": "angry", "和好": "happy", "想念": "love",
}

# AI心情 → 贴纸标签
MOOD_TO_STICKER = {
    "happy": "happy", "calm": "thinking", "annoyed": "angry",
    "cold": "smug", "lonely": "sad",
}

# AI回复中的情绪关键词
_EMOTION_KEYWORDS = {
    "happy": ["哈哈", "笑死", "好耶", "太好了", "开心", "高兴", "棒", "赞", "nice"],
    "smug": ["切", "啧", "就这", "不过如此", "小意思", "轻松", "随便"],
    "thinking": ["嗯", "emmm", "额", "让我想想", "这个嘛", "怎么说"],
    "surprised": ["卧槽", "天哪", "不是吧", "真的吗", "离谱", "逆天", "震惊"],
    "angry": ["烦", "气死", "讨厌", "滚", "无语", "服了", "受不了"],
    "sad": ["唉", "难过", "伤心", "哭", "委屈", "累了", "心酸"],
    "shy": ["嗯...", "那个...", "不好意思", "脸红", "才不是"],
    "love": ["喜欢", "爱", "想你", "抱抱", "晚安", "么么"],
    "greet": ["你好", "嗨", "在吗", "早", "来了"],
    "bye": ["再见", "拜拜", "下次见", "走了"],
    "sleep": ["困了", "睡了", "晚安", "zzz"],
    "laugh": ["笑不活了", "哈哈哈哈", "笑死我了"],
}

# 标签解析正则
_STICKER_RE = re.compile(r'\[(?:sticker|表情包)[：:]([a-zA-Z一-鿿]+)\]')

# ── 缓存 ──
_installed_cache: Dict[str, Dict[str, List[str]]] = {}
_cache_valid = False


def _scan_installed():
    """扫描已安装的官方表情包"""
    global _installed_cache, _cache_valid
    if _cache_valid:
        return _installed_cache

    _installed_cache = {}
    if not STICKERS_DIR.exists():
        _cache_valid = True
        return _installed_cache

    for persona_dir in STICKERS_DIR.iterdir():
        if not persona_dir.is_dir():
            continue
        stickers = {}
        for file in persona_dir.iterdir():
            if not file.is_file():
                continue
            if file.suffix.lower() not in ('.png', '.jpg', '.jpeg', '.gif', '.webp'):
                continue
            stem = file.stem.lower()
            tag = re.sub(r'_\d+$', '', stem)
            if tag not in stickers:
                stickers[tag] = []
            stickers[tag].append(str(file))
        if stickers:
            _installed_cache[persona_dir.name] = stickers

    _cache_valid = True
    return _installed_cache


def invalidate_cache():
    """清除缓存（添加新表情包后调用）"""
    global _cache_valid
    _cache_valid = False


def _get_stickers_for_persona(persona_name: str) -> Dict[str, List[str]]:
    """获取指定人设的所有表情包（官方 + 内置）"""
    installed = _scan_installed()

    # 尝试获取官方表情包
    dir_name = PERSONA_DIR_MAP.get(persona_name, persona_name)
    official = installed.get(dir_name, {})

    # 获取内置表情包
    builtin = _BUILTIN_STICKERS.get(persona_name, _BUILTIN_STICKERS.get("银狼", {}))

    # 合并：官方优先，内置兜底
    merged = {}
    for tag in set(list(official.keys()) + list(builtin.keys())):
        files = official.get(tag, []) + builtin.get(tag, [])
        if files:
            merged[tag] = files

    return merged


# ── 核心函数 ──

def get_sticker_path(emotion: str, persona: str = "") -> Optional[str]:
    """根据情绪标签返回贴纸图片绝对路径"""
    stickers = _get_stickers_for_persona(persona or "银狼")

    # 直接匹配
    files = stickers.get(emotion)
    if files:
        filename = random.choice(files)
        # 如果是完整路径直接返回，否则拼接 chibi 目录
        if os.path.isabs(filename):
            return filename if os.path.exists(filename) else None
        path = str(CHIBI_DIR / filename)
        return path if os.path.exists(path) else None

    # 通过中文别名匹配
    eng = EMOTION_TO_STICKER.get(emotion)
    if eng:
        files = stickers.get(eng)
        if files:
            filename = random.choice(files)
            if os.path.isabs(filename):
                return filename if os.path.exists(filename) else None
            path = str(CHIBI_DIR / filename)
            return path if os.path.exists(path) else None

    return None


def get_all_sticker_paths(persona: str = "") -> List[str]:
    """返回所有可用贴纸的路径列表"""
    stickers = _get_stickers_for_persona(persona or "银狼")
    paths = []
    for files in stickers.values():
        for filename in files:
            if os.path.isabs(filename):
                if os.path.exists(filename):
                    paths.append(filename)
            else:
                p = str(CHIBI_DIR / filename)
                if os.path.exists(p):
                    paths.append(p)
    return paths


def get_random_sticker(persona: str = "") -> Optional[str]:
    """随机返回一个贴纸路径"""
    paths = get_all_sticker_paths(persona)
    return random.choice(paths) if paths else None


def parse_stickers(text: str, persona: str = "") -> Tuple[str, List[str]]:
    """从 AI 回复中解析 [sticker:xxx] 标签"""
    sticker_paths = []

    def _repl(m):
        emotion = m.group(1).strip()
        path = get_sticker_path(emotion, persona)
        if path:
            sticker_paths.append(path)
        return ""

    clean = _STICKER_RE.sub(_repl, text)
    clean = re.sub(r'\n{3,}', '\n\n', clean).strip()
    return clean, sticker_paths


def strip_sticker_tags(text: str) -> str:
    """移除所有表情包标签（用于微信端）"""
    return _STICKER_RE.sub('', text).strip()


def detect_emotion_from_text(text: str) -> Optional[str]:
    """从AI回复文本中自动检测情绪"""
    for sticker_tag, keywords in _EMOTION_KEYWORDS.items():
        for kw in keywords:
            if kw in text:
                return sticker_tag
    return None


def recommend_sticker(user_emotion: str = "", ai_mood: str = "",
                      context: str = "", ai_text: str = "",
                      persona: str = "") -> Optional[str]:
    """根据上下文推荐最合适的贴纸标签"""
    if ai_text:
        detected = detect_emotion_from_text(ai_text)
        if detected:
            return detected
    if user_emotion:
        sticker = EMOTION_TO_STICKER.get(user_emotion)
        if sticker:
            return sticker
    if context:
        sticker = CONTEXT_TO_STICKER.get(context)
        if sticker:
            return sticker
    if ai_mood:
        sticker = MOOD_TO_STICKER.get(ai_mood)
        if sticker:
            return sticker
    return None


def get_sticker_recommendation_text(user_emotion: str = "", ai_mood: str = "",
                                     persona: str = "") -> str:
    """获取贴纸推荐的 prompt 注入文本"""
    stickers = _get_stickers_for_persona(persona or "银狼")
    available = list(stickers.keys())

    tag_desc = {
        "happy": "开心/庆祝", "smug": "得意/酷", "thinking": "思考/疑惑",
        "surprised": "惊讶/震惊", "angry": "生气/烦躁", "sad": "难过/伤心",
        "shy": "害羞/脸红", "love": "心动/喜欢", "greet": "打招呼",
        "bye": "再见", "sleep": "困了/晚安", "eat": "吃东西",
        "play": "玩游戏", "fight": "战斗/加油", "dead": "倒了/输了",
        "laugh": "大笑/笑死", "cool": "帅气/厉害", "doubt": "质疑",
        "plead": "求求/拜托", "proud": "骄傲/自豪",
    }

    lines = ["## 表情包使用指南"]
    lines.append("在回复中插入表情包标签，例如：")
    lines.append('  "哈哈笑死 [sticker:happy]"')
    lines.append('  "啧，就这？[sticker:smug]"')
    lines.append("")
    lines.append("可用标签：")
    for tag in available:
        desc = tag_desc.get(tag, tag)
        lines.append(f"  [{tag}] — {desc}")

    lines.append("")
    lines.append("规则：每条消息最多1个，约30%的回复带表情包，不要每条都用。")

    recommended = recommend_sticker(user_emotion=user_emotion, ai_mood=ai_mood, persona=persona)
    if recommended:
        lines.append(f"\n当前推荐: [sticker:{recommended}]")

    return "\n".join(lines)


# ── 向后兼容 ──

AVAILABLE_TAGS = ", ".join(f"{k}({v})" for k, v in {
    "happy": "开心", "smug": "得意", "thinking": "思考",
    "surprised": "惊讶", "angry": "生气", "sad": "难过",
    "shy": "害羞", "love": "心动",
}.items())


def set_active_persona(persona_name: str):
    """向后兼容：切换活跃人设（现在自动处理）"""
    pass


def get_sticker_gallery(persona: str = "") -> List[Dict]:
    """获取表情包画廊数据"""
    stickers = _get_stickers_for_persona(persona or "银狼")
    gallery = []
    tag_desc = {
        "happy": "开心", "smug": "得意", "thinking": "思考",
        "surprised": "惊讶", "angry": "生气", "sad": "难过",
        "shy": "害羞", "love": "心动", "greet": "打招呼",
        "bye": "再见", "sleep": "晚安", "eat": "吃",
        "play": "玩", "fight": "战斗", "dead": "倒了",
        "laugh": "大笑", "cool": "厉害", "doubt": "质疑",
        "plead": "求求", "proud": "骄傲",
    }
    for tag, files in stickers.items():
        for filename in files:
            if os.path.isabs(filename):
                path = filename
            else:
                path = str(CHIBI_DIR / filename)
            if os.path.exists(path):
                gallery.append({
                    "tag": tag,
                    "desc": tag_desc.get(tag, tag),
                    "path": path,
                    "filename": os.path.basename(path),
                })
    return gallery
