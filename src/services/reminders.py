# -*- coding: utf-8 -*-
"""她记着主人托付的事 —— 到点提醒（2026-10-26）

为什么需要
----------
主人说「晚上六点提醒我吃饭」，此前的她听完就过去了：全仓没有 tool
calling，她的输出只被当文本看（情绪标记 / 表情包 / 语音标记），没有任何
一条路径把"一句话"变成"到点去做的一件事"。所以这不是 LLM 能力缺口，
是缺**一张表 + 一个到点判定 + 一个出口**。

三层，与 §D 愿望系统同一范式（不新造第二套结构化输出习惯）：

1. **认出来**：这一轮说完话，后台跑一次生成侧判定 —— 这句话里有没有
   托付一件到某个时间点要做的事（`build_intent_prompt` /
   `maybe_record`）。模块内没有"提醒/闹钟/到点"之类的关键词规则表
   （G-R2），判断全部在生成侧。
2. **存下来**：`data/reminders/<persona>.json`，原子写，
   状态机 `等待 → 发送中 → 已提醒`（失败回滚，与 outbox 同一口径）。
3. **到点说**：`due()` 给出到点的条目，`compose()` 用**她自己的口吻**
   说一句，`run_due()` 把这句话交给调用方的 `handle` 去投递 ——
   应用内气泡与 QQ 是同一个 handle 的两个出口（用户定调：两个都要）。

物理边界
--------
· 时间必须可解析、不是过去、且不超过 `_MAX_AHEAD_DAYS` 天（G-R1）。
  模型算出"1969 年"或"三年后"一律丢弃 —— 宁可这条没建成，也不在
  清单里塞一颗哑弹。
· 一条只发一次：`claim()` 用 O_EXCL 抢执行权（GUI 与 core 是两个进程，
  两边都拍钟），抢不到的一方**跳过而不是排队重试**。
· QQ 出口不在这里直发：`run_due` 只把话交给 `handle`，隐私闸
  （`scrub_outgoing`）与审核闸（outbox 的 `approved`）一层都不绕过（G-R4）。

开关 PURESIS_REMINDER（默认 1）。判定与话术生成都只在 API 提供商上跑
（与 fact_extractor / wishlist 同一条边界：本地队列串行会拖慢下一轮回复）。

测试：tests/test_reminders.py（假 api_client 钉全链 + 抢锁真调用）。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from ..utils.atomic_json import save_json_atomic

logger = logging.getLogger(__name__)

_CAP = 50                        # 清单滚动上限（条）
_MAX_NEW_PER_ROUND = 2           # 一次判定最多落几条
_WHAT_LEN = (1, 40)              # 事情本身的合理长度
_MAX_AHEAD_DAYS = 30             # 再远的"提醒"没有意义，多半是模型算错
_GRACE_SEC = 60                  # 允许略微过去（对话本身有延迟）
_CLAIM_TTL_SEC = 120             # 抢锁超过这么久还没释放 = 上一任已死
_MAX_TRIES = 3                   # 生成/投递连续失败几次后放弃这条
_MIN_MSG_LEN = 4                 # 更短的用户消息不值得跑一次判定（非语义判断）

_STAMP = "%Y-%m-%d %H:%M"
_WEEKDAY = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

# 抽取用的 system：**不扮演她**。
# 2026-10-26 真机实测（probe5/probe16/probe20）：写成「你是{人设名}。按……
# 判断」会让模型进入角色，把"主人已经托付过"当成对话里已经答完的事，
# 于是返回 []。抽取器文案 + 思考开（scene="extract"）在 10 种说法上 18/20，
# 而人格文案 + 关思考只有 4/20。
EXTRACT_SYSTEM = ("你是信息抽取器。严格按要求输出 JSON 数组，"
                  "不要扮演任何角色，不要输出任何其他内容。")

# 状态是**事实标记**，判断在生成侧（G-R2）
STATUS_WAITING = "等待"
STATUS_SENDING = "发送中"
STATUS_DONE = "已提醒"
STATUS_CANCELLED = "已取消"

_DIR: Optional[Path] = None      # 测试注入点

_UNSAFE = re.compile(r'[\\/:*?"<>|\s]+')


def _dir() -> Path:
    global _DIR
    if _DIR is None:
        from ..utils.path_utils import data_root
        _DIR = Path(data_root()) / "reminders"
    return _DIR


def _safe(name: str) -> str:
    """人设名 → 合法文件名（人设名是用户可改的，不能直接拼路径）。"""
    return _UNSAFE.sub("_", str(name or "persona")) or "persona"


def _path(persona: str) -> Path:
    return _dir() / f"{_safe(persona)}.json"


# ── 台账读写 ──────────────────────────────────────────────

def load(persona: str) -> List[Dict[str, Any]]:
    """读某人设的提醒台账（无文件 / 损坏 → 空表，绝不抛）。"""
    try:
        data = json.loads(_path(persona).read_text(encoding="utf-8"))
    except Exception:
        return []
    items = data.get("items")
    return items if isinstance(items, list) else []


def _save(persona: str, items: List[Dict[str, Any]]) -> bool:
    try:
        save_json_atomic(_path(persona),
                         {"schema": 1, "persona": persona, "items": items})
        return True
    except Exception as exc:  # noqa: BLE001 —— 台账失败不许拖任何主链
        logger.warning("reminders: 台账落盘失败（不影响聊天）: %s", exc)
        return False


def list_all() -> Dict[str, List[Dict[str, Any]]]:
    """所有人设的台账（GUI 要跨人设补显示"到点却没看见"的那些）。

    人设名以文件里写的为准，不信文件名 —— `_safe()` 会替换非法字符，
    从 stem 反推会得到变形后的名字。
    """
    out: Dict[str, List[Dict[str, Any]]] = {}
    try:
        files = sorted(_dir().glob("*.json"))
    except OSError:
        return out
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 —— 单个坏文件不连累其余人设
            continue
        items = data.get("items")
        if isinstance(items, list):
            out[str(data.get("persona") or path.stem)] = items
    return out


# ── 时间戳 ────────────────────────────────────────────────

def _parse_stamp(raw: Any) -> Optional[datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in (_STAMP, "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _stamp_at(raw: Any, now: datetime) -> Optional[datetime]:
    """模型给的 at → datetime。不可解析 / 已过去 / 太远 → None（G-R1）。"""
    at = _parse_stamp(raw)
    if at is None:
        return None
    if at < now - timedelta(seconds=_GRACE_SEC):
        return None
    if at > now + timedelta(days=_MAX_AHEAD_DAYS):
        return None
    return at


# ── 认出来：这句话里有没有托付（生成侧结构化输出）─────────────

def build_intent_prompt(persona_name: str, now: datetime, user_msg: str,
                        ai_msg: str, pending: List[Dict[str, Any]]) -> str:
    """判定「主人是不是托付了一件到点要做的事」。输出是 JSON 数组。"""
    if pending:
        lines = "\n".join(
            f'- id={r.get("id")}｜{r.get("at")}｜{r.get("what")}'
            for r in pending)
        existing = "\n你手上还没到点的提醒：\n" + lines
    else:
        existing = "\n你手上现在没有待提醒的事。"
    return (
        f"你是{persona_name}。现在是 {now.strftime(_STAMP)}"
        f"（{_WEEKDAY[now.weekday()]}）。\n"
        "下面是主人刚说的话，和你自己的回复。\n\n"
        f"主人: {user_msg[:400]}\n你: {ai_msg[:400]}\n"
        + existing
        + "\n\n判断主人这句话里有没有托付你一件**到某个时间点要去做**的事"
          "（提醒他、叫他、到点说一声，都算）。\n"
          "只输出一个 JSON 数组，不要输出任何其他内容。每项形如：\n"
          '{"action":"add","at":"YYYY-MM-DD HH:MM","what":"那件事"}\n'
          "要撤掉上面列表里某一条：\n"
          '{"action":"cancel","id":"上面列表里的 id"}\n'
          "一条都没有就输出 []。\n"
          "规则：\n"
          "- at 必须是**绝对时间**，格式 YYYY-MM-DD HH:MM，"
          "以刚才给你的「现在」为基准往后算\n"
          "- 主人没给明确时间（只说「记得提醒我」）就不要建 —— 你不替他编时间\n"
          "- what 只写那件事本身，短，20 字以内，"
          "不要写「提醒主人」这种前缀\n"
          "- 同一件事别建两条\n"
          f"- 一次最多 {_MAX_NEW_PER_ROUND} 条"
    )


def _json_objects(text: str) -> List[Any]:
    """剥 ``` 围栏 → 取首个 [ 到末个 ] 或首个 { 到末个 } → loads。认不出 → []。"""
    if not text:
        return []
    cleaned = re.sub(r"```[a-zA-Z]*", "", text)
    for opener, closer in (("[", "]"), ("{", "}")):
        start = cleaned.find(opener)
        end = cleaned.rfind(closer)
        if start < 0 or end <= start:
            continue
        try:
            data = json.loads(cleaned[start:end + 1])
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return [data]
    return []


def parse_intent(text: str, now: datetime,
                 pending: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """解析判定产出。

    add：at 必须过 G-R1 的时间校验，what 必须过长度校验；
    cancel：id 必须在这批待提醒里（不许撤一条模型想象出来的）。
    """
    valid_ids = {str(r.get("id") or "") for r in pending}
    out: List[Dict[str, Any]] = []
    for raw in _json_objects(text):
        if not isinstance(raw, dict):
            continue
        action = str(raw.get("action") or "add").strip().lower()
        if action == "cancel":
            rid = str(raw.get("id") or "").strip()
            if rid and rid in valid_ids:
                out.append({"action": "cancel", "id": rid})
            else:
                logger.info("reminders: 丢弃撤销不存在的 id「%s」", rid[:32])
            continue
        at = _stamp_at(raw.get("at"), now)
        if at is None:
            logger.info("reminders: 丢弃时间不可用的提醒「%s」", str(raw.get("at"))[:32])
            continue
        what = str(raw.get("what") or "").strip()
        if not (_WHAT_LEN[0] <= len(what) <= _WHAT_LEN[1]):
            continue
        out.append({"action": "add", "at": at, "what": what})
        if len(out) >= _MAX_NEW_PER_ROUND:
            break
    return out


def _trim(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """滚动截断：**等待中的一条都不裁**，只裁已办结里最老的。"""
    if len(items) <= _CAP:
        return items
    waiting = [r for r in items if r.get("status") == STATUS_WAITING]
    rest = [r for r in items if r.get("status") != STATUS_WAITING]
    room = max(0, _CAP - len(waiting))
    kept = waiting + (rest[-room:] if room else [])
    kept.sort(key=lambda r: str(r.get("at") or r.get("ts") or ""))
    return kept


def _new_entry(act: Dict[str, Any], now: datetime,
               user_msg: str, *, by: str = "",
               repeat: str = "", weekdays: Sequence[int] = ()) -> Dict[str, Any]:
    """建一条台账。

    `by` 是**创建者**（群聊里区分"谁让她记的"）。此前只有"提醒发给谁"
    （`owner_uin`）一个维度，进群之后谁都能让她给别人设提醒、也谁都能撤
    别人的 —— 这一列就是为了让撤销能问一句"这条是你建的吗"。

    `repeat` / `weekdays` 是周期提醒（2026-10-27 加）。空串 = 一次性，
    与旧数据完全兼容：老条目的 `repeat` 读出来是 None，走一次性分支。
    """
    entry: Dict[str, Any] = {
        "id": f"r-{now:%Y%m%d%H%M}-{uuid.uuid4().hex[:4]}",
        "at": act["at"].strftime(_STAMP),
        "what": act["what"],
        "said": str(user_msg or "")[:200],   # 主人的原话（出处）
        "ts": now.strftime(_STAMP),
        "status": STATUS_WAITING,
        "fired_at": "",
        "in_app_at": "",
        "tries": 0,
        "note": "",
    }
    if by:
        entry["by"] = str(by)
    if repeat:
        entry["repeat"] = str(repeat)
        entry["weekdays"] = [int(d) for d in weekdays if 1 <= int(d) <= 7]
    return entry


def find_duplicate(items: List[Dict[str, Any]], at, what: str):
    """同一人设下，同一时刻 + 同一事项的条目（创建侧去重）。

    2026-10-27 真机：同一条「六点提醒吃饭」被建了两条（随机 id 不同），
    第二天两条各响一次。台账是 per-persona 的，所以键不需要再带 persona。

    **已提醒的也算**：核心重启时后台会把旧消息重新抽取一遍，如果只查
    WAITING，一条已经响过的提醒会被当成新请求再建一次（12:24 又响的那条
    就是这么来的）。同一 at+what 说明是同一件托付，不能再建。
    """
    stamp = at.strftime(_STAMP) if isinstance(at, datetime) else str(at or "")
    target = str(what or "").strip()
    for r in items:
        if str(r.get("what") or "").strip() == target \
                and str(r.get("at") or "") == stamp:
            return r
    return None


def next_occurrence(at: datetime, repeat: str,
                    weekdays: Sequence[int] = ()) -> Optional[datetime]:
    """周期提醒的下一次时间。不认识的 repeat 返回 None（调用方按一次性收尾）。

    `weekly` 没给 weekdays 时退回"和这一次同一个星期几"—— 用户说"每周提醒我
    倒垃圾"，模型大概率不会补 weekdays，退回当天最贴近直觉。
    """
    kind = (repeat or "").strip().lower()
    if kind == "daily":
        return at + timedelta(days=1)
    if kind == "weekly":
        days = [int(d) for d in weekdays if 1 <= int(d) <= 7] or [at.isoweekday()]
        probe = at + timedelta(days=1)
        for _ in range(8):
            if probe.isoweekday() in days:
                return probe
            probe = probe + timedelta(days=1)
        return None
    if kind == "monthly":
        # 31 号在 2 月会溢出：夹到当月最后一天，而不是抛 ValueError
        year, month = (at.year + 1, 1) if at.month == 12 else (at.year, at.month + 1)
        day = min(at.day, _days_in_month(year, month))
        return at.replace(year=year, month=month, day=day)
    return None


def _days_in_month(year: int, month: int) -> int:
    if month == 2:
        leap = (year % 4 == 0 and year % 100 != 0) or year % 400 == 0
        return 29 if leap else 28
    return 30 if month in (4, 6, 9, 11) else 31


def _analyst(persona_manager, persona_name: str, system_prompt: str,
             temperature: float):
    """借一份她的人设做"以她视角"的判定（与 wishlist / fact_extractor 同款）。"""
    analyst = copy.copy(persona_manager.get_persona(persona_name))
    analyst.system_prompt = system_prompt
    analyst.temperature = temperature
    return analyst


async def maybe_record(api_client, persona_manager, persona_name: str,
                       user_msg: str, ai_msg: str,
                       now: Optional[datetime] = None) -> List[str]:
    """回复落库后的一次判定：主人这轮有没有托付 / 撤销什么。返回变动的 id。

    任何失败静默返回 []（判定坏了不许拖回复链路）。
    """
    try:
        text_in = str(user_msg or "").strip()
        if len(text_in) < _MIN_MSG_LEN:
            return []
        now = now or datetime.now()
        items = load(persona_name)
        pending = [r for r in items if r.get("status") == STATUS_WAITING]
        response = await api_client.chat(
            messages=[{"role": "user",
                       "content": build_intent_prompt(persona_name, now, text_in,
                                                      ai_msg, pending)}],
            persona=_analyst(persona_manager, persona_name,
                             EXTRACT_SYSTEM, 0.1),
            scene="extract",
        )
        acts = parse_intent(response or "", now, pending)
        if not acts:
            return []
        changed: List[str] = []
        for act in acts:
            if act["action"] == "add":
                old = find_duplicate(items, act["at"], act["what"])
                if old is not None:
                    logger.info("reminders: 跳过重复提醒「%s」@%s",
                                act["what"], old.get("at"))
                    continue
                items.append(_new_entry(act, now, text_in))
                changed.append(items[-1]["id"])
            else:
                for r in items:
                    if r.get("id") == act["id"] \
                            and r.get("status") == STATUS_WAITING:
                        r["status"] = STATUS_CANCELLED
                        r["note"] = "主人说不用了"
                        changed.append(r["id"])
        if not _save(persona_name, _trim(items)):
            return []
        logger.info("reminders: [%s] 台账变动 %d 条（%s）", persona_name,
                    len(changed), "、".join(changed[:4]))
        return changed
    except Exception:  # noqa: BLE001 —— 判定坏了不许拖 core / GUI
        return []


# ── 到点判定 ──────────────────────────────────────────────

def due(persona: str, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """到点、还没说过的那些（按时间顺序）。

    纯时间条件，不含任何判断 —— 该不该提醒是主人当时托付的，
    到点这件事本身没有商量余地。
    """
    now = now or datetime.now()
    out = []
    for r in load(persona):
        if r.get("status") != STATUS_WAITING:
            continue
        at = _parse_stamp(r.get("at"))
        if at is None or at > now:
            continue
        out.append(r)
    out.sort(key=lambda r: str(r.get("at") or ""))
    return out


def due_all(now: Optional[datetime] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """跨人设的到点清单（GUI 侧一次拍钟要能看到所有人的）。"""
    now = now or datetime.now()
    out: List[Tuple[str, Dict[str, Any]]] = []
    for persona in list_all():
        for r in due(persona, now):
            out.append((persona, r))
    out.sort(key=lambda item: str((item[1] or {}).get("at") or ""))
    return out


# ── 抢执行权（两个进程都会拍钟，一条只能发一次）──────────────

def _claim_path(persona: str, rid: str) -> Path:
    return _dir() / f".claim-{_safe(persona)}-{_safe(rid)}"


def claim(persona: str, rid: str, now: Optional[datetime] = None) -> bool:
    """抢到这条的执行权才算数。

    用 O_EXCL 建锁文件（与 `single_instance` 同一手法）：两个进程同时
    到点，只有一个能成功 create。抢不到就**跳过**——下一次拍钟它会
    再被 `due()` 选中，不需要在这里排队重试。
    """
    if not rid:
        return False
    path = _claim_path(persona, rid)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
    except FileExistsError:
        # 上一任执行者崩了会留下锁：超过 TTL 视为陈旧，删掉重抢一次。
        try:
            if time.time() - path.stat().st_mtime > _CLAIM_TTL_SEC:
                path.unlink(missing_ok=True)
                return claim(persona, rid, now)
        except OSError:
            pass
        return False
    except OSError as exc:  # noqa: BLE001
        logger.warning("reminders: 抢执行权失败: %s", exc)
        return False
    try:
        os.write(fd, str(os.getpid()).encode())
    finally:
        os.close(fd)

    # 锁到手再把台账标成"发送中"——顺序反了会出现"标了发送中却没抢到锁"，
    # 那条从此既不在 waiting 也不在 done，等于静默丢失。
    items = load(persona)
    for r in items:
        if r.get("id") == rid:
            r["status"] = STATUS_SENDING
            _save(persona, items)
            return True
    release(persona, rid)
    return False


def release(persona: str, rid: str) -> None:
    try:
        _claim_path(persona, rid).unlink(missing_ok=True)
    except OSError:
        pass


def finish(persona: str, rid: str, ok: bool = True,
           now: Optional[datetime] = None, text: str = "") -> bool:
    """收尾：成功 → 已提醒；失败 → 回等待（连续 `_MAX_TRIES` 次后放弃）。

    `text` 是这一刻她说的那句话，落进台账 —— **应用内出口要读它**：
    QQ 由 core 发走，桌面端没开着的时候没人看见，下次开窗补显示时
    得能说出同一句，而不是只能复述"吃饭"两个字。
    """
    items = load(persona)
    hit = False
    for r in items:
        if r.get("id") != rid:
            continue
        if ok:
            nxt = None
            if r.get("repeat"):
                nxt = next_occurrence(_parse_stamp(r.get("at")) or datetime.now(),
                                      str(r.get("repeat") or ""),
                                      r.get("weekdays") or ())
            if nxt is not None:
                # 周期条目**不落 DONE**：它还要再响。但这次的 fired_at 要留，
                # 应用内出口靠它知道"这条说过一回了、还没让主人看见"。
                r["at"] = nxt.strftime(_STAMP)
                r["fired_at"] = (now or datetime.now()).strftime(_STAMP)
                r["in_app_at"] = ""
                if text:
                    r["text"] = str(text)[:200]
            else:
                r["status"] = STATUS_DONE
                r["fired_at"] = (now or datetime.now()).strftime(_STAMP)
                if text:
                    r["text"] = str(text)[:200]
        else:
            tries = int(r.get("tries") or 0) + 1
            r["tries"] = tries
            r["status"] = (STATUS_WAITING if tries < _MAX_TRIES
                           else STATUS_CANCELLED)
            if r["status"] == STATUS_CANCELLED:
                r["note"] = f"连续 {tries} 次没送出去"
        hit = True
        break
    if hit:
        _save(persona, items)
    release(persona, rid)
    return hit


def mark_in_app(persona: str, rid: str,
                now: Optional[datetime] = None) -> bool:
    """应用内已经显示过了（每次提醒只补显示一次）。"""
    items = load(persona)
    for r in items:
        if r.get("id") == rid and not r.get("in_app_at"):
            r["in_app_at"] = (now or datetime.now()).strftime(_STAMP)
            return _save(persona, items)
    return False


def pending_in_app() -> List[Tuple[str, Dict[str, Any]]]:
    """说过、但用户还没在桌面端看见的那些（GUI 打开时补显示）。

    这是"应用内出口"的兜底：QQ 那句由执行方发走了，桌面端没开着就没人
    看见 —— 下次打开时它在聊天里出现，而不是永远消失。
    """
    out: List[Tuple[str, Dict[str, Any]]] = []
    for persona, items in list_all().items():
        for r in items:
            # 一次性提醒落 DONE；周期提醒响完仍留在 WAITING（它还要再响），
            # 靠 fired_at 有值 + in_app_at 为空来认"说过但没让主人看见"。
            fired = bool(r.get("fired_at"))
            if fired and not r.get("in_app_at"):
                out.append((persona, r))
    out.sort(key=lambda item: str((item[1] or {}).get("fired_at") or ""))
    return out


# ── 到点说一句（她自己的口吻）──────────────────────────────

def build_speak_prompt(entry: Dict[str, Any], now: datetime) -> str:
    """给她事实，不给她台词（2026-10-27 去脚本化）。

    原版直接写「时间到了」，却不给原定时间 —— 17 小时迟到的提醒也会被说成
    「到点了」。现在只给：原定几点、现在几点、迟到多久、主人原话；
    怎么说、要不要道歉/问改期，由她自己决定。
    """
    what = str(entry.get("what") or "")
    at = _parse_stamp(entry.get("at")) or now
    late_s = max(0.0, (now - at).total_seconds())
    lines = [
        f"（现在是 {now.strftime(_STAMP)}。你之前答应主人："
        f"{at.strftime(_STAMP)} 提醒他「{what}」。）",
    ]
    if late_s >= 60:
        minutes = int(late_s // 60)
        if minutes >= 60:
            lines.append(f"这条已经迟到约 {minutes / 60:.1f} 小时。")
        else:
            lines.append(f"这条已经迟到约 {minutes} 分钟。")
    else:
        lines.append("现在正好到点。")
    said = str(entry.get("said") or "").strip()
    if said:
        lines.append(f"主人当时的原话：「{said[:120]}」")
    lines.append(
        "你想怎么跟他说，由你决定：可以解释、可以道歉、可以问他还要不要/"
        "要不要改期，也可以只说重点。不要编造系统没有告诉你原因 —— "
        "不知道原因就说你忘了/刚看到。不要假装时间没迟到，也不要写成系统播报。"
    )
    return "\n".join(lines)


def _fallback_line(what: str) -> str:
    """生成失败时的兜底：只陈述事项，不谎称「到点了」。"""
    return f"{what}。" if what else "……。"


async def compose(api_client, persona_manager, persona_name: str,
                  entry: Dict[str, Any],
                  now: Optional[datetime] = None) -> Optional[str]:
    """让她自己说这句话。失败 → None（由调用方走兜底）。

    这里**保持 compact**（思考关、200 token）：它是"她开口"，要她的人格与
    口吻，不是抽取；且失败有 `_fallback_line` 兜底，不会静默失联。
    """
    try:
        now = now or datetime.now()
        response = await api_client.chat(
            messages=[{"role": "user",
                       "content": build_speak_prompt(entry, now)}],
            persona=persona_manager.get_persona(persona_name),
            scene="compact",
        )
        text = (response or "").strip()
        return text[:200] if text else None
    except Exception:  # noqa: BLE001
        return None


async def run_due(api_client, persona_manager, persona_name: str,
                  handle: Callable[[Dict[str, Any], str], None],
                  now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """到点的各说一句，把 (条目, 话) 交给 `handle` 投递。

    `handle(entry, text)` 是同步回调，两个出口由调用方决定：
    core 只投 QQ，GUI 投 QQ + 应用内气泡。**凭 claim 抢到的执行方投**，
    所以两个进程同时拍钟也只发一次。
    """
    now = now or datetime.now()
    done: List[Dict[str, Any]] = []
    for entry in due(persona_name, now):
        rid = str(entry.get("id") or "")
        if not claim(persona_name, rid, now):
            continue
        try:
            text = await compose(api_client, persona_manager, persona_name,
                                 entry, now)
            if not text:
                text = _fallback_line(str(entry.get("what") or ""))
            handle(dict(entry), text)
        except Exception as exc:  # noqa: BLE001 —— 一条失败不拖其余
            logger.warning("reminders: [%s] 到点投递失败: %s", persona_name, exc)
            finish(persona_name, rid, ok=False, now=now)
            continue
        finish(persona_name, rid, ok=True, now=now, text=str(text))
        done.append(dict(entry))
        logger.info("reminders: [%s] 提醒送达「%s」", persona_name,
                    entry.get("what"))
    return done
