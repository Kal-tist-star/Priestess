"""chat_manager 拆分批 4：C2 会话管理（人设切换 / 备份 / 建会话 / 标题）

从 src/core/chat_manager.py 逐字节搬出，逻辑零改动。
见 docs/superpowers/plans/2026-10-03-chatmanager-split.md。
唯一例外同批 1：函数级相对导入的 `..` 加深一级为 `...`（本片在 chat_parts/ 下）。
"""

import uuid

from ...models.chat_message import ChatSession
from ...utils.logger import get_logger

logger = get_logger(__name__)

# 每写满多少轮回复触发一次全量备份 + 记忆巩固。
# 提成模块常量是为了门禁能直接引用，不用在测试里写字面量 50。
BACKUP_EVERY = 50


class SessionOpsMixin:

    # ---------------------------------------------------------

    # 人设切换与会话管理

    # ---------------------------------------------------------



    def switch_persona(self, persona_name: str, contact_id: str = None) -> ChatSession:

        """切换到指定人设的会话（保存当前→加载/创建目标）

        B1 P1: contact_id 给值时按「人设 × 联系人」找；None 走今天的老路径。"""

        # 发言人身份只属于上一条消息。切会话后不清理，下一条桌面/别的群消息
        # 会捡到上一个人的 sender_id 去认关系。
        self._current_speaker_meta = None

        if self.current_session:

            self.storage.save_session(self.current_session)

            # 注意：备份**不**在这里触发。切人设是低频事件，而备份该跟"写了多少轮"
            # 挂钩 —— 触发点已挪到 _run_post_reply_fanout 的轮次计数里，
            # 见 note_exchange_and_maybe_backup()（2026-10-24）。



        session = self.storage.load_latest_session_by_persona(persona_name, contact_id=contact_id)

        if session:

            logger.info(f"已加载人设「{persona_name}」的会话，共 {len(session.messages)} 条消息")

        else:

            session = self._build_session(persona_name, contact_id=contact_id)

            self.storage.save_session(session)

            logger.info(f"为人设「{persona_name}」创建新会话")



        self.current_session = session

        return session



    def _auto_backup_if_needed(self, exchange_count: int = None):

        """每满 BACKUP_EVERY 轮回复做一次全量备份 + 记忆巩固。

        2026-10-24 修：原实现自己维护 `_exchange_count` 并在 `switch_persona()`
        里被调用 —— 计数在"每轮回复"增长、检查却在"切人设"发生，两个时机错位，
        只要不切人设就**永远不备份**（实测 data/backups/chats.db 停更 5 个月）。
        现在计数归 `_run_post_reply_fanout` 维护（它每轮回复都会跑），
        由那里把最新轮次传进来；本方法只负责"到点没到点"的判断。
        """

        if exchange_count is None:

            exchange_count = getattr(self, '_exchange_count', 0)

        # 轮次 0 时取模也成立，必须显式排除，否则「刚起步」就备份一次
        if not exchange_count or exchange_count % BACKUP_EVERY != 0:

            return False

        try:

            result = self.storage.auto_backup_all()

            logger.info(f"已自动备份 {result['saved']} 个会话")

        except Exception as e:

            logger.warning(f"自动备份失败: {e}")

            return False

        # 记忆巩固：同频合并相似记忆 + 清理低价值记忆

        if self.current_session:

            try:

                from ...services.memory_consolidator import MemoryConsolidator

                consolidator = MemoryConsolidator()

                report = consolidator.consolidate(

                    self.current_session.persona_id, self.storage

                )

                if report.get("merged") or report.get("pruned"):

                    logger.info(f"记忆巩固完成: 合并{report['merged']}对, 清理{report['pruned']}条")

            except Exception:

                pass

        return True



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



    def _build_session(self, persona_name: str, title: str = None,
                       contact_id: str = None) -> ChatSession:

        """新建会话。B1 P1: contact_id 只写进 metadata —— `persona_id` 必须仍是
        **角色名**（改成 contact_id 会让 `load_latest_session_by_persona` 全线失效）。"""

        return ChatSession(id=str(uuid.uuid4()), title=title or f"与{persona_name}的对话",
                           persona_id=persona_name,
                           metadata={"contact_id": contact_id} if contact_id else {})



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
