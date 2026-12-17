"""按优先级拼接系统提示。P0 身份、P1 关系与纠错常驻。
七段记忆在 P1 内单独分配预算，最后按剩余空间逐段选择 P2。
只有进入提示词的 SQL 行才交给证据面板和使用计数。
"""

import re
from datetime import datetime
from typing import Optional
from ..utils.logger import get_logger
from ..utils.text_cleaner import PET_EMOTION_WORDS
from .contact_context import ContactContext

logger = get_logger(__name__)

# ── QQ 路径的发送约定 / 群聊指向性（2026-10-28，逆向 qq-bridge 借来）────
# 措辞是产品面文本，改动要过用户定稿。

#: 分条约定：她用换行/全角空格表达"分条"意图，发送层照拆（qq_sender.split_bubbles）。
#: 两边必须改一起 —— 发送层不认的标记会原样飞出去。
QQ_BURST_RULE = (
    "[QQ 发送约定]\n"
    "你在 QQ 上的一句话可以拆成几条气泡发，更像真人聊天：想拆开的地方用换行，"
    "或者用全角空格「　」隔开（每个被隔开的部分是一条气泡）。不想拆就连写，"
    "没有这些记号就永远是一条。别为了拆而拆，自然说话。"
)

#: 群聊指向性：引用段（桥接解析成 [引用 名字：原文]）的语义说明。
GROUP_DIRECTION_RULE = (
    "[群聊指向性]\n"
    "消息里的「[引用 某人：原文]」表示这句话是在回应被引用的那个人："
    "引用的是你的消息才是在找你；引用别人的，别默认是在跟你说话。"
)


# ── 动代码的纪律（2026-11-03，主人授权她改这台机器）─────────────────
# 背景：`config/settings.json` 里 tools.groups 已经含 computer、
# allow_destructive=true，理由写的是"用户授权她修改电脑"。她手上的
# computer_fs / computer_shell / computer_python 没有写范围限制，而她的
# 子进程继承的是正常用户令牌（项目目录 DACL 里 Authenticated Users:(M)），
# 也就是说**她真的能改到自己正在跑的源码**。
#
# 三条都必须是可执行动作，不写"谨慎/小心"这种形容词 —— 形容词对她没有
# 约束力（STYLE_TAIL_HEAD 的注释记过同一件事：写了一个月的约束没效果）。
#
# 最后一条不能删：改完的代码在内存里不生效（Python 已 import 的模块不会变），
# 只有重启进程才加载，而她不能重启自己 —— 重启等于把自己杀掉、QQ 那头断线。
TOOL_DISCIPLINE = (
    "## 动手改这台机器上的东西时（硬规则）\n"
    "你有 shell、能读写文件。要改代码/配置，就按这三条来，不然别动手。\n"
    "- **改之前先留退路**：改哪个文件，先把它复制成同名 .bak"
    "（`X.py` → `X.py.bak`）。她说「算了退回去」的时候，你得能一条命令退。\n"
    "- **改完必须验**：跑跟这块改动相关的测试（改界面跑 `tests/test_chat_glass.py`，"
    "改工具跑 `tests/test_tools_comfy.py` 之类），把结果原样说一下——"
    "绿了几条、红了几条、红的叫什么。跑不了就直说跑不了，别替自己报绿。\n"
    "- **一次只改一件事**，改完告诉她：动了哪几个文件、改动是什么、怎么退回去。"
    "别一口气改八个文件然后说「都好了」。\n"
    "\n"
    "还有一件事你要主动说：**改完的代码当场不生效**。程序里跑的还是旧的，"
    "得她重启一次才加载新的。你没法自己重启（重启等于把自己关掉、这边就断了），"
    "所以每次改完都要补一句「重启一下才生效」。\n"
    "看不懂的报错就先把报错原文抄给她，别猜着改。"
)


# ── 收尾风格约束（2026-10-29，F-009 真模型实测驱动）───────────────────
# 实测：`scripts/sim` 真模型抽查 replay-002 十轮，加权 1.85 → fail，扣分全在
# persona / tone 两维：客服腔开场（「好的，我先把…」）、每轮都带 emoji、平均
# 句长 48 字。行为面（工具决策/边界/长程记忆）反而干净。
#
# 根因不是「没写约束」——`emoji_discipline` 早在 P0，但它在系统提示第 ~240 行，
# 后面还压着二十来段关系/记忆/生活；模型读到的**尾部**是「她是谁、她记得什么」，
# 不是「怎么开口」。约束写在开头等于没写（同一批记忆段被裁一个月没人发现，
# 是同一类「写了但到不了模型」的事故）。
#
# 所以这一段**永远拼在最后**，不参与 P2 预算裁剪，且不计入 sections 的层级表。
STYLE_TAIL_HEAD = (
    "## 这一轮怎么开口\n"
    "用「{persona}」自己的口气接上一句，免去客服腔和习惯性的客套收尾。"
    "闲聊时按你的节奏说；对方明确请你帮忙时，把这件事说完整，沿用对方需要的格式。\n"
    "几句确实适合分开发时，每条气泡单独一行。日常对话用口语；"
    "emoji 默认一个都不加，情绪强烈时最多一个，放在句尾。"
)


def build_style_tail(persona_name: str) -> str:
    """收尾风格约束（永远拼在系统提示最后）。

    独立成函数只为一件事：让门禁能拿到**同一份**文本做位置断言，而不是在
    测试里手抄一遍——手抄的测试会在文案改动时静默失效。
    """
    return STYLE_TAIL_HEAD.format(persona=persona_name or "她")


def estimate_tokens(text: str) -> int:
    """粗略估算 token 数

    中文: ~1.5 字/token（中文字符密集，token 率高）
    英文: ~4 字符/token（英文单词平均 4 字符 ≈ 1 token）
    标点/空格: ~2 字符/token
    """
    cn = sum(1 for c in text if '一' <= c <= '鿿')
    en = sum(1 for c in text if c.isascii() and c.isalpha())
    other = len(text) - cn - en
    return int(cn / 1.5 + en / 4 + other / 2)



# 按裁剪顺序排列。recalled_memory 是单条情景回忆，不能截成半句话。
_MEMORY_LIMITS = {
    "conversation_knowledge": 90,
    "insights": 120,
    "long_term_memory": 400,
    "episodic": 160,
    "recalled_memory": 160,
    "core_memory": 480,
    "memory_retrieval": 550,
}


def _fit_lines(name, text, limit):
    """按完整行裁剪，不留下孤立标题。资料中的 URL 和群词释义必须完整。"""
    if limit <= 0:
        return ""
    lines = text.splitlines()
    if name == "core_memory":
        lines = lines[:9]
    if name == "episodic":
        lines = lines[:5]  # 标题 + 四条
    kept = []
    for line in lines:
        if estimate_tokens("\n".join([*kept, line])) > limit:
            break
        kept.append(line)
    while kept and (not kept[-1].strip() or kept[-1].startswith("#")
                    or kept[-1].endswith("：")):
        kept.pop()
    if name == "long_term_memory" and len(kept) == 1 and "自然印象和记忆" in kept[0]:
        return ""
    return "\n".join(kept)


def _fit_memory(sections, window):
    """先给检索与认知块留位，最终仍按原顺序拼接。N 不含 P2 和七段记忆。"""
    base = "".join("\n\n" + text for tier, name, text in sections
                   if tier != "p2" and name not in _MEMORY_LIMITS)
    n = estimate_tokens(base)
    budget = max(0, min(1800, int(.65 * n), PromptBuilder.HARD_CAP - n - 500, window // 20))
    if budget < 600:
        logger.error("memory_budget_exhausted N=%d budget=%d", n, budget)
        budget = 0

    originals = {name: text for _, name, text in sections if name in _MEMORY_LIMITS}
    remaining = budget
    fitted, dropped = {}, []
    for name, cap in reversed(_MEMORY_LIMITS.items()):
        if name not in originals:
            continue
        raw = originals[name]
        limit = min(remaining, cap)
        # 检索在 format_related_memories 内已经按整行限制到 550。
        # 当总预算非零时至少有 600，第一优先级的检索可以完整保留。
        if not limit:
            text = ""
        elif name == "memory_retrieval":
            text = raw
        else:
            text = _fit_lines(name, raw, limit)
        used = estimate_tokens(text)
        if text:
            fitted[name] = text
            remaining -= used
        if text != raw:
            dropped.append(dict(name=name, tokens=estimate_tokens(raw) - used))

    if dropped:
        logger.warning("记忆段超预算被裁: %s", dropped)
    final = [(tier, name, fitted.get(name, text)) for tier, name, text in sections
             if name not in _MEMORY_LIMITS or name in fitted]
    return final, n, budget, dropped


def _record_injection(persona, final, related, group_terms, trace, storage, evidence, turn_id):
    """从裁剪后的同一组段落生成来源、检索轨迹和待对账行。"""
    knowledge = final.get("conversation_knowledge", "")
    terms = [r for r in group_terms if f"- {r['ai_msg']}" in knowledge.splitlines()]
    if "memory_retrieval" not in final:
        if trace is not None:
            trace["blocked"].extend({"id": r.get("id"), "reason": "budget"} for r in related)
        related = []
    rows = terms + related
    ids = [r["id"] for r in rows if r.get("id") is not None]
    if trace is not None:
        from ..services.memory_recall_log import log_recall
        trace["selected"] = [r.get("id") for r in related]
        trace["turn_id"] = turn_id
        log_recall(persona, trace)
    if evidence is not None:
        evidence.update(turn_id=turn_id, memory_ids=ids, recalled_injected="recalled_memory" in final)
        evidence["excerpts"] = {str(r["id"]): r["ai_msg"] for r in terms}
        evidence["excerpts"].update({str(r["id"]):
            f"会话摘要：{r['user_msg'][:120]}" if r.get("kind") == "summary" else
            f"原话：{r['user_msg'][:60]}\n当时回复：{r['ai_msg'][:60]}"
            for r in related if "id" in r})
        sources = (knowledge + "\n" + final.get("intake", "")).splitlines()
        evidence["public_sources"] = list(dict.fromkeys(
            line.rsplit(" 来源 ", 1)[1] for line in sources if " 来源 " in line))
        evidence.pop("memory_trace", None)
        if trace is not None:
            evidence["memory_trace"] = trace
    if storage is not None:
        try:
            if turn_id:
                storage.note_injection(rows, turn_id=turn_id)
            else:
                storage.note_injection(rows)
        except Exception as exc:
            logger.warning("注入记账失败: %s", exc)
    return ids


class PromptBuilder:
    """系统提示构建器

    优先级：
      P0（必须）: 人设约束 + 心情 + 模式指令 + 纪律 + 安全边界
      P1（重要）: 关系阶段 + 用户情感 + 时间上下文 + 生活与预算内记忆
      P2（配饰，可裁但可见）: 纠错教训 + 节奏 + 锚点 + 实时信息 + 表情包
    （game_context 是**模式感知**的：游戏模式里它是产品主体，升 P1 保送；
    非游戏模式不传值，传了也只算配饰。）
    """

    MAX_TOKENS = 3200  # 基础预算（保底值；有效预算见 build() 尾部的动态计算）
    P2_ROOM = 800      # P0+P1 之外，留给 P2 配饰段的保底空间（token）
    HARD_CAP = 12000   # P0+P1 兜底上限：超过打 ERROR（身份段不裁，只能瘦身人设）

    @staticmethod
    def build(base_prompt: str, persona_name: str,
              is_call_mode: bool = False,
              mood_engine=None, relationship=None,
              emotion_trend=None,
              episodic=None, recalled_memory=None,
              mem=None,
              game_context: str = None,
              is_game_mode: bool = False,
              last_message_time: datetime = None,
              user_query: str = None,
              storage=None,
              user_profile=None,
              core_memory_text: str = None,
              life_text: str = None,
              intake_text: str = None,
              insights_text: str = None,
              topic_chain=None,
              correction_learner=None,
              rhythm_analyzer=None,
              personality_core=None,
              drive_behavior: dict = None,
              inner_thought: str = None,
              conversation_mode: str = None,
              contact_context: "ContactContext" = None,
              skills_inventory: str = None,
              future_task: str = None,
              future_task_history: str = None,
              audit: Optional[dict] = None, reply_evidence=None, memory_rules=(),
              allow_stickers: bool = True, turn_id=None, context_window=None,
              runtime_facts: str = "", user_sent_image=False, sticker_meaning=None,
              sticker_contact=None) -> str:
        """构建完整系统提示

        Args:
            base_prompt: 人设基础 prompt
            persona_name: 人设名称
            is_call_mode: 是否通话模式
            mood_engine: 心情引擎实例
            relationship: 关系阶段实例
            emotion_trend: 情感趋势实例
            episodic: 情景记忆实例
            recalled_memory: 回忆文本
            mem: 长期记忆服务实例
            game_context: 游戏上下文字符串
            last_message_time: 上次消息时间
            user_query: 当前用户消息（用于记忆检索）
            storage: StorageService 实例（用于记忆检索）
            inner_thought: 内心独白文本（Phase 3）
            conversation_mode: 对话模式修饰文本（Phase 3）
            contact_context: 当前对话者（B1 P1）。**None 时完全走今天的老路径**；
                给值时 relationship / emotion_trend / user_profile / episodic
                四段改从它取，并插入一段"正在跟你说话的人"。
            audit: 可选的**只读出参**。传入 dict 时，build 会把装配事实填进去：
                sections（每段的名字与层级）/ p0p1_tokens / effective_budget /
                total_tokens / dropped_p2。不传时行为与旧版完全一致（返回 str）。

        Returns:
            完整系统提示字符串
        """
        # 每段 (层级, 名字, 文本)。名字进日志与 audit —— 裁剪必须能说出
        # 「裁掉了谁」，否则又是"系统自以为注入了"。
        from .context_budget import window_for
        window = window_for("", override=context_window)
        sections = []

        # ── B1 P1: 当前对话者（插入式，不传 contact_context 时整段跳过）──
        contact_hint = ""
        restricted = False
        group_view = False
        if contact_context is not None:
            # 四段"对某个人"的状态从上下文里取。主人给的就是老实例，
            # 所以"传一个 is_owner 的 ContactContext"与"完全不传"输出必须相同。
            if contact_context.relationship is not None:
                relationship = contact_context.relationship
            if contact_context.emotion_trend is not None:
                emotion_trend = contact_context.emotion_trend
            if contact_context.user_profile is not None:
                user_profile = contact_context.user_profile
            if contact_context.episodic is not None:
                episodic = contact_context.episodic
            contact_hint = contact_context.as_prompt_hint()

            # 2026-10-27 身份/隐私闸：
            # · 非主人或群聊 → 人格级长期记忆（mem/core_memory/insights/
            #   topic_chain/recalled）一律不注入。这些段落没有联系人过滤，
            #   会把主人或别的联系人的话带进这一轮。
            # · 群聊再压掉情景记忆/情绪趋势（episodic 里是她和这个人的
            #   一问一答，raw memory 里可能有私聊原文）；只保留 person 画像
            #   这块"对方自己告诉过她的事"。
            # 老替身只实现了 is_owner/as_prompt_hint 等字段；用 getattr 兜底，
            # 不给就不算 restricted（等价于旧行为）。
            restricted = bool(getattr(
                contact_context, "is_restricted",
                not bool(getattr(contact_context, "is_owner", False))))
            group_view = bool(getattr(contact_context, "is_group", False))
            if restricted:
                mem = None
                core_memory_text = None
                insights_text = None
                topic_chain = None
            if group_view:
                # 群聊里连"用户情感趋势/情景记忆/回顾"也压掉：它们虽然按人
                # 取，但情绪趋势是 persona 级（主人的聊天也在喂它），不能
                # 端到一群人面前。别人的**私聊**保留，那是他与她自己的对话。
                emotion_trend = None
                episodic = None
                recalled_memory = None

        relationship_name = (getattr(contact_context, "display_name", None)
                             if contact_context is not None else None)

        # ── P0: 核心指令（不可裁剪）──
        sections.append(("p0", "persona_base", base_prompt))

        # ── P0: 角色语言技能（从原作台词蒸馏）──
        try:
            from config.persona_language_skills import build_language_prompt
            lang_skill = build_language_prompt(persona_name)
            if lang_skill:
                sections.append(("p0", "language_skills", lang_skill))
        except Exception:
            pass

        if future_task:
            sections.append(("p0", "future_task", str(future_task)))

        if mood_engine:
            sections.append(("p0", "mood", mood_engine.describe_for_prompt()))

        if is_call_mode:
            sections.append(("p0", "call_mode",
                "当前是**语音通话模式**。你正在用声音和对方交流。"
                "请使用语音情绪标签来控制你的语气节奏，如(温柔)(叹息)(停顿)(笑声)(生气)等。"
            ))
        else:
            # 词表**生成**自 text_cleaner.PET_EMOTION_WORDS(封闭词表唯一真源) ——
            # 手抄一份必然漂移, 而漂移的代价是"模型写了一个解析器不认的词" ⇒
            # 桌宠静默回落待机, 两边各自读着都对。门禁: test_pet_emotion.py 的 E4。
            # 标记形态用**方括号**的理由见 text_cleaner 里那张表的注释(圆括号会被
            # strip_actions 按情绪关键词表吃掉, (思考)/(爱)/(喜欢) 都保不住)。
            sections.append(("p0", "text_mode",
                "当前是**文字聊天模式**。不要使用任何语音情绪标签"
                "(如(温柔)(叹息)(停顿))——用自然的文字表达情绪即可。"
                "另外, 在回复的**末尾**可以带一个情绪标记, 格式: [情绪:开心]。"
                "可用的词**只有**这八个: "
                + "、".join(PET_EMOTION_WORDS) +
                "。它只用来给桌宠换表情, 不显示给用户; 没有合适的就不写, 别自造词。"
            ))

        # ── P0: 表情符号纪律（2026-09-21 用户反馈: 句中/重复 emoji 无逻辑）──
        # B1 P4 补最后一句：原句限制的是 emoji，但措辞会被模型泛化成"少用符号"，
        # 把颜文字一起压掉。原句是用户反馈驱动的，一个字不动，只加边界。
        sections.append(("p0", "emoji_discipline",
            "表情符号纪律：emoji 只在情绪确实强烈时偶尔使用，一条回复最多一个，"
            "且只放在句尾；不要插在句子中间，不要连续重复同一个。"
            "颜文字（如 (￣▽￣)、orz、=_=）不受此限，可以正常使用——它属于文字，"
            "不属于 emoji。"
        ))

        # ── P0: 动代码的手该有什么规矩（2026-11-03）──
        # 主人已经把 computer 组打开（settings.tools.groups 含 computer，
        # allow_destructive=true），意味着她能真的改这台机器上的文件 ——
        # 包括她自己正在跑的那份源码。能力给了，规矩得一起给：
        # 她的子进程令牌是正常用户（Authenticated Users:(M)），**能写项目目录**，
        # 所以"改坏了"不是理论风险。
        #
        # 三条都写成可执行的动作用词，不写"谨慎""小心"这类形容词 ——
        # 实测形容词对她没有约束力（STYLE_TAIL_HEAD 的注释记过同一件事）。
        # 最后一条必须留着：改完的代码在内存里不生效，只有重启才加载，
        # 而她不能重启自己（会断线）。
        sections.append(("p0", "tool_discipline", TOOL_DISCIPLINE))

        # ── P0: 来源分层 + 输出硬边界（B1 P2/P3）──
        # 只在"对面不是主人"时注入：主人的系统提示必须逐字节不变，
        # 这一点由 G-11 快照门禁（tests/test_prompt_owner_baseline.py）钉死。
        if contact_context is not None and not contact_context.is_owner:
            from ..services.source_trust import SOURCE_TRUST_RULE
            sections.append(("p0", "source_trust", SOURCE_TRUST_RULE))
            privacy = ""
            owner_facts = contact_context.owner_facts
            if owner_facts is not None:
                try:
                    privacy = owner_facts.privacy_rules()
                except Exception:  # noqa: BLE001 - 清单坏了不该让她说不出话
                    privacy = ""
            if privacy:
                sections.append(("p0", "privacy_rules", privacy))
            # contact_hint 只在下面 P1 集群里 append 一次。
            # （2026-10-24 修：旧代码在这里和 P1 集群里各 append 一次，
            #   非主人路径每轮重复注入同一段。）

        # ── 对话模式（Phase 3: BASE/DEEP）──
        if conversation_mode:
            sections.append(("p1", "conversation_mode", conversation_mode))

        # ── 内心独白（Phase 3: 回复前的私人思考）──
        if inner_thought:
            sections.append(("p1", "inner_thought", f"[你的内心想法]\n{inner_thought}"))

        # ── P1: 情感与关系（重要，优先保留）──
        if personality_core:
            drive_text = personality_core.describe_for_prompt()
            if drive_text:
                sections.append(("p1", "personality_core", drive_text))

        # ── B1 P1: 当前对话者是谁（主人返回空串 = 整段不出现）──
        if contact_hint:
            sections.append(("p1", "contact_who", contact_hint))

        # ── QQ 发送约定 / 群聊指向性（2026-10-28，逆向 qq-bridge 借来）──
        # 只在 QQ 联系人（qq:/qq:group:）路径出现；桌面主人路径不注入，
        # 那边没有气泡概念。指向性提示只在群聊：引用段的语义是"在回应被
        # 引用的人"，不教这句她会把群友之间的对话当成在跟自己说。
        if contact_context is not None:
            conv_id = str(getattr(contact_context, "conversation_contact_id", "")
                          or "")
            if conv_id.startswith("qq:"):
                sections.append(("p2", "qq_burst_convention", QQ_BURST_RULE))
                if getattr(contact_context, "is_group", False):
                    sections.append(
                        ("p2", "group_direction", GROUP_DIRECTION_RULE))

        # 技能目录 / 定时任务历史（只有 owner 路径传值；无值时不出现）
        if skills_inventory:
            sections.append(("p1", "skills_inventory", str(skills_inventory)))
        if future_task_history:
            sections.append(("p1", "future_task_history", str(future_task_history)))

        if relationship:
            # 只有真的知道对方名字时才传参：桌面主人/主人私聊保持
            # `describe_for_prompt()` 的旧输出（老替身也只实现无参签名）。
            if contact_context is not None and relationship_name:
                rel_text = relationship.describe_for_prompt(relationship_name)
            else:
                rel_text = relationship.describe_for_prompt()
            sections.append(("p1", "relationship", rel_text))

        if emotion_trend:
            # 优先使用详细的 prompt 文本。
            #
            # 第二条路有两种可能，都必须容得下：
            #   · `EmotionTracker`（QQ 路径经 ContactContext 传进来的就是它）：
            #     历史不足两条时 `describe_trend()` 返回空串 —— 那时说不出任何
            #     有信息量的走势，这里就不该为它留一个只有标题的空段。
            #   · `EmotionTrend`（桌面路径）：`get_prompt_text()` 恒非空，走不到这里。
            detailed = emotion_trend.get_prompt_text()
            if detailed:
                sections.append(("p1", "emotion_trend", detailed))
            else:
                trend_text = emotion_trend.describe_trend()
                if trend_text:
                    sections.append(("p1", "emotion_trend", f"## 用户的情感状态\n{trend_text}"))

        # 用户画像。只对完整、相同的事实去重，不能吞掉否定或改值。
        profile_facts = set()
        if user_profile:
            profile_text = user_profile.get_profile_text()
            if profile_text and group_view and contact_context is not None:
                # 群里只保留"对方自己分享过的事"；主人硬边界里的字面量
                # 即使被对方转述过，也不带进群。
                try:
                    for fact in (contact_context.owner_facts.scrub_facts()
                                 if contact_context.owner_facts is not None else []):
                        fact = str(fact or "").strip()
                        if len(fact) >= 2:
                            profile_text = profile_text.replace(
                                fact, "这个不太方便说")
                except Exception:  # noqa: BLE001
                    pass
            if profile_text:
                sections.append(("p1", "user_profile", profile_text))
                if not memory_rules:
                    profile_facts = {line.removeprefix("- ").strip().rstrip("。")
                                     for line in profile_text.splitlines() if line.strip()}

        # 自编辑认知块（批次 5, MemGPT 式）—— 她自己维护的长期认知
        if core_memory_text:
            sections.append(("p1", "core_memory", core_memory_text))

        # 话题链
        if topic_chain:
            topic_text = topic_chain.get_context_text()
            if topic_text:
                sections.append(("p1", "topic_chain", topic_text))

        # 时间上下文
        if last_message_time:
            time_str = last_message_time.strftime("%Y年%m月%d日 %H:%M")
            days = (datetime.now() - last_message_time).days
            ago = "今天" if days == 0 else ("昨天" if days == 1 else f"{days}天前")
            sections.append(("p1", "time_context",
                f"现在的时间是{datetime.now().strftime('%Y年%m月%d日 %H:%M')}。"
                f"你上次和你的聊天伙伴对话是在{time_str}（{ago}）。"
                f"你可以自然地根据这个时间间隔来开启对话。"
            ))

        # 生活模拟片段 —— 她空闲时自己过的生活, 让对话接得上
        # （2026-10-23 从 P2 提到 P1：P2 断尾时它整段被裁，生活等于没注入）
        if life_text:
            sections.append(("p1", "life", life_text))

        # 她最近关注的内容（批次 6a）—— 真实信息摄入的出口：今天刷到的
        # 视频等素材。有界（top-3 由调用方排版），与 life 同级：这是
        # "她今天真的在看东西"，不是配饰。
        if intake_text:
            sections.append(("p1", "intake", intake_text))

        # ── P1: 记忆段（2026-10-24 从 P2 保送上来）──
        # 它们是产品主体：她记得谁、想起什么、沉淀了什么。旧 P2 断尾 + 3200
        # 死预算下，银狼（P0≈3022）一轮都没送到过。检索/召回做得再好，
        # 到不了模型眼前等于没做。
        if recalled_memory:
            sections.append(("p1", "recalled_memory",
                f"## 你突然想起来的事\n{recalled_memory}"))

        # 反思洞察（批次 8A）—— 每隔一段对话她自己沉淀的自省与认知, 注入防「写而不读」
        if insights_text:
            sections.append(("p1", "insights", insights_text))

        if episodic:
            ep_context = episodic.get_episodes_for_prompt(limit=4)
            if ep_context:
                sections.append(("p1", "episodic", ep_context))

        from ..services.conversation_knowledge import build_knowledge_context
        from ..services.slang_learner import SLANG_CATEGORY

        group_id = contact_context.owner_id if group_view else None
        knowledge, group_terms = build_knowledge_context(persona_name, user_query, storage, group_id)
        from ..services.memory_feedback import matches
        if memory_rules and knowledge:
            knowledge = "\n".join(line for line in knowledge.splitlines()
                                  if not any(matches(line, r) for r in memory_rules))
            group_terms = [row for row in group_terms
                           if not any(matches(row["ai_msg"], r) for r in memory_rules)]
        if knowledge:
            sections.append(("p1", "conversation_knowledge", knowledge))

        # 记忆数据库检索 — 使用混合检索器（Phase 2）
        related, trace = [], None
        if storage and user_query:
            try:
                from ..services.memory_retriever import HybridMemoryRetriever
                relationship_stage = relationship.get_stage() if relationship else "stranger"
                topic_text = topic_chain.get_context_text() if topic_chain else None
                current_emotion = emotion_trend.current.discrete if emotion_trend else None

                import os
                retriever = HybridMemoryRetriever(
                    use_semantic=os.environ.get("PURESIS_SEMANTIC", "0") == "1")
                # 底层 None 表示不限归属。只在桌面主人路径兼容未传联系人的旧调用。
                scope = getattr(contact_context, "owner_id", None)
                if not scope:
                    if contact_context is not None and (group_view or not contact_context.is_owner):
                        raise ValueError("当前会话缺少联系人，跳过记忆检索")
                    scope = f"owner:{persona_name}"
                res = retriever.retrieve_with_trace(
                    user_query, persona_name, storage,
                    current_emotion=current_emotion,
                    relationship_stage=relationship_stage,
                    topic_context=topic_text,
                    # limit 5 → 10（2026-12-10 压测：140 轮 274 条记忆，每轮
                    # 只放出 5 条 → 30 道记忆回归题错 14 道）
                    limit=10,
                    # 群里的发言者即使是主人，检索范围也仍是群。
                    owner_id=scope,
                )
                trace = res["trace"]
                # 注入前最后两道闸（俚语分类 / memory_rules）也要留痕：
                # 它们挡掉的条目在 retriever 里已经被判"可注入"，用户问
                # "为什么她没提这件事"时，答案往往就在这两个 reason 里。
                kept = []
                for row in res["rows"]:
                    if row.get("category") == SLANG_CATEGORY:
                        trace["blocked"].append(
                            {"id": row.get("id"), "reason": "slang"})
                    elif _expired_code(row, user_query, datetime.now()):
                        trace["blocked"].append({"id": row.get("id"), "reason": "expired"})
                    elif (row.get("kind") == "fact"
                          and row.get("user_msg", "").strip().rstrip("。") in profile_facts):
                        trace["blocked"].append({"id": row.get("id"), "reason": "duplicate"})
                    elif any(matches(row.get("user_msg"), r)
                             or matches(row.get("ai_msg"), r)
                             for r in memory_rules):
                        trace["blocked"].append(
                            {"id": row.get("id"), "reason": "rule"})
                    else:
                        kept.append(row)
                related = []
                section = format_related_memories(kept, max_tokens=550, included=related)
                for row in kept[len(related):]:
                    trace["blocked"].append({"id": row.get("id"), "reason": "budget"})
                if related:
                    sections.append(("p1", "memory_retrieval", section))
            except Exception as exc:
                # 记忆检索失败 ≠ 可以静默：她这轮没有记忆可用，必须留痕
                #（2026-10-24：旧代码 except pass，检索坏了连日志都没有）
                logger.warning("记忆检索段构建失败，本轮未注入检索记忆: %s", exc)

        if mem:
            ctx = mem.build_context(persona_name, query=user_query)
            if ctx:
                sections.append(("p1", "long_term_memory",
                    f"以下是你通过长期相处，对你的聊天伙伴形成的**自然印象和记忆**。"
                    f"自然地融入你的话语中，不需要逐条背诵。\n{ctx}"
                ))

        # ── 配饰信息（可裁，但逐段裁 + 裁了必须 WARNING）──
        # 游戏上下文是模式感知的（批次 0-2）：游戏模式里"看得见你在打什么"
        # 就是产品主体，P1 保送；非游戏模式的偶发上下文只算配饰。
        if game_context:
            game_tier = "p1" if is_game_mode else "p2"
            sections.append((game_tier, "game", game_context))

        # 纠错学习
        if correction_learner:
            lessons_text = correction_learner.get_prompt_text()
            if lessons_text:
                sections.append(("p2", "correction_lessons", lessons_text))

        # 对话节奏
        if rhythm_analyzer:
            rhythm_text = rhythm_analyzer.get_prompt_text()
            if rhythm_text:
                sections.append(("p2", "rhythm", rhythm_text))

        # 实时信息（天气/热梗/节日）
        try:
            from ..services.realtime_info import get_realtime_service
            rt = get_realtime_service()
            rt_text = rt.get_prompt_text()
            if rt_text:
                sections.append(("p2", "realtime_info", rt_text))
        except Exception:
            pass

        # 表情包（B1 P4）：只在"这一轮真的可能发图"时才注入指南。
        # 以前是每轮无脑注入 20 个 tag + "约30%"，QQ 一天几百条时纯噪声；
        # 判定本身很便宜（无模型调用），而且必须**只读**——prompt 每轮都构建，
        # 这里写盘会污染 data/。判定失败就当这轮不发图，绝不让 prompt 构建失败。
        try:
            from ..services.sticker_service import (
                get_sticker_recommendation_text, offer_sticker_for_prompt)
            decision = offer_sticker_for_prompt(
                persona=persona_name,
                relationship=relationship,
                mood_engine=mood_engine,
                emotion_trend=emotion_trend,
                contact_id=sticker_contact,
                got_image=user_sent_image, meaning=sticker_meaning, user_query=user_query,
            )
            # 看不清或多张图意不一致时只依据文字和可见描述回答。
            if allow_stickers and decision["offer"] and (not user_sent_image or sticker_meaning):
                sticker_section = get_sticker_recommendation_text(
                    user_emotion=emotion_trend.current.discrete if emotion_trend else "",
                    ai_mood=mood_engine.mood if mood_engine else "",
                    persona=persona_name,
                    tags=decision["tags"],
                )
                sections.append(("p2", "stickers", sticker_section))
        except Exception:
            pass

        if runtime_facts:
            sections.append(("p1", "runtime_facts", runtime_facts))

        # 先应用纠错，再算预算。检索原句已在格式化前按整行判过。
        if memory_rules:
            # 旧画像、情景摘要等没有消息级来源，无法可靠从转述中删除某一句。
            untraceable = {"user_profile", "core_memory", "topic_chain", "recalled_memory",
                           "insights", "episodic", "long_term_memory", "correction_lessons",
                           "inner_thought", "inner_monologue"}
            sections = [(tier, name, text) for tier, name, text in sections if name not in untraceable]
            sections = [(tier, name, text if name == "memory_retrieval" else "\n".join(line for line in text.splitlines()
                         if not any(matches(line, r) for r in memory_rules)))
                        for tier, name, text in sections]
            corrections = [r["replacement"] for r in memory_rules if r["replacement"]]
            if corrections:
                sections.append(("p1", "corrections", "## 用户已纠正的记忆\n" + "\n".join(corrections)))
        sections, non_memory, memory_budget, dropped_memory = _fit_memory(sections, window)
        prompt = ""
        p2_buffer = []
        for priority, name, text in sections:
            if priority in ("p0", "p1"):
                prompt += "\n\n" + text
            else:
                p2_buffer.append((name, text))

        p0p1_est = estimate_tokens(prompt)
        # 有效预算随人设底座放大：瘦人设用基础预算，胖人设保证配饰仍有保底空间。
        # （旧的固定 3200 让银狼的配饰空间恒为 0——见模块 docstring 的事故。）
        effective_budget = max(PromptBuilder.MAX_TOKENS,
                               p0p1_est + PromptBuilder.P2_ROOM)

        tail = build_style_tail(persona_name)
        effective_budget = min(effective_budget, PromptBuilder.HARD_CAP - estimate_tokens(tail) - 1)
        included_p2 = []
        dropped_p2 = []
        for name, text in p2_buffer:
            test = prompt + "\n\n" + text
            if estimate_tokens(test) < effective_budget:
                prompt = test
                included_p2.append(name)
            else:
                dropped_p2.append((name, estimate_tokens(text)))

        if dropped_p2:
            # 必须是 WARNING：裁剪是"这段内容本轮没有到达模型"的事实，
            # debug 级等于静默（旧代码就是这么把记忆裁丢了一个月没人发现）。
            logger.warning(
                "P2 配饰段超预算被裁 [人设=%s]：%s —— 这些内容本轮没有到达模型"
                "（P0+P1≈%d tok，有效预算=%d）",
                persona_name,
                ", ".join(f"{n}({t}tok)" for n, t in dropped_p2),
                p0p1_est, effective_budget,
            )

        # ── 收尾：风格约束永远在最后（F-009）──
        # 放在 P2 裁剪之后：它不进 sections、不参与预算判断 —— 风格约束被预算
        # 裁掉就等于回到「约束写在开头」的老问题，而它只有 ~200 字。
        prompt += "\n\n" + tail
        style_tail_applied = True

        total_est = estimate_tokens(prompt)
        if total_est > PromptBuilder.HARD_CAP:
            # 身份段（P0+P1）设计上不裁。超顶不是在这里截断能解决的——
            # 只能瘦身人设或收敛记忆段生成器。ERROR 让它每天都被看见。
            logger.error(
                "系统提示 P0+P1 已占 %d tok，超过 HARD_CAP=%d（人设=%s）—— "
                "身份段不裁，请瘦身人设/语言技能或收敛记忆段生成器",
                total_est, PromptBuilder.HARD_CAP, persona_name,
            )

        # 每轮一条 INFO 摘要（批次 0-1）：**"没裁"也要可见** —— 若只在裁剪时
        # 才有日志，"健康"就无从对比。与 WARNING 的分工：WARNING 是警报，
        # INFO 是常态账本。
        logger.info(
            "prompt装配 [人设=%s] P0+P1≈%d 有效预算=%d 总计≈%d 配饰=%s",
            persona_name, p0p1_est, effective_budget, total_est,
            ", ".join(f"{n}({t}tok)" for n, t in dropped_p2) or "全部在场",
        )

        final = {name: text for tier, name, text in sections if tier != "p2" or name in included_p2}
        ids = _record_injection(persona_name, final, related, group_terms, trace,
                                storage, reply_evidence, turn_id)
        if audit is not None:
            if final.get("stickers"):
                audit["sticker_candidates"] = [tag for tag in decision["tags"]
                                               if f"[{tag}]" in final["stickers"]]
            tokens = {name: estimate_tokens(text) for name, text in final.items()}
            tokens["style_tail"] = estimate_tokens(tail)
            memory_tokens = sum(tokens.get(name, 0) for name in _MEMORY_LIMITS)
            audit.update(turn_id=turn_id, context_window=window, section_tokens=tokens,
                         non_memory_p0p1_tokens=non_memory, memory_budget=memory_budget,
                         dropped_memory=dropped_memory, memory_tokens=memory_tokens,
                         memory_share=memory_tokens / total_est if total_est else 0,
                         core_tokens=tokens.get("core_memory", 0),
                         profile_tokens=tokens.get("long_term_memory", 0),
                         memory_injected_ids=ids, memory_hit_ids=[])
            audit["sections"] = [(tier, name) for tier, name, _ in sections]
            audit["p0p1_tokens"] = p0p1_est
            audit["effective_budget"] = effective_budget
            audit["total_tokens"] = total_est
            audit["included_p2"] = included_p2
            audit["dropped_p2"] = dropped_p2
            audit["style_tail"] = style_tail_applied

        return prompt


def _expired_code(row, query, now):
    """当天有效的旧码不能回答当前取码请求。历史回顾仍可查原话。"""
    if not re.search(r"取件码|取餐码|提货码|取货码", query or ""):
        return False
    if re.search(r"之前|以前|上次|当时|昨天|那天|旧码|历史", query):
        return False
    text = row.get("user_msg") or ""
    if not re.search(r"(取件码|取餐码|提货码|取货码).{0,24}(?:今晚失效|今天过期|当天有效|今天有效|仅限今天|今晚过期|今天失效)", text):
        return False
    try:
        ts = datetime.fromisoformat(str(row.get("timestamp")))
    except ValueError:
        return True
    if ts.tzinfo:
        now = now.astimezone(ts.tzinfo)
    return ts.date() < now.date()


def _memory_age_days(ts: str, now: datetime) -> float:
    """时间戳 → 距今天数；解析失败/缺失按"很旧"算（S8 不确定档用）。

    无时间戳的旧记忆恰恰是最不该被当成现状的一类，按 999 天处理 ——
    它们会进 uncertain 档，只带不确定感进 prompt，而不是被当成事实复述。
    """
    try:
        t = datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return 999.0
    if t.tzinfo is not None:
        now = now.astimezone(t.tzinfo)
    return max(0.0, (now - t).total_seconds() / 86400)


def format_related_memories(related: list, now: datetime = None, *,
                            max_tokens: int = 550, included=None) -> str:
    """检索结果 → 注入段文本（批次 7: 每条加相对时间标注）。

    排序设计：**保持 retriever 的相关性排序不重排** —— 分数已含时间衰减
    （旧记忆降权），按时间重排会把低相关新记忆顶到前面破坏 RRF 语义；
    时间标注已足够让模型自辨新旧。时间描述走全仓唯一尺 relative_time_cn
    （与 episodic 通道同一把尺，输出逐字一致）。now 仅供测试注入。

    S8（2026-12-10）：段首挂注入契约；每条按信号分三档 ——
    可复述 / tone（只影响语气）/ uncertain（旧且低重要度，只能带不确定感）。
    tone 与 uncertain 不做物理分组：物理重排会破坏上面的"不重排"原则，
    行尾提示足以让模型改变用法。
    """
    from ..utils.relative_time import relative_time_cn
    from ..services.memory_service import MEMORY_CONTRACT
    now = now or datetime.now()
    header = ("## 相关的过往记忆（当话题相关时自然提及，不相关时忽略）\n"
              + MEMORY_CONTRACT + "\n")
    if estimate_tokens(header) > max_tokens:
        return ""
    lines = []
    for r in related[:8]:
        emo = f"（{r['emotion']}）" if r.get("emotion") and r["emotion"] != "中性" else ""
        cat = f"[{r['category']}]" if r.get("category") and r["category"] != "日常" else ""
        hints = []
        if r.get("proactive_use", "yes") != "yes":
            hints.append("仅在相关时提及；只影响语气，别复述这句")
        # uncertain 档：旧（>30 天）且低重要度（<0.6）→ 不当成现状。
        # 阈值先取 30 天（方案 §9 遗留项：三档里 tone 的阈值，不是这条）。
        age = _memory_age_days(r.get("timestamp", ""), now)
        try:
            sig = float(r.get("significance") or 0.0)
        except (TypeError, ValueError):
            sig = 0.0
        if age > 30 and sig < 0.6:
            hints.append("这条没把握，别当成现在的事实")
        pu_hint = (" (" + "；".join(hints) + ")") if hints else ""
        when = relative_time_cn(r.get("timestamp", ""), now=now)
        if r.get("kind") == "summary":
            line = f"- （{when}）会话摘要：{r['user_msg'][:120]}{pu_hint}"
        else:
            line = f"- {cat}（{when}）他曾经说：「{r['user_msg'][:60]}」{emo}，你回：「{r['ai_msg'][:60]}」{pu_hint}"
        if estimate_tokens(header + "\n".join([*lines, line])) > max_tokens:
            break
        lines.append(line)
        if included is not None:
            included.append(r)
    return header + "\n".join(lines)
