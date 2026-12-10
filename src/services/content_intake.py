# -*- coding: utf-8 -*-
"""她的信息摄入（批次 6a）—— OpenBiliClaw 适配层。

为什么需要
----------
生活模拟此前只有模板池随机事件（"排位连跪"），时间一长必然重复。
接入 OpenBiliClaw（本地优先、MIT、**只读不写回**——不代发评论/点赞，
无"鱼灾"风险）后，她有了真实的信息摄入：今天刷到的内容进素材库，
聊天/说说/群聊都有真话可说。

设计口径
--------
· **provider 接口 + 降级 noop**：OpenBiliClaw 未安装/未配置/接口变更
  → `available()` False → 摄入任务静默跳过（观测件纪律：绝不拖聊天，
  也绝不让 core 退出）。真实响应结构的收紧解析归批次 6b 联调，
  这里只做宽松解析（认 title/summary 类字段，认不出就丢该条）。
· **每人设一份素材库**：`data/memories/{persona}_intake.json`，
  原子写、滚动上限 `_CAP` 条。测试注入 `content_intake._DIR = tmp`。
· 每条素材带时间戳；prompt 侧只取最近 top-N（见 prompt_context）。

测试：tests/test_content_intake.py（假 provider 钉全链）。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import save_json_atomic

logger = logging.getLogger(__name__)

_CAP = 50
_DIR: Optional[Path] = None  # 测试注入点


def _dir() -> Path:
    global _DIR
    if _DIR is None:
        from ..utils.path_utils import data_root
        _DIR = Path(data_root()) / "memories"
    return _DIR


def _path(persona: str) -> Path:
    return _dir() / f"{persona}_intake.json"


def load_items(persona: str) -> List[Dict[str, Any]]:
    """读某人设的素材库（无文件/损坏 → 空表，绝不抛）。"""
    try:
        data = json.loads(_path(persona).read_text(encoding="utf-8"))
        items = data.get("items") or []
        return items if isinstance(items, list) else []
    except Exception:
        return []


def top_items(persona: str, limit: int = 3) -> List[Dict[str, Any]]:
    """最近的 N 条（摄入时按时间追加，尾部即最新）。"""
    items = load_items(persona)
    return items[-limit:] if limit else items


def _append(persona: str, new_items: List[Dict[str, Any]],
            now: Optional[datetime] = None) -> int:
    """追加并原子落盘（滚动裁剪）。返回实际入库条数。"""
    if not new_items:
        return 0
    from ..utils.state_lock import state_lock
    try:
        with state_lock(_path(persona)):
            entries = load_items(persona) + new_items
            save_json_atomic(_path(persona), {"schema": 1, "items": entries[-_CAP:]})
    except Exception as exc:  # noqa: BLE001 —— 台账失败不许拖任何主链
        logger.warning("content_intake: 素材落盘失败（不影响聊天）: %s", exc)
        return 0
    return len(new_items)


def save_reading(persona, url, title, text):
    body = (text or "").strip()
    if not body or not url.startswith(("https://", "http://")):
        return 0
    return _append(persona, [{"source": "网页正文摘录", "url": url, "title": title or url,
                              "summary": body[:1000], "ts": datetime.now().isoformat(timespec="minutes")}])


def _normalize(raw: Any) -> Optional[Dict[str, Any]]:
    """宽松解析一条推荐 → {ts, source, title, summary, url}；认不出 → None。

    批次 6a 刻意宽松：OpenBiliClaw 的响应结构要等 6b 联调才收紧。
    认不出字段形状的条目直接丢弃，绝不编内容。
    """
    if not isinstance(raw, dict):
        return None
    title = (raw.get("title") or raw.get("name") or "").strip()
    if not title:
        return None
    summary = (raw.get("summary") or raw.get("desc")
               or raw.get("description") or raw.get("reason") or "").strip()
    return {
        # 已经是规范形状的条目（OpenBiliClawProvider 先归过一次）保留原时间戳，
        # 归一化必须幂等 —— 否则二次过一遍会把"她什么时候刷到的"刷成现在
        "ts": str(raw.get("ts") or datetime.now().strftime("%Y-%m-%d %H:%M")),
        "source": str(raw.get("platform") or raw.get("source") or "bilibili"),
        "title": str(title)[:80],
        "summary": str(summary)[:120],
        "url": str(raw.get("url") or raw.get("link") or "")[:200],
    }


class OpenBiliClawProvider:
    """OpenBiliClaw 适配（HTTP :8420 优先，JSON CLI 兜底）。

    配置（settings.json 的 content_intake 段）：
      api_base: 默认 http://127.0.0.1:8420
      bridge_cmd: 默认 "openclaw recommend --limit {n}"（CLI 路径，可执行
                  文件全路径也行——按用户安装位置配）
    """

    def __init__(self, api_base: str = "http://127.0.0.1:8420",
                 bridge_cmd: str = "openclaw recommend --limit {n}"):
        self.api_base = api_base.rstrip("/")
        self.bridge_cmd = bridge_cmd

    def available(self) -> bool:
        """探活：HTTP 根路径有响应即算在。任何异常 → False（noop）。"""
        try:
            import urllib.request
            req = urllib.request.Request(self.api_base, method="GET")
            urllib.request.urlopen(req, timeout=2)
            return True
        except Exception:
            return False

    def fetch(self, limit: int = 3) -> List[Dict[str, Any]]:
        """拉今日推荐 → 规范化条目。失败返回空表（调用方 noop）。"""
        for raw_batch in (self._fetch_http(limit), self._fetch_cli(limit)):
            items = [x for x in (_normalize(r) for r in raw_batch) if x]
            if items:
                return items
        return []

    def _fetch_http(self, limit: int) -> list:
        try:
            import urllib.request
            url = f"{self.api_base}/api/recommend?limit={limit}"
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            if isinstance(data, dict):
                for key in ("items", "results", "data", "recommendations"):
                    if isinstance(data.get(key), list):
                        return data[key]
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _fetch_cli(self, limit: int) -> list:
        try:
            import subprocess
            cmd = self.bridge_cmd.format(n=limit)
            r = subprocess.run(cmd.split(), capture_output=True, text=True,
                               timeout=15, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                return []
            # CLI 输出里抠 JSON 数组（宽松：找最外层 [ ... ] 或逐行 JSON）
            text = (r.stdout or "").strip()
            try:
                data = json.loads(text)
                if isinstance(data, dict):
                    for key in ("items", "results", "data", "recommendations"):
                        if isinstance(data.get(key), list):
                            return data[key]
                return data if isinstance(data, list) else []
            except json.JSONDecodeError:
                out = []
                for line in text.splitlines():
                    line = line.strip()
                    if line.startswith("{"):
                        try:
                            out.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
                return out
        except Exception:
            return []


class ChainProvider:
    """按序尝试多个 provider，第一个 fetch 出非空条目的胜出。

    2026-10-26 内嵌直连后：`BiliDirectProvider`（无外部依赖）为主，
    `OpenBiliClawProvider` 在 settings 的 content_intake.openbiliclaw=true
    时作为后备挂进链尾。available() = 任一环可用。
    """

    def __init__(self, providers: list):
        self._providers = list(providers or [])

    def available(self) -> bool:
        return any(p.available() for p in self._providers)

    def fetch(self, limit: int = 3) -> List[Dict[str, Any]]:
        for p in self._providers:
            try:
                if not p.available():
                    continue
                items = p.fetch(limit)
            except Exception:   # noqa: BLE001 —— 一环炸了换下一环
                continue
            if items:
                return items
        return []


def run_intake(persona_names: List[str], provider,
               limit: int = 3) -> Dict[str, int]:
    """一次摄入：每人设拉 limit 条入库。绝不抛（core 的循环体放心调）。"""
    result: Dict[str, int] = {}
    try:
        if not provider.available():
            logger.info("content_intake: OpenBiliClaw 不可用，本轮跳过（未安装/未启动）")
            return result
        # 归一化放在这里而不是信 provider —— provider 契约只要求"给我一批
        # 素材"，不同 provider 给的形状不一样（`bili_direct` 给 raw: platform/
        # desc，`OpenBiliClawProvider` 自己先归过一次）。落库前统一过一遍，
        # `_normalize` 幂等（已规范条目原样通过），二次归一无害。
        # 归一化放在这里而不是信 provider —— provider 契约只要求"给我一批
        # 素材"，不同 provider 给的形状不一样（`bili_direct` 给 raw: platform/
        # desc，`OpenBiliClawProvider` 自己先归过一次）。落库前统一过一遍，
        # `_normalize` 幂等（已规范条目原样通过），二次归一无害。
        batch = [x for x in (_normalize(r) for r in provider.fetch(limit)) if x]
        if not batch:
            logger.info("content_intake: 本轮没有可用素材（解析认不出也算没有）")
            return result
        # 同一份推荐给每个人设（她们口味不同的事 6b 按画像解决）
        for persona in persona_names:
            result[persona] = _append(persona, batch)
        if result:
            logger.info("content_intake: 摄入 %d 条（%s）", len(batch),
                        ", ".join(f"{p}:{n}" for p, n in result.items()))
    except Exception as exc:  # noqa: BLE001 —— 摄入坏了不许拖 core
        logger.warning("content_intake: 摄入失败（跳过本轮）: %s", exc)
    return result
