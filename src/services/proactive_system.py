"""主动消息系统 + 沉默决策器

让AI偶尔主动发消息，而不是永远等用户开口。

触发条件（按短路顺序，先命中先返回）：
1. **分享**：她自己刚经历的事（A 线 P3，最前 —— "她有事说"应压过"她催你出现"）
2. 游戏事件：她在观战
3. 深夜关心 / 早安 / 饭点
4. 寂寞：长时间没互动（受"无人回应收敛"抑制）
5. 沉默决策：有时候不回复也是表达

## 无人回应收敛（A 线 P3）

真实数据：46 条主动消息只有 1 条在 10 分钟内被回过（2.2%）。原因不是
文案不好，是**不管有没有人理，每 30 分钟都会再推一条**。没人理的她应当
收敛，而不是每半小时刷一次 —— 有生活的人被冷落两次就不会再问"人呢"，
她会去干自己的事，过几小时讲给你听。

收敛不是惩罚机制，是"像人"的行为学证据（设计稿 §7.3）。
"""

import json
import random
import re
from uuid import uuid4
from ..utils.state_lock import locked_state, state_signature
from datetime import datetime, timedelta
from typing import Optional
from ..utils.path_utils import data_root


# 最少间隔 30 分钟没主动说过话才允许再说
_MIN_GAP_SEC = 1800

# ── 分享（A 线 P3）──
# 只分享 6 小时内发生的事：过期的旧事不值得拿出来当"新鲜事"说
_SHARE_WINDOW_HOURS = 6.0
# 分享的基础冷却。比寂寞催问勤一点，因为它有内容，不是催促
_SHARE_COOLDOWN_MIN = 45
# 分享超过这个时间还没发出去就作废（素材会变旧）
_SHARE_STALE_MIN = 120

# ── 无人回应收敛（A 线 P3）──
# 连续几条主动消息没人回 → 分享冷却 ×N
_STREAK_QUIET_COOLDOWN = 2      # streak 1-2: 45 → 90 分钟
_STREAK_SUPPRESS_LONELY = 3     # streak >=3: 冷却 ×3，且不再"催问"
_STREAK_DAILY_CAP = 5           # streak >=5: 当天主动消息上限 2 条
_DAILY_CAP_WHEN_QUIET = 2
_TOTAL_DAILY_CAP = 15
_PEER_DAILY_CAP = 3
# 非连续的符号区段，不能用一个范围跨越整个中日韩文字区。
_EMOJI = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|[0-9#*]\ufe0f?\u20e3"
    r"|[\U0001F300-\U0001FAFF\u2600-\u27bf\u2b50\u2b55\u231a\u231b\u23e9-\u23f3]"
    r"[\ufe0e\ufe0f]?[\U0001f3fb-\U0001f3ff]?|\[(?:表情包|sticker)[:：][\w-]+\])"
)
# 凌晨到这个点算"新的一天"（每天上限按这个换日）
_DAY_CUTOFF_HOUR = 4


class ProactiveSystem:
    """主动消息系统

    用法：
        proactive = ProactiveSystem("银狼", mood_engine, episodic_memory)
        msg = proactive.check()  # 返回 None 或 {"content": "...", "type": "..."}
    """

    def __init__(self, persona: str, mood_engine=None, episodic_memory=None,
                 screen_service=None, life_simulator=None, memory_rules=None):
        self._persona = persona
        self._mood = mood_engine
        self._episodic = episodic_memory
        self._memory_rules = memory_rules
        self._screen = screen_service   # 游戏事件源（批次 10「她在观战」, 可 None）
        self._life = life_simulator     # 她自己的生活（A 线 P3 分享源, 可 None）
        self._last_game_event: Optional[datetime] = None  # 事件触发独立冷却 60s
        self._last_proactive: Optional[datetime] = None
        self._last_check: datetime = datetime.now()
        # 无人回应收敛（A 线 P3）：连续几条主动消息没被回
        self._unanswered_streak: int = 0
        self._silence_streak = {}  # 按联系范围计数，不持久化联系人。
        self._last_user_reply_at: Optional[datetime] = None
        self._persistence_path = (
            data_root() / "memories" / f"{persona}_proactive.json"
        )
        self._file_sig: Optional[tuple[int, int, int]] = None
        self._load()

    def _refresh(self) -> None:
        """采纳磁盘上别的实例写过的 `last_proactive`（人设级状态，多实例共用）。

        桌面端和 QQ 侧各持一个实例。没有这一步，"30 分钟最少间隔"只在各自
        进程内成立 —— 两边各发一条，她就会连着刷两次。文件比内存新就重读。
        """
        try:
            sig = state_signature(self._persistence_path)
        except OSError:
            return
        if sig != self._file_sig:
            self._load()

    def last_proactive_at(self) -> Optional[datetime]:
        """她上一次主动开口（回复或主动）的时刻 —— 只读，给 peer 让路用。"""
        self._refresh()
        return self._last_proactive

    @locked_state
    def check(self, min_gap_sec: Optional[int] = None) -> Optional[dict]:
        """检查是否应该主动发消息

        Args:
            min_gap_sec: 这一次的最小间隔（秒）。None = 用默认 30 分钟。
                情绪把"她现在多想找人"折算成间隔后从这儿传进来（见
                `behavior_profile.proactive_gap_seconds`）—— 状态不该只写进
                prompt 当形容词，它得能真的改变定时器。

        Returns:
            None 如果不需要主动发消息
            {"content": str, "type": str, "priority": float} 如果需要
        """
        now = datetime.now()
        self._refresh()

        # 最少间隔（默认 30 分钟，可由调用方按她此刻的状态收窄或放宽）
        gap_limit = _MIN_GAP_SEC if min_gap_sec is None else int(min_gap_sec)
        if self._last_proactive:
            gap = (now - self._last_proactive).total_seconds()
            if gap < gap_limit:
                return None

        # 收敛：没人理的时候，她当天的话会变少（A 线 P3）
        if not self._owner_slot_available(now):
            return None

        streak = self._unanswered_streak

        # 检查各触发条件（按优先级排序）
        if self._pending(now):
            return None
        checks = [self._check_follow_up, self._check_share, self._check_game_event,
                  self._check_night_care, self._check_morning, self._check_mealtime]
        if streak < _STREAK_SUPPRESS_LONELY:
            checks.append(self._check_loneliness)
        checks.append(self._check_random)
        for check in checks:
            result = check(now)
            if result and self._period_available(result, now):
                return {**result, "delivery_id": uuid4().hex,
                        "previous_delivery": self._data.get("last_delivery"),
                        "created_at": now.isoformat()}
        return None

    def _period_available(self, result, now):
        kind = result.get("type")
        if kind not in ("早安", "午饭", "晚饭", "晚安"):
            return True
        return self._data.get("greeting_days", {}).get(kind) != self._day_key(now)

    def _pending(self, now):
        if (self._data.get("pending_until") or "") <= now.isoformat():
            return False
        topic = self._data.get("pending_topic")
        return not topic or self.topic_current(topic)

    def topic_current(self, result, *, delivered=False):
        event = result.get("game_event")
        if event and datetime.now().timestamp() - event["ts"] > self._GAME_EVENT_COOLDOWN_SEC:
            return False
        if not result.get("episode"):
            return True
        if self._memory_rules and not delivered:
            from .affective import concern_visible
            try:
                rules = self._memory_rules()
            except Exception:
                return False
            return self._episodic.follow_up_current(
                result, allowed=lambda episode: concern_visible(episode, rules))
        return self._episodic.follow_up_current(result, delivered=delivered)

    @locked_state
    def reserve(self, result):
        """桌面和 QQ 争用同一个人设投递位。过期的生成任务可以自动让位。"""
        self._refresh()
        now = datetime.now()
        if (not self._owner_slot_available(now) or self._pending(now)
                or self._data.get("last_delivery") != result["previous_delivery"]
                or now - datetime.fromisoformat(result["created_at"]) > timedelta(minutes=5)
                or (self._last_user_reply_at and self._last_user_reply_at.isoformat() > result["created_at"])
                or not self._period_available(result, now) or not self.topic_current(result)):
            return False
        self._data.update(pending=result["delivery_id"],
                          pending_topic=({k: result[k] for k in ("episode", "revision")}
                                         if result.get("episode") else None),
                          pending_until=(now + timedelta(minutes=5)).isoformat())
        self._save()
        return True

    @locked_state
    def queue_delivery(self, result):
        self._refresh()
        if not self.can_deliver(result):
            return False
        from .outbox import PROACTIVE_CHAT_STALE_MINUTES, STALE_HOURS
        window = timedelta(hours=STALE_HOURS) if result.get("episode") else timedelta(minutes=PROACTIVE_CHAT_STALE_MINUTES)
        self._data["pending_until"] = (datetime.now() + window).isoformat()
        self._save()
        return True

    def can_deliver(self, result):
        self._refresh()
        token = result["delivery_id"]
        delivered = token == self._data.get("last_delivery")
        now = datetime.now()
        held = (token == self._data.get("pending") and self._pending(now)
                and self._owner_slot_available(now))
        return (delivered or held) and self.topic_current(result, delivered=delivered)

    @locked_state
    def release(self, result):
        self._refresh()
        if self._data.get("pending") == result["delivery_id"]:
            self._data.update(pending=None, pending_until=None)
            self._save()

    def group_contact_at(self):
        self._refresh()
        value = self._data.get("group_contact_at")
        return datetime.fromisoformat(value) if value else None

    @locked_state
    def ack_proactive(self, result, *, owner=True, sent_at=None):
        """渠道确认可在重启后重放；同一逻辑消息的多个气泡只占一次额度。"""
        # 上次回执若在另一个存储操作中途失败，必须从已提交状态重放。
        self._load()
        token = result["delivery_id"]
        now = sent_at or datetime.now()
        receipts = self._data.setdefault("receipts", {})
        if token not in receipts:
            if self._last_proactive is None or now >= self._last_proactive:
                self._last_proactive = now
                self._data["last_delivery"] = token
            kind = result.get("type")
            if kind in ("早安", "午饭", "晚饭", "晚安"):
                days = self._data.setdefault("greeting_days", {})
                days[kind] = max(days.get(kind, ""), self._day_key(now))
            self._note_sent(now)
            if self._data.get("pending") == token:
                self._data.update(pending=None, pending_until=None, pending_topic=None)
            if result.get("event_id") and self._life:
                self._life.mark_shared(result["event_id"])
            if result.get("game_event") and self._screen:
                self._last_game_event = now
                events = self._screen.pending_events
                if result["game_event"] in events:
                    del events[:events.index(result["game_event"]) + 1]
            receipts[token] = []
        channel = "owner" if owner else "group"
        if channel not in receipts[token]:
            if owner:
                # 同一投递的多次确认只产生一个观察点，不包含消息、QQ 号或令牌。
                samples = self._data.setdefault("owner_responses", [])
                replied = bool(self._last_user_reply_at and
                               0 < (self._last_user_reply_at - now).total_seconds() <= 600)
                samples.append([now.isoformat(), replied])
                samples.sort(key=lambda item: item[0])
                del samples[:-20]
                if not self._last_user_reply_at or self._last_user_reply_at <= now:
                    self._unanswered_streak += 1
                if result.get("episode"):
                    self._episodic.mark_asked(result)
            else:
                self._data["group_contact_at"] = max(self._data.get("group_contact_at", ""),
                                                     now.isoformat())
            receipts[token].append(channel)
        if owner and result.get("wish_id") and "wish" not in receipts[token]:
            from .wishlist import mark_asked
            mark_asked(self._persona, result["wish_id"], now=now)
            receipts[token].append("wish")
        self._data["receipts"] = dict(list(receipts.items())[-100:])
        self._save()

    @locked_state
    def note_user_reply(self, now: Optional[datetime] = None) -> None:
        """用户回话了 —— 收敛计数归零。

        仅由主人的真实私聊入站调用。注意这里**不碰**
        `_last_proactive`（那是发送节流，不是"被理了"）。

        先 `_refresh()` 再清零：`_save()` 是整份覆盖，不先采纳对方的写入就会
        把另一个实例刚记的 `sent_at` 抹掉（见 `synced_json` 那批的教训）。
        """
        self._refresh()
        now = now or datetime.now()
        self._unanswered_streak = 0
        self._last_user_reply_at = now
        samples = self._data.get("owner_responses", [])
        if samples:
            try:
                elapsed = (now - datetime.fromisoformat(samples[-1][0])).total_seconds()
                if 0 < elapsed <= 600:
                    samples[-1][1] = True
            except (TypeError, ValueError, IndexError, KeyError):
                self._data.pop("owner_responses", None)
        self._data.update(pending=None, pending_until=None, pending_topic=None)
        self._save()

    def response_sample(self, now=None):
        """仅统计已走满十分钟的主人私聊，至少七次投递再评估 15% 阈值。"""
        self._refresh()
        cutoff = ((now or datetime.now()) - timedelta(minutes=10)).isoformat()
        mature = [row for row in self._data.get("owner_responses", []) if row[0] <= cutoff]
        if len(mature) < 7:
            return None
        return sum(hit for _, hit in mature) / len(mature), mature[-1][0]

    def share_cooldown_min(self) -> int:
        """当前该隔多久才分享一次 —— 没人理就越拉越开。"""
        streak = self._unanswered_streak
        if streak >= _STREAK_SUPPRESS_LONELY:
            return _SHARE_COOLDOWN_MIN * 3
        if streak >= 1:
            return _SHARE_COOLDOWN_MIN * _STREAK_QUIET_COOLDOWN
        return _SHARE_COOLDOWN_MIN

    def _daily_cap(self) -> int:
        """当天主动消息上限（连续 5 条没人回就降到 2 条）。"""
        if self._unanswered_streak >= _STREAK_DAILY_CAP:
            return _DAILY_CAP_WHEN_QUIET
        return 8

    def _peer_slots_today(self, now):
        day = self._day_key(now)
        return {key: date for key, date in self._data.get("peer_slots", {}).items()
                if date == day}

    def _owner_slot_available(self, now):
        count = self._sent_today(now)
        return (count < self._daily_cap()
                and count + len(self._peer_slots_today(now)) < _TOTAL_DAILY_CAP)

    @locked_state
    def claim_outbound_slot(self, now=None):
        """为其他联系人预占人设共享额度。主人用 pending 占位，送达后才转 sent_at。

        peer 成功入队即计一次，失败退还。只存随机令牌和日期，不记录联系人或正文。
        """
        self._load()
        now = now or datetime.now()
        slots = self._peer_slots_today(now)
        used = self._sent_today(now) + len(slots) + int(self._pending(now))
        if used >= _TOTAL_DAILY_CAP or len(slots) >= _PEER_DAILY_CAP:
            return None
        key = uuid4().hex
        slots[key] = self._day_key(now)
        self._data["peer_slots"] = slots
        self._save()
        return key

    @locked_state
    def release_outbound_slot(self, key):
        """只退当前失败的 peer 投递，重复调用不影响其他投递。"""
        self._load()
        if self._data.get("peer_slots", {}).pop(key, None) is not None:
            self._save()

    @staticmethod
    def _day_key(now: datetime) -> str:
        """当天日期键 —— 凌晨 4 点换日。

        她本来就是深夜活着的；一个在 3:50 发的"还没睡？"和在 4:10 发的，
        人不会觉得那是"两天"。用自然日会把这两条算到两天里，白白放开上限。
        """
        d = now if now.hour >= _DAY_CUTOFF_HOUR else now - timedelta(days=1)
        return d.date().isoformat()

    def _sent_today(self, now: datetime) -> int:
        key = self._day_key(now)
        return sum(1 for ts in self._sent_at() if self._day_key(ts) == key)

    def _sent_at(self) -> list:
        out = []
        for raw in self._data.get("sent_at") or []:
            try:
                out.append(datetime.fromisoformat(raw))
            except (ValueError, TypeError):
                continue
        return out

    def _note_sent(self, now: datetime) -> None:
        """记一条"今天发过了"（cap 60 条，够算当天上限）。"""
        log = [d.isoformat() for d in self._sent_at()] + [now.isoformat()]
        self._data["sent_at"] = log[-60:]

    def should_reply(self, message: str, mood: str = "calm", scope: str = "",
                     decision: Optional[bool] = None) -> bool:
        """合并本轮明确意图和可选沉默。不同联系人的连续沉默互不影响。"""
        streaks = self.__dict__.setdefault("_silence_streak", {})
        streak = streaks.pop(scope, 0)
        text = (message or "").strip()
        if (decision is True or streak >= 2 or len(text) > 10
                or self._is_explicit_request(text) or self._is_direct_question(text)
                or self._is_emotional_need(text)
                or any(key in text for key in ("你记得", "还记得", "我说过", "上次"))):
            return True

        # 多个理由只抽一次，不叠加沉默概率。
        chance = {"cold": 0.08, "annoyed": 0.05}.get(mood, 0.0)
        if self._is_conversation_ender(text) or self._is_just_emoji(text):
            chance = 0.1
        if decision is False or (chance and random.random() < chance):
            if len(streaks) >= 512:
                streaks.pop(next(iter(streaks)))
            streaks[scope] = streak + 1
            return False
        return True

    # ── 分享她自己的生活（A 线 P3，第八类触发）──

    def _check_share(self, now: datetime) -> Optional[dict]:
        """分享一条她自己刚经历的事 —— "她有自己的生活"的行为学证据。

        这是 A 线 P3 的核心增量：P1 让她的生活跑起来了，P2 让生活能影响
        心情，但**没人知道她过了什么日子**。没有这一步，"她有生活"只体现
        在她说话的语气里，用户永远收不到"我刚打完一把排位"这种消息。

        五个条件全满足才发（设计稿 §7.1）：
          1. 有未分享、且带 `say` 的事件（`say` 是预生成的分享文案）
          2. 事件在最近 6 小时内（旧事不当新鲜事说）
          3. 距上一条主动消息 ≥ 冷却（基础 45 分钟，没人理时翻倍/三倍）
          4. 当前 mood ≠ cold（生气时不分享）
          5. 素材未过期（超过 2 小时还没发出去的作废，见 `_SHARE_STALE_MIN`）

        **为什么 `say` 必须预生成**：本方法由 GUI 线程的 QTimer 同步调用，
        里面不能 `await`。若在这里调 LLM，要么卡 UI，要么改异步（波及
        `main_window._check_proactive` 与一批门禁）。预生成是最便宜的
        正确解。

        **先问后标**：这里只挑不标，标记由 `mark_shared` 在真正发出去之后
        做（发送失败不该白丢一条素材）。
        """
        if self._life is None:
            return None
        if self._mood is not None and self._mood.effective_mood() == "cold":
            return None

        cooldown = timedelta(minutes=self.share_cooldown_min())
        if self._last_proactive and (now - self._last_proactive) < cooldown:
            return None

        try:
            event = self._life.unshared_event(
                within_hours=_SHARE_WINDOW_HOURS, now=now)
        except Exception:
            return None
        if not event:
            return None

        # 素材过期：事件太旧了还留着没发，说明当时场景不合适。现在再发出去
        # 就是"讲一件很久以前的事"，那反而更假。
        ts = event.get("ts")
        if ts:
            try:
                if (now - datetime.fromisoformat(ts)) > timedelta(
                        minutes=_SHARE_STALE_MIN):
                    return None
            except (ValueError, TypeError):
                return None

        say = (event.get("say") or "").strip()
        if not say:
            return None
        return {
            "content": say,
            "type": "分享",
            "priority": 0.7,
            "event_id": event.get("id"),
        }

    # ── 时间触发 ──

    def _check_morning(self, now: datetime) -> Optional[dict]:
        """早安消息（8-9点）"""
        if now.hour < 8 or now.hour > 9:
            return None

        persona_templates = {
            "银狼": [
                "起了？",
                "早啊，昨晚几点睡的",
                "（打了个哈欠） 早",
                "你居然起得来",
            ],
            "普瑞赛斯": [
                "早安。昨晚睡得好吗？",
                "你来了。新的一天，希望一切顺利。",
            ],
            "凯尔希": [
                "早。别忘了吃早饭。",
                "起了？状态怎么样。",
            ],
            "流萤": [
                "早上好呀~ 今天也要加油哦",
                "早安！昨晚睡得好吗？",
            ],
        }
        templates = persona_templates.get(self._persona, ["早"])
        return {"content": random.choice(templates), "type": "早安", "priority": 0.7}

    def _check_mealtime(self, now: datetime) -> Optional[dict]:
        """饭点消息（12-13点，18-19点）"""
        if now.hour in (12, 13):
            templates = ["吃了吗", "午饭吃什么", "该吃饭了吧", "饿了吗"]
            return {"content": random.choice(templates), "type": "午饭", "priority": 0.5}
        if now.hour in (18, 19):
            templates = ["晚饭吃啥", "吃了吗", "该吃饭了"]
            return {"content": random.choice(templates), "type": "晚饭", "priority": 0.4}
        return None

    # ── 游戏事件触发（批次 10「她在观战」）──
    _GAME_EVENT_TEMPLATES = {
        "combat_start": [
            "打起来了？稳住，战况随时报我。",
            "交火了？深呼吸，报个点，我帮你盯。",
            "听见动静了——别浪，打好你自己的节奏。",
        ],
        "combat_end": [
            "打完了？赢没赢，说来听听。",
            "枪声停了——收拾战场还是继续摸？",
            "活下来了？说说刚才什么情况。",
        ],
        "extraction_available": [
            "撤离点开了——包里值钱的话，考虑跑路吗？",
            "撤离窗口出现了。贪还是走，你来定，我都在。",
            "能撤了。记住：活着带出来才算赚。",
        ],
        "mission_fail": [
            "……人没事吧。装备丢了能再攒，人别垮。",
            "下把再战。这局就当交学费了。",
            "别看回放了，先喘口气。",
        ],
    }
    _GAME_EVENT_COOLDOWN_SEC = 60

    def _check_game_event(self, now: datetime) -> Optional[dict]:
        """游戏大事件主动插话（批次 10「她在观战」）

        感知层(screen_service)在战况突变(交战开始/结束/撤离点出现/任务失败)
        时推入 pending_events —— 本触发器消费最新事件, 用事件模板池生成
        简短反应。独立冷却 60s(游戏节奏快, 防刷屏); LLM 角色化短评留待
        proactive 异步化(登记后续)。
        """
        if self._screen is None or not getattr(self._screen, "game_active", False):
            return None
        if self._last_game_event:
            gap = (now - self._last_game_event).total_seconds()
            if gap < self._GAME_EVENT_COOLDOWN_SEC:
                return None
        if not self._screen.pending_events:
            return None
        event = self._screen.pending_events[-1]  # 最新事件
        event_time = event.get("ts", 0)
        if now.timestamp() - event_time > self._GAME_EVENT_COOLDOWN_SEC:
            return None
        if (self._last_game_event and
                event_time < self._last_game_event.timestamp() + self._GAME_EVENT_COOLDOWN_SEC):
            return None
        templates = self._GAME_EVENT_TEMPLATES.get(
            event["type"],
            ["看见画面有动静，打完这波跟我说一声。"],
        )
        return {
            "content": random.choice(templates),
            "type": "游戏事件", "game_event": event,
            "priority": 0.9,
        }

    def _check_night_care(self, now: datetime) -> Optional[dict]:
        """深夜关心（23点后）"""
        if now.hour < 23 and now.hour >= 1:
            return None

        persona_templates = {
            "银狼": [
                "还不睡？",
                "你明天不上班是吧",
                "都几点了还不睡",
                "（瞥了眼时间） 你这是要通宵？",
            ],
            "普瑞赛斯": [
                "夜深了。早点休息吧。",
                "还没有休息吗？身体很重要。",
            ],
            "凯尔希": [
                "这个点还不睡？明天不想活了？",
                "去睡觉。这不是建议。",
            ],
            "流萤": [
                "还没睡吗？明天会很累的……",
                "晚安……早点休息哦",
            ],
        }
        templates = persona_templates.get(self._persona, ["晚了，早点睡"])
        return {"content": random.choice(templates), "type": "晚安", "priority": 0.8}

    def _check_loneliness(self, now: datetime) -> Optional[dict]:
        """寂寞触发"""
        if not self._mood or not self._mood.check_loneliness():
            return None

        persona_templates = {
            "银狼": [
                "人呢",
                "？忙去了？",
                "（盯着屏幕发呆）",
                "在干嘛",
            ],
            "普瑞赛斯": [
                "你在吗？",
                "……没有你的消息。",
            ],
            "凯尔希": [
                "在忙？",
                "有空回个消息。",
            ],
            "流萤": [
                "在做什么呀？",
                "好久没聊了呢",
            ],
        }
        templates = persona_templates.get(self._persona, ["在吗"])
        return {"content": random.choice(templates), "type": "寂寞", "priority": 0.6}

    # ── 事件追询 ──

    def _check_follow_up(self, now: datetime) -> Optional[dict]:
        if not self._episodic:
            return None
        from .affective import concern_visible
        due = self._episodic.get_follow_ups(now)
        if due and self._memory_rules:
            try:
                rules = self._memory_rules()
                due = [episode for episode in due if concern_visible(episode, rules)]
            except Exception:
                return None
        if not due:
            return None
        episode = min(due, key=lambda e: e.timestamp)
        topic = episode.follow_up_topic
        content = self._generate_follow_up(episode.user_msg, [topic] if topic else episode.tags)
        if topic:
            content = (f"{topic}的时候，开场还顺利吗？" if "开场" in episode.user_msg
                       else f"之前说的{topic}，后来怎么样了？")
        return {"content": content, "type": "追问", "priority": 0.6,
                "episode": episode.timestamp, "revision": episode.follow_up_revision}

    def _generate_follow_up(self, original_msg: str, tags: list) -> str:
        """生成自然的追问消息"""
        topic = tags[1] if len(tags) > 1 else "事"

        persona_templates = {
            "银狼": [
                f"对了，你之前说的那个{topic}，后来怎样了",
                f"（突然想起来） {original_msg[:20]}……结局呢",
                f"上次你说的那个事解决没",
            ],
            "普瑞赛斯": [
                f"之前你提到{topic}……不知现在如何了？",
                f"你上次说的{original_msg[:20]}，有后续吗？",
            ],
            "凯尔希": [
                f"之前那个{topic}，有进展吗",
                f"你上次提的事，处理得怎么样了",
            ],
            "流萤": [
                f"对了，之前你说{original_msg[:20]}……后来怎么样了呀？",
                f"那个{topic}的事，还好吗？",
            ],
        }
        templates = persona_templates.get(self._persona, [f"之前那个{topic}怎么样了"])
        return random.choice(templates)

    # ── 随机触发 ──

    def _check_random(self, now: datetime) -> Optional[dict]:
        """随机触发（3%概率）"""
        if random.random() > 0.03:
            return None

        persona_templates = {
            "银狼": [
                "无聊",
                "你在干嘛",
                "（薯片掉了）",
                "今天没什么意思",
                "发现个好玩的……算了懒得说",
            ],
            "普瑞赛斯": [
                "……想聊聊吗？",
                "不知道为什么，突然想和你说说话。",
            ],
            "凯尔希": [
                "在忙什么",
                "有空聊聊吗",
            ],
            "流萤": [
                "在做什么呀？",
                "今天过得怎么样？",
                "嘿嘿，突然想找你聊天",
            ],
        }
        templates = persona_templates.get(self._persona, ["在吗"])
        return {"content": random.choice(templates), "type": "随机", "priority": 0.3}

    # ── 判断方法 ──

    def _is_direct_question(self, message: str) -> bool:
        """是否是直接提问"""
        return message.endswith(("？", "?")) or any(
            w in message for w in ["吗", "呢", "什么", "啥", "怎么", "咋",
                                    "为什么", "为啥", "哪", "谁", "几",
                                    "多少", "可不可以", "能不能", "好不好"]
        )

    def _is_emotional_need(self, message: str) -> bool:
        """是否是情感求助"""
        need_words = ["难过", "伤心", "哭", "害怕", "担心", "焦虑", "烦", "累",
                      "不想", "受不了", "崩溃", "压力", "孤独", "寂寞",
                      "撑不住", "扛不住", "撑不下去", "快垮了"]
        return any(w in message for w in need_words)

    def _is_conversation_ender(self, message: str) -> bool:
        """是否是话题终结"""
        enders = ["嗯", "哦", "好吧", "行吧", "知道了", "嗯嗯", "哦哦",
                  "好的", "行", "ok", "OK", "Ok", "睡了", "拜拜", "下了", "再见", "晚安"]
        return message.strip().rstrip("。！!") in enders

    def _is_just_emoji(self, message: str) -> bool:
        """是否只是emoji/表情"""
        text = (message or "").strip()
        # 每个连接符两边都要有图形；单独的空白、选择符或数字不算。
        return bool(text) and all(
            part and not _EMOJI.sub("", part)
            for part in re.split(r"\s+|\u200d", text)
        )

    # 「在要一个动作」的信号词。做成类属性，门禁可以直接引用它，
    # 不用在测试里另抄一份（抄一份就迟早和实现不一致）。
    _REQUEST_MARKERS = (
        "帮我", "帮忙", "给我", "替我", "你来", "来一个", "来个",
        "扔个", "扔一下", "掷个", "掷一下", "查一下", "查查",
        "算一下", "算算", "搜一下", "搜搜", "读一下", "翻译",
        "写个", "润色", "改写", "生成", "打开", "关掉", "设个", "定个", "讲讲",
        # 祈使句：骂我/夸我/抱抱 —— 都是「在要一个反应」，
        # 跟「嗯」「哦」那种终结话题的词正好相反。
        "骂我", "夸我", "夸夸", "抱抱", "说句",
    )

    def _is_explicit_request(self, message: str) -> bool:
        """对方在明确要一个动作，不是在寒暄。

        2026-12-10 加：`should_reply` 原有逻辑里只有 `len(message) > 10`
        才保底必回，于是「帮我扔个骰子」（6 字）实测 15% 概率不回、
        「来，骂我」（4 字）10%。真人失约和 AI 装死是两回事 ——
        他要骰子你就得扔，回错了都比不回强。
        """
        text = (message or "").strip()
        if not text:
            return False
        return any(marker in text for marker in self._REQUEST_MARKERS)

    # ── 持久化 ──

    def _load(self):
        """读状态。落盘的是**人设级**状态，两个实例共用一份。

        `sent_at` 是 A 线 P3 加的"今天发了几条"，`unanswered_streak` 是收敛
        计数 —— 两者都必须落盘，否则"今天上限 2 条"在重启后就失效，她会
        在每次开机时重新开始刷。
        """
        self._data = {}
        if not self._persistence_path.exists():
            self._file_sig = None
            return
        try:
            sig = state_signature(self._persistence_path)
            with open(self._persistence_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._data = data if isinstance(data, dict) else {}
            # 可选的反馈样本损坏时仍需恢复原有投递回执、额度与冷却。
            responses = self._data.get("owner_responses", [])
            if not isinstance(responses, list) or not all(
                    isinstance(row, list) and len(row) == 2
                    and isinstance(row[0], str) and isinstance(row[1], bool)
                    for row in responses):
                self._data.pop("owner_responses", None)
            raw_delivery = data.get("last_proactive")
            self._last_proactive = datetime.fromisoformat(raw_delivery) if raw_delivery else None
            self._unanswered_streak = int(data.get("unanswered_streak", 0) or 0)
            raw = data.get("last_user_reply_at")
            self._last_user_reply_at = None
            if raw:
                try:
                    self._last_user_reply_at = datetime.fromisoformat(raw)
                except (ValueError, TypeError):
                    self._last_user_reply_at = None
            self._file_sig = sig
        except (OSError, ValueError, TypeError):
            self._data = {}
            self._file_sig = None

    def _save(self):
        try:
            self._persistence_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                **self._data,
                "persona": self._persona,
                "last_proactive": self._last_proactive.isoformat() if self._last_proactive else None,
                "last_check": datetime.now().isoformat(),
                "unanswered_streak": self._unanswered_streak,
                "last_user_reply_at": (
                    self._last_user_reply_at.isoformat()
                    if self._last_user_reply_at else None
                ),
                "sent_at": list(self._data.get("sent_at") or []),
            }
            # 原子写：tmp + fsync + os.replace（见 utils/atomic_json.py）
            from ..utils.atomic_json import save_json_atomic
            save_json_atomic(self._persistence_path, data)
            self._data = data
            try:
                self._file_sig = state_signature(self._persistence_path)
            except OSError:
                self._file_sig = None
        except OSError:
            self._file_sig = None
            raise
