# -*- coding: utf-8 -*-
"""B 站直连摄入 —— OpenBiliClaw 的功能内嵌（2026-10-26 用户拍板）。

背景：批次 6a 的摄入靠外部 OpenBiliClaw 桌面应用（HTTP :8420 / CLI）。
用户决定**不装外部应用**：把同等能力直接嵌进程序——B 站公开推荐 API
直连（wbi 签名，无需登录、无需浏览器扩展、无第三方依赖）。

能力口径与 OpenBiliClaw 相同：**只读不写回**——只拉推荐，绝不代发
评论/点赞/投币（无"鱼灾"风险）。跑在 `content_intake` 的 provider
契约上（`available()`/`fetch(limit)`），`_normalize` 宽松解析不变。

wbi 签名（B 站 2023 起部分接口强制）：
  nav 接口（免登录）取 img_key/sub_key → mixinKeyEncTab 重排取前 32 位
  → 参数加 wts、过滤 !'()* → 按 key 排序拼 query → md5(query+mixin)=w_rid
key 有轮换期，缓存 12h。热门接口失败 → 排行榜接口兜底（免签名）。

降级纪律（观测件同款）：网络死/结构变 → fetch 返回空表，run_intake noop，
绝不抛、绝不拖 core。
"""

from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)


def watch_public_clip(url, page=1):
    """Resolve one public Bilibili part and analyse the actual returned media."""
    import re
    import tempfile
    from pathlib import Path
    from urllib.parse import urlsplit
    from .qq_media import describe_file
    source = urlsplit(url)
    match = re.fullmatch(r"/video/(BV[0-9A-Za-z]{10})/?", source.path)
    if source.hostname not in ("bilibili.com", "www.bilibili.com") or not match:
        raise ValueError("需要 B 站 BV 视频原链接")
    bvid = match.group(1)
    view = _get_json("https://api.bilibili.com/x/web-interface/view", {"bvid": bvid}) or {}
    parts = (view.get("data") or {}).get("pages") or []
    part = next((p for p in parts if p.get("page") == page), None)
    if not part:
        raise ValueError("无法读取该视频分集")
    play = _get_json("https://api.bilibili.com/x/player/playurl",
                     {"bvid": bvid, "cid": part["cid"], "qn": 16, "fnval": 1}) or {}
    streams = (play.get("data") or {}).get("durl") or []
    if not streams:
        raise ValueError("该分集未提供可匿名读取的视频流")
    stream = streams[0]
    target = urlsplit(stream["url"])
    if target.scheme != "https" or not (target.hostname or "").endswith((".bilivideo.com", ".bilivideo.cn")):
        raise ValueError("未识别的视频来源")
    limit = 128 * 1024 * 1024
    if int(stream.get("size") or 0) > limit:
        raise ValueError("视频文件超出 128 MB 上限")
    with tempfile.TemporaryDirectory(prefix="puresis-bili-") as tmp:
        path = Path(tmp) / "clip.mp4"
        deadline = time.monotonic() + 85
        with _session().get(target.geturl(), stream=True, timeout=(4, 12),
                            allow_redirects=False) as response, path.open("wb") as dest:
            if response.status_code != 200:
                raise ValueError("视频服务器暂未提供内容")
            for chunk in response.iter_content(131072):
                if time.monotonic() > deadline:
                    raise ValueError("视频源下载超时")
                if dest.tell() + len(chunk) > limit:
                    raise ValueError("视频文件过大")
                dest.write(chunk)
        summary = describe_file(path, "video")
    if not summary:
        raise ValueError("视频未取得可用的画面描述或听写")
    coverage = "（仅提供首段流）" if len(streams) > 1 else ""
    return f"{view['data']['title']} · P{page} {part.get('part', '')}{coverage}\n{summary}"

_SESSION = None
# key 轮换期：缓存 12 小时（nav 调用本身免登录但别每次都打）
_KEY_TTL_SEC = 12 * 3600
_wbi_cache: Dict[str, Any] = {}   # {"mixin": str, "at": float}

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# 官方公开的 mixin 表（bilibili-API-collect 文档，常量不会变）
_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


def _session():
    global _SESSION
    if _SESSION is None:
        import requests
        s = requests.Session()
        # 直连 B 站：绕开本机代理设置（系统代理指向本地端口，直连更稳）
        s.trust_env = False
        s.headers.update({"User-Agent": _UA,
                          "Referer": "https://www.bilibili.com/"})
        _SESSION = s
    return _SESSION


def mixin_key(img_key: str, sub_key: str) -> str:
    """wbi 混合 key：img+sub 按 tab 重排取前 32 位。纯函数可测。"""
    raw = (img_key + sub_key)
    return "".join(raw[i] for i in _MIXIN_TAB if i < len(raw))[:32]


def _filter_value(v: str) -> str:
    """wbi 规范：值里去掉 !'()* 。"""
    return "".join(ch for ch in str(v) if ch not in "!'()*")


def sign_params(params: Dict[str, Any], mixin: str,
                now: Optional[float] = None) -> Dict[str, str]:
    """给参数签 wbi（返回含 wts/w_rid 的新字典）。纯函数可测。"""
    ts = int(now if now is not None else time.time())
    cleaned = {k: _filter_value(v) for k, v in params.items()}
    cleaned["wts"] = str(ts)
    query = "&".join(
        f"{quote(str(k), safe='')}"
        f"={quote(str(cleaned[k]), safe='')}"
        for k in sorted(cleaned))
    w_rid = hashlib.md5((query + mixin).encode("utf-8")).hexdigest()
    out = {k: str(v) for k, v in cleaned.items()}
    out["w_rid"] = w_rid
    return out


def _get_json(url: str, params: dict = None,
              timeout: tuple = (3, 8)) -> Optional[dict]:
    """GET → JSON dict；任何失败返回 None（fetch 侧 noop）。"""
    try:
        r = _session().get(url, params=params or {}, timeout=timeout)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


def _get_mixin(now: Optional[float] = None) -> Optional[str]:
    """nav 取 img/sub key → mixin（带 12h 缓存）。失败 None。"""
    now_ts = now if now is not None else time.time()
    cached = _wbi_cache.get("mixin")
    at = _wbi_cache.get("at", 0)
    if cached and (now_ts - at) < _KEY_TTL_SEC:
        return cached
    data = _get_json("https://api.bilibili.com/x/web-interface/nav")
    wbi = ((data or {}).get("data") or {}).get("wbi_img") or {}
    img_url = str(wbi.get("img_url") or "")
    sub_url = str(wbi.get("sub_url") or "")
    if not img_url or not sub_url:
        return None
    img_key = img_url.rsplit("/", 1)[-1].split(".")[0]
    sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0]
    mixin = mixin_key(img_key, sub_key)
    if mixin:
        _wbi_cache["mixin"] = mixin
        _wbi_cache["at"] = now_ts
    return mixin or None


def _parse_items(data: Optional[dict]) -> List[Dict[str, Any]]:
    """热门/排行榜响应 → raw 条目列表（交给 _normalize）。"""
    if not isinstance(data, dict):
        return []
    d = data.get("data")
    if isinstance(d, dict) and isinstance(d.get("list"), list):
        return d["list"]
    if isinstance(d, list):
        return d
    return []


class BiliDirectProvider:
    """B 站公开推荐直连。主路：热门（wbi）；兜底：排行榜（免签名）。"""

    name = "bili_direct"

    def __init__(self, ps: int = 12, pn: int = 1):
        self.ps = max(1, min(int(ps), 20))
        self.pn = max(1, int(pn))

    def available(self) -> bool:
        """内嵌能力，"安装"恒成立——可用性由 fetch 的空表降级表达。"""
        return True

    def fetch(self, limit: int = 3) -> List[Dict[str, Any]]:
        """拉推荐 raw 条目。网络死/结构变 → 空表（run_intake noop）。"""
        raw = self._fetch_popular()
        if not raw:
            raw = self._fetch_ranking()
        return raw[:max(1, int(limit))]

    def _fetch_popular(self) -> List[Dict[str, Any]]:
        mixin = _get_mixin()
        if not mixin:
            return []
        params = sign_params({"ps": self.ps, "pn": self.pn}, mixin)
        data = _get_json("https://api.bilibili.com/x/web-interface/popular",
                         params=params)
        items = _parse_items(data)
        return [self._to_raw(x) for x in items]

    def _fetch_ranking(self) -> List[Dict[str, Any]]:
        data = _get_json(
            "https://api.bilibili.com/x/web-interface/ranking/v2",
            params={"rid": 0, "type": "all"})
        items = _parse_items(data)
        return [self._to_raw(x) for x in items]

    @staticmethod
    def _to_raw(item: dict) -> Dict[str, Any]:
        """B 站条目 → content_intake._normalize 认得的形状。"""
        bvid = str(item.get("bvid") or "")
        return {
            "platform": "bilibili",
            "title": str(item.get("title") or ""),
            "desc": str(item.get("desc") or ""),
            "url": f"https://www.bilibili.com/video/{bvid}" if bvid else "",
            "author": str(((item.get("owner") or {}).get("name")) or ""),
        }
