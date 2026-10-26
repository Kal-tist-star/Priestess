# -*- coding: utf-8 -*-
"""她想要的东西（设计稿 §D）—— 自己逛、自己看中、只动嘴。

为什么需要
----------
「她想要东西」如果做成"关键词命中就弹一句我想要"，那是一条规则在说话，
不是她。这里每一次判断都是一次**以她的眼光**的生成：

1. **看中**：摄入素材（批次 6a）过一道结构化输出——她看到这个会想要吗。
   判断里出现的东西必须在原素材里找得到出处，编的条目直接丢弃（G-W1）。
2. **开口**：清单里最想要的一件作为**事实**交给主动消息的生成——问不问、
   怎么开口、拐不拐弯，她自己定（G-W3，仍需过 ProactiveSystem 全部护栏）。
3. **记仇与兑现**：对话里出现对这件东西的答复时，同样走生成侧结构化输出
   翻转状态——被拒她记得，买到她开心（G-W2，模块内没有关键词规则表）。

物理边界（G-W4）：她的能力止步于文本。本模块不 import 任何网络/支付/购物
依赖，拓扑断言钉死。

开关：PURESIS_WISHLIST（默认 1）。判定点在调用方（core_host 摄入后、
post_reply_fanout 回复后），本模块自己不做节流决定。

测试：tests/test_wishlist.py（假 api_client 钉全链）。
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import save_json_atomic

logger = logging.getLogger(__name__)

_CAP = 50                       # 清单滚动上限（条）
_MAX_NEW_PER_ROUND = 2          # 一轮摄入最多看中几件（防"什么都想要"）
_ITEM_LEN = (2, 40)             # 东西名的合理长度
_FLIP_WINDOW_HOURS = 72.0       # 她开口问过之后多久内还算"在等答复"

# 状态是**事实标记**，不是判断逻辑——判断在生成侧（见 G-W2）
STATUS_WANTED = "想要"
STATUS_REFUSED = "被拒"
STATUS_BOUGHT = "买到了"

_DIR: Optional[Path] = None     # 测试注入点

# 客观抽取用的 system：**不扮演她**。
# 「看中」是主观判断，配她的人格 system；而「答复里有没有提到这件事」是
# 客观抽取 —— 用「你是{人设名}」会让模型进角色、把话当已答完，返回 []。
# 2026-10-26 真机实测（probe7 段 C）：同一 prompt 用角色 system 3 次只 1 次命中，
# 换抽取器 system 3/3。
EXTRACT_SYSTEM = ("你是信息抽取器。严格按要求输出 JSON 数组，"
                  "不要扮演任何角色，不要输出任何其他内容。")


def _dir() -> Path:
    global _DIR
    if _DIR is None:
        from ..utils.path_utils import data_root
        _DIR = Path(data_root()) / "memories"
    return _DIR


def _path(persona: str) -> Path:
    return _dir() / f"{persona}_wishlist.json"


# ── 清单读写 ──────────────────────────────────────────────

def load_wishes(persona: str) -> List[Dict[str, Any]]:
    """读某人设的愿望清单（无文件/损坏 → 空表，绝不抛）。"""
    try:
        data = json.loads(_path(persona).read_text(encoding="utf-8"))
        items = data.get("items") or []
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _save(persona: str, items: List[Dict[str, Any]]) -> bool:
    try:
        save_json_atomic(_path(persona), {"schema": 1, "items": items})
        return True
    except Exception as exc:  # noqa: BLE001 —— 台账失败不许拖任何主链
        logger.warning("wishlist: 清单落盘失败（不影响聊天）: %s", exc)
        return False


def top_wish(persona: str) -> Optional[Dict[str, Any]]:
    """清单里她**最想要**的一件（只在"想要"状态里选）。

    排序口径：craving 高者优先；一样想要就取更新的（更贴近现在的心情）。
    没有 → None（调用方据此零开销）。
    """
    wanted = [w for w in load_wishes(persona)
              if w.get("status") == STATUS_WANTED]
    if not wanted:
        return None
    return max(wanted, key=lambda w: (float(w.get("craving") or 0.0), w.get("ts") or ""))


def mark_asked(persona: str, wish_id: str,
               now: Optional[datetime] = None) -> bool:
    """叫她开口的那一刻记账——之后 `maybe_flip_on_reply` 才知道在等谁的回答。

    纯时间戳，不含任何判断。找不到 id → False。
    """
    items = load_wishes(persona)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
    for w in items:
        if w.get("id") == wish_id:
            w["asked_at"] = stamp
            return _save(persona, items)
    return False


# ── 看中：摄入素材 → 她要不要（生成侧结构化输出）────────────

def build_judge_prompt(persona_name: str, items: List[Dict[str, Any]]) -> str:
    """以她的眼光看今天刷到的东西。结构化输出，不做规则匹配。"""
    lines = []
    for it in items:
        title = str(it.get("title") or "")
        summary = str(it.get("summary") or "")
        src = str(it.get("source") or "bilibili")
        lines.append(f"- [{src}] {title}" + (f"：{summary}" if summary else ""))
    return (
        f"你是{persona_name}。下面是你今天刷到的东西。用你自己的眼光看一遍："
        "有没有哪一条让你心里一动，「这个我想要」？\n"
        "只输出一个 JSON 数组，每项形如：\n"
        '{"from": "那条内容的标题原文", "item": "你想要的东西", '
        '"why": "一句心里话", "craving": 0.0到1.0}\n'
        f"最多 {_MAX_NEW_PER_ROUND} 条；一条都不动心就输出 []。不要输出其他内容。\n"
        "规则：\n"
        "- from 必须是下面列表里某一行的标题**原文**，不许自己编一条没出现过的东西\n"
        "- item 只写东西本身，不要写「我想买」「求求了」这种句子\n"
        "- why 是你自己的心里话，短一句\n"
        "- craving 是你有多想要。看到自己的周边、吃的、可爱的东西，"
        "分量自然重一些——但这是你的感觉，不是给你的公式\n\n"
        "你今天刷到的：\n" + "\n".join(lines)
    )


def _json_array(text: str) -> list:
    """剥 ``` 围栏 → 取首个 [ 到末个 ] → loads。认不出 → []。"""
    if not text:
        return []
    cleaned = re.sub(r"```[a-zA-Z]*", "", text)
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        arr = json.loads(cleaned[start:end + 1])
    except Exception:
        return []
    return arr if isinstance(arr, list) else []


def parse_judgments(text: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """解析「她想要吗」的产出，**出处必须能在素材里对上**（G-W1）。

    出处对不上的条目一律丢弃——宁可这轮没看中，也不让清单里出现编的东西。
    出处相关的字段（source/url/ts）全部从原素材复制，不采信模型的版本。
    """
    by_title: Dict[str, Dict[str, Any]] = {}
    for it in items:
        title = str(it.get("title") or "").strip()
        if title and title not in by_title:
            by_title[title] = it

    out: List[Dict[str, Any]] = []
    for raw in _json_array(text):
        if not isinstance(raw, dict):
            continue
        from_title = str(raw.get("from") or raw.get("from_title")
                         or raw.get("source_title") or "").strip()
        origin = by_title.get(from_title)
        if origin is None:
            logger.info("wishlist: 丢弃无出处的看中条目「%s」", from_title[:40])
            continue
        item = str(raw.get("item") or "").strip()
        if not (_ITEM_LEN[0] <= len(item) <= _ITEM_LEN[1]):
            continue
        try:
            craving = float(raw.get("craving", 0.5))
        except (TypeError, ValueError):
            craving = 0.5
        out.append({
            "item": item,
            "why": str(raw.get("why") or "").strip()[:60],
            "craving": min(1.0, max(0.0, craving)),
            "source": str(origin.get("source") or "bilibili"),
            "from_title": from_title,
            "from_url": str(origin.get("url") or ""),
            "seen_at": str(origin.get("ts") or ""),
        })
    out.sort(key=lambda x: -x["craving"])
    return out[:_MAX_NEW_PER_ROUND]


def _new_entry(judged: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    return {
        "id": f"w-{now:%Y%m%d%H%M}-{uuid.uuid4().hex[:4]}",
        "item": judged["item"],
        "why": judged.get("why", ""),
        "craving": judged.get("craving", 0.5),
        "source": judged.get("source", ""),
        "from_title": judged["from_title"],
        "from_url": judged.get("from_url", ""),
        "seen_at": judged.get("seen_at", ""),
        "ts": now.strftime("%Y-%m-%d %H:%M"),
        "status": STATUS_WANTED,
        "asked_at": "",
        "note": "",
    }


def _analyst(persona_manager, persona_name: str, system_prompt: str,
             temperature: float):
    """借一份她的人设做"以她视角"的生成（与 fact_extractor 同款手法）。"""
    analyst = copy.copy(persona_manager.get_persona(persona_name))
    analyst.system_prompt = system_prompt
    analyst.temperature = temperature
    return analyst


async def judge_intake(api_client, persona_manager, persona_name: str,
                       items: List[Dict[str, Any]],
                       now: Optional[datetime] = None) -> int:
    """把刚摄入的一条条内容过她的眼光，看中的进清单。返回新增条数。

    同一条内容（按标题）进过清单就不再问第二遍——她已经看过了，
    再问一次只会让同一样东西占满清单。任何失败静默返回 0。
    """
    if not items:
        return 0
    try:
        existing = load_wishes(persona_name)
        seen_titles = {str(w.get("from_title") or "") for w in existing}
        fresh = [it for it in items
                 if str(it.get("title") or "").strip() not in seen_titles]
        if not fresh:
            return 0
        response = await api_client.chat(
            messages=[{"role": "user",
                       "content": build_judge_prompt(persona_name, fresh)}],
            persona=_analyst(persona_manager, persona_name,
                             f"你是{persona_name}。按用户消息里的要求判断，"
                             "只输出 JSON 数组，不输出任何其他内容。",
                             0.7),
            scene="extract",
        )
        judged = parse_judgments(response or "", fresh)
        if not judged:
            return 0
        stamp = now or datetime.now()
        entries = existing + [_new_entry(j, stamp) for j in judged]
        if len(entries) > _CAP:
            entries = entries[-_CAP:]
        if not _save(persona_name, entries):
            return 0
        logger.info("wishlist: [%s] 看中 %d 件（%s）", persona_name, len(judged),
                    "、".join(j["item"] for j in judged))
        return len(judged)
    except Exception:  # noqa: BLE001 —— 欲望判断坏了不许拖 core
        return 0


# ── 记仇与兑现：对话里的答复 → 状态翻转（也是生成侧）─────────

def build_flip_prompt(persona_name: str, user_msg: str, ai_msg: str,
                      wishes: List[Dict[str, Any]]) -> str:
    lines = [f'- id={w.get("id")}｜{w.get("item")}（出处：{w.get("from_title")}）'
             for w in wishes]
    return (
        f"你是{persona_name}。你之前跟主人提过想要下面这些：\n"
        + "\n".join(lines)
        + "\n\n下面是刚才这段话：\n"
        + f"主人: {user_msg[:400]}\n你: {ai_msg[:400]}\n\n"
        "判断主人这次的回答有没有在**答复**上面某一件东西。只输出一个 JSON 数组，"
        '每项形如 {"id": "那件的 id", "reply": "被拒" 或 "买到了"}。\n'
        "没提到任何一件就输出 []。不要输出其他内容。\n"
        "规则：\n"
        "- 只有明确拒绝（不买、别想了、太贵了）才算「被拒」\n"
        "- 只有明确已买/要给你买才算「买到了」\n"
        "- 含糊、岔开话题、根本没提，都不算答复 —— 别替主人编决定"
    )


def parse_flip(text: str, wishes: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """解析答复判定。id 必须在这批愿望里，reply 只认两个状态值。"""
    valid = {str(w.get("id")): w for w in wishes}
    out: List[Dict[str, str]] = []
    for raw in _json_array(text):
        if not isinstance(raw, dict):
            continue
        wish_id = str(raw.get("id") or "").strip()
        if wish_id not in valid:
            continue
        reply = str(raw.get("reply") or "").strip()
        if reply == STATUS_REFUSED:
            out.append({"id": wish_id, "status": STATUS_REFUSED})
        elif reply == STATUS_BOUGHT:
            out.append({"id": wish_id, "status": STATUS_BOUGHT})
    return out


def _awaiting(wishes: List[Dict[str, Any]], now: datetime) -> List[Dict[str, Any]]:
    """她开口问过、还在等答复的那些（纯时间条件，不含任何措辞判断）。

    这个窗口是本模块省钱的唯一理由：没开口求过的时候，这条判定链路
    一次 LLM 都不该跑。
    """
    out = []
    for w in wishes:
        if w.get("status") != STATUS_WANTED:
            continue
        asked = str(w.get("asked_at") or "")
        if not asked:
            continue
        try:
            at = datetime.strptime(asked, "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        if (now - at).total_seconds() / 3600.0 <= _FLIP_WINDOW_HOURS:
            out.append(w)
    return out


async def maybe_flip_on_reply(api_client, persona_manager, persona_name: str,
                              user_msg: str, ai_msg: str,
                              now: Optional[datetime] = None) -> List[str]:
    """回复后的一次判定：她求过的东西，主人这次是不是答复了。返回翻转的 id。"""
    try:
        wishes = load_wishes(persona_name)
        pending = _awaiting(wishes, now or datetime.now())
        if not pending:
            return []
        response = await api_client.chat(
            messages=[{"role": "user",
                       "content": build_flip_prompt(persona_name, user_msg,
                                                    ai_msg, pending)}],
            persona=_analyst(persona_manager, persona_name,
                             EXTRACT_SYSTEM, 0.1),
            scene="extract",
        )
        flips = parse_flip(response or "", pending)
        if not flips:
            return []
        by_id = {f["id"]: f["status"] for f in flips}
        touched = []
        for w in wishes:
            new_status = by_id.get(str(w.get("id")))
            if new_status is None:
                continue
            w["status"] = new_status
            w["note"] = str(user_msg or "").strip()[:60]
            touched.append(w["id"])
        if touched:
            _save(persona_name, wishes)
            logger.info("wishlist: [%s] %d 件愿望状态翻转（%s）",
                        persona_name, len(touched),
                        "、".join(f"{by_id[i]}" for i in touched))
        return touched
    except Exception:  # noqa: BLE001
        return []
