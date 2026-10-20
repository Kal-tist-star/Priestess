"""找图源 —— 她自己上网找合适的图（主源 wiki，备源必应）

为什么不是 danbooru
-------------------
设计稿里原本写的是"英文 tag 走 danbooru/safebooru"，**本机实测全不通**：

* ``danbooru.donmai.us`` —— 12 秒超时
* ``safbooru.donmai.us`` —— 403
* ``image.baidu.com/search/acjson`` —— 200 但 ``data`` 里 0 条
* ``api.bilibili.com/x/web-interface/search/type`` —— 412（需 wbi 签名）

能用的只有两个：

1. **biligame wiki**（主源，质量最好）：``https://wiki.biligame.com/sr/{角色名}``
   页面里 ``patchwiki.biligame.com/images/sr/...`` 的直链是**官方立绘/头像**，
   1800px 大图 3.7MB、透明底、无水印；同一页还有 160px 头像。
2. **必应图片**（备源）：``cn.bing.com/images/async`` 能用，但结果里会混进
   无关站点与带水印的图，所以**必须过视觉模型二筛**。

本模块只负责"拿到候选 URL 列表"，不做判断 —— 判断在 ``avatar_gate``。
所有网络函数都在异常时返回空列表，绝不向上抛：找图失败最多是"这次不换"，
不该让她的主循环崩掉。
"""

from __future__ import annotations

import html as html_module
import logging
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

__all__ = [
    "WIKI_CHARACTER_URL",
    "BING_IMAGE_URL",
    "USER_AGENT",
    "parse_wiki_html",
    "parse_bing_html",
    "fetch_wiki_candidates",
    "fetch_bing_candidates",
    "search_candidates",
    "download_image",
]

WIKI_CHARACTER_URL = "https://wiki.biligame.com/sr/{name}"
BING_IMAGE_URL = "https://cn.bing.com/images/async"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# wiki 图链：/images/sr/6/6a/hash.png 或 /images/sr/thumb/3/3f/hash.png/1800px-名字.png
_WIKI_IMG_RE = re.compile(
    r"https://patchwiki\.biligame\.com/images/sr/"
    r"(?:thumb/)?[0-9a-f]/[0-9a-f]{2}/([A-Za-z0-9]+)\.png(?:/[0-9A-Za-z%\-_.]+)?")
# 必应图片结果里原图地址藏在 murl&quot;:&quot;...&quot; 中
_BING_MURL_RE = re.compile(r'murl&quot;:&quot;(.*?)&quot;')

#: 头像/立绘都收，但排序时大图优先
_ICON_HINT = "/images/sr/"
_PORTRAIT_HINT = "/thumb/"


def _clean_bing_url(raw: str) -> str:
    url = html_module.unescape(raw or "").replace("\\/", "/")
    return url.strip().strip('"')


def parse_wiki_html(html_text: str, limit: int = 20) -> List[Dict[str, Any]]:
    """从 wiki 页面 HTML 里抽图片直链（纯函数，便于离线测试）"""
    if not html_text:
        return []
    found: Dict[str, Dict[str, Any]] = {}
    for match in _WIKI_IMG_RE.finditer(html_text):
        url = html_module.unescape(match.group(0)).strip()
        if not url.startswith("https://patchwiki.biligame.com/"):
            continue
        # 去掉查询串（wiki 的 ?xxx 是缓存参数，不影响下载）
        url = url.split("?", 1)[0]
        # 以**文件名哈希**为键去重：同一张图既有原图也有 1800px 缩略图时，
        # 保留缩略图那条（`/thumb/` 里带 1800px，清晰度足够且体积可控）。
        # 注意不能用最后一段路径当键 —— thumb 形式的最后一段是 `1800px-名字.png`。
        key = match.group(1)
        kind = "portrait" if _PORTRAIT_HINT in url else "icon"
        prev = found.get(key)
        if prev and prev["kind"] == "portrait":
            continue
        found[key] = {"url": url, "source": "biligame", "kind": kind}
        if len(found) >= limit:
            break
    items = list(found.values())
    # 立绘优先（大图），头像其次
    items.sort(key=lambda item: 0 if item["kind"] == "portrait" else 1)
    return items[:limit]


def parse_bing_html(html_text: str, limit: int = 20) -> List[Dict[str, Any]]:
    """从必应图片异步接口的 JSON 片段里抽原图地址（纯函数）"""
    if not html_text:
        return []
    seen = set()
    items: List[Dict[str, Any]] = []
    for raw in _BING_MURL_RE.findall(html_text):
        url = _clean_bing_url(raw)
        if not url.startswith("http"):
            continue
        if url in seen:
            continue
        seen.add(url)
        items.append({"url": url, "source": "bing", "kind": "unknown"})
        if len(items) >= limit:
            break
    return items


def _get(url: str, timeout: int = 25) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - 固定白名单域
        return resp.read().decode("utf-8", errors="ignore")


def fetch_wiki_candidates(character: str, limit: int = 12,
                          timeout: int = 25) -> List[Dict[str, Any]]:
    """主源：角色 wiki 页。失败返回 ``[]``。"""
    if not character:
        return []
    url = WIKI_CHARACTER_URL.format(
        name=urllib.parse.quote(str(character).strip()))
    try:
        page = _get(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 网络问题不该打断主循环
        logger.info("wiki 取图失败(%s): %s", character, exc)
        return []
    items = parse_wiki_html(page, limit=limit)
    logger.info("wiki 取图 %s → %d 条", character, len(items))
    return items


def fetch_bing_candidates(query: str, limit: int = 12,
                          timeout: int = 25) -> List[Dict[str, Any]]:
    """备源：必应图片。失败返回 ``[]``。"""
    if not query:
        return []
    params = urllib.parse.urlencode({
        "q": query, "first": 1, "count": max(1, min(limit, 35)),
        "mmasync": 1,
    })
    try:
        page = _get(f"{BING_IMAGE_URL}?{params}", timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        logger.info("必应取图失败(%s): %s", query, exc)
        return []
    items = parse_bing_html(page, limit=limit)
    logger.info("必应取图 %s → %d 条", query, len(items))
    return items


def search_candidates(character: str, limit: int = 12,
                      extra_queries: Optional[List[str]] = None,
                      timeout: int = 25) -> List[Dict[str, Any]]:
    """先 wiki 再必应，凑够 ``limit`` 条就停。

    ``extra_queries`` 给"两版角色"这种补充搜索用（例如银狼 LV.999）。
    """
    results: List[Dict[str, Any]] = []
    seen = set()

    def _extend(items):
        for item in items:
            url = item.get("url")
            if not url or url in seen:
                continue
            seen.add(url)
            results.append(item)

    _extend(fetch_wiki_candidates(character, limit=limit, timeout=timeout))
    if len(results) < limit:
        queries = [f"{character} 星穹铁道 立绘"] + list(extra_queries or [])
        for query in queries:
            if len(results) >= limit:
                break
            _extend(fetch_bing_candidates(query, limit=limit - len(results),
                                          timeout=timeout))
    return results[:limit]


def download_image(url: str, dest: Path, timeout: int = 30) -> Optional[Path]:
    """把候选图下到本地。失败返回 None（调用方当"这张不能用"处理）。"""
    dest = Path(dest)
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
            data = resp.read()
        if not data:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 先落 .part 再改名：半截文件不能被当成可用头像
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(dest)
        return dest
    except Exception as exc:  # noqa: BLE001
        logger.info("下载失败(%s): %s", url, exc)
        return None
