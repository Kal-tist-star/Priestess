"""chat_manager 拆分批 5：C5 系统提示构建 + 记忆总结

从 src/core/chat_manager.py 逐字节搬出，逻辑零改动。
见 docs/superpowers/plans/2026-10-03-chatmanager-split.md。
唯一例外同批 1：函数级相对导入的 `..` 加深一级为 `...`（本片在 chat_parts/ 下）。
"""

from ...utils.logger import get_logger

from ...services.summary_service import SummaryService

logger = get_logger(__name__)


class PromptContextMixin:
    """系统提示构建（记忆 + 游戏上下文）、自省与记忆总结"""


    # ---------------------------------------------------------

    # 回访闭环·对账半边（2026-10-27）

    # ---------------------------------------------------------



    def _confirm_memory_usage(self, reply_text: str, persona: str, evidence=None) -> None:

        """回复落库后对账：这轮注入的记忆里，回复真用上的 used_count +1。

        与 note_injection（prompt_builder 装配侧记账）配对。调用点挂在
        `_note_sticker_usage`（三条回复路径唯一共同经过的锚点）。刻意吞掉
        一切异常 —— 对账失败只是少强化一次记忆，绝不能碰回复本身。
        """

        try:

            cid = self._current_contact_scope(persona)

            episodic = self._get_episodic(persona, cid)

            if (evidence or {}).get("recalled_injected", True) and hasattr(episodic, "confirm_usage_reply"):

                episodic.confirm_usage_reply(reply_text)

        except Exception:

            logger.debug("episodic 回访对账失败", exc_info=True)

        try:

            storage = getattr(self, "storage", None)

            if storage is not None and hasattr(storage, "confirm_reply_usage"):

                turn_id = (evidence or {}).get("turn_id")
                if turn_id:
                    from ...services.prompt_audit_store import record_memory_hits
                    hits = storage.confirm_reply_usage(
                        reply_text, turn_id=turn_id, reply_id=evidence.get("reply_id", ""),
                        persona=persona)
                    record_memory_hits(persona, turn_id, hits)

        except Exception:

            logger.debug("storage 回访对账失败", exc_info=True)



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

                                   inner_thought: str = None, conversation_mode: str = None,
                                   reply_evidence=None, memory_rules=(), allow_stickers=True,
                                   turn_id=None, provider="", sticker_candidates=None) -> str:

        """委托给 PromptBuilder 构建系统提示"""

        from ..prompt_builder import PromptBuilder
        from ..context_budget import window_for



        game_ctx = self._build_game_context() if self.is_game_mode else None

        last_time = None

        if self.current_session and self.current_session.messages:

            last_time = self.current_session.updated_at

        # B1 P1: 当前对话者（None = 主人/桌面端 → build 里那条分支完全不执行）
        contact_ctx = self._current_contact_context(persona_name)

        # 技能目录只给主人（桌面/主人私聊）；群和别人的私聊里技能不存在。
        skills_text = ""
        schedule_text = ""
        if contact_ctx is None or (contact_ctx.is_owner and not contact_ctx.is_group):
            try:
                from ...services import skills as _skills
                skills_text = _skills.inventory_text()
            except Exception:  # noqa: BLE001 —— 技能目录坏了不拖聊天
                skills_text = ""

            try:
                from ...services.future_tasks import FutureTasks
                tasks = FutureTasks(self.storage).list_for(persona_name, limit=8)
                if tasks:
                    schedule_text = "当前已安排的任务（本地时间）\n" + "\n".join(
                        f"{t['run_at']} · {t['title'][:80]}" for t in tasks)
            except Exception:
                logger.debug("当前日程读取失败", exc_info=True)

            try:
                from ...services.life_projects import notes
                recent = notes(self.storage, persona_name, 1)
                if recent:
                    row = recent[0]
                    skills_text += (f"\n你的阅读笔记（{row['written_at']}，来源 {row['url']}）："
                                    f"{row['title']} · {row['body'][:300]}")
            except Exception:
                logger.debug("阅读笔记读取失败", exc_info=True)

        # 批次 0-1: 装配事实出参 —— INFO 摘要与 WARNING 由 builder 自己打,
        # 这里只负责把事实记进滚动台账（健康面板/事后排查读它）。
        audit = {}

        # 只看本轮输入，不从历史里搜索上一张图，也不解析用户手打的占位符。
        messages = getattr(self.current_session, "messages", None) or []
        last = messages[-1] if messages else None
        image = (last.metadata or {}) if last and last.role == "user" else {}
        if turn_id and image.get("submission_id") not in (None, turn_id):
            image = {}
        sent_image = bool(image.get("image_description") or image.get("image_base64")
                          or image.get("user_sent_image"))
        prompt = PromptBuilder.build(
            user_sent_image=sent_image, sticker_meaning=image.get("sticker_meaning"),
            sticker_contact=self._current_contact_scope(persona_name),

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

            is_game_mode=self.is_game_mode,

            last_message_time=last_time,

            user_query=user_query,

            storage=self.storage,

            user_profile=self._get_user_profile(persona_name, self._current_contact_scope(persona_name)),

            core_memory_text=self._get_core_memory(persona_name).get_blocks_text(),

            life_text=self._get_life_sim(persona_name).get_life_text(),

            intake_text=self._get_intake_text(persona_name),

            insights_text=self._get_insights_text(persona_name),

            topic_chain=self._get_topic_chain(persona_name),

            correction_learner=self._get_correction_learner(persona_name),

            rhythm_analyzer=self._get_rhythm_analyzer(persona_name),

            emotion_anchor=self._get_emotion_anchor(persona_name),

            personality_core=personality_core,

            drive_behavior=drive_behavior,

            inner_thought=inner_thought,

            conversation_mode=conversation_mode,

            skills_inventory=skills_text,
            future_task=schedule_text,

            contact_context=contact_ctx,

            audit=audit, reply_evidence=reply_evidence, memory_rules=memory_rules,
            allow_stickers=allow_stickers, turn_id=turn_id,
            context_window=window_for(provider, is_local=is_local),
            runtime_facts=self._build_runtime_facts(persona_name, contact_ctx),

        )

        if sticker_candidates is not None:
            sticker_candidates.extend(audit.pop("sticker_candidates", ()))
        if audit:
            try:
                from ...services.prompt_audit_store import record_prompt_audit
                record_prompt_audit(persona_name, audit)
            except Exception:  # noqa: BLE001 —— 台账是观测件, 坏了不许拖聊天
                pass

        return prompt

    def _build_runtime_facts(self, persona_name: str, contact_ctx) -> str:
        """她此刻的客观状态：说话渠道 + QQ 桥接是否真的通着。

        观测件纪律：读不了状态文件就当"不知道"，整段不出现，
        绝不因为读不到而编一个"连着"出来。
        """
        try:
            import json

            from ...utils.path_utils import data_root

            path = data_root() / "memories" / f"{persona_name}_bridge_state.json"
            if not path.exists():
                return ""
            state = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(state, dict):
                return ""

            lines = ["## 你此刻的实际情况（这是事实，不是猜测，别反推）"]

            if contact_ctx is None:
                lines.append("- 你现在是在**桌面聊天窗口**里跟她说话，不是 QQ。"
                             "所以“我能回话”证明不了任何关于 QQ 的事。")
            else:
                lines.append("- 你现在是在**QQ** 上跟她说话。")

            if state.get("connected"):
                lines.append("- 你的 QQ 现在是**连着**的，QQ 上有人发消息你能收到。")
            else:
                when = state.get("disconnected_at") or ""
                where = state.get("listen") or ""
                if when:
                    lines.append(f"- 你的 QQ 现在是**断的**（{when} 断开的）。"
                                 f"本机 {where} 那头在听，但 QQ 客户端没接上来。"
                                 "别人在 QQ 上发消息你看不到。")
                elif state.get("listening"):
                    lines.append(f"- 你的 QQ **还没连上过**。本机 {where} 在等客户端，"
                                 "但 QQ 那边没接过来。")
                else:
                    lines.append("- 你的 QQ 现在是**断的**，也没在等连接。")

            lines.append("- 被问到“连上 QQ 了吗”这类问题，只能照上面这条答；"
                         "不许因为自己正在说话就说“连上了”。")
            return "\n".join(lines)
        except Exception:  # noqa: BLE001 —— 状态读不到就不提，别让外观件拖垮聊天
            logger.debug("运行时事实构建失败", exc_info=True)
            return ""



    def _get_intake_text(self, persona_name: str):
        """她最近关注的内容（批次 6a）：素材库 top-3 排成有界段。

        观测件纪律：读不了/空库 → None（prompt 里整段不出现），
        绝不让摄入层的问题影响聊天。
        """
        try:
            from ...services.content_intake import top_items
            items = top_items(persona_name, limit=3)
            if not items:
                return None
            lines = [f"- [{i.get('source', 'bilibili')} {i.get('ts', '')}] {i.get('title', '')}"
                     + (f"：{i.get('summary', '')}" if i.get("summary") else "")
                     + (f" 来源 {i['url']}" if i.get("url") else "")
                     for i in items]
            return "## 你最近关注的内容\n（按来源区分推荐简介与已保存的网页摘录。话题相关再提，按记录时间说，只引用这里有的信息。）\n" \
                + "\n".join(lines)
        except Exception:
            return None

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

            from ...services.game_service import build_game_context

            from ...services.game_service import load_game_knowledge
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

                scene="compact",

            )

            if reflection and len(reflection.strip()) > 5:

                mem.add_ai_insight(persona_name, f"[自省] {reflection.strip()}")

                logger.info(f"AI自我反思: {reflection[:80]}")

        except Exception as e:

            logger.warning(f"AI自我反思失败: {e}")



    async def _summarize_conversation(self, persona_name, session, storage, owner_id):
        """只使用安排任务时捕获的会话、存储和联系人。"""
        try:
            return await SummaryService.summarize(
                session, self.api_client, self.persona_manager, persona_name,
                storage=storage, owner_id=owner_id)
        except Exception:
            logger.warning("对话摘要任务失败", exc_info=True)
            return False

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

                scene="compact",

            )

            if insight and len(insight.strip()) > 5:

                mem.add_ai_insight(persona_name, insight.strip())

                logger.info(f"AI记忆已更新: {insight[:80]}")

        except Exception as e:

            logger.warning(f"AI记忆总结失败: {e}")
