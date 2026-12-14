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
· 出站 drain 另有一条 **2 秒快拍**（`outbox_tick`）：30 秒 tick 里的 drain
  保留作兜底，常规回复走快拍，避免"已读不回"（2026-10-27 真机：回复入队
  后等满 30 秒才发出，用户以为没回）。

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
QZONE_REQUEST_TICK_SEC = 30  # GUI core 模式排进来的说说请求，30 秒内处理
LIFE_TICK_SEC = 60     # 与 GUI 的 _life_timer 同拍（真正的节奏由 due() 决定）
INTAKE_TICK_SEC = 3600  # 批次 6：每小时摄入一轮推荐素材
PROACTIVE_TICK_SEC = 300  # 她先开口：5 分钟一问（真节奏由 ProactiveSystem 判定，≥30min 一条）
PEER_PROACTIVE_TICK_SEC = 600  # 主动找别人：10 分钟一问（6 小时节流 + 频控在模块里）
REMINDER_TICK_SEC = 30   # 到点提醒：半分钟一拍（到点误差不该超过一分钟）
FUTURE_TASK_TICK_SEC = 30  # 定时任务：半分钟一拍，与提醒同口径（误差 ≤1 分钟）
SLANG_TICK_SEC = 7200    # 黑话学习：2 小时一拍（成本闸：每拍最多 1 群 2 词）
BRIDGE_CONTROL_TICK_SEC = 5  # 角色卡上点「接上 QQ」：5 秒内要看到反应
OUTBOX_TICK_SEC = 2      # 出站 drain 快拍：回复进 outbox 后最迟 2 秒发出


@dataclass
class CoreStack:
    """一次接线装配出的全部挂件。任何一件都可以是 None（起不来不连坐）。"""
    bridge: Any = None
    sender: Any = None
    sticker_sync: Any = None
    profile_sync: Any = None
    # 2026-11-03 多开：上面四个是**主桥**（`bridges[0]`），语义与单桥时代
    # 逐字节相同 —— 审核面板、`tool_reply`、提醒收件人全都还从它们取。
    # 下面四个是**全部桥**，长度相同、下标一一对应；只想跑一个号的用户
    # 永远看不到它们的存在。
    bridges: list = field(default_factory=list)
    senders: list = field(default_factory=list)
    sticker_syncs: list = field(default_factory=list)
    profile_syncs: list = field(default_factory=list)
    qzone_publishers: list = field(default_factory=list)
    life_clocks: list = field(default_factory=list)
    intake_provider: Any = None   # 批次 6：None = 摄入关闭（默认）
    persona_names: list = field(default_factory=list)
    persona: str = ""
    # 2026-10-26「她先开口」：主动消息上 QQ + 主人状态观察（醉酒求助）
    # 2026-11-03 起一个号一个：每个桥各有各的主动消息器，用自己的号发。
    proactive_qqs: list = field(default_factory=list)
    peer_proactives: list = field(default_factory=list)
    proactive_qq: Any = None      # = proactive_qqs[0]（主桥，兼容老调用方）
    peer_proactive: Any = None    # = peer_proactives[0]（好感度够了主动私聊别人）
    owner_state: Any = None       # bridge _on_incoming 喂它（合并前）
    # 2026-10-26「她想要东西」（设计稿 §D）：摄入后过她的眼光看中什么
    chat_manager: Any = None      # 愿望判断要借她的 api_client/persona_manager
    settings: Any = None          # 提醒要主人的收件人（owner_uin），可 None
    config_manager: Any = None    # 权限/发说说配置热刷新用

    @property
    def alive(self) -> bool:
        """有没有值得活着的东西。批次 2b 起**生活时钟也是活着的理由**：
        就算 QQ 没启用，她的时间轴也在 core 里独立走（GUI 关掉不冻结）。"""
        return self.bridge is not None or bool(self.life_clocks)


def _persona_of(bridge) -> str:
    """这个桥挂的是哪个角色（空串 = 不知道）。"""
    st = getattr(bridge, "settings", None)
    return str(getattr(st, "persona", "") or "").strip()


def _wire_one_bridge(stack, br, *, primary: bool) -> None:
    """给一个桥配齐发送器 / 表情同步 / 形象同步 / responder，并追加进 stack。

    抽出来是为了「角色卡上点一下接上 QQ」（2026-11-03）：运行期新起的桥必须
    和启动时起的桥长得一模一样 —— 否则会出现"能连上、但发不出去"这种只在
    副号身上出现的怪事，而日志里一切正常。

    `primary` 只有第一个桥是 True：共用 outbox 里那些**没有 `_bridge` 标记**
    的老行/语音行只归主桥发，副桥跳过。
    """
    from .outbox import Outbox
    from .qq_sender import QqSender
    from .sticker_sync import StickerSync

    chat_manager = stack.chat_manager
    persona_name = (_persona_of(br) or _current_persona(chat_manager))
    try:
        stack.senders.append(QqSender(br, Outbox(chat_manager.storage),
                                      br.settings, primary=primary,
                                      proactive_for=getattr(chat_manager, "_get_proactive", None)))
    except Exception as exc:  # noqa: BLE001
        stack.senders.append(None)
        logger.warning("core: %s 的发送器构建失败（approved 会积压）: %s",
                       persona_name, exc)
    try:
        stack.sticker_syncs.append(StickerSync(br, persona_name))
    except Exception as exc:  # noqa: BLE001
        stack.sticker_syncs.append(None)
        logger.warning("core: %s 的表情同步器构建失败: %s", persona_name, exc)
    try:
        ps = _build_profile_sync(br, chat_manager, persona_name)
    except Exception as exc:  # noqa: BLE001
        ps = None
        logger.warning("core: %s 的自我形象同步器构建失败: %s",
                       persona_name, exc)
    stack.profile_syncs.append(ps)
    # QQ 侧回复用的是 QqResponder 自己 new 的独立 ChatManager（独立
    # current_session），core 的挂载到不了它 —— 必须单独递过去。
    responder = getattr(br, "responder", None)
    if responder is not None and hasattr(responder, "attach_profile_sync"):
        responder.attach_profile_sync(br, ps)


def _unwire_bridge_at(stack, idx: int) -> None:
    """从 stack 的各条并行列表里摘掉第 idx 个桥（列表必须同长同序）。"""
    for name in ("bridges", "senders", "sticker_syncs", "profile_syncs"):
        lst = getattr(stack, name, None)
        if isinstance(lst, list) and 0 <= idx < len(lst):
            lst.pop(idx)


def _intake_provider(options):
    if options.get("enabled") is not True:
        return None
    from .bili_direct import BiliDirectProvider
    from .content_intake import ChainProvider, OpenBiliClawProvider

    chain = [BiliDirectProvider(ps=options.get("ps", 12), pn=options.get("pn", 1))]
    if options.get("openbiliclaw"):
        chain.append(OpenBiliClawProvider(
            api_base=options.get("api_base", "http://127.0.0.1:8420"),
            bridge_cmd=options.get("bridge_cmd", "openclaw recommend --limit {n}")))
    return ChainProvider(chain)


def build_core_stack(config_manager, chat_manager) -> CoreStack:
    """装配 QQ 半边 + 生活时钟（批次 2b：生活也归 core，GUI 关掉不冻结）。"""
    stack = CoreStack()
    stack.chat_manager = chat_manager   # 愿望判断的生成侧入口（§D）
    stack.config_manager = config_manager

    # 生活时钟：**先于桥**装配 —— 它不依赖 QQ，桥没启用也要活着
    try:
        from .life_clock import LifeClock
        names = _all_persona_names(chat_manager)
        stack.persona_names = names
        stack.life_clocks = [LifeClock(chat_manager, n) for n in names]
    except Exception as exc:  # noqa: BLE001 —— 时钟失败不连坐桥
        stack.life_clocks = []
        logger.warning("core: 生活时钟构建失败: %s", exc)

    try:
        stack.intake_provider = _intake_provider(config_manager.get("content_intake", {}) or {})
    except Exception as exc:
        logger.warning("core: 信息摄入装配失败: %s", exc)

    try:
        from .qq_bridge import build_bridges
        bridges = build_bridges(config_manager, chat_manager)
        if bridges and callable(getattr(getattr(chat_manager, "storage", None), "_get_connection", None)):
            from .bridge_control import BridgeControl
            disabled = BridgeControl(chat_manager.storage).disabled_personas()
            bridges = [bridge for bridge in bridges if _persona_of(bridge) not in disabled]
    except Exception as exc:  # noqa: BLE001 —— 接线失败不连坐
        logger.warning("core: QQ 桥构建失败: %s", exc)
        return stack
    if not bridges:
        logger.info("core: QQ 桥未启用（settings 关着或 mode=L0 且未配置）—— "
                    "生活时钟仍在此进程推进")
        return stack

    # 2026-11-03 多开：一个号一个桥。`stack.bridge` 仍然只指**主桥**
    # （第一个），后面所有"她是谁、发给谁"的老代码都从主桥取；
    # 若要按号区分（审核面板、工具发消息），走 `stack.bridges`。
    from .outbox import Outbox
    from .qq_sender import QqSender
    from .sticker_sync import StickerSync

    stack.bridges = list(bridges)
    for _idx, br in enumerate(bridges):
        _wire_one_bridge(stack, br, primary=(_idx == 0))

    stack.bridge = bridges[0]
    # `bridge` 只作为"主桥"的局部别名（老调用方与门禁按这个名字取）。
    # 2026-11-03 起 qzone / 主动消息 / 主动私聊**各自按号建实例**了，
    # 不要再往这里收口 —— 主人定的规矩是"只能用自己的账号发信息"。
    bridge = stack.bridge
    stack.sender = stack.senders[0] if stack.senders else None
    stack.sticker_sync = stack.sticker_syncs[0] if stack.sticker_syncs else None
    stack.profile_sync = stack.profile_syncs[0] if stack.profile_syncs else None
    stack.settings = getattr(stack.bridge, "settings", None)  # 提醒收件人从这里来
    stack.persona = (getattr(stack.bridge.settings, "persona", "") or
                     _current_persona(chat_manager))

    # 形象工具要立刻推 QQ（2026-10-27）：把桥与同步器挂到 ChatManager，
    # `tool_reply` 才能把它们塞进 ToolContext。同步器构建失败时挂 None，
    # 工具会如实回"等连上再同步"，本地改动仍由 30 秒 tick 兜底。
    # 多开时这里挂的仍是主桥；`qq_bridges` 给工具层按号选路用。
    chat_manager.qq_bridge = bridge
    chat_manager.qq_profile_sync = stack.profile_sync
    try:
        chat_manager.qq_bridges = list(bridges)
        # 同步器也要按号排好 —— `tool_reply` 会拿"当前角色"去两个列表里
        # 找同一个下标，只挂主桥那一份的话，大肥鱼改头像会推到银狼的号上。
        chat_manager.qq_profile_syncs = list(stack.profile_syncs)
    except Exception:  # noqa: BLE001 —— 老 ChatManager 没有这个槽也不该炸
        pass

    # qzone / 主动消息 / 主动私聊：**一个号一个**（2026-11-03）
    #
    # 主人定的规矩：「不同的人有不同账号，而且只能用自己的账号发信息」。
    # 这三样都是"主动往外发东西"的，共用主桥就意味着大肥鱼发说说会用
    # 银狼的号 —— 而且日志里一切正常，只有对方看到的是别人的号在说话。
    _rebuild_derived(stack)

    return stack


def _rebuild_derived(stack) -> None:
    """按 `stack.bridges` 重算「一个号一个」的派生件。

    启动时调一次；角色卡上点「接上 / 断开 QQ」（2026-11-03）之后也要重算 ——
    桥的增删不带着这些走，就会出现"号连着、但她的说说永远不发"这种只在
    某个号上出现的症状。
    """
    config_manager = stack.config_manager
    chat_manager = stack.chat_manager
    bridges = [b for b in (stack.bridges or []) if b is not None]
    stack.qzone_publishers = []
    stack.proactive_qqs = []
    stack.peer_proactives = []
    stack.proactive_qq = None
    stack.peer_proactive = None
    if not bridges or chat_manager is None:
        return

    try:
        stack.qzone_publishers = _build_qzones(config_manager, chat_manager,
                                               bridges)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 发说说器构建失败: %s", exc)

    # 她先开口（2026-10-26）：主人状态观察 + 主动消息上 QQ。
    # 求助群取 settings 的 proactive.help_group（空 = 只私聊不进群）。
    try:
        cfg_pro = (config_manager.get("proactive", {}) or {}) \
            if config_manager else {}
        if cfg_pro.get("enabled", True):
            from .owner_state import OwnerStateTracker
            from .proactive_qq import ProactiveQq
            # 观察件只有一份：它看的是**主人**在不在，与哪个号无关。
            if stack.owner_state is None:
                stack.owner_state = OwnerStateTracker()
            for br in bridges:
                try:
                    stack.proactive_qqs.append(ProactiveQq(
                        br.settings, chat_manager,
                        owner_state=stack.owner_state,
                        group_id=str(cfg_pro.get("help_group", "") or ""),
                    ))
                    br.owner_state = stack.owner_state  # 入站侧喂它
                except Exception as exc:  # noqa: BLE001 —— 一个号坏了不拖别的
                    logger.warning("core: %s 的主动消息构建失败: %s",
                                   getattr(br.settings, "persona", "?"), exc)
            stack.proactive_qq = (stack.proactive_qqs[0]
                                  if stack.proactive_qqs else None)
    except Exception as exc:  # noqa: BLE001 —— 观察件坏了不拖 QQ
        logger.warning("core: 主动消息构建失败: %s", exc)

    # 好感度够了主动私聊别人（2026-10-27）。默认开，但门槛 60 + 好友名单
    # 让它在没人达到之前一次 API 都不调。
    try:
        cfg_peer = (config_manager.get("proactive", {}) or {}).get("peer_dm", {}) \
            if config_manager else {}
        if (cfg_peer or {}).get("enabled", True):
            from .proactive_peers import PeerProactive
            for br in bridges:
                try:
                    stack.peer_proactives.append(PeerProactive(
                        getattr(br, "settings", None), chat_manager, br,
                        config=cfg_peer or {}))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("core: %s 的主动私聊构建失败: %s",
                                   getattr(br.settings, "persona", "?"), exc)
            stack.peer_proactive = (stack.peer_proactives[0]
                                    if stack.peer_proactives else None)
    except Exception as exc:  # noqa: BLE001
        logger.warning("core: 主动私聊构建失败: %s", exc)


def _current_persona(chat_manager) -> str:
    try:
        pid = getattr(chat_manager.current_session, "persona_id", None)
        return pid or "银狼"
    except Exception:
        return "银狼"


def _all_persona_names(chat_manager) -> list:
    """全部人设名 —— 与 GUI 侧 `_start_life_clock` 同一条取法。"""
    try:
        mgr = getattr(chat_manager, "persona_manager", None)
        names = [p.name for p in mgr.get_all_personas()] if mgr else []
    except Exception:
        names = []
    return names or [_current_persona(chat_manager)]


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
    # 说说是发到 **QQ 号**的空间：人设必须取 bridge.settings.persona，不能取
    # 桌面当前会话人设（桌面可能在跟普瑞塞斯聊天，而 QQ 号是银狼）。
    names = [getattr(getattr(bridge, "settings", None), "persona", "")
             or _current_persona(chat_manager)]
    opts = qzone_options(cfg)
    return [QzonePublisher(chat_manager, n, bridge, **opts) for n in names]


def _build_qzones(config_manager, chat_manager, bridges) -> list:
    """一个号一个发说说器（2026-11-03）。

    主人定的规矩：「不同的人有不同账号，而且只能用自己的账号发信息」。
    共用主桥时，大肥鱼到点想发条说说，发出去的是银狼号的空间 —— 而且
    日志里一切正常，只有她主人发现"这不是我的号"。
    """
    pubs: list = []
    for br in bridges or []:
        try:
            pubs.extend(_build_qzone(config_manager, chat_manager, br))
        except Exception as exc:  # noqa: BLE001 —— 一个号坏了不拖别的
            logger.warning("core: %s 的发说说器构建失败: %s",
                           getattr(getattr(br, "settings", None), "persona", "?"),
                           exc)
    return pubs


async def execute_future_task(chat_manager, task: dict) -> tuple:
    """定时任务的工具循环装配（core 拍钟与 GUI 回退模式共用，2026-10-28）。

    工具面刻意只开 memory+web 两组：定时任务是"替主人办事"，不是聊天，
    QQ/表情/说说这些会话侧工具不该出现；destructive 由 danger 闸物理挡死，
    confirm 级只在任务创建时明确允许（桌面确认过）才进这一轮。

    `allow_plain_fallback=False` 是后台任务的命门：provider 不支持工具时
    聊天可以退纯文本，任务退了纯文本就是"没做事却报成功"，必须当失败记。
    """
    from ..core.tool_loop import chat_with_tools
    from ..tools import spec as tools_spec
    from . import future_tasks

    cm = chat_manager
    persona_name = str(task.get("persona") or "")
    persona = cm.persona_manager.get_persona(persona_name)
    messages = [{"role": "user",
                 "content": future_tasks.build_task_prompt(task)}]
    ctx = tools_spec.ToolContext(
        persona_name=persona_name,
        chat_manager=cm,
        is_owner=True,
        is_group=False,
        extras={"storage": getattr(cm, "storage", None)})
    allowed = ("safe", "confirm") if task.get("allow_confirm_tools") \
        else ("safe",)
    return await chat_with_tools(
        cm.api_client, messages, persona, tools_spec.build_registry(), ctx,
        scene="base", allowed_dangers=allowed, allow_plain_fallback=False)


class CoreRuntime:
    """30 秒一拍的主循环体。语义与 GUI 侧逐条对齐，可互相替换。

    每拍（TICK_SEC）：
      1. drain —— **兜底路径**（主路径是 2 秒的 `outbox_tick`）：连接数 > 0
         就把 approved 送出去（GUI 侧同款；不引入"只认 0→1"的节流，
         与 `_sync_qq_profile` 每拍 drain 保持一致）；
      2. profile sync_once；每 10 拍 pull；
      3. 每 10 拍表情台账对账。
    qzone 单独 5 分钟一拍（due() 不过的一次 API 都不调）。
    """

    def __init__(self, stack: CoreStack):
        self.stack = stack
        self._ticks = 0
        self._last_connections = 0

    @staticmethod
    def _slot(lst, single, idx):
        """多开取列表里的第 idx 个；没有列表就回落单例（单桥 / 老测试）。

        为什么要这个：一批单元测试是手工 `stack.bridge = Fake()` +
        `stack.sender = Fake()` 造的，`stack.senders` 是空的。多开后如果
        直接下标取列表，那些用例会**静默不 drain**（2026-11-03 真红过 9 条，
        断言是 `sender.sent == 3` 收到 0）。
        """
        if lst:
            return lst[idx] if idx < len(lst) else None
        return single if idx == 0 else None

    async def tick(self) -> None:
        """一拍。测试直接调它钉语义。"""
        self._ticks += 1
        # 每 10 拍（约 5 分钟）看一次 settings.tools：主人在设置页授权/撤销
        # 之后，已经跑着的 core 不用重启就能生效。
        if self._ticks % 10 == 1 and self.stack.config_manager is not None:
            try:
                from . import permissions
                permissions.refresh_from_disk(self.stack.config_manager)
            except Exception as exc:  # noqa: BLE001 —— 权限刷新失败不拖主循环
                logger.debug("core: 权限热刷新失败（保持旧值）: %s", exc)
        bridge = self.stack.bridge
        # 多开（2026-11-03）：任意一个号从"没连上"变成"连上了"都算重连 ——
        # 只看主桥的话，第二个号断线重连期间的积压没人回头补批。
        try:
            conns = sum(int(getattr(br, "connections", 0) or 0)
                        for br in (self.stack.bridges or [bridge])
                        if br is not None)
        except Exception:
            conns = 0
        reconnecting = conns > 0 and self._last_connections <= 0
        self._last_connections = conns
        if reconnecting:
            logger.info("core: NapCat 已连上（0→1），开始补发断线期积压")
            # 2026-10-30：原来只发"已批准"的积压（见下面 send_approved），
            # 断线期写下的 pending 行没人回头重问，就永久卡在 outbox 里。
            # 名单这会儿刚拉完，重放一次批准闸 —— 她憋着的话才发得出去。
            try:
                _cm = getattr(self.stack, "chat_manager", None)
                _sink = _cm.get_qq_reply_sink() if _cm is not None else None
                if _sink is not None and hasattr(_sink, "replay_pending"):
                    _n = _sink.replay_pending()
                    if _n:
                        logger.info(
                            "core: 断线期 %d 条待批消息已补批准，交由 outbox 发送", _n)
            except Exception as exc:  # noqa: BLE001 —— 补偿失败不拖主循环
                logger.warning("core: pending 重放失败（下一拍再试）: %s", exc)
        # 收包路径健康 + 出站 drain：**每个桥各做一遍**（2026-11-03 多开）。
        # 单桥时这就是原来那段代码，一次循环而已 —— `_slot` 在没有列表
        # （老测试手工塞单例）时回落到单例字段，语义不变。
        for idx, br in enumerate(self.stack.bridges or [bridge]):
            try:
                b_conns = int(getattr(br, "connections", 0) or 0)
            except Exception:
                b_conns = 0
            if b_conns <= 0:
                continue
            # 收包路径健康：连着 ≠ 收得到（2026-10-28，边沿触发告警在桥内）
            try:
                br.check_receive_health()
            except Exception:  # noqa: BLE001 —— 健康检查失败不拖主循环
                pass
            sender = self._slot(self.stack.senders, self.stack.sender, idx)
            if sender is not None:
                try:
                    await sender.send_approved()
                except Exception as exc:  # noqa: BLE001 —— 一拍失败不拖主循环
                    logger.warning("core: outbox drain 失败（下一拍再试）: %s", exc)
            ps = self._slot(self.stack.profile_syncs, self.stack.profile_sync, idx)
            if ps is not None:
                try:
                    await ps.sync_once()
                    if self._ticks % 10 == 1:
                        await ps.pull()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("core: 自我形象同步失败: %s", exc)
            ss = self._slot(self.stack.sticker_syncs, self.stack.sticker_sync, idx)
            if self._ticks % 10 == 1 and ss is not None:
                try:
                    await ss.sync_once()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("core: 表情台账对账失败: %s", exc)

    async def outbox_tick(self) -> None:
        """2 秒一拍：只做出站 drain。

        为什么单独一拍：回复进 outbox 后，如果等 30 秒的 profile 钟才发送，
        对方会看到 30 秒以上的"已读不回"（2026-10-27 真机：10:05:54 入队，
        10:06:24 才发出去）。这一拍**不碰** profile/sticker 同步；断线时
        直接返回 —— 与 `tick` 同一条纪律：不发就不会白烧重试额度。

        多开时每个桥各 drain 一遍：两个号各自有自己的待发队列，主桥发出去
        不等于副桥的也发了。
        """
        bridge = self.stack.bridge
        for idx, br in enumerate(self.stack.bridges or [bridge]):
            try:
                conns = int(getattr(br, "connections", 0) or 0)
            except Exception:
                conns = 0
            if conns <= 0:
                continue
            sender = self._slot(self.stack.senders, self.stack.sender, idx)
            if sender is None:
                continue
            try:
                await sender.send_approved()
            except Exception as exc:  # noqa: BLE001 —— 一拍失败不拖快拍循环
                logger.warning(
                    "core: outbox drain 失败（快拍下一拍再试）: %s", exc)

    async def qzone_tick(self) -> None:
        """5 分钟一拍：到期的人设各做一次「发不发」的决定。"""
        for pub in self.stack.qzone_publishers:
            try:
                if not pub.due():
                    continue
                await pub.publish()
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: 发说说失败: %s", exc)

    async def qzone_request_tick(self) -> None:
        """30 秒一拍：处理 GUI(core 模式) 排进来的 `post_qzone` 请求。

        请求已经带着她写好的正文，这里**不再跑一次决策 LLM**，只过物理闸
        和发送。

        **只领自己的、只用自己的号发**（2026-11-03，主人定的规矩：
        「不同的人有不同账号，而且只能用自己的账号发信息」）。所以是
        "按桥遍历 → 每桥只 claim 自己 persona 的请求"，而不是"随便领一条
        再找桥"：后者一旦那个号没连上，就容易滑向"用主桥代发"，也就是
        冒名。没连上的号什么都不领，请求留 pending 等它。
        """
        cm = self.stack.chat_manager
        if cm is None or getattr(cm, "storage", None) is None:
            return
        bridges = self.stack.bridges or (
            [self.stack.bridge] if self.stack.bridge else [])
        if not bridges:
            return
        from .qzone_publisher import QzonePublisher, qzone_options
        from .qzone_requests import QzoneRequests

        reqs = QzoneRequests(cm.storage)
        try:
            cfg = self.stack.config_manager.get("qzone", {}) \
                if self.stack.config_manager is not None else {}
        except Exception:
            cfg = {}
        opts = qzone_options(cfg)

        for bridge in bridges:
            persona = str(getattr(getattr(bridge, "settings", None),
                                  "persona", "") or "")
            if not persona:
                continue
            try:
                conns = int(getattr(bridge, "connections", 0) or 0)
            except Exception:
                conns = 0
            if conns <= 0:
                continue          # 她的号没连上：不领，也不借别人的
            for _ in range(10):
                req = reqs.claim_next(persona=persona)
                if req is None:
                    break
                try:
                    pub = QzonePublisher(cm, persona, bridge, **opts)
                    result = await pub.publish_text(
                        req["text"], source=req.get("source") or "tool",
                        trigger="request")
                    if result.get("ok"):
                        reqs.mark_sent(req["id"], result.get("tid"))
                    else:
                        reqs.mark_failed(
                            req["id"],
                            result.get("reason") or result.get("error") or "")
                except Exception as exc:  # noqa: BLE001 —— 一条失败不拖下一拍
                    reqs.mark_failed(req["id"], str(exc))
                    logger.warning("core: 发说说请求失败: %s", exc)

    # ── 角色卡上的「接上 / 断开 QQ」（2026-11-03）────────────────────
    async def bridge_control_tick(self) -> None:
        """把角色卡上点的按钮落到实处。

        GUI 和 core 是两个进程：按钮点下去只能写一条 `bridge_requests`（库当
        邮箱，和发说说请求同一个范式），由这里取出来执行、回执写回库里给界面
        显示。**谁执行都得照配置走** —— 界面那份配置可能是旧的。
        """
        chat_manager = self.stack.chat_manager
        storage = getattr(chat_manager, "storage", None) \
            if chat_manager is not None else None
        if storage is None:
            return
        from .bridge_control import ACTION_ENABLE, BridgeControl

        ctl = BridgeControl(storage)
        if ctl.count_pending() <= 0:
            return
        # 界面是另一个进程，按钮填的号只落到磁盘上；core 这份 config_manager
        # 是**启动时**加载的。不在这里重读，就会拿旧的 token / 空的 self_uin
        # 去建桥 —— 2026-11-04 实测：界面显示已填好，core 连报三次
        # 「qq_bridge.token 必填」，6701 一次没监听起来。空拍不重读，省 IO。
        cfg = getattr(self.stack, "config_manager", None)
        if cfg is not None:
            try:
                cfg.reload()
            except Exception as exc:  # noqa: BLE001 —— 文件坏了别拖死这一拍
                logger.warning("core: 重载配置失败，沿用旧的: %s", exc)
        for _ in range(4):  # 一拍最多处理 4 条：连点刷出来的请求不拖死这一拍
            req = ctl.claim_next()
            if req is None:
                return
            persona = str(req.get("persona") or "")
            action = str(req.get("action") or "")
            try:
                if action == ACTION_ENABLE:
                    msg = await self.enable_bridge(persona)
                else:
                    msg = await self.disable_bridge(persona)
            except Exception as exc:  # noqa: BLE001 —— 坏一个号不拖别的
                logger.warning("core: %s 的 %s 请求失败: %s",
                               persona or "?", action, exc)
                ctl.mark_failed(req["id"], str(exc) or type(exc).__name__)
                continue
            ctl.mark_done(req["id"], msg)
            logger.info("core: %s", msg)

    async def enable_bridge(self, persona: str) -> str:
        """接上某个角色的 QQ 号（已经在听就复用，不重建）。

        绝不回落到 `qq_bridge` —— 回落等于拿主号的 token 和 uin 冒充别人。
        """
        from .qq_bridge import _build_one_bridge, strict_settings_for

        stack = self.stack
        chat_manager = stack.chat_manager
        if chat_manager is None:
            raise RuntimeError("core 里没有 chat_manager")
        persona = (persona or "").strip()
        if not persona:
            raise RuntimeError("请求里没有角色名")

        for br in list(stack.bridges or []):
            if _persona_of(br) != persona:
                continue
            if br.is_running:
                if getattr(br, "connections", 0):
                    return f"{persona} 的 QQ 已连接"
                return f"{persona} 的端口正在监听，等待 NapCat 接入"
            await br.start()
            _rebuild_derived(stack)
            return f"{persona} 的端口已重新监听，等待 NapCat 接入"

        settings, why = strict_settings_for(stack.config_manager, persona)
        if settings is None:
            raise RuntimeError(why or "这个角色没有可用的 QQ 配置")

        want_port = int(getattr(settings, "listen_port", 0) or 0)
        if want_port:
            for br in list(stack.bridges or []):
                port = int(getattr(br.settings, "listen_port", 0) or 0)
                if port == want_port:
                    raise RuntimeError(
                        f"端口 {port} 已经被 {_persona_of(br) or '另一个号'} 占着")

        br = _build_one_bridge(settings, chat_manager)
        stack.bridges.append(br)
        _wire_one_bridge(stack, br, primary=False)
        try:
            await br.start()
        except Exception:
            # 起不来就把刚塞进去的整套撤掉 —— 别留一个"存在但不在听"的洞
            _unwire_bridge_at(stack, len(stack.bridges) - 1)
            raise
        _rebuild_derived(stack)
        return f"{persona} 的端口 {want_port} 已启动，等待 NapCat 接入"

    async def disable_bridge(self, persona: str) -> str:
        """断开某个角色的号。

        只许断副桥：`stack.bridge/sender/settings` 都指着第一个，把它摘掉会
        让一票老调用方拿到 None。主号要停就改配置重启。
        """
        stack = self.stack
        persona = (persona or "").strip()
        for idx, br in enumerate(list(stack.bridges or [])):
            if _persona_of(br) != persona:
                continue
            if idx == 0:
                raise RuntimeError(
                    "主号不能在这里断 —— 它是配置里的第一条，"
                    "要停就改配置后重启")
            try:
                await br.stop()
            except Exception as exc:  # noqa: BLE001 —— 停不下来也照摘
                logger.warning("core: %s 停止时出错（照删）: %s", persona, exc)
            _unwire_bridge_at(stack, idx)
            _rebuild_derived(stack)
            return f"{persona} 已断开"
        raise RuntimeError(f"{persona} 本来就没在跑")

    async def life_tick(self) -> None:
        """60 秒一拍：到点的时钟各推进一步（没到点的一次 API 都不发）。

        语义与 GUI 侧 `_check_life_clocks` 一致 —— `due()` 不过零调用。
        """
        for clock in self.stack.life_clocks:
            try:
                schedule = getattr(clock, "schedule_daily", None)
                if schedule:
                    schedule()
                if not clock.due():
                    continue
                await clock.tick()
            except Exception as exc:  # noqa: BLE001 —— 一个时钟坏了不连坐别的
                logger.warning("core: 生活推进失败（%s）: %s",
                               getattr(clock, "persona", "?"), exc)

    async def proactive_tick(self) -> None:
        """她先开口：5 分钟一问「有没有说话的余地」。

        真正的节奏（30 分钟最小间隔/每日上限/收敛）在 ProactiveSystem 里；
        这里只是钟。fire() 内部生成什么、发不发、发谁，全归她。

        一个号一个（2026-11-03）：每个有 QQ 的角色各问各的 —— 大肥鱼想说话
        就走大肥鱼的号，不会借用银狼的。
        """
        for pro in (self.stack.proactive_qqs or
                    ([self.stack.proactive_qq] if self.stack.proactive_qq
                     else [])):
            try:
                if not pro.due():
                    continue
                await pro.fire()
            except Exception as exc:  # noqa: BLE001 —— 一个号失败不拖别的
                logger.warning("core: 主动消息失败（%s）: %s",
                               getattr(getattr(pro, "_settings", None),
                                       "persona", "?"), exc)

    async def peer_proactive_tick(self) -> None:
        """好感度够了主动找别人：10 分钟一问，due() 不过零 API。"""
        for peer in (self.stack.peer_proactives or
                     ([self.stack.peer_proactive] if self.stack.peer_proactive
                      else [])):
            try:
                if not peer.due():
                    continue
                await peer.fire()
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: 主动私聊失败（%s）: %s",
                               getattr(peer, "_persona", "?"), exc)

    async def reminder_tick(self) -> None:
        """到点提醒（2026-10-26）：主人托付过的事，到点了就先说一句。

        和「她先开口」是两回事，这点必须钉住：
        · `proactive_tick` 问的是「有没有说话的余地」，余地不够就不说；
        · 提醒是**主人当时的托付**，到点这件事本身没有商量余地 ——
          所以它不过 ProactiveSystem 的间隔/上限/收敛，只过物理边界
          （主人在不在这个出口上）。他让我六点喊他，六点就该有声音。

        投递走 QQ 主人私聊，不经 her 的渠道标记解析（那是她想说什么时
        才需要的东西，提醒的收件人是确定的）。

        抢执行权（claim）在 reminders 内部：core 和 GUI 各有一拍，谁先抢到
        谁投，另一个跳过。GUI 那一拍只负责应用内气泡（开机时 core 可能已经
        把 QQ 投了，气泡靠 pending_in_app 补显示）。
        """
        if self.stack.chat_manager is None:
            return
        try:
            if os.environ.get("PURESIS_REMINDER", "1") != "1":
                return
            from . import reminders
            sink = None
            owner_uin = ""
            try:
                owner_uin = str(getattr(self.stack.settings, "owner_uin", "") or "")
            except Exception:
                owner_uin = ""
            if not owner_uin and self.stack.proactive_qq is not None:
                owner_uin = str(getattr(self.stack.proactive_qq._settings,
                                       "owner_uin", "") or "")
            try:
                sink = self.stack.chat_manager.get_qq_reply_sink()
            except Exception:
                sink = None
            if not owner_uin or sink is None:
                return   # 物理边界：没有收件人时不投（台账留着，下次还有机会）

            cm = self.stack.chat_manager
            names = self.stack.persona_names or [self.stack.persona or "普瑞赛斯"]

            def _handle(_entry, text):
                sink.submit_reply(f"qq:{owner_uin}", str(text))

            for persona in names:
                await reminders.run_due(
                    cm.api_client, cm.persona_manager, persona, _handle)
        except Exception as exc:  # noqa: BLE001 —— 提醒失败不拖主循环
            logger.warning("core: 到点提醒失败: %s", exc)

    async def future_task_tick(self) -> None:
        """到点的定时任务真的去做（2026-10-28 接线）。

        执行权由 `future_task_runs` 的 claim 决定（core 与 GUI 回退模式同时
        拍钟也只执行一次）；结果投递跟提醒同一分工——**QQ 归 core，桌面
        归 GUI**。QQ 侧每次 drain 本轮刚执行完的 + 之前欠着的（GUI 没开、
        QQ 掉线那阵的结果不会丢，台账留着直到发出去）。
        """
        if self.stack.chat_manager is None:
            return
        try:
            if os.environ.get("PURESIS_FUTURE_TASK", "1") != "1":
                return
            from . import future_tasks
            cm = self.stack.chat_manager
            if getattr(cm, "storage", None) is None:
                return

            async def _exec(task):
                return await execute_future_task(cm, task)

            await future_tasks.run_due(cm.storage, _exec)

            owner_uin = str(getattr(self.stack.settings, "owner_uin", "") or "")
            if not owner_uin and self.stack.proactive_qq is not None:
                owner_uin = str(getattr(self.stack.proactive_qq._settings,
                                        "owner_uin", "") or "")
            try:
                sink = cm.get_qq_reply_sink()
            except Exception:
                sink = None
            if not owner_uin or sink is None:
                return   # 物理边界：没有收件人时不投（台账留着，下次还有机会）
            ft = future_tasks.FutureTasks(cm.storage)
            for run in ft.pending_qq():
                try:
                    sink.submit_reply(f"qq:{owner_uin}",
                                      future_tasks.format_run(run))
                except Exception:  # noqa: BLE001 —— 一条没发出去下一拍再发
                    continue
                ft.mark_qq_delivered(int(run["run_id"]))
        except Exception as exc:  # noqa: BLE001 —— 任务失败不拖主循环
            logger.warning("core: 定时任务拍钟失败: %s", exc)

    async def slang_tick(self) -> None:
        """黑话学习（2026-10-28）：群里的新梗她自己弄懂，落成普通记忆。

        成本闸都在模块里（每拍 1 群 2 词、新增 ≥5 条才判定）；这里只管
        节奏与隔离——一个人设学砸了不许拖别人。
        """
        if self.stack.chat_manager is None:
            return
        try:
            if os.environ.get("PURESIS_SLANG", "1") != "1":
                return
            from . import slang_learner
            cm = self.stack.chat_manager
            if getattr(cm, "storage", None) is None:
                return
            names = self.stack.persona_names or \
                [self.stack.persona or "普瑞赛斯"]
            for name in names:
                try:
                    learned = await slang_learner.learn_due(cm, name)
                    if learned:
                        logger.info("core: [%s] 学到新黑话：%s",
                                    name, "、".join(learned))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("core: [%s] 黑话学习失败（下一个继续）: %s",
                                   name, exc)
        except Exception as exc:  # noqa: BLE001 —— 学习失败不拖主循环
            logger.warning("core: 黑话拍钟失败: %s", exc)

    async def prime(self) -> None:
        """启动即补算离线空白（GUI 旧桥接路径的同款第一步）。

        catch_up 内部已限 LLM 次数（≤1 次/人设，life_clock G-2 钉着），
        这里只兜"炸了不许拖主循环"。
        """
        for clock in self.stack.life_clocks:
            try:
                produced = await clock.catch_up()
                if produced:
                    logger.info("core: [%s] 补算离线经历 %d 条",
                                getattr(clock, "persona", "?"), len(produced))
            except Exception as exc:  # noqa: BLE001
                logger.warning("core: [%s] 离线补算失败（不影响在线推进）: %s",
                               getattr(clock, "persona", "?"), exc)

    async def intake_tick(self) -> None:
        """每小时一拍：拉一轮推荐素材进每人设的素材库（批次 6a）。

        provider 为 None（未启用）时零开销跳过；run_intake 自吞异常。

        摄入成功后接着过一道「她看不看得上」（设计稿 §D）：以她的眼光
        生成一次判断，看中的进愿望清单。判断失败吞掉——摄入已经落库了，
        不能因为"她今天没看上什么"就把素材回滚。
        """
        cfg = getattr(self.stack, "config_manager", None)
        options = (cfg.get("content_intake", {}) or {}) if cfg else {}
        if callable(getattr(cfg, "reload", None)):
            try:
                cfg.reload()
                options = cfg.get("content_intake", {}) or {}
                self.stack.intake_provider = _intake_provider(options)
            except Exception as exc:
                logger.warning("core: 摄入配置重载失败，沿用当前配置: %s", exc)
        if self.stack.intake_provider is None:
            return
        from .content_intake import run_intake, top_items
        names = self.stack.persona_names or [
            getattr(c, "persona", "银狼") for c in self.stack.life_clocks]
        result = await asyncio.to_thread(run_intake, names, self.stack.intake_provider)
        project_personas = (options or {}).get("project_personas") or []
        if project_personas and self.stack.chat_manager:
            from .life_projects import advance
            for name in names:
                if name not in project_personas:
                    continue
                try:
                    manager = self.stack.chat_manager
                    from .affective import care_window
                    rules = manager.storage.memory_rules(name, f"owner:{name}")
                    if not care_window(manager._get_episodic(name), rules):
                        await advance(manager, name, top_items(name, limit=15))
                except Exception:
                    logger.exception("跨日笔记生成失败：%s", name)
        if not result:
            return
        if os.environ.get("PURESIS_WISHLIST", "1") != "1":
            return
        cm = self.stack.chat_manager
        if cm is None:
            return
        from . import wishlist
        for persona, n in result.items():
            try:
                fresh = top_items(persona, limit=int(n or 0))
                if not fresh:
                    continue
                added = await wishlist.judge_intake(
                    cm.api_client, cm.persona_manager, persona, fresh)
                if added:
                    logger.info("core: [%s] 看中 %d 件东西", persona, added)
            except Exception as exc:  # noqa: BLE001 —— 看不上不影响摄入
                logger.warning("core: [%s] 愿望判断失败（跳过）: %s", persona, exc)

    async def run(self) -> None:
        """主循环：桥 + 六拍钟。任何子任务死了整个 core 退出（由入口重启策略管）。"""
        # 2026-11-03 多开：**每个桥都要 start**。只启主桥的话，副桥的
        # WebSocket 监听端口永远不打开，NapCat 那边表现为"连不上"，
        # 而日志里主桥一切正常 —— 最难查的一类故障。
        bridge_tasks = [
            asyncio.ensure_future(br.start())
            for br in (self.stack.bridges or ([self.stack.bridge]
                                              if self.stack.bridge else []))
            if br is not None
        ]
        # Bind OneBot first so NapCat can reconnect while life catch-up waits on its model.
        try:
            await asyncio.gather(*bridge_tasks)
        except BaseException:
            for task in bridge_tasks:
                task.cancel()
            await asyncio.gather(*bridge_tasks, return_exceptions=True)
            raise
        async def run_life():
            await self.prime()
            await self._loop(self.life_tick, LIFE_TICK_SEC)

        tasks = [
            *bridge_tasks,
            asyncio.ensure_future(self._loop(self.tick, TICK_SEC)),
            asyncio.ensure_future(
                self._loop(self.outbox_tick, OUTBOX_TICK_SEC)),
            asyncio.ensure_future(self._loop(self.qzone_tick, QZONE_TICK_SEC)),
            asyncio.ensure_future(
                self._loop(self.qzone_request_tick, QZONE_REQUEST_TICK_SEC)),
            asyncio.ensure_future(run_life()),
            asyncio.ensure_future(self._loop(self.intake_tick, INTAKE_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.proactive_tick, PROACTIVE_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.peer_proactive_tick, PEER_PROACTIVE_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.reminder_tick, REMINDER_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.future_task_tick, FUTURE_TASK_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.slang_tick, SLANG_TICK_SEC)),
            asyncio.ensure_future(self._loop(
                self.bridge_control_tick, BRIDGE_CONTROL_TICK_SEC)),
        ]
        tasks = [t for t in tasks if t is not None]
        try:
            await asyncio.gather(*tasks)
        finally:
            for t in tasks:
                if not t.done():
                    t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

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
    from .core_supervisor import ROLE
    return (is_role_running(Path(app_root), role=ROLE)
            or is_role_running(Path(app_root), role="core"))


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
        with err:
            proc = subprocess.Popen(cmd, cwd=str(root), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=err,
                                    creationflags=flags)
        logger.info("core: 已拉起无头宿主 pid=%s (%s)", proc.pid, cmd)
        return proc
    except Exception as exc:  # noqa: BLE001 —— 拉不起来时 GUI 继续用旧路径
        logger.warning("core: 拉起失败: %s", exc)
        return None
