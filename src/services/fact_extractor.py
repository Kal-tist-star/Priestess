# -*- coding: utf-8 -*-
"""事实抽取管线（批次 3, ADD-only）—— mem0 式逐轮事实蒸馏

设计:
· 每轮对话后台调 LLM, 抽取 0-3 条「值得长期记住的事实」(一句话、主语是用户);
· **ADD-only**: 事实只增不改不删 —— 新旧并存, 矛盾靠检索时近因+重要度排名解决
  (mem0 实测: 时序类查询 +29.6 分的关键就是不动旧账);
· 去重: 指纹(去标点/空白/小写) vs 会话内已见集合 + 库内近查重(跨重启);
· 降级: LLM 失败/本地提供商/解析不出 ⇒ 静默跳过 —— 原有整对保存路径一字不动;
· 开关: PURESIS_FACT_EXTRACT(默认 1); 本地提供商暂不接入(队列串行会拖慢回复,
  登记边界, 后续接本地空闲档)。
"""
import json
import re

from .fact_key import derive_fact_key, normalize_key
from .keyword_extractor import extract_keywords, determine_category

FACT_AI_MSG = "（已记下）"
_MAX_FACTS = 3
# 每天自动抽取最多落库 8 条（S5′，2026-12-10）：对齐大肥鱼默认的 8 条/天。
# 配额只数 kind='fact'（自动抽出的事实），不数普通对话记忆 —— 后者是
# 检索的原始素材，卡它等于卡住"她还记得聊过什么"。
DAILY_FACT_QUOTA = 8
_STOP_CHARS_RE = re.compile(r"[，。！？、；：\"'（）\[\]{}…·—~\s]")


def build_prompt(user_msg: str, ai_msg: str) -> str:
    return (
        "从下面的对话中提取值得长期记住的事实。只输出一个 JSON 数组，"
        '每项形如 {"fact": "一句话事实", "significance": 0.0到1.0, '
        '"fact_key": "用户.某个方面 或 空字符串"}，不要输出其他内容。\n'
        "规则：\n"
        "- 只记可持续的事实：身份/偏好/人际关系/计划/健康/工作/重要经历/承诺\n"
        "- 不记：寒暄、当下情绪、一次性行为、你自己的回复内容、闲聊细节\n"
        "- 每条一句话、以「用户」为主语、具体明确\n"
        "- 最多 3 条；没有值得记的就输出 []\n"
        "关于 fact_key（这条事实是「哪个方面的当前值」时才给）：\n"
        "- 格式固定为「用户.方面」，方面只能从这几个里选：住址/生日/年龄/职业/"
        "公司/学校/身高/体重/手机/作息/体检时间/约定时间\n"
        "- 键里**不许写具体的值**：写「用户.住址」，不写「用户.城西」\n"
        "- 多值的事（爱好、习惯、朋友、经历、口味）一律给空字符串\n"
        "- 拿不准就给空字符串，留空完全没关系\n\n"
        f"用户: {user_msg[:300]}\n"
        f"你: {ai_msg[:300]}"
    )


def parse_facts(text: str) -> list:
    """鲁棒解析: 剥 ``` 围栏 → 取首个 [ 到末个 ] → json.loads → 校验清洗。

    校验: fact 非空 str(5~120 字)、significance 数字裁到 [0,1]、最多 _MAX_FACTS 条
    (按 significance 降序留)。解析不出/为空 → []。
    """
    if not text:
        return []
    cleaned = re.sub(r"```[a-zA-Z]*", "", text)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        arr = json.loads(cleaned[start:end + 1])
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out = []
    for item in arr:
        if not isinstance(item, dict):
            continue
        fact = item.get("fact")
        if not isinstance(fact, str):
            continue
        fact = fact.strip()
        if not (5 <= len(fact) <= 120):
            continue
        try:
            sig = float(item.get("significance", 0.6))
        except (TypeError, ValueError):
            sig = 0.6
        out.append({"fact": fact,
                    "significance": min(1.0, max(0.0, sig)),
                    # 事实键：模型给了合格的就用它（它有上下文，比正则准），
                    # 没给/给脏了就用规则兜底（S2）。两路都不确定就是 None ——
                    # 留空只是"不参与取代"，给错键会顶掉一条真事实。
                    "fact_key": (normalize_key(item.get("fact_key"))
                                 or derive_fact_key(fact))})
    out.sort(key=lambda x: -x["significance"])
    return out[:_MAX_FACTS]


def fingerprint(text: str) -> str:
    """事实指纹: 去标点/空白/小写 —— 「你好！世界。」与「你好，世界」同指纹"""
    return _STOP_CHARS_RE.sub("", (text or "").lower())


def dedup_facts(facts, seen: set) -> tuple:
    """(指纹不在 seen 里的, 新指纹集合)"""
    kept, new_fps = [], set()
    for f in facts:
        fp = fingerprint(f["fact"])
        if fp and fp not in seen:
            kept.append(f)
            new_fps.add(fp)
    return kept, new_fps


def save_facts(storage, persona: str, facts, owner_id: str = None, *, session_id='', source_time='') -> list:
    """事实走生产写入路径(提取关键词→分类→save_memory): user_msg=事实, ai_msg=（已记下）

    owner_id: 这条事实归谁。不传则落 NULL，语义是"对所有对话可见"——
    主人从 QQ 说话时就查不到桌面端刚写的事实。调用方必须给值。
    返回实际保存的指纹列表(供调用方并入已见集合)。
    """
    saved_fps = []
    # S5′（2026-12-10）日配额：原来没有上限 —— 一轮最多 3 条，一天 300 轮
    # 就是 900 条，每条都参与检索、都在争 prompt 里的位置。取大鱼默认的
    # 8 条/天：少而精，宁可她今天只多记得 8 件事，也好过池子被淹没。
    from datetime import datetime as _dt
    day_start = _dt.now().replace(hour=0, minute=0, second=0,
                                  microsecond=0).isoformat()
    try:
        left = max(0, DAILY_FACT_QUOTA - storage.count_memories_since(
            persona, day_start, kind="fact"))
    except Exception:
        left = DAILY_FACT_QUOTA
    for f in facts:
        if left <= 0:
            break
        fact = f["fact"]
        kw = extract_keywords(fact)
        category = determine_category(kw.get("entities", {}),
                                      set(kw.get("topics", [])))
        storage.save_memory(
            persona_id=persona,
            user_msg=fact,
            ai_msg=FACT_AI_MSG,
            keywords=kw["keywords"],
            topics=kw.get("topics", []),
            category=category,
            emotion="",
            significance=f.get("significance", 0.6),
            entities=kw.get("entities", {}),
            owner_id=owner_id,
            # S1（2026-12-10）：这里显式声明"我写的是事实"，不再靠
            # user_msg 以「用户」开头这个隐式契约（见 storage_memory._source_weight）。
            kind="fact",
            **({'session_id': session_id, 'source_time': source_time} if source_time else {}),
        )
        saved_fps.append(fingerprint(fact))
        left -= 1
    return saved_fps


def read_recent_fingerprints(storage, persona: str, limit: int = 60,
                             owner_id: str = None) -> set:
    """跨重启去重: 读最近的抽取事实(以 FACT_AI_MSG 标记)的指纹集合

    owner_id 给了就只读该归属的事实——否则会拿别人的事实当"已记过"，
    导致这个人该记的事被静默跳过。
    """
    try:
        with storage._get_connection() as conn:
            cursor = conn.cursor()
            sql = """
                SELECT user_msg FROM memories
                WHERE persona_id = ? AND ai_msg = ?
            """
            params = [persona, FACT_AI_MSG]
            if owner_id is not None:
                sql += " AND owner_id = ?"
                params.append(owner_id)
            sql += " ORDER BY timestamp DESC LIMIT ?"
            params.append(limit)
            cursor.execute(sql, tuple(params))
            return {fingerprint(r[0]) for r in cursor.fetchall()}
    except Exception:
        return set()


async def maybe_extract_and_save(api_client, persona_manager, persona_name: str,
                                 user_msg: str, ai_msg: str, storage,
                                 seen: set = None, owner_id: str = None, session_id='', source_time='') -> list:
    """后台抽取编排: LLM → 解析 → 去重 → 落库。任何失败静默返回 []。

    seen: 会话级已见指纹集合(调用方持有, 原地更新); None 则新建(仅本轮内去重)。
    owner_id: 事实归属, 透传给 save_facts 与跨重启去重查询。
    """
    import copy
    if seen is None:
        seen = set()
    try:
        seen |= read_recent_fingerprints(storage, persona_name, owner_id=owner_id)
        analyst = copy.copy(persona_manager.get_persona(persona_name))
        analyst.system_prompt = (
            "你是事实抽取助手。从对话中提取值得长期记住的事实，"
            "只输出 JSON 数组，不输出任何其他内容。"
        )
        analyst.temperature = 0.1
        response = await api_client.chat(
            messages=[{
                "role": "user",
                "content": build_prompt(user_msg, ai_msg),
            }],
            persona=analyst,
            scene="extract",
        )
        facts = parse_facts(response or "")
        kept, new_fps = dedup_facts(facts, seen)
        if not kept:
            return []
        saved_fps = save_facts(storage, persona_name, kept, owner_id=owner_id,
                               session_id=session_id, source_time=source_time)
        seen |= set(saved_fps)
        return saved_fps
    except Exception:
        return []
