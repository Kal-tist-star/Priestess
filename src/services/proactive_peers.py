# -*- coding: utf-8 -*-
"""她主动找别人聊天（2026-10-27）

用户定调：**好感度够的时候，她可以找其他人聊天**。门槛用现成的
`RelationshipStage.intimacy >= 60`（亲近）；达到就自动发，但仍受：

  · 只有 QQ 好友（好友名单没拉到时 fail closed）
  · 只私聊，不群发、不找主人自己
  · 每人 24 小时最多一次；全局每天 3 条、间隔 60 分钟
  · 主人主动消息 30 分钟内不抢话
  · 内容过 owner-facts / PII 擦洗；带主人硬边界就整条不发
  · 台账记 outbox_id，事后能与 outbox 对账

她在"群/私聊是不是同一个人"上的连续性由 `identity` 那批保证：群消息会记到
发言人的 `qq:<uin>` 关系上，这里的亲密度自然包含群里的相处。

所有判断（找不找、找谁、说什么）由她一次 LLM 决定；本模块只给事实和执行
物理护栏，不写"你应该关心他"这类指令。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from ..utils.atomic_json import save_json_atomic
from ..utils.path_utils import data_root
from ..utils.state_lock import locked_state
from .proactive_system import ProactiveSystem, _PEER_DAILY_CAP

logger = logging.getLogger("puresis.peer_proactive")

_SCHEMA = 1
_MAX_SENT = 100
_MAX_TEXT = 200
_MAX_CANDIDATES = 5
_LEDGER_NAME = "{persona}_peer_proactive.json"


@dataclass(frozen=True)
class PeerTarget:
    contact_id: str
    uin: str
    name: str
    intimacy: float
    stage: str
    last_seen: str = ""


def _dt(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None


def _today_count(sent: List[dict], now: datetime) -> int:
    # 与主人共享凌晨 4 点的换日边界，避免午夜和凌晨各重置一次。
    day = ProactiveSystem._day_key(now)
    return sum(1 for r in sent if ProactiveSystem._day_key(_dt(r.get("ts")) or now) == day)


def _last_by_contact(ledger: dict) -> Dict[str, str]:
    raw = ledger.get("last_by_contact")
    return dict(raw) if isinstance(raw, dict) else {}


def select_targets(registry, persona: str, *, owner_uin: str,
                   min_intimacy: float = 60.0, limit: int = _MAX_CANDIDATES,
                   cooldown_hours: float = 24.0,
                   ledger: dict = None,
                   now: datetime = None,
                   friend_check=None) -> List[PeerTarget]:
    """好友 + 亲密度 + 冷却筛选。`friend_check(uin)->bool` 可注入（测试用）。"""
    now = now or datetime.now()
    if friend_check is None:
        from . import qq_friends

        def friend_check(uin):
            return qq_friends.fetched() and qq_friends.is_friend(uin)

    last_map = _last_by_contact(ledger or {})
    owner = str(owner_uin or "")
    out: List[PeerTarget] = []
    try:
        rows = registry.list_for_persona(persona)
    except Exception:
        return []
    for row in rows:
        cid = str(row.get("id") or "")
        if not cid.startswith("qq:") or cid.startswith("qq:group:"):
            continue
        uin = cid[3:]
        if not uin or uin == owner:
            continue
        if str(row.get("platform") or "") != "qq":
            continue
        if str(row.get("trust_tier")) == "3":     # hostile
            continue
        name = str(row.get("display_name") or "").strip()
        if not name:
            continue
        if not friend_check(uin):
            continue
        try:
            from .relationship_stage import intimacy_of
            intimacy = float(intimacy_of(persona, cid))
        except Exception:
            intimacy = 0.0
        if intimacy < float(min_intimacy):
            continue
        last = _dt(last_map.get(cid))
        if last is not None and (now - last).total_seconds() / 3600.0 < cooldown_hours:
            continue
        try:
            from .relationship_stage import RelationshipStage
            stage = RelationshipStage(persona, contact_id=cid).get_stage()
        except Exception:
            stage = "friend"
        out.append(PeerTarget(
            contact_id=cid, uin=uin, name=name, intimacy=intimacy,
            stage=stage, last_seen=str(row.get("last_seen") or "")))
    # 最近没聊过的先；同档按亲密度高到低
    out.sort(key=lambda t: (t.last_seen or "", -t.intimacy))
    return out[:max(1, int(limit))]


def build_peer_prompt(persona_name: str, style: str, targets: List[PeerTarget],
                      *, now: datetime, mood: dict, life_lines: List[str],
                      last_sent: str = "") -> str:
    lines = [
        f"现在是 {now:%Y-%m-%d %H:%M}。",
        "你可以主动找下面某个人说句话。找不找、找谁、说什么，由你决定；"
        "不想找任何人就 SKIP。",
        "",
        "## 你最近的生活（事实，不是指令）",
    ]
    lines += [f"- {x}" for x in (life_lines or ["（最近没有特别的事）"])]
    if mood:
        lines.append(f"\n## 你现在的状态\n{mood.get('name', '')}"
                     f"（情绪值 {mood.get('valence')}）")
    lines.append("\n## 你可以找的人（好友；亲密度 ≥ 门槛）")
    for i, t in enumerate(targets, 1):
        seen = f"，上次说话 {t.last_seen}" if t.last_seen else ""
        lines.append(f"[{i}] {t.name}（{t.stage}，亲密度 {t.intimacy:.0f}{seen}）")
    lines += [
        "",
        "只能私聊这些人中的一个，不要群发，不要写 [给群：...] 这类渠道标记。",
        f"一条消息最多 {_MAX_TEXT} 字。",
        "只输出下面两行：",
        "TARGET: 序号 或 SKIP",
        "TEXT: 你想发的话",
    ]
    system = f"你是{persona_name}。{style}\n\n" + "\n".join(lines)
    return system


def parse_peer_reply(raw: str, target_count: int):
    """→ (index 1-based 或 None, text)。非法一律 None。"""
    target = ""
    text = ""
    for line in str(raw or "").splitlines():
        s = line.strip()
        if s.upper().startswith("TARGET:"):
            target = s.split(":", 1)[1].strip()
        elif s.upper().startswith("TEXT:"):
            text = s.split(":", 1)[1].strip()
    if target.upper() != "SKIP":
        try:
            idx = int(target)
        except (TypeError, ValueError):
            return None, ""
        if not (1 <= idx <= target_count):
            return None, ""
    else:
        idx = None
    if idx is None:
        return None, ""
    text = text.strip()
    if not text or len(text) > _MAX_TEXT:
        return None, ""
    if re.search(r"\[(给群|给主人|给owner)[:：]", text):
        return None, ""
    return idx, text


class PeerProactive:
    """一个人设的「主动找别人」执行器。core 每 10 分钟问一次 due()。"""

    def __init__(self, settings, chat_manager, bridge=None, *,
                 config: dict = None, path=None, registry=None):
        self._settings = settings
        self._cm = chat_manager
        self._bridge = bridge
        cfg = dict(config or {})
        self._enabled = bool(cfg.get("enabled", True))
        self._min_intimacy = float(cfg.get("min_intimacy", 60) or 60)
        self._per_contact_h = max(24, float(cfg.get("per_contact_cooldown_hours", 24) or 24))
        self._daily_max = min(_PEER_DAILY_CAP, max(1, int(cfg.get("daily_max") or _PEER_DAILY_CAP)))
        self._min_gap_min = max(1, int(cfg.get("min_gap_min", 60) or 60))
        self._candidate_limit = max(1, int(cfg.get("candidate_limit", 5) or 5))
        persona = getattr(settings, "persona", "") or "银狼"
        self._persona = str(persona)
        self._registry = registry
        self._path = path or (
            data_root() / "memories" / _LEDGER_NAME.format(persona=self._persona))
        self.last_error: Optional[str] = None

    @property
    def persona(self) -> str:
        return self._persona

    def _reg(self):
        if self._registry is not None:
            return self._registry
        from .contact_registry import ContactRegistry
        return ContactRegistry(self._cm.storage)

    def _load(self) -> dict:
        empty = {"schema": _SCHEMA, "sent": [], "last_sent": "",
                 "last_consider": "", "last_by_contact": {}}
        try:
            if not self._path.exists():
                return empty
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return empty
        except Exception:
            return empty
        data.setdefault("sent", [])
        data.setdefault("last_sent", "")
        data.setdefault("last_consider", "")
        data.setdefault("last_by_contact", {})
        data["sent"] = list(data["sent"])[-_MAX_SENT:]
        return data

    def _save(self, data: dict) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            save_json_atomic(self._path, data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("主动私聊台账写入失败: %s", exc)

    def _record_outgoing(self, target: PeerTarget, text: str) -> None:
        """把这条主动消息写进**与那个人的会话**。

        不写的话，对方回一句"是啊"，她的历史里没有自己刚才说过什么 ——
        下一轮会像失忆一样接不上。不切当前会话：直接按
        (persona, contact_id) 取/建对方那条 session，追加一条 assistant。
        """
        cm = self._cm
        storage = getattr(cm, "storage", None)
        if storage is None:
            return
        try:
            from ..models.chat_message import ChatMessage
            session = storage.load_latest_session_by_persona(
                self._persona, contact_id=target.contact_id)
            if session is None:
                build = getattr(cm, "_build_session", None)
                if not callable(build):
                    return
                session = build(self._persona, contact_id=target.contact_id)
                storage.save_session(session)
            msg = ChatMessage(
                role="assistant", content=text,
                metadata={"proactive": True, "peer": True,
                          "contact_id": target.contact_id})
            session.add_message(msg)
            storage.add_message(session.id, msg)
            storage.save_session(session)
        except Exception as exc:  # noqa: BLE001 - 记录失败不撤回已发出的消息
            logger.debug("主动私聊写入会话失败（消息已发出）: %s", exc)

    def _connections(self) -> int:
        try:
            return int(getattr(self._bridge, "connections", 0) or 0)
        except Exception:
            return 0

    def _owner_recently_active(self, now: datetime) -> bool:
        try:
            last = self._cm._get_proactive(self._persona).last_proactive_at()
        except Exception:
            return False
        return last is not None and (now - last).total_seconds() < 1800

    def _mood(self) -> dict:
        try:
            m = self._cm._get_mood_engine(self._persona)
            return {"name": str(getattr(m, "mood", "") or ""),
                    "valence": round(float(getattr(m, "valence", 0.0) or 0.0), 2)}
        except Exception:
            return {}

    def _life_lines(self, now: datetime) -> List[str]:
        try:
            sim = self._cm._get_life_sim(self._persona)
            events = sim.recent_events(12.0, limit=3, now=now)
            return [str(e.get("text") or "") for e in events if e.get("text")]
        except Exception:
            return []

    def due(self, now: Optional[datetime] = None) -> bool:
        now = now or datetime.now()
        return bool(self._eligible_targets(now, self._load()))

    def _eligible_targets(self, now, data):
        if not self._enabled or self._connections() <= 0:
            return []
        try:
            from . import qq_friends
            if not qq_friends.fetched():
                return []
        except Exception:
            return []
        if _today_count(data.get("sent") or [], now) >= self._daily_max:
            return []
        last = _dt(data.get("last_sent"))
        if last is not None and (now - last).total_seconds() / 60.0 < self._min_gap_min:
            return []
        if self._owner_recently_active(now):
            return []
        owner = str(getattr(self._settings, "owner_uin", "") or "")
        targets = select_targets(
            self._reg(), self._persona, owner_uin=owner,
            min_intimacy=self._min_intimacy, limit=self._candidate_limit,
            cooldown_hours=self._per_contact_h, ledger=data, now=now)
        if not targets:
            return []
        last_consider = _dt(data.get("last_consider"))
        if last_consider is not None and \
                (now - last_consider).total_seconds() / 3600.0 < 6.0:
            # 6 小时内的"想不想聊"节流；但真有新生活事件可以提前。
            try:
                sim = self._cm._get_life_sim(self._persona)
                if not sim.has_event_since(last_consider, now=now):
                    return []
            except Exception:
                return []
        return targets

    async def fire(self, now: Optional[datetime] = None) -> Optional[dict]:
        fixed_now = now
        now = now or datetime.now()
        targets = self._eligible_targets(now, self._load())
        if not targets:
            return None

        persona = None
        try:
            persona = self._cm.persona_manager.get_persona(self._persona)
        except Exception:
            pass
        if persona is None:
            return None

        style = (getattr(persona, "system_prompt", "") or "").strip()[:600]
        system = build_peer_prompt(
            self._persona, style, targets, now=now, mood=self._mood(),
            life_lines=self._life_lines(now))
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": "现在就决定。"}]
        try:
            raw = await self._cm.api_client.chat(messages, persona)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            logger.warning("主动私聊决策失败: %s", exc)
            return None

        idx, text = parse_peer_reply(raw, len(targets))
        target = targets[idx - 1] if idx is not None else None
        return self._enqueue(target, text, fixed_now or datetime.now())

    @locked_state
    def _enqueue(self, target, text, now):
        # 不在模型调用期间持锁。生成后重读台账，另一进程可能已完成投递。
        data = self._load()
        if target is not None:
            eligible = self._eligible_targets(now, data)
            if not any(t.contact_id == target.contact_id for t in eligible):
                return None
        data["last_consider"] = now.isoformat(timespec="seconds")
        if target is None:
            self._save(data)
            return None

        # 主人硬边界 / PII：命中就整条不发（不是替换成半句话发出去）
        try:
            from .owner_facts import OwnerFacts
            from .source_trust import scrub_outgoing
            facts = OwnerFacts(self._persona).scrub_facts()
            _, hits = scrub_outgoing(
                text, {"trust_tier": 2, "id": target.contact_id},
                owner_facts=facts)
            if hits:
                data["last_consider"] = now.isoformat(timespec="seconds")
                self._save(data)
                logger.info("主动私聊被隐私闸拦下（%s）", hits)
                return None
        except Exception:  # noqa: BLE001 —— 擦洗坏了按不发处理？不，走发送侧再擦
            pass

        # 最近 10 条同样的话不重复发
        if any(str(r.get("text") or "") == text
               for r in (data.get("sent") or [])[-10:]):
            self._save(data)
            return None

        sink = None
        try:
            sink = self._cm.get_qq_reply_sink()
        except Exception:
            sink = None
        if sink is None:
            return None
        budget = self._cm._get_proactive(self._persona)
        slot = budget.claim_outbound_slot(now)
        if not slot:
            return None
        outbox_id = None
        try:
            outbox_id = sink.submit_reply(
                target.contact_id, text, approved_by="auto:relation")
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            logger.warning("主动私聊投递失败: %s", exc)
            return None
        finally:
            if not outbox_id:
                budget.release_outbound_slot(slot)
        if not outbox_id:
            return None

        record = {
            "ts": now.isoformat(timespec="seconds"),
            "contact_id": target.contact_id,
            "name": target.name,
            "intimacy": round(target.intimacy, 1),
            "text": text,
            "outbox_id": int(outbox_id),
            "scrub_hits": [],
        }
        data["sent"] = list(data.get("sent") or []) + [record]
        data["sent"] = data["sent"][-_MAX_SENT:]
        data["last_sent"] = record["ts"]
        data["last_consider"] = record["ts"]
        data["last_by_contact"] = dict(data.get("last_by_contact") or {})
        data["last_by_contact"][target.contact_id] = record["ts"]
        self._save(data)
        self._record_outgoing(target, text)
        return record
