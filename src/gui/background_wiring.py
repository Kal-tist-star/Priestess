"""主窗口 — 后台接线 mixin（从 main_window 拆分）

QQ 桥接 / 发信器 / 自我形象同步、微信自动连接、生活时钟 —— 这四件都是
「窗口起来之后自己跑起来」的接线。共同约定: **失败一律吞掉并写日志**,
起不来不该影响桌面端正常聊天。

所以这里全部走**方法内延迟 import**: 桥接/时钟的模块在不用时才不被拉进
启动路径, 也避免 mixin 与 services 之间的循环(services 侧有回指 chat_manager
的构建函数)。方法体保持搬移前的逐字节形态。
"""


class BackgroundWiringMixin:
    """启动后的后台接线：微信 / QQ 桥接 / 生活时钟"""

    def _auto_start_wechat(self):
        """启动时自动连接微信"""
        try:
            if not self._wechat_ctrl.is_running:
                # setChecked(True) 会触发 toggled 信号 → _handle_wechat_toggle → start()
                # 不需要再直接调用 start()，否则会启动两次
                self.chat_view.wechat_btn.setChecked(True)
        except Exception:
            pass

    def _auto_start_qq_bridge(self):
        """启动 QQ 桥接（NapCat 反向 WS）。B2.0 只收不发。

        失败一律吞掉：桥接起不来不该影响桌面端正常聊天 —— 她先能用最要紧，
        QQ 是附加通道。真实原因写日志。
        """
        try:
            import asyncio
            from ..services.qq_bridge import build_bridge
            bridge = build_bridge(self.config_manager, self.chat_manager)
            if bridge is None:
                return
            self._qq_bridge = bridge
            self._qq_last_connections = 0
            # B2.2: 收藏表情同步要先建 —— 发送器要拿它的 `face_by_tag`
            # 才能把表情包发成原生 mface（而不是一张图片）。
            try:
                from ..services.sticker_sync import StickerSync
                persona = getattr(bridge.settings, "persona", "") or \
                    self._current_persona_name()
                self._qq_sticker_sync = StickerSync(bridge, persona)
            except Exception:
                self._qq_sticker_sync = None
            # B2.1: 发送器跟着桥一起建 —— 它要 outbox 与 settings, 单例挂窗口上,
            # 审核面板批准后由 _drain_qq_outbox 驱动它把话送出去
            try:
                from ..services.outbox import Outbox
                from ..services.qq_sender import QqSender
                sticker_sync = getattr(self, "_qq_sticker_sync", None)
                self._qq_sender = QqSender(
                    bridge, Outbox(self.chat_manager.storage), bridge.settings,
                    sticker_faces=(sticker_sync.face_by_tag
                                   if sticker_sync is not None else None))
            except Exception:
                self._qq_sender = None
            asyncio.ensure_future(bridge.start())
            # B2.3: 同步器跟着桥一起建。桥没起来时它不启动（下面那一行
            # 才会 start 定时器），所以断线期不会有任何空转的网络动作。
            try:
                from ..services.qq_profile_sync import QqProfileSync, SYNC_INTERVAL_S
                persona = getattr(bridge.settings, "persona", "") or \
                    self._current_persona_name()
                self._qq_profile_sync = QqProfileSync(
                    bridge, self.chat_manager._get_persona_self(persona))
                self._qq_profile_timer.start(int(SYNC_INTERVAL_S * 1000))
            except Exception:
                self._qq_profile_sync = None
        except Exception as exc:
            self._qq_bridge = None
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("QQ 桥接启动失败: %s", exc)
            except Exception:
                pass

    def _sync_qq_profile(self):
        """每 30 秒推一次本地改动；每 5 分钟拉一次 QQ 侧状态记 drift。

        ``sync_once`` 在没改动时不发任何 action；``pull`` 读不到 ``get_user_status``
        时也只打一条 debug —— 每 30 秒一次日志会把真正的问题淹掉，所以拉取
        压到 5 分钟一次，且首次运行就拉（接口通不通，启动后 30 秒内可见）。
        """
        # B2.4：先看桥是不是刚从"断"变"通"，断了就把积压的 approved 补发。
        self._check_qq_reconnect()
        # L1：自动放行的行不会有人点审核面板 —— 每轮同步钟都让发送器
        # 扫一眼。没有 approved 行时 `claim_next` 立刻返回 None，开销只是
        # 一次 SQLite 查询。断着的时候 `_drain_qq_outbox` 自己会挡。
        self._drain_qq_outbox()
        sync = getattr(self, "_qq_profile_sync", None)
        if sync is not None:
            try:
                import asyncio
                asyncio.ensure_future(self._qq_sync_tick(sync))
            except Exception:
                pass
        # B2.2：表情台账与形象同步器分开跑 —— 后者建不起来时台账仍应对账。
        self._qq_sticker_rounds = getattr(self, "_qq_sticker_rounds", 0) + 1
        if self._qq_sticker_rounds % 10 == 1:
            try:
                import asyncio
                asyncio.ensure_future(self._qq_sticker_tick())
            except Exception:
                pass

    async def _qq_sync_tick(self, sync):
        await sync.sync_once()
        self._qq_sync_rounds = getattr(self, "_qq_sync_rounds", 0) + 1
        if self._qq_sync_rounds % 10 == 1:
            await sync.pull()

    async def _qq_sticker_tick(self):
        """每 5 分钟对一次收藏表情台账（B2.2）。

        **台账必须有人填**：发送器只从 `StickerSync.face_by_tag` 读，
        台账空着的话表情永远发成图片。这里不另起定时器 —— 借用已有的
        30 秒同步钟（每 10 轮 = 5 分钟），少一个心跳少一处竞态。

        它挂在 `_sync_qq_profile` 上而**不是** `_qq_sync_tick` 里：
        后者只在自我形象同步器建起来时才会跑，而台账与那个同步器无关 ——
        形象同步失败不该连带表情也永远同步不到。

        失败一律吞掉：对账失败不该影响聊天，下次 5 分钟后再试。
        """
        stickers = getattr(self, "_qq_sticker_sync", None)
        if stickers is None:
            return
        try:
            await stickers.sync_once()
        except Exception as exc:  # noqa: BLE001
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("收藏表情同步失败: %s", exc)
            except Exception:
                pass

    def _start_life_clock(self):
        """起生活时钟：先补算离线空白，再开 60 秒轮询。

        **两步的顺序不能反**：先 catch_up 再 start 定时器，否则定时器的第一次
        `due()` 会看见"上次是三天前"而立刻 tick 一条 —— 于是三天的空白被压成
        一条"刚才在打排位"，补算的白做了。
        """
        try:
            import asyncio
            from ..services.life_clock import LifeClock
            names = []
            try:
                names = [p.name for p in self.persona_manager.get_all_personas()]
            except Exception:
                names = []
            if not names:
                pid = getattr(self.chat_manager.current_session, "persona_id", None)
                names = [pid] if pid else ["银狼"]
            self._life_clocks = [LifeClock(self.chat_manager, n) for n in names]
            for clock in self._life_clocks:
                # catch_up 内部已吞掉 LLM 失败；这里再兜一层，生活推进失败
                # 不该弹出任何 UI（她"今天没动"比"桌面端报错"轻得多）
                asyncio.ensure_future(self._safe_catch_up(clock))
            self._life_timer.start(60000)
        except Exception as exc:
            self._life_clocks = []
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("生活时钟启动失败: %s", exc)
            except Exception:
                pass

    @staticmethod
    async def _safe_catch_up(clock):
        try:
            await clock.catch_up()
        except Exception:
            pass

    def _check_life_clocks(self):
        """60 秒一拍：到点的时钟各推进一步（没到点的一次 API 都不发）"""
        import asyncio
        for clock in list(getattr(self, "_life_clocks", []) or []):
            try:
                if not clock.due():
                    continue
                asyncio.ensure_future(self._safe_tick(clock))
            except Exception:
                continue

    @staticmethod
    async def _safe_tick(clock):
        try:
            await clock.tick()
        except Exception:
            pass
