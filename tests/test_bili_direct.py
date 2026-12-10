# -*- coding: utf-8 -*-
"""内置直连摄入门禁 —— OpenBiliClaw 功能内嵌（2026-10-26）

钉四件事：
  G-BD1: wbi mixin 推导正确（tab 重排、取 32 位）
  G-BD2: 签名规范（wts 入参、!'()* 过滤、w_rid=md5(排序query+mixin)）
  G-BD3: B 站条目解析 → content_intake 规范形状（不编内容）
  G-BD4: 网络死 → fetch 空表不抛；ChainProvider 一环炸换下一环

变异方式:
  G-BD1: mixin 表改动（签名错 → B 站全部 -352 风控错）
  G-BD2: 过滤字符表删掉（签名错）
  G-BD3: 解析字段错位（拿到乱码内容进她的素材库）
  G-BD4: fetch 失败抛异常（拖 core）
"""

import hashlib
from urllib.parse import quote

from src.services.bili_direct import (
    BiliDirectProvider,
    _filter_value,
    _parse_items,
    mixin_key,
    sign_params,
)
from src.services.content_intake import ChainProvider


# ── G-BD1 · wbi mixin 推导 ───────────────────────────────────

def test_gbd1_mixin_key_deterministic_and_32():
    """同输入同输出、长度 32、来自 tab 重排（img+sub 拼接后按 tab 取）。

    钉死**完整 32 位输出**：只钉前几位时，tab 尾部被改（52→53）签名
    仍然错位但门禁不红（2026-10-26 变异 M-BD1 实证）。
    """
    img = "7cd084941338484aae1ad9425b84077c"
    sub = "4932caff0ff746eab6f01bf08b70ac45"
    m1 = mixin_key(img, sub)
    assert m1 == mixin_key(img, sub)
    raw = img + sub
    expect = "".join(raw[i] for i in
                     [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3,
                      45, 35, 27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39,
                      12, 38, 41, 13])  # 前 32 个 tab 项
    assert m1 == expect and len(m1) == 32


# ── G-BD2 · 签名规范 ─────────────────────────────────────────

def test_gbd2_sign_params_filters_and_hashes():
    m = "a" * 32
    out = sign_params({"ps": 12, "text": "去!看'(这)*片海"}, m, now=1700000000)
    assert out["wts"] == "1700000000"
    assert "!'(" not in out["text"] and ")*" not in out["text"]
    # 重算 md5 验证：过滤后的值、按 key 排序
    expect = {"ps": "12", "text": _filter_value("去!看'(这)*片海"),
              "wts": "1700000000"}
    query = "&".join(f"{quote(str(k), safe='')}"
                     f"={quote(expect[k], safe='')}" for k in sorted(expect))
    assert out["w_rid"] == hashlib.md5((query + m).encode()).hexdigest()


def test_gbd2b_w_rid_changes_with_params():
    """不同参数不同签名——签名真的在签内容，不是摆设。"""
    m = "a" * 32
    a = sign_params({"ps": 1}, m, now=1000)["w_rid"]
    b = sign_params({"ps": 2}, m, now=1000)["w_rid"]
    c = sign_params({"ps": 1}, m, now=2000)["w_rid"]
    assert a != b and a != c


# ── G-BD3 · 条目解析 ─────────────────────────────────────────

def _popular_fixture():
    return {"code": 0, "data": {"list": [
        {"bvid": "BV1xx", "title": "蓝色鲸鱼娘开箱",
         "desc": "全网最萌周边", "owner": {"name": "老哥"}},
        {"title": "没有bvid的也行"},
        "不是字典的直接丢",
    ]}}


def test_gbd3_parse_popular_to_normalized_shape():
    raw = BiliDirectProvider._to_raw(_popular_fixture()["data"]["list"][0])
    assert raw["platform"] == "bilibili"
    assert raw["title"] == "蓝色鲸鱼娘开箱"
    assert raw["desc"] == "全网最萌周边"
    assert raw["url"] == "https://www.bilibili.com/video/BV1xx"
    assert raw["author"] == "老哥"
    # 进 content_intake._normalize 后 title 必在（不编内容的底线）
    from src.services.content_intake import _normalize
    norm = _normalize(raw)
    assert norm and norm["title"] == "蓝色鲸鱼娘开箱"
    items = _parse_items(_popular_fixture())
    assert len(items) == 3   # 宽松收集，normalize 阶段才丢


# ── G-BD4 · 失败 noop 与链路 ─────────────────────────────────

def test_gbd4_network_dead_returns_empty(monkeypatch):
    import src.services.bili_direct as bd

    def dead(url, params=None, timeout=(3, 8)):
        return None
    monkeypatch.setattr(bd, "_get_json", dead)
    monkeypatch.setattr(bd, "_get_mixin", lambda: None)
    p = BiliDirectProvider()
    assert p.fetch(3) == []          # 不抛
    assert p.available() is True     # 内嵌能力恒"在"


def test_gbd4b_chain_falls_through_on_dead_provider(monkeypatch):
    class Dead:
        def available(self):
            return True

        def fetch(self, limit):
            raise RuntimeError("网络炸了")
    class Alive:
        def available(self):
            return True

        def fetch(self, limit):
            return [{"title": "排行榜单", "desc": "兜底内容"}]
    chain = ChainProvider([Dead(), Alive()])
    items = chain.fetch(3)
    assert items and items[0]["title"] == "排行榜单"


def test_public_clip_passes_actual_download_to_media_pipeline(monkeypatch):
    from src.services import bili_direct as bili, qq_media
    responses = iter([
        {"data": {"title": "测试视频", "pages": [{"cid": 89, "page": 2, "part": "二"}]}},
        {"data": {"durl": [{"url": "https://sample.bilivideo.com/media", "size": 4}]}},
    ])
    monkeypatch.setattr(bili, "_get_json", lambda *_: next(responses))

    class Response:
        status_code = 200
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def iter_content(self, _):
            yield b"demo"

    from types import SimpleNamespace
    monkeypatch.setattr(bili, "_session", lambda: SimpleNamespace(get=lambda *_a, **_kw: Response()))
    def verify(path, kind):
        assert path.read_bytes() == b"demo" and kind == "video"
        return "画面内容"
    monkeypatch.setattr(qq_media, "describe_file", verify)
    assert bili.watch_public_clip("https://www.bilibili.com/video/BV1234567890", 2) == (
        "测试视频 · P2 二\n画面内容")
