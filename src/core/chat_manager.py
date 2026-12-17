"""聊天管理器 - 每人设独立持久会话 + 情感AI引擎 + 游戏上下文注入"""


import asyncio

import copy

from typing import List, Optional

from datetime import datetime

from ..utils.text_cleaner import clean_for_storage

from ..models.chat_message import ChatMessage, ChatSession, is_silent_reply

from .api_client import APIClient

from ..services.storage_service import StorageService
from ..services.storage_input import UserMessageSaveError as UserMessageSaveError

from ..services.summary_service import SummaryService

from ..utils.logger import get_logger

from .reply_scope import ReplyScopeMixin, bound_reply, check_reply_cancelled
from .reply_generation import ReplyStreamInterrupted, ReplySaveError
from .chat_parts.service_getters import ServiceGettersMixin
from .chat_parts.contact_view import ContactViewMixin
from .chat_parts.game_misc import GameMiscMixin
from .chat_parts.session_ops import SessionOpsMixin
from .chat_parts.prompt_context import PromptContextMixin
from .chat_parts.post_reply_fanout import PostReplyFanoutMixin


logger = get_logger(__name__)


SEARCH_TIMEOUT_SECONDS = 10


async def _await_search(search, text: str, persona_name: str) -> str:
    """线程只做只读查询。超时或取消后不再消费迟到结果。"""
    check_reply_cancelled()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(search, text, persona_name), timeout=SEARCH_TIMEOUT_SECONDS)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        logger.warning("搜索未完成，继续本轮回复 (%s)", type(error).__name__)
        result = ""
    check_reply_cancelled()
    return result


def _should_search(text: str) -> bool:

    """判断用户消息是否需要搜索——只在用户明确索取实时/事实信息时触发


    重点是「明确」——中文日常对话里的"什么""怎么""知道"不在此列。

    AI自己的训练数据足以应对日常聊天、游戏梗、网络文化。

    搜索只用于需要最新数据或事实核实的场景。

    """

    # 明确搜索指令（用户主动要求搜索）

    explicit = ['帮我查', '搜一下', '查一下', '帮我搜', '帮我查一下', '帮我搜一下',

                '搜索', '能不能查', '能帮我查', '帮我查查', '查查']

    if any(w in text for w in explicit):

        return True


    # 时间敏感（需要实时数据的问题）

    time_sensitive = ['什么时候出', '什么时候上线', '什么时候更新', '什么时候开始',

                      '什么时候发售', '什么时候发布', '什么时候开服', '上映时间',

                      '今天出', '今天更新', '今天发生']

    if any(w in text for w in time_sensitive):

        return True


    # 事实核查（对方听说了什么来求证）

    fact_check = ['是真的吗', '真的假的', '有没有这回事', '新闻说', '听说最近',

                  '刚看到', '刚听说']

    if any(w in text for w in fact_check):

        return True


    # 价格/时效性信息

    price_info = ['多少钱', '价格多少', '售价', '现在价格']

    if any(w in text for w in price_info):

        return True


    # 今天/最近的新闻事件

    news_now = ['今天新闻', '今天热搜', '最近发生', '最近出了什么', '最近有什么新']

    if any(w in text for w in news_now):

        return True


    return False


def _extract_search_query(text: str) -> str:

    """从用户消息中提取搜索关键词——保留核心意图，去掉口语填充"""

    import re as _re_s

    q = _re_s.sub(r'[？?！!。，,\s]+', ' ', text)

    # 只去掉真正无意义的填充词，不破坏核心内容

    fillers = ['能不能', '可以帮我', '能帮我', '帮我', '一下', '知道吗', '知不知道']

    for f in fillers:

        q = q.replace(f, ' ')

    # 去掉句末语气词

    for suffix in ['吗', '呢', '啊', '吧', '哦']:

        if q.rstrip().endswith(suffix):

            q = q.rstrip()[:-1]

    q = _re_s.sub(r'\s+', ' ', q).strip()

    return q[:80] if q else text[:60]


def _proactive_search(text: str, persona_name: str) -> str:

    """主动搜索——只在用户明确索取信息时触发，结果有质量门槛"""

    if not _should_search(text):

        return ""

    query = _extract_search_query(text)

    if len(query) < 3:

        return ""

    try:

        from ..services.search_service import search_and_summarize

        result = search_and_summarize(query, persona_name)

        if not result or "不可用" in result or "未找到" in result:

            return ""


        # 质量过滤：搜索词的核心关键字必须在结果中出现至少一个

        q_words = [w for w in query.split() if len(w) >= 2]

        if q_words:

            if not any(w in result for w in q_words):

                return ""  # 结果完全不相关，丢弃


        return (f"\n[你搜索了「{query}」，以下是搜索结果。"

                f"如果结果和对话无关就忽略它，像没看到一样继续聊。"

                f"如果相关，用你自己的话自然地回应。]\n{result}")

    except Exception:

        pass

    return ""


class ChatManager(ReplyScopeMixin, ServiceGettersMixin, ContactViewMixin, GameMiscMixin, SessionOpsMixin, PromptContextMixin, PostReplyFanoutMixin):

    """聊天管理器


    - 每个人设拥有独立的会话，自动从 SQLite 加载/保存

    - 切换人设时自动保存当前会话并加载目标人设的历史

    - 所有消息实时写入数据库，重启后记忆不丢失

    - 游戏模式：每次 AI 回复前注入游戏画面上下文 + 队友发言

    """


    def __init__(self, api_client: APIClient, persona_manager, config_manager=None,
                 storage=None):

        self.api_client = api_client

        self.persona_manager = persona_manager

        self.storage = storage or StorageService()

        self.current_session: Optional[ChatSession] = None

        self.is_game_mode = False

        self._initialized = False



        # 游戏感知服务（懒初始化，由 chat_view 管理生命周期）

        self.screen_service = None

        self._teammate_speech_buffer: List[str] = []  # 最近队友发言

        self._cfg = config_manager  # 注入的 ConfigManager（避免重复创建）



        # ── 情感AI引擎（V3）──

        self._emotion_analyzer = None

        self._emotion_trackers = {}    # 每人设独立轨迹

        self._mood_engines = {}        # 每人设独立心情

        self._homeostases = {}         # 每人设独立内稳态（能量/社交/新鲜感/疲劳）

        self._relationship_stages = {} # 每人设独立关系（B1 P1 起键 = (persona, contact_id)）

        self._episodic_memories = {}   # 每人设独立情景记忆（同上, 两级键）

        self._proactive_systems = {}   # 每人设独立主动系统

        # 群聊里「这条是谁说的」——QqResponder 每条消息进来时写，switch_persona
        # 清空。contact_id 仍是群/私聊会话，它只影响人物关系/画像/提示，不碰路由。
        self._current_speaker_meta = None

        self._de_ai_processor = None

        self._user_profiles = {}       # 每人设独立用户画像（B1 P1 起两级键）
        self._core_memories = {}       # 每人设独立自编辑认知块（批次 5）

        self._life_sims = {}           # 每人设独立生活模拟器（批次 6）

        self._bg_tasks = set()         # 后台任务强引用（批次 9）—— CPython 事件循环
                                       # 只持弱引用, 裸 create_task 的任务可能被 GC
                                       # 中途消失（asyncio 官方文档明确警告）

        self._quality_scorers = {}     # 每人设独立质量评分

        self._topic_chains = {}        # 每人设独立话题链

        self._dashboards = {}          # 每人设独立情感仪表盘

        self._milestones = {}          # 每人设独立里程碑

        self._rep_detectors = {}       # 每人设独立反重复检测器

        self._briefings = {}           # 每人设独立早报服务

        self._correction_learners = {} # 每人设独立纠错学习器

        self._rhythm_analyzers = {}   # 每人设独立节奏分析器


        self._persona_evolutions = {} # 每人设独立人格进化

        self._personality_cores = {}  # 每人设独立人格核心（内在驱动力）

        self._conv_modes = {}         # 每人设独立对话模式（BASE/DEEP）

        self._inner_monologue = None  # 内心独白生成器（共享）

        self._voice_loopback = None   # 队友语音识别（批次 10, False=已知不可用）



    def _spawn(self, coro):

        """创建并持强引用的后台任务 —— 防 GC 中途吞任务（done 后自动清引用）"""

        task = asyncio.create_task(coro)

        self._bg_tasks.add(task)

        task.add_done_callback(self._bg_tasks.discard)

        return task



    # ---------------------------------------------------------

    # 消息操作（实时存库）

    # ---------------------------------------------------------



    def add_user_message(self, content: str, contact_id: str = None,

                         trust_tier: int = None, *, sender_id: str = None,
                         sender_name: str = None, group_id: str = None,
                         is_group: bool = False,
                         at_self: bool = False, submission_id: str = None,
                         image_metadata=None) -> ChatMessage:

        """同步提交入口；成功提交后才更新内存和输入后处理。"""
        self._ensure_session()
        session = self.current_session
        message = self.prepare_user_message(
            content, contact_id, trust_tier, sender_id=sender_id,
            sender_name=sender_name, group_id=group_id, is_group=is_group,
            at_self=at_self, submission_id=submission_id)
        if image_metadata:
            message.metadata.update({k: image_metadata[k] for k in
                                     ("image_description", "user_sent_image", "sticker_meaning")
                                     if k in image_metadata})
        committed, inserted = self.storage.commit_user_message(
            session, message, message.metadata['submission_id'])
        return self.accept_user_message(session, committed, inserted)

    def prepare_user_message(self, content: str, contact_id: str = None,
                             trust_tier: int = None, *, sender_id: str = None,
                             sender_name: str = None, group_id: str = None,
                             is_group: bool = False, at_self: bool = False,
                             submission_id: str = None) -> ChatMessage:
        """构造待提交输入，不修改会话；桌面可仅把存储步骤交给后台线程。"""
        import uuid

        metadata = {"is_game_mode": self.is_game_mode,
                    "submission_id": submission_id or uuid.uuid4().hex}

        if contact_id:
            metadata["contact_id"] = contact_id
        if trust_tier is not None:
            metadata["trust_tier"] = trust_tier
        if sender_id:
            metadata["sender_id"] = str(sender_id)
        if sender_name:
            metadata["sender_name"] = str(sender_name)
        if group_id:
            metadata["group_id"] = str(group_id)
        if is_group:
            metadata["is_group"] = True
        if at_self:
            metadata["at_self"] = True

        return ChatMessage(role="user", content=content, metadata=metadata)

    def accept_user_message(self, session, message, inserted) -> ChatMessage:
        """在调用线程确认提交；同一提交编号不会重复追加或触发副作用。"""
        submission_id = (message.metadata or {}).get('submission_id')
        existing = next((item for item in session.messages
                         if submission_id and (item.metadata or {}).get('submission_id') == submission_id), None)
        if existing is not None:
            return existing
        session.add_message(message)
        if not inserted:
            return message
        from ..utils.contact_ids import is_owner_contact
        meta = message.metadata or {}
        contact = meta.get("contact_id") or (session.metadata or {}).get("contact_id")
        if not meta.get("is_group") and is_owner_contact(contact, session.persona_id):
            try:
                self._get_proactive(session.persona_id).note_user_reply()
                self._get_episodic(session.persona_id).observe_follow_up(
                    message.content, message.timestamp, submission_id=submission_id or "",
                    previous=session.messages[-2].content if len(session.messages) >= 2 else "")
            except Exception:
                logger.exception("更新主动联系状态失败")
        try:  # A 线 P4: 她在忙且是不可打断的事, 你连着说两句她就放下手柄
            who = session.persona_id
            if self._get_life_sim(who).note_user_tapped():
                self._get_mood_engine(who).apply_event(
                    1.0, source="interrupted", weight=1.0 / 3.0)
        except Exception:
            pass
        try:  # 内稳态: 有人说话了 = 社交被喂了一口, 同时消耗一点精力
            self._get_homeostasis(session.persona_id).satisfy("chat")
        except Exception:
            pass
        return message



    def _fit_context(self, api_messages, system_prompt, persona):
        """历史消息过水位闸（2026-10-28，见 src/core/context_budget.py）。

        此前 messages 这一侧没有任何上限：摘要没触发时按 `max_history // 2`
        轮全量发。本地模型 n_ctx=32768，一轮长对话配长回复就顶爆，而顶爆
        不是降级 —— provider 直接抛异常，她那一轮回复凭空消失。

        接入位置刻意放在 `full_prompt` 定型之后、API 调用之前：每日早报、
        搜索上下文、时空提示在这之前都已拼进 api_messages，早一步就漏算。

        分级：正常 debug（裁剪本该罕见）、裁了 WARNING（内容真的没到达
        模型）、裁到保底轮数仍超 ERROR（丢历史救不回来了）。
        """

        from .context_budget import estimate_text, fit_messages

        cfg = self._get_config()

        result = fit_messages(
            api_messages,
            system_prompt=system_prompt,
            provider=getattr(cfg.config, "default_provider", ""),
            is_local=getattr(self, "_is_local", False),
            max_output_tokens=getattr(persona, "max_tokens", 0),
        )

        if result.over_budget:
            logger.error(
                "上下文裁到保底轮数仍超窗 [人设=%s] 窗口=%d 预算=%d 实际≈%d "
                "system≈%d —— 丢历史救不回来了，得缩 system prompt",
                getattr(persona, "name", "?"), result.window, result.budget,
                result.after_tokens, estimate_text(system_prompt),
            )
        elif result.clipped:
            logger.warning(
                "历史消息超窗被裁 [人设=%s] 丢 %d 轮(≈%d tok) %d→%d "
                "预算=%d 窗口=%d —— 这些内容这一轮没有到达模型",
                getattr(persona, "name", "?"), result.dropped_rounds,
                result.dropped_tokens, result.before_tokens,
                result.after_tokens, result.budget, result.window,
            )
        else:
            logger.debug(
                "上下文在预算内 [人设=%s] %d tok / 预算 %d（窗口 %d）",
                getattr(persona, "name", "?"), result.before_tokens,
                result.budget, result.window,
            )

        return result.messages


    def _commit_reply(self, message):
        """正文确认落库后才进入内存与后处理；会话元数据失败独立反馈。"""
        session = self.current_session
        evidence = (message.metadata or {}).get("reply_evidence")
        from ..services.usage_ledger import formal_body, freeze, reply_id
        if (isinstance(evidence, dict) and evidence.get("turn_id")
                and formal_body(message.content, message.metadata)):
            evidence["reply_id"] = reply_id(session.id, message.timestamp.isoformat())
            try:
                freeze(self.storage, session, message)
            except Exception:
                logger.warning("event=freeze_failed 未能固定记忆命中，保留原始展示证据")
        if not self.storage.add_message(session.id, message):
            raise ReplySaveError("回复保存失败，请检查数据库状态")
        session.add_message(message)
        if not self.storage.save_session(session):
            message.metadata["session_save_failed"] = True
        return message

    @bound_reply
    async def get_ai_response(self, *, _generation=None) -> Optional[ChatMessage]:

        if not self.current_session or not self.current_session.messages:

            return None



        last_user_msg = None

        for msg in reversed(self.current_session.messages):

            if msg.role == "user":

                last_user_msg = msg

                break

        if not last_user_msg:

            return None



        persona = self.persona_manager.get_persona(self.current_session.persona_id)

        if not persona:

            return None



        from ..services.memory_feedback import clean_history, forget_command, summary_view
        owner = self._current_contact_scope(persona.name)
        command = forget_command(self, last_user_msg, persona.name, owner)
        if command is not None:
            return command
        rules = getattr(self.storage, "memory_rules", lambda *_: [])(persona.name, owner)
        evidence = {}
        cfg = self._get_config()
        base_pairs = min(cfg.config.max_history // 2, 100) or 10
        # 闲聊轮工具被裁掉（省约 6800 token），把预算还给历史对话（2026-12-10）。
        # 触发轮保持原值 —— 那一轮真要调工具，历史再长只会抢注意力。
        from ..tools.intent import history_pairs, text_of
        max_history = history_pairs(base_pairs, text_of(last_user_msg.content))

        # 优先使用摘要：如果已有摘要，只发摘要 + 最近消息；否则发最近 N 条

        context_session = summary_view(self.current_session, rules, last_user_msg)
        api_messages = SummaryService.build_messages_with_summary(context_session)

        if api_messages:

            # 有摘要时，recent 取对应的原始消息

            summary_offset = (context_session.metadata or {}).get("summary_offset", 0)
            recent = context_session.messages[summary_offset:]

        else:

            # 降级：没有摘要时用旧逻辑

            recent = self.current_session.get_last_n_messages(max_history * 2)

            if rules:
                recent = clean_history(self.current_session.messages, rules, last_user_msg,
                                       self.current_session.id)[-max_history * 2:]
            api_messages = [msg.to_api_format() for msg in recent if not is_silent_reply(msg)]

        session = self.current_session
        if (session.metadata or {}).get("contact_id") == f"owner:{persona.name}":
            other = self.storage.load_qq_owner_messages(
                persona.name, max_history * 2, exclude_session_id=session.id,
                not_after=last_user_msg.timestamp.isoformat(),
            )
            if other:
                merged = sorted([*other, *recent], key=lambda msg: msg.timestamp.isoformat())
                recent = clean_history(merged, rules, last_user_msg)[-max_history * 2:]
                summary = api_messages[:1] if (context_session.metadata or {}).get("summary_text") else []
                api_messages = summary + [msg.to_api_format() for msg in recent if not is_silent_reply(msg)]



        # ── 情感分析（V3）──

        analyzer = self._get_emotion_analyzer()

        history_dicts = [{"role": m.role, "content": m.content}
                         for m in recent if not is_silent_reply(m)]

        user_emotion = analyzer.analyze(last_user_msg.content, history_dicts)



        tracker = self._get_emotion_tracker(persona.name)

        emotion_trend = tracker.update(user_emotion)



        mood_engine = self._get_mood_engine(persona.name)

        # B1 P1: 当前对话者(None=主人) —— 关系/情景/画像按人分开取
        # 2026-10-27：群聊里 _scope 是群（路由/存储），人物状态用
        # _current_person_scope（发言人）；关系/画像跨群与私聊同一个人共享。
        _scope = self._current_contact_scope(persona.name)
        _state_scope = self._current_person_scope(persona.name)
        relationship = self._get_relationship(persona.name, _state_scope)

        episodic = self._get_episodic(persona.name, _scope)

        de_ai = self._get_de_ai_processor()

        # 从寂寞中恢复（用户回来了）

        if mood_engine.mood == "lonely":

            mood_engine.recover_from_loneliness()



        # 更新用户画像

        user_profile = self._get_user_profile(persona.name, _state_scope)

        try:

            user_profile.update_from_message(last_user_msg.content)

        except Exception:

            pass



        # 更新话题链

        topic_chain = self._get_topic_chain(persona.name)

        try:

            topic_chain.update(last_user_msg.content)

        except Exception:

            pass



        # 记录对话节奏

        rhythm = self._get_rhythm_analyzer(persona.name)

        try:

            rhythm.record_user_message(last_user_msg.content)

        except Exception:

            pass



        # 计算互动质量

        interaction_quality = self._estimate_interaction_quality(user_emotion, last_user_msg.content)

        mood_engine.update(user_emotion, interaction_quality)



        # 人格核心更新：内在驱动力 → 行为修饰器

        personality_core = self._get_personality_core(persona.name)

        drive_behavior = personality_core.update(

            user_emotion, mood_engine.mood, interaction_quality,

            relationship_stage=relationship.get_stage() if relationship else "stranger",

            intimacy=relationship.intimacy if relationship else 0,

            trust=relationship.trust if relationship else 0,

            chemistry=relationship.chemistry if relationship else 0,

        )



        # 概率性回忆

        recalled_memory = episodic.maybe_recall(last_user_msg.content, user_emotion)



        # 对话模式更新（BASE/DEEP 双模式 + 防抖动）

        conv_mode_mgr = self._get_conversation_mode(persona.name)

        conv_mode_mgr.update(

            last_user_msg.content, user_emotion,

            chemistry=relationship.chemistry if relationship else 0,

        )

        mode_modifier = conv_mode_mgr.get_prompt_modifier()



        # 内心独白生成（回复前的私人思考）

        inner_monologue = self._get_inner_monologue()

        inner_thought = inner_monologue.generate(

            last_user_msg.content, user_emotion, mood_engine.mood,

            relationship_stage=relationship.get_stage() if relationship else "stranger",

            recalled_memory=recalled_memory or "",

            topic_context=topic_chain.get_context_text() if topic_chain else "",

            drive_state=drive_behavior,

        )



        # 先看对方这句在接什么。群里上一条提议可能是对另一位成员说的。
        from ..services.intent_engine import detect_intent, intent_to_prompt_hint

        turn_history = [] if (last_user_msg.metadata or {}).get("is_group") else history_dicts
        intent_result = detect_intent(last_user_msg.content, turn_history)
        policy = self._quality_policy(persona.name, _scope)
        allow_style = (intent_result["intent"] in ("chat", "tease", "share")
                       and not any(w in last_user_msg.content for w in (
                           "详细", "步骤", "列一下", "展开说", "复述", "逐字", "原样", "成稿", "照抄")))
        if policy.aggressive and allow_style:
            from ..services.de_ai_processor import DeAIPostProcessor
            de_ai = DeAIPostProcessor(aggressive=True)
        from ..services.affective import pending_concerns, reply_affect
        from ..utils.contact_ids import is_owner_contact

        concerns = []
        if (not (last_user_msg.metadata or {}).get("is_group")
                and is_owner_contact(_scope, persona.name)):
            concerns = [ep for ep in pending_concerns(episodic, rules)
                        if ep.follow_up_topic in last_user_msg.content]
        affect = reply_affect(user_emotion, intent_result["intent"], mood_engine.mood, concerns)
        reply = intent_result["reply"]
        if reply is None and affect.gentle:
            reply = True
        if reply is None and persona.name == "大肥鱼":
            # 偏好设定句必须接住（2026-12-10）：「以后闲聊别接梗了」只有 9 字，
            # 落不到 should_reply 的 >10 字保底，撞上冷场判断就整轮沉默 ——
            # 沉默等于没听见，她也就不会改口吻。
            from ..services.chat_preferences import explicit_preference_hint

            if explicit_preference_hint(last_user_msg.content):
                reply = True
        # 明确的应答和告别也要纳入同一联系范围的连续静默计数。
        willing = self._get_proactive(persona.name).should_reply(
            last_user_msg.content, mood_engine.mood, _scope, reply)
        if reply is not True and not willing:

            # 用户输入已单独提交；静默是本轮结果，并无助手发言可入库。
            return ChatMessage(

                role="assistant",

                content="",

                metadata={"is_game_mode": self.is_game_mode, "persona": persona.name, "silence": True}

            )

        mem = self._get_memory()

        allow_stickers = (not affect.gentle
                          and getattr(user_emotion, "valence", 0) > -0.65)
        sticker_candidates = []
        full_prompt = self._build_full_system_prompt(

            persona.get_system_prompt(is_local=self._is_local),

            mem, persona.name,

            is_call_mode=bool(_generation and _generation.is_call_mode), is_local=self._is_local,

            emotion_state=user_emotion,

            emotion_trend=emotion_trend,

            mood_engine=mood_engine,

            relationship=relationship,

            episodic=episodic,

            recalled_memory=recalled_memory,

            user_query=last_user_msg.content,

            personality_core=personality_core,

            drive_behavior=drive_behavior,

            inner_thought=inner_thought.to_prompt_text() if inner_thought else None,

            conversation_mode=mode_modifier, reply_evidence=evidence, memory_rules=rules,
            allow_stickers=allow_stickers, sticker_candidates=sticker_candidates, provider=getattr(cfg.config, "default_provider", ""),
            turn_id=(last_user_msg.metadata or {}).get("submission_id") or f"{session.id}:{last_user_msg.timestamp.isoformat()}",
        )



        # 主动搜索：检测用户是否在问需要实时信息的问题

        search_triggered = _should_search(last_user_msg.content)
        # 即使主动搜索超时，仍占用本轮唯一的查询机会，不能由模型再触发一次。
        searched = search_triggered and len(_extract_search_query(last_user_msg.content)) >= 3
        search_context = (await _await_search(_proactive_search, last_user_msg.content, persona.name)
                          if searched else "")

        if search_context:

            api_messages[-1] = dict(api_messages[-1])

            api_messages[-1]["content"] += search_context



        # 智能早报：每天第一次聊天时生成

        try:

            briefing_svc = self._get_briefing(persona.name)

            if briefing_svc.should_show_briefing():

                # 获取天气

                weather = {}

                try:

                    from ..services.realtime_info import get_realtime_service

                    rt = get_realtime_service()

                    weather = rt._cache.get("weather", {})

                except Exception:

                    pass



                # 获取待跟进事项

                follow_ups = []

                try:

                    ups = episodic.get_follow_ups() if episodic else []

                    if ups:

                        follow_ups = [u.user_msg[:30] for u in ups[:2]]

                except Exception:

                    pass



                # 获取里程碑信息

                try:

                    milestone_svc = self._get_milestone_service(persona.name)

                    unlocked = len(milestone_svc.get_unlocked())

                    total = len(milestone_svc._data.get("unlocked", {}))

                except Exception:

                    unlocked, total = 0, 0



                briefing = briefing_svc.generate(

                    weather=weather,

                    follow_ups=follow_ups,

                    relationship_stage=relationship.get_stage() if relationship else "",

                    intimacy=relationship.intimacy if relationship else 0,

                    exchange_count=getattr(self, "_exchange_count", 0),

                    unlocked_milestones=unlocked,

                    total_milestones=total,

                )

                if briefing:

                    api_messages.insert(0, {"role": "system", "content": f"[每日早报]\n{briefing}"})

            briefing_svc.update_last_chat_time()

        except Exception:

            pass



        # 时空&情感注入（放在用户消息末尾，权重最高）

        api_messages[-1] = dict(api_messages[-1])

        from config.persona_language_skills import build_turn_language_hint
        intent_hint = intent_to_prompt_hint(intent_result)
        language_hint = build_turn_language_hint(
            persona.name, intent_result["intent"], last_user_msg.content
        ) if intent_hint or intent_result["intent"] == "chat" else ""
        preference_hint = ""
        if persona.name == "大肥鱼":
            from ..services.chat_preferences import casual_reply_hint

            preference_hint = casual_reply_hint(
                self.storage, persona.name, _scope, last_user_msg, intent_result["intent"],
                gentle=affect.gentle, rules=rules,
            )

        # 倾诉或贴着对方细节接话时，别让系统钟点抢走话题。
        turn_time = ""
        if intent_result["intent"] != "vent" and not preference_hint:
            turn_time = f"此刻{datetime.now().strftime('%Y年%m月%d日 %H:%M')}。"


        style_hint = (

            f"\n\n[{turn_time}你对面的情绪:{user_emotion.discrete}。你心情:{mood_engine.mood}]\n"

            + "\n".join(hint for hint in (language_hint, preference_hint, intent_hint, affect.hint) if hint)

        )

        if (policy.short and allow_style and intent_result["intent"] == "chat"
                and not preference_hint and not affect.gentle):
            style_hint += "\n[这轮闲聊可以简短些，按对方需要说完整。]"
        query = last_user_msg.content.rstrip()
        if (evidence.get("memory_ids") and not search_triggered
                and any(word in query for word in ("现在", "目前", "还记得"))
                and any(word in query for word in ("谁", "什么", "哪", "多少", "几", "还记得"))
                and intent_result["intent"] not in ("vent", "tease", "comfort")):
            style_hint += ("\n[核对近况时，用自己的口气只答问到的那件事，按本人最后确认的说。"
                           "不知道就直说。省去旧值、旁人的信息、无关细节和对他记性的评价，别猜他问过几次。]")
        api_messages[-1]["content"] += style_hint



        # 只在用户明确索取实时信息时提示AI可以搜索

        if search_triggered and not searched:

            api_messages[-1] = dict(api_messages[-1])

            api_messages[-1]["content"] += (

                "\n[如果你不确定这个问题的答案，用 [搜索:关键词] 查一下再回答。"

                "但如果你本来就知道，直接回答就行。不要为了搜索而搜索。]"

            )



        # 使用副本，不修改共享的 persona 对象（避免并发污染）

        persona_copy = copy.copy(persona)

        persona_copy.system_prompt = full_prompt
        if self._is_local:
            persona_copy.local_system_prompt = full_prompt



        # 水位闸：system prompt + 历史 + 输出预留一起算，超了整轮丢最旧的
        api_messages = self._fit_context(api_messages, full_prompt, persona_copy)



        try:

            # 生成口在 tool_reply 里：有工具走工具循环，任何异常退回纯文本。
            # 局部 import 是刻意的 —— 工具层是可选的，装不上也要能聊天。
            from .tool_reply import reply_with_tools, plain_reply
            from ..utils.text_cleaner import extract_pet_emotion

            tool_state = {"searched": True} if searched else {}
            response_text = await reply_with_tools(
                self, persona_copy, api_messages, tool_state=tool_state,
                **({"generation": _generation} if _generation is not None else {}))
            check_reply_cancelled()



            # 搜索补答会替换本轮正文和清理指标。只对最终生成结果做重复检查。
            post_trace = {"retry_count": 0}
            # 提供商可能正常结束却没有正文。只补一次纯文本，不重复执行工具或已朗读的内容。
            if not extract_pet_emotion(response_text or "")[0].strip():
                if not tool_state and not (_generation and _generation.has_spoken):
                    post_trace.update(retry_count=1, empty_retry=True)
                    retry = copy.copy(persona_copy)
                    retry.system_prompt += "\n上一条没有正文。直接回复对方最后一句，保留对方指定的格式。"
                    if self._is_local:
                        retry.local_system_prompt = retry.system_prompt
                    context = self._fit_context(api_messages, retry.system_prompt, retry)
                    response_text = await plain_reply(self, retry, context)
                    check_reply_cancelled()
                if not extract_pet_emotion(response_text or "")[0].strip():
                    raise ValueError("模型没有返回正文")

            response_text = de_ai.process(response_text, persona=persona.name, mood=mood_engine.mood, trace=post_trace)



            # 检测搜索请求

            import re as _re

            _search_match = _re.search(r'\[搜索[:：](.+?)\]', response_text)

            if _search_match and not tool_state.get("searched"):

                query = _search_match.group(1).strip()

                try:

                    from ..services.search_service import search_and_summarize

                    search_result = await _await_search(search_and_summarize, query, persona.name)

                    if search_result and "不可用" not in search_result:

                        q_words = [w for w in query.split() if len(w) >= 2]

                        relevant = any(w in search_result for w in q_words) if q_words else True

                        if relevant:

                            api_messages.append({"role": "assistant", "content": response_text})

                            api_messages.append({"role": "user",

                                "content": f"[系统搜索结果]\n{search_result}\n\n如果搜索结果和对话有关就用它回复，无关就忽略它继续聊。"})

                            response_text = await plain_reply(
                                self, persona_copy, api_messages, generation=_generation)

                            response_text = de_ai.process(response_text, persona=persona.name, mood=mood_engine.mood, trace=post_trace)

                except ReplyStreamInterrupted:
                    raise
                except Exception as e:
                    check_reply_cancelled()
                    logger.warning(f"搜索失败: {e}")



            if _search_match:
                # 无结果、补答重复标签时也不能把内部指令交给用户。
                response_text = _re.sub(r"\[搜索[:：][^\]]*\]", "", response_text).strip()
                if not response_text:
                    response_text = "这次没查到能确认的结果。"

            # 人设风格检查：只记录，不重写（2026-10-27 去脚本化）。
            try:
                from ..services.persona_checker import PersonaChecker

                check_result = PersonaChecker().check(response_text, persona.name)
                if check_result.get("issues"):
                    logger.info("人设风格提示（只记录，不重写）: issues=%s", check_result["issues"])
            except Exception:
                pass

            detector = None
            try:
                from .reply_generation import review_repetition
                detector = self._get_rep_detector((persona.name, owner))
                response_text = await review_repetition(
                    self, persona_copy, api_messages, response_text, post_trace,
                    detector=detector, user=last_user_msg.content, processor=de_ai,
                    action_threshold=policy.action_threshold,
                    mood=mood_engine.mood, generation=_generation,
                    restricted=bool(post_trace["retry_count"] or tool_state or _search_match
                                    or search_context or search_triggered
                                    or intent_result["intent"] == "correct"))
            except Exception:
                check_reply_cancelled()
                logger.warning("复读检查异常，保留首稿")

            # 保留动作描写，剥掉桌宠情绪标记再保存 —— 顺序与兜底口径都收在

            # `clean_for_storage` 里(它是**入库正文的唯一出口**)。

            # 标记剥在**入库前**: DB 被微信端读, 而那边不许碰 ⇒ 库/历史/导出/记忆

            # 全程干净, 情绪只活在 metadata 里, 微信一行都不用改。

            from ..services.sticker_service import limit_reply_stickers
            limited = limit_reply_stickers(response_text, allow_stickers,
                                            offered=sticker_candidates, persona=persona.name)
            if limited != response_text and not extract_pet_emotion(limited)[0].strip():
                return self._commit_reply(ChatMessage("assistant", "", metadata={
                    "persona": persona.name, "silence": True, "reply_evidence": evidence}))
            response_text = limited
            clean_text, pet_emotion = clean_for_storage(response_text)
            check_reply_cancelled()



            from .reply_generation import pacing_context
            pacing = pacing_context(session.messages, last_user_msg.content, intent_result["intent"])
            ai_message = ChatMessage(

                role="assistant",

                content=clean_text,

                metadata={

                    "is_game_mode": self.is_game_mode,

                    "persona": persona.name,

                    "temperature": persona.temperature,

                    "mood": mood_engine.mood,

                    "user_emotion": user_emotion.discrete,

                    # 值为 None 表示这一条没有情绪标记(照旧写入: 键恒在, 消费端

                    # 不用区分"没有键"和"没有情绪")

                    "pet_emotion": pet_emotion,
                    "gentle_reply": affect.gentle,
                    "postprocess_trace": post_trace,
                    "pacing": pacing,
                    "reply_evidence": evidence,

                }

            )

            self._commit_reply(ai_message)
            if detector is not None:
                try:
                    detector.remember(clean_text)
                except Exception:
                    logger.warning("复读历史未更新")
            self._note_sticker_usage(ai_message, persona.name)
            try:
                self._route_reply_outbound(ai_message.content or "", persona.name, pacing)
            except Exception:
                ai_message.metadata["outbound_failed"] = True
                logger.exception("回复已保存，但出站路由失败")

            # 自动生成会话标题

            try:
                self._maybe_update_session_title()
            except Exception:
                logger.exception("回复已保存，但会话标题更新失败")



            # 更新记忆 —— 三处都送 **clean_text**(不是 response_text): 记忆会被

            # 回注下一轮的 p2 段(prompt_builder 读 r['ai_msg']), 送原文等于把

            # `[情绪:x]` 这类机器标记喂回模型; 何况"记忆记的是说出口的话", 本来

            # 就该是清洗后的正文(与入库那条同一个口径)。

            try:
                self._run_post_reply_fanout(

                    persona=persona,

                    last_user_msg=last_user_msg,

                    clean_text=clean_text,

                    response_text=response_text,

                    user_emotion=user_emotion,

                    emotion_trend=emotion_trend,

                    mood_engine=mood_engine,

                    relationship=relationship,

                    episodic=episodic,

                    mem=mem,

                    _scope=_scope,
                    concern_matched=bool(concerns), post_trace=post_trace,

                )
            except Exception:
                ai_message.metadata["post_reply_failed"] = True
                logger.exception("回复已保存，但部分回复后处理失败")


            return ai_message



        except ReplyStreamInterrupted as error:
            check_reply_cancelled()
            body = de_ai.process(error.text, persona=persona.name, mood=mood_engine.mood)
            from ..services.sticker_service import strip_sticker_tags
            clean_text, pet_emotion = clean_for_storage(strip_sticker_tags(body))
            partial = ChatMessage(role="assistant", content=clean_text, metadata={
                "is_game_mode": self.is_game_mode, "persona": persona.name,
                "reply_status": "partial", "pet_emotion": pet_emotion, "reply_evidence": evidence,
            })
            self._commit_reply(partial)
            error.message = partial
            raise

        except ReplySaveError:
            raise
        except Exception as e:
            check_reply_cancelled()
            logger.error(f"AI 回复失败: {e}")

            err_msg = ChatMessage(

                role="assistant",

                content="抱歉，我暂时无法回复，请稍后再试。",

                metadata={"is_error": True}

            )

            self.current_session.add_message(err_msg)

            return err_msg



    def _estimate_interaction_quality(self, emotion, text: str) -> float:

        """估算互动质量 0.0~1.0



        高质量：用户开心、分享了信息、消息较长

        低质量：用户愤怒、敷衍、消息很短

        """

        quality = 0.5  # 基线



        # 情感影响

        if emotion.valence > 0.3:

            quality += 0.2

        elif emotion.valence < -0.3:

            quality -= 0.15



        # 消息长度影响（长消息=更多分享）

        if len(text) > 30:

            quality += 0.1

        elif len(text) < 5:

            quality -= 0.1



        # 敷衍检测

        if text.strip() in ("嗯", "哦", "好吧", "行", "嗯嗯", "哦哦"):

            quality -= 0.2



        return max(0.0, min(1.0, quality))



    def pop_pending_milestones(self) -> list:

        """取出并清空待显示的里程碑通知"""

        milestones = getattr(self, '_pending_milestones', [])

        self._pending_milestones = []

        return milestones



    def check_proactive(self) -> Optional[dict]:

        """供 main_window 定时调用，检查是否需要主动发消息



        Returns:

            None 或 {"content": str, "type": str}

        """

        if not self.current_session:

            return None

        persona_name = self.current_session.persona_id

        from ..utils.contact_ids import is_owner_contact
        if not is_owner_contact(self._current_contact_scope(persona_name), persona_name):
            return None
        proactive = self._get_proactive(persona_name)

        # 2026-10-30：主动频率跟着她的状态走。累极了就不打扰（"她都不想说话
        # 了还在准点找你"是最出戏的一类 bug），想找人时把间隔缩短。
        # 拿不到档案时 bias=0.5 → 间隔 1800 秒，与历史行为完全一致。
        gap = None
        try:
            from ..services.behavior_profile import (
                PROACTIVE_MUTE_BELOW,
                proactive_gap_seconds,
            )

            profile = self._get_behavior_profile(persona_name)
            bias = profile.proactive_bias
            if bias < PROACTIVE_MUTE_BELOW:
                return None
            gap = proactive_gap_seconds(bias, getattr(profile, "gap_base", 1800))
        except Exception:
            pass

        return proactive.check(min_gap_sec=gap)



    @bound_reply
    async def get_ai_response_events(self, is_call_mode=False, is_game_mode=None):
        """共享对话流程的输出订阅：逐句预览 + 正式结果/中断事件。"""
        from contextlib import aclosing
        from .reply_generation import reply_events
        async with aclosing(reply_events(self, is_call_mode=is_call_mode,
                                        is_game_mode=is_game_mode)) as events:
            async for event in events:
                yield event

    @bound_reply
    async def get_ai_response_stream(self, is_call_mode=True, is_game_mode=None):
        """兼容逐句接口；正式结果由 get_ai_response_events 的 completed 提供。"""
        from contextlib import aclosing
        async with aclosing(self.get_ai_response_events(
                is_call_mode=is_call_mode, is_game_mode=is_game_mode)) as events:
            async for event in events:
                if event.kind == "sentence":
                    yield event.text
                elif event.kind == "partial":
                    raise event.error
                elif event.message and (event.message.metadata or {}).get("is_error"):
                    raise RuntimeError(event.message.content)
