"""网络搜索服务 — Bing搜索（中国可用，免费无需API Key）"""

import logging
import urllib.parse
import urllib.request
import urllib.error
import re

log = logging.getLogger("SearchService")


def search_web(query: str, max_results: int = 5) -> str:
    """搜索网络并返回格式化结果"""
    try:
        encoded = urllib.parse.quote(query)
        url = f"https://cn.bing.com/search?q={encoded}&ensearch=1&setmkt=zh-CN&cc=cn"
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        })
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8", errors="replace")

        results = _parse_bing(html, max_results)
        if not results:
            return "未找到相关结果"

        lines = ["搜索结果："]
        for r in results:
            lines.append(f"• {r['title']}")
            lines.append(f"  {r['body'][:250]}")
        return "\n".join(lines)

    except Exception as e:
        log.warning(f"Bing搜索失败: {e}")
        return "搜索暂时不可用，请稍后再试"


def _parse_bing(html: str, limit: int) -> list:
    """解析Bing搜索结果"""
    results = []
    # 每个结果在 <li class="b_algo"> 中
    blocks = re.split(r'<li\s[^>]*class="b_algo"', html)

    for block in blocks[1:]:
        if len(results) >= limit:
            break

        # 标题: <h2 ...><a ...>标题</a></h2>
        h2_match = re.search(r'<h2[^>]*>(.*?)</h2>', block, re.DOTALL)
        if not h2_match:
            continue
        title = re.sub(r'<[^>]+>', '', h2_match.group(1)).strip()
        if not title:
            continue

        # 链接
        link_match = re.search(r'<a[^>]*href="(https?://[^"]+)"', block)
        link = link_match.group(1) if link_match else ""

        # 摘要: <p class="b_lineclamp...">...</p> 或 <p class="b_algoSlug">
        body = ""
        for p_pat in [r'<p[^>]*class="[^"]*b_lineclamp[^"]*"[^>]*>(.*?)</p>',
                       r'<p[^>]*class="[^"]*b_algoSlug[^"]*"[^>]*>(.*?)</p>',
                       r'<p[^>]*>(.*?)</p>']:
            p_match = re.search(p_pat, block, re.DOTALL)
            if p_match:
                body = re.sub(r'<[^>]+>', '', p_match.group(1)).strip()
                if len(body) > 20:
                    break

        if title and title not in [r['title'] for r in results]:
            results.append({"title": title, "body": body[:300], "href": link})

    return results


def search_and_summarize(query: str, persona_name: str = "") -> str:
    """搜索并返回适合注入AI对话的简洁结果"""
    raw = search_web(query, max_results=5)
    if "未找到" in raw or "不可用" in raw or not raw:
        return raw if raw else "搜索暂时不可用"
    if len(raw) > 1500:
        raw = raw[:1500] + "\n...(已截断)"
    return raw
