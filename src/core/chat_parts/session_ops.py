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

        B1 P1: contact_id 给值时按「人设 × 联系人」找；None 只查主人会话。"""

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

        import threading
        worker = getattr(self, "_maintenance_worker", None)
        if worker and worker.is_alive():
            return False
        persona_id = self.current_session.persona_id if self.current_session else None
        self._maintenance_worker = threading.Thread(target=self._run_maintenance, args=(persona_id,),
                                                    daemon=True, name="chat-maintenance")
        self._maintenance_worker.start()
        return True

    def _run_maintenance(self, persona_id):
        try:

            result = self.storage.auto_backup_all()

            logger.info(f"已自动备份 {result['saved']} 个会话")

        except Exception as e:

            logger.warning(f"自动备份失败: {e}")

            return False

        # 记忆巩固：同频合并相似记忆 + 清理低价值记忆

        if persona_id:

            try:

                from ...services.memory_consolidator import MemoryConsolidator

                consolidator = MemoryConsolidator()

                report = consolidator.consolidate(

                    persona_id, self.storage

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



    def _valid_desktop_session(self, session, persona_name=None):
        return (session is not None
                and session.persona_id in self.persona_manager.get_persona_names()
                and not (session.metadata or {}).get("contact_id")
                and (persona_name is None or session.persona_id == persona_name))

    def remember_desktop_session(self, session=None):
        """一次写入确切会话与角色；失败时不留下半份内存状态。"""
        session = session or self.current_session
        if not self._valid_desktop_session(session):
            raise ValueError("目标不是有效的桌面会话")
        cfg = self._get_config()
        old = (cfg.config.last_persona, cfg.config.last_session_id)
        cfg.config.last_persona, cfg.config.last_session_id = session.persona_id, session.id
        try:
            cfg.save_config()
        except Exception:
            cfg.config.last_persona, cfg.config.last_session_id = old
            raise
        if not hasattr(self, "_desktop_last_sessions"):
            self._desktop_last_sessions = {}
        self._desktop_last_sessions[session.persona_id] = session.id

    def select_desktop_session(self, session):
        if not self._valid_desktop_session(session):
            raise ValueError("目标会话不存在、角色已失效或属于外部通道")
        self.remember_desktop_session(session)
        self.current_session = session
        self._current_contact_id = None
        self._current_speaker_meta = None
        return session

    def _save_desktop_current(self):
        if self.current_session and not self.storage.save_session(self.current_session):
            raise OSError("当前会话保存失败，尚未切换")

    def switch_desktop_persona(self, persona_name):
        """桌面只恢复本地会话；外部通道继续使用 switch_persona。"""
        if persona_name not in self.persona_manager.get_persona_names():
            raise ValueError("角色已失效")
        self._save_desktop_current()
        session_id = getattr(self, "_desktop_last_sessions", {}).get(persona_name)
        session = self.storage.load_session(session_id) if session_id else None
        if not self._valid_desktop_session(session, persona_name):
            session = self.storage.load_recent_desktop_session(persona_name)
        if session is None:
            session = self._build_session(persona_name)
            if not self.storage.save_session(session):
                raise OSError("新会话保存失败")
        return self.select_desktop_session(session)

    def new_desktop_session(self, title=None):
        self._save_desktop_current()
        names = self.persona_manager.get_persona_names()
        persona = self.current_session.persona_id if self.current_session else names[0]
        session = self._build_session(persona, title)
        if not self.storage.save_session(session):
            raise OSError("新会话保存失败")
        return self.select_desktop_session(session)

    def ensure_initial_session(self):
        if self.current_session:
            return
        cfg = self._get_config()
        session_id = getattr(cfg.config, "last_session_id", "")
        session = self.storage.load_session(session_id) if session_id else None
        if self._valid_desktop_session(session):
            self.select_desktop_session(session)
            return
        available = self.persona_manager.get_persona_names()
        if not available:
            raise ValueError("没有可用角色")
        persona_name = cfg.config.last_persona or cfg.config.default_persona
        if persona_name not in available:
            persona_name = available[0]
        self.switch_desktop_persona(persona_name)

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
