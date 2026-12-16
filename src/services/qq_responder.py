"""QQ 入站 → 生成回复 → 投进 outbox 等审。B2.1 之后补的闭环。

## 为什么需要它（这不是"加一行 get_ai_response 就行"）

B2.0 的 `_on_incoming` 只做了一件事：`chat_manager.add_user_message(text)`。
而 `add_user_message` 写的是 `self.current_session` —— **桌面端此刻正打开的那条
会话**。`contact_id` 仅仅被塞进 `message.metadata`，会话归属一个字没变。

后果：朋友在 QQ 上说的一句话，会直接插进你和她的聊天记录里；而
`get_ai_response()` 从头到尾只认 `current_session`，所以她也根本不可能"看见"
一条属于别人的私聊。B2.1 做出来的 outbox → 审核面板 → 发送那条链路因此没有
输入端，一条消息都进不去。

## 做法：QQ 侧一个独立的 ChatManager 视图

旧桥接早在 2026-05 就是这么干的（自己 new 了一个
`ChatManager`），本模块沿用同一套已验证的形态，理由有两条：

1. **current_session 不能被借来借去**。桌面端的一次生成是 `await` 的，
   QQ 侧如果也去改全局 `current_session`，两边会在同一个 await 点上互相踩。
   独立实例 = 各持一份 current_session，没有共享可变状态。
2. **QQ 会话不应该出现在桌面主界面**。用户已定「她与别人的私聊只看元数据」，
   所以每条私聊有自己的 session（`sessions.metadata.$.contact_id`），
   桌面端那条会话的 id 从头到尾不参与。

代价（必须写清楚，别假装没有）：两个实例都持有 `MoodEngine` / `LifeSimulator` /
`ProactiveSystem` 这些人设级（不是联系人级）的对象，写的是同一批
`{persona}_mood.json` 之类的文件。原子写保证不会写坏，但两边内存里的心情会
各算各的，最后落盘的是"最后写的那个"。这个债在微信桥接上已经存在，不是本期
新欠的；要还只能等 A 线把心情改成事件驱动（`her-own-life` §5）。

## 边界

- **不发送**。回复只进 `outbox`（status=pending），等 L0 审核。这一层永远
  不碰 `QqSender`。
- **群聊**：`group_autonomy=false`（默认）时群里只入库、不出声，与 B2 逐字节
  相同；打开后群里也会生成，且由 sink 侧直接放行（用户 2026-10-22 定的
  「群聊直接自由发，不问」）。节奏由 `merge_window_s`（同人连发合并）和
  `group_min_interval_s`（默认 0 = 不限）共同决定；被 @ 时应答不受冷却限制
  —— 点名叫她还不吭声，那是坏了不是有性格。
- `enabled=false` 时 `build_bridge` 返回 None，本模块根本不会被构造（G-31）。
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Dict, Optional, Tuple

from .gpt_sovits_service import is_available, synthesize_text

logger = logging.getLogger(__name__)


class QqResponder:
    """把"别人说了一句话"变成"她回了一句话（待审）"。

    一个实例对应一个 QQ 人设。**必须串行**：同一个 QQ 号的会话只有一条，
    两条消息并发生成会让 `get_ai_response` 各自读到半截对话。
    """

    def __init__(self, settings, chat_manager=None):
        self._settings = settings
        self._cm = chat_manager
        # 形象工具接线（2026-10-27）：QQ 侧是独立 ChatManager，core/GUI
        # 通过 attach_profile_sync 把桥与同步器递进来，再挂到它身上。
        self._qq_bridge = None
        self._profile_sync = None
        self._lock: Optional[asyncio.Lock] = None
        self._bg: set = set()  # 强引用后台任务，CPython 只持弱引用会把任务 GC 掉
        # 每个群上一次开口的时刻（`group_min_interval_s` 用）。只在内存里，
        # 重启后归零 —— 重启本来就该让她"重新进群"一次。
        self._group_last: Dict[str, datetime] = {}
        # 每个群最近三条是谁说的（按 sender_id）——判断「某人是不是在刷屏」。
        self._group_tail: Dict[str, List[str]] = {}
        # 每个群见过谁（按 sender_name）—— 「小明你说呢」得先知道小明是个人。
        self._group_names: Dict[str, List[str]] = {}
        # 连发合并的缓冲与窗口。默认 3 秒（用户 2026-10-23 定）：
        # 人在 QQ 上连着打字，三句话是一条意思，逐条生成会得到三次各说各话。
        # 0 = 关掉合并（每条立即生成）；配错类型就退回默认，别让配置把服务带崩。
        try:
            self._merge_window_s = max(
                0.0, float(getattr(settings, "merge_window_s", 3.0))
            )
        except (TypeError, ValueError):
            self._merge_window_s = 3.0
        self._pending: Dict[str, dict] = {}
        # 语音消息（B4，2026-10-23）：情绪重或刚有生活事件时把回复合成语音。
        # `_voice_last` 是每个联系人的上次语音时刻（30 分钟频率闸）；
        # `_voice_avail_at` 缓存服务探活结果，别让每条回复都多等一次 HTTP。
        self._voice_last: Dict[str, datetime] = {}
        self._voice_avail_at: Tuple[float, bool] = (0.0, False)
        try:
            self._voice_enabled = bool(getattr(settings, "voice_enabled", True))
        except Exception:  # noqa: BLE001
            self._voice_enabled = True
        self.stats: Dict[str, int] = {
            "incoming": 0,
            "replied": 0,
            "empty": 0,
            "skipped": 0,
            "errors": 0,
            "group_spoke": 0,
            "group_cooled": 0,
            "voice": 0,
        }

    # ── 构造 ────────────────────────────────────────────────

    def _ensure_cm(self):
        """惰性建一个独立 ChatManager（与桌面端同库，不同会话视图）。"""
        if self._cm is not None:
            return self._cm
        try:
            from ..core.api_client import APIClient
            from ..core.chat_manager import ChatManager
            from ..models.config import ConfigManager
            from ..models.persona import PersonaManager

            cfg = ConfigManager()
            self._cm = ChatManager(
                api_client=APIClient(cfg),
                persona_manager=PersonaManager(),
                config_manager=cfg,
            )
            self._apply_profile_sync(self._cm)
            logger.info("QQ 侧 ChatManager 已就绪（独立会话视图，同库）")
        except Exception as exc:  # noqa: BLE001
            logger.warning("QQ 侧 ChatManager 构造失败: %s", exc)
            self._cm = None
        return self._cm

    def attach_profile_sync(self, bridge, profile_sync) -> None:
        """把桥与形象同步器带给 QQ 侧独立 ChatManager（2026-10-27）。

        QQ 侧生成用的是自己 new 的 ChatManager（独立 current_session），
        `tool_reply` 从 ChatManager 上取 `qq_bridge` / `qq_profile_sync`
        塞进 ToolContext。不在这里挂，`change_my_avatar` 只能等 core 的
        30 秒 profile tick，工具里那句"已推到 QQ"会变成"同步器没接上"。
        """
        self._qq_bridge = bridge
        self._profile_sync = profile_sync
        if self._cm is not None:
            self._apply_profile_sync(self._cm)

    def _apply_profile_sync(self, cm) -> None:
        cm.qq_bridge = self._qq_bridge
        cm.qq_profile_sync = self._profile_sync

    def _ensure_lock(self) -> asyncio.Lock:
        # asyncio.Lock 必须在有运行中事件循环时创建（3.10+ 才脱钩 loop）
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    # ── 主路径 ──────────────────────────────────────────────

    def _group_allowed(self, payload: dict, contact_id: str,
                       now: Optional[datetime] = None) -> bool:
        """群聊要不要接一句。

        三道判断，顺序即优先级：

        1. `group_autonomy` 关着 → 一律不接（B2 的「群里只入库」）。
        2. **被 @ 了 → 接**，不看冷却。点名叫她还不吭声是坏了，不是有性格。
        3. 他们在跟别人说话（@ 了某个具体的人）→ 不插嘴。
        4. 同一个人连说三条还没停 → 等他说完。
        5. 否则看冷却：同一个群 `group_min_interval_s` 秒内只开口一次。
           群比私聊吵一个数量级，没有这道闸，十条消息就是十次开口。
        """
        # 记下说过话的人：语义点名要靠这份名单，没有名单就只能靠 @ 了。
        name = str(payload.get("sender_name") or "").strip()
        if name:
            names = self._group_names.setdefault(contact_id, [])
            if name not in names:
                names.append(name)
                del names[:-40]        # 只留最近 40 个，别无限长
        # 先记发言者尾巴：不该回的消息也得记，否则「谁在刷屏」无从判断。
        sid = str(payload.get("sender_id") or "")
        if sid:
            tail = self._group_tail.setdefault(contact_id, [])
            tail.append(sid)
            del tail[:-3]
        if not bool(getattr(self._settings, "group_autonomy", False)):
            return False
        if bool(payload.get("at_self")):
            return True
        # 他们在跟别人说话 —— @ 了某个具体的人，不插嘴（2026-12-10）。
        if bool(payload.get("at_others")):
            return False
        # 不带 @ 的点名（「小明你说呢」）也算在跟别人说话（2026-12-10）。
        # 名字里出现她自己的名字时 addressed_to_others 会放行 —— 那是叫她。
        from .qq_bridge import addressed_to_others
        if addressed_to_others(payload.get("text") or "",
                               self._group_names.get(contact_id) or [],
                               [str(getattr(self._settings, "persona", "") or "")]):
            return False
        # 同一个人连说三条还没停 —— 等他说完（2026-12-10）。
        tail = self._group_tail.get(contact_id) or []
        if len(tail) >= 3 and len(set(tail)) == 1:
            return False
        # 没被叫到、也没在点别人：这句是冲所有人来的吗（2026-12-10）？
        # 问句算；她刚接过话头也算（四十五秒内还在这个话里）；其余按概率搭话。
        from .qq_bridge import group_topic_relevant
        relevant = group_topic_relevant(payload.get("text") or "")
        if not relevant:
            spoke = self._group_last.get(contact_id)
            if spoke is not None and (now or datetime.now()) - spoke <= timedelta(seconds=45):
                relevant = True
        if not relevant:
            try:
                rate = float(getattr(self._settings, "group_ambient_rate", 0.15))
            except (TypeError, ValueError):
                rate = 0.15          # 配错类型就按默认来，别让一个 null 把群聊带哑
            rate = min(1.0, max(0.0, rate))
            if rate <= 0 or random.random() >= rate:
                return False
        gap = float(getattr(self._settings, "group_min_interval_s", 120) or 0)
        if gap <= 0:
            return True
        last = self._group_last.get(contact_id)
        if last is None:
            return True
        now = now or datetime.now()
        return (now - last).total_seconds() >= gap

    def _should_speak_voice(self, contact_id: str,
                            now: Optional[datetime] = None) -> bool:
        """这一条回复要不要改发语音。

        两个触发（用户 2026-10-23 定「情绪/生活事件触发」）：

        · 两小时内有没分享过的生活事件 —— 她刚经历了什么，用声音说更真；
        · 当前心情强度大（`|valence| >= 0.5`）—— 高兴/低落时的语气比字面
          更有信息，这正是文字丢掉的那层。

        再加一道频率闸：同一个联系人 30 分钟内最多一条。语音太占注意力，
        每条都发会从「有性格」变成「烦人」。

        合成服务不可用时直接 False：语音是锦上添花，不能让每条回复都
        多等一次 HTTP 超时。
        """
        if not self._voice_enabled:
            return False
        now = now or datetime.now()
        last = self._voice_last.get(contact_id)
        if last is not None and (now - last).total_seconds() < 1800:
            return False
        # 探活带 60 秒缓存：服务没开时不能让每条回复都等一次连接超时。
        at, ok = self._voice_avail_at
        if time.monotonic() - at > 60:
            ok = bool(is_available())
            self._voice_avail_at = (time.monotonic(), ok)
        if not ok:
            return False
        cm = self._ensure_cm()
        if cm is None:
            return False
        persona = getattr(self._settings, "persona", "") or "银狼"
        try:
            sim = cm._get_life_sim(persona)
            if sim is not None and sim.unshared_event(within_hours=2, now=now):
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            mood = cm._get_mood_engine(persona)
            valence = float(getattr(mood, "valence", 0.0) or 0.0)
            if abs(valence) >= 0.5:
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    async def handle(self, payload: dict, contact_id: str) -> Optional[str]:
        """处理一条入站消息（私聊或群聊）。返回生成的文本（None = 没生成）。

        注意：**回复会由 `get_ai_response` 内部自动投进 outbox**
        （`chat_manager._route_reply_outbound` 在 `_current_contact_scope`
        是 `qq:` 前缀时就会调用 `QqReplySink`）。这里再 submit 一次等于
        一条消息审两遍，所以绝不再调 sink。
        """
        text = (payload.get("text") or "").strip()
        # 收图 → 她看得见（批次 C，2026-10-26）：图片段描述进上下文，
        # 全链路失败退回占位（看不清不该炸聊天）。在空文本判断**之前**：
        # 只发一张图也算"他说了一句台词"。
        persona = getattr(self._settings, "persona", "") or "银狼"
        image_metadata = {}
        try:
            from .qq_vision import annotate_images
            if payload.get("images"):
                details = {}
                text = await asyncio.wait_for(asyncio.to_thread(
                    annotate_images, text, payload["images"], persona=persona, metadata=details), 30)
                image_metadata = details
            else:
                text = annotate_images(text, None)
        except Exception:
            image_metadata = {"user_sent_image": True}
            logger.warning("收图描述失败（退占位）", exc_info=True)
            if not text:
                text = "[图片]"
        self.stats["incoming"] += 1
        if not text:
            self.stats["skipped"] += 1
            return None
        is_group = bool(payload.get("is_group"))
        if is_group:
            if not self._group_allowed(payload, contact_id):
                # 分清两种"没接"：开关关着算 skipped（本来就不该说话），
                # 冷却中算 group_cooled（想说，忍住了）—— 后者才值得看数字。
                if bool(getattr(self._settings, "group_autonomy", False)):
                    self.stats["group_cooled"] += 1
                else:
                    self.stats["skipped"] += 1
                return None
            self._group_last[contact_id] = datetime.now()

        cm = self._ensure_cm()
        if cm is None:
            self.stats["skipped"] += 1
            return None

        # 语音判定放在生成之前：sink 那一侧要靠 `request_voice` 把这一条
        # 文本"改签"成语音，`get_ai_response` 内部投递时才拦得住。
        # 替身 sink（测试/外部）没有这套方法时直接当"不发语音"处理。
        # 显式传 persona（2026-11-04）：sink 盖的 `_bridge` 戳决定哪个号
        # 的发送器认领这条回复。原来不传，sink 内部退回 `current_session`，
        # 而这一行代码跑在下面 `switch_persona()` **之前** —— 那一刻会话
        # 还是上一个角色（或 None → 兜底"银狼"），大肥鱼的回话被盖上银狼
        # 戳，银狼的发送器认领后因 6700 没连 NapCat 而永远发不出去
        # （outbox: status=approved / sent_at=null）。真机 13:27 就是这样。
        sink = cm.get_qq_reply_sink(persona)
        want_voice = bool(
            sink is not None
            and hasattr(sink, "request_voice")
            and self._should_speak_voice(contact_id)
        )
        if want_voice:
            sink.request_voice(contact_id)
        async with self._ensure_lock():
            try:
                if payload.get("media"):
                    from .qq_media import annotate_media
                    text += "\n" + await annotate_media(self._qq_bridge, payload["media"])
                # 1) 切到"人设 × 这个人"的会话。这一步同时保证了
                #    add_user_message 不会写进桌面端正在看的会话。
                cm.switch_persona(persona, contact_id=contact_id)
                # 1b) 这条是谁说的：群聊里 contact_id 是群，sender_id 才是人。
                # 没有这一步，群里的 X 和私聊里的 X 是两套关系/画像。
                setter = getattr(cm, "set_current_contact", None)
                if callable(setter):
                    setter(contact_id, speaker=payload)
                # 2) 落库（新会话的第一条消息就落在这里）
                cm.add_user_message(
                    text,
                    contact_id=contact_id,
                    trust_tier=payload.get("trust_tier"),
                    sender_id=payload.get("sender_id"),
                    sender_name=payload.get("sender_name"),
                    group_id=payload.get("group_id"),
                    is_group=bool(payload.get("is_group")),
                    at_self=bool(payload.get("at_self")),
                    **({"image_metadata": image_metadata} if image_metadata else {}),
                )
                # 3) 生成。内部的 _route_reply_outbound 会把结果投进 outbox。
                response = await cm.get_ai_response()
                # 2026-10-29 排查「发了消息没回」时加的：生成这一段有两条
                # 静默出口（content 为空 / silence 决策），原来一条日志都不打，
                # 出问题时只能看到"prompt 装配完就没下文了"。
                logger.info("QQ 生成完成（%s）: content=%d字 silence=%s",
                            contact_id,
                            len(getattr(response, "content", "") or ""),
                            bool((getattr(response, "metadata", None) or {}).get("silence")))
            except Exception as exc:  # noqa: BLE001
                self.stats["errors"] += 1
                if sink is not None:
                    cancel = getattr(sink, "cancel_voice", None)
                    if callable(cancel):
                        cancel()
                logger.warning("QQ 回复生成失败（%s）: %s", contact_id, exc)
                return None

        content = getattr(response, "content", None) or ""
        if not content.strip():
            self.stats["empty"] += 1
            logger.info("QQ 回复为空，不发（%s）stats=%s", contact_id, dict(self.stats))
            return None
        # 沉默决策命中时不发（与微信桥接同一口径）
        meta = getattr(response, "metadata", None) or {}
        if meta.get("silence"):
            self.stats["empty"] += 1
            logger.info("QQ 沉默决策命中，不发（%s）", contact_id)
            return None
        self.stats["replied"] += 1
        if is_group:
            self.stats["group_spoke"] += 1

        # 语音：普通 `qq:` 联系人的文字已被 sink 拦下（`take_voice_text` 取回）；
        # 主人私聊走 `owner:` 那条线不经过 sink，这里直接改投 `qq:<owner_uin>`。
        # 合成失败或被隐私闸拦下就回退成文字 —— 已经被拦过一次的文字必须补投。
        voiced = None
        if sink is not None:
            take = getattr(sink, "take_voice_text", None)
            if callable(take):
                voiced = take()
        owner_voice_target = ""
        if (want_voice and voiced is None and sink is not None
                and str(contact_id).startswith("owner:")):
            uin = str(getattr(self._settings, "owner_uin", "") or "")
            if uin:
                voiced, owner_voice_target = content, f"qq:{uin}"
        if voiced and sink is not None:
            target = owner_voice_target or contact_id
            gentle = bool((getattr(response, "metadata", None) or {}).get("gentle_reply"))
            voice_options = {"gentle": True} if gentle else {}
            path = await asyncio.to_thread(synthesize_text, voiced, persona, **voice_options)
            if path and sink.submit_voice(target, voiced, path):
                self._voice_last[contact_id] = datetime.now()
                self.stats["voice"] += 1
                return content
            sink.submit_reply(target, voiced, pacing=meta.get("pacing"))
            return content

        if sink is not None:
            cancel = getattr(sink, "cancel_voice", None)
            if callable(cancel):
                cancel()  # 没走语音（silence / 空 / 未命中），别留残余请求
        # 主人从 QQ 私聊来：回复也投一份回主人 QQ（2026-10-23 用户选「2」）。
        # 桌面端那条会话照旧显示 —— 这里只是多投一份，两条线互不影响。
        self._maybe_echo_to_owner_qq(contact_id, content, meta.get("pacing"))
        return content

    def _maybe_echo_to_owner_qq(self, contact_id: str, content: str, pacing=None) -> None:
        """主人 QQ 私聊的回复，额外投进 outbox 发回主人 QQ。

        `normalize_event` 把主人私聊归一成 `owner:<persona>`（桌面线），而
        `chat_manager._route_reply_outbound` 只认 `qq:` 前缀 —— 所以那条回复
        本来只在桌面窗口显示，主人在手机 QQ 上永远收不到。这里补一份
        `qq:<owner_uin>` 的投递，让两条线都有。

        只处理主人私聊：群聊/陌生人走正常 `qq:` 路由，不需要也不该多投。

        变异方式：去掉 `contact_id.startswith("owner:")` ⇒ 陌生人的私聊也会
        被回执（`test_owner_echo_is_only_for_owner_private` 红）。
        """
        if not str(contact_id).startswith("owner:"):
            return
        uin = str(getattr(self._settings, "owner_uin", "") or "")
        if not uin:
            return
        try:
            cm = self._ensure_cm()
            # 人设从 `owner:<人设>` 里切 —— 这是当前桥唯一的真身标签。
            # 不能只靠 `self._settings.persona`：多开时 `_settings` 是
            # `config/settings.json` 那份扁平结构，顶层 `persona` 恒为
            # 「银狼」（第 1 个号的字段），拿它盖章会让大肥鱼的回执被银狼的
            # 发送器认领、而银狼号（6700）没连 NapCat → 永远 sent_at=null。
            # 真机 2026-11-04 13:31:36 的 outbox#185 就是这样漏的。
            _persona = ""
            if str(contact_id).startswith("owner:"):
                _persona = str(contact_id).split(":", 1)[1].strip()
            if not _persona:
                _persona = getattr(self._settings, "persona", "") or ""
            sink = (cm.get_qq_reply_sink(_persona)
                    if cm is not None else None)
            if sink is not None:
                sink.submit_reply(f"qq:{uin}", content, pacing=pacing)
        except Exception:  # noqa: BLE001
            logger.debug("回执主人 QQ 失败", exc_info=True)


    # ── 连发合并 ────────────────────────────────────────────

    def _enqueue(self, loop: asyncio.AbstractEventLoop, payload: dict,
                 contact_id: str) -> None:
        """挂进合并缓冲；窗口内再来一条就重置计时。

        键里带 `sender_id` 是刻意的：群聊的 `contact_id` 是**群**，不带发送者
        的话 A、B 两个人先后说话会被合成一句，她会回成"你们俩在说啥"。按人
        分组之后，群里仍是每人各回一次（用户 2026-10-23：「群里别人说话也接，
        同一人连发只回一次」）。
        """
        if self._merge_window_s <= 0:
            # 显式关掉合并：每条仍是独立的生成，只是不再等窗口
            task = loop.create_task(self.handle(payload, contact_id))
            self._bg.add(task)
            task.add_done_callback(self._bg.discard)
            return
        sender = str(payload.get("sender_id") or "")
        key = f"{contact_id}|{sender}"
        buf = self._pending.get(key)
        if buf is None:
            buf = {
                "contact_id": contact_id,
                "texts": [],
                "payload": payload,
                "at_self": False,
                "images": [],
                "media": [],
                "timer": None,
            }
            self._pending[key] = buf
        text = (payload.get("text") or "").strip()
        if text:
            buf["texts"].append(text)
        buf["payload"] = payload
        # 窗口里任一条 @ 了她，合并后的整条就算被 @
        buf["at_self"] = bool(buf["at_self"]) or bool(payload.get("at_self"))
        buf["images"] = list(buf.get("images") or []) + list(
            payload.get("images") or []
        )
        buf["media"] = (buf["media"] + list(payload.get("media") or []))[:3]
        if buf["timer"] is not None:
            buf["timer"].cancel()
        buf["timer"] = loop.call_later(
            self._merge_window_s, self._flush, key
        )

    def _flush(self, key: str) -> None:
        """窗口到期：把攒下的几句拼成一段，交给 `handle()`。"""
        buf = self._pending.pop(key, None)
        if buf is None:
            return
        payload = dict(buf["payload"])
        payload["text"] = "\n".join(buf["texts"])
        payload["at_self"] = bool(buf["at_self"])
        payload["images"] = list(buf.get("images") or [])
        payload["media"] = buf["media"]
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            self.stats["skipped"] += 1
            return
        if loop.is_closed():
            self.stats["skipped"] += 1
            return
        task = loop.create_task(self.handle(payload, buf["contact_id"]))
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    # ── 同步入口 ────────────────────────────────────────────

    def submit(self, payload: dict, contact_id: str) -> None:
        """给 `WriteGate` 的同步 handler 用：扔进合并缓冲，立刻返回。

        `drain()` 是同步的（跑在事件循环的 tick 里），直接 `await` 会把整条
        消费回路卡在一次 LLM 调用上 —— 期间 NapCat 的新消息全堆在 inbox 里。
        所以这里只负责调度；真正的串行由 `handle()` 里的 Lock 保证，而
        "同一个人连发算一次"由 `_enqueue()` 的窗口保证。

        没有运行中的循环时（比如纯脚本自检）静默跳过：宁可这条不回复，
        也不要在 `asyncio.ensure_future` 上抛异常把 `drain()` 带崩。
        """
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            logger.debug("QQ 入站：无事件循环，跳过回复生成")
            self.stats["skipped"] += 1
            return
        if loop.is_closed():
            self.stats["skipped"] += 1
            return
        self._enqueue(loop, payload, contact_id)


def build_responder(settings, chat_manager=None) -> QqResponder:
    return QqResponder(settings, chat_manager=chat_manager)

