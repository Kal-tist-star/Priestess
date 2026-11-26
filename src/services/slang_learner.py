# -*- coding: utf-8 -*-
"""黑话学习器 —— 群里的网络用语她自己弄懂（2026-10-28）

为什么有这一件：群聊的黑话/梗她接不住——注入的记忆里没有，检索也搜不到
「昨天才诞生的梗」。逆向 qq-bridge 的 slang-learner 后用户拍板要这一件。

**落法上刻意不建词表**：学到的每一条都是一条普通记忆（keywords 里带词，
FTS 能召回），检索/注入/她自己的 search_memory 全走既有链路——再造一张
slang 表就是第二套真相，跟当初否掉独立 KB 是同一个理由。

节奏（LLM 成本是有意的边界，照 qq-bridge 的 caps 折算）：
  · 每 2 小时一拍（core 专拍钟 `slang_tick`），每拍最多看 1 个群、学 2 个词；
  · 该群自上次看过之后新增消息 ≥5 条才值得跑一次判定；
  · 判定（抽候选）与查证（释义）都是客观任务：extract 场景 + 剥离人格
    （教训：写成「你是她」会让模型进角色，把客观判定带偏——见
    test_extract_scene_keeps_thinking_on 那一批）；
  · 搜索失败 / 释义判不准 → 放弃这个词。宁缺勿滥，不把胡猜写进记忆。

水位（watermark）：每 (人设, 群) 记"看到第几条消息"。会话比水位还短
（被删过/重置过）就归零并跳过本轮——宁可重看，不重学。
"""

from __future__ import annotations

import copy
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 客观抽取共用的 system（与 reminders/wishlist 同款口径：剥人格、只出 JSON）
EXTRACT_SYSTEM = ("你是信息抽取器。严格按要求输出 JSON 数组，"
                  "不要扮演任何角色。")

_MIN_NEW_MESSAGES = 5      # 群里新增多少条才值得跑一次判定
_SCAN_WINDOW = 60          # 每次判定最多喂最近多少条
_MAX_TERMS_PER_RUN = 2     # 一拍最多学几个词
_MAX_GROUPS_PER_RUN = 1    # 一拍最多看几个群（成本闸）
_TERM_LEN = (1, 12)        # 词本身的合理长度
_MEANING_LEN = (4, 120)    # 释义的合理长度

# 状态文件（水位）跟随提醒的落点纪律：data/ 下、per-persona 一份
_DIR: Optional[Path] = None


def _dir() -> Path:
    global _DIR
    if _DIR is None:
        from ..utils.path_utils import data_root
        _DIR = Path(data_root()) / "slang"
    return _DIR


def _safe(name: str) -> str:
    return re.sub(r"[^\w\-]", "_", str(name or ""))[:40]


def _state_path(persona: str) -> Path:
    return _dir() / f"{_safe(persona)}.json"


def load_state(persona: str) -> Dict[str, Any]:
    from ..utils.atomic_json import load_json_or
    return load_json_or(str(_state_path(persona)), {}) or {}


def save_state(persona: str, state: Dict[str, Any]) -> bool:
    from ..utils.atomic_json import save_json_atomic
    try:
        save_json_atomic(str(_state_path(persona)), state)
        return True
    except Exception as exc:  # noqa: BLE001 —— 水位存不下下轮重看，不炸
        logger.warning("slang 水位落盘失败: %s", exc)
        return False


def _group_sessions(storage, persona: str) -> List[Tuple[str, str]]:
    """该人设的全部群会话 (contact_id, session_id)，最近更新的在前。

    直接查 sessions 表：`load_latest_session_by_persona` 只给一个，这里要全部。
    metadata 里的 contact_id 用 json1 取（与 load_latest_session_by_persona
    同一把尺子，不用 LIKE——'%qq:123%' 会把 qq:1234 也匹配进来）。
    """
    out: List[Tuple[str, str]] = []
    try:
        with storage._get_connection() as conn:
            rows = conn.execute("""
                SELECT s.id, json_extract(s.metadata, '$.contact_id') AS cid
                FROM sessions s
                WHERE s.persona_id = ?
                  AND json_extract(s.metadata, '$.contact_id') LIKE 'qq:group:%'
                ORDER BY s.updated_at DESC LIMIT 40
            """, (persona,)).fetchall()
        for r in rows:
            cid = str(r["cid"] or "")
            if cid:
                out.append((cid, str(r["id"])))
    except Exception as exc:  # noqa: BLE001 —— 列不出群就这轮不学
        logger.debug("slang 列群会话失败: %s", exc)
    return out


def _candidates_prompt(messages: List[str]) -> str:
    lines = "\n".join(f"- {m[:120]}" for m in messages[-_SCAN_WINDOW:])
    return (
        "下面是一段群聊记录。找出其中**网络用语 / 黑话 / 梗**——"
        "判断标准：一个普通读者未必懂它在这里的意思（比如新出的缩写、谐音、"
        "圈内梗）。已经很好懂的日常用语不算。\n"
        f"最多挑 3 个，按「最值得弄懂」排序。没有就输出 []。\n"
        '输出格式：[{"term": "词", "example": "含这个词的原句片段"}]\n\n'
        f"群聊记录：\n{lines}"
    )


def _judge_prompt(term: str, example: str, search_text: str) -> str:
    return (
        f"「{term}」在中文网络语境里是什么意思？它在群聊里的用法是："
        f"「{example[:80]}」。\n\n"
        f"搜索到的资料：\n{search_text[:1200]}\n\n"
        "根据资料给出这个词在这个语境里的释义，一到两句话，说人话。"
        "资料对不上或没有把握就只输出 UNKNOWN，不要猜。\n\n"
        # 2026-11-02：只存释义，她就只是「知道」这个词，不会「用」——记忆里躺着
        # 一条词典，说出口的还是通用表达。要的是能直接搬到嘴边的句子，所以让
        # 释义和用法一起回来，按固定两行输出（解析在 _split_verdict 里，容错）。
        "另外造一句她能直接说出口的话：不超过 15 个字，像群里顺口接的一句，"
        "别解释这个词本身，别写成例句展示。\n"
        "严格按两行输出：\n"
        "释义：<一句话释义>\n"
        "例句：<一句她能说的话>"
    )


def _split_verdict(text: str) -> Tuple[str, str]:
    """把判定输出拆成（释义，用法例句）。

    模型不一定守格式，所以退路是「整段当释义、例句留空」—— 空例句只是回到
    改动前的效果，不能让它变成学不到词。
    """
    raw = str(text or "").strip()
    meaning, sample = raw, ""
    m = re.search(r"释义[：:]\s*(.+)", raw)
    if m:
        meaning = m.group(1).strip()
    s = re.search(r"例句[：:]\s*(.+)", raw)
    if s:
        sample = s.group(1).strip().strip("「」\"'")
    return meaning, sample



def _parse_json_array(text: str) -> List[Dict[str, Any]]:
    """从模型输出里抠 JSON 数组（容忍 ```json 包裹与前后废话）。"""
    if not text:
        return []
    m = re.search(r"\[.*\]", str(text), re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _analyst(persona_manager, persona_name: str):
    """借一份她的人设跑客观抽取（与 reminders._analyst 同款）。"""
    analyst = copy.copy(persona_manager.get_persona(persona_name))
    analyst.system_prompt = EXTRACT_SYSTEM
    analyst.temperature = 0.1
    return analyst


def _already_known(storage, persona: str, term: str) -> bool:
    try:
        hits = storage.search_memories(persona, [term], limit=1)
        return bool(hits)
    except Exception:  # noqa: BLE001 —— 查不了就当不知道，重复学一条无害
        return False


async def learn_due(chat_manager, persona_name: str,
                    now: Optional[datetime] = None) -> List[str]:
    """到点学一轮。返回学到的词（空 = 这轮没学到东西）。

    任何一步失败都静默跳过——学习是锦上添花，绝不能拖 QQ 主链路。
    """
    cm = chat_manager
    storage = getattr(cm, "storage", None)
    if storage is None or getattr(cm, "api_client", None) is None \
            or getattr(cm, "persona_manager", None) is None:
        return []
    now = now or datetime.now()
    state = load_state(persona_name)
    watermarks: Dict[str, int] = dict(state.get("watermarks") or {})
    learned: List[str] = []
    touched = False

    for contact_id, session_id in _group_sessions(
            storage, persona_name)[:_MAX_GROUPS_PER_RUN]:
        session = storage.load_session(session_id)
        if session is None:
            continue
        total = len(session.messages)
        wm = int(watermarks.get(contact_id, 0))
        if total < wm:            # 会话被删过/重置过：归零重看，但本轮先跳过
            watermarks[contact_id] = 0
            touched = True
            continue
        fresh = session.messages[wm:]
        texts = [str(m.content or "").strip() for m in fresh
                 if m.role == "user" and len(str(m.content or "").strip()) >= 2]
        if len(texts) < _MIN_NEW_MESSAGES:
            continue

        try:
            resp = await cm.api_client.chat(
                messages=[{"role": "user",
                           "content": _candidates_prompt(texts)}],
                persona=_analyst(cm.persona_manager, persona_name),
                scene="extract",
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("slang 候选判定失败: %s", exc)
            continue
        cands = []
        for item in _parse_json_array(resp or ""):
            if not isinstance(item, dict):
                continue
            term = str(item.get("term") or "").strip()
            example = str(item.get("example") or "").strip()
            if _TERM_LEN[0] <= len(term) <= _TERM_LEN[1]:
                cands.append((term, example))

        for term, example in cands[:_MAX_TERMS_PER_RUN]:
            if term in learned or _already_known(storage, persona_name, term):
                continue
            try:
                from ..tools.builtin_web import search_web
                hits, _note = await search_web(f"{term} 网络用语 什么意思")
            except Exception:  # noqa: BLE001
                hits = []
            if not hits:
                continue
            search_text = "\n".join(
                f"{h.get('title', '')}：{h.get('snippet', '')}"
                for h in hits[:4])
            try:
                verdict = await cm.api_client.chat(
                    messages=[{"role": "user",
                               "content": _judge_prompt(term, example,
                                                        search_text)}],
                    persona=_analyst(cm.persona_manager, persona_name),
                    scene="extract",
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("slang 释义判定失败: %s", exc)
                continue
            raw = str(verdict or "").strip()
            if "UNKNOWN" in raw[:20]:
                continue
            meaning, sample = _split_verdict(raw)
            if not (_MEANING_LEN[0] <= len(meaning) <= _MEANING_LEN[1]):
                continue
            from ..services.keyword_extractor import extract_keywords
            kw = extract_keywords(f"{term} {meaning}") or {}
            keywords = [term] + [k for k in (kw.get("keywords") or [])
                                 if k != term][:4]
            try:
                storage.save_memory(
                    persona_id=persona_name,
                    user_msg=example or f"（群里有人在用「{term}」）",
                    ai_msg=(f"（这里的「{term}」是网络用语，意思是：{meaning}）"
                            if not sample else
                            f"（这里的「{term}」是网络用语，意思是：{meaning}。"
                            f"她自己会这样用：「{sample}」）"),
                    keywords=keywords,
                    topics=kw.get("topics") or [],
                    category="日常",
                    significance=0.6,
                    entities=kw.get("entities") or None,
                    owner_id=None,   # 黑话不是"关于谁"的，全人设可见
                )
                learned.append(term)
            except Exception as exc:  # noqa: BLE001
                logger.warning("slang 落记忆失败（%s）: %s", term, exc)

        watermarks[contact_id] = total
        touched = True
        if len(learned) >= _MAX_TERMS_PER_RUN:
            break

    if touched:
        state["watermarks"] = watermarks
        state["updated_at"] = now.isoformat(timespec="seconds")
        save_state(persona_name, state)
    return learned
