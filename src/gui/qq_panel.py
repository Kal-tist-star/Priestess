"""主窗口 — QQ 出站审核 mixin（从 main_window 拆分）

QQ 审核抽屉 + 出站补发对账。这一组的两件事互相咬合：

- 抽屉（`_show_qq_panel` / `_build_qq_into` / `_refresh_qq_panel`）负责**让人批**；
- 补发（`_drain_qq_outbox` / `_check_qq_reconnect`）负责**把批过的送出去**。

`QqReviewPanel(on_changed=self._drain_qq_outbox)` 把两者接成一条链；B2.4 之后
30 秒同步钟也会调 `_drain_qq_outbox`（L1 自动放行的行没人点面板、断线重连
要补发），所以补发**不是**抽屉的附属品——把它与抽屉放一起，是因为它们改的
是同一组 `_qq_*` 状态（`_qq_bridge` / `_qq_sender` / `_qq_view` /
`_qq_last_connections`），拆开会让"谁负责这组状态"变得含糊。

方法体保持搬移前的逐字节形态；`asyncio` / `QqReviewPanel` / `widget_alive`
仍走方法内延迟 import（与批 1 同一约定）。

`QVBoxLayout` 是这一组唯一的模块级依赖（`_build_qq_into` 用一次）。它没有跟着
方法内延迟 import 走，因为 Qt 控件类在 main_window 侧本来就是模块级导入 ——
跟着一致的写法比"少一个 import"要紧。
"""

from PyQt6.QtWidgets import QVBoxLayout


def _payload_text(payload) -> str:
    """从 outbox 的 payload 里取出可读文本（非文本行回落成表情说明）。"""
    if isinstance(payload, str):
        try:
            import json
            payload = json.loads(payload)
        except Exception:  # noqa: BLE001 — 不是 JSON 就按纯文本用
            return payload.strip()
    if not isinstance(payload, dict):
        return ""
    text = str(payload.get("text") or "").strip()
    if text:
        return text
    tag = str(payload.get("tag") or "").strip()
    return f"[表情 {tag}]" if tag else ""


class QqPanelMixin:
    """QQ 出站审核抽屉 + 出站补发对账"""

    # ── QQ 出站审核抽屉(B2.1 L0)──────────────────────

    def _show_qq_panel(self):
        """每次重建确保结构一致; 重建会重读 outbox, 所以刚批完的立刻消失"""
        d = self._rebuild_drawer_content(
            "_qq_drawer", self._build_qq_into, self._refresh_qq_panel)
        d.open()

    def _qq_bridge_summary(self) -> str:
        """「银狼@6700 在线 1 连 · 大肥鱼@6701 没起来」——哪个号在跑，一眼看清。

        多开之后单个「QQ 已连接」绿点已经不够用了：两个号可能一个在线
        一个掉线，而面板只报主桥。这里只做陈述，不做判断（不会因为某个号
        掉线就禁用审核按钮 —— 审批是本地动作，与连接无关）。
        """
        bridges = getattr(self, "_qq_bridges", None) or []
        if len(bridges) <= 1:
            return ""
        parts = []
        for b in bridges:
            st = getattr(b, "settings", None)
            name = str(getattr(st, "persona", "") or "").strip() or "?"
            port = getattr(b, "port", None) or getattr(st, "listen_port", "")
            try:
                running = bool(getattr(b, "is_running", False))
                conns = int(getattr(b, "connections", 0) or 0)
            except Exception:
                running, conns = False, 0
            if running and conns:
                state = f"在线 {conns} 连"
            elif running:
                state = "在听，没人连"
            else:
                state = "没起来"
            parts.append(f"{name}@{port} {state}")
        return "　·　".join(parts)

    def _build_qq_into(self, content):
        from .qq_review_panel import QqReviewPanel
        from PyQt6.QtWidgets import QLabel
        from .styles import apply_px_font
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        summary = self._qq_bridge_summary()
        if summary:
            head = QLabel(summary, content)
            head.setObjectName("QqBridgeSummary")
            head.setWordWrap(True)
            head.setContentsMargins(14, 8, 14, 4)
            apply_px_font(head, 11, "mono_legacy")
            self._qq_summary_label = head
            layout.addWidget(head)
        self._qq_view = QqReviewPanel(
            self.chat_manager.storage, self._current_persona_name(),
            on_changed=self._drain_qq_outbox)
        layout.addWidget(self._qq_view)

    def _refresh_qq_panel(self):
        from .glass_drawer import widget_alive
        if widget_alive(getattr(self, "_qq_view", None)):
            self._qq_view.refresh()
        label = getattr(self, "_qq_summary_label", None)
        if widget_alive(label):
            label.setText(self._qq_bridge_summary())

    def _drain_qq_outbox(self):
        """主人刚批了一条 —— 顺手让发送器把它送出去。

        没有连接就不发(发不出去的行留在 approved, 由 `expire_stale` 兜底),
        绝不因为"点得太快"而丢消息。B2.4 起它同时是"重连补发"的执行端：
        `_check_qq_reconnect` 发现 0→1 后调这里，积压的批次一次送出去。

        `connections == 0` 也要挡：`is_running` 只说明端口在听，不等于
        真有人连着。断着还硬发，每一行都会走 `mark_failed` 白烧一次
        `MAX_RETRY` 额度，两轮之后积压就从 `approved` 掉进 `failed`。
        """
        import asyncio
        # 2026-11-03 多开：逐号驱动自己的发送器。共用一张 outbox，各家的
        # `_accepts` 只认自己那行；这里不做归属判断，判断留在发送器里
        # （一处真相），面板这边只管"有谁在线就催谁"。
        pairs = []
        bridges = getattr(self, "_qq_bridges", None) or []
        senders = getattr(self, "_qq_senders", None) or []
        if bridges and senders:
            pairs = [(b, s) for b, s in zip(bridges, senders)
                     if b is not None and s is not None]
        if not pairs:
            bridge = getattr(self, "_qq_bridge", None)
            sender = getattr(self, "_qq_sender", None)
            if bridge is not None and sender is not None:
                pairs = [(bridge, sender)]
        if not pairs:
            return
        for bridge, sender in pairs:
            if not bridge.is_running:
                continue
            try:
                if int(getattr(bridge, "connections", 0) or 0) <= 0:
                    continue
            except Exception:
                continue
            try:
                asyncio.ensure_future(sender.send_approved())
            except Exception:
                pass
        # 顺手把"她自动发出去的话"补成回执 —— 见 `_echo_auto_qq_sends`。
        # 放在发送之后：自动放行的行在 approve 那一刻就变成 approved，
        # 不需要等网络真的送出去，主人在意的也是"她说了什么"。
        # 用 getattr 而不是直调：这一组用例用 SimpleNamespace 当 self（只塞
        # bridge/sender），直调会在"发送成功之后"抛 AttributeError。
        echo = getattr(self, "_echo_auto_qq_sends", None)
        if callable(echo):
            echo()

    # ── 自动放行的回执（2026-11-02）──────────────────────

    def _qq_owner_uin(self) -> str:
        """主人自己的 QQ 号（`config.qq_bridge.owner_uin`）。

        `ConfigManager.get` 吃的是**点路径**（`config.py:610` 按 `.` 切分），
        传 `"qq_bridge"` 只会拿回整块 dict、拿不到字段 —— 这里必须先取字段，
        取不到再退回桥自己的 settings。
        """
        owner = ""
        try:
            owner = str(
                self.config_manager.get("qq_bridge.owner_uin", "") or "").strip()
        except Exception:  # noqa: BLE001 — 读不到配置就当没有主人号
            owner = ""
        if owner:
            return owner
        bridge = getattr(self, "_qq_bridge", None)
        return str(getattr(getattr(bridge, "settings", None),
                           "owner_uin", "") or "").strip()

    def _echo_auto_qq_sends(self):
        """她自动发到 QQ 的话，在聊天区补一条灰色回执。

        背景（用户 2026-11-02 报障「她要是 qq 发布了信息为什么不和我说」）：
        `qq_bridge.mode=L2`（全自动好友）时，主人号 `qq:<owner_uin>` 也在
        好友名单里，`QqReplySink._maybe_auto_approve` 会**不经审批直接放行**
        —— 消息就这么出去了，而界面此前没有任何提示。

        这里只补"知情"：不阻断、不弹窗、不改发送语义，只在消息流末尾落一行
        可回看的说明。首次调用只记游标、不回放历史（库里有几十条积压，
        一次性刷屏比不提示更糟）。
        """
        owner = self._qq_owner_uin()
        if not owner:
            return
        view = getattr(self, "chat_view", None)
        if view is None or not hasattr(view, "add_system_note"):
            return
        try:
            from ..services.outbox import Outbox
            rows = Outbox(self.chat_manager.storage).list_many(
                ["approved", "sent"], limit=500)
        except Exception:  # noqa: BLE001 — 回执是附加信息，失败不该拖累发送
            return
        if not rows:
            return
        top = max(int(r.get("id") or 0) for r in rows)
        cursor = getattr(self, "_qq_echo_cursor", None)
        if cursor is None:
            # 第一次跑：把历史当已读，只从这一刻开始提示。
            self._qq_echo_cursor = top
            return
        target = f"qq:{owner}"
        fresh = []
        for r in rows:
            if int(r.get("id") or 0) <= cursor:
                continue
            if str(r.get("contact_id") or "") != target:
                continue
            if not str(r.get("approved_by") or "").startswith("auto:"):
                continue
            fresh.append(r)
        self._qq_echo_cursor = max(cursor, top)
        for r in fresh:
            text = _payload_text(r.get("payload"))
            if text:
                view.add_system_note(f"她刚在 QQ 上对你说：{text[:120]}")

    def _check_qq_reconnect(self):
        """B2.4：桥从"断"变"通"时补发断线期积压的已批准消息。

        为什么不在 `QqBridge._handler` 里回调：那里跑在 WS 服务线程的
        asyncio 循环上，直接碰 QTimer/发送器是跨线程操作。这里借已有的
        30 秒同步钟比较连接数 —— 最迟 30 秒补上，但在 GUI 线程里、零竞态。

        只认 0→1：已经连着的时候每轮 tick 都补发，会让"反复重扫 outbox"
        变成常态；掉线再连上才算一次新的"需要补发"。
        """
        bridge = getattr(self, "_qq_bridge", None)
        if bridge is None:
            return
        try:
            now_conns = int(getattr(bridge, "connections", 0) or 0)
        except Exception:
            return
        prev = int(getattr(self, "_qq_last_connections", 0) or 0)
        self._qq_last_connections = now_conns
        if now_conns > 0 and prev <= 0:
            self._drain_qq_outbox()
