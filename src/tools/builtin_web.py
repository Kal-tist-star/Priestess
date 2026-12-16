# -*- coding: utf-8 -*-
"""她的眼睛 —— 上网工具（2026-10-27）

主人要的不是"会定时说话的玩具"，是"能帮我做事的她"。手（computer 组）和
记性（提醒/事实）有了之后，日常差遣里最大的一块空缺是**查**：「帮我查查
XX 怎么回事」「这个链接说了什么」。这层补的就是这个：搜索 + 开网页。

两个工具，都是**只读**：
  web_search   关键词 → 前 5 条（标题/链接/摘要）。必应优先，百度兜底。
  open_url     网址 → 正文文本（剥掉脚本样式，截断到 4000 字回给模型）。

边界（同 computer 组的纪律：约束写在代码里，不写在 prompt 里）
----------------------------------------------------------------
1. **没有 API key**。搜索走必应/百度的网页版 HTML 解析 —— 这意味着结构变了
   就搜不到（宽松解析，返回空而不是抛）。这是刻意选择的脆弱：一个要 key 的
   搜索引擎对主人是"又多一个要充值的东西"。结构变了修解析器就行，台账里
   每次调用都留痕（spec.audit），坏了能发现。
2. **SSRF 拒绝清单**：file:// / ftp:// 只许 http(s)；localhost、127.*、
   192.168.*、10.*、172.16-31.*、169.254.* 一律拒。她不该去戳本机服务——
   那台机器上跑着 core 的 HTTP 端口，模型一次"好奇"就是一次内网扫描。
3. **直连**（trust_env=False）：与 bili_direct 同一个理由 —— 本机系统代理
   指向一个本地端口，跟着它走反而全军覆没。
4. 输出**限额**：搜索 5 条、每条 80 字；网页 4000 字。回给模型的每一段
   都在烧 token，超了的部分对回答没有增量。

降级纪律（观测件同款）：网络死/结构变 → 返回 fail 的人话（"现在搜不了"），
绝不抛、绝不拖对话。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
from typing import Any, Dict, List, Tuple
from urllib.parse import quote_plus, urlparse

from .spec import (
    DANGER_SAFE,
    GROUP_WEB,
    ToolContext,
    ToolResult,
    ToolSpec,
)

logger = logging.getLogger(__name__)

# RFC 2544 基准测试段。Clash / mihomo 等代理默认拿 198.18.0.0/15 做 fake-ip：
# 开代理的机器上**任何域名**都解析到这里，若按"私网"拒掉，open_url 会整条废掉
# （2026-11-12 本机实测：example.com → 198.18.0.144，网页工具全红）。它不是任何
# 真实内网设备会占的段（私有地址是 10/8、172.16/12、192.168/16），放行不放松
# SSRF 主防线 —— 真正的内网段仍然全拒。
_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")
_FAKE_IPV6_NET = ipaddress.ip_network("2001:2::/48")


def _blocked_ip(ip) -> bool:
    """这个 IP 是否落在"她不该去戳"的范围里。"""
    if ip.version == 4 and ip in _FAKE_IP_NET:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

_TIMEOUT_SEARCH = 10          # 搜索是"顺便查一下"，不值得等更久
_TIMEOUT_PAGE = 15
_OUT_CHARS = 4000             # 与 computer 组同一口径
_SEARCH_HITS = 5
_SNIPPET_CHARS = 80
_MAX_QUERY_CHARS = 100        # 查询词超长只会把引擎吓到反爬，不是搜得更准


def _session():
    # 复用 bili_direct 的连接池姿势：模块级 Session，直连不走系统代理。
    global _SESSION
    if _SESSION is None:
        import requests
        s = requests.Session()
        s.trust_env = False
        s.headers.update({"User-Agent": _UA,
                          "Accept-Language": "zh-CN,zh;q=0.9"})
        _SESSION = s
    return _SESSION


_SESSION = None


def _http_get(url: str, timeout: int) -> Tuple[int, str]:
    """同步 GET，返回 (status, html)。测试 monkeypatch 这里钉死网络。

    状态码 >= 400 也把 body 带回来 —— 解析层自己决定"这页还有没有救"。
    """
    r = _session().get(url, timeout=timeout)
    return r.status_code, r.text or ""


# ── SSRF 闸 ──────────────────────────────────────────────────


def _private_reason(host: str) -> str:
    """host 是不是内网/本机地址。是 → 返回拒绝原因；不是 → 空串。

    只看**写字面上的** host 与一次 DNS 解析：解析失败不算私网（可能是
    内网 DNS 没这条记录，放行后连不上自然报错）；解析出私网地址才拒。
    """
    host = (host or "").strip().rstrip(".")
    if not host:
        return "网址里没有主机名"
    low = host.lower()
    if low in ("localhost", "localhost6", "0.0.0.0", "::1", "[::1]"):
        return f"不许访问本机地址（{host}）"
    # 去掉 IPv6 的方括号再试
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        if _blocked_ip(ip):
            return f"不许访问内网地址（{host}）"
        return ""
    # 域名：解析一次，任何一个私网结果都拒（CDN 场景多结果很常见）
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return ""
    addresses = set()
    for info in infos:
        try:
            addresses.add(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    # 双栈代理会成对使用这两个基准测试网段。只有整组回答都来自映射池时，
    # 才认可 IPv6 映射；单独的 IPv6 回答或混入真实内网地址仍按原规则拒绝。
    if (any(ip in _FAKE_IP_NET for ip in addresses)
            and all(ip in _FAKE_IP_NET or ip in _FAKE_IPV6_NET for ip in addresses)):
        return ""
    if any(_blocked_ip(ip) for ip in addresses):
        return f"不许访问内网地址（{host}）"
    return ""


def url_reject_reason(raw: str) -> str:
    """给模型看的拒绝原因；空串 = 放行。纯函数可测。"""
    try:
        u = urlparse(str(raw or "").strip())
    except ValueError:
        return "这个网址解析不了"
    if u.scheme not in ("http", "https"):
        return f"只支持 http/https 网页（拿到的是 {u.scheme or '空'}）"
    host = u.hostname or ""
    return _private_reason(host)


# ── HTML → 文本 ─────────────────────────────────────────────


def _html_to_text(html: str) -> Tuple[str, str]:
    """(正文, 标题)。script/style/noscript 整块丢掉，其余取文本。

    刻意不用 bs4 的 get_text() 直接输出：它会把 <script> 里的 JS 一并
    吐出来，正文一半是代码 —— 模型读不动，token 白烧。
    """
    try:
        from bs4 import BeautifulSoup
    except Exception:  # noqa: BLE001 - bs4 是软依赖，缺了走正则兜底
        import re
        text = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html or "")
        title_m = re.search(r"(?is)<title[^>]*>(.*?)</title>", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        return _collapse(text), (title_m.group(1).strip() if title_m else "")
    soup = BeautifulSoup(html or "", "lxml")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    title = ""
    if soup.title and soup.title.get_text():
        title = soup.title.get_text().strip()
    return _collapse(soup.get_text(separator="\n")), title


def _collapse(text: str) -> str:
    """把 HTML 里的大片空白压成单换行 —— 否则 4000 字限额一半是空行。"""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    out: List[str] = []
    blank = 0
    for ln in lines:
        if not ln:
            blank += 1
            continue
        if blank >= 2 and out:        # 连续空行压成一个
            out.append("")
        blank = 0
        out.append(ln)
    return "\n".join(out).strip()


# ── 搜索引擎（必应优先，百度兜底） ────────────────────────────


def _parse_bing(html: str) -> List[Dict[str, str]]:
    """必应网页版：li.b_algo > h2>a + .b_caption p。结构变了返回 []。"""
    try:
        from bs4 import BeautifulSoup
    except Exception:  # noqa: BLE001
        return []
    try:
        soup = BeautifulSoup(html or "", "lxml")
    except Exception:  # noqa: BLE001
        return []
    out: List[Dict[str, str]] = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a") or li.select_one("a")
        if not a or not a.get("href"):
            continue
        cap = li.select_one(".b_caption p, .b_lineclamp2, .b_lineclamp3, p")
        out.append({
            "title": a.get_text(strip=True)[:_SNIPPET_CHARS],
            "url": a["href"],
            "snippet": (cap.get_text(" ", strip=True) if cap else "")[:_SNIPPET_CHARS],
        })
        if len(out) >= _SEARCH_HITS:
            break
    return out


def _parse_baidu(html: str) -> List[Dict[str, str]]:
    """百度网页版：div.result / div.c-container 里的 h3>a。同上，宽松。"""
    try:
        from bs4 import BeautifulSoup
    except Exception:  # noqa: BLE001
        return []
    try:
        soup = BeautifulSoup(html or "", "lxml")
    except Exception:  # noqa: BLE001
        return []
    out: List[Dict[str, str]] = []
    for div in soup.select("div.result, div.c-container"):
        a = div.select_one("h3 a")
        if not a or not a.get("href"):
            continue
        # 摘要没有稳定 class：取 h3 之后最长的那段文本
        best = ""
        for node in div.find_all(["span", "div", "p"], recursive=True):
            t = node.get_text(" ", strip=True)
            if len(t) > len(best) and node.find(["h3", "a"]) is None:
                best = t
        out.append({
            "title": a.get_text(strip=True)[:_SNIPPET_CHARS],
            "url": a["href"],
            "snippet": best[:_SNIPPET_CHARS],
        })
        if len(out) >= _SEARCH_HITS:
            break
    return out


def _format_hits(hits: List[Dict[str, str]]) -> str:
    """回给模型的结果排版。带序号，方便她说「第 3 条那个」。"""
    if not hits:
        return ""
    parts = []
    for i, h in enumerate(hits, 1):
        line = f"{i}. {h['title']}\n   {h['url']}"
        if h["snippet"]:
            line += f"\n   {h['snippet']}"
        parts.append(line)
    return "\n".join(parts)


# ── 工具 handler ────────────────────────────────────────────


async def search_web(query: str) -> Tuple[List[Dict[str, str]], str]:
    """搜索引擎检索（必应优先、百度兜底），返回 (hits, engine_note)。

    工具 handler 与黑话学习器共用的唯一入口；网络一律走 `_http_get`
    （测试 monkeypatch 这个函数就能钉全链）。
    """
    query = str(query or "").strip()[:_MAX_QUERY_CHARS]
    if not query:
        return [], "空查询"

    def _run() -> Tuple[List[Dict[str, str]], str]:
        # 必应优先：中文结果质量稳；百度兜底：必应在个别网络下被重置。
        engines = (
            (f"https://www.bing.com/search?q={quote_plus(query)}&mkt=zh-CN",
             _parse_bing, "必应"),
            (f"https://www.baidu.com/s?wd={quote_plus(query)}",
             _parse_baidu, "百度"),
        )
        errors = []
        for url, parser, name in engines:
            try:
                _, html = _http_get(url, _TIMEOUT_SEARCH)
                hits = parser(html)
                if hits:
                    return hits, name
                errors.append(f"{name}没解析出结果")
            except Exception as exc:  # noqa: BLE001 - 引擎挂了换下一个，不上抛
                logger.warning("web_search %s 失败: %s", name, exc)
                errors.append(f"{name}连不上")
        return [], "、".join(errors) or "没有可用引擎"

    return await asyncio.to_thread(_run)


async def _search(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    query = str(args.get("query") or "").strip()[:_MAX_QUERY_CHARS]
    if not query:
        return ToolResult.fail("query 是空的：告诉我搜什么关键词。")
    # 对话内的主动搜索、工具和旧搜索指令共用一次机会。独立工具调用不受影响。
    state = ctx.extras.get("reply_tool_state")
    if state is not None:
        if state.get("searched"):
            return ToolResult.fail("这轮已经查过了，请根据已有信息回答，不确定时直接说明。")
        state["searched"] = True
    hits, note = await search_web(query)
    if not hits:
        return ToolResult.fail(f"现在搜不了「{query}」（{note}）。"
                               "可以稍后再试，或换 open_url 直接开某个网页。")
    return ToolResult.done(
        f"搜「{query}」的前 {len(hits)} 条（来自{note.split('、')[-1]}）：\n"
        + _format_hits(hits), count=len(hits), engine=note)


async def _open_url(args: Dict[str, Any], ctx: ToolContext) -> ToolResult:
    raw = str(args.get("url") or "").strip()
    reason = url_reject_reason(raw)
    if reason:
        return ToolResult.fail(f"这个网址我打不开：{reason}")

    def _run() -> Tuple[str, str]:
        status, html = _http_get(raw, _TIMEOUT_PAGE)
        return str(status), html

    try:
        status, html = await asyncio.to_thread(_run)
    except Exception as exc:  # noqa: BLE001 - 网络问题说人话，不上抛
        logger.warning("open_url %s 失败: %s", raw, exc)
        return ToolResult.fail(f"打不开这个网页（{type(exc).__name__}）。"
                               "可能是网络不通或者网站拒绝了。")

    text, title = _html_to_text(html)
    if not text:
        return ToolResult.fail(
            f"网页打开了（HTTP {status}）但没读到正文 —— 可能是个空壳页或要登录。")
    if len(text) > _OUT_CHARS:
        text = text[:_OUT_CHARS] + "\n…（后面还有，太长了先截断）"
    head = f"《{title}》" if title else "（页面没标题）"
    return ToolResult.done(f"{head}\n{text}", status=status, title=title)


# ── 注册 ────────────────────────────────────────────────────


async def _watch_public_video(args, ctx):
    from ..services.bili_direct import watch_public_clip
    try:
        result = await asyncio.to_thread(watch_public_clip, str(args.get("url") or ""),
                                         int(args.get("page") or 1))
        return ToolResult.done(result, audit_text="已读取 B 站视频")
    except Exception as exc:
        return ToolResult.fail(f"视频读取失败：{exc}")


def register_into(reg) -> None:
    reg.register(ToolSpec(
        name="watch_bili_video", description="查看公开 B 站视频前五分钟的抽帧和语音。主人发来 B 站链接并问「这视频讲什么」时用，有结果后再谈内容。",
        parameters={"type": "object", "properties": {
            "url": {"type": "string", "description": "含 BV 号的 B 站原链接"},
            "page": {"type": "integer", "description": "分集序号，默认 1"}},
            "required": ["url"]}, group=GROUP_WEB, handler=_watch_public_video,
        danger=DANGER_SAFE, timeout=240,
    ))
    from ..services.phone_feed import phone_tool
    from .spec import DANGER_CONFIRM
    reg.register(ToolSpec(
        name="read_phone_feed", description="读取已绑定模拟器中 B 站或抖音的前台文字，可上滑一页。主人问「我手机屏幕上是什么」「帮我看看那条动态」时用；只按实际读到的内容回答。",
        parameters={"type": "object", "properties": {"next_item": {"type": "boolean", "description": "为真时先上滑一次，默认只读当前画面"}}},
        handler=phone_tool, danger=DANGER_CONFIRM, group=GROUP_WEB, owner_only=True,
    ))
    reg.register(ToolSpec(
        name="web_search",
        description=(
            "上网搜关键词，拿回前几条的标题、链接和摘要。"
            "主人问「帮我查查」「搜一下」这类要及时信息（新闻、价格、攻略）时用；"
            "查完再用 open_url 打开某一条看全文。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string",
                          "description": "搜索关键词，一两句以内的词组，不要整段话"},
            },
            "required": ["query"],
        },
        handler=_search,
        danger=DANGER_SAFE,
        group=GROUP_WEB,
    ))
    reg.register(ToolSpec(
        name="open_url",
        description=(
            "打开一个 http/https 网页，把正文读回来。"
            "主人丢来一个链接问「这说了什么」，或 web_search 里某条想看全文时用。"
            "不支持本机/内网地址。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "完整网址，含 http:// 或 https://"},
            },
            "required": ["url"],
        },
        handler=_open_url,
        danger=DANGER_SAFE,
        group=GROUP_WEB,
    ))
