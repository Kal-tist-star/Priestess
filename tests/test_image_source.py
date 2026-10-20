"""B1 P3：找图源的纯函数解析（不联网）

网络实测见 `image_source.py` 的模块注释：danbooru 超时、safebooru 403、
百度 0 条、B站 412 —— 只有 wiki 与必应可用，所以这里只测**解析**，
不测请求（联网用例会让 CI 依赖墙外）。
"""

from __future__ import annotations


def test_parse_wiki_prefers_large_portrait_and_dedupes():
    from src.services.image_source import parse_wiki_html

    html = (
        '<img src="https://patchwiki.biligame.com/images/sr/6/6a/abc.png">'
        '<img src="https://patchwiki.biligame.com/images/sr/thumb/3/3f/abc.png/1800px-x.png">'
        '<img src="https://patchwiki.biligame.com/images/sr/7/7b/def.png">'
        '<img src="https://example.com/not-wiki.png">'
    )
    items = parse_wiki_html(html, limit=10)
    urls = [i["url"] for i in items]
    assert len(items) == 2
    assert urls[0].endswith("1800px-x.png")      # 立绘排前面
    assert items[0]["kind"] == "portrait"
    assert all("example.com" not in u for u in urls)


def test_parse_wiki_strips_query_string():
    from src.services.image_source import parse_wiki_html

    html = ('<img src="https://patchwiki.biligame.com/images/sr/6/6a/abc.png'
            '?imageMogr2/thumbnail/200x">')
    items = parse_wiki_html(html)
    assert items and items[0]["url"].endswith("abc.png")


def test_parse_wiki_respects_limit():
    from src.services.image_source import parse_wiki_html

    html = "".join(
        f'<img src="https://patchwiki.biligame.com/images/sr/{i}/aa/f{i}.png">'
        for i in range(30))
    assert len(parse_wiki_html(html, limit=5)) == 5


def test_parse_wiki_empty_input():
    from src.services.image_source import parse_wiki_html
    assert parse_wiki_html("") == []


def test_parse_bing_unescapes_and_dedupes():
    from src.services.image_source import parse_bing_html

    html = (
        'murl&quot;:&quot;https://img.example.com/a.jpg&quot;'
        'murl&quot;:&quot;https:\\/\\/img.example.com\\/b.jpg&quot;'
        'murl&quot;:&quot;https://img.example.com/a.jpg&quot;'
    )
    items = parse_bing_html(html, limit=10)
    urls = [i["url"] for i in items]
    assert urls == ["https://img.example.com/a.jpg",
                    "https://img.example.com/b.jpg"]
    assert all(i["source"] == "bing" for i in items)


def test_parse_bing_skips_non_http():
    from src.services.image_source import parse_bing_html

    html = 'murl&quot;:&quot;data:image/png;base64,xxx&quot;'
    assert parse_bing_html(html) == []


def test_search_candidates_merges_wiki_and_bing(monkeypatch):
    """wiki 不够时用必应补齐，且两路去重。"""
    from src.services import image_source

    monkeypatch.setattr(image_source, "fetch_wiki_candidates",
                        lambda *a, **k: [{"url": "u1", "source": "biligame", "kind": "portrait"}])
    monkeypatch.setattr(image_source, "fetch_bing_candidates",
                        lambda *a, **k: [{"url": "u1", "source": "bing", "kind": "unknown"},
                                         {"url": "u2", "source": "bing", "kind": "unknown"}])

    items = image_source.search_candidates("银狼", limit=5)
    assert [i["url"] for i in items] == ["u1", "u2"]


def test_download_image_writes_file(tmp_path, monkeypatch):
    from src.services import image_source

    class _Resp:
        def read(self):
            return b"PNGDATA"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(image_source.urllib.request, "urlopen",
                        lambda *a, **k: _Resp())
    dest = tmp_path / "sub" / "a.png"
    out = image_source.download_image("https://x/a.png", dest)
    assert out == dest and dest.read_bytes() == b"PNGDATA"
    assert not (tmp_path / "sub" / "a.png.part").exists()
