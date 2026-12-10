#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""普瑞赛斯核心宿主 · 无头常驻入口（批次 2a）

    python puresis_core.py            # 前台跑（调试用，Ctrl+C 退）
    打包态: Puresis.exe --core        # main.py 顶部会转进来

她第一次拥有一个不依赖窗口的家：QQ 桥接 / outbox 补发 / 自我形象与表情
同步 / 发说说，全部在这个进程里活着。GUI（main.py）只是她的一个客户端
—— 两边通过 chats.db（WAL）与 data/ 下的共享状态文件互通，零新增 IPC。

接线与拍钟语义见 src/services/core_host.py（与 GUI 侧逐条对齐）。
生活时钟暂仍归 GUI（批次 2b 移交）；桌面通话/屏幕感知天然属于 GUI。

单实例：core 角色（instance-core.lock），与 GUI 的锁互不顶。
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
from pathlib import Path

ROOT = (Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    # 日志先于一切：初始化之前的早夭走 stderr（由拉起方收进 core-stderr.log）
    logging.basicConfig(level=logging.INFO,
                        format="[%(asctime)s] %(name)s %(levelname)s: %(message)s",
                        stream=sys.stderr)
    log = logging.getLogger("puresis-core")

    if "--core-worker" not in sys.argv:
        from src.services.core_supervisor import supervise
        from src.utils.logger import get_logger
        return supervise(ROOT, get_logger("core-supervisor"), at_sign_in="--autostart" in sys.argv)

    from src.utils.single_instance import acquire_single_instance
    lock = acquire_single_instance(ROOT, role="core")
    if not lock.acquired:
        log.warning("core 已有实例在跑（role=core 锁被持）—— 本进程退出")
        return 0

    # 切到应用的滚动文件日志（与 GUI 同一套；basicConfig 的 stderr 兜底保留）
    try:
        from src.utils.logger import get_logger
        log = get_logger("puresis-core")
    except Exception:
        pass

    try:
        from src.models.config import ConfigManager
        from src.models.persona import PersonaManager
        from src.core.api_client import APIClient
        from src.core.chat_manager import ChatManager
    except Exception as exc:
        log.error("core: 依赖导入失败: %s", exc)
        lock.release()
        return 2

    config_manager = ConfigManager()
    # 工具权限：settings.tools（显式 env 仍然优先）。core 每 5 分钟会再看一次
    # settings 的 mtime，主人在设置页授权/撤销不需要重启。
    try:
        from src.services import permissions as tool_permissions
        perm = tool_permissions.apply_from_config(config_manager)
        log.info("core: 工具权限 groups=%s allow_destructive=%s",
                 ",".join(perm.groups) or "(none)", perm.allow_destructive)
    except Exception as exc:  # noqa: BLE001 - 权限坏了不拦启动，走安全默认
        log.warning("core: 工具权限加载失败（按默认安全值）: %s", exc)
    persona_manager = PersonaManager()
    api_client = APIClient(config_manager)
    chat_manager = ChatManager(api_client=api_client,
                               persona_manager=persona_manager,
                               config_manager=config_manager)
    default_persona = "银狼"
    try:
        cfg_persona = (config_manager.get("qq_bridge", {}) or {}).get("persona")
        default_persona = cfg_persona or default_persona
    except Exception:
        pass
    chat_manager.switch_persona(default_persona)
    log.info("core: ChatManager 就绪（人设=%s）", default_persona)

    # 批次 4：启动体检——阻断级问题（库/备份/密钥）必须大声说。
    # 自动降级 L0 的接线需要细读桥接层，下一窗口做（见 plan 批次 4）。
    try:
        from src.services.health_service import HealthCheckService
        report = HealthCheckService(root=ROOT, storage=chat_manager.storage).run()
        for item in report.blocking:
            log.error("core: 阻断级健康问题 [%s] %s —— %s",
                      item.key, item.title, item.detail)
    except Exception as exc:  # noqa: BLE001 —— 体检坏了不许拦启动
        log.warning("core: 启动体检失败（不拦截）: %s", exc)

    from src.services.bridge_control import BridgeControl
    from src.services.outbox import Outbox
    from src.services.qzone_requests import QzoneRequests
    uncertain = Outbox(chat_manager.storage).recover_interrupted_sends()
    qzone_uncertain = QzoneRequests(chat_manager.storage).recover_interrupted_sends()
    if uncertain or qzone_uncertain:
        log.warning("Core 恢复：QQ 消息待核对 %d 条，空间发布待核对 %d 条", uncertain, qzone_uncertain)
    recovered = BridgeControl(chat_manager.storage).recover_interrupted()
    if recovered:
        log.info("core: 恢复 %d 条中断的桥接请求", recovered)
    from src.services.core_host import CoreRuntime, build_core_stack
    stack = build_core_stack(config_manager, chat_manager)
    if not stack.alive:
        log.info("core: QQ 未启用且生活时钟也没建成 —— 无事可做，退出")
        lock.release()
        return 0

    runtime = CoreRuntime(stack)
    stop = asyncio.Event()

    def _request_stop(*_):
        log.info("core: 收到退出信号")
        stop.set()

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except (NotImplementedError, RuntimeError):
            # Windows 的 add_signal_handler 不支持 SIGTERM —— KeyboardInterrupt 兜底
            pass

    async def _run():
        main_task = asyncio.ensure_future(runtime.run())
        stop_task = asyncio.ensure_future(stop.wait())
        try:
            done, _ = await asyncio.wait({main_task, stop_task},
                                         return_when=asyncio.FIRST_COMPLETED)
            if main_task in done:
                main_task.result()
                raise RuntimeError("Core 主循环意外结束")
        finally:
            for task in (main_task, stop_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(main_task, stop_task, return_exceptions=True)
            bridges = stack.bridges or ([stack.bridge] if stack.bridge else [])
            await asyncio.gather(*(bridge.stop() for bridge in bridges), return_exceptions=True)

    try:
        loop.run_until_complete(_run())
    except KeyboardInterrupt:
        log.info("core: KeyboardInterrupt，退出")
    except Exception:
        log.exception("core: 主循环失败")
        return 1
    finally:
        loop.close()
        lock.release()
        log.info("core: 已退出，锁已释放")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
