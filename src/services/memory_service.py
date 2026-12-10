"""人设独立记忆系统——情感追踪 + 对话持久 + 亲密度成长 + 偏好学习"""

import json
import re
from pathlib import Path
from datetime import datetime


# 事实抽取用：具体陈述的模式（2026-12-10 压测）
#
# 改造前 fact_keywords 全是态度类（我喜欢/我觉得/我想…），140 轮真实对话
# 只抽出 15 条，且全是"我觉得/我想"；而"早饭啃了半个面包""脚底磨了个
# 泡""枕头太高"这类**具体事实**一条都没进去 —— 30 道记忆回归题错了 14 道。
_FACT_PATTERNS = (
    # 时间 + 事：我今天/昨天/刚才/昨晚/周末… + 内容
    r"我(?:今天|昨天|刚才|昨晚|早上|中午|晚上|周末|最近|这几天|上周|前天)[^。！？\n]{2,40}",
    # 身体 / 随身物 + 状态词：脚底磨了个泡 / 手机屏幕摔碎了 / 枕头太高
    #
    # 2026-12-10 补：原来要求句子里有"我"（"我的脚…"），但真实台词是
    # 「脚底磨了个泡」「手机屏幕摔碎了」—— 主语被省略了，8 道离线召回题
    # 里正好漏掉这 2 道。改成「部位 + 状态词」配对命中。
    r"(?:我的?)?(?:脚|手|头|牙|胃|脖子|腰|腿|眼睛|嗓子|手机|电脑|键盘|枕头|床|空调|冰箱)"
    r"(?:底|上|里|屏|面|边)?(?:磨|疼|痛|伤|肿|摔|碎|坏|黄|漏|卡|响|高|低|软|硬|脏)",
    # 动作 + 结果：我给自己煮了碗面 / 我买的新枕头到了（"我"和动词之间允许垫字）
    r"我[^。！？\n]{0,8}(?:摔|丢|忘|买|煮|做|吃|喝|看|听|学|养|爬|洗|修|换|搬|磨)[了过]?[^。！？\n]{2,40}",
    # 身边人：我妈/同事/朋友/组长… + 内容
    r"我(?:妈|爸|家里|同事|朋友|组长|老板|舍友|室友)[^。！？\n]{2,40}",
)

# 「我在问自己说过什么」这种句子不进事实库（2026-12-10）。
# 真实数据里全是这种：「我说过我脚怎么了来着？」「我提过楼下修路几点开始？」——
# 它们是**提问**，不是事实；存下来会抢检索位，还会被她当成"我记得的事"复述。
# 只挡"问自己说过什么"这一种形态：正常的「我说过我不吃香菜」是陈述，照收。
_META_QUESTION = re.compile(
    # 负向断言：`我提过的那家店…` 里「提过的」是定语，后半句是真事实，别误伤。
    r"(?:我|咱)(?:是不是)?(?:说过|提过|跟你(?:说|讲)过|和你(?:说|讲)过|讲过)(?!的)"
    # {0,30} 必须非贪婪：贪婪会吃到句尾再找疑问词，而「多少个红绿灯」这种
    # 疑问词在中间、句尾是「过」的句子就漏了（2026-12-10 实测漏判）。
    r"[^。！？\n]{0,30}?(?:吗|呢|来着|几点|多久|什么时候|哪里|哪儿|哪个|什么|啥|多少|怎么)"
    r"|你还记得我[^。！？\n]{0,20}(?:吗|么|什么|啥)"
)

# 纯问句：整句就是在问，没有一个字的陈述。
# 2026-12-10 实测：`我手机呢？` / `我脚怎么了来着？` 这类也被 record_exchange
# 存成了记忆，查「手机」时它排第一 —— 除了占位什么用都没有。
# 只抓**短**问句（≤18 字）：长的往往带信息（「我说我煮了碗面，放了几个蛋？」）。
_BARE_QUESTION = re.compile(
    r"^(?:我|你|咱|他|她)?[^。！\n]{0,16}?(?:来着|吗|呢|什么|啥|几|多少|哪|怎么)[?？]?$"
)


def _is_meta_question(text: str) -> bool:
    """这句话是不是「单纯在问」，而不是陈述。

    两类：①问自己说过什么（`我说过我脚怎么了来着？`）；
    ②整句就是个短问句（`我手机呢？`）。两类都该挡在事实库外。
    """
    s = (text or "").strip()
    if not s:
        return False
    if _META_QUESTION.search(s):
        return True
    # `_BARE_QUESTION` 本身就以疑问词收尾，不必再要求问号 ——
    # 2026-12-10 实测漏判「我平时喝什么」（压测时被存成 facts 的正是这种）。
    return bool(_BARE_QUESTION.match(s))


# 查询字里不算信息的字（RAG 相关性打分用）
_QUERY_STOP = set("的了是在我你他她它们吗呢吧啊哦嗯呀嘛啦这那就都也很还"
                  "一不没么什怎样些个和有要会能")


def _memory_dir() -> Path:
    from ..utils.path_utils import data_root
    d = data_root() / "memories"
    d.mkdir(parents=True, exist_ok=True)
    return d


class MemoryService:
    """每人设独立记忆——情感追踪 + 学习成长"""

    def __init__(self):
        self._dir = _memory_dir()
        self._cache = {}

    def _path(self, persona: str) -> Path:
        safe = persona.replace("/", "_").replace("\\", "_")
        return self._dir / f"{safe}.json"

    def _load(self, persona: str) -> dict:
        if persona in self._cache:
            return self._cache[persona]
        path = self._path(persona)
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                data = self._migrate(data)
            except Exception:
                data = self._empty(persona)
        else:
            data = self._empty(persona)
        self._cache[persona] = data
        return data

    def _save(self, persona: str, data: dict):
        self._cache[persona] = data
        # 原子写：原来直接 open(w) 覆盖，进程在写一半时挂掉会留下截断的 JSON，
        # 下次 _load 解析失败 → 整份记忆静默退回默认值。
        from ..utils.atomic_json import save_json_atomic
        save_json_atomic(self._path(persona), data)

    def _empty(self, persona: str) -> dict:
        return {
            "persona": persona,
            "created": datetime.now().isoformat(),
            "facts": [],
            "history": [],
            "emotions": {},
            "preferences": [],
            "topics": [],
            "bond": 0,
            "total_exchanges": 0,
            "ai_insights": [],      # AI生成的深度洞察
            "last_summarized": 0,   # 上次总结时的exchange数
        }

    def add_ai_insight(self, persona: str, insight: str):
        """添加AI生成的深度洞察（替代关键词提取）"""
        data = self._load(persona)
        if "ai_insights" not in data:
            data["ai_insights"] = []
        data["ai_insights"].append({
            "text": insight,
            "time": datetime.now().isoformat(),
        })
        # 保留最近20条
        if len(data["ai_insights"]) > 20:
            data["ai_insights"] = data["ai_insights"][-20:]
        self._save(persona, data)

    def get_ai_insights(self, persona: str) -> list:
        data = self._load(persona)
        return data.get("ai_insights", [])

    def get_recent_insights(self, persona: str, limit: int = 4,
                            max_age_days: int = 21, now=None) -> list:
        """新鲜洞察（批次 8A）: 限条数 + 过期过滤。

        洞察有保质期 —— 21 天前的自省/认知总结不再常驻 prompt（陈年旧账
        反而误导当前语境）。返回 [{text, time}]，新的在前。仅供注入；
        历史全量仍走 get_ai_insights。
        """
        from datetime import datetime as _dt, timedelta as _td
        now = now or _dt.now()
        cutoff = now - _td(days=max_age_days)
        fresh = []
        for item in self.get_ai_insights(persona):
            try:
                t = _dt.fromisoformat(item.get("time", ""))
            except (TypeError, ValueError):
                continue
            if t >= cutoff:
                fresh.append(item)
        return fresh[-limit:]

    def get_milestone(self, persona: str) -> str:
        """获取当前里程碑（如有）"""
        data = self._load(persona)
        n = data.get("total_exchanges", 0)
        # 里程碑: 100, 200, 500, 1000, 2000...
        milestones = {100: "100轮对话", 200: "200轮对话", 500: "500轮对话",
                      1000: "1000轮对话", 2000: "2000轮对话"}
        for m, label in milestones.items():
            if n == m:
                return f"🎉 你们已经聊了{label}！可以自然地提一下，像朋友间庆祝小里程碑。"
        # 7天的倍数
        import datetime
        created = data.get("created", "")
        if created:
            try:
                created_date = datetime.datetime.fromisoformat(created)
                days = (datetime.datetime.now() - created_date).days
                if days > 0 and days % 7 == 0 and n > 10:
                    return f"🎉 你们认识已经{days}天了。可以自然地提一下。"
            except Exception:
                pass
        return ""

    def should_do_daily_recap(self, persona: str) -> bool:
        """检查今天是否已经做过每日回顾"""
        data = self._load(persona)
        last_recap = data.get("last_daily_recap", "")
        today = datetime.now().strftime("%Y-%m-%d")
        return last_recap != today

    def mark_daily_recap_done(self, persona: str):
        """标记今日回顾已完成"""
        data = self._load(persona)
        data["last_daily_recap"] = datetime.now().strftime("%Y-%m-%d")
        self._save(persona, data)

    def build_deep_context(self, persona: str, query: str = None,
                           storage=None) -> str:
        """构建深度记忆上下文——结合结构化记忆和完整对话片段

        Args:
            persona: 人设名称
            query: 当前用户消息（用于 RAG 排序，只挑相关的几段）
            storage: StorageService 实例；None 时自建（兼容旧调用方）。
                显式传入可避免「主链路写 A 库、这里读 B 库」的路径分裂
                （2026-12-10 压测踩到：传了自定义 db_path 后这里读到空库，
                整段深度回忆静默失效）。

        2026-12-10 三处改动：
        · limit 100 → 400（覆盖更长的历史，原来只摸到最近 100 条）
        · 相关性：原来「重叠≥2 就收」然后取**过滤后时间最晚的 3 条**（跟
          相关度无关）；现在按「重叠数优先、同分取更近」取前 5 条
        · 整段加 1200 字符硬上限，防记忆段随轮次无限膨胀
        """
        parts = [self.build_context(persona, query=query)]
        parts = [p for p in parts if p]  # 过滤空字符串

        # 尝试从存储服务获取完整对话历史
        try:
            if storage is None:
                from ..services.storage_service import StorageService
                storage = StorageService()
            exchanges = storage.get_all_messages_for_learning(persona, limit=400)
            if exchanges and len(exchanges) > 5:
                snippets = []
                budget = 1200  # 记忆段字符硬上限：超了只裁不加

                def _push(ex: dict) -> None:
                    nonlocal budget
                    block = (f"  他: {ex.get('user', '')[:80]}\n"
                             f"  你: {ex.get('ai', '')[:80]}\n")
                    if len(block) > budget:
                        return
                    budget -= len(block)
                    snippets.append(block)

                # RAG: 如果有 query，只保留与当前话题相关的对话
                if query and len(query) > 2:
                    query_chars = set(c for c in query
                                      if c not in _QUERY_STOP and c.strip())
                    scored = []
                    for idx, ex in enumerate(exchanges):
                        user_text = ex.get("user", "")
                        overlap = sum(1 for c in query_chars if c in user_text)
                        if overlap >= 2 or len(query_chars) < 3:
                            scored.append((overlap, idx, ex))

                    if scored:
                        # 相关度优先；同分取更近的（idx 大）
                        scored.sort(key=lambda t: (-t[0], -t[1]))
                        picked = sorted(scored[:5], key=lambda t: t[1])
                        snippets.append("相关的记忆：")
                        for _ov, _idx, ex in picked:
                            _push(ex)
                else:
                    # 无 query 时保持原有逻辑：最早 3 条 + 最近 5 条
                    snippets.append("较早的对话片段：")
                    for ex in exchanges[:3]:
                        _push(ex)
                    snippets.append("最近的对话：")
                    for ex in exchanges[-5:]:
                        _push(ex)

                if len(snippets) > 1:
                    parts.append("## 你们的完整回忆\n" + "\n".join(snippets))

        except Exception:
            pass  # 存储服务不可用时不影响基本功能

        return "\n\n".join(parts)

    def get_memory(self, persona: str) -> dict:
        """公开方法：获取某个人设对用户的完整记忆（供UI展示）"""
        return self._load(persona)

    def _migrate(self, data: dict) -> dict:
        """向后兼容：升级旧格式"""
        # 迁移 facts: 旧格式 ["text", ...] → 新格式 [{"text": ..., "count": N, "first_seen": ...}, ...]
        if data.get("facts") and isinstance(data["facts"][0], str):
            data["facts"] = [
                {"text": f, "count": 1, "first_seen": datetime.now().isoformat()}
                for f in data["facts"]
            ]
        # 迁移 preferences: 旧格式 {} → 新格式 [{"key": ..., "value": ..., "count": N}, ...]
        if isinstance(data.get("preferences"), dict):
            old = data["preferences"]
            data["preferences"] = [
                {"key": k, "value": v, "count": 1}
                for k, v in old.items()
            ]
        return data

    # ---------------------------------------------------------------
    # 对话记录与学习
    # ---------------------------------------------------------------

    def record_exchange(self, persona: str, user_msg: str, ai_msg: str, emotion_state=None):
        """记录一轮对话——自动提取事实、情感、偏好、话题

        Args:
            emotion_state: 可选的 EmotionState 对象（来自 EmotionAnalyzer）
        """
        data = self._load(persona)
        data["total_exchanges"] += 1
        # 亲密度成长：基于对话长度和质量
        bond_gain = 0.5 + min(len(user_msg) / 500, 0.5)  # 长消息意味着更多分享
        data["bond"] = min(100, data["bond"] + bond_gain)

        # 情感检测（V3: 优先使用EmotionAnalyzer，回退到关键词匹配）
        if emotion_state:
            emotions = {emotion_state.discrete: 1}
            if emotion_state.secondary:
                emotions[emotion_state.secondary] = 0.5
        else:
            emotions = self._detect_emotion(user_msg)
        for e, v in emotions.items():
            data["emotions"][e] = data["emotions"].get(e, 0) + v

        # 事实提取（扩展关键词，含计数去重）
        self._extract_facts(user_msg, data)

        # 偏好学习
        self._extract_preferences(user_msg, data)

        # 话题提取
        for t in re.findall(r'[（(]([^）)]+)[）)]', user_msg):
            if t not in data["topics"] and len(t) > 1:
                data["topics"].append(t)
                if len(data["topics"]) > 20:
                    data["topics"] = data["topics"][-20:]

        # 追踪提到的人名/重要实体
        self._extract_mentions(user_msg, data)

        # 对话摘要（含情感标签）
        if emotion_state:
            top_emotion = emotion_state.discrete
        else:
            top_emotion = max(emotions, key=emotions.get) if emotions else "中性"
        data["history"].append({
            "time": datetime.now().isoformat(),
            "user": user_msg[:120],
            "ai": ai_msg[:120],
            "emotion": top_emotion,
        })
        if len(data["history"]) > 50:
            data["history"] = data["history"][-50:]

        self._save(persona, data)

    def _extract_mentions(self, text: str, data: dict):
        """提取提到的人名和实体"""
        if "mentions" not in data:
            data["mentions"] = {}
        mention_patterns = [
            r'我(?:的)?(?:朋友|同事|家人|男朋友|女朋友|老公|老婆|同学|老板|老师)[名叫是]*[：:]?\s*(\w{1,6})',
            r'(\w{1,4})(?:他|她|它)(?:是|很|就|说|来|去|在|不)',
        ]
        for pattern in mention_patterns:
            for match in re.finditer(pattern, text):
                name = match.group(1).strip()
                if len(name) >= 2:
                    data["mentions"][name] = data["mentions"].get(name, 0) + 1
        # 限制数量
        if len(data.get("mentions", {})) > 20:
            sorted_m = sorted(data["mentions"].items(), key=lambda x: -x[1])
            data["mentions"] = dict(sorted_m[:20])

    def _extract_facts(self, text: str, data: dict):
        """提取关于用户的事实，带计数去重

        2026-12-10：除态度类关键词外，也收具体陈述（见 _FACT_PATTERNS）。
        上限 40 → 120 —— 存多不要紧，取的时候由 _rank_facts 按本轮相关性排。
        """
        fact_keywords = [
            "我喜欢", "我讨厌", "我爱", "我恨",
            "我是", "我叫", "我的", "我住",
            "我觉得", "我认为", "我相信",
            "想要", "经常", "总是", "从不",
            "在玩", "在学", "在做",
            "我习惯", "我梦想", "我害怕", "我擅长",
            "我想", "我计划", "我决定",
            "我不喜欢", "我不太", "我不会",
            # 具体事件词（2026-12-10）：真实台词经常省略主语，靠事件词兜底 ——
            # 「早上出门太急，早饭就啃了半个面包」「楼下便利店的关东煮涨价了」
            "涨价", "降价", "忘带", "丢了", "煮", "吃了", "喝了",
            "睡了", "醒了", "加班", "迟到", "磨了个",
            "早饭", "午饭", "晚饭", "早餐", "午餐", "晚餐", "宵夜", "啃",
        ]
        # 分句
        sentences = re.split(r'[。！？\n;；]', text)
        for sent in sentences:
            sent = sent.strip()
            if len(sent) <= 3 or len(sent) > 60:
                continue
            if _is_meta_question(sent):
                # 见 _META_QUESTION 的注释：问"我说过什么"不是事实。
                continue
            hit = any(kw in sent for kw in fact_keywords) or any(
                re.search(pat, sent) for pat in _FACT_PATTERNS)
            if not hit:
                continue
            # 去重计数
            existing = next((f for f in data["facts"] if f["text"] == sent), None)
            if existing:
                existing["count"] += 1
            else:
                data["facts"].append({
                    "text": sent,
                    "count": 1,
                    "first_seen": datetime.now().isoformat(),
                })
                if len(data["facts"]) > 120:
                    data["facts"] = sorted(
                        data["facts"], key=lambda x: -x["count"])[:120]

    def _extract_preferences(self, text: str, data: dict):
        """提取用户偏好"""
        like_patterns = [
            (r'我喜欢([^。！？\n,，;；]+)', "喜欢"),
            (r'我爱([^。！？\n,，;；]+)', "喜欢"),
            (r'我讨厌([^。！？\n,，;；]+)', "讨厌"),
            (r'我恨([^。！？\n,，;；]+)', "讨厌"),
            (r'我不喜欢([^。！？\n,，;；]+)', "不喜欢"),
            (r'我擅长([^。！？\n,，;；]+)', "擅长"),
            (r'我习惯([^。！？\n,，;；]+)', "习惯"),
            (r'我想([^。！？\n,，;；]+)', "想做"),
        ]
        for pattern, label in like_patterns:
            for match in re.finditer(pattern, text):
                value = match.group(1).strip()[:30]
                if len(value) < 2:
                    continue
                existing = next(
                    (p for p in data["preferences"]
                     if p["key"] == label and p["value"] == value),
                    None
                )
                if existing:
                    existing["count"] += 1
                else:
                    data["preferences"].append({
                        "key": label,
                        "value": value,
                        "count": 1,
                    })
                    if len(data["preferences"]) > 30:
                        data["preferences"] = sorted(
                            data["preferences"], key=lambda x: -x["count"]
                        )[:30]

    # ---------------------------------------------------------------
    # 上下文构建
    # ---------------------------------------------------------------

    @staticmethod
    def _rank_facts(facts, query: str = None, limit: int = 10):
        """按「本轮相关度, 出现次数」排序取前 limit 条。

        改造前只按 count 排：count 全是 1 时 stable sort 保留**最早插入的
        8 条**，140 轮之后新增的 100 多条永远进不了 prompt —— 这就是
        "问她早饭吃了什么答不上来"的直接原因。
        """
        # 提问不该被当成「你知道的关于他的事」念出来（2026-12-10 实测：
        # 压测那 4 条 facts 全是问句，直接注进了 prompt 的「你知道的事」段）。
        # 这里再过滤一次 —— 写入侧已经拦了，历史脏数据由这里兜底。
        clean = [f for f in facts
                 if not _is_meta_question(
                     f.get("text", "") if isinstance(f, dict) else str(f))]
        qchars = {c for c in (query or "") if c not in _QUERY_STOP}

        def key(f):
            if isinstance(f, dict):
                text, cnt = f.get("text", ""), f.get("count", 1)
            else:
                text, cnt = str(f), 1
            hit = sum(1 for c in qchars if c in text) if qchars else 0
            return (hit, cnt)

        return sorted(clean, key=key, reverse=True)[:limit]

    def build_context(self, persona: str, query: str = None) -> str:
        """构建自然化的记忆上下文——这是角色对用户的了解，不是数据报告

        Args:
            query: 本轮用户消息。给了就按相关性挑 facts，不给按出现次数。
        """
        data = self._load(persona)
        if data["total_exchanges"] == 0:
            return ""

        parts = []

        # 关系亲密度 — 用口语化的描述
        bond = data["bond"]
        exchanges = data["total_exchanges"]
        if bond >= 80:
            rel = f"你和这个人已经无话不谈了。{exchanges}轮对话，你了解他的喜怒哀乐，他也习惯了你的存在。你们之间有了一种不需要解释的默契。"
        elif bond >= 60:
            rel = f"你们已经是很好的朋友了。聊了{exchanges}轮，你对他的性格、喜好都有了相当深的了解。你们聊天很自在。"
        elif bond >= 30:
            rel = f"你们已经是熟悉的朋友了。{exchanges}轮对话下来，你对他有了比较清晰的印象。他也会信任地向你倾诉。"
        elif bond >= 10:
            rel = f"你们正在慢慢熟悉起来。已经聊了{exchanges}轮，你开始了解他的一些习惯和喜好，虽然还不深，但方向是好的。"
        else:
            rel = f"你们还在初识阶段，才聊了{exchanges}轮。你对他还不太熟悉，但每一轮对话都在慢慢建立起连接。"
        parts.append(rel)

        # 关于用户的已知信息 — 用"知道"的句式，而不是标签
        if data["facts"]:
            top_facts = self._rank_facts(data["facts"], query)
            fact_strs = [(f["text"] if isinstance(f, dict) else str(f))
                         for f in top_facts]
            fact_strs = [f for f in fact_strs if f]
            if fact_strs:
                parts.append("你知道的关于他的事：\n" + "\n".join(f"· {f}" for f in fact_strs))

        # 用户偏好 — 自然描述
        if data["preferences"]:
            prefs_by_key = {}
            for p in data["preferences"]:
                if isinstance(p, dict):
                    k = p.get("key", "其他")
                    v = p.get("value", "")
                    if k not in prefs_by_key:
                        prefs_by_key[k] = []
                    prefs_by_key[k].append(v)
            if prefs_by_key:
                lines = []
                for k, vals in list(prefs_by_key.items())[:5]:
                    val_str = "、".join(vals[:3])
                    if k == "喜欢":
                        lines.append(f"他喜欢：{val_str}")
                    elif k == "讨厌":
                        lines.append(f"他讨厌：{val_str}")
                    elif k == "不喜欢":
                        lines.append(f"他不喜欢：{val_str}")
                    elif k == "擅长":
                        lines.append(f"他擅长：{val_str}")
                    elif k == "习惯":
                        lines.append(f"他习惯：{val_str}")
                    elif k == "想做":
                        lines.append(f"他想做：{val_str}")
                    else:
                        lines.append(f"他{k}：{val_str}")
                if lines:
                    parts.append("你记得的他的喜好：\n" + "\n".join(f"· {l}" for l in lines))

        # 最近交流 — 让角色有"记忆"
        if data["history"]:
            recent = data["history"][-3:]
            memories = []
            for h in recent:
                u = h['user'][:80] if isinstance(h, dict) else h[2][:80]
                a = h['ai'][:80] if isinstance(h, dict) else h[3][:80]
                emotion = h.get("emotion", "") if isinstance(h, dict) else ""
                emo_note = f"（他当时{emotion}）" if emotion and emotion != "中性" else ""
                line = f"前几天他说：\"{u}\"{emo_note}"
                # 旧版会把静默写入记忆，保留用户原话即可。
                if a and a not in ("[沉默]", "[已读不回]"):
                    line += f"，你回答：\"{a}\""
                memories.append(line)
            if memories:
                parts.append("你们最近的聊天：\n" + "\n".join(f"· {m}" for m in memories))

        # 常聊话题
        if data["topics"]:
            parts.append(f"你们常聊的话题：{'、'.join(data['topics'][-8:])}")

        # AI深度洞察（最重要的记忆）
        insights = data.get("ai_insights", [])
        if insights:
            # 分离自省和普通洞察
            reflections = [i for i in insights if '[自省]' in i.get('text', '')]
            normal = [i for i in insights if '[自省]' not in i.get('text', '')]

            if normal:
                recent = normal[-5:]
                parts.append("你通过聊天对他形成的深入了解：\n" + "\n".join(f"· {i['text']}" for i in recent))

            if reflections:
                # 只取最近一条自省，避免提示过长
                latest = reflections[-1]
                parts.append("你最近对自己的反思（注意改进）：\n" + latest['text'].replace('[自省]', ''))

        return "\n\n".join(parts)

    # ---------------------------------------------------------------
    # 情感检测（扩展）
    # ---------------------------------------------------------------

    def _detect_emotion(self, text: str) -> dict:
        result = {}
        for emotion, keywords in [
            ("开心", ["哈哈", "开心", "好耶", "太棒", "喜欢", "高兴", "笑", "嘿嘿", "嘻嘻",
                      "真好", "太好了", "棒", "nice", "cool", "爽", "快乐", "幸福", "满足"]),
            ("难过", ["难过", "伤心", "哭", "难受", "痛苦", "唉", "郁闷", "悲伤", "失落",
                      "遗憾", "可惜", "不开心", "不舒服"]),
            ("生气", ["生气", "愤怒", "烦", "讨厌", "滚", "恶心", "差劲", "气死", "恼火",
                      "烦躁", "受不了", "无语"]),
            ("惊讶", ["哇", "天哪", "居然", "没想到", "震惊", "惊呆了", "不敢相信", "什么",
                      "真的假的", "omg", "不是吧"]),
            ("期待", ["想要", "期待", "希望", "等不及", "盼望", "憧憬", "渴望", "好想"]),
            ("疲惫", ["累", "困", "睡", "休息", "无聊", "没劲", "懒得", "不想动", "乏了", "麻木"]),
            ("感激", ["谢谢", "感谢", "感恩", "多亏", "幸亏", "感激", "多谢", "谢了", "幸好"]),
            ("好奇", ["好奇", "为什么", "怎么", "想知道", "了解", "认识", "探索", "试试"]),
            ("决心", ["一定", "必须", "决心", "坚持", "努力", "加油", "奋斗", "拼了", "决定"]),
        ]:
            count = sum(1 for kw in keywords if kw in text)
            if count > 0:
                result[emotion] = count
        return result
