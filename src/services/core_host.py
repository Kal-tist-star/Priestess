# -*- coding: utf-8 -*-
"""核心宿主（批次 2a）—— 她的无头常驻运行时。

为什么需要
----------
QQ 上的她此前活在 GUI 进程里（`main_window._auto_start_qq_bridge`）：
窗口一关她就从 QQ 上消失，outbox/drain/catch-up 那套"复活机器"全是
在补偿这个缺失。本模块把 **QQ 半边**搬进独立常驻进程：

    NapCat ⇄ QqBridge ⇄ QqResponder（生成）
                              ↕ chats.db（WAL，与 GUI 共享）
    GUI（桌面聊天/审核面板）只读写同一张库 —— DB 即总线，零新增 IPC。

**qzone 为什么跟桥一起搬**：发说说的出口只有 `bridge.call_action` 一条，
桥不在 GUI 里了它就静默断供 —— 所以 2c 的这件小活提前到 2a。
**生活时钟（2b）与 QQ 语音（已在 responder 流内，随桥自动）之外的一切
GUI 能力不在此列**：屏幕感知、桌宠、通话模式天然属于桌面端。

设计口径
--------
· 全 async 原生，**不 import 任何 Qt**（GUI 才是她的客户端之一）；
· 接线失败一律吞掉写日志（沿用 background_wiring 的纪律）：core 起不来
  某个挂件，不许拖死别的挂件；
· 30 秒一拍的语义与 GUI 侧 `qq_panel._sync_qq_profile` **逐条对齐**：
  每拍 drain（连接数>0 就发 approved）、profile sync_once、每 10 拍
  pull + 表情台账对账 —— 两边的行为可互相替换。

测试：tests/test_puresis_core.py（假桥/假发送器钉 tick 语义）。
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

TICK_SEC = 30          # 与 GUI 的 _qq_profile_timer 同拍
QZONE_TICK_SEC = 300   # 与 GUI 的 _qzone_timer 同拍


@dataclass
class CoreStack:
    """一次接线装配出的全部挂件。任何一件都可以是 None（起不来不连坐）。"""
    bridge: Any = None
    sender: Any = None
    sticker_sync: Any = None
    profile_sync: Any = None
    qzone_publishers: list = field(default_factory=list)
    persona: str = ""

    @property
    def alive(self) -> bool:
        """有没有值得活着的东西。桥是唯一硬依赖 —— 没桥的 core 只是空转。"""
        return self.bridge is not None


def build_core_stack(config_manager, chat_manager) -> CoreStack:
    """装配 QQ 半边的全部挂件（build_bridge 返回 None = QQ 没启用）。"""
    stack = CoreStack()
    try:
        from .qq_bridge import build_bridge
        bridge = build_bridge(config_manager, chat_manager)
    except Exception as exc:  # noqa: BLE001 —— 接线失败不连坐
        logger.warning("core: QQ 桥构建失败: %s", exc)
        return stack
    if bridge is None:
        logger.info("core: QQ 桥未启用（settings 关着或 mode=L0 且未配置）")
        return stack
    stack.bridge = bridge
    stack.persona = (getattr(bridge.settings, "persona", "") or
                     _current_persona(chat_manager))

    # 发送器（outbox drain 的执行端）
    try:
        from .outbox import Outbox
        from .qq_sender import QqSender
        stack.sender = QqSender(bridge, Outbox(chat_manager.storage),
                                bridge.settings)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 发送器构建失败（approved 会积压到下一拍）: %s", exc)

    # 表情台账 + 自我形象同步（与 GUI 侧同款，失败不连坐）
    try:
        from .sticker_sync import StickerSync
        stack.sticker_sync = StickerSync(bridge, stack.persona)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 表情同步器构建失败: %s", exc)
    try:
        stack.profile_sync = _build_profile_sync(bridge, chat_manager,
                                                 stack.persona)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 自我形象同步器构建失败: %s", exc)

    # qzone（提前从 2c 挪进来：它的唯一出口是 bridge）
    try:
        stack.qzone_publishers = _build_qzone(config_manager, chat_manager,
                                              bridge)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 发说说器构建失败: %s", exc)

    return stack


def _current_persona(chat_manager) -> str:
    try:
        pid = getattr(chat_manager.current_session, "persona_id", None)
        return pid or "银狼"
    except Exception:
        return "银狼"


def _build_profile_sync(bridge, chat_manager, persona: str):
    from .qq_profile_sync import QqProfileSync
    return QqProfileSync(bridge, chat_manager._get_persona_self(persona))


def _build_qzone(config_manager, chat_manager, bridge) -> list:
    from .qzone_publisher import QzonePublisher, qzone_options
    cfg = {}
    try:
        cfg = config_manager.get("qzone", {}) or {}
    except Exception:
        cfg = {}
    # 与 GUI 侧同一条纪律：说说是发到同一个 QQ 号的空间，只让当前人设发。
    names = [_current_persona(chat_manager)]
    opts = qzone_options(cfg)
    return [QzonePublisher(chat_manager, n, bridge, **opts) for n in names]


class CoreRuntime:
    """30 秒一拍的主循环体。语义与 GUI 侧逐条对齐，可互相替换。

    每拍（TICK_SEC）：
      1. drain —— 连接数 > 0 就把 approved 送出去（GUI 侧同款；不引入
         "只认 0→1" 的节流，与 `_sync_qq_profile` 每拍 drain 保持一致）；
      2. profile sync_once；每 10 拍 pull；
      3. 每 10 拍表情台账对账。
    qzone 单独 5 分钟一拍（due() 不过的一次 API 都不调）。
    """

    def __init__(self, stack: CoreStack):
        self.stack = stack
        self._ticks = 0
        self._last_connections = 0

    async def tick(self) -> None:
        """一拍。测试直接调它钉语义。"""
        self._ticks += 1
        bridge = self.stack.bridge
        try:
            conns = int(getattr(bridge, "connections", 0) or 0)
        except Exception:
            conns = 0
        reconnecting = conns > 0 and self._last_connections <= 0
        self._last_connections = conns
        if reconnecting:
            logger.info("core: NapCat 已连上（0→1），开始补发断线期积压")

        if conns > 0 and self.stack.sender is not None:
            try:
                await self.stack.sender.send_approved()
            except Exception as exc:  # noqa: BLE001 —— 一拍失败不拖主循环
                logger.warning("core: outbox drain 失败（下一拍再试）: %s", exc)

        if self.stack.profile_sync is not None and conns > 0:
            try:
                await self.stack.profile_sync.sync_once()
                if self._ticks % 10 == 1:
                    await self.stack.profile_sync.pull()
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: 自我形象同步失败: %s", exc)

        if self._ticks % 10 == 1 and self.stack.sticker_sync is not None \
                and conns > 0:
            try:
                await self.stack.sticker_sync.sync_once()
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: 表情台账对账失败: %s", exc)

    async def qzone_tick(self) -> None:
        """5 分钟一拍：到期的人设各发一条。"""
        for pub in self.stack.qzone_publishers:
            try:
                if not pub.due():
                    continue
                await pub.publish()
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: 发说说失败: %s", exc)

    async def run(self) -> None:
        """主循环：桥 + 两拍钟。任何子任务死了整个 core 退出（由入口重启策略管）。"""
        bridge_task = asyncio.ensure_future(self.stack.bridge.start())
        tick_task = asyncio.ensure_future(self._loop(self.tick, TICK_SEC))
        qzone_task = asyncio.ensure_future(self._loop(self.qzone_tick,
                                                      QZONE_TICK_SEC))
        try:
            await asyncio.gather(bridge_task, tick_task, qzone_task)
        finally:
            for t in (bridge_task, tick_task, qzone_task):
                if not t.done():
                    t.cancel()

    @staticmethod
    async def _loop(coro_fn, interval: float):
        while True:
            try:
                await coro_fn()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 —— 循环体自带兜底，这里只防意外
                logger.warning("core: 循环体异常（继续）: %s", exc)
            await asyncio.sleep(interval)


# ── GUI 侧的拉起/探测（GUI import 本模块不引入 Qt 之外的负担）──────

def core_running(app_root: Path) -> bool:
    """core 角色现在有没有活着的持有者。"""
    from ..utils.single_instance import is_role_running
    return is_role_running(Path(app_root), role="core")


def spawn_core(app_root: Path) -> Optional[Any]:
    """把 core 拉起来（DETACHED：GUI 退出不连坐）。返回 Popen 或 None。

    开发态跑 `python puresis_core.py`；打包态（sys.frozen）用同一 exe 传
    `--core`（main.py 顶部有对应分支，先于 Qt 初始化）。
    stderr 落 logs/core-stderr.log —— logger 初始化之前的早夭也得有尸检。
    """
    root = Path(app_root)
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--core"]
    else:
        cmd = [sys.executable, str(root / "puresis_core.py")]
    try:
        log_dir = root / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        err = open(log_dir / "core-stderr.log", "ab")
        flags = 0
        if os.name == "nt":
            # DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP：脱离 GUI 的控制台
            # 与进程组，GUI 关闭/崩溃不连坐；CREATE_NO_WINDOW 防止闪黑框。
            flags = 0x00000008 | 0x00000200 | 0x08000000
        import subprocess
        proc = subprocess.Popen(cmd, cwd=str(root), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=err,
                                creationflags=flags)
        logger.info("core: 已拉起无头宿主 pid=%s (%s)", proc.pid, cmd)
        return proc
    except Exception as exc:  # noqa: BLE001 —— 拉不起来时 GUI 继续用旧路径
        logger.warning("core: 拉起失败: %s", exc)
        return None
