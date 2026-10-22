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


class QqPanelMixin:
    """QQ 出站审核抽屉 + 出站补发对账"""

    # ── QQ 出站审核抽屉(B2.1 L0)──────────────────────

    def _show_qq_panel(self):
        """每次重建确保结构一致; 重建会重读 outbox, 所以刚批完的立刻消失"""
        d = self._rebuild_drawer_content(
            "_qq_drawer", self._build_qq_into, self._refresh_qq_panel)
        d.open()

    def _build_qq_into(self, content):
        from .qq_review_panel import QqReviewPanel
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        self._qq_view = QqReviewPanel(
            self.chat_manager.storage, self._current_persona_name(),
            on_changed=self._drain_qq_outbox)
        layout.addWidget(self._qq_view)

    def _refresh_qq_panel(self):
        from .glass_drawer import widget_alive
        if widget_alive(getattr(self, "_qq_view", None)):
            self._qq_view.refresh()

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
        bridge = getattr(self, "_qq_bridge", None)
        sender = getattr(self, "_qq_sender", None)
        if bridge is None or sender is None or not bridge.is_running:
            return
        try:
            if int(getattr(bridge, "connections", 0) or 0) <= 0:
                return
        except Exception:
            return
        try:
            asyncio.ensure_future(sender.send_approved())
        except Exception:
            pass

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
