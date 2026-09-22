"""聊天管理器 - 每人设独立持久会话 + 情感AI引擎 + 游戏上下文注入"""



import asyncio

import os

import uuid

import copy

from typing import List, Dict, Optional, Any

from datetime import datetime

from ..utils.text_cleaner import clean_for_storage

from ..models.chat_message import ChatMessage, ChatSession

from .api_client import APIClient

from ..services.storage_service import StorageService

from ..services.summary_service import SummaryService

from ..utils.logger import get_logger



logger = get_logger(__name__)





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





class ChatManager:

    """聊天管理器



    - 每个人设拥有独立的会话，自动从 SQLite 加载/保存

    - 切换人设时自动保存当前会话并加载目标人设的历史

    - 所有消息实时写入数据库，重启后记忆不丢失

    - 游戏模式：每次 AI 回复前注入游戏画面上下文 + 队友发言

    """



    def __init__(self, api_client: APIClient, persona_manager, config_manager=None):

        self.api_client = api_client

        self.persona_manager = persona_manager

        self.storage = StorageService()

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

        self._relationship_stages = {} # 每人设独立关系

        self._episodic_memories = {}   # 每人设独立情景记忆

        self._proactive_systems = {}   # 每人设独立主动系统

        self._de_ai_processor = None

        self._user_profiles = {}       # 每人设独立用户画像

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

        self._emotion_anchors = {}    # 每人设独立情感锚点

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



    def _get_memory(self):

        """懒加载记忆服务（延迟导入避免打包问题）"""

        try:

            from ..services.memory_service import MemoryService

            if not hasattr(self, '_mem'):

                self._mem = MemoryService()

            return self._mem

        except Exception:

            return None



    @property

    def _is_local(self) -> bool:

        """当前是否使用本地模型"""

        return self._get_config().config.default_provider == "local"



    def _get_config(self):

        """缓存 ConfigManager，避免每次调用都从磁盘解析 JSON"""

        if self._cfg is None:

            from ..models.config import ConfigManager

            self._cfg = ConfigManager()

        return self._cfg



    # ---------------------------------------------------------

    # 情感AI引擎懒加载

    # ---------------------------------------------------------



    def _get_emotion_analyzer(self):

        if self._emotion_analyzer is None:

            from ..services.emotion_analyzer import EmotionAnalyzer

            self._emotion_analyzer = EmotionAnalyzer()

        return self._emotion_analyzer



    def _get_emotion_tracker(self, persona: str):

        if persona not in self._emotion_trackers:

            from ..services.emotion_tracker import EmotionTracker

            self._emotion_trackers[persona] = EmotionTracker()

        return self._emotion_trackers[persona]



    def _get_mood_engine(self, persona: str):

        if persona not in self._mood_engines:

            from ..services.mood_engine import MoodEngine

            self._mood_engines[persona] = MoodEngine(persona)

        return self._mood_engines[persona]



    def _get_relationship(self, persona: str):

        if persona not in self._relationship_stages:

            from ..services.relationship_stage import RelationshipStage

            self._relationship_stages[persona] = RelationshipStage(persona)

        return self._relationship_stages[persona]



    def _get_episodic(self, persona: str):

        if persona not in self._episodic_memories:

            from ..services.episodic_memory import EpisodicMemory

            self._episodic_memories[persona] = EpisodicMemory(persona)

        return self._episodic_memories[persona]



    def _get_proactive(self, persona: str):

        if persona not in self._proactive_systems:

            from ..services.proactive_system import ProactiveSystem

            mood = self._get_mood_engine(persona)

            episodic = self._get_episodic(persona)

            self._proactive_systems[persona] = ProactiveSystem(
                persona, mood, episodic,
                screen_service=self.screen_service if self.init_screen_service() else None)

        return self._proactive_systems[persona]



    def _get_user_profile(self, persona: str):

        if persona not in self._user_profiles:

            from ..services.user_profile import UserProfile

            self._user_profiles[persona] = UserProfile(persona)

        return self._user_profiles[persona]



    def _get_core_memory(self, persona: str):

        if persona not in self._core_memories:

            from ..services.core_memory import CoreMemoryBlocks

            self._core_memories[persona] = CoreMemoryBlocks(persona)

        return self._core_memories[persona]



    def _get_life_sim(self, persona: str):

        if persona not in self._life_sims:

            from ..services.life_simulator import LifeSimulator

            self._life_sims[persona] = LifeSimulator(persona)

        return self._life_sims[persona]



    def _get_insights_text(self, persona: str) -> str:

        """反思洞察注入文本（批次 8A）—— 救活 add_ai_insight 死存储。

        只取新鲜洞察（21 天内, cap 4, 见 get_recent_insights）；异常静默空串。

        """

        try:

            mem = self._get_memory()

            if not mem:

                return ""

            items = mem.get_recent_insights(persona)

            if not items:

                return ""

            lines = [f"- {i.get('text', '')}" for i in items if i.get("text")]

            if not lines:

                return ""

            return ("## 你最近的自我观察（之前反思时沉淀的，供参考不必复述）"
                    + "\n" + "\n".join(lines))

        except Exception:

            return ""



    def _get_quality_scorer(self, persona: str):

        if persona not in self._quality_scorers:

            from ..services.quality_scorer import QualityScorer

            self._quality_scorers[persona] = QualityScorer(persona)

        return self._quality_scorers[persona]



    def _get_topic_chain(self, persona: str):

        if persona not in self._topic_chains:

            from ..services.topic_chain import TopicChain

            self._topic_chains[persona] = TopicChain(persona)

        return self._topic_chains[persona]



    def _get_dashboard(self, persona: str):

        if persona not in self._dashboards:

            from ..services.emotion_dashboard import EmotionDashboard

            self._dashboards[persona] = EmotionDashboard(persona)

        return self._dashboards[persona]



    def _get_milestone_service(self, persona: str):

        if persona not in self._milestones:

            from ..services.milestone_service import MilestoneService

            self._milestones[persona] = MilestoneService(persona)

        return self._milestones[persona]



    def _get_rep_detector(self, persona: str):

        if persona not in self._rep_detectors:

            from ..services.repetition_detector import RepetitionDetector

            self._rep_detectors[persona] = RepetitionDetector()

        return self._rep_detectors[persona]



    def _get_briefing(self, persona: str):

        if persona not in self._briefings:

            from ..services.daily_briefing import DailyBriefing

            self._briefings[persona] = DailyBriefing(persona)

        return self._briefings[persona]



    def _get_correction_learner(self, persona: str):

        if persona not in self._correction_learners:

            from ..services.correction_learner import CorrectionLearner

            self._correction_learners[persona] = CorrectionLearner(persona)

        return self._correction_learners[persona]



    def _get_rhythm_analyzer(self, persona: str):

        if persona not in self._rhythm_analyzers:

            from ..services.rhythm_analyzer import RhythmAnalyzer

            self._rhythm_analyzers[persona] = RhythmAnalyzer(persona)

        return self._rhythm_analyzers[persona]



    def _get_emotion_anchor(self, persona: str):

        if persona not in self._emotion_anchors:

            from ..services.emotion_anchor import EmotionAnchor

            self._emotion_anchors[persona] = EmotionAnchor(persona)

        return self._emotion_anchors[persona]



    def _get_persona_evolution(self, persona: str):

        if persona not in self._persona_evolutions:

            from ..services.persona_evolution import PersonaEvolution

            self._persona_evolutions[persona] = PersonaEvolution(persona)

        return self._persona_evolutions[persona]



    def _get_personality_core(self, persona: str):

        if persona not in self._personality_cores:

            from ..services.personality_core import PersonalityCore

            relationship = self._get_relationship(persona)

            self._personality_cores[persona] = PersonalityCore(persona, relationship)

        return self._personality_cores[persona]



    def _get_conversation_mode(self, persona: str):

        if persona not in self._conv_modes:

            from ..services.conversation_mode import ConversationModeManager

            self._conv_modes[persona] = ConversationModeManager(persona)

        return self._conv_modes[persona]



    def _get_inner_monologue(self):

        if self._inner_monologue is None:

            from ..services.inner_monologue import InnerMonologueGenerator

            self._inner_monologue = InnerMonologueGenerator()

        return self._inner_monologue



    def _get_de_ai_processor(self):

        if self._de_ai_processor is None:

            from ..services.de_ai_processor import DeAIPostProcessor

            self._de_ai_processor = DeAIPostProcessor()

        return self._de_ai_processor



    # ---------------------------------------------------------

    # 人设切换与会话管理

    # ---------------------------------------------------------



    def switch_persona(self, persona_name: str) -> ChatSession:

        """切换到指定人设的会话（保存当前→加载/创建目标）"""

        if self.current_session:

            self.storage.save_session(self.current_session)

            self._auto_backup_if_needed()



        session = self.storage.load_latest_session_by_persona(persona_name)



        if session:

            logger.info(f"已加载人设「{persona_name}」的会话，共 {len(session.messages)} 条消息")

        else:

            session = self._build_session(persona_name)

            self.storage.save_session(session)

            logger.info(f"为人设「{persona_name}」创建新会话")



        self.current_session = session

        return session



    def _auto_backup_if_needed(self):

        if not hasattr(self, '_exchange_count'):

            self._exchange_count = 0

        self._exchange_count += 1

        if self._exchange_count % 50 == 0:

            try:

                result = self.storage.auto_backup_all()

                logger.info(f"已自动备份 {result['saved']} 个会话")

            except Exception:

                pass

            # 记忆巩固：每50轮合并相似记忆 + 清理低价值记忆

            if self.current_session:

                try:

                    from ..services.memory_consolidator import MemoryConsolidator

                    consolidator = MemoryConsolidator()

                    report = consolidator.consolidate(

                        self.current_session.persona_id, self.storage

                    )

                    if report.get("merged") or report.get("pruned"):

                        logger.info(f"记忆巩固完成: 合并{report['merged']}对, 清理{report['pruned']}条")

                except Exception:

                    pass



    def backup_now(self):

        try:

            result = self.storage.auto_backup_all()

            logger.info(f"备份完成: {result['saved']} 个会话 → {result['dir']}")

            return result

        except Exception as e:

            logger.warning(f"备份失败: {e}")

            return {"saved": 0, "size": 0, "dir": ""}



    def ensure_initial_session(self):

        if self.current_session:

            return

        from ..models.config import ConfigManager

        cfg = self._get_config()



        persona_name = cfg.config.last_persona or cfg.config.default_persona

        available = self.persona_manager.get_persona_names()

        if persona_name not in available and available:

            persona_name = available[0]



        # 统一使用 switch_persona 加载（按消息数加载最新会话）

        # 确保 PC 端和微信端加载的是同一个会话

        self.switch_persona(persona_name)



    def new_session_for_current_persona(self, title: str = None) -> ChatSession:

        if not self.current_session:

            return self.switch_persona(

                self.persona_manager.get_persona_names()[0]

            )

        persona = self.current_session.persona_id

        self.storage.save_session(self.current_session)

        session = self._build_session(persona, title or f"与{persona}的对话")

        self.storage.save_session(session)

        self.current_session = session

        return session



    def _build_session(self, persona_name: str, title: str = None) -> ChatSession:

        if not title:

            title = f"与{persona_name}的对话"

        session_id = str(uuid.uuid4())

        return ChatSession(

            id=session_id,

            title=title,

            persona_id=persona_name,

        )



    def _maybe_update_session_title(self):

        """第一条AI回复后自动生成会话标题（取用户第一条消息前20字）"""

        if not self.current_session:

            return

        # 只在标题还是默认值时更新

        if not self.current_session.title.startswith("与"):

            return

        for msg in self.current_session.messages:

            if msg.role == "user" and msg.content.strip():

                text = msg.content.strip()

                # 取前20字作为标题，去掉换行

                title = text.replace("\n", " ").replace("\r", "")[:20]

                if len(text) > 20:

                    title += "…"

                self.current_session.title = title

                self.storage.save_session(self.current_session)

                break



    # ---------------------------------------------------------

    # 消息操作（实时存库）

    # ---------------------------------------------------------



    def add_user_message(self, content: str) -> Optional[ChatMessage]:

        self._ensure_session()

        message = ChatMessage(

            role="user",

            content=content,

            metadata={"is_game_mode": self.is_game_mode}

        )

        self.current_session.add_message(message)

        self.storage.add_message(self.current_session.id, message)

        # 立即保存会话，确保 PC/微信双向同步

        self.storage.save_session(self.current_session)

        return message



    async def get_ai_response(self) -> Optional[ChatMessage]:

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



        from ..models.config import ConfigManager

        cfg = self._get_config()

        # 优先使用摘要：如果已有摘要，只发摘要 + 最近消息；否则发最近 N 条

        api_messages = SummaryService.build_messages_with_summary(self.current_session)

        if api_messages:

            # 有摘要时，recent 取对应的原始消息

            summary_offset = self.current_session.metadata.get("summary_offset", 0) if self.current_session.metadata else 0

            recent = self.current_session.messages[summary_offset:]

        else:

            # 降级：没有摘要时用旧逻辑

            max_history = min(cfg.config.max_history // 2, 100) or 10

            recent = self.current_session.get_last_n_messages(max_history * 2)

            api_messages = [msg.to_api_format() for msg in recent]

        # 清理旧消息中的动作描述（不污染AI上下文）

        for m in api_messages:

            if m["role"] == "assistant":

                m["content"] = self._humanize_response(m["content"])



        # ── 情感分析（V3）──

        analyzer = self._get_emotion_analyzer()

        history_dicts = [{"role": m.role, "content": m.content} for m in recent]

        user_emotion = analyzer.analyze(last_user_msg.content, history_dicts)



        tracker = self._get_emotion_tracker(persona.name)

        emotion_trend = tracker.update(user_emotion)



        mood_engine = self._get_mood_engine(persona.name)

        relationship = self._get_relationship(persona.name)

        episodic = self._get_episodic(persona.name)

        de_ai = self._get_de_ai_processor()



        # 从寂寞中恢复（用户回来了）

        if mood_engine.mood == "lonely":

            mood_engine.recover_from_loneliness()



        # 更新用户画像

        user_profile = self._get_user_profile(persona.name)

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



        # 情感锚点

        anchor_svc = self._get_emotion_anchor(persona.name)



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

        conv_mode = conv_mode_mgr.update(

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



        # 沉默决策（现在由人格核心的驱动力参与决策）

        proactive = self._get_proactive(persona.name)

        if not proactive.should_reply(last_user_msg.content, mood_engine.mood):

            # 不回复——但仍然记录情感和记忆

            silence_msg = ChatMessage(

                role="assistant",

                content="[已读不回]",

                metadata={"is_game_mode": self.is_game_mode, "persona": persona.name, "silence": True}

            )

            self.current_session.add_message(silence_msg)

            self.storage.add_message(self.current_session.id, silence_msg)

            mem = self._get_memory()

            if mem:

                try:

                    mem.record_exchange(persona.name, last_user_msg.content, "[沉默]")

                except Exception:

                    pass

            return silence_msg



        mem = self._get_memory()

        full_prompt = self._build_full_system_prompt(

            persona.get_system_prompt(is_local=self._is_local),

            mem, persona.name,

            is_call_mode=False, is_local=self._is_local,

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

            conversation_mode=mode_modifier,

        )



        # 主动搜索：检测用户是否在问需要实时信息的问题

        search_context = _proactive_search(last_user_msg.content, persona.name)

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

        now = datetime.now().strftime("%Y年%m月%d日 %H:%M")



        # 意图识别

        from ..services.intent_engine import detect_intent, intent_to_prompt_hint

        intent_result = detect_intent(last_user_msg.content, history_dicts)

        intent_hint = intent_to_prompt_hint(intent_result)



        style_hint = (

            f"\n\n[此刻{now}。你对面的情绪:{user_emotion.discrete}。你心情:{mood_engine.mood}]\n"

            f"{intent_hint}"

        )

        api_messages[-1]["content"] += style_hint



        # 只在用户明确索取实时信息时提示AI可以搜索

        search_triggered = _should_search(last_user_msg.content)

        if search_triggered:

            api_messages[-1] = dict(api_messages[-1])

            api_messages[-1]["content"] += (

                "\n[如果你不确定这个问题的答案，用 [搜索:关键词] 查一下再回答。"

                "但如果你本来就知道，直接回答就行。不要为了搜索而搜索。]"

            )



        # 使用副本，不修改共享的 persona 对象（避免并发污染）

        persona_copy = copy.copy(persona)

        persona_copy.system_prompt = full_prompt



        try:

            response_text = await self.api_client.chat(

                messages=api_messages,

                persona=persona_copy,

                is_game_mode=self.is_game_mode

            )



            # 后处理：去AI味V2

            response_text = de_ai.process(response_text, persona=persona.name, mood=mood_engine.mood)



            # 人设一致性检测：关键词检查 + 维度漂移检测

            try:

                from ..services.persona_checker import PersonaChecker

                from ..services.persona_drift_detector import PersonaDriftDetector

                from ..services.persona_self_check import PersonaSelfCheck



                checker = PersonaChecker()

                # 先跑快速关键词检查

                check_result = checker.check(response_text, persona.name)



                # 再跑维度漂移检测（比关键词检测更细粒度）

                drift = PersonaDriftDetector.check(response_text, persona.name)



                should_retry = check_result["should_retry"] or drift.should_retry



                if should_retry:

                    reason = drift.correction_hint if drift.drift_score > check_result.get("score", 1) else str(check_result.get("issues", ""))

                    logger.info(f"人设出戏(drift={drift.drift_score:.2f})，自动重试: {drift.drift_details}")



                    # 将修正提示注入到重试的prompt中

                    retry_messages = list(api_messages)

                    retry_messages.append({"role": "assistant", "content": response_text})

                    retry_messages.append({"role": "user",

                        "content": f"[系统提示: {reason}]"})

                    retry_persona = copy.copy(persona_copy)

                    retry_persona.system_prompt = full_prompt + f"\n\n[注意: {reason}]"



                    retry_response = await self.api_client.chat(

                        messages=retry_messages,

                        persona=retry_persona,

                        is_game_mode=self.is_game_mode

                    )

                    retry_response = de_ai.process(retry_response, persona=persona.name, mood=mood_engine.mood)

                    retry_drift = PersonaDriftDetector.check(retry_response, persona.name)

                    if retry_drift.drift_score < drift.drift_score:

                        response_text = retry_response



                # PCL自检（每5轮一次，仅在关系>=friend时）

                exchange_count = getattr(self, '_exchange_count', 0)

                if PersonaSelfCheck.should_check(exchange_count,

                                                  relationship.get_stage() if relationship else "stranger"):

                    pcl_result = await PersonaSelfCheck.check(

                        response_text, persona.name,

                        persona.system_prompt[:500] if persona.system_prompt else persona.name,

                        self.api_client

                    )

                    if pcl_result and pcl_result.get("score", 5) < 4:

                        logger.info(f"PCL自检分数低({pcl_result['score']}/5)，重试")

                        retry_msgs = list(api_messages)

                        retry_msgs.append({"role": "assistant", "content": response_text})

                        retry_msgs.append({"role": "user",

                            "content": f"[系统提示: 你的回复不太像{persona.name}。{pcl_result.get('issues', '')}。重新用{persona.name}的风格回答。]"})

                        try:

                            pcl_retry = await self.api_client.chat(

                                messages=retry_msgs,

                                persona=persona_copy,

                                is_game_mode=self.is_game_mode

                            )

                            response_text = de_ai.process(pcl_retry, persona=persona.name, mood=mood_engine.mood)

                        except Exception:

                            pass

            except Exception:

                pass  # 检测失败不影响正常流程



            # 反重复检测：如果回复太像之前的，换一种说法重试

            try:

                rep_detector = self._get_rep_detector(persona.name)

                rep_result = rep_detector.check(response_text)

                if rep_result["is_repetitive"] and rep_result["suggestion"]:

                    logger.info(f"检测到重复回复: {rep_result['pattern']}，重试")

                    # 在消息末尾加提示

                    retry_msgs = list(api_messages)

                    retry_msgs.append({"role": "assistant", "content": response_text})

                    retry_msgs.append({"role": "user", "content":

                        f"[系统提示: 你刚才的回复和之前太像了。{rep_result['suggestion']}。换一种完全不同的表达方式重新回答。]"})

                    retry_response = await self.api_client.chat(

                        messages=retry_msgs,

                        persona=persona_copy,

                        is_game_mode=self.is_game_mode

                    )

                    retry_response = de_ai.process(retry_response, persona=persona.name, mood=mood_engine.mood)

                    # 用重试的版本

                    response_text = retry_response

            except Exception:

                pass



            # 检测搜索请求

            import re as _re

            _search_match = _re.search(r'\[搜索[:：](.+?)\]', response_text)

            if _search_match:

                query = _search_match.group(1).strip()

                try:

                    from ..services.search_service import search_and_summarize

                    search_result = search_and_summarize(query, persona.name)

                    if search_result and "不可用" not in search_result:

                        q_words = [w for w in query.split() if len(w) >= 2]

                        relevant = any(w in search_result for w in q_words) if q_words else True

                        if relevant:

                            api_messages.append({"role": "assistant", "content": response_text})

                            api_messages.append({"role": "user",

                                "content": f"[系统搜索结果]\n{search_result}\n\n如果搜索结果和对话有关就用它回复，无关就忽略它继续聊。"})

                            response_text = await self.api_client.chat(

                                messages=api_messages,

                                persona=persona_copy,

                                is_game_mode=self.is_game_mode

                            )

                            response_text = de_ai.process(response_text, persona=persona.name, mood=mood_engine.mood)

                except Exception as e:

                    logger.warning(f"搜索失败: {e}")



            # 去掉动作描写 + 剥掉桌宠情绪标记再保存 —— 顺序与兜底口径都收在

            # `clean_for_storage` 里(它是**入库正文的唯一出口**)。

            # 标记剥在**入库前**: DB 被微信端读, 而那边不许碰 ⇒ 库/历史/导出/记忆

            # 全程干净, 情绪只活在 metadata 里, 微信一行都不用改。

            clean_text, pet_emotion = clean_for_storage(response_text)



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

                }

            )

            self.current_session.add_message(ai_message)

            self.storage.add_message(self.current_session.id, ai_message)

            # 立即保存会话，确保 PC/微信双向同步

            self.storage.save_session(self.current_session)



            # 自动生成会话标题

            self._maybe_update_session_title()



            # 更新记忆 —— 三处都送 **clean_text**(不是 response_text): 记忆会被

            # 回注下一轮的 p2 段(prompt_builder 读 r['ai_msg']), 送原文等于把

            # `[情绪:x]` 这类机器标记喂回模型; 何况"记忆记的是说出口的话", 本来

            # 就该是清洗后的正文(与入库那条同一个口径)。

            if mem:

                try:

                    mem.record_exchange(persona.name, last_user_msg.content, clean_text, user_emotion)

                except Exception:

                    pass



            # 情景记忆编码

            try:

                exchange_count = getattr(self, '_exchange_count', 0) + 1

                self._exchange_count = exchange_count

                episodic.try_encode(last_user_msg.content, clean_text, user_emotion,

                                    {"exchange_count": exchange_count})

            except Exception:

                pass



            # 保存到记忆数据库（关键词 + 分类索引）

            try:

                from ..services.keyword_extractor import extract_keywords, determine_category

                kw_result = extract_keywords(last_user_msg.content)

                significance = episodic._calculate_significance(

                    last_user_msg.content, clean_text, user_emotion

                ) if episodic else 0.5

                category = determine_category(

                    kw_result.get("entities", {}),

                    set(kw_result.get("topics", [])),

                )

                self.storage.save_memory(

                    persona_id=persona.name,

                    user_msg=last_user_msg.content,

                    ai_msg=clean_text,

                    keywords=kw_result["keywords"],

                    topics=kw_result.get("topics", []),

                    category=category,

                    emotion=user_emotion.discrete,

                    significance=significance,

                    session_id=self.current_session.id,

                    entities=kw_result.get("entities", {}),

                )

            except Exception:

                pass



            # 关系成长

            try:

                old_stage = relationship.get_stage() if relationship else "stranger"

                relationship.add_intimacy(0.3 + min(len(last_user_msg.content) / 500, 0.5))

                relationship.decay_novelty()

                new_stage = relationship.get_stage() if relationship else "stranger"

                # 记录阶段变化

                if old_stage != new_stage:

                    evolution = self._get_persona_evolution(persona.name)

                    evolution.record_stage_change(old_stage, new_stage)

            except Exception:

                pass



            # 里程碑检查

            try:

                milestone_svc = self._get_milestone_service(persona.name)

                new_milestones = milestone_svc.check(

                    exchange_count=exchange_count,

                    current_stage=relationship.get_stage() if relationship else "stranger",

                )

                if new_milestones:

                    for ms in new_milestones:

                        logger.info(f"🏆 里程碑解锁: {ms['icon']} {ms['name']} - {ms['desc']}")

                    # 存储待显示的里程碑通知

                    if not hasattr(self, '_pending_milestones'):

                        self._pending_milestones = []

                    self._pending_milestones.extend(new_milestones)

            except Exception:

                pass



            # 对话质量评分（异步，不阻塞）

            try:

                scorer = self._get_quality_scorer(persona.name)

                quality_result = scorer.score_exchange(

                    user_msg=last_user_msg.content,

                    ai_msg=clean_text,

                    user_emotion=user_emotion.discrete,

                    ai_mood=mood_engine.mood,

                )

            except Exception:

                quality_result = {"overall": 0}



            # 情感仪表盘记录

            try:

                dashboard = self._get_dashboard(persona.name)

                dashboard.record_exchange(

                    user_emotion=user_emotion.discrete,

                    ai_mood=mood_engine.mood,

                    intimacy=relationship.intimacy if relationship else 0,

                    trust=relationship.trust if relationship else 0,

                    quality_score=quality_result.get("overall", 0),

                )

            except Exception:

                pass



            # 情感锚点创建（高强度情感时刻）

            try:

                anchor_svc.check_and_create(

                    user_msg=last_user_msg.content,

                    ai_msg=clean_text,

                    emotion_valence=user_emotion.valence,

                    emotion_intensity=user_emotion.intensity,

                    emotion_discrete=user_emotion.discrete,

                    turning_point=emotion_trend.turning_point if emotion_trend else None,

                )

            except Exception:

                pass



            # 人格进化记录

            try:

                evolution = self._get_persona_evolution(persona.name)

                # 分类互动类型

                if len(clean_text) > 100:

                    evolution.record_interaction("long")

                elif len(clean_text) < 10:

                    evolution.record_interaction("short")

                if any(w in clean_text for w in ["啧", "切", "哈", "你才", "滚"]):

                    evolution.record_interaction("snark")

                if any(w in clean_text for w in ["注意", "小心", "别太累", "早点睡"]):

                    evolution.record_interaction("care")

                if any(w in clean_text for w in ["我也是", "我也", "说实话", "其实我"]):

                    evolution.record_interaction("share")

                if any(w in clean_text for w in ["抱抱", "心疼", "会好的", "别难过"]):

                    evolution.record_interaction("comfort")

            except Exception:

                pass



            # 每10轮对话触发AI记忆总结 + 每20轮触发自我反思

            if exchange_count % 10 == 0:

                self._spawn(self._ai_summarize_memories(persona.name))

            if exchange_count % 20 == 0:

                self._spawn(self._ai_self_reflection(persona.name, response_text))



            # 对话摘要：当未摘要消息数超过阈值时，异步压缩旧消息

            if SummaryService.should_summarize(self.current_session):

                self._spawn(self._summarize_conversation(persona.name))



            # 每50轮对话触发记忆衰减

            if exchange_count % 50 == 0:

                try:

                    self.storage.decay_memories(persona.name)

                except Exception:

                    pass



            # 语义证据累积（批次 8B）: 每50轮, 规则式合并的语义补漏

            # （BGE-M3 找漏网相似对 + LLM 判重 → evidence 累积 + 低 sig 软退役;

            #   开关 PURESIS_CONSOLIDATE_SEM; embedding/LLM 失败静默返回 0）

            if (exchange_count % 50 == 0

                    and os.environ.get("PURESIS_CONSOLIDATE_SEM", "1") == "1"

                    and not self._is_local):

                from ..services.memory_consolidator import MemoryConsolidator

                _consolidator = MemoryConsolidator()

                self._spawn(_consolidator.upgrade_semantic_evidence(

                    persona.name, self.storage, self.api_client, self.persona_manager,

                ))



            # 事实抽取（批次 3, ADD-only）: 每轮后台蒸馏原子事实（仅 API 提供商;

            # 本地队列串行会拖慢下一轮回复 —— 登记边界）。失败静默, 原有整对保存不动。

            if (os.environ.get("PURESIS_FACT_EXTRACT", "1") == "1"

                    and not self._is_local):

                from ..services import fact_extractor

                seen_fps = getattr(self, "_fact_fingerprints", None)

                if seen_fps is None:

                    seen_fps = set()

                    self._fact_fingerprints = seen_fps

                self._spawn(

                    fact_extractor.maybe_extract_and_save(

                        self.api_client, self.persona_manager, persona.name,

                        last_user_msg.content, clean_text, self.storage,

                        seen=seen_fps,

                    ))



            # 自编辑 core memory（批次 5, MemGPT 式）: 每 5 轮后台维护认知块

            # （冷却在 maybe_apply_edits 内; 仅 API 提供商同 fact_extractor; 失败静默）

            if (os.environ.get("PURESIS_CORE_EDIT", "1") == "1"

                    and not self._is_local):

                from ..services import core_memory

                self._spawn(

                    core_memory.maybe_apply_edits(

                        self.api_client, self.persona_manager, persona.name,

                        last_user_msg.content, clean_text, exchange_count,

                    ))



            # 生活模拟（批次 6, B 方案）: 空闲 ≥4h 懒触发, 后台生成她的生活片段

            # （冷却在 maybe_simulate 内; mood 作输入影响语气; 失败静默）

            if (os.environ.get("PURESIS_LIFE_SIM", "1") == "1"

                    and not self._is_local):

                from ..services import life_simulator

                self._spawn(

                    life_simulator.maybe_simulate(

                        self.api_client, self.persona_manager, persona.name,

                        mood_desc=str(mood_engine.mood),

                        recent_dialog=last_user_msg.content,

                    ))



            return ai_message



        except Exception as e:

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

        proactive = self._get_proactive(persona_name)

        return proactive.check()



    async def get_ai_response_stream(self, is_call_mode: bool = True, is_game_mode: bool = None):

        """流式获取 AI 回复——逐句 yield，用于通话模式即时 TTS



        ⚠️ **已知边界(F6)**: 落库/落记忆的那一份走 `clean_for_storage`(与主路径同一个

        出口), 但 **yield 出去的句子不保证干净** —— yield 的粒度是**句**, 而

        `[情绪:开心]` 是整段回复的尾巴, 边流边剥就得猜"这个 `[` 是标记还是正文"。

        所以通话模式的 TTS 可能把标记念出来。要收口只能在"标记不可能跨句"这个前提下

        做, 而那是个会随模型输出漂移的假设, 本批不动。



        ⚠️ 本函数**当前零调用者**(全仓 grep `get_ai_response_stream` 只有这一处定义)。

        下面这版清洗是为"以后接上不会漏标记"设的, 不是修一个现网症状 —— 别把这次改动

        当成"通话模式已验收"。

        """

        if not self.current_session or not self.current_session.messages:

            return



        last_user_msg = None

        for msg in reversed(self.current_session.messages):

            if msg.role == "user":

                last_user_msg = msg

                break

        if not last_user_msg:

            return



        persona = self.persona_manager.get_persona(self.current_session.persona_id)

        if not persona:

            return



        from ..models.config import ConfigManager

        cfg = self._get_config()

        # 优先使用摘要

        api_messages = SummaryService.build_messages_with_summary(self.current_session)

        if not api_messages:

            max_history = min(cfg.config.max_history // 2, 100) or 10

            recent = self.current_session.get_last_n_messages(max_history * 2)

            api_messages = [msg.to_api_format() for msg in recent]

        else:

            recent = self.current_session.messages[-(len(api_messages)):]



        mem = self._get_memory()



        # 情感上下文（流式模式也注入）

        analyzer = self._get_emotion_analyzer()

        history_dicts = [{"role": m.role, "content": m.content} for m in recent]

        user_emotion = analyzer.analyze(last_user_msg.content, history_dicts)

        tracker = self._get_emotion_tracker(persona.name)

        emotion_trend = tracker.update(user_emotion)

        mood_engine = self._get_mood_engine(persona.name)

        relationship = self._get_relationship(persona.name)

        episodic = self._get_episodic(persona.name)



        # 人格核心（同样用于流式模式）

        mood_engine.update(user_emotion, 0.5)

        personality_core = self._get_personality_core(persona.name)

        drive_behavior = personality_core.update(

            user_emotion, mood_engine.mood, 0.5,

            relationship_stage=relationship.get_stage() if relationship else "stranger",

            intimacy=relationship.intimacy if relationship else 0,

            trust=relationship.trust if relationship else 0,

            chemistry=relationship.chemistry if relationship else 0,

        )



        full_prompt = self._build_full_system_prompt(

            persona.get_system_prompt(is_local=self._is_local), mem, persona.name,

            is_call_mode=is_call_mode, is_local=self._is_local,

            emotion_state=user_emotion, emotion_trend=emotion_trend,

            mood_engine=mood_engine, relationship=relationship, episodic=episodic,

            personality_core=personality_core, drive_behavior=drive_behavior,

        )



        import copy

        persona_copy = copy.copy(persona)

        persona_copy.system_prompt = full_prompt



        full_text = ""

        try:

            async for sentence in self.api_client.chat_stream(

                messages=api_messages,

                persona=persona_copy,

                is_game_mode=self.is_game_mode if is_game_mode is None else is_game_mode,

                is_call_mode=True

            ):

                # 通话模式下也过滤动作描述（只保留情绪标签）

                import re as _re2

                clean = _re2.sub(r'（[^）]{1,15}）', '', sentence).strip()

                content = clean or sentence

                full_text += content

                yield content



            clean_text, _pet_emotion = clean_for_storage(full_text)



            ai_message = ChatMessage(

                role="assistant",

                content=clean_text,

                metadata={

                    "is_game_mode": self.is_game_mode,

                    "persona": persona.name,

                    "temperature": persona.temperature,

                }

            )

            self.current_session.add_message(ai_message)

            self.storage.add_message(self.current_session.id, ai_message)



            if mem:

                try:

                    mem.record_exchange(persona.name, last_user_msg.content, clean_text)

                except Exception:

                    pass



        except Exception as e:

            logger.error(f"流式 AI 回复失败: {e}")

            if full_text.strip():

                clean_text, _pet_emotion = clean_for_storage(full_text)

                ai_message = ChatMessage(

                    role="assistant",

                    content=clean_text,

                    metadata={"is_game_mode": self.is_game_mode, "persona": persona.name}

                )

                self.current_session.add_message(ai_message)

                self.storage.add_message(self.current_session.id, ai_message)

                yield full_text.strip()

            raise



    # ---------------------------------------------------------

    # 系统提示构建（记忆 + 游戏上下文）

    # ---------------------------------------------------------



    def _build_full_system_prompt(self, base_prompt: str, mem, persona_name: str,

                                   is_call_mode: bool = False, is_local: bool = False,

                                   emotion_state=None, emotion_trend=None,

                                   mood_engine=None, relationship=None,

                                   episodic=None, recalled_memory=None,

                                   user_query: str = None,

                                   personality_core=None, drive_behavior: dict = None,

                                   inner_thought: str = None, conversation_mode: str = None) -> str:

        """委托给 PromptBuilder 构建系统提示"""

        from .prompt_builder import PromptBuilder



        game_ctx = self._build_game_context() if self.is_game_mode else None

        last_time = None

        if self.current_session and self.current_session.messages:

            last_time = self.current_session.updated_at



        return PromptBuilder.build(

            base_prompt=base_prompt,

            persona_name=persona_name,

            is_call_mode=is_call_mode,

            mood_engine=mood_engine,

            relationship=relationship,

            emotion_trend=emotion_trend,

            episodic=episodic,

            recalled_memory=recalled_memory,

            mem=mem,

            game_context=game_ctx,

            last_message_time=last_time,

            user_query=user_query,

            storage=self.storage,

            user_profile=self._get_user_profile(persona_name),

            core_memory_text=self._get_core_memory(persona_name).get_blocks_text(),

            life_text=self._get_life_sim(persona_name).get_life_text(),

            insights_text=self._get_insights_text(persona_name),

            topic_chain=self._get_topic_chain(persona_name),

            correction_learner=self._get_correction_learner(persona_name),

            rhythm_analyzer=self._get_rhythm_analyzer(persona_name),

            emotion_anchor=self._get_emotion_anchor(persona_name),

            personality_core=personality_core,

            drive_behavior=drive_behavior,

            inner_thought=inner_thought,

            conversation_mode=conversation_mode,

        )



    def _build_game_context(self) -> str:

        """构建游戏实时上下文字符串，使用 game_service 的场景分类"""

        # 获取屏幕关键字

        screen_keywords = []

        if self.screen_service:

            try:

                stats = self.screen_service.get_game_stats()

                screen_keywords = stats.get("matched_keywords", [])

            except Exception:

                pass



        # OCR 原文摘要（批次 10）—— 词表覆盖外的画面文字透传

        ocr_digest = ""

        vision = ""

        if self.screen_service:

            try:

                ocr_digest = self.screen_service.get_ocr_digest()

                vision = getattr(self.screen_service, 'last_vision_description', '')

            except Exception:

                pass



        # 获取队友发言

        teammate_speeches = list(self._teammate_speech_buffer)



        # 获取当前游戏名

        cfg = self._get_config()

        game_name = cfg.config.game_name

        if self.screen_service:

            try:

                if self.screen_service.current_game == "deltaforce_beacon":

                    game_name = cfg.config.game_name

                elif self.screen_service.current_game not in ("unknown", "deltaforce_beacon"):

                    game_name = self.screen_service.current_game

            except Exception:

                pass



        # 基础上下文兜底（批次 10 体检修复）: 关键词/队友发言为空时不再整段
        # 返回 ""——「正在玩游戏」本身就是要陪伴的语境（2026-09-21 实测:
        # 英文画面游戏 OCR 零匹配中文词表 → 上下文恒空 → 游戏陪伴失效）
        if not screen_keywords and not teammate_speeches:
            if self.screen_service and self.screen_service.game_active:
                base = self.screen_service.get_game_summary()
                # 批次 10 边界突破: OCR 原文摘要一并注入（词表覆盖外的
                # 英雄名/技能名/聊天文字都在这里）—— 打破封闭词表范式
                ocr_digest = self.screen_service.get_ocr_digest()
                if ocr_digest:
                    base += f" 画面文字（原文）：「{ocr_digest}」"
                return base
            return ""

        try:

            from ..services.game_service import build_game_context

            from ..services.game_service import load_game_knowledge
            knowledge = load_game_knowledge(game_name)
            return build_game_context(game_name, screen_keywords,
                                      teammate_speeches, ocr_digest=ocr_digest,
                                      knowledge=knowledge, vision=vision)

        except ImportError:

            # 回退：简化版

            return self._build_game_context_fallback(game_name, screen_keywords, teammate_speeches)



    async def _ai_self_reflection(self, persona_name: str, last_response: str):

        """AI自我反思——回顾自己的表现，提取改进点"""

        try:

            mem = self._get_memory()

            if not mem:

                return

            exchanges = self.storage.get_all_messages_for_learning(persona_name, limit=30)

            if len(exchanges) < 10:

                return



            recent = exchanges[-15:]

            convo = []

            for ex in recent[-8:]:

                convo.append(f"用户: {ex['user'][:150]}")

                convo.append(f"你回复: {ex['ai'][:150]}")



            import copy

            analyst = copy.copy(self.persona_manager.get_persona(persona_name))

            analyst.system_prompt = (

                "你是一个反思助手。阅读你自己的对话记录，诚实评估："

                "哪条回复最自然像真人？哪条回复太死板？"

                "用户有没有什么反应可以判断他满不满意？"

                "用2-3句中文总结。具体，不说套话。"

            )

            analyst.temperature = 0.3

            reflection = await self.api_client.chat(

                messages=[{

                    "role": "user",

                    "content": "评估以下对话中你的表现：\n" + "\n".join(convo[-16:])

                }],

                persona=analyst,

            )

            if reflection and len(reflection.strip()) > 5:

                mem.add_ai_insight(persona_name, f"[自省] {reflection.strip()}")

                logger.info(f"AI自我反思: {reflection[:80]}")

        except Exception as e:

            logger.warning(f"AI自我反思失败: {e}")



    async def _summarize_conversation(self, persona_name: str):

        """异步压缩旧对话为摘要"""

        try:

            await SummaryService.summarize(

                self.current_session, self.api_client,

                self.persona_manager, persona_name,

            )

            # 摘要完成后保存 session（更新 metadata）

            if self.current_session:

                self.storage.save_session(self.current_session)

                logger.info("对话摘要已保存")

        except Exception as e:

            logger.warning(f"对话摘要失败: {e}")



    async def _ai_summarize_memories(self, persona_name: str):

        """AI驱动的记忆总结——比关键词提取更深入"""

        try:

            mem = self._get_memory()

            if not mem:

                return

            exchanges = self.storage.get_all_messages_for_learning(persona_name, limit=20)

            if len(exchanges) < 5:

                return



            # 取最近10轮对话

            recent = exchanges[-10:]

            convo = []

            for ex in recent:

                convo.append(f"他: {ex['user'][:200]}")

                convo.append(f"你: {ex['ai'][:200]}")



            # 已有的洞察

            old_insights = "\n".join(i['text'] for i in mem.get_ai_insights(persona_name))



            summary_prompt = (

                "你是一个记忆助手。阅读以下对话片段，用2-3句简短中文总结你对这个人的新认识。"

                "包括：他的性格特点、当前状态、喜好变化、关系进展。"

                "不要复述对话，要提炼洞察。像朋友了解朋友，不像写档案。\n"

                f"已有的认识：{old_insights or '暂无'}\n\n"

                + "\n".join(convo)

            )



            # 用一个简洁的分析者人格做总结，避免角色人格干扰

            import copy

            analyst = copy.copy(self.persona_manager.get_persona(persona_name))

            analyst.system_prompt = "你是一个敏锐的观察者。简洁准确地总结你对一个人的认识。用中文，2-3句话。"

            analyst.temperature = 0.3  # 低温度保证准确性

            insight = await self.api_client.chat(

                messages=[{"role": "user", "content": summary_prompt}],

                persona=analyst,

            )

            if insight and len(insight.strip()) > 5:

                mem.add_ai_insight(persona_name, insight.strip())

                logger.info(f"AI记忆已更新: {insight[:80]}")

        except Exception as e:

            logger.warning(f"AI记忆总结失败: {e}")



    def _humanize_response(self, text: str) -> str:

        """后处理：去AI味——基于中文AI写作模式库"""

        import re as _re



        # 1. 去掉全角长动作描述（8字以上=舞台剧，短的保留=自然肢体动作）

        text = _re.sub(r'（[^）]{8,30}）', '', text)



        # 2. 去掉半角长动作描述

        text = _re.sub(r'\([^)]{5,20}\)', '', text)



        # 3. 中文AI味模式替换——去"舞台剧感"

        _cn_slop = [

            # 结构套话

            (r'首先[，,]?\s*', ''),

            (r'其次[，,]?\s*', ''),

            (r'再次[，,]?\s*', ''),

            (r'最后[，,]?\s*', ''),

            (r'总[之的][，,]?\s*', ''),

            (r'综上[所而]述[，,]?\s*', ''),

            # AI废话

            (r'值得注意的[是事][，,]?\s*', ''),

            (r'在当今社会[背景环]?境?下[，,]?\s*', ''),

            (r'从某种[意角]义?[上来]?说[，,]?\s*', ''),

            (r'不可否认[的的是]?[，,]?\s*', ''),

            (r'不得不说[，,]?\s*', ''),

            (r'众所周[知周][，,]?\s*', ''),

            # 客服语气

            (r'希望[以这]?[能对]?[您你]有[所帮]?[帮助益][！。]?\s*', ''),

            (r'如果[您你]还有[其任]何?[问他疑][题问惑][，,]\s*[请欢]?[随时]?[联咨][系询][我咱][。！]?\s*', ''),

            (r'很高兴[能为能]?[您你][服解]?[务答][。！]?\s*', ''),

            # 报告句式

            (r'根据[我我]?的?分[析数]?[据显]?[示明][，,]?\s*', ''),

            (r'通过[以对]?上?[分研调]?[析究查][，,]?\s*', ''),

            (r'让我[们来]?深入[分了]?[析解][一以]?下[。！]?\s*', ''),

            # 讨好语

            (r'这是一个[非很]?[常好]的?[问想][题法][！。，]?\s*', ''),

            (r'你说[得的][非很]?[对好][！。，]?\s*', ''),

            (r'你提[出到]的[这个]?[问观][题点][非很]?[有帮]?[意助][义思][。！]?\s*', ''),

            # 幼儿园老师

            (r'让我们[一起]?[共努]?[同力][吧！。]?\s*', ''),

            (r'我[们相]?[信相]?[你您]?[一能]?定[可会]?[以的][！。]?\s*', ''),

            # AI独有标签

            (r'作[为作]?一[个名位]?AI[语助模言手型模]?[型手]?[，,]?\s*', ''),

            (r'我理解[您你]的[感心][受情][，,]?\s*', ''),

        ]

        for pattern, replacement in _cn_slop:

            text = _re.sub(pattern, replacement, text, flags=_re.IGNORECASE)



        # 4. 去多余标点（连续逗号、多余空格）

        text = _re.sub(r'[，,]{2,}', '，', text)

        text = _re.sub(r'[。！]{2,}', '。', text)

        text = _re.sub(r'\s{2,}', ' ', text)



        # 5. 长度控制——放宽到200字，保留AI完整表达能力

        if len(text) > 200:

            cut = text[:200]

            for sep in ['。', '？', '！', '\n', '\r']:

                idx = cut.rfind(sep)

                if idx > 60:

                    return text[:idx + 1]

            return text[:280] + '...'

        return text.strip()



    def _build_game_context_fallback(self, game_name: str, keywords: list, speeches: list) -> str:

        """game_service 不可用时的简化回退"""

        parts = ["\n【游戏实时信息】"]

        parts.append(f"你正在陪伴玩家游玩{game_name}。")

        if keywords:

            parts.append(f"画面关键字：{'、'.join(keywords[:8])}。")

        if speeches:

            parts.append("近期队友发言：")

            for s in speeches[-5:]:

                parts.append(f"  - {s}")

        parts.append("请根据以上游戏信息自然地融入对话。保持回应简洁口语化。")

        return "\n".join(parts)



    # ---------------------------------------------------------

    # 游戏感知接口（由 chat_view 调用）

    # ---------------------------------------------------------



    def init_screen_service(self) -> bool:

        """懒初始化屏幕感知服务"""

        if self.screen_service is None:

            try:

                from ..services.screen_service import ScreenService

                self.screen_service = ScreenService()

                return True

            except Exception as e:

                logger.warning(f"ScreenService 初始化失败: {e}")

                return False

        return True



    def start_screen_monitoring(self):

        if self.init_screen_service():

            self.screen_service.start_monitoring()

        # 游戏知识库后台刷新（批次 10: LLM 训练知识可能过时, 联网补版本情报）
        if os.environ.get('PURESIS_GAME_KNOWLEDGE', '1') == '1':

            async def _refresh_knowledge():
                import asyncio as _aio
                from ..services.game_service import (
                    knowledge_is_stale, refresh_game_knowledge)
                name = self._get_config().config.game_name
                if knowledge_is_stale(name):
                    await _aio.to_thread(refresh_game_knowledge, name)

            self._spawn(_refresh_knowledge())

        # 队友语音识别（交付: 游戏模式边界突破）—— loopback 采集系统音频,
        # whisper 转写进 _teammate_speech_buffer（build_game_context 数据源）
        if os.environ.get("PURESIS_VOICE_LOOPBACK", "1") == "1":

            if self._voice_loopback is None:

                try:

                    from ..services.voice_loopback import VoiceLoopbackService

                    self._voice_loopback = VoiceLoopbackService(
                        on_text=self._on_teammate_speech)

                except Exception as e:

                    logger.warning(f"队友语音识别初始化失败: {e}")

                    self._voice_loopback = False  # False=已知不可用, 不再重试

            if self._voice_loopback:

                self._voice_loopback.start()

    def _on_teammate_speech(self, text: str):

        """loopback 回调: 队友语音文字入缓冲（线程安全—— GIL 原子 append）"""

        self._teammate_speech_buffer.append(text.strip())

        if len(self._teammate_speech_buffer) > 20:

            del self._teammate_speech_buffer[:-20]



    def stop_screen_monitoring(self):

        if self.screen_service:

            self.screen_service.stop_monitoring()

        if self._voice_loopback:

            self._voice_loopback.stop()



    def add_teammate_speech(self, text: str):

        """收到队友语音识别结果——加入缓冲区"""

        if text and text.strip():

            self._teammate_speech_buffer.append(text.strip())

            # 保留最近 20 条

            if len(self._teammate_speech_buffer) >= 20:

                self._teammate_speech_buffer = self._teammate_speech_buffer[-20:]



    def get_game_screen_summary(self) -> str:

        if self.screen_service:

            try:

                return self.screen_service.get_game_summary()

            except Exception:

                pass

        return ""



    # ---------------------------------------------------------

    # 游戏模式

    # ---------------------------------------------------------



    def toggle_game_mode(self) -> bool:

        self.is_game_mode = not self.is_game_mode

        return self.is_game_mode



    def set_game_mode(self, enabled: bool):

        self.is_game_mode = enabled

        # TTS device 场景联动（2026-09-22 用户拍板）: 游戏开 → CPU 让显存;
        # 游戏关 → GPU 提速合成。后台线程, 不阻塞 toggle。
        import threading as _th
        _th.Thread(target=self._switch_tts_for_game_mode, args=(enabled,),
                   daemon=True).start()

    def _switch_tts_for_game_mode(self, game_on: bool):
        """游戏模式切换 → GPT-SoVITS device 重启(游戏 CPU / 聊天 GPU)"""
        try:
            import os as _os
            if _os.environ.get('PURESIS_TTS_AUTO_SWITCH', '1') != '1':
                return
            cfg = self._get_config().config
            if not getattr(cfg, 'tts_enabled', False):
                return  # 语音输出没开, 不折腾服务
            from ..services.gpt_sovits_service import switch_tts_device
            switch_tts_device(use_gpu=not game_on)
        except Exception as e:
            logger.warning(f'TTS device 场景切换失败: {e}')



    # ---------------------------------------------------------

    # 辅助方法

    # ---------------------------------------------------------



    def _ensure_session(self):

        if not self.current_session:

            self.ensure_initial_session()



    def get_session_stats(self, session_id: str) -> Dict[str, Any]:

        return self.storage.get_session_stats(session_id)



    def export_session(self, session_id: str, fmt: str = "json") -> Optional[str]:

        return self.storage.export_session(session_id, fmt)



    def get_all_persona_sessions(self) -> List[Dict[str, Any]]:

        return self.storage.list_sessions(limit=100)

