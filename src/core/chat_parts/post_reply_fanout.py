"""chat_manager 拆分 6：C6 回复后副作用扇出（_run_post_reply_fanout）

从 src/core/chat_manager.py 逐字节搬移逻辑，无改动
（docs/superpowers/plans/2026-10-03-chatmanager-split.md）。
唯一的不同是 1) 函数内的相对导入 `..` 下沉一层为 `...`（本片在 chat_parts/ 下）；
2) 扇出段里的 `os` 与 `SummaryService` 随本片走，由本文件持 import。
"""

import os

from ...services.summary_service import SummaryService
from ...utils.logger import get_logger

logger = get_logger(__name__)


class PostReplyFanoutMixin:
    """回复后副作用扇出（记忆/关系/里程碑/情绪仪表盘/人格进化/总结）"""

    def _run_post_reply_fanout(self, persona, last_user_msg, clean_text, response_text,

                               user_emotion, emotion_trend, mood_engine, relationship,

                               episodic, mem, anchor_svc, _scope=None, concern_matched=False,
                               post_trace=None):

        """回复已入库后的一整串副作用：记忆、关系、里程碑、情绪、进化、总结。

        调用点必须留在 get_ai_response 原来的 `try:` 里 —— 段内 10 个 try 各自
        吞异常，但段外的语句仍依赖外层 except 兜底。"""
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

                                {"exchange_count": exchange_count,
                                 "submission_id": (last_user_msg.metadata or {}).get("submission_id"),
                                 "concern_matched": concern_matched})

        except Exception:

            pass

        # 自动备份 + 记忆巩固：每 BACKUP_EVERY 轮一次。
        # 2026-10-24 从 switch_persona 挪到这里 —— 切人设是低频事件，备份该跟
        # "写了多少轮"挂钩；两个时机错位时，只要不切人设就永远不备份
        # （实测 data/backups/chats.db 停更 5 个月）。必须放在计入轮次**之后**，
        # 且用 try 包住：备份失败不能连累这一轮回复的其余副作用。

        try:

            self._auto_backup_if_needed(getattr(self, '_exchange_count', 0))

        except Exception:

            pass



        # 保存到记忆数据库（关键词 + 分类索引）
        memory_id = None
        owner = _scope or self._owner_contact_id(persona.name)

        try:

            from ...services.keyword_extractor import extract_keywords, determine_category

            kw_result = extract_keywords(last_user_msg.content)

            significance = episodic._calculate_significance(

                last_user_msg.content, clean_text, user_emotion

            ) if episodic else 0.5

            if concern_matched:
                significance = min(1.0, significance + 0.12)

            category = determine_category(

                kw_result.get("entities", {}),

                set(kw_result.get("topics", [])),

            )

            from ...services.write_gate import WriteGate
            _, _, memory_id = WriteGate(self.storage).admit_memory(dict(
                persona_id=persona.name, user_msg=last_user_msg.content, ai_msg=clean_text,
                keywords=kw_result["keywords"], topics=kw_result.get("topics", []),
                category=category, emotion=user_emotion.discrete, significance=significance,
                session_id=self.current_session.id, source_time=last_user_msg.timestamp.isoformat(),
                entities=kw_result.get("entities", {}),
            ), owner)
            if memory_id is not None:
                from ...services.fact_extractor import index_dialogue
                self._spawn(index_dialogue(self.storage, memory_id, persona.name, owner,
                                           last_user_msg.content))
        except Exception:
            logger.debug("原话记忆写入失败", exc_info=True)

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



        # 仅正式保存后更新评分，候选、取消、静默均不计数。

        try:

            scorer = self._get_quality_scorer(persona.name)

            quality_result = scorer.score_exchange(
                scope=_scope, trace=post_trace,
                proactive=lambda: self._get_proactive(persona.name).response_sample(),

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

        from ...utils.contact_ids import is_owner_contact
        is_owner = is_owner_contact(_scope, persona.name)
        if is_owner and exchange_count % 10 == 0:

            self._spawn(self._ai_summarize_memories(persona.name))

        if is_owner and exchange_count % 20 == 0:

            self._spawn(self._ai_self_reflection(persona.name, response_text))



        # 对话摘要：当未摘要消息数超过阈值时，异步压缩旧消息

        if SummaryService.should_summarize(self.current_session):

            self._spawn(self._summarize_conversation(
                persona.name, self.current_session, self.storage, owner))



        # 已满一天且确实用过的情景，按原联系人异步升级。
        try:
            if episodic and getattr(episodic, "needs_maintenance", lambda: False)() is True:
                self._spawn(episodic.maintain_in_background(self.storage))
        except Exception:
            # 维护任务调度失败也不能中断后面的抽取和提醒。
            logger.warning("情景维护未调度，保留下次重试", exc_info=True)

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

            from ...services.memory_consolidator import MemoryConsolidator

            _consolidator = MemoryConsolidator()

            self._spawn(_consolidator.upgrade_semantic_evidence(

                persona.name, self.storage, self.api_client, self.persona_manager,

            ))



        # 事实抽取（批次 3, ADD-only）: 每轮后台蒸馏原子事实（仅 API 提供商;

        # 本地队列串行会拖慢下一轮回复 —— 登记边界）。失败静默, 原有整对保存不动。

        if (os.environ.get("PURESIS_FACT_EXTRACT", "1") == "1"

                and not self._is_local):

            from ...services import fact_extractor

            # 事实指纹也按联系人隔离，不能因 A 已经记过而跳过 B 的同一句话。
            if not hasattr(self, "_fact_fingerprints"):
                self._fact_fingerprints = {}
            seen_fps = self._fact_fingerprints.setdefault((persona.name, owner), set())

            self._spawn(

                fact_extractor.maybe_extract_and_save(

                    self.api_client, self.persona_manager, persona.name,

                    last_user_msg.content, clean_text, self.storage,

                    seen=seen_fps, memory_id=memory_id,
                    session_id=self.current_session.id, source_time=last_user_msg.timestamp.isoformat(),

                    owner_id=owner,

                ))



        # 自编辑 core memory（批次 5, MemGPT 式）: 每 5 轮后台维护认知块

        # （冷却在 maybe_apply_edits 内; 仅 API 提供商同 fact_extractor; 失败静默）

        if (os.environ.get("PURESIS_CORE_EDIT", "1") == "1"

                and not self._is_local):

            from ...services import core_memory

            self._spawn(

                core_memory.maybe_apply_edits(

                    self.api_client, self.persona_manager, persona.name,

                    last_user_msg.content, clean_text, exchange_count,

                ))



        # 生活模拟（批次 6, B 方案）: 空闲 ≥4h 懒触发, 后台生成她的生活片段

        # （冷却在 maybe_simulate 内; mood 作输入影响语气; 失败静默）

        if (os.environ.get("PURESIS_LIFE_SIM", "1") == "1"

                and not self._is_local):

            from ...services import life_simulator

            self._spawn(

                life_simulator.maybe_simulate(

                    self.api_client, self.persona_manager, persona.name,

                    mood_desc=str(mood_engine.mood),

                    recent_dialog=last_user_msg.content,

                ))



        # 愿望兑现（设计稿 §D）: 她开口求过的东西，主人这轮是不是答复了。
        # 只在"她问过、还在等她回答"的窗口里跑（wishlist._awaiting 的时间条件），
        # 没求过就一次 LLM 都不发。判定本身也是生成侧结构化输出，模块里没有
        # 关键词规则表（G-W2）。仅 API 提供商，与上面几条同一条边界。
        if (os.environ.get("PURESIS_WISHLIST", "1") == "1"
                and not self._is_local):
            from ...services import wishlist
            self._spawn(
                wishlist.maybe_flip_on_reply(
                    self.api_client, self.persona_manager, persona.name,
                    last_user_msg.content, clean_text,
                ))

        # 到点提醒（2026-10-26）: 主人这轮有没有托付「到点提醒我…」。
        # 与上面几条同一条边界：判定是生成侧的结构化输出，模块里没有
        # 关键词规则表；失败静默（记不住比拖慢回复轻）。
        if (os.environ.get("PURESIS_REMINDER", "1") == "1"
                and not self._is_local):
            from ...services import reminders
            self._spawn(
                reminders.maybe_record(
                    self.api_client, self.persona_manager, persona.name,
                    last_user_msg.content, clean_text,
                ))
