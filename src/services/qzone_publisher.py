# -*- coding: utf-8 -*-
"""B4 发说说 —— 她在 QQ 空间自己开一条。

和 QQ 聊天消息的区别：聊天是**一对一回话**，说说是**对所有人广播**。
2026-10-23 用户拍板：自动发，不用审。所以这里不经过 outbox 的审核队列，
但每次发完必须落台账 —— 事后要能回答「这条是谁让她发的、素材是哪来的」。

## 三条硬约束

1. **一天最多 1 条**。空间刷屏比群里刷屏更显眼，也更容易被判定为机器人。
2. **素材优先用生活事件**（`unshared_event`），没有才自由发挥。有前因后果的
   说说像人说的，凭空想一句像模型说的。
3. **发送失败不许记台账、不许 mark_shared**。没发出去的事件下次还能再用；
   先标记再发，一旦失败素材就白丢了。

依赖只到 `chat_manager` 的 `_get_life_sim` / `api_client` / `persona_manager`
与 `bridge.call_action` —— 不 import PyQt6，headless 路径也能跑。

## 和 outbox 的关系

说说不进 outbox：那是「给谁回话」的队列，`contact_id` 是必填的；说说是无收件
人的广播，硬塞进去要给 `qzone` 造一个假联系人，审核面板也会把它和聊天混在
一起。这里用独立的台账文件，代价只是多一个 json。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Dict, Optional

from ..utils.atomic_json import save_json_atomic
from ..utils.path_utils import data_root

# 挂到 `puresis` 日志树上。`__name__` 是 `src.services.qzone_publisher`，
# 不在文件 handler 的树里 —— 用模块 logger 的话 INFO 会整段丢掉。
logger = logging.getLogger("puresis.qzone")

_SCHEMA = 1
_MAX_RECORDS = 200
_QUOTE_CHARS = "\"'“”‘’「」『』"


def _clean(raw: str) -> str:
    """去掉模型爱加的前缀和引号，压成一行。

    不交给 API 参教：`deepseek` 有时会回「说说：xxx」或带整段引号；这些
    发到空间里就是一眼假。
    """
    text = (raw or "").strip()
    text = re.sub(r"^【?说说】?\s*[:：]\s*", "", text)
    text = text.strip(_QUOTE_CHARS).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines)[:120]


def qzone_options(cfg: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 `settings.qzone` 翻译成 `QzonePublisher` 的构造参数。

    **0 是合法值**：`window_start=0` 表示从零点开始（即全天可发）。这里不能
    写 `cfg.get(key, default) or default` —— `0 or 18` 会得到 18，把"全天"
    静默改成"晚上 6 点后"，日志里也看不出任何异常（2026-10-23 真机踩到：
    配 0-24，publisher 实际吃的是 18-24，due() 永远 False）。
    """
    cfg = dict(cfg or {})

    def _num(key: str, default: int) -> int:
        value = cfg.get(key, default)
        return default if value is None else int(value)

    return {
        "enabled": bool(cfg.get("enabled", True)),
        "daily_max": max(1, _num("daily_max", 1)),
        "window_start": _num("window_start", 18),
        "window_end": _num("window_end", 24),
    }


class QzonePublisher:
    """一个人设的发说说器。每次 `due()` 通过后 `publish()` 至多一条。"""

    def __init__(self, chat_manager, persona_name: str, bridge, *,
                 enabled: bool = True, daily_max: int = 1,
                 window_start: int = 18, window_end: int = 24,
                 path=None):
        self._cm = chat_manager
        self._persona = persona_name
        self._bridge = bridge
        self._enabled = bool(enabled)
        self._daily_max = max(1, int(daily_max or 1))
        self._window_start = int(window_start)
        self._window_end = int(window_end)
        self._path = path or (
            data_root() / "memories" / f"{persona_name}_qzone.json")
        self._busy = False
        self.last_error: Optional[str] = None

    @property
    def persona(self) -> str:
        return self._persona

    # ── 依赖 ──

    def _sim(self):
        try:
            return self._cm._get_life_sim(self._persona)
        except Exception:
            return None

    def _persona_obj(self):
        try:
            return self._cm.persona_manager.get_persona(self._persona)
        except Exception:
            return None

    # ── 台账 ──

    def _load(self) -> Dict[str, Any]:
        try:
            if not self._path.exists():
                return {"schema": _SCHEMA, "published": []}
            import json
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return {"schema": _SCHEMA, "published": []}
            data.setdefault("published", [])
            return data
        except Exception:
            # 台账坏了不能连累发说说 —— 当成空台账，下次写会重建。
            return {"schema": _SCHEMA, "published": []}

    def _save(self, data: Dict[str, Any]) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            save_json_atomic(self._path, data)
        except Exception as exc:  # noqa: BLE001
            logger.warning("发说说台账写入失败: %s", exc)

    def _published_today(self, now: datetime) -> int:
        today = now.date()
        n = 0
        for item in self._load().get("published") or []:
            try:
                if datetime.fromisoformat(str(item.get("ts") or "")).date() == today:
                    n += 1
            except (TypeError, ValueError):
                continue
        return n

    # ── 调度 ──

    def due(self, now: Optional[datetime] = None) -> bool:
        """现在该不该发。只读台账，不产生任何网络动作。"""
        if not self._enabled:
            return False
        now = now or datetime.now()
        if not (self._window_start <= now.hour < self._window_end):
            return False
        return self._published_today(now) < self._daily_max

    async def publish(self, now: Optional[datetime] = None) -> Optional[dict]:
        """发一条。成功返回 `{"text", "tid"}`；任何一步失败返回 None。"""
        if self._busy:
            return None
        if not self.due(now):
            return None
        self._busy = True
        try:
            sim = self._sim()
            event = None
            material = ""
            source = "free"
            if sim is not None:
                try:
                    event = sim.unshared_event(within_hours=12.0, now=now)
                except Exception:
                    event = None
                if event:
                    source = "life"
                    material = str(event.get("text") or "")
                else:
                    try:
                        material = sim.get_life_text(now) or ""
                    except Exception:
                        material = ""
            text = _clean(await self._generate(material))
            if not text:
                return None
            params = {"content": text, "images": [], "ugc_right": 1,
                      "target_uins": []}
            resp = await self._bridge.call_action("send_qzone_msg", params)
            tid = resp.get("tid") if isinstance(resp, dict) else None
            # 发送成功之后才动素材与台账（顺序就是硬约束 3）
            if event and sim is not None:
                try:
                    sim.mark_shared(event.get("id"))
                except Exception:
                    pass
            self._record(now or datetime.now(), text, tid, event, source)
            return {"text": text, "tid": tid}
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            logger.warning("发说说失败: %s", exc)
            return None
        finally:
            self._busy = False

    # ── 生成 ──

    async def _generate(self, material: str) -> str:
        persona = self._persona_obj()
        if persona is None:
            logger.warning("发说说跳过：找不到人设「%s」", self._persona)
            return ""
        style = (getattr(persona, "system_prompt", "") or "").strip()[:600]
        system = (
            f"你是{self._persona}。{style}\n\n"
            "现在你要在自己的 QQ 空间发一条说说。用你自己的口吻，写 1-2 句话，"
            "总长不超过 60 字。不要解释、不要加引号、不要写「说说：」，"
            "直接给正文。"
        )
        body = material.strip()
        if not body:
            body = "今天没什么大事。"
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"你最近的生活：{body}\n写一条说说。"},
        ]
        return await self._cm.api_client.chat(messages, persona)

    # ── 记录 ──

    def _record(self, now: datetime, text: str, tid, event, source: str) -> None:
        data = self._load()
        records = list(data.get("published") or [])
        records.append({
            "ts": now.isoformat(timespec="seconds"),
            "text": text,
            "tid": tid,
            "event_id": (event or {}).get("id"),
            "source": source,
        })
        data["published"] = records[-_MAX_RECORDS:]
        data["schema"] = _SCHEMA
        data["last_publish"] = now.isoformat(timespec="seconds")
        self._save(data)
