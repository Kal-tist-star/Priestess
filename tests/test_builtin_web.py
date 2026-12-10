# -*- coding: utf-8 -*-
"""上网工具（web_search / open_url）—— 假网络钉全链（2026-10-27）

纪律与 test_tools_spec.py 同款：网络一律不打真（monkeypatch `_http_get`），
钉的是"给定一页 HTML，她能不能读出能用的结果"和"该拒的地址一个不放进来"。

变异方式（应让对应条变红）:
  G-W1: SSRF 闸放行 localhost / 127.x / 192.168.x / file:// —— 内网裸奔
  G-W2: 搜索引擎全挂时返回 done 的空列表 —— 她对着空气说"查到了"
  G-W3: 必应挂了不换百度兜底 —— 单引擎单点
  G-W4: 正文不截断 —— 4000 字限额烧 token
  G-W5: <script> 内容混进正文 —— 模型读到的是 JS 不是文章
  G-W6: 空正文（要登录的页）返回 done —— 她把空页当成功汇报
"""

import asyncio

import pytest

from src.tools import builtin_web as bw
from src.tools.spec import (
    DANGER_SAFE,
    GROUP_WEB,
    ToolContext,
    ToolResult,
    execute,
)


def _run(coro):
    return asyncio.run(coro)


_CTX = ToolContext(persona_name="大肥鱼", contact_id="owner:大肥鱼")

_BING_HTML = """
<html><body>
<ol>
 <li class="b_algo"><h2><a href="https://example.com/a">第一个结果</a></h2>
   <div class="b_caption"><p>这是第一条的摘要内容。</p></div></li>
 <li class="b_algo"><h2><a href="https://example.com/b">第二个结果</a></h2>
   <div class="b_caption"><p>第二条摘要。</p></div></li>
</ol>
</body></html>
"""

_BAIDU_HTML = """
<html><body>
<div class="result c-container"><h3><a href="https://example.com/x">百度第一条</a></h3>
  <span class="c-abstract">百度摘要内容在这里。</span></div>
<div class="result c-container"><h3><a href="https://example.com/y">百度第二条</a></h3>
  <span class="c-abstract">另一条摘要。</span></div>
</body></html>
"""

_PAGE_HTML = """
<html><head><title>测试文章</title><style>body{color:red}</style></head>
<body>
<script>var tracking = "should_not_appear";</script>
<article><h1>正文标题</h1><p>这是正文第一段。</p><p>这是正文第二段。</p></article>
</body></html>
"""


@pytest.fixture(autouse=True)
def _fresh_session(monkeypatch):
    """每个用例拿干净的连接池（模块级 Session 与测试无关）。"""
    monkeypatch.setattr(bw, "_SESSION", None)
    yield
    bw._SESSION = None


@pytest.fixture(autouse=True)
def _fixture_hostname(monkeypatch):
    import socket

    def resolve(host, port):
        assert host == "example.com"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


# ── G-W1 SSRF 闸 ────────────────────────────────────────────


@pytest.mark.parametrize("url", [
    "http://localhost:8420/admin",
    "http://127.0.0.1/x",
    "http://192.168.1.10/router",
    "http://10.0.0.5/",
    "http://172.16.0.1/",
    "file:///etc/passwd",
    "ftp://example.com/file",
])
def test_ssrf_blocked(url):
    assert bw.url_reject_reason(url), f"{url} 应被拒绝"


@pytest.mark.parametrize("url", [
    "https://example.com/page",
    "http://example.com/page",
])
def test_public_allowed(url):
    assert bw.url_reject_reason(url) == ""


def test_ssrf_dns_resolves_private(monkeypatch):
    """字面是域名、解析出来是内网 —— 一样拒（防 DNS 重绑定的最粗一挡）。"""
    import socket

    def fake_getaddrinfo(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("192.168.1.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert "内网" in bw.url_reject_reason("https://evil.example.com/steal")


# 198.18.0.0/15 是 RFC 2544 的基准测试段, 现实里被 Clash / Surge 这类 fake-ip
# 代理拿去当"域名 → 假地址"的映射池。2026-11-12 实测: 本机开着 fake-ip 时
# example.com 解析到 198.18.0.144, 旧口径把它算私网 → 所有 open_url 全被拒,
# 报"不许访问内网地址（example.com）"。这两条钉住: 假地址放行, 真内网照拒。
def test_fake_ip_literal_is_not_private():
    assert bw.url_reject_reason("https://198.18.0.144/x") == ""


def test_ssrf_dns_fake_ip_is_not_private(monkeypatch):
    """DNS 给出 fake-ip 段地址时放行 —— 这是 fake-ip 代理机器上的正常形态。"""
    import socket

    def fake_getaddrinfo(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 ("198.18.0.144", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    assert bw.url_reject_reason("https://example.com/page") == ""
    # 同一条解析链上给出真内网, 仍然要拒
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda host, port: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                             ("192.168.1.1", 0))])
    assert "内网" in bw.url_reject_reason("https://example.com/page")


@pytest.mark.parametrize(("addresses", "allowed"), [
    (["198.18.0.124", "2001:2::71"], True),
    (["2001:2::71"], False),
    (["198.18.0.124", "2001:2::71", "192.168.1.1"], False),
])
def test_dual_stack_proxy_dns(monkeypatch, addresses, allowed):
    import socket

    monkeypatch.setattr(socket, "getaddrinfo",
                        lambda *_: [(None, None, None, "", (ip, 0)) for ip in addresses])
    assert (bw.url_reject_reason("https://example.com/page") == "") == allowed


# ── web_search ──────────────────────────────────────────────


def test_search_bing_first(monkeypatch):
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        return 200, _BING_HTML

    monkeypatch.setattr(bw, "_http_get", fake_get)
    res = _run(bw._search({"query": "测试"}, _CTX))
    assert res.ok
    assert "第一个结果" in res.text and "example.com/a" in res.text
    assert "第二个结果" in res.text
    assert len(calls) == 1 and "bing.com" in calls[0]      # 必应成了就不打百度


def test_search_falls_back_to_baidu(monkeypatch):
    """G-W3：必应挂了必须换百度，而不是直接报失败。"""
    def fake_get(url, timeout):
        if "bing.com" in url:
            raise OSError("reset")
        return 200, _BAIDU_HTML

    monkeypatch.setattr(bw, "_http_get", fake_get)
    res = _run(bw._search({"query": "测试"}, _CTX))
    assert res.ok
    assert "百度第一条" in res.text


def test_search_all_engines_down_is_fail(monkeypatch):
    """G-W2：全挂要说"搜不了"，不是编一条空的成功。"""
    def fake_get(url, timeout):
        raise OSError("network dead")

    monkeypatch.setattr(bw, "_http_get", fake_get)
    res = _run(bw._search({"query": "测试"}, _CTX))
    assert not res.ok
    assert "搜不了" in res.text


def test_search_unparsable_page_is_fail(monkeypatch):
    """结构变了（解析出 0 条）与连不上同一条路：fail 说人话。"""
    monkeypatch.setattr(bw, "_http_get", lambda url, t: (200, "<html></html>"))
    res = _run(bw._search({"query": "测试"}, _CTX))
    assert not res.ok and "搜不了" in res.text


def test_search_empty_query_is_fail():
    res = _run(bw._search({"query": "   "}, _CTX))
    assert not res.ok and "query" in res.text


def test_search_registered_safe_web():
    """规格自检：safe 级、web 组、schema 能过 ToolSpec.validate。"""
    from src.tools.spec import build_registry
    reg = build_registry()
    spec = reg.get("web_search")
    assert spec is not None
    assert spec.danger == DANGER_SAFE and spec.group == GROUP_WEB
    assert reg.get("open_url") is not None


# ── open_url ────────────────────────────────────────────────


def test_open_url_extracts_text(monkeypatch):
    monkeypatch.setattr(bw, "_http_get", lambda url, t: (200, _PAGE_HTML))
    res = _run(bw._open_url({"url": "https://example.com/a"}, _CTX))
    assert res.ok
    assert "正文第一段" in res.text and "测试文章" in res.text
    assert "should_not_appear" not in res.text            # G-W5
    assert "color:red" not in res.text


def test_open_url_truncates(monkeypatch):
    """G-W4：超长正文截到 _OUT_CHARS，不能整页灌给模型。"""
    big = "<html><body>" + "字" * (bw._OUT_CHARS * 3) + "</body></html>"
    monkeypatch.setattr(bw, "_http_get", lambda url, t: (200, big))
    res = _run(bw._open_url({"url": "https://example.com/big"}, _CTX))
    assert res.ok
    body = res.text.split("\n", 1)[1]
    assert len(body) <= bw._OUT_CHARS + 30                # 截断提示的那一行
    assert "截断" in res.text


def test_open_url_empty_page_is_fail(monkeypatch):
    """G-W6：要登录/空壳页是"没读到"，不是成功。"""
    monkeypatch.setattr(bw, "_http_get", lambda url, t: (200, "<html><body></body></html>"))
    res = _run(bw._open_url({"url": "https://example.com/empty"}, _CTX))
    assert not res.ok and "没读到正文" in res.text


def test_open_url_network_error_is_fail(monkeypatch):
    def fake_get(url, timeout):
        raise OSError("timeout")

    monkeypatch.setattr(bw, "_http_get", fake_get)
    res = _run(bw._open_url({"url": "https://example.com/dead"}, _CTX))
    assert not res.ok and "打不开" in res.text


def test_open_url_ssrf_refused():
    """闸在 handler 里也生效（模型直接给内网地址时不靠 handler 之外的一层）。"""
    res = _run(bw._open_url({"url": "http://127.0.0.1:8420/"}, _CTX))
    assert not res.ok and "打不开" in res.text


# ── 走正式 execute()（闸门 + 审计同一口径） ───────────────────


def test_execute_through_registry(monkeypatch):
    from src.tools import spec as ts

    monkeypatch.setattr(bw, "_http_get", lambda url, t: (200, _BING_HTML))
    reg = ts.build_registry()
    spec = reg.get("web_search")
    assert spec is not None
    res = _run(execute(spec, {"query": "测试"}, _CTX))
    assert isinstance(res, ToolResult)
    assert res.ok and "第一个结果" in res.text

def test_phone_reader_keeps_only_bound_foreground_app(monkeypatch):
    from src.services import phone_feed
    replies = iter(["mCurrentFocus=Window{123 u0 tv.danmaku.bili/.Video}",
                    '<hierarchy><node package="tv.danmaku.bili" text="视频标题"/>'
                    '<node package="com.android.systemui" text="私密通知"/></hierarchy>'])
    monkeypatch.setattr(phone_feed, "_adb", lambda binary, args: next(replies))
    text = phone_feed.read_feed({"serial": "emulator-5554"})
    assert "视频标题" in text and "私密通知" not in text
