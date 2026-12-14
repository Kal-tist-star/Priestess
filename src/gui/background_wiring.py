"""主窗口 — 后台接线 mixin（从 main_window 拆分）

QQ 桥接 / 发信器 / 自我形象同步、生活时钟 —— 这四件都是
「窗口起来之后自己跑起来」的接线。共同约定: **失败一律吞掉并写日志**,
起不来不该影响桌面端正常聊天。

所以这里全部走**方法内延迟 import**: 桥接/时钟的模块在不用时才不被拉进
启动路径, 也避免 mixin 与 services 之间的循环(services 侧有回指 chat_manager
的构建函数)。方法体保持搬移前的逐字节形态。
"""


class BackgroundWiringMixin:
    """启动后的后台接线：QQ 桥接 / 生活时钟"""

    def _auto_start_qq_bridge(self):
        """启动 QQ 桥接（NapCat 反向 WS）。B2.0 只收不发。

        批次 2a（2026-10-24）：QQ 半边默认交给**无头 core 宿主**
        （puresis_core.py）—— 窗口关了她还在。`core.enabled=false`
        是回退开关：GUI 回到今天的一体式行为（旧路径保留到批次 2
        真机验收后删除）。core 模式下 GUI 不建桥/发送器：审核面板
        照常写库，core 每拍（≤30s）补发。

        失败一律吞掉：桥接起不来不该影响桌面端正常聊天 —— 她先能用最要紧，
        QQ 是附加通道。真实原因写日志。
        """
        # 工具权限先于桥：settings.tools → tools.spec 的进程内 effective 状态。
        # 放在这里而不是 main_window.__init__：main_window 有 LOC 棘轮。
        try:
            from ..services import permissions as _tool_permissions
            _perm = _tool_permissions.apply_from_config(self.config_manager)
            import logging as _logging
            _logging.getLogger(__name__).info(
                "GUI 工具权限 groups=%s allow_destructive=%s",
                ",".join(_perm.groups) or "(none)", _perm.allow_destructive)
        except Exception:
            pass
        # 定时任务允许 confirm 级工具时必须由桌面主人点头；QQ/core 没有
        # 这个回调 ⇒ 它们只能建 safe-only 任务。
        try:
            self.chat_manager.future_task_policy_confirm = \
                self._confirm_future_task_policy
        except Exception:
            pass
        try:
            if self._core_host_enabled():
                self._qq_bridge = None   # core 模式下 GUI 无桥：审核面板/旧 drain 全部自然 no-op
                # GUI 侧工具循环没有本地桥；本地改动由 core 的 30 秒形象 tick
                # 兜底（跨进程刷新见 PersonaSelf._ensure_fresh）。
                self.chat_manager.qq_bridge = None
                self.chat_manager.qq_profile_sync = None
                self._start_core_host()
                return
        except Exception:
            pass  # 探测失败不挡旧路径 —— 但下面会照常走 GUI 内桥接
        try:
            import asyncio
            from ..services.qq_bridge import build_bridges
            bridges = build_bridges(self.config_manager, self.chat_manager)
            if not bridges:
                return
            # 2026-11-03 多开：`_qq_bridge` 仍是**主桥**（第一个），审核面板
            # / 旧 drain 全从它取，语义不动；全部桥放 `_qq_bridges`。
            bridge = bridges[0]
            self._qq_bridges = list(bridges)
            self._qq_bridge = bridge
            # 工具改完本地 PersonaSelf 后要能立刻推 QQ（2026-10-27）：
            # `tool_reply` 从 ChatManager 上取桥与同步器塞进 ToolContext。
            self.chat_manager.qq_bridge = bridge
            try:
                self.chat_manager.qq_bridges = list(bridges)
            except Exception:
                pass
            self._qq_last_connections = 0
            # B2.2: 收藏表情同步器。它把本地表情包推进 QQ 收藏（手机 QQ 里
            # 也能选），并给收藏里那些她发得出去的图写上描述。**发送链路
            # 不依赖它** —— 出站一律发本地图片，理由见 qq_sender 模块头。
            try:
                from ..services.sticker_sync import StickerSync
                persona = getattr(bridge.settings, "persona", "") or \
                    self._current_persona_name()
                self._qq_sticker_sync = StickerSync(bridge, persona)
            except Exception:
                self._qq_sticker_sync = None
            # B2.1: 发送器跟着桥一起建 —— 它要 outbox 与 settings, 单例挂窗口上,
            # 审核面板批准后由 _drain_qq_outbox 驱动它把话送出去
            #
            # 2026-11-03 多开：**每个号一个发送器**，`_qq_sender` 仍指主桥那个
            # （老调用方零改动），全部放 `_qq_senders`。共用一张 outbox，
            # 靠 `QqSender._accepts` 按 payload 里的 `_bridge` 认领。
            try:
                from ..services.outbox import Outbox
                from ..services.qq_sender import QqSender
                self._qq_senders = []
                for _i, _br in enumerate(bridges):
                    try:
                        self._qq_senders.append(QqSender(
                            _br, Outbox(self.chat_manager.storage),
                            _br.settings, primary=(_i == 0),
                            proactive_for=self.chat_manager._get_proactive))
                    except Exception:
                        self._qq_senders.append(None)
                self._qq_sender = (self._qq_senders[0]
                                   if self._qq_senders else None)
            except Exception:
                self._qq_senders = []
                self._qq_sender = None
            # 每个桥都要 start —— 漏掉哪个，哪个号的 WebSocket 端口就永远
            # 不打开，NapCat 那边只会显示"连不上"（2026-11-03）。
            for _br in bridges:
                asyncio.ensure_future(_br.start())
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
            self.chat_manager.qq_profile_sync = self._qq_profile_sync
            # QQ 侧回复用的是 QqResponder 自己 new 的独立 ChatManager，
            # 上面那次挂载到不了它 —— 必须单独递过去。
            responder = getattr(bridge, "responder", None)
            if responder is not None and hasattr(responder, "attach_profile_sync"):
                responder.attach_profile_sync(bridge, self._qq_profile_sync)
        except Exception as exc:
            self._qq_bridge = None
            try:
                self.chat_manager.qq_bridge = None
                self.chat_manager.qq_profile_sync = None
            except Exception:
                pass
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("QQ 桥接启动失败: %s", exc)
            except Exception:
                pass

    def _core_host_enabled(self) -> bool:
        """core 宿主是否接管 QQ（settings 的 core.enabled，默认 true）。"""
        try:
            cfg = (self.config_manager.get("core", {}) or {})
        except Exception:
            cfg = {}
        return bool(cfg.get("enabled", True))

    def _start_core_host(self):
        """core 模式：探测 → 没活就拉起。GUI 自己不建桥。

        拉起用的是 DETACHED 子进程：GUI 退出/崩溃都不连坐（core_host
        的 spawn_core 里写的三重 creationflags）。探测失败（比如锁目录
        不可读）宁可多拉一次 —— core 入口有 role 锁，第二个实例会自退。
        """
        import logging as _logging
        root = None
        try:
            from ..utils.path_utils import project_root
            root = project_root()
        except Exception:
            from pathlib import Path
            root = Path.cwd()
        try:
            from ..services.core_host import core_running, spawn_core
            if core_running(root):
                _logging.getLogger(__name__).info(
                    "QQ 由 core 宿主接管（已在运行，pid 见 instance-core.lock）")
                return
            spawn_core(root)
        except Exception as exc:
            _logging.getLogger(__name__).warning(
                "core 宿主拉起失败: %s —— QQ 本轮不在线（重启 GUI 会再试）", exc)

    def _sync_qq_profile(self):
        """每 30 秒推一次本地改动；每 5 分钟拉一次 QQ 侧状态记 drift。

        ``sync_once`` 在没改动时不发任何 action；``pull`` 读不到 ``get_user_status``
        时也只打一条 debug —— 每 30 秒一次日志会把真正的问题淹掉，所以拉取
        压到 5 分钟一次，且首次运行就拉（接口通不通，启动后 30 秒内可见）。
        """
        # B2.4：先看桥是不是刚从"断"变"通"，断了就把积压的 approved 补发。
        self._check_qq_reconnect()
        # 收包路径健康：连着 ≠ 收得到（2026-10-28，边沿触发告警在桥内）。
        bridge = getattr(self, "_qq_bridge", None)
        if bridge is not None:
            try:
                bridge.check_receive_health()
            except Exception:  # noqa: BLE001 —— 健康检查失败不拖同步
                pass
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

    # ── 认知心跳（2026-10-30）──
    #
    # 驱动"不依赖消息事件"的那部分状态：内稳态随时间衰减、心情重算。
    # 刻意**不并进** `_life_timer` —— 那个 60 秒一次，里面会调 LLM
    # （`LifeClock.catch_up`），降到 20 秒等于把生活模拟的调用量翻三倍。
    # 两个时钟职责不同：生活时钟管"她今天干了什么"，认知心跳管"她现在累不累"。
    #
    # 不落盘也刻意分开：tick 只标脏，每 15 拍（=5 分钟）flush 一次。
    # 20 秒写一次 json 是纯 IO 浪费，而丢几分钟的衰减没人看得出来。

    _COGNITIVE_TICK_MS = 20000
    _COGNITIVE_FLUSH_EVERY = 15

    def _start_cognitive_loop(self):
        """起认知心跳。失败一律吞掉 —— 心跳起不来只是"她不会累"，不是故障。"""
        from PyQt6.QtCore import QTimer
        try:
            self._cognitive_ticks = 0
            self._cognitive_timer = QTimer(self)
            self._cognitive_timer.timeout.connect(self._tick_cognitive)
            self._cognitive_timer.start(self._COGNITIVE_TICK_MS)
        except Exception as exc:
            try:
                import logging as _logging
                _logging.getLogger(__name__).warning("认知心跳启动失败: %s", exc)
            except Exception:
                pass

    def _cognitive_personas(self):
        """要 tick 的人设名 —— 与生活时钟同一条取法。"""
        try:
            names = [p.name for p in self.persona_manager.get_all_personas()]
        except Exception:
            names = []
        if not names:
            pid = getattr(self.chat_manager.current_session, "persona_id", None)
            if pid:
                names = [pid]
        return names

    def _tick_cognitive(self):
        names = self._cognitive_personas()
        for name in names:
            try:
                self.chat_manager._get_homeostasis(name).tick()
            except Exception:
                pass
        self._cognitive_ticks = getattr(self, "_cognitive_ticks", 0) + 1
        if self._cognitive_ticks % self._COGNITIVE_FLUSH_EVERY == 0:
            self._flush_homeostasis(names)

    def _flush_homeostasis(self, names=None):
        """把积攒的内稳态落盘。退出时也调一次。"""
        for name in (names if names is not None else self._cognitive_personas()):
            try:
                self.chat_manager._get_homeostasis(name).flush()
            except Exception:
                pass

    def _wire_pet_homeostasis(self):
        """把桌宠的"自己玩/自己歇"接到内稳态上。

        没有这条线，内稳态是个只出不进的池子：聊天扣能量、时间扣新鲜感，
        而恢复只有"深夜睡着"一条窄路，跑一天下来她永远是累的 —— 那情绪就
        不再是"她此刻的状态"，只是"装了多少小时"。
        """
        overlay = getattr(self, "pet_overlay", None)
        if overlay is None or not hasattr(overlay, "set_activity_hook"):
            return
        cm = getattr(self, "chat_manager", None)
        if cm is None:
            return

        def _hook(kind):
            name = getattr(overlay, "persona", lambda: None)()
            if not name:
                return
            cm._get_homeostasis(name).satisfy(kind)

        overlay.set_activity_hook(_hook)

    def _start_life_clock(self):
        """起生活时钟：先补算离线空白，再开 60 秒轮询。

        批次 2b（2026-10-25）：core 模式下生活时钟**归 core 宿主** ——
        GUI 关掉她的人生继续走（这正是 A 线"她有自己的时钟"的完整形态）。
        `core.enabled=false` 的回退模式下仍走本进程的旧路径（语义不变）。

        **两步的顺序不能反**：先 catch_up 再 start 定时器，否则定时器的第一次
        `due()` 会看见"上次是三天前"而立刻 tick 一条 —— 于是三天的空白被压成
        一条"刚才在打排位"，补算的白做了。

        2026-10-26 起顺手在这里把「到点提醒」那一拍也起起来：它**不归 core**
        （应用内出口只有桌面端有），core 模式下同样要跑，所以放在这个分支
        之前，与生活时钟归谁无关。定时任务同一道理（2026-10-28）：桌面投递
        只有 GUI 有，core 模式下也要扫。
        """
        self._start_reminders()
        self._start_future_tasks()
        # 认知心跳跟着生活时钟一起起（2026-10-30）。它**不调 LLM**，也**不在这里
        # 立刻 tick** —— 第一次 tick 要等 20 秒，那时下面的 catch_up 早跑完了，
        # 所以顺序不影响结果。放这一行而不是 main_window 里再挂一个
        # QTimer.singleShot，是为了守住"MainWindow 延迟回调数量不许再涨"那条红线。
        try:
            self._start_cognitive_loop()
        except Exception:
            pass
        try:
            self._wire_pet_homeostasis()
        except Exception:
            pass
        try:
            if self._core_host_enabled():
                self._life_clocks = []
                import logging as _logging
                _logging.getLogger(__name__).info(
                    "生活时钟由 core 宿主推进（GUI 关闭不冻结）")
                return
        except Exception:
            pass  # 探测失败回落旧路径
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
            self._start_qzone_publishers()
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
                schedule = getattr(clock, "schedule_daily", None)
                if schedule:
                    schedule()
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

    # ── B4 发说说 ──

    def _start_qzone_publishers(self):
        """B4 发说说：**一个号一个**发说说器，5 分钟问一次。

        **bridge 没起来就什么都不建** —— 发送链路只有 `bridge.call_action`
        一条，没桥等于只会白调 LLM。桥晚到时不补建：用户让 QQ 桥起来的那
        一次会重启整个后台装配，这里宁可少发一条也不留没有出口的定时器。

        主人定的规矩（2026-11-03）：「不同的人有不同账号，而且只能用自己的
        账号发信息」。所以按桥遍历、每个号建自己的发说说器；共用主桥就会
        让大肥鱼的说说发到银狼的空间。
        """
        bridges = [b for b in (getattr(self, "_qq_bridges", None) or [])
                   if b is not None]
        if not bridges:
            one = getattr(self, "_qq_bridge", None)
            bridges = [one] if one is not None else []
        self._qzone_publishers = []
        if not bridges:
            return
        try:
            from ..services.qzone_publisher import QzonePublisher, qzone_options
            from PyQt6.QtCore import QTimer
            # 定时器建在这里而不是 main_window.__init__：main_window 有 LOC
            # 棘轮（只许下降），这件事全部收在 mixin 里，窗口一行不加。
            if getattr(self, "_qzone_timer", None) is None:
                self._qzone_timer = QTimer(self)
                self._qzone_timer.timeout.connect(self._check_qzone_publishers)
            cfg = {}
            try:
                cfg = self.config_manager.get("qzone", {}) or {}
            except Exception:
                cfg = {}
            # 说说是发到**那个 QQ 号**的空间：人设取 bridge.settings.persona，
            # 不是桌面当前会话人设（桌面可能在跟普瑞塞斯聊天，QQ 号是银狼）。
            opts = qzone_options(cfg)
            pubs = []
            for bridge in bridges:
                name = ""
                try:
                    name = str(getattr(getattr(bridge, "settings", None),
                                       "persona", "") or "")
                except Exception:
                    name = ""
                if not name:
                    try:
                        name = str(getattr(self.chat_manager.current_session,
                                           "persona_id", "") or "")
                    except Exception:
                        name = ""
                if not name:
                    continue          # 不知道是谁的号：不发，别冒名
                pubs.append(QzonePublisher(self.chat_manager, name, bridge,
                                           **opts))
            self._qzone_publishers = pubs
            if not pubs:
                return
            self._qzone_timer.start(300000)
            from PyQt6.QtCore import QTimer as _QT
            _QT.singleShot(3000, self._check_qzone_publishers)
        except Exception as exc:  # noqa: BLE001
            self._qzone_publishers = []
            import logging as _logging
            _logging.getLogger(__name__).warning("发说说启动失败: %s", exc)

    def _check_qzone_publishers(self):
        """5 分钟一拍：到期的人设各发一条（`due()` 不过的一次 API 都不调）。"""
        import asyncio
        pubs = list(getattr(self, "_qzone_publishers", []) or [])
        for pub in pubs:
            try:
                if not pub.due():
                    continue
                asyncio.ensure_future(self._safe_publish(pub))
            except Exception:
                continue

    @staticmethod
    async def _safe_publish(pub):
        try:
            await pub.publish()
        except Exception:  # noqa: BLE001
            pass

    # ── 到点提醒（2026-10-26）────────────────────────────────

    def _start_reminders(self):
        """建表并启动到点提醒的 30 秒一拍。

        **为什么应用内这一拍必须放在 GUI**：应用内出口是"在这个窗口里出现"，
        只有 GUI 有窗口。core 那边只负责 QQ —— 它没有界面，也不该去猜桌面端
        的死活。

        **为什么两个出口不是二选一**：主人定调「应用内和 QQ 都要」。QQ 那句由
        抢到执行权的那方发（`reminders.run_due` 里的 claim），发完把这句话写进
        台账；GUI 每拍扫一遍还没显示过的，补到聊天里。于是窗口关着的时候
        QQ 照响，下次开窗还能看见同一句 —— 而不是只看得到"吃饭"两个字。
        """
        from PyQt6.QtCore import QTimer
        if getattr(self, "_reminder_timer", None) is not None:
            return
        try:
            self._reminder_timer = QTimer(self)
            self._reminder_timer.timeout.connect(self._check_reminders)
            self._reminder_timer.start(30000)
            # 启动 20 秒后再扫第一次：别跟启动期那堆补算抢，也别让窗口刚
            # 出来就被一串过期提醒刷屏（补算在前，提醒在后，顺序看得见）。
            QTimer.singleShot(20000, self._check_reminders)
        except Exception as exc:  # noqa: BLE001
            self._reminder_timer = None
            import logging as _logging
            _logging.getLogger(__name__).warning("到点提醒启动失败: %s", exc)

    def _check_reminders(self):
        """30 秒一拍：先补显示，再决定这一拍由谁去投。"""
        try:
            self._flush_reminder_in_app()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._fire_reminders_if_owning()
        except Exception:  # noqa: BLE001
            pass

    def _flush_reminder_in_app(self):
        """把"已经响过、桌面端还没看见"的提醒补到聊天里。

        QQ 出口由 core（或回退模式下的本进程）发走，`in_app_at` 留空；
        补过一次就标上，重开窗口不会反复冒同一条。
        """
        import asyncio
        from ..services import reminders
        for persona, entry in reminders.pending_in_app():
            text = str(entry.get("text") or "").strip() \
                or reminders._fallback_line(str(entry.get("what") or ""))
            try:
                if persona == self._current_persona_name():
                    self.chat_view.display_ai_response(text)
                else:
                    # 别的人设的那句不往当前会话里塞（会串台），只弹一条
                    # 通知让她知道谁在说什么。
                    self._reminder_notify(persona, text)
            except Exception:  # noqa: BLE001 —— 一条显示失败不拖其余
                continue
            reminders.mark_in_app(persona, str(entry.get("id") or ""))

    def _fire_reminders_if_owning(self):
        """到点的那些：有能力投的人去投，投不到的一方不白抢。

        三种情形：
        · core 模式且 core 活着 → **不抢**。QQ 归 core，本进程只负责上面那次
          补显示（抢了会让 core 拿不到，QQ 就断了）；
        · core 模式但 core 探测不到 → 自己投。窗口开着就是她的出口，总比
          一条都不响强；
        · 回退模式（core.enabled=false）→ 自己投（旧路径的语义）。
        """
        import asyncio
        import os
        if os.environ.get("PURESIS_REMINDER", "1") != "1":
            return
        if self._core_host_enabled():
            try:
                from ..services.core_host import core_running
                from ..utils.path_utils import project_root
                if core_running(project_root()):
                    return   # QQ 归 core，别抢
            except Exception:
                pass   # 探测失败 → 自己投（宁可多想一次，不能一条不响）
        from ..services import reminders

        bridge = getattr(self, "_qq_bridge", None)
        sink = None
        owner_uin = ""
        if bridge is not None:
            try:
                owner_uin = str(getattr(bridge.settings, "owner_uin", "") or "")
                sink = self.chat_manager.get_qq_reply_sink()
            except Exception:
                sink = None

        names = []
        try:
            names = [p.name for p in self.persona_manager.get_all_personas()]
        except Exception:
            names = []
        if not names:
            pid = getattr(self.chat_manager.current_session, "persona_id", None)
            names = [pid] if pid else []

        async def _run():
            for persona in names:
                def _handle(entry, text, _p=persona):
                    # 应用内：先让它在聊天里出现（主人此刻正看着这个窗口）
                    self._reminder_show(str(text))
                    if sink is not None and owner_uin:
                        sink.submit_reply(f"qq:{owner_uin}", str(text))
                    # 已经在这一拍显示过了，别再让下一拍的补显示扫到它
                    try:
                        reminders.mark_in_app(_p, str(entry.get("id") or ""))
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    await reminders.run_due(
                        self.chat_manager.api_client, self.chat_manager.persona_manager,
                        persona, _handle)
                except Exception:  # noqa: BLE001
                    continue

        asyncio.ensure_future(_run())

    def _confirm_future_task_policy(self) -> bool:
        """桌面确认：这个定时任务允许使用 confirm 级工具。

        destructive 仍然永远不允许；这里确认的只是"可以建提醒/改签名/发消息
        这类可逆副作用"。
        """
        try:
            from PyQt6.QtWidgets import QMessageBox
            ok = QMessageBox.question(
                self, "定时任务权限",
                "这个定时任务允许她在后台使用需要确认的工具"
                "（建提醒、改签名、发消息等可逆操作）。\n\n"
                "破坏性工具（跑命令/删文件/执行代码）仍然永远不会开放。\n"
                "允许吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            return ok == QMessageBox.StandardButton.Yes
        except Exception:
            return False

    def _reminder_show(self, text):
        """应用内显示一句提醒。"""
        try:
            self.chat_view.display_ai_response(text)
        except Exception:
            pass
        try:
            self._reminder_notify("", text)
        except Exception:
            pass

    def _reminder_notify(self, persona, text):
        """系统托盘通知 —— 窗口被最小化/压在别的窗口下面时这是唯一看得见的。"""
        try:
            svc = getattr(self, "notification_service", None)
            if svc is None:
                return
            title = f"{persona}" if persona else "提醒"
            svc.send_notification(title, str(text)[:200],
                                  data={"kind": "reminder"})
        except Exception:
            pass

    # ── 定时任务（2026-10-28）────────────────────────────────

    def _start_future_tasks(self):
        """定时任务的 30 秒一拍：桌面投递 drain + 回退模式下的执行。

        分工与提醒完全同构：**QQ 归 core**（core 模式下 GUI 不执行不投 QQ，
        抢了会让 core 拿不到）；**桌面归 GUI**（core 没有界面，执行完的结果
        落在台账里，靠这一拍补到窗口/托盘）。窗口关着的时候结果在台账里
        等着，下次开窗补显示 —— 不是永远消失。
        """
        from PyQt6.QtCore import QTimer
        if getattr(self, "_future_task_timer", None) is not None:
            return
        try:
            self._future_task_timer = QTimer(self)
            self._future_task_timer.timeout.connect(self._check_future_tasks)
            self._future_task_timer.start(30000)
            # 启动 45 秒后扫第一次：让位给启动期的提醒补算与生活补算。
            QTimer.singleShot(45000, self._check_future_tasks)
        except Exception as exc:  # noqa: BLE001
            self._future_task_timer = None
            import logging as _logging
            _logging.getLogger(__name__).warning("定时任务启动失败: %s", exc)

    def _check_future_tasks(self):
        """一拍两件事：先补桌面显示，再看这一拍该不该由自己去执行。"""
        try:
            self._flush_future_task_results()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._run_future_tasks_if_owning()
        except Exception:  # noqa: BLE001
            pass

    def _flush_future_task_results(self):
        """把"执行完了、桌面端还没看见"的结果补到窗口/托盘。"""
        from ..services import future_tasks
        cm = self.chat_manager
        if cm is None or getattr(cm, "storage", None) is None:
            return
        ft = future_tasks.FutureTasks(cm.storage)
        for run in ft.pending_desktop():
            persona = str(run.get("persona") or "")
            text = future_tasks.format_run(run)
            try:
                if persona == self._current_persona_name():
                    self.chat_view.display_ai_response(text)
                else:
                    # 别的人设的结果不往当前会话里塞（会串台），只弹通知。
                    self._reminder_notify(persona, text)
            except Exception:  # noqa: BLE001 —— 一条显示失败不拖其余
                continue
            ft.mark_desktop_delivered(int(run["run_id"]))

    def _run_future_tasks_if_owning(self):
        """core 活着 → 不抢（QQ 归 core）；core 探测不到/回退模式 → 自己执行。

        回退模式下 QQ 出口也归本进程（桥挂在这里），执行完顺手把 QQ 欠着
        的结果一并 drain 掉 —— 与提醒回退路径同一语义。
        """
        import asyncio
        import os
        if os.environ.get("PURESIS_FUTURE_TASK", "1") != "1":
            return
        if self._core_host_enabled():
            try:
                from ..services.core_host import core_running
                from ..utils.path_utils import project_root
                if core_running(project_root()):
                    return   # 执行与 QQ 投递都归 core，别抢
            except Exception:
                pass   # 探测失败 → 自己执行（宁可多想一次，不能任务卡死）
        from ..services import future_tasks
        from ..services.core_host import execute_future_task

        cm = self.chat_manager
        if cm is None or getattr(cm, "storage", None) is None:
            return
        bridge = getattr(self, "_qq_bridge", None)
        sink = None
        owner_uin = ""
        if bridge is not None:
            try:
                owner_uin = str(getattr(bridge.settings, "owner_uin", "") or "")
                sink = cm.get_qq_reply_sink()
            except Exception:
                sink = None

        async def _run():
            def _exec(task):
                return execute_future_task(cm, task)
            await future_tasks.run_due(cm.storage, _exec)
            if sink is not None and owner_uin:
                ft = future_tasks.FutureTasks(cm.storage)
                for run in ft.pending_qq():
                    try:
                        sink.submit_reply(f"qq:{owner_uin}",
                                          future_tasks.format_run(run))
                    except Exception:  # noqa: BLE001
                        continue
                    ft.mark_qq_delivered(int(run["run_id"]))

        asyncio.ensure_future(_run())
