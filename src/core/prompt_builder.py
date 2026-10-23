"""系统提示构建器 — 从 ChatManager 提取的独立模块

按优先级分层拼接系统提示，超长时自动裁剪低优先级内容。

B1 P1（2026-10-21）加了第 25 个参数 `contact_context`，用来支持"同一人设
同时跟多个人说话"（QQ 场景）。**不传它时走的是今天这条路，一个字节都不变**，
由 tests/test_prompt_owner_baseline.py 的 G-11 快照门禁钉死。
"""

from datetime import datetime
from ..utils.logger import get_logger
from ..utils.text_cleaner import PET_EMOTION_WORDS
from .contact_context import ContactContext

logger = get_logger(__name__)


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


class PromptBuilder:
    """系统提示构建器

    优先级：
      P0（必须）: 人设约束 + 心情 + 模式指令
      P1（重要）: 关系阶段 + 用户情感 + 时间上下文
      P2（辅助）: 情景记忆 + 长期记忆 + 游戏上下文 + 表情包
    """

    MAX_TOKENS = 3200  # 系统提示 token 预算（Phase 3: 2800→3200 给内心独白+模式留空间）

    @staticmethod
    def build(base_prompt: str, persona_name: str,
              is_call_mode: bool = False,
              mood_engine=None, relationship=None,
              emotion_trend=None,
              episodic=None, recalled_memory=None,
              mem=None,
              game_context: str = None,
              last_message_time: datetime = None,
              user_query: str = None,
              storage=None,
              user_profile=None,
              core_memory_text: str = None,
              life_text: str = None,
              insights_text: str = None,
              topic_chain=None,
              correction_learner=None,
              rhythm_analyzer=None,
              emotion_anchor=None,
              personality_core=None,
              drive_behavior: dict = None,
              inner_thought: str = None,
              conversation_mode: str = None,
              contact_context: "ContactContext" = None) -> str:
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

        Returns:
            完整系统提示字符串
        """
        sections = []

        # ── B1 P1: 当前对话者（插入式，不传 contact_context 时整段跳过）──
        # 为什么用插入式而不是重排函数体：这条路上每天跑着桌面端的每一次回复，
        # 重排缩进的风险远大于收益。零回归由 G-11 快照门禁钉死
        # （tests/test_prompt_owner_baseline.py）。
        contact_hint = ""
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

        # ── P0: 核心指令（不可裁剪）──
        sections.append(("p0", base_prompt))

        # ── P0: 角色语言技能（从原作台词蒸馏）──
        try:
            from config.persona_language_skills import build_language_prompt
            lang_skill = build_language_prompt(persona_name)
            if lang_skill:
                sections.append(("p0", lang_skill))
        except Exception:
            pass

        if mood_engine:
            sections.append(("p0", mood_engine.describe_for_prompt()))

        if is_call_mode:
            sections.append(("p0",
                "当前是**语音通话模式**。你正在用声音和对方交流。"
                "请使用语音情绪标签来控制你的语气节奏，如(温柔)(叹息)(停顿)(笑声)(生气)等。"
            ))
        else:
            # 词表**生成**自 text_cleaner.PET_EMOTION_WORDS(封闭词表唯一真源) ——
            # 手抄一份必然漂移, 而漂移的代价是"模型写了一个解析器不认的词" ⇒
            # 桌宠静默回落待机, 两边各自读着都对。门禁: test_pet_emotion.py 的 E4。
            # 标记形态用**方括号**的理由见 text_cleaner 里那张表的注释(圆括号会被
            # strip_actions 按情绪关键词表吃掉, (思考)/(爱)/(喜欢) 都保不住)。
            sections.append(("p0",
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
        sections.append(("p0",
            "表情符号纪律：emoji 只在情绪确实强烈时偶尔使用，一条回复最多一个，"
            "且只放在句尾；不要插在句子中间，不要连续重复同一个。"
            "颜文字（如 (￣▽￣)、orz、=_=）不受此限，可以正常使用——它属于文字，"
            "不属于 emoji。"
        ))

        # ── P0: 来源分层 + 输出硬边界（B1 P2/P3）──
        # 只在"对面不是主人"时注入：主人的系统提示必须逐字节不变，
        # 这一点由 G-11 快照门禁（tests/test_prompt_owner_baseline.py）钉死。
        if contact_context is not None and not contact_context.is_owner:
            from ..services.source_trust import SOURCE_TRUST_RULE
            sections.append(("p0", SOURCE_TRUST_RULE))
            privacy = ""
            owner_facts = contact_context.owner_facts
            if owner_facts is not None:
                try:
                    privacy = owner_facts.privacy_rules()
                except Exception:  # noqa: BLE001 - 清单坏了不该让她说不出话
                    privacy = ""
            if privacy:
                sections.append(("p0", privacy))
            if contact_hint:
                sections.append(("p1", contact_hint))

        # ── 对话模式（Phase 3: BASE/DEEP）──
        if conversation_mode:
            sections.append(("p1", conversation_mode))

        # ── 内心独白（Phase 3: 回复前的私人思考）──
        if inner_thought:
            sections.append(("p1", f"[你的内心想法]\n{inner_thought}"))

        # ── P1: 情感与关系（重要，优先保留）──
        if personality_core:
            drive_text = personality_core.describe_for_prompt()
            if drive_text:
                sections.append(("p1", drive_text))

        # ── B1 P1: 当前对话者是谁（主人返回空串 = 整段不出现）──
        if contact_hint:
            sections.append(("p1", contact_hint))

        if relationship:
            sections.append(("p1", relationship.describe_for_prompt()))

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
                sections.append(("p1", detailed))
            else:
                trend_text = emotion_trend.describe_trend()
                if trend_text:
                    sections.append(("p1", f"## 用户的情感状态\n{trend_text}"))

        # 用户画像
        if user_profile:
            profile_text = user_profile.get_profile_text()
            if profile_text:
                sections.append(("p1", profile_text))

        # 自编辑认知块（批次 5, MemGPT 式）—— 她自己维护的长期认知
        if core_memory_text:
            sections.append(("p1", core_memory_text))

        # 话题链
        if topic_chain:
            topic_text = topic_chain.get_context_text()
            if topic_text:
                sections.append(("p1", topic_text))

        # 时间上下文
        if last_message_time:
            time_str = last_message_time.strftime("%Y年%m月%d日 %H:%M")
            days = (datetime.now() - last_message_time).days
            ago = "今天" if days == 0 else ("昨天" if days == 1 else f"{days}天前")
            sections.append(("p1",
                f"现在的时间是{datetime.now().strftime('%Y年%m月%d日 %H:%M')}。"
                f"你上次和你的聊天伙伴对话是在{time_str}（{ago}）。"
                f"你可以自然地根据这个时间间隔来开启对话。"
            ))

        # ── P2: 辅助信息（可裁剪）──
        if recalled_memory:
            sections.append(("p2", f"## 你突然想起来的事\n{recalled_memory}"))

        # 生活模拟片段（批次 6）—— 她空闲时自己过的生活, 让对话接得上
        if life_text:
            sections.append(("p1", life_text))

        # 反思洞察（批次 8A）—— 每隔一段对话她自己沉淀的自省与认知, 注入防「写而不读」
        if insights_text:
            sections.append(("p2", insights_text))

        if episodic:
            ep_context = episodic.get_episodes_for_prompt(limit=3)
            if ep_context:
                sections.append(("p2", ep_context))

        # 记忆数据库检索 — 使用混合检索器（Phase 2）
        if storage and user_query:
            try:
                from ..services.memory_retriever import HybridMemoryRetriever
                relationship_stage = relationship.get_stage() if relationship else "stranger"
                topic_text = topic_chain.get_context_text() if topic_chain else None
                current_emotion = emotion_trend.current.discrete if emotion_trend else None

                import os
                retriever = HybridMemoryRetriever(
                    use_semantic=os.environ.get("PURESIS_SEMANTIC", "0") == "1")
                related = retriever.retrieve(
                    user_query, persona_name, storage,
                    current_emotion=current_emotion,
                    relationship_stage=relationship_stage,
                    topic_context=topic_text,
                    limit=5,
                )
                if related:
                    sections.append(("p2", format_related_memories(related)))
            except Exception:
                pass

        if mem:
            ctx = mem.build_deep_context(persona_name, query=user_query)
            if ctx:
                sections.append(("p2",
                    f"以下是你通过长期相处，对你的聊天伙伴形成的**自然印象和记忆**。"
                    f"自然地融入你的话语中，不需要逐条背诵。\n{ctx}"
                ))

        if game_context:
            sections.append(("p2", game_context))

        # 纠错学习
        if correction_learner:
            lessons_text = correction_learner.get_prompt_text()
            if lessons_text:
                sections.append(("p2", lessons_text))

        # 对话节奏
        if rhythm_analyzer:
            rhythm_text = rhythm_analyzer.get_prompt_text()
            if rhythm_text:
                sections.append(("p2", rhythm_text))

        # 情感锚点
        if emotion_anchor:
            anchor_text = emotion_anchor.get_prompt_text(
                current_emotion=emotion_trend.current.discrete if emotion_trend else ""
            )
            if anchor_text:
                sections.append(("p2", anchor_text))

        # 实时信息（天气/热梗/节日）
        try:
            from ..services.realtime_info import get_realtime_service
            rt = get_realtime_service()
            rt_text = rt.get_prompt_text()
            if rt_text:
                sections.append(("p2", rt_text))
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
                contact_id=(contact_context.contact_id
                            if contact_context is not None else None),
            )
            if decision["offer"]:
                sticker_section = get_sticker_recommendation_text(
                    user_emotion=emotion_trend.current.discrete if emotion_trend else "",
                    ai_mood=mood_engine.mood if mood_engine else "",
                    persona=persona_name,
                    tags=decision["tags"],
                )
                sections.append(("p2", sticker_section))
        except Exception:
            pass

        # ── 按优先级拼接，超出预算时裁剪 P2 ──
        prompt = ""
        p2_buffer = []
        for priority, text in sections:
            if priority in ("p0", "p1"):
                prompt += "\n\n" + text
            else:
                p2_buffer.append(text)

        # P2 内容按重要性排序（记忆 > 游戏 > 表情包）
        for p2_text in p2_buffer:
            test = prompt + "\n\n" + p2_text
            if estimate_tokens(test) < PromptBuilder.MAX_TOKENS:
                prompt += "\n\n" + p2_text
            else:
                logger.debug(f"P2 内容超出预算，已裁剪 ({estimate_tokens(p2_text)} tokens)")
                break

        return prompt


def format_related_memories(related: list, now: datetime = None) -> str:
    """检索结果 → 注入段文本（批次 7: 每条加相对时间标注）。

    排序设计：**保持 retriever 的相关性排序不重排** —— 分数已含时间衰减
    （旧记忆降权），按时间重排会把低相关新记忆顶到前面破坏 RRF 语义；
    时间标注已足够让模型自辨新旧。时间描述走全仓唯一尺 relative_time_cn
    （与 episodic 通道同一把尺，输出逐字一致）。now 仅供测试注入。
    """
    from ..utils.relative_time import relative_time_cn
    now = now or datetime.now()
    lines = []
    for r in related:
        emo = f"（{r['emotion']}）" if r.get("emotion") and r["emotion"] != "中性" else ""
        cat = f"[{r['category']}]" if r.get("category") and r["category"] != "日常" else ""
        pu = r.get("proactive_use", "yes")
        pu_hint = "" if pu == "yes" else " (仅在相关时提及)"
        when = relative_time_cn(r.get("timestamp", ""), now=now)
        lines.append(f"- {cat}（{when}）他曾经说：「{r['user_msg'][:60]}」{emo}，你回：「{r['ai_msg'][:60]}」{pu_hint}")
    return ("## 相关的过往记忆（当话题相关时自然提及，不相关时忽略）\n"
            + "\n".join(lines))
