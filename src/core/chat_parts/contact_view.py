"""chat_manager 拆片 C8 —— 当前对话者视角（B1 P1）

为什么单独一片
-------------
`ChatManager` 是单会话的（`self.current_session` 一个），桌面端只有一个对话者
时这是对的。B1 要把 QQ 接进来之后，同一个人设要同时应付多个对话者，于是出现
两类状态：

- **她自己的**：心情、生活、语言风格 —— 全局一份，与对话者无关
- **对某个人的**：关系阶段、对方画像、对方情景记忆 —— 每人一份

"她自己的"继续住在 ChatManager，「对某个人的」通过本片按 `(persona, contact_id)`
两级键取件。把这些取件与装配逻辑放这里而不是塞进 `chat_manager.py`，是为了
不破坏 LOC 棘轮（`tests/test_chat_manager.py::test_chatmanager_loc_ratchet`）。

约定
----
- 本文件**不 import chat_manager**（防环），状态全部经 self 访问
- 服务类一律函数级懒导入（与同目录 service_getters.py 一致，避免打包问题）
- `contact_id=None` 一律解析成 `owner:<persona>` —— 所有老调用点（一个都不改）
  拿到的仍是同一个实例、同一份老文件
"""

from ...utils.logger import get_logger
from ..contact_context import (
    MAX_ACQUAINTANCES,
    ContactContext,
    TIER_OWNER,
    TIER_UNKNOWN,
)


logger = get_logger(__name__)


class ContactViewMixin:

    """当前对话者视角：谁能跟我说话、此刻这个是谁、他要的系统提示长什么样"""

    def _owner_contact_id(self, persona: str) -> str:
        """主人本人的 contact_id —— 与 `contacts` 表的主键规则同源"""
        return f"owner:{persona}"

    def set_current_contact(self, contact_id: str = None, *,
                            speaker: dict = None) -> None:
        """记录"我此刻在跟谁说话"

        `None` = 主人（桌面端那条路）。QQ 侧的处理器在每条消息进来时调一次，
        之后 `_build_full_system_prompt` 就会自动带上这个人的关系/画像/情景记忆。

        `speaker` 是群聊里的**发言人**（payload：sender_id/sender_name/group_id/
        is_group/at_self/trust_tier）。`contact_id` 在群里是群，不是人；少了
        这个参数，同一个人在群和私聊里会是两套关系。
        """
        self._current_contact_id = contact_id or None
        self._current_speaker_meta = dict(speaker) if isinstance(speaker, dict) else None

    def _resolve_contact_row(self, persona: str, contact_id: str = None) -> dict:
        """查 `contacts` 表拿这个人的档案。查不到返回空 dict（不抛）

        主人永远查得到：`ContactRegistry.ensure_owner` 是懒建的，第一次调用就把
        行插进去。联系人查不到是**正常状态**（群里第一次见到的人还没建档），
        此时只用 trust_tier 说话，不编造"他叫什么"。
        """
        try:
            from ...services.contact_registry import ContactRegistry
            return ContactRegistry(self.storage).get(contact_id) or {}
        except Exception:
            return {}

    def build_contact_context(self, persona: str, contact_id: str = None,
                              speaker: dict = None) -> ContactContext:
        """装配一个 `ContactContext` 给 `PromptBuilder.build()`

        主人（`contact_id=None`）也会走这里，返回的四个状态就是今天那几个老实例，
        `as_prompt_hint()` 返回空串 —— 于是系统提示与 P1 之前逐字节相同
        （G-11 快照门禁钉死这条）。

        2026-10-27：群聊里 `contact_id` 是群，`speaker` 才是人。关系/画像按
        **person_contact_id**（同一个人在群/私聊是同一个 uin）取；情景记忆在
        群里仍按群取（不把私聊原文带进群），私聊按人取。
        """
        cid = contact_id or self._owner_contact_id(persona)
        sp = speaker if isinstance(speaker, dict) else \
            (getattr(self, "_current_speaker_meta", None) or {})
        is_group = bool(sp.get("is_group")) or str(cid).startswith("qq:group:")
        sender_id = str(sp.get("sender_id") or "")
        raw_group = str(sp.get("group_id") or "")
        if raw_group.startswith("qq:group:"):
            raw_group = raw_group.split(":", 2)[2]
        try:
            speaker_tier = int(sp.get("trust_tier")) \
                if sp.get("trust_tier") is not None else None
        except (TypeError, ValueError):
            speaker_tier = None

        owner_cid = self._owner_contact_id(persona)
        if is_group:
            if speaker_tier == 0:
                person_cid = owner_cid
            elif sender_id:
                person_cid = sender_id
            else:
                person_cid = cid
        else:
            person_cid = cid

        row = self._resolve_contact_row(persona, person_cid)
        if not row and person_cid != cid:
            row = self._resolve_contact_row(persona, cid)
        is_owner = person_cid == owner_cid or speaker_tier == 0
        # tier：speaker 的 0 最优先（主人在群里也要认出来）；否则表里的
        # 人工提升（1）不能被消息里的默认 2 覆盖；都没有才按主人/陌生人二分。
        tier = 0 if speaker_tier == 0 else row.get("trust_tier")
        if tier is None:
            tier = speaker_tier
        if tier is None:
            tier = TIER_OWNER if is_owner else TIER_UNKNOWN

        return ContactContext(
            contact=row or None,
            relationship=self._get_relationship(persona, contact_id=person_cid),
            emotion_trend=self._get_emotion_tracker(persona),
            # 对方**自己分享过的事**：群/私聊都按人取。PromptBuilder 在群里
            # 会压掉 episodic/raw memory，只留这块画像事实。
            user_profile=self._get_user_profile(persona, contact_id=person_cid),
            episodic=self._get_episodic(persona, contact_id=cid),
            owner_id=cid,
            trust_tier=tier,
            sender_id=sender_id,
            sender_name=str(sp.get("sender_name") or ""),
            is_group=is_group,
            group_id=raw_group,
            at_self=bool(sp.get("at_self")),
            conversation_contact_id=cid,
            person_contact_id=person_cid,
            owner_facts=self._get_owner_facts(persona),
            # 主人路径一次 SQL 都不多查：主人不需要从系统提示里知道"我认识谁"，
            # 而且主人路径的提示必须逐字节不变（G-11）。
            acquaintances=([] if is_owner else
                           self._list_acquaintances(
                               persona, person_cid,
                               group_id=raw_group if is_group else "")),
        )

    def _current_person_scope(self, persona: str):
        """人物级状态（关系/画像）的键 —— 群聊里是发言人，不是群 id。"""
        cid = self._current_contact_scope(persona)
        sp = getattr(self, "_current_speaker_meta", None) or {}
        if not sp or not cid or not str(cid).startswith("qq:group:"):
            return cid
        try:
            tier = int(sp.get("trust_tier")) \
                if sp.get("trust_tier") is not None else None
        except (TypeError, ValueError):
            tier = None
        if tier == 0:
            return self._owner_contact_id(persona)
        return str(sp.get("sender_id") or "") or cid

    def _list_acquaintances(self, persona: str, current_cid: str,
                            group_id: str = ""):
        """她在这条人设线上认识的人 —— 给系统提示的「你认识的人」段用

        三道过滤都是**必要性**不是洁癖：
        - 当前对话者本人：不能让 A 在自己的提示里读到"A 的档案"
        - 主人行：主人就是对面那个人，列进"我认识的人"是自指
        - 无名行：`qq:12345` 念出来比不说更怪，宁可跳过

        群里再加一道：只列**也在同一个群认识的人**，不把别的群/私聊的
        人名带给这一群人。
        """
        try:
            from ...services.contact_registry import ContactRegistry, owner_id
            rows = ContactRegistry(self.storage).list_for_persona(persona)
        except Exception:  # noqa: BLE001 - 档案库坏了不该让她开不了口
            return []
        out = []
        owner_cid = owner_id(persona)
        for row in rows:
            rid = row.get("id") or ""
            if not rid or rid == current_cid or rid == owner_cid:
                continue
            if row.get("trust_tier") == TIER_OWNER:
                continue
            if not str(row.get("display_name") or "").strip():
                continue
            if group_id and str(row.get("met_via") or "") != f"group:{group_id}":
                continue
            out.append(row)
            if len(out) >= MAX_ACQUAINTANCES:
                break
        return out

    def _current_contact_scope(self, persona: str):
        """当前对话者的 contact_id（None = 主人）—— 给"每人一份"的服务取件用

        与 `_current_contact_context` 的区别：那个返回**装配好的**上下文（没有就
        None），这个只返回**键**。`get_ai_response` 里那些服务更新（画像/关系/
        情景）需要键，而不是上下文对象 —— 否则 A 说的话会写进主人的画像里。

        两个来源，先显式后隐含：
        1. `set_current_contact()` 显式设过的（QQ 侧每条消息进来设一次）
        2. **当前会话自己 metadata 里的 contact_id** —— 兜底。会话是按
           `switch_persona(persona, contact_id=...)` 建的，它自己就记得这是谁；
           只认第一个来源的话，任何一条忘了调的路径都会把陌生人的话记进主人画像。
        主人（桌面端）两条都空 → 返回 None → 所有 getter 走老键，逐字节不变。
        """
        explicit = getattr(self, "_current_contact_id", None)
        if explicit:
            return explicit
        session = getattr(self, "current_session", None)
        metadata = getattr(session, "metadata", None) or {}
        return metadata.get("contact_id") or None

    # ── 出站投递（B2.1）────────────────────────────────────────

    def get_qq_reply_sink(self, persona: str = None):
        """惰性建一个回复投递器（只往 outbox 写，不发）。

        **只有 QQ 会话才需要它**：桌面端的回复直接在本地气泡里显示，
        没有"发送"这一步。所以 sink 是按需创建的，而不是 `__init__` 里
        塞一个 —— 那会让桌面端也持有 outbox 依赖。

        `persona` 参数（2026-11-04 修「她没回我」）：sink 身上盖的
        `_bridge` 戳决定**哪个号的发送器认领这条回复**。不传就退回
        "当前会话的人设"—— 但 QQ 侧 `qq_responder.handle()` 是先取 sink
        再 `switch_persona()`，那一刻 current_session 还是上一个角色
        （或 None → 兜底"银狼"）。真机上大肥鱼的回话就这样被盖成银狼戳：
        `status=approved / sent_at=null`，银狼的发送器认领了它、而银狼号
        （6700）根本没连 NapCat，于是永远发不出去。改成由调用方显式传入
        人设后，戳与发送器才对得上。
        """
        if persona is None:
            # 人设必须从**当前会话**取: QQ 侧每条消息进来前都会
            # `switch_persona(persona, contact_id)` 切会话, 这里跟着走就不会串。
            session = getattr(self, "current_session", None)
            persona = getattr(session, "persona_id", None) or "银狼"
        else:
            persona = str(persona).strip() or "银狼"
        sink = getattr(self, "_qq_reply_sink", None)
        # 戳对了才复用 —— 缓存一个盖错戳的 sink 比不缓存更糟。
        if sink is not None and getattr(sink, "_persona", None) == persona:
            return sink
        try:
            from ...services.contact_registry import ContactRegistry
            from ...services.outbox import Outbox
            from ...services.qq_sender import QqReplySink
            # L1 白名单 / L2 好友开关 / 群聊开关：配置在 qq_bridge 段。
            # mode==L1 传名单，mode==L2 传「只对好友全自动」开关，L0 全 None
            # （一个字节的行为都不变）。改配置后重启生效，与 validate 口径一致。
            #
            # **取配置要走 `_get_config()`，不能读 `self.config_manager`**：
            # ChatManager 把构造时注入的 ConfigManager 存进 `self._cfg`
            # （chat_manager.py:221），根本没有 `config_manager` 这个属性。
            # 2026-10-23 真机验证抓到的正是这一处 —— 读不到配置时 `raw` 恒 `{}`，
            # `group_autonomy` 于是恒 False，群里说话永远停在 pending。
            # 门禁当初测绿是因为假件用 SimpleNamespace 注入了这个不存在的属性。
            # `config_manager` 仍作兜底：老测试与外部替身是按这个名字打的。
            auto_approve_uins = None
            group_autonomy = False
            full_auto_friends = False
            try:
                cfg = None
                try:
                    getter = getattr(self, "_get_config", None)
                    if callable(getter):
                        cfg = getter()
                except Exception:  # noqa: BLE001 - 取不到就走下面的兜底
                    cfg = None
                if cfg is None:
                    cfg = getattr(self, "config_manager", None)
                # 2026-11-03 多开：同一个 settings.json 里可能躺着好几个号的
                # 配置，而这里要的是「**现在说话的这个角色**绑的那个号」——
                # 拿错一条的后果是她的 L1/L2 放权跟着别人的设置走。
                from ...services.qq_bridge import raw_settings_for_persona
                raw = raw_settings_for_persona(cfg, persona)
                mode = str(raw.get("mode") or "L0")
                if mode == "L1":
                    auto_approve_uins = {
                        s.strip()
                        for s in str(raw.get("l1_allow") or "").split(",")
                        if s.strip()
                    }
                elif mode == "L2":
                    # L2 没有名单可读：好友列表由 QqBridge 连上 NapCat 后
                    # 现拉进 `qq_friends` 缓存，sink 那一刻查缓存（fail closed，
                    # 没拉到时一律退回人工审）。
                    full_auto_friends = True
                # 群聊自由发言是**独立开关**：它不看 mode（私聊放权与群里
                # 说话是两个场子），只看自己那一项。
                group_autonomy = bool(raw.get("group_autonomy"))
            except Exception:
                auto_approve_uins = None
                group_autonomy = False
                full_auto_friends = False
            sink = QqReplySink(Outbox(self.storage),
                               ContactRegistry(self.storage), persona,
                               auto_approve_uins=auto_approve_uins,
                               group_autonomy=group_autonomy,
                               full_auto_friends=full_auto_friends)
            self._qq_reply_sink = sink
            return sink
        except Exception:
            return None

    def _route_reply_outbound(self, content: str, persona: str, pacing=None):
        """回复落地时投进 outbox 等主人审。桌面端（scope=None）直接返回。"""
        scope = self._current_contact_scope(persona)
        if not scope or not str(scope).startswith("qq:"):
            return
        sink = self.get_qq_reply_sink(persona)
        if sink is None:
            return
        sink.submit_reply(scope, content, pacing=pacing)

    def _note_sticker_usage(self, message, persona: str):
        """她把 [sticker:x] 真发出去了才记一笔（同图冷却 / 连发抑制要用）

        只挂在新生成的回复后面，不挂在显示路径上：历史消息重建时也会解析标签，
        但那是"回看"，不是"刚发过" —— 混在一起会让重开一次应用就把冷却刷满。
        """
        try:
            from ...services.sticker_service import record_reply_turn
            cid = self._current_contact_scope(persona)
            evidence = (getattr(message, "metadata", None) or {}).get("reply_evidence") or {}
            turn_id = evidence.get("turn_id") or str(message.timestamp)
            record_reply_turn(persona, cid, turn_id, message.content)
        except Exception:
            logger.warning("表情包轮次未登记", exc_info=True)
        # 回访闭环对账（2026-10-27）也挂这里：本方法是三条回复路径
        # （主路 + 流式 + 流式兜底）落库时**唯一**共同经过的锚点 —— 对账
        # 必须在"回复已定稿(clean)落库"的时刻，LOC 棘轮也不许 chat_manager
        # 再长行。失败只少强化一次，不碰回复。
        try:
            self._confirm_memory_usage(
                getattr(message, "content", "") or "", persona,
                (getattr(message, "metadata", None) or {}).get("reply_evidence"))
        except Exception:
            pass

    def _current_contact_context(self, persona: str):
        """按"此刻在跟谁说话"装配 —— 找不到就返回 None（= 走老路径）

        返回 None 而不是"主人的 ContactContext"，是为了让桌面端真正走
        `build()` 里那条**完全没碰过**的分支：连 `is_owner` 判断都不执行。
        """
        cid = self._current_contact_scope(persona)
        if not cid:
            return None
        return self.build_contact_context(
            persona, cid, speaker=getattr(self, "_current_speaker_meta", None))
