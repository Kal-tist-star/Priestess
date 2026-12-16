"""表情包服务 V3 — 支持官方表情包 + 内置表情包

表情包来源优先级：
  1. assets/stickers/{人设目录}/ 下的官方表情包（用户安装）
  2. assets/chibi/ 下的内置 PPG 表情包（兜底）

用户可以随时添加新的官方表情包，程序自动识别。
"""

import hashlib
import io
import os
import threading
from pathlib import Path
import re
import zlib
import random
from datetime import datetime, timedelta
from typing import Optional, Tuple, List, Dict
from ..utils.path_utils import project_root, data_root
from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.logger import get_logger

logger = get_logger(__name__)

CHIBI_DIR = project_root() / "assets" / "chibi"
STICKERS_DIR = project_root() / "assets" / "stickers"
# 共用梗图库（不是任何一位人设的自画像；见 load_pack_meta 的说明）
PACKS_DIR = STICKERS_DIR / "_packs"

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
    # 思考系（本库没有"认真思考"的图，只有一张吹泡泡糖的敷衍脸；
    # 所以 thinking 没有素材，宁可不发也不拿敷衍脸冒充思考）
    "思考": "thinking", "疑惑": "thinking", "困惑": "thinking",
    "懵": "thinking", "emmm": "thinking", "额": "thinking",
    "不知道": "thinking", "让我想想": "thinking",
    # 敷衍系（2026-10-21 由 thinking 图的实际内容拆出）
    "敷衍": "meh", "无语": "meh", "服了": "meh", "懒得": "meh",
    # 惊讶系
    "惊讶": "surprised", "震惊": "surprised", "没想到": "surprised",
    "卧槽": "surprised", "天哪": "surprised", "不是吧": "surprised",
    "真的假的": "surprised", "离谱": "surprised", "逆天": "surprised",
    # 生气系
    "生气": "angry", "愤怒": "angry", "烦躁": "angry",
    "气死": "angry", "讨厌": "angry", "烦": "angry",
    "滚": "angry",
    # 有钱/炫耀系（2026-10-21 由 angry_2 图的实际内容拆出）
    "有钱": "money", "发了工资": "money", "请客": "money", "出货": "money",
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
# 允许下划线与数字：共用梗图库的 tag 带包前缀（如 ``bqb_deyi``），既要能与
# 人设自有 tag（``happy``）并存，又要能被同一个解析器认出来。
_STICKER_RE = re.compile(r'\[(?:sticker|表情包)[：:]([a-zA-Z0-9_一-鿿]+)\]')

# ── 缓存 ──
_installed_cache: Dict[str, Dict[str, List[str]]] = {}
_cache_valid = False

# ── 共用梗图库（pack）──
_pack_cache: Dict[str, tuple] = {}
_write_lock = threading.RLock()


def _pack_entries(extra_root=None):
    """运行时只加载内置包。第二个根仅供显式指定的隔离收藏演练。"""
    roots = [PACKS_DIR]
    if extra_root is not None:
        roots.append(Path(extra_root))
    for root in roots:
        try:
            folders = sorted(root.iterdir())
        except OSError:
            continue
        for folder in folders:
            index = folder / _META_FILENAME
            try:
                key = str(folder.resolve())
                if not folder.resolve().is_relative_to(root.resolve()):
                    continue
                mtime = index.stat().st_mtime_ns
            except (OSError, RuntimeError):
                continue
            cached = _pack_cache.get(key)
            if not cached or cached[0] != mtime:
                raw = load_json_or(index, {})
                tags = raw.get("tags") if isinstance(raw, dict) else None
                cached = (mtime, tags if isinstance(tags, dict) else {})
                _pack_cache[key] = cached
            for tag, item in cached[1].items():
                if not isinstance(item, dict) or not item.get("file"):
                    continue
                try:
                    path = (folder / str(item["file"])).resolve()
                    if (path.is_relative_to(key) and path.is_file()
                            and path.suffix.lower() in {".png", ".webp", ".gif", ".jpg", ".jpeg"}):
                        yield str(tag).lower(), path, item
                except (OSError, RuntimeError, ValueError):
                    continue


def _scan_packs(extra_root=None) -> Dict[str, List[str]]:
    result = {}
    for tag, path, _ in _pack_entries(extra_root):
        result.setdefault(tag, [str(path)])
    return result


def save_user_sticker(image_bytes: bytes, persona: str, description: str, *,
                      collection_root=None) -> Optional[str]:
    """默认关闭。只向调用方明确提供的演练目录写入，不接收聊天附件。"""
    if (collection_root is None or not re.fullmatch(r"[\w-]{1,64}", persona)
            or not image_bytes or len(image_bytes) > 5 * 1024 * 1024):
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(image_bytes)) as im:
            kind = im.format
            if kind not in {"PNG", "JPEG", "GIF", "WEBP"} or im.width * im.height > 16000000:
                return None
            if not (kind in {"GIF", "WEBP"} or "A" in im.getbands() or "transparency" in im.info
                    or re.search("表情|梗图|卡通|二次元", description)):
                return None
            im.load()
        digest = hashlib.sha256(image_bytes).hexdigest()
        tag = "user_" + digest[:8]
        folder = Path(collection_root) / ("user_" + persona)
        with _write_lock:
            folder.mkdir(parents=True, exist_ok=True)
            if folder.resolve().parent != Path(collection_root).resolve():
                return None
            index = folder / _META_FILENAME
            raw = load_json_or(index, None) if index.exists() else {"tags": {}}
            if not isinstance(raw, dict) or not isinstance(raw.get("tags"), dict):
                return None
            tags = raw["tags"]
            if tag in tags and tags[tag].get("hash") != digest:
                tag = "user_" + digest
            file = folder / (digest + "." + kind.lower())
            if file.exists():
                if file.is_symlink() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                    return None
                if tags.get(tag, {}).get("hash") == digest:
                    return tag
            created = False
            try:
                if not file.exists():
                    with file.open("xb") as output:
                        created = True
                        output.write(image_bytes)
                meaning = understand_sticker(description, persona) or {}
                tags[tag] = dict(file=file.name, source="user", hash=digest,
                                 description=description, emotion=meaning.get("emotion", []))
                save_json_atomic(index, raw)
            except Exception:
                if created:
                    file.unlink(missing_ok=True)
                raise
            invalidate_pack_cache()
            return tag
    except Exception:
        logger.warning("表情包收藏演练未保存")
        return None


def invalidate_pack_cache():
    global _cache_valid
    _pack_cache.clear()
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
        # 下划线开头的是别的东西（``_packs`` 是共用梗图库），不是人设目录
        if persona_dir.name.startswith("_"):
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
    _pack_cache.clear()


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

    # 共用梗图库：谁都能用，但人设自有 tag 优先（真撞名时"她自己的脸"赢）
    for tag, files in _scan_packs().items():
        merged.setdefault(tag, list(files))

    return merged


# ── 核心函数 ──

def get_sticker_path(emotion: str, persona: str = "") -> Optional[str]:
    """根据情绪标签返回贴纸图片绝对路径"""
    stickers = _get_stickers_for_persona(persona or "银狼")

    files = stickers.get(emotion) or stickers.get(EMOTION_TO_STICKER.get(emotion)) or []
    paths = [f if os.path.isabs(f) else str(CHIBI_DIR / f) for f in files]
    available = [path for path in paths if os.path.isfile(path)]
    return random.choice(available) if available else None


def get_sticker_files(tag: str, persona: str = "") -> List[str]:
    """某个 tag 下的全部图片绝对路径（**稳定顺序**，给同步层用）

    与 ``get_sticker_path`` 的区别：那个随机挑一张（显示要变化），这个按扫描
    顺序全给（同步要对账 —— 同一个 tag 两次推不同文件，md5 永远对不上）。
    """
    stickers = _get_stickers_for_persona(persona or "银狼")
    out: List[str] = []
    for filename in stickers.get(tag) or []:
        path = filename if os.path.isabs(filename) else str(CHIBI_DIR / filename)
        if os.path.exists(path):
            out.append(path)
    return out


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


def iter_sticker_tags(text: str) -> List[str]:
    """列出文本里所有表情包标签（小写）

    给"她真的发出去了"这一侧用：只有新生成的回复才该记使用，历史消息重建时
    重新解析不能算（否则重开一次应用，冷却时间就被自己刷满）。
    """
    return [m.group(1).strip().lower() for m in _STICKER_RE.finditer(text or "")]


def strip_sticker_tags(text: str) -> str:
    """移除所有表情包标签（用于微信端）"""
    return _STICKER_RE.sub('', text).strip()


def limit_reply_stickers(text: str, allow_one: bool, *, offered=None, persona='') -> str:
    """只保留本轮允许的第一张，正文和原有换行原样通过。"""
    first = _STICKER_RE.search(text)
    if first is None:
        return text
    if not allow_one:
        return strip_sticker_tags(text)
    kept = False

    def select(match):
        nonlocal kept
        tag = match.group(1).lower()
        if kept or (offered is not None and
                    (tag not in offered or not get_sticker_path(tag, persona))):
            return ""
        kept = True
        return match.group() if offered is None else f"[sticker:{tag}]"

    return _STICKER_RE.sub(select, text)


def iter_sticker_segments(text: str) -> List[Tuple[str, str]]:
    """按出现顺序切成 ``("text", 文本)`` / ``("sticker", tag)`` 段。

    出站链路要的正是这个顺序：她说"就这"然后甩一张嘲讽脸，两段的前后
    关系是有意义的，先拼文本再补表情会让语义反过来。空文本段不产出。

    与 ``parse_stickers`` 的区别是**不查本地图库**：出站要的是标签本身，
    "有没有图"由 ``QqSender`` / ``QqReplySink`` 各自判（前者决定发原生
    ``mface`` 还是退回 ``image``，后者决定要不要产生这一行）。在这里查图
    会提前把"没有本地文件但有收藏表情"判死。
    """
    segments: List[Tuple[str, str]] = []
    cursor = 0
    for m in _STICKER_RE.finditer(text or ""):
        chunk = text[cursor:m.start()]
        if chunk.strip():
            segments.append(("text", chunk.strip()))
        segments.append(("sticker", m.group(1).strip().lower()))
        cursor = m.end()
    tail = (text or "")[cursor:]
    if tail.strip():
        segments.append(("text", tail.strip()))
    return segments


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
                                     persona: str = "",
                                     tags: Optional[List[str]] = None) -> str:
    """获取贴纸推荐的 prompt 注入文本

    ``tags`` 给值时只列这几个（P4：决定了"这轮可能发图"之后，把候选从 20 个
    收窄到最多 3 个 —— 选项太多模型反而挑不准，且整套标签每轮注入就是噪声源）。
    """
    stickers = _get_stickers_for_persona(persona or "银狼")
    available = list(stickers.keys())
    meta = load_sticker_meta(persona or "银狼")
    if tags is not None:
        available = [t for t in tags if t in stickers]
    if not available:
        return ""

    tag_desc = {
        "happy": "开心/庆祝", "smug": "得意/酷", "thinking": "思考/疑惑",
        "surprised": "惊讶/震惊", "angry": "生气/烦躁", "sad": "难过/伤心",
        "shy": "害羞/脸红", "love": "心动/喜欢", "greet": "打招呼",
        "bye": "再见", "sleep": "困了/晚安", "eat": "吃东西",
        "play": "玩游戏", "fight": "战斗/加油", "dead": "倒了/输了",
        "laugh": "大笑/笑死", "cool": "帅气/厉害", "doubt": "质疑",
        "plead": "求求/拜托", "proud": "骄傲/自豪",
        "meh": "敷衍/懒得接话", "money": "有钱/炫耀",
        "sam": "机甲出击", "relaxed": "安心", "wow": "惊讶/期待",
    }

    lines = ["## 表情包使用指南"]
    lines.append(f"可在文字后配一张图，格式如 [sticker:{available[0]}]。")
    lines.append("")
    lines.append("可用标签：")
    for tag in available:
        # 三件套里的 description 是"这张图在说什么"，比 tag 名准得多
        desc = (meta.get(tag, {}).get("description")
                or tag_desc.get(tag, tag))
        lines.append(f"  [{tag}] — {desc}")

    lines.append("")
    lines.append("对方发图时可回同情绪的图，低落时不发搞笑图。间隔至少3轮，一轮最多1张。"
                 "只从上面挑，没合适的就用文字回应。")
    return "\n".join(lines)


# ── 三件套标注 / 时机 / 频控（B1 P4）──────────────────────────────

_META_FILENAME = "stickers.json"
_meta_cache: Dict[str, tuple] = {}      # persona_dir -> (mtime_ns, meta)

_FALLBACK_DESC = {
    "happy": "开心、庆祝、好耶", "smug": "得意、不屑、就这",
    "thinking": "思考、疑惑、让我想想", "surprised": "惊讶、震惊、离谱",
    "angry": "生气、烦躁、无语", "sad": "难过、委屈、累了",
    "shy": "害羞、脸红、不好意思", "love": "心动、喜欢、想你",
    "greet": "打招呼、你好、在吗", "bye": "再见、拜拜",
    "sleep": "困了、睡了、晚安", "eat": "饿了、吃东西",
    "play": "玩游戏、开黑", "fight": "加油、战斗",
    "dead": "输了、寄了", "laugh": "大笑、笑死",
    "cool": "厉害、帅", "doubt": "不信、真的吗",
    "plead": "求求、拜托", "proud": "骄傲、自豪",
    "meh": "敷衍、懒得接话", "money": "有钱、炫耀",
    "sam": "机甲出击", "relaxed": "安心", "wow": "惊讶、期待",
}


def _persona_dir_name(persona: str) -> str:
    return PERSONA_DIR_MAP.get(persona, persona)


def load_sticker_meta(persona: str = "") -> Dict[str, dict]:
    """每个 tag 的三件套：``emotion`` / ``description`` / ``recommendation``

    优先读 ``assets/stickers/{dir}/stickers.json``（P4 标注，对齐 STICKERCONV 的
    三件套 + Sticker820K 的情绪/风格/OCR）。文件缺失或格式不合法时，退回
    "文件名即 tag + 一句内置描述" —— 与 P4 之前的行为等价，所以老素材不用改。

    标注按 **tag** 打，不按文件打：同一 tag 的多张图共用一个语义描述。
    """
    dir_name = _persona_dir_name(persona)
    path = STICKERS_DIR / dir_name / _META_FILENAME
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = None

    cached = _meta_cache.get(dir_name)
    if cached and cached[0] == mtime:
        return _merge_pack_meta(cached[1])

    meta: Dict[str, dict] = {}
    if mtime is not None:
        raw = load_json_or(path, {})
        entries = raw.get("tags") if isinstance(raw, dict) else None
        if isinstance(entries, dict):
            for tag, item in entries.items():
                if not isinstance(item, dict):
                    continue
                emo = item.get("emotion") or []
                if isinstance(emo, str):
                    emo = [emo]
                meta[str(tag).lower()] = {
                    "emotion": [str(e) for e in emo],
                    "description": str(item.get("description") or ""),
                    "recommendation": str(item.get("recommendation") or ""),
                    "styles": [str(s) for s in (item.get("styles") or [])],
                    "ocr": str(item.get("ocr") or ""),
                }

    # 没标注的 tag 用内置描述补齐（不覆盖已有标注）
    for tag in _scan_installed().get(dir_name, {}):
        meta.setdefault(tag, {
            "emotion": [],
            "description": _FALLBACK_DESC.get(tag, tag),
            "recommendation": "",
            "styles": [],
            "ocr": "",
        })

    _meta_cache[dir_name] = (mtime, meta)
    return _merge_pack_meta(meta)


def _merge_pack_meta(meta: Dict[str, dict]) -> Dict[str, dict]:
    """把人设自有标注与共用梗图库合并（人设优先，梗图只补空缺）

    单独拎成函数是因为 ``load_sticker_meta`` 有两条返回路径（缓存命中 / 重新
    解析）—— 只在其中一条里合并的话，第二次调用就会"梗图库忽然消失"。
    """
    pack_meta = load_pack_meta()
    if not pack_meta:
        return meta
    merged = dict(meta)
    for tag, entry in pack_meta.items():
        merged.setdefault(tag, entry)
    return merged


def load_pack_meta(extra_root=None) -> Dict[str, dict]:
    meta = {}
    for tag, _, item in _pack_entries(extra_root):
        emo = item.get("emotion") or []
        if isinstance(emo, str):
            emo = [emo]
        meta.setdefault(tag, {
            "emotion": [str(e) for e in emo] if isinstance(emo, list) else [],
            "description": str(item.get("description") or ""),
            "recommendation": str(item.get("recommendation") or ""),
            "styles": item.get("styles") if isinstance(item.get("styles"), list) else [],
            "ocr": str(item.get("ocr") or ""),
        })
    return meta


def invalidate_meta_cache():
    _meta_cache.clear()


def _similarity(a: str, b: str) -> float:
    """两段短文本的相似度（0-1）

    用字符级 bigram 重合度，不用 ``difflib``：表情包描述都是十几个字的短句，
    bigram 足够稳，而且不依赖随机哈希。
    """
    if not a or not b:
        return 0.0
    ga = {a[i:i + 2] for i in range(len(a) - 1)}
    gb = {b[i:i + 2] for i in range(len(b) - 1)}
    if not ga or not gb:
        return 1.0 if a == b else 0.0
    return len(ga & gb) / len(ga | gb)


def understand_sticker(description: str, persona: str = "",
                        threshold: float = 0.2) -> Optional[dict]:
    """把"一张图的内容描述"翻译成"这张图想表达什么"

    她收到图时，视觉模型只会说"一只柴犬在笑"。这一步在自己图库的
    ``description`` 上做文字相似，命中才敢说"这是想表达开心"。

    **未命中就返回 None，不做情绪推断** —— 把不懂的图硬解读成某种情绪，
    比"没看懂"更糟：对方会觉得她在装懂。
    """
    if not description or not description.strip():
        return None
    best = None
    tied = False
    compact = description.replace("着", "")
    expressive = (re.search(r"表情|卡通|梗图|笑|哭|脸|嘴|眼|惊吓|气鼓鼓|叉腰|比心", compact)
                  or any(len(k) >= 2 and k in compact for k in EMOTION_TO_STICKER))
    for tag, item in load_sticker_meta(persona).items():
        target = item.get("description") or tag
        score = _similarity(description, target)
        if expressive:
            # “叉着腰”和“叉腰”指同一动作，物件描述不放宽门槛。
            score = max(score, _similarity(compact, target.replace("着", "")))
        elif (score < 0.35 and description not in target
              and sum(any(part[i:i+2] in description for i in range(len(part)-1))
                      for part in re.split("[，、。]", target)) < 2):
            # 单个物件也可能与梗图局部重合，不能据此猜测对方的情绪。
            continue
        if best is None or score > best[1]:
            best = (tag, score, item)
            tied = False
        elif score == best[1]:
            tied = True
    if not best or tied or best[1] < threshold:
        return None
    tag, score, item = best
    return {
        "tag": tag,
        "score": round(score, 3),
        "emotion": list(item.get("emotion") or []),
        "description": item.get("description") or tag,
        "recommendation": item.get("recommendation") or "",
    }


def sticker_meaning(description, persona):
    """只把匹配到的标签与情绪写入当前消息，不保存图片或补猜情绪。"""
    try:
        match = understand_sticker(description, persona)
        if match and match["emotion"]:
            return {"tag": match["tag"], "emotion": match["emotion"]}
    except Exception:
        logger.warning("未能匹配图意，保留原始描述")
    return None


# ── 时机与频控 ──

def _usage_path(persona: str):
    return data_root() / "memories" / f"{persona}_sticker.json"


def load_usage(persona: str) -> dict:
    """读取发图记录（``{persona}_sticker.json``）

    结构：``{"turn": 0, "last_sticker_turn": -999, "recent": [...],
    "same_tag_cooldown_h": 6}``。
    """
    data = load_json_or(_usage_path(persona), {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("turn", 0)
    data.setdefault("last_sticker_turn", -999)
    data.setdefault("recent", [])
    data.setdefault("same_tag_cooldown_h", 6)
    if not isinstance(data["recent"], list):
        data["recent"] = []
    return data


def save_usage(persona: str, data: dict) -> None:
    save_json_atomic(_usage_path(persona), data)


def sticker_on_cooldown(persona: str, tag: str, contact_id: Optional[str] = None,
                        now: Optional[datetime] = None, hours: Optional[float] = None, *, usage=None) -> bool:
    """同一张图在冷却期内不重发（真人不会连着发同一张）

    ``contact_id`` 参与判定：对 A 发过的图，对 B 还能发 —— 两个人不会互相
    对账，但同一个人会记得"你刚发过"。
    """
    data = usage if usage is not None else load_usage(persona)
    limit = hours if hours is not None else float(data.get("same_tag_cooldown_h", 6))
    now = now or datetime.now()
    for item in data.get("recent", []):
        if not isinstance(item, dict):
            continue
        if item.get("tag") != tag:
            continue
        if (item.get("contact_id") or None) != (contact_id or None):
            continue
        ts = item.get("ts")
        if not ts:
            continue
        try:
            when = datetime.fromisoformat(str(ts))
        except ValueError:
            continue
        if now - when < timedelta(hours=limit):
            return True
    return False


def note_sticker_used(persona: str, tag: str, contact_id: Optional[str] = None,
                       turn_index: Optional[int] = None,
                       now: Optional[datetime] = None) -> None:
    """记一次"真的发出去了"

    只在她确实输出了 ``[sticker:x]`` 时调用。写失败只记日志不抛 —— 发图记录坏了
    最多多发一张图，不能因此让整条回复发不出去。
    """
    try:
        data = load_usage(persona)
        now = now or datetime.now()
        if turn_index is None:
            turn_index = int(data.get("turn", 0)) + 1
        data["turn"] = max(int(data.get("turn", 0)), turn_index)
        data["last_sticker_turn"] = int(turn_index)
        recent = [r for r in data.get("recent", []) if isinstance(r, dict)]
        recent.append({"tag": tag, "ts": now.isoformat(timespec="seconds"),
                       "contact_id": contact_id})
        data["recent"] = recent[-20:]
        save_usage(persona, data)
    except Exception:
        logger.warning("记录表情包使用失败（不影响回复）: %s", tag, exc_info=True)


def bump_sticker_turn(persona: str) -> int:
    """"又过了一轮"——每产生一条 AI 回复调用一次（不带图也要调）

    turn 必须在**回复落地**时前进，不能在构建 prompt 时前进：prompt 一轮里可能
    被构建多次（重试、快照校验、界面刷新），在那里加一，同一轮的决定就会漂移，
    连"3 轮内不连发"也会失效。
    """
    try:
        data = load_usage(persona)
        turn = int(data.get("turn", 0)) + 1
        data["turn"] = turn
        save_usage(persona, data)
        return turn
    except Exception:
        logger.warning("表情包轮次前进失败（不影响回复）", exc_info=True)
        return 0


def record_reply_turn(persona, contact_id, turn_id, text):
    """正式回复一次写入轮次和至多一张图。重试沿用同一输入标识。"""
    with _write_lock:
        usage = load_usage(persona)
        seen = usage.get("reply_keys", [])
        key = hashlib.sha256(f"{contact_id}:{turn_id}".encode()).hexdigest()
        if key in seen:
            return
        usage["reply_keys"] = (seen + [key])[-256:]
        usage["turn"] = int(usage["turn"]) + 1
        tags = iter_sticker_tags(text)
        if tags:
            usage["last_sticker_turn"] = usage["turn"]
            usage["recent"] = (usage["recent"] + [{
                "tag": tags[0], "contact_id": contact_id,
                "ts": datetime.now().isoformat(timespec="seconds"),
            }])[-20:]
        save_usage(persona, usage)


def should_offer_sticker(*, relation_stage: str, mood: str,
                          user_emotion: str, last_sticker_turn: int,
                          turn_index: int, got_image: bool,
                          persona: str = "", roll: Optional[float] = None,
                          freq: Optional[float] = None) -> bool:
    """这一轮要不要**考虑**发图（不是"必须发"）

    与 ``ProactiveSystem.should_reply()`` 同属一个决策点：都是"这一轮要不要
    有多余动作"。全部判据都很便宜，无模型调用。

    ``roll`` 只给测试用；正常路径用 ``crc32(persona:turn)`` 派生一个稳定的
    0-1 值 —— 用 ``random`` 会让同一个 prompt 每构建一次决定就变（G-11 快照
    门禁会红，而且线上重试会莫名其妙多一张图）。
    """
    if relation_stage == "stranger":
        return False
    if mood in ("cold", "annoyed"):
        return False

    # 重启后 turn 会从头开始，而 last_sticker_turn 是上一进程的绝对值；
    # 不校正的话 `turn - last` 永远是负数，"连发"判断就一劳永逸失效。
    if last_sticker_turn > turn_index:
        last_sticker_turn = -999
    if turn_index - last_sticker_turn < 3:
        return False

    if got_image and relation_stage != "acquaintance":
        return True

    if freq is None:
        freq = 0.3
    if roll is None:
        seed = f"{persona}:{turn_index}"
        roll = (zlib.crc32(seed.encode("utf-8")) % 10000) / 10000.0
    return roll < freq


def _stage_frequency(relationship) -> float:
    """从 RelationshipStage 取该阶段的"表情包频率"，取不到就按朋友档 0.5"""
    try:
        from .relationship_stage import STAGES
        stage = relationship.get_stage() if relationship else "stranger"
        return float(STAGES.get(stage, {}).get("表情包频率", 0.5))
    except Exception:
        return 0.5


_EMOTION_ALIASES = {
    **EMOTION_TO_STICKER, "愉悦": "happy", "低落": "sad", "沮丧": "sad",
    "疲惫": "tired", "疑惑": "confused", "无语": "annoyed",
}


def _emotion_key(word):
    word = str(word).strip().lower()
    return _EMOTION_ALIASES.get(word, word)


def resolve_sticker_tags(persona: str, user_emotion: str = "", ai_mood: str = "",
                          limit: int = 3, *, user_query="", meaning=None, exclude=()) -> List[str]:
    """只在当前情绪匹配的可用图里排序，AI 自身心情不代替用户的场景。"""
    emotion = _emotion_key(user_emotion)
    image_emotions = [_emotion_key(e) for e in (meaning or {}).get("emotion", [])]
    if emotion == "sad" or "sad" in image_emotions or re.search(
            "难过|低落|沮丧|伤心|想哭|心情不好|不开心|(?:没|不)(?:生气|喜欢|高兴)|(?:别|不要)发图", user_query):
        return []
    if emotion in {"", "中性", "平静", "neutral", "calm"}:
        emotion = next((e for e in image_emotions if e and e != "calm"), "")
        if not emotion:
            emotion = next((_emotion_key(k) for k in _EMOTION_ALIASES
                            if len(k) >= 2 and k == user_query.strip(" 。！!")), "")
    if not emotion or emotion == "sad" or limit <= 0:
        return []
    persona = persona or "银狼"
    meta = load_sticker_meta(persona)
    scores = []
    for tag, files in _get_stickers_for_persona(persona).items():
        if tag in exclude or not any(os.path.isfile(f) for f in files):
            continue
        item = meta.get(tag, {})
        emotions = [_emotion_key(e) for e in item.get("emotion", [])] or [tag]
        if emotion not in emotions or "sad" in emotions:
            continue
        similarity = max(_similarity(user_query, item.get(key, ""))
                         for key in ("recommendation", "description"))
        scores.append((tag, tag == (meaning or {}).get("tag"), similarity,
                       emotion == emotions[0], len(emotions)))
    scores.sort(key=lambda x: (not x[1], -x[2], not x[3], x[4], x[0]))
    return [row[0] for row in scores[:min(limit, 3)]]


def offer_sticker_for_prompt(*, persona: str, relationship=None, mood_engine=None,
                              emotion_trend=None, contact_id: Optional[str] = None,
                              got_image: bool = False, user_query="", meaning=None) -> dict:
    """给 ``PromptBuilder`` 用的一站式判定（只读，不落盘）

    返回 ``{"offer": bool, "tags": [...], "turn_index": int}``。
    **只读**很重要：prompt 每轮都会构建，如果这里顺手写盘，测试和试运行都会
    污染真实 data/。
    """
    empty = {"offer": False, "tags": [], "turn_index": 0}
    if not persona:
        return empty
    try:
        usage = load_usage(persona)
        turn_index = int(usage.get("turn", 0)) + 1

        stage = relationship.get_stage() if relationship else "stranger"
        mood = getattr(mood_engine, "mood", "") if mood_engine else ""
        emotion = ""
        try:
            emotion = emotion_trend.current.discrete if emotion_trend else ""
        except Exception:
            emotion = ""

        offer = should_offer_sticker(
            relation_stage=stage,
            mood=mood,
            user_emotion=emotion,
            last_sticker_turn=int(usage.get("last_sticker_turn", -999)),
            turn_index=turn_index,
            got_image=got_image,
            persona=persona,
            # 未收图时沿用已有关系频率和确定性抽样。
            freq=_stage_frequency(relationship) * 0.9,
        )
        if not offer:
            return {"offer": False, "tags": [], "turn_index": turn_index}

        blocked = {r["tag"] for r in usage["recent"] if isinstance(r, dict) and r.get("tag")
                   and sticker_on_cooldown(persona, r["tag"], contact_id, usage=usage)}
        tags = resolve_sticker_tags(persona, emotion, mood, user_query=user_query or "",
                                     meaning=meaning if got_image else None, exclude=blocked)
        if not tags:
            return {"offer": False, "tags": [], "turn_index": turn_index}
        return {"offer": True, "tags": tags, "turn_index": turn_index}
    except Exception:
        logger.warning("表情包时机判定失败，这一轮不发图", exc_info=True)
        return empty


# ── 向后兼容 ──

AVAILABLE_TAGS = ", ".join(f"{k}({v})" for k, v in {
    "happy": "开心", "smug": "得意", "meh": "敷衍",
    "surprised": "惊讶", "angry": "生气", "money": "有钱",
    "shy": "害羞", "love": "心动", "cool": "酷",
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
        "meh": "敷衍", "money": "有钱",
        "sam": "机甲出击", "relaxed": "安心", "wow": "惊讶",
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
