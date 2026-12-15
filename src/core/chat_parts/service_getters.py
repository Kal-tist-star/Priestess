"""chat_manager 拆片 C1 —— 服务取件器（26 个 _get_* 懒加载 + _is_local 属性）

拆分工程: docs/superpowers/plans/2026-10-03-chatmanager-split.md（批 1/7）。
机制: 分片 mixin —— ChatManager 组合本片; 公开面零变化（唯一结构变化 = 多一个基类）。

三条约定（后续各片同）:
1. 本文件**不 import chat_manager**（防环）; 一切状态经 self 访问 —— 每人设 dict 缓存
   仍住在 ChatManager.__init__（_emotion_trackers / _mood_engines / _dashboards …）。
2. 搬移 = **逐字节**: 注释与空行节奏原样, 不做顺手清理。**唯一例外**: 函数级相对
   导入的 `..` 加深一级为 `...`（本片住在 chat_parts/, 包层级比 chat_manager 深一层）。
3. 服务类一律函数级懒导入（延迟导入避免打包问题）, 别提到模块级。
"""


class ServiceGettersMixin:

    """服务取件器: 26 个 _get_*（每人设缓存 + 函数级懒导入）+ _is_local 属性

    2026-10-03 自 chat_manager.py 逐字节迁入（拆分工程批 1/7）。
    注意: _get_proactive 有副作用（内含 init_screen_service() 调用）—— 搬运未改行为。
    """

    def _get_memory(self):

        """懒加载记忆服务（延迟导入避免打包问题）"""

        try:

            from ...services.memory_service import MemoryService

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

            from ...models.config import ConfigManager

            self._cfg = ConfigManager()

        return self._cfg



    # ---------------------------------------------------------

    # 情感AI引擎懒加载

    # ---------------------------------------------------------



    def _get_emotion_analyzer(self):

        if self._emotion_analyzer is None:

            from ...services.emotion_analyzer import EmotionAnalyzer

            self._emotion_analyzer = EmotionAnalyzer()

        return self._emotion_analyzer



    def _get_emotion_tracker(self, persona: str):

        if persona not in self._emotion_trackers:

            from ...services.emotion_tracker import EmotionTracker

            self._emotion_trackers[persona] = EmotionTracker()

        return self._emotion_trackers[persona]



    def _get_mood_engine(self, persona: str):

        if persona not in self._mood_engines:

            from ...services.mood_engine import MoodEngine

            self._mood_engines[persona] = MoodEngine(persona)

        return self._mood_engines[persona]



    def _get_homeostasis(self, persona: str):

        if persona not in self._homeostases:

            from ...services.homeostasis import Homeostasis
            from ...services.behavior_profile import register_provider

            self._homeostases[persona] = Homeostasis(persona)

            # 惰性注册：谁第一次取这个人的内稳态，就把她的行为档案接进 API 调用链。
            # 放在这里而不是 __init__，是因为 __init__ 执行时 persona_manager 里的
            # 人设表可能还没建全；而"取内稳态"这件事必然发生在第一次聊天之前。
            register_provider(
                persona,
                lambda base, _p=persona: self._get_behavior_profile(_p, base),
            )

        return self._homeostases[persona]



    def _get_behavior_profile(self, persona: str, base_max_tokens: int = 0):
        """这一轮该怎么调 API —— 心情 + 驱力 + 内稳态三路合成的结果。

        `base_max_tokens=0` 时只用来取值展示（面板/调试），不参与封顶。
        """
        from ...services.behavior_profile import build_profile

        mood_mods = self._get_mood_engine(persona).get_modifiers()
        try:
            drive_mods = self._get_personality_core(persona).get_behavior_modifiers()
        except Exception:
            drive_mods = None
        homeo = self._get_homeostasis(persona).state()
        from dataclasses import replace
        profile = build_profile(base_max_tokens or 4096, mood_mods=mood_mods,
                                drive_mods=drive_mods, homeo=homeo)
        policy = self._quality_policy(persona, self._current_contact_scope(persona))
        return replace(profile, length_hint="简短" if policy.short else profile.length_hint,
                       gap_base=policy.gap_base)



    def _get_relationship(self, persona: str, contact_id: str = None):

        """关系阶段实例 —— B1 P1 起按「人设 × 联系人」两级键隔离

        为什么是两级键而不是"多开几个 ChatManager"：`ChatManager` 是单例式
        的（`self.current_session` 一个），人设切换靠 `switch_persona`；QQ 场景
        下同一个人设要同时应付多个对话者，实例必须能共存。

        contact_id=None 解析成 `owner:<persona>` —— 这样**所有现有调用点
        （一个都不改）拿到的是同一个实例，落盘仍是 `{persona}_relationship.json`**。
        默认值不能写成 `contact_id: str = "owner:" + persona`：那是 def 时求值的
        运行期表达式，会用到还没绑定的 persona。
        """

        key = (persona, contact_id or f"owner:{persona}")

        if key not in self._relationship_stages:

            from ...services.relationship_stage import RelationshipStage

            self._relationship_stages[key] = RelationshipStage(
                persona, contact_id=key[1])

        return self._relationship_stages[key]



    def _get_episodic(self, persona: str, contact_id: str = None):

        """情景记忆 —— 按「人设 × 联系人」隔离（同 _get_relationship 的理由）"""

        key = (persona, contact_id or f"owner:{persona}")

        if key not in self._episodic_memories:

            from ...services.episodic_memory import EpisodicMemory

            self._episodic_memories[key] = EpisodicMemory(
                persona, contact_id=key[1])

        return self._episodic_memories[key]



    def _get_proactive(self, persona: str):

        if persona not in self._proactive_systems:

            from ...services.proactive_system import ProactiveSystem

            mood = self._get_mood_engine(persona)

            episodic = self._get_episodic(persona)

            self._proactive_systems[persona] = ProactiveSystem(
                persona, mood, episodic,
                screen_service=self.screen_service if self.init_screen_service() else None,
                life_simulator=self._get_life_sim(persona),
                memory_rules=lambda: self.storage.memory_rules(persona, f"owner:{persona}"))

        return self._proactive_systems[persona]



    def _get_user_profile(self, persona: str, contact_id: str = None):

        """对方画像 —— 按「人设 × 联系人」隔离

        这一份是**关于他**的档案（名字/城市/职业/爱好），QQ 场景下对 A 的画像
        绝不能拿去给 B 看 —— 那是最直接的隐私泄露。
        """

        key = (persona, contact_id or f"owner:{persona}")

        if key not in self._user_profiles:

            from ...services.user_profile import UserProfile

            self._user_profiles[key] = UserProfile(
                persona, contact_id=key[1])

        return self._user_profiles[key]



    def _get_core_memory(self, persona: str):

        if persona not in self._core_memories:

            from ...services.core_memory import CoreMemoryBlocks

            self._core_memories[persona] = CoreMemoryBlocks(persona)

        return self._core_memories[persona]



    def _get_life_sim(self, persona: str):

        if persona not in self._life_sims:

            from ...services.life_simulator import LifeSimulator

            self._life_sims[persona] = LifeSimulator(persona)

        return self._life_sims[persona]



    def _get_persona_self(self, persona: str):

        """她自己的样子（身份/风格/头像/签名）—— 人设级，不按联系人为键

        懒建缓存字典而不是在 `ChatManager.__init__` 里加字段：那边有 LOC 棘轮
        (`tests/test_chat_manager.py`)，加一行要连带压注释，不值得。
        """

        cache = getattr(self, "_persona_selves", None)

        if cache is None:

            cache = {}

            self._persona_selves = cache

        if persona not in cache:

            from ...services.persona_self import PersonaSelf

            cache[persona] = PersonaSelf(persona)

        return cache[persona]



    def _get_owner_facts(self, persona: str):

        """「绝不能对外说」清单（B1 P3）—— 人设级，与联系人无关"""

        cache = getattr(self, "_owner_facts_store", None)

        if cache is None:

            cache = {}

            self._owner_facts_store = cache

        if persona not in cache:

            from ...services.owner_facts import OwnerFacts

            cache[persona] = OwnerFacts(persona)

        return cache[persona]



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



    def _quality_policy(self, persona, scope=None):
        from ...services.quality_scorer import QualityPolicy
        try:
            policy = self._get_quality_scorer(persona).policy(scope)
            if isinstance(policy, QualityPolicy):
                return policy
        except Exception:
            pass
        return QualityPolicy()

    def _get_quality_scorer(self, persona: str):

        if persona not in self._quality_scorers:

            from ...services.quality_scorer import QualityScorer

            self._quality_scorers[persona] = QualityScorer(persona)

        return self._quality_scorers[persona]



    def _get_topic_chain(self, persona: str):

        if persona not in self._topic_chains:

            from ...services.topic_chain import TopicChain

            self._topic_chains[persona] = TopicChain(persona)

        return self._topic_chains[persona]



    def _get_dashboard(self, persona: str):

        if persona not in self._dashboards:

            from ...services.emotion_dashboard import EmotionDashboard

            self._dashboards[persona] = EmotionDashboard(persona)

        return self._dashboards[persona]



    def _get_milestone_service(self, persona: str):

        if persona not in self._milestones:

            from ...services.milestone_service import MilestoneService

            self._milestones[persona] = MilestoneService(persona)

        return self._milestones[persona]



    def _get_rep_detector(self, scope: tuple):

        if scope not in self._rep_detectors:

            from ...services.repetition_detector import RepetitionDetector

            self._rep_detectors[scope] = RepetitionDetector()

        return self._rep_detectors[scope]



    def _get_briefing(self, persona: str):

        if persona not in self._briefings:

            from ...services.daily_briefing import DailyBriefing

            self._briefings[persona] = DailyBriefing(persona)

        return self._briefings[persona]



    def _get_correction_learner(self, persona: str):

        if persona not in self._correction_learners:

            from ...services.correction_learner import CorrectionLearner

            self._correction_learners[persona] = CorrectionLearner(persona)

        return self._correction_learners[persona]



    def _get_rhythm_analyzer(self, persona: str):

        if persona not in self._rhythm_analyzers:

            from ...services.rhythm_analyzer import RhythmAnalyzer

            self._rhythm_analyzers[persona] = RhythmAnalyzer(persona)

        return self._rhythm_analyzers[persona]



    def _get_emotion_anchor(self, persona: str):

        if persona not in self._emotion_anchors:

            from ...services.emotion_anchor import EmotionAnchor

            self._emotion_anchors[persona] = EmotionAnchor(persona)

        return self._emotion_anchors[persona]



    def _get_persona_evolution(self, persona: str):

        if persona not in self._persona_evolutions:

            from ...services.persona_evolution import PersonaEvolution

            self._persona_evolutions[persona] = PersonaEvolution(persona)

        return self._persona_evolutions[persona]



    def _get_personality_core(self, persona: str):

        if persona not in self._personality_cores:

            from ...services.personality_core import PersonalityCore

            relationship = self._get_relationship(persona)

            self._personality_cores[persona] = PersonalityCore(persona, relationship)

        return self._personality_cores[persona]



    def _get_conversation_mode(self, persona: str):

        if persona not in self._conv_modes:

            from ...services.conversation_mode import ConversationModeManager

            self._conv_modes[persona] = ConversationModeManager(persona)

        return self._conv_modes[persona]



    def _get_inner_monologue(self):

        if self._inner_monologue is None:

            from ...services.inner_monologue import InnerMonologueGenerator

            self._inner_monologue = InnerMonologueGenerator()

        return self._inner_monologue



    def _get_de_ai_processor(self):

        if self._de_ai_processor is None:

            from ...services.de_ai_processor import DeAIPostProcessor

            self._de_ai_processor = DeAIPostProcessor()

        return self._de_ai_processor
