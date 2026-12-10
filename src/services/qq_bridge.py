"""QQ 桥接 —— NapCat（OneBot 11）反向 WebSocket 接入，B2.0「只收不发」。

为什么是反向 WebSocket：由 NapCat 主动连我们，重连逻辑归它，我们只监听
127.0.0.1；同机其它程序也能连本机端口，所以 **token 必填**。

入站路径是固定的，不许抄近路：

    NapCat event
      → normalize_event()          转成统一 dict（认清谁是谁）
      → write_gate.submit()        只 INSERT，进 inbox
      → write_gate.drain()         唯一写者
         → on_incoming(payload, contact_id)
            → chat_manager.add_user_message(..., contact_id=...)

B2.0 的边界（有意为之）：
  · **只收不发** —— `outbox` 表已建好但这一期没人往里写。
  · 图片只记元数据（url / 文件名），不做视觉理解 —— 那要调模型，属于
    B2.1 出站前后的事，硬塞进来会让单测必须联网。
  · 群聊只入库；只有 B3 才会考虑主动插话。

一句话记住这层的职责：**它不是聊天逻辑，是"把外面的世界翻译成这个库
认得的样子"的翻译层。** 任何想在这里顺手回一句话的念头都要掐掉。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.path_utils import data_root
from .contact_registry import (
    TIER_NAMES,
    TIER_OWNER,
    TIER_UNKNOWN,
    owner_id,
    qq_id,
)

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# OneBot 11 里我们关心的事件。其余一律丢弃并记 debug —— 白名单而不是黑名单，
# 因为 NapCat 的事件类型会随版本增加，黑名单等于默认放行没见过的输入。
_PRIVATE_MSG = "message.private"
_GROUP_MSG = "message.group"
_GROUP_INCREASE = "notice.group_increase"
_HEARTBEAT = "meta_event.heartbeat"
_LIFECYCLE = "meta_event.lifecycle"

MAX_TEXT_LEN = 4000          # 单条入站文本上限，超出截断（防一份长文撑爆 prompt）
BRIDGE_STATE_SAVE_S = 30.0   # 状态落盘节流，不是每条消息都写盘


class QqActionUnconfirmed(RuntimeError):
    """已尝试向 NapCat 写入，但无法确认它是否执行了这次请求。"""


@dataclass
class QqBridgeSettings:
    """`config/settings.json` 的 `qq_bridge` 段。

    默认全关。`enabled=false` 时**不建套接字、不写任何文件**，程序行为与
    接入 QQ 之前逐字节相同（门禁 G-31）。
    """

    enabled: bool = False
    # 桥标识（2026-11-03 多开）：一个桥管一个 QQ 号。「银狼那个号」与
    # 「大肥鱼那个号」是两个桥，各自端口、各自 token、各自 persona。
    # 单桥时代这个字段是空串，日志里就显示 persona，行为不变。
    bridge_id: str = ""
    listen_host: str = "127.0.0.1"
    listen_port: int = 6700
    token: str = ""
    persona: str = "银狼"
    self_uin: str = ""
    owner_uin: str = ""
    mode: str = "L0"
    l1_allow: str = ""
    # 群聊自由发言（B3 前置）。默认关 = B2 的「群里只入库不出声」逐字节不变；
    # 打开后群里任何人说话都可能被她接一句，且**不经审核直接发出去**。
    # 它不挂在 `mode` 上：私聊仍受 L0/L1 约束，群聊是她自己的场子。
    group_autonomy: bool = False
    # 同一个群两次开口的最小间隔（秒）。0 = 不限。
    # 2026-10-23 用户定：默认关掉这道冷却 —— 群里十条消息她该有十次回应机会，
    # "你回复的好慢"那次实际就是被它吞掉的。真正防刷屏的换成下面的连发合并。
    group_min_interval_s: int = 0
    # 没被叫到、也没人在问的时候，她插一句的概率（0~1，`group_autonomy` 打开时生效）。
    # 2026-12-10：原来过了冷却就必接 —— 群里十条陈述句她接十条，比不回还假。
    # 问句（「有人知道这个怎么弄吗」）不看这个概率，那是在等谁都能答。0 = 从不搭话。
    group_ambient_rate: float = 0.15
    # 同一个人连发多条，窗口内合并成一次生成（秒）。0 = 不合并。
    # 键是"联系人|发送者"，所以群里 A、B 各说一句仍然各回一次；
    # 只有同一个人自己连说的几句才是"一句意思拆成几段"。
    merge_window_s: float = 3.0
    max_out_per_10min: int = 6
    typing_delay_ms_per_char: int = 45
    typing_delay_max_ms: int = 3000

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "QqBridgeSettings":
        raw = raw or {}
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in raw.items() if k in known})

    def validate(self) -> None:
        """启动前自检。宁可起不来，也不要在"以为开了"的状态下静默空转。"""
        if self.mode not in ("L0", "L1", "L2"):
            raise ValueError(
                f"qq_bridge.mode 只允许 'L0'（人工审核）、'L1'（白名单自动放行）"
                f"或 'L2'（只对 QQ 好友全自动），收到 {self.mode!r}。"
            )
        if self.mode == "L1":
            allow = [s.strip() for s in str(self.l1_allow or "").split(",") if s.strip()]
            if not allow:
                raise ValueError(
                    "qq_bridge.l1_allow 必填：L1 是白名单自动回复，空名单等于"
                    "对所有人放行。先把信任的 QQ 号填进去再开 L1。"
                )
        if not self.enabled:
            return
        if not self.token:
            raise ValueError("qq_bridge.token 必填：反向 WS 监听本机端口，同机程序也能连")
        if not self.owner_uin:
            raise ValueError(
                "qq_bridge.owner_uin 必填：这是唯一能让 trust_tier=0 的号，"
                "不能从消息内容推断"
            )
        # 0 = 让系统分配（测试用）。别把测试钉在 6700：那是生产端口，
        # 本机真跑着桥接时 4 条 WS 用例会集体 Errno 10048 变红（2026-10-29 踩过）。
        if not (0 <= int(self.listen_port) <= 65535):
            raise ValueError(f"qq_bridge.listen_port 越界: {self.listen_port}")


def bridge_settings_list(config_manager) -> List[QqBridgeSettings]:
    """解析出**所有**要起的桥。2026-11-03 多开。

    两条路，二选一，绝不混用 —— 「两份配置各说各的」比「只有一份」难排查
    一百倍：

    - **多桥**：settings 里有 `qq_bridges`（数组），逐条解析。每条只写自己
      与众不同的字段即可，缺的从 `qq_bridge`（老的那块）继承 —— 主人只有
      一个号，`owner_uin` 没必要写两遍。
    - **单桥**：没有 `qq_bridges`，读 `qq_bridge`（一个对象）。这条路与
      2026-11-02 之前**逐字节相同**，包括 `validate()` 抛异常的行为 ——
      门禁 G-31 钉的就是它。

    多桥模式下**坏一条不拖死全部**：端口写错/缺 token 的那条跳过并告警，
    其余的照常起。单桥模式下照旧抛 ValueError（配置错了就该起不来，
    免得"以为开着"静默空转）。
    """
    raw_root: Dict[str, Any] = {}
    if config_manager is not None:
        try:
            for key in ("qq_bridge", "qq_bridges"):
                got = config_manager.get(key, {})
                if isinstance(got, (dict, list)):
                    raw_root[key] = got
        except Exception:
            raw_root = {}

    items = raw_root.get("qq_bridges")
    if not isinstance(items, list) or not items:
        return [QqBridgeSettings.from_dict(raw_root.get("qq_bridge") or {})]

    base_raw = raw_root.get("qq_bridge")
    base_raw = dict(base_raw) if isinstance(base_raw, dict) else {}
    out: List[QqBridgeSettings] = []
    seen: set = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            logger.warning("qq_bridges[%d] 不是对象，跳过", idx)
            continue
        merged = {**base_raw, **item}
        st = QqBridgeSettings.from_dict(merged)
        st.bridge_id = (st.bridge_id or st.persona or f"bridge{idx}").strip()
        try:
            st.validate()
        except ValueError as exc:
            logger.warning("qq_bridges[%d]（%s）配置不合法，跳过: %s",
                           idx, st.bridge_id, exc)
            continue
        if not st.enabled:
            continue
        if st.bridge_id in seen:
            logger.warning("qq_bridges[%d] 的 bridge_id=%r 重复，跳过"
                           "（同一个 id 只能挂一个号）", idx, st.bridge_id)
            continue
        # 端口撞车在 Windows 上表现为 Errno 10048，日志里只有一行
        # "address in use"，根本看不出是哪两个桥打架 —— 启动前先挡掉。
        clash = next((b for b in out if b.listen_port == st.listen_port), None)
        if clash is not None and st.listen_port != 0:
            logger.warning(
                "qq_bridges[%d]（%s）端口 %d 与 %s 撞车，跳过",
                idx, st.bridge_id, st.listen_port, clash.bridge_id)
            continue
        seen.add(st.bridge_id)
        out.append(st)
    return out


def raw_settings_for_persona(config_manager, persona: str) -> Dict[str, Any]:
    """取「这个角色绑的是哪个 QQ 号」那一份配置（原始 dict，继承已补齐）。

    多开时同一份 settings.json 里躺着好几个号的配置，而权限判断
    （`contact_view` 的 L1/L2 放权）和发送链路都只想要「我现在这个角色」
    那一条。没有 `qq_bridges` 时就是老的 `qq_bridge`，逐字节不变。

    找不到匹配就回落 `qq_bridge`（主桥那份）—— **不要回落空 dict**：
    空 dict 读出来的 `mode` 是 L0，等于悄悄把这个号降成"条条都要人工审"，
    表现是"她突然不回话了"，而日志里一行错都没有。
    """
    raw_root: Dict[str, Any] = {}
    if config_manager is not None:
        for key in ("qq_bridge", "qq_bridges"):
            try:
                got = config_manager.get(key, None)
            except Exception:  # noqa: BLE001
                got = None
            if isinstance(got, (dict, list)):
                raw_root[key] = got

    base = raw_root.get("qq_bridge")
    base = dict(base) if isinstance(base, dict) else {}
    items = raw_root.get("qq_bridges")
    if not isinstance(items, list) or not items or not persona:
        return base
    want = str(persona).strip()
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = str(item.get("bridge_id") or "").strip()
        pname = str(item.get("persona") or "").strip()
        if want and want in (pid, pname):
            return {**base, **item}
    return base


def strict_settings_for(config_manager, persona: str):
    """多开列表里**精确**取这个角色那条；取不到返回 (None, 原因)。

    与 `raw_settings_for_persona` 的区别是**绝不回落 `qq_bridge`**：
    - 读放权配置时该回落（缺了就按主桥的来，她还能说话）；
    - 建桥时不能回落 —— 回落意味着拿银狼的 token / uin / 端口去给大肥鱼
      建一条桥，界面上写着"接上了"，实际是两个人的号串在一起。

    返回值第二项是给人看的一句话（`QqBridgeSettings` 校验失败时把原因带出来，
    角色卡上的按钮要能说清"为什么没连上"）。
    """
    persona = str(persona or "").strip()
    if not persona:
        return None, "没说是哪个角色"
    base: Dict[str, Any] = {}
    items = None
    if config_manager is not None:
        try:
            got_base = config_manager.get("qq_bridge", None)
            base = dict(got_base) if isinstance(got_base, dict) else {}
        except Exception:  # noqa: BLE001
            base = {}
        try:
            items = config_manager.get("qq_bridges", None)
        except Exception:  # noqa: BLE001
            items = None
    if not isinstance(items, list) or not items:
        return None, "还没配过多开的号（只有一块老配置）"
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        pid = str(item.get("bridge_id") or "").strip()
        pname = str(item.get("persona") or "").strip()
        if persona not in (pid, pname):
            continue
        merged = {**base, **item}
        # 按钮点的是"接上"，配置里写着 enabled=false 也照接 —— 否则用户得
        # 先改文件再点按钮，等于按钮没用。
        merged["enabled"] = True
        try:
            st = QqBridgeSettings.from_dict(merged)
        except Exception as exc:  # noqa: BLE001
            return None, f"配置读不出来: {exc}"
        st.bridge_id = (st.bridge_id or st.persona or f"bridge{idx}").strip()
        try:
            st.validate()
        except ValueError as exc:
            return None, f"配置不合法: {exc}"
        return st, ""
    return None, "这个角色还没配 QQ 号"


def select_bridge(bridges, persona: str):
    """从桥列表里挑「这个角色那个号」。

    挑不到就给第一个（主桥）—— 宁可让她用主号说话，也不要因为找不到
    路由就整个不吭声。单桥时永远命中第一个，行为与多开之前一致。
    """
    items = [b for b in (bridges or []) if b is not None]
    if not items:
        return None
    want = str(persona or "").strip()
    if want:
        for b in items:
            st = getattr(b, "settings", None)
            if st is None:
                continue
            if want in (str(getattr(st, "persona", "") or "").strip(),
                        str(getattr(st, "bridge_id", "") or "").strip()):
                return b
    return items[0]


def select_sync(syncs, bridges, persona: str):
    """与 `select_bridge` 同一个下标取同步器 —— 两个列表必须一一对应。"""
    bridge = select_bridge(bridges, persona)
    items = list(syncs or [])
    if bridge is None or not items:
        return None
    try:
        idx = list(bridges or []).index(bridge)
    except ValueError:
        return items[0] if items else None
    return items[idx] if idx < len(items) else None


# ── 事件归一化 ──────────────────────────────────────────────────

def _segments_text(message: Any, self_uin: str = "",
                   quote_text: str = "", forward_text: str = "") -> tuple:
    """从 OneBot 消息段里取纯文本，并收集图片段。

    `self_uin` 是「她自己的 QQ 号」：给了就**认得出来哪一条 @ 是 @ 她**，
    并把 `@你` 写进正文。B2 时这里恒为空串，于是别人的 @ 一律渲染成
    `@某人` —— 她自己都不知道有人在叫她，群聊也就无从谈起「接一句」。

    `quote_text` / `forward_text` 是 `_handler` 入箱前异步解析好的引用/合并
    转发内容（`[引用 名字：原文]` / `[合并转发：…]`）——引用关系曾在这里被
    直接丢弃，她在群里永远看不到"这句话是在回谁"。
    """
    if isinstance(message, str):
        return message, []
    if not isinstance(message, list):
        return "", []
    parts: List[str] = []
    images: List[Dict[str, str]] = []
    if quote_text:
        parts.append(quote_text)
    if forward_text:
        parts.append(forward_text)
    for seg in message:
        if not isinstance(seg, dict):
            continue
        seg_type = seg.get("type")
        data = seg.get("data") or {}
        if seg_type == "text":
            parts.append(str(data.get("text") or ""))
        elif seg_type == "at":
            qq = str(data.get("qq") or "")
            # 只留可见的 @ 文案，QQ 号本身不塞进正文（正文要进 prompt 与记忆）
            if qq == "all":
                parts.append("@你")
            elif qq and self_uin and qq == str(self_uin):
                parts.append("@你")
            else:
                parts.append("@某人")
        elif seg_type == "image":
            images.append({
                "file": str(data.get("file") or ""),
                "url": str(data.get("url") or ""),
                "sub_type": str(data.get("sub_type") or ""),
            })
        elif seg_type == "face":
            from .qq_faces import face_maps
            name = face_maps()[1].get(str(data.get("id")))
            parts.append(f"[{name}]" if name else "[表情]")
        elif seg_type in ("mface", "marketface"):
            parts.append("[表情包]")
            images.append({"file": str(data.get("file") or ""),
                           "url": str(data.get("url") or ""),
                           "sub_type": "sticker"})
        elif seg_type == "video":
            parts.append("[视频]")
        elif seg_type == "record":
            parts.append("[语音]")
        elif seg_type == "reply":
            # 引用关系由 `_handler` 的 `_enrich_extras` 解析成 quote_text
            # 注在正文最前（2026-10-28）；这里跳过原始段，避免重复。
            continue
        elif seg_type == "forward":
            # 合并转发卡片同上：解析成 forward_text 注在正文最前。
            continue
    text = "".join(parts).strip()
    return text[:MAX_TEXT_LEN], images


def at_self(message: Any, self_uin: str) -> bool:
    """这条消息里有没有 @ 到她自己（`@全体` 也算 —— 那是一声吆喝）。

    单独成函数而不是在 `_segments_text` 里返回第二个值，是因为调用方只有
    群聊那一个分支需要它；塞进文本里表达「被叫到了」只能靠约定字符串，
    一改渲染文案就静默失效。
    """
    own = str(self_uin or "").strip()
    if not own or not isinstance(message, list):
        return False
    for seg in message:
        if not isinstance(seg, dict) or seg.get("type") != "at":
            continue
        data = seg.get("data") or {}
        qq = str(data.get("qq") or "")
        if qq == "all" or qq == own:
            return True
    return False


def at_others(message: Any, self_uin: str) -> bool:
    """这条消息有没有 @ 某个**具体的人**（不是她、也不是 @全体）。

    2026-12-10：群聊里最容易被漏掉的一层——两个人正在互相 @ 说话，
    她插进去就是打断。`at_self` 只回答「叫的是不是我」，回答不了
    「叫的是别人」，所以这里必须单独一个函数：两种情况都要能区分，
    而"没有 at 段"既不是叫我也不是叫别人。
    """
    own = str(self_uin or "").strip()
    if not isinstance(message, list):
        return False
    for seg in message:
        if not isinstance(seg, dict) or seg.get("type") != "at":
            continue
        qq = str((seg.get("data") or {}).get("qq") or "")
        if qq and qq != "all" and qq != own:
            return True
    return False

#: 中点名句式里的"你"后面跟什么，才算在问别人。只认明确的征询，
#: 不做泛泛的问号判断 —— "今天谁去吃饭？"不是在点某个人。
_ASKING = re.compile(
    r"(你觉得|你认为|你说呢|你说说|你怎么看|你咋看|你怎么想|你来说|你回答|"
    r"你看呢|你什么意见|你觉得呢|你说句话)")

#: 这些不是人名。昵称里出现它们时（"大家"、"各位"）不当成点名。
_NOT_A_NAME = frozenset({
    "大家", "各位", "你们", "我们", "他们", "她们", "有人", "谁", "别人",
    "这里", "那边", "这个", "那个", "什么", "怎么", "为啥", "因为", "所以",
})

#: 名字后面多少个字以内出现征询词才算"点了这个人"。
_ASK_WINDOW = 12


#: 问句里"在发问"的硬信号。`呢` 不算 —— 陈述句尾部太常见（「我还没吃呢」）。
_QUESTION_MARK = re.compile(r"[?？]")
_ASK_WORD = re.compile(
    r"(怎么|为什么|为啥|怎么办|谁|哪个|哪里|哪儿|多少|能不能|可不可以|"
    r"有没有|是不是|要不要|会不会|行不行|有谁)")


def group_topic_relevant(text: Any) -> bool:
    """这句是不是在跟**群里所有人**说话（她可以接）。

    2026-12-10：没被叫到、也没人在点别人时，"接不接"原先只能靠冷却兜底，
    结果就是过了冷却的每条陈述句她都接。问句是这里唯一不用猜的信号 ——
    有人问「谁知道」就是在等谁都能答。
    """
    t = str(text or "")
    if not t:
        return False
    return bool(_QUESTION_MARK.search(t) or _ASK_WORD.search(t))

def addressed_to_others(text: Any, known_names: Any, self_names: Any) -> bool:
    """这句是在问**另一个人**吗（「小明你说呢」这种不带 @ 的点名）。

    2026-12-10：中文群里点名很少带 @，只认 `at` 段会把最常见的场合漏掉。

    三条保守规则，宁可漏判也不误伤：

    - 句子里出现**她自己的名字** → 一律不算在问别人（那是叫她）；
    - 名字至少两个字（单字昵称和普通词撞得太狠）；
    - 名字后面 `_ASK_WINDOW` 字内要有明确征询词（见 `_ASKING`）。
    """
    t = str(text or "")
    if not t:
        return False
    for own in (self_names or ()):
        own = str(own or "").strip()
        if own and own in t:
            return False
    for name in (known_names or ()):
        name = str(name or "").strip()
        if len(name) < 2 or name in _NOT_A_NAME:
            continue
        start = t.find(name)
        while start >= 0:
            window = t[start + len(name): start + len(name) + _ASK_WINDOW]
            if _ASKING.search(window):
                return True
            start = t.find(name, start + 1)
    return False

def sender_display_name(raw: Dict[str, Any]) -> str:
    """从 OneBot 事件里取"这个人怎么称呼自己"。

    只读事件自带的 `sender.card`（群名片）与 `sender.nickname`，**不调任何
    action** —— `get_stranger_info` 要多一次网络往返，且 NapCat 的事件里本来
    就有这两个字段。群名片优先：群里他自称什么比 QQ 昵称更贴近当下语境。

    纯函数：没有 sender 段就返回空串，调用方据此决定"建档但先不取名"。
    """
    sender = raw.get("sender")
    if not isinstance(sender, dict):
        return ""
    for key in ("card", "nickname"):
        value = str(sender.get(key) or "").strip()
        if value:
            return value
    return ""


def normalize_event(raw: Any, settings: QqBridgeSettings) -> Optional[Dict[str, Any]]:
    """OneBot 11 事件 → 统一 dict。不认识的事件返回 None（丢弃）。

    归属规则（B1 §2.3 定的 sender/contact 分离，这里是它第一次真用上）：

    | 来源 | contact_id | sender_id | tier |
    |---|---|---|---|
    | 私聊，主人 | `owner:<persona>` | 同左 | 0 |
    | 私聊，别人 | `qq:<uin>` | 同左 | 2 |
    | 群聊 | `qq:group:<gid>` | `qq:<uin>` | 取 sender 的 |
    """
    if not isinstance(raw, dict):
        return None
    post_type = raw.get("post_type")
    owner = str(settings.owner_uin or "")
    persona = settings.persona or ""

    if post_type == "message":
        msg_type = raw.get("message_type")
        user = str(raw.get("user_id") or "")
        if not user:
            return None
        text, images = _segments_text(
            raw.get("message"),
            self_uin=str(settings.self_uin or ""),
            quote_text=str(raw.get("_puresis_quote") or ""),
            forward_text=str(raw.get("_puresis_forward") or ""))
        segments = raw.get("message")
        media = []
        if isinstance(segments, list):
            for segment in segments:
                if not isinstance(segment, dict) or segment.get("type") not in ("video", "record"):
                    continue
                data = segment.get("data") or {}
                if isinstance(data, dict):
                    media.append({"kind": segment["type"],
                                  "id": str(data.get("file_id") or data.get("file") or "")[:2048]})
        is_owner = bool(owner) and user == owner
        tier = TIER_OWNER if is_owner else TIER_UNKNOWN
        base = {
            "persona_id": persona,
            "text": text,
            "images": images,
            "media": media[:3],
            "sender_id": qq_id(user),
            # 建档用的称呼（B1 §2.1）。群名片优先于昵称，取不到就是空串。
            "sender_name": sender_display_name(raw),
            "trust_tier": tier,
            "tier_name": TIER_NAMES.get(tier, ""),
            "raw_message_id": raw.get("message_id"),
            "time": raw.get("time"),
            "raw_post_type": post_type,
            # 去重键**只在这里算一次**（私聊与群聊共用）：分散在两个分支里写
            # 两份，改一份漏一份是静默的 —— 变异测试只打中其中一个分支。
            "dedup_key": (f"qq:{raw.get('message_id')}"
                          if raw.get("message_id") is not None else None),
        }
        if msg_type == "group":
            group = str(raw.get("group_id") or "")
            if not group:
                return None
            addressed = bool(persona and re.match(
                rf"^{re.escape(persona)}(?:$|[\s，,！!？?。～~：:])", text))
            return dict(
                base, kind=_GROUP_MSG,
                contact_id=qq_id(f"group:{group}"),
                is_group=True, group_id=group,
                # 群聊自由发言（B3 前置）用它判断「她是被叫到的，还是自己凑上去」。
                # 私聊分支不带这个键 —— 那个语境下「被 @"没有意义。
                at_self=(at_self(raw.get("message"), settings.self_uin)
                         or bool(raw.get("_puresis_reply_self"))
                         or addressed),
                # 「他们在跟别人说话」——@ 了某个具体的人。群聊插话闸要用它。
                at_others=at_others(raw.get("message"), settings.self_uin),
            )
        return dict(base, kind=_PRIVATE_MSG,
                    contact_id=owner_id(persona) if is_owner else qq_id(user),
                    is_group=False, group_id="")

    if post_type == "notice" and raw.get("notice_type") == "group_increase":
        group = str(raw.get("group_id") or "")
        user = str(raw.get("user_id") or "")
        if not group or not user:
            return None
        return {
            "kind": _GROUP_INCREASE,
            "persona_id": persona,
            "contact_id": qq_id(f"group:{group}"),
            "sender_id": qq_id(user),
            "trust_tier": TIER_UNKNOWN,
            "is_group": True,
            "group_id": group,
            "text": "",
            "images": [],
            "dedup_key": None,  # 加群通知没有 message_id，靠 (group,user) 不重投
        }

    if post_type == "meta_event":
        meta = raw.get("meta_event_type")
        if meta in ("heartbeat", "lifecycle"):
            return {
                "kind": _LIFECYCLE if meta == "lifecycle" else _HEARTBEAT,
                "persona_id": persona,
                "contact_id": owner_id(persona),
                "sender_id": "",
                "trust_tier": TIER_OWNER,
                "is_group": False,
                "group_id": "",
                "text": "",
                "images": [],
                "dedup_key": None,
                "status": (raw.get("status") or {}),
            }
    return None


def event_kind_to_inbox_kind(kind: str) -> Optional[str]:
    """哪些事件要进 library。心跳不进 —— 那是连接状态，不是内容。"""
    if kind == _HEARTBEAT:
        return None
    if kind in (_PRIVATE_MSG, _GROUP_MSG):
        return "incoming_msg"
    if kind == _GROUP_INCREASE:
        return "event"
    return None


# ── 桥接本体 ────────────────────────────────────────────────────


class QqBridge:
    """反向 WS 服务端 + 事件翻译 + inbox 投递。

    不持有 ChatManager：入站落地由 `on_incoming` 回调注入，
    这样这一层可以在没有任何 GUI / 会话栈的环境里被单测直接驱动。
    """

    def __init__(self, settings: QqBridgeSettings, write_gate,
                 on_incoming: Optional[Callable[[dict, str], None]] = None,
                 state_path: Optional[str] = None):
        self._settings = settings
        self._gate = write_gate
        self._on_incoming = on_incoming
        self._state_path = state_path or str(
            data_root() / "memories" / f"{settings.persona}_bridge_state.json"
        )
        self._server = None
        self._drain_task: Optional[asyncio.Task] = None
        self._connected = 0
        self._last_state_save = 0.0
        # B2.1 出站：action 请求 → 等 NapCat 回来 `{"echo": ...}` 的响应
        self._conn = None
        self._pending_actions: Dict[str, asyncio.Future] = {}
        self._echo_seq = 0
        self.stats: Dict[str, int] = {
            "events": 0, "accepted": 0, "duplicates": 0, "dropped": 0,
            "actions": 0, "action_errors": 0, "rejected": 0,
        }
        # ── 收包路径健康（2026-10-28，逆向 qq-bridge 借来的一课）──
        # 「连上了 ≠ 收得到」：NapCat 进程与这条 WS 都活着时，QQ 侧数据链路
        # 仍可能已经死了（hook 类框架的通病，10-27 那次断链的近亲）。桥接本身
        # 不可能造成这种失败，它该做的是把这个失败变得**可诊断**：
        #   · last_packet_at   —— 最近一个来自 NapCat 的帧（含心跳）。
        #     心跳停了 = 上游进程/链路卡死（另一类故障，与"收不到 QQ 数据"措辞分开）；
        #   · hb_good          —— 心跳载荷 status.good（OneBot 约定字段）。
        #     NapCat 若提供且自报 False = 上游自己说接收链路不健康；
        #   · 两个信号都**边沿触发**告警，避免每拍钟刷屏。
        self._last_packet_at: float = 0.0
        self._last_heartbeat_at: float = 0.0
        self._hb_interval_s: float = 30.0    # 心跳间隔（NapCat 心跳事件带 interval 毫秒）
        self._hb_good: Optional[bool] = None
        self._health_degraded: bool = False
        # 引用/转发解析的小缓存（同一条消息被反复引用时不重查 NapCat）
        self._msg_cache: "Dict[str, str]" = {}

    # ── 收包路径健康 ─────────────────────────────────────────

    def receive_health(self) -> Dict[str, Any]:
        """只读快照：连接层与"QQ → NapCat → 这条 WS"的数据链路各是各的。

        `heartbeat_silent` 只能证明"连它都没动静了"（进程/WS 层）；
        `good` 是 NapCat 对自己接收链路的自评（OneBot 心跳的 status.good，
        某些实现不带这个字段 —— 不带就当不知道，不能当坏）。
        """
        now = datetime.now().timestamp()
        hb_ago = now - self._last_heartbeat_at if self._last_heartbeat_at else None
        pkt_ago = now - self._last_packet_at if self._last_packet_at else None
        # 阈值：3 个心跳周期，最短 90 秒（心跳是上游本地定时器无条件发的，
        # 收不到心跳 = 链路/进程层的问题，与群静不静无关）
        silent_after = max(3.0 * self._hb_interval_s, 90.0)
        silent = bool(self._last_heartbeat_at) and hb_ago > silent_after
        confirmed = self._hb_good is False
        if confirmed:
            hint = ("QQ 上游自报接收链路异常（心跳 status.good=false）："
                    "NapCat 侧收不到 QQ 客户端的数据，消息进不来。"
                    "这不是桥接的问题——请查看 NapCat 的日志（找 receive/hook 相关行）。")
        elif silent:
            hint = (f"WS 未断但 {int((hb_ago or 0) / 60)} 分钟没收到任何帧"
                    f"（连心跳都没有）：NapCat 进程或链路疑似卡死。"
                    f"请查看 NapCat 是否还在正常运行。")
        else:
            hint = ""
        return {
            "connected": self._connected > 0,
            "last_packet_ago_s": round(pkt_ago, 1) if pkt_ago is not None else None,
            "last_heartbeat_ago_s": round(hb_ago, 1) if hb_ago is not None else None,
            "heartbeat_interval_s": self._hb_interval_s,
            "good": self._hb_good,
            "heartbeat_silent": silent,
            "degraded": confirmed or silent,
            "hint": hint,
        }

    def check_receive_health(self) -> None:
        """边沿触发的健康告警：只在状态翻转时打日志，不刷屏。

        由常驻拍钟（core 30s tick / GUI 同步定时器）周期调用。已断开时静默
        （断开本身有连接日志），只管"连着但不健康"这一形态。

        快照同时并进自己的 state 文件（`_persist_receive_health`）：健康
        面板在**另一个进程**里，读日志看不到这边，读文件才够得着 —— 这是
        core 与 GUI 之间唯一现成的通道。
        """
        if self._connected <= 0:
            self._health_degraded = False
            return
        snap = self.receive_health()
        if snap["degraded"] and not self._health_degraded:
            self._health_degraded = True
            logger.warning("QQ 上游不健康：%s", snap["hint"])
            self._persist_receive_health(snap, force=True)
        elif not snap["degraded"] and self._health_degraded:
            self._health_degraded = False
            logger.info("QQ 上游已恢复正常（心跳在流、自评未报异常）")
            self._persist_receive_health(snap, force=True)
        else:
            self._persist_receive_health(snap)

    def _persist_receive_health(self, snap: Dict[str, Any],
                                force: bool = False) -> None:
        """把接收健康快照并进 bridge state 文件（`data/memories/*_bridge_state.json`）。

        翻转时 force 立即写；平时走 `_save_state` 的 30s 节流。写失败不拦
        拍钟 —— 面板那一行退回"记录停更"，比让拍钟炸掉强。
        """
        try:
            self._save_state(
                force=force,
                receive_health={
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "degraded": bool(snap.get("degraded")),
                    "hint": str(snap.get("hint") or ""),
                    "good": snap.get("good"),
                    "last_packet_ago_s": snap.get("last_packet_ago_s"),
                },
            )
        except Exception:  # noqa: BLE001 —— 面板少一行不能拖垮拍钟
            logger.warning("接收健康快照落盘失败", exc_info=True)

    def _note_packet(self, raw: Any) -> None:
        """任何来自 NapCat 的帧都算"上游还活着"的证据；心跳另记自评。"""
        now = datetime.now().timestamp()
        self._last_packet_at = now
        if not isinstance(raw, dict):
            return
        if raw.get("post_type") == "meta_event" \
                and raw.get("meta_event_type") == "heartbeat":
            self._last_heartbeat_at = now
            try:
                interval_ms = float(raw.get("interval") or 0)
                if interval_ms > 0:
                    self._hb_interval_s = min(max(interval_ms / 1000.0, 5.0), 300.0)
            except (TypeError, ValueError):
                pass
            status = raw.get("status")
            if isinstance(status, dict) \
                    and isinstance(status.get("good"), bool):
                self._hb_good = status["good"]

    # ── 引用/转发的入箱前解析 ────────────────────────────────

    async def _enrich_extras(self, raw: Any) -> None:
        """把 reply / forward 段解析成人话，挂到 raw 上给 normalize_event 用。

        为什么在这里而不是 `normalize_event` 里：解析要调 NapCat（异步
        `get_msg` / `get_forward_msg`），归一化是纯函数。任何失败都静默
        退回占位文案——解析坏了不能让消息收不进来。
        """
        if not isinstance(raw, dict) or raw.get("post_type") != "message":
            return
        message = raw.get("message")
        if not isinstance(message, list):
            return
        reply_id = ""
        forward_id = ""
        for seg in message:
            if not isinstance(seg, dict):
                continue
            data = seg.get("data") or {}
            if seg.get("type") == "reply" and not reply_id:
                reply_id = str(data.get("id") or "")
            elif seg.get("type") == "forward" and not forward_id:
                forward_id = str(data.get("id") or data.get("res_id") or "")
        if reply_id and "_puresis_quote" not in raw:
            text = self._msg_cache.get(f"q:{reply_id}", "")
            if not text:
                text = await self._resolve_reply(reply_id)
                if text:
                    self._cache_msg(f"q:{reply_id}", text)
            if text:
                raw["_puresis_quote"] = text
                raw["_puresis_reply_self"] = bool(self._settings.self_uin and
                    self._msg_cache.get(f"author:{reply_id}") == str(self._settings.self_uin))
        if forward_id and "_puresis_forward" not in raw:
            text = self._msg_cache.get(f"f:{forward_id}", "")
            if not text:
                text = await self._resolve_forward(forward_id)
                if text:
                    self._cache_msg(f"f:{forward_id}", text)
            if text:
                raw["_puresis_forward"] = text

    def _cache_msg(self, key: str, text: str) -> None:
        if len(self._msg_cache) > 200:
            self._msg_cache.clear()
        self._msg_cache[key] = text

    async def _resolve_reply(self, reply_id: str) -> str:
        """被引用的那条 → 「[引用 名字：原文]」。查不到退回「[引用消息]」。"""
        try:
            data = await self.call_action("get_msg", {"message_id": reply_id},
                                          timeout=4.0)
        except Exception:  # noqa: BLE001 —— 解析失败不拖消息入库
            return "[引用消息]"
        if not isinstance(data, dict):
            return "[引用消息]"
        sender = data.get("sender") or {}
        name = ""
        if isinstance(sender, dict):
            name = str(sender.get("card") or sender.get("nickname") or "")
        if isinstance(sender, dict) and sender.get("user_id"):
            self._cache_msg(f"author:{reply_id}", str(sender["user_id"]))
        quoted = data.get("raw_message") or ""
        if not quoted and isinstance(data.get("message"), list):
            quoted, _ = _segments_text(data.get("message"))
        quoted = str(quoted or "").replace("\n", " ")[:60]
        if name and quoted:
            return f"[引用 {name}：{quoted}]"
        if quoted:
            return f"[引用 某人：{quoted}]"
        return "[引用消息]"

    async def _resolve_forward(self, forward_id: str) -> str:
        """合并转发卡片 → 展开成可读文本（前 10 条、每条 60 字、总 800 字）。"""
        try:
            data = await self.call_action(
                "get_forward_msg", {"message_id": forward_id}, timeout=6.0)
        except Exception:  # noqa: BLE001
            return ""
        nodes = []
        if isinstance(data, dict):
            nodes = data.get("messages") or data.get("message") or []
        if not isinstance(nodes, list) or not nodes:
            return ""
        lines = []
        for node in nodes[:10]:
            if not isinstance(node, dict):
                continue
            sender = node.get("sender") or {}
            name = ""
            if isinstance(sender, dict):
                name = str(sender.get("card") or sender.get("nickname") or "")
            content = node.get("raw_message") or ""
            if not content and isinstance(node.get("content"), list):
                content, _ = _segments_text(node.get("content"))
            elif not content and isinstance(node.get("message"), list):
                content, _ = _segments_text(node.get("message"))
            text = str(content or "").replace("\n", " ")[:60]
            if text:
                lines.append(f"{name or '有人'}: {text}")
        if not lines:
            return ""
        return "[合并转发：" + "；".join(lines)[:800] + "]"

    # ── 状态 ──

    @property
    def settings(self) -> QqBridgeSettings:
        """出站发送器要拿节流/打字延迟参数，从桥上取而不是各存一份。"""
        return self._settings

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def connections(self) -> int:
        return self._connected

    def load_state(self) -> Dict[str, Any]:
        return load_json_or(self._state_path, {}) or {}

    def _save_state(self, force: bool = False, **updates) -> None:
        now = datetime.now().timestamp()
        if not force and now - self._last_state_save < BRIDGE_STATE_SAVE_S:
            return
        state = self.load_state()
        state.update({
            "schema_version": SCHEMA_VERSION,
            "persona": self._settings.persona,
            "enabled": self._settings.enabled,
            "mode": self._settings.mode,
            "connected": self._connected > 0,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "stats": dict(self.stats),
        })
        state.update(updates)
        try:
            save_json_atomic(self._state_path, state)
            self._last_state_save = now
        except Exception as exc:  # 状态落盘失败不该拖垮收消息
            logger.warning("bridge_state 落盘失败: %s", exc)

    # ── 事件入口（核心，可离线测）──

    def handle_event(self, raw: Any) -> Optional[Dict[str, Any]]:
        """把一条原始事件吃掉：归一化 → 投 inbox →（不）落地。

        返回归一化结果（含 accepted / duplicate），无法识别返回 None。
        **这个函数不发送任何东西**：B2.0 只收不发。
        """
        event = normalize_event(raw, self._settings)
        if event is None:
            self.stats["dropped"] += 1
            logger.debug("丢弃未识别事件: %s", str(raw)[:200])
            return None

        self.stats["events"] += 1
        inbox_kind = event_kind_to_inbox_kind(event["kind"])
        if inbox_kind is None:
            self._save_state()
            return dict(event, accepted=False, duplicate=False, inbox_id=0)

        payload = {
            "persona_id": event["persona_id"],
            "text": event["text"],
            "images": event["images"],
            "media": event.get("media", []),
            "sender_id": event["sender_id"],
            # 建档时用的称呼。存进 inbox 而不是消费时再回头找原始事件：
            # inbox 可能跨重启被 drain，那时原始事件早没了。
            "sender_name": event.get("sender_name") or "",
            "trust_tier": event["trust_tier"],
            "is_group": event["is_group"],
            "group_id": event["group_id"],
            # 群聊里这条是不是 @ 了她。以前 normalize_event 算出来又被这里
            # 丢掉，QqResponder._group_allowed 的「被 @ 不看冷却」于是恒不生效。
            "at_self": bool(event.get("at_self")),
            "message_id": event.get("raw_message_id"),
            "time": event.get("time"),
            "received_at": datetime.now().isoformat(timespec="seconds"),
        }
        inbox_id = self._gate.submit(
            inbox_kind, event["contact_id"], payload,
            dedup_key=event.get("dedup_key"),
        )
        if inbox_id:
            self.stats["accepted"] += 1
        else:
            self.stats["duplicates"] += 1
        self._save_state()
        return dict(event, accepted=bool(inbox_id),
                    duplicate=not inbox_id, inbox_id=inbox_id)

    # ── 消费循环 ──

    def drain_once(self, max_items: int = 50) -> Dict[str, Any]:
        return self._gate.drain(max_items=max_items)

    async def _drain_loop(self, interval_s: float = 2.0) -> None:
        while True:
            try:
                stats = self.drain_once()
                if stats.get("consumed") or stats.get("errors"):
                    logger.info("inbox drain: %s", stats)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.error("inbox drain 失败: %s", exc)
            await asyncio.sleep(interval_s)

    # ── WebSocket 服务 ──

    def _authorized_request(self, request) -> bool:
        """判一次握手的 token。`request` 是 websockets 的 `Request`（or `ServerConnection.request`）。"""
        token = self._settings.token
        if not token:
            return False
        try:
            headers = request.headers
        except Exception:
            headers = {}
        auth = ""
        try:
            auth = headers.get("Authorization") or ""
        except Exception:
            auth = ""
        if auth.startswith("Bearer ") and auth[7:] == token:
            return True
        try:
            path = request.path or ""
        except Exception:
            path = ""
        if "access_token=" in path:
            from urllib.parse import parse_qs
            qs = parse_qs(path.split("?", 1)[-1])
            if (qs.get("access_token") or [""])[0] == token:
                return True
        return False

    def _authorized(self, connection) -> bool:
        """onebot 反向 WS 的两种带 token 方式：header 与 query。"""
        return self._authorized_request(connection.request)

    def _reject_handshake(self, connection, request):
        """握手阶段就拒绝 —— 返回 HTTP 401，连接根本不会升级成 WebSocket。

        **为什么不能在 `_handler` 里判**：那样 NapCat 会先看到"连接成功"再被
        4001 踢掉，客户端侧表现为"连上就断、没说原因"，日志里也只有一行
        无关的 close。握手拒绝能带 HTTP 状态码，抓包/服务端日志都能对上。

        签名必须是 `(connection, request)` —— websockets 把 `process_request`
        当普通可调用对象调，不会替我们省掉 connection 那个参数。
        """
        if self._authorized_request(request):
            return None
        logger.warning("QQ 桥接拒绝连接：token 不匹配（握手阶段）")
        self.stats["rejected"] += 1
        from websockets.http11 import Response
        from websockets.datastructures import Headers
        return Response(401, "Unauthorized", Headers([("Content-Type", "text/plain"),
                                                      ("Connection", "close")]),
                        b"unauthorized")

    async def _handler(self, connection, *args) -> None:
        # 兜底：正常路径已在 process_request 握手阶段拒掉，走到这里说明那条
        # 钩子被绕过（例如以后换了 server 实现），仍然不许进对话逻辑。
        if not self._authorized(connection):
            logger.warning("QQ 桥接拒绝连接：token 不匹配（handler 兜底）")
            try:
                await connection.close(code=4001, reason="unauthorized")
            except Exception:
                pass
            return

        self._connected += 1
        self._conn = connection
        self._save_state(force=True, connected_at=datetime.now().isoformat(timespec="seconds"))
        logger.info("QQ 桥接已连接（NapCat → 本机 %s:%s）",
                    self._settings.listen_host, self._settings.listen_port)
        # L2 的好友名单只有在连上之后才拉得到；拉失败就算了，L2 退化为
        # 人工审核（fail closed），不会把没验证过的号码当好友放出去。
        if str(self._settings.mode) == "L2":
            try:
                asyncio.create_task(self._refresh_friends())
            except RuntimeError:
                pass
        incoming = asyncio.Queue()

        async def consume():
            # get_msg needs the socket reader to dispatch its receipt.
            while True:
                event = await incoming.get()
                try:
                    await self._enrich_extras(event)
                    self.handle_event(event)
                except Exception:
                    logger.exception("QQ 入站消息处理失败")
                finally:
                    incoming.task_done()

        worker = asyncio.create_task(consume())
        try:
            async for message in connection:
                try:
                    raw = json.loads(message)
                except ValueError:
                    logger.debug("非 JSON 帧，忽略: %s", str(message)[:120])
                    continue
                # NapCat 回来的 action 响应长这样：{"status":"ok","data":{...},"echo":"..."}
                if isinstance(raw, dict) and "echo" in raw and "post_type" not in raw:
                    self._resolve_action(raw)
                    continue
                # 收包健康挂账（任何帧都算，心跳另记自评/间隔）
                self._note_packet(raw)
                if incoming.qsize() >= 512:
                    await connection.close(code=1013, reason="incoming backlog")
                    break
                incoming.put_nowait(raw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 桥接连接异常: %s", exc)
        finally:
            self._connected = max(0, self._connected - 1)
            if self._conn is connection:
                self._conn = None
                self._fail_pending_actions("连接断开")
            await incoming.join()
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            self._save_state(force=True,
                             disconnected_at=datetime.now().isoformat(timespec="seconds"))
            logger.info("QQ 桥接断开，pending inbox: %d", self._gate.pending_count())

    async def _refresh_friends(self) -> None:
        """拉一次好友名单给 L2 用。

        失败**不清空**已有名单（一次网络抖动不该把 L2 打回人工审核），但
        启动后从没拉成功过就保持"未拉取"状态 —— `qq_friends.fetched()`
        为 False 时 `is_friend()` 恒 False，L2 退化为人工审核。
        """
        try:
            data = await self.call_action("get_friend_list", {}, timeout=10.0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 好友名单拉取失败（L2 本次不生效）: %s", exc)
            return
        uins = set()
        for item in data or []:
            if isinstance(item, dict):
                uid = item.get("user_id")
                if uid is not None:
                    uins.add(str(uid))
            elif item is not None:
                uins.add(str(item))
        from .qq_friends import set_friends
        set_friends(uins)
        logger.info("QQ 好友名单已缓存：%d 人（L2 自动回复范围）", len(uins))

    # ── 出站 action（B2.1）──

    def _resolve_action(self, raw: dict) -> None:
        echo = str(raw.get("echo") or "")
        future = self._pending_actions.pop(echo, None)
        if future is None or future.done():
            return
        future.set_result(raw)

    def _fail_pending_actions(self, reason: str) -> None:
        """断线时把所有等响应的 future 用异常结掉。

        不结掉的话 `call_action` 会一直等到超时 —— 而超时期间 NapCat
        可能已经发出去了，重发就是两条。
        """
        pending, self._pending_actions = self._pending_actions, {}
        for future in pending.values():
            if not future.done():
                future.set_exception(RuntimeError(f"QQ 未连接：{reason}"))

    async def call_action(self, action: str, params: Dict[str, Any] = None,
                          timeout: float = 15.0) -> Any:
        """发一条 OneBot action 给 NapCat 并等响应。

        **这是唯一能与外部世界发生副作用的入口**，所以它只做传输：
        要不要发、发给谁、发什么，全由 `qq_sender` 与 outbox 状态机决定。

        返回值与 OneBot 的 `data` 原样一致 —— 可能是 dict（get_login_info）、
        list（get_friend_list / get_group_list）、str 甚至 None。以前这里写
        `return data if isinstance(data, dict) else {}`，把列表响应用静默的
        空 dict 吞掉：真连实测 get_friend_list 明明返回两个好友，调用方拿到的
        是 `{}`，且没有任何报错。读列表的代码会以为"一个好友都没有"。
        """
        if self._conn is None:
            raise RuntimeError("QQ 未连接：NapCat 没有连上来")
        self._echo_seq += 1
        echo = f"puresis-{self._echo_seq}"
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        self._pending_actions[echo] = future
        payload = {"action": action, "params": dict(params or {}), "echo": echo}
        try:
            await self._conn.send(json.dumps(payload, ensure_ascii=False))
            self.stats["actions"] += 1
            raw = await asyncio.wait_for(future, timeout=timeout)
        except Exception as exc:
            self._pending_actions.pop(echo, None)
            self.stats["action_errors"] += 1
            raise QqActionUnconfirmed(f"QQ action {action} 失败: {exc}") from exc
        if not isinstance(raw, dict):
            raise QqActionUnconfirmed(f"QQ action {action} 返回非对象: {raw!r}"[:200])
        if str(raw.get("status") or "ok") not in ("ok", "async"):
            raise RuntimeError(
                f"QQ action {action} 返回错误: {raw.get('message') or raw.get('wording') or raw}"
            )
        data = raw.get("data")
        # data 缺失才是 {}；给了 None 也按空对象算（OneBot 有些 action 返回 null）
        if data is None:
            return {}
        return data

    async def start(self) -> None:
        if self._server is not None:
            return
        from websockets.asyncio.server import serve

        self._server = await serve(
            self._handler,
            self._settings.listen_host,
            int(self._settings.listen_port),
            max_size=8 * 1024 * 1024,
            # 变异方式：删掉这一行 → test_ws_rejects_wrong_token 变红
            # （连接会被接受，然后才 4001 踢掉，客户端连上或超时）
            process_request=self._reject_handshake,
        )
        self._save_state(force=True,
                         listening=True,
                         listen=f"{self._settings.listen_host}:{self._settings.listen_port}")
        self._drain_task = asyncio.ensure_future(self._drain_loop())
        logger.info("QQ 桥接监听 %s:%s（mode=%s）",
                    self._settings.listen_host, self._settings.listen_port,
                    self._settings.mode)

    async def stop(self) -> None:
        if self._drain_task is not None:
            self._drain_task.cancel()
            self._drain_task = None
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None
        self._save_state(force=True, listening=False)
        logger.info("QQ 桥接已停止")

    def port(self) -> int:
        """真实监听端口（测试传 0 时由系统分配，必须读回来）。"""
        if self._server is None:
            return 0
        try:
            return int(self._server.sockets[0].getsockname()[1])
        except Exception:
            return 0


# ── 与桌面端接线 ────────────────────────────────────────────────


def _build_one_bridge(settings: QqBridgeSettings,
                      chat_manager) -> QqBridge:
    """把一个**已经校验过**的 settings 接成一个桥。

    2026-11-03 多开：从这里开始只认 `settings`，不再回头看 config_manager ——
    一个桥一个号，配置在 `build_bridges` 那层就拆好了，这里不该再知道
    "总共有几个桥"。
    """
    from .qq_responder import build_responder
    from .write_gate import WriteGate

    responder = build_responder(settings, chat_manager=None)

    def _on_incoming(payload: dict, contact_id: str) -> None:
        """一条私聊进来了 —— 先建档，再交给 QQ 侧自己的会话视图。

        建档放在**文字为空判断之前**：只发了一张图也算"这个人出现了一次"，
        通讯录该记他一笔；而生成回复必须有文字（空文本连 LLM 都不用调）。

        `responder` 内部会 `switch_persona(persona, contact_id=...)` 建出
        "人设 × 这个人"的独立会话，再落库、再生成。取首条消息也不会丢：
        新会话的第一条就是它。

        建档失败一律吞掉：通讯录写不进去不该让回复也发不出来。
        """
        try:
            from .contact_registry import ContactRegistry
            from .contact_roster import note_incoming
            note_incoming(
                ContactRegistry(chat_manager.storage),
                persona_id=payload.get("persona_id") or settings.persona or "",
                contact_id=contact_id,
                sender_id=payload.get("sender_id") or "",
                sender_name=payload.get("sender_name") or "",
                group_id=payload.get("group_id") or "",
                is_group=bool(payload.get("is_group")),
                trust_tier=payload.get("trust_tier"),
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("联系人建档失败（%s）: %s", contact_id, exc)

        text = payload.get("text") or ""
        # 观察员先吃（合并前——合并会让醉汉显得清醒）。只记账，无行为；
        # tracker 由 core_host 装配（build_core_stack 挂在 bridge 上），
        # 没装配就是 None——那她只是"没在看"，不是故障。
        tracker = getattr(bridge, "owner_state", None) if bridge else None
        if (tracker is not None and text.strip()
                and not payload.get("is_group")
                and contact_id.startswith("owner:")):
            try:
                tracker.note(text)
            except Exception:  # noqa: BLE001 —— 观察件坏了不拖消息
                logger.warning("主人观察记账失败", exc_info=True)
        if not text.strip() and not payload.get("images"):
            # 2026-10-29 实测踩坑：这里原来只判 `not text.strip()` 就 return，
            # 于是「只发一张图/一个表情包」的消息在进入 responder 之前就被
            # 扔掉了 —— 而 `qq_responder.handle()` 里那段「收图 → 她看得见」
            # （annotate_images 把图变成「[系统: …]」附言）从来没机会跑。
            # 现象就是：发文字有反应，发表情包完全没反应、日志里连一行都没有。
            return
        responder.submit(payload, contact_id)

    gate = WriteGate(chat_manager.storage, on_incoming=_on_incoming, qq_persona=settings.persona)
    bridge = QqBridge(settings, gate, on_incoming=_on_incoming)
    responder._qq_bridge = bridge
    bridge.responder = responder  # 供统计与测试取用
    return bridge


def _has_multi_list(config_manager) -> bool:
    """配置里有没有非空的 `qq_bridges` 数组（= 走多开那条路）。"""
    if config_manager is None:
        return False
    try:
        got = config_manager.get("qq_bridges", None)
    except Exception:  # noqa: BLE001
        return False
    return isinstance(got, list) and bool(got)


def build_bridges(config_manager, chat_manager) -> List[QqBridge]:
    """按配置造**所有**桥。一个都没启用就返回空列表。

    2026-11-03 多开：主人要「以后还有很多角色的创建需要」，所以这里不是
    "两个号的 if"，而是"几个号都行"：配置里有几条启用、就起几个桥，
    每个桥各自端口、各自 token、各自 persona，互不串味。

    单桥模式下**原样走 `build_bridge`**（异常照抛、路径逐字节相同）——
    只有真的写了 `qq_bridges` 数组，才进下面的容错分支。
    """
    if not _has_multi_list(config_manager):
        one = build_bridge(config_manager, chat_manager)
        return [one] if one is not None else []

    out: List[QqBridge] = []
    try:
        settings_list = bridge_settings_list(config_manager)
    except Exception as exc:  # noqa: BLE001 —— 多开模式下也留一道底
        logger.warning("QQ 多开配置解析失败，一个都没起: %s", exc)
        return out
    for st in settings_list:
        if not st.enabled:
            continue
        try:
            out.append(_build_one_bridge(st, chat_manager))
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 桥 %s 构建失败，跳过: %s",
                           st.bridge_id or st.persona, exc)
    if len(out) > 1:
        logger.info("QQ 多开：起了 %d 个桥 —— %s", len(out), ", ".join(
            f"{getattr(b.settings, 'persona', '?')}"
            f"@{getattr(b.settings, 'listen_port', '?')}" for b in out))
    return out


def build_bridge(config_manager, chat_manager) -> Optional[QqBridge]:
    """单桥兼容壳。**关着就返回 None，一个套接字都不建、一个文件都不写。**

    这是 G-31 的实现点：`enabled=false` 时调用方拿到 None，后续全链路
    自然短路 —— 用"没东西可调"保证零副作用，比在每个分支里判断开关可靠。

    **它不认识 `qq_bridges`（多开配置）**，只读老的 `qq_bridge` 那块，
    并且配置写错时照旧抛 `ValueError`（G-31b/c 钉的就是这个"配错了就该
    起不来"）。要多个号的人走 `build_bridges` —— 那条路对单个号的错误
    是宽容的（跳过坏的、留下好的），两种语义不能混。
    """
    raw = {}
    if config_manager is not None:
        try:
            got = config_manager.get("qq_bridge", {})
            raw = got if isinstance(got, dict) else {}
        except Exception:
            raw = {}
    settings = QqBridgeSettings.from_dict(raw)
    settings.validate()
    if not settings.enabled:
        return None
    return _build_one_bridge(settings, chat_manager)


def env_enabled() -> bool:
    """给启动脚本用的旁路：`PURESIS_QQ_BRIDGE=1` 时即使配置关也尝试起。

    只用于开发期抓包排障；线上一切以 settings.json 为准。
    """
    return os.environ.get("PURESIS_QQ_BRIDGE", "") == "1"
