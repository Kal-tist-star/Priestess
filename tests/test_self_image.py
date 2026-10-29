"""B1 P3 门禁：自我形象 / 换头像三道闸门 / 找图 / 硬边界清单

每条用例都对应设计文档 §11 里的一条门禁（编号见 docstring），并且都写了
"把它改坏要怎么变红"的思路 —— 这些用例存在的意义是**以后手贱改回来会立刻
被抓住**，而不是覆盖率好看。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest


# ── 工具 ──────────────────────────────────────────────────────

def _make_png(path: Path, size=(300, 300)) -> Path:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, (200, 210, 230, 255)).save(path)
    return path


@pytest.fixture()
def store(tmp_path):
    from src.services.persona_self import PersonaSelf
    return PersonaSelf("银狼", path=tmp_path / "银狼_self.json")


@pytest.fixture()
def gate(store):
    from src.services.avatar_gate import AvatarGate
    # 间隔设 0：本文件里除了 G-14，其余用例都不该被"不到七天"挡住
    return AvatarGate(store, describer=lambda p, q: "是\n银色长发，蓝色挑染，银灰瞳，非真人",
                      min_interval_days=0)


# ── G-13 身份闸门 ─────────────────────────────────────────────

def test_g13_identity_gate_rejects_wrong_person(store, tmp_path):
    """视觉模型说"不像" → 不许换。变异方式：把 _decode_first_line 恒返回 True。"""
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "wrong.png")
    gate = AvatarGate(store, describer=lambda p, q: "否\n这是紫发红瞳的另一个角色",
                      min_interval_days=0)
    result = gate.approve(str(img), "换了张新壁纸当头像")
    assert result["ok"] is False
    assert result["stage"] == "identity"
    assert store.current_avatar == ""


def test_g13b_identity_gate_blocks_when_vision_silent(store, tmp_path):
    """视觉模型返空 → 不放行（宁可这次不换，也不"没审核算通过"）。"""
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "silent.png")
    gate = AvatarGate(store, describer=lambda p, q: "", min_interval_days=0)
    result = gate.approve(str(img), "这张看着挺像我")
    assert result["ok"] is False
    assert result["stage"] == "identity"


def test_g13b2_identity_gate_reads_decorated_verdict(store, tmp_path):
    """视觉模型爱加装饰（`**是**` / `1. 是`）—— 判读要能剥掉再看。

    实测事故（2026-10-29）：预算不够时正文为空，闸门永远"没给出明确结论"，
    她连着 5 次换不了头像。修完预算后正文回来了，但格式是 markdown，
    这里把"装饰不影响判读"钉住。
    """
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "decorated.png")
    for answer in ("**是**\n银色长发、银灰瞳，非真人",
                   "1. 是\n2. 银色长发、银灰瞳，非真人",
                   "「是」\n银色长发、银灰瞳，非真人"):
        gate = AvatarGate(store, describer=lambda p, q, a=answer: a,
                          min_interval_days=0)
        result = gate.approve(str(img), f"换一个（{answer[:4]}）")
        assert result["ok"] is True, answer
        # 全过时 stage 是 "all"；被拦才停在具体那道闸门
        assert result["stage"] == "all", answer


def test_g13c_unlocked_persona_skips_identity_but_keeps_other_gates(tmp_path):
    """没登记 identity 的人设：跳过"像不像"，理由与尺寸仍然管。"""
    from src.services.avatar_gate import AvatarGate
    from src.services.persona_self import PersonaSelf

    other = PersonaSelf("陌生人设", path=tmp_path / "x_self.json")
    img = _make_png(tmp_path / "any.png")
    gate = AvatarGate(other, describer=lambda p, q: "否\n随便", min_interval_days=0)
    assert gate.approve(str(img), "这个理由够长了吧")["ok"] is True

    small = _make_png(tmp_path / "small.png", size=(80, 80))
    assert gate.approve(str(small), "这个理由也够长")["stage"] == "size"


def test_g13d_identity_question_carries_calibrated_features(store):
    """提问里必须带上校准过的发色/瞳色 —— 否则模型只能瞎猜。"""
    seen = {}

    def _describer(path, prompt):
        seen["prompt"] = prompt
        return "是\nok"

    from src.services.avatar_gate import AvatarGate
    gate = AvatarGate(store, describer=_describer, min_interval_days=0)
    clause = store.identity_clause()
    assert "银" in clause and "蓝" in clause and "银灰" in clause
    gate.check_identity("/tmp/whatever.png")
    assert "银" in seen["prompt"] and "蓝色挑染" in seen["prompt"]


# ── G-14 频率闸门 ─────────────────────────────────────────────

def test_g14_frequency_blocks_within_seven_days(store, tmp_path):
    """七天内不许再换。变异方式：把 AVATAR_MIN_INTERVAL_DAYS 改成 0。"""
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "a.png")
    gate = AvatarGate(store, describer=lambda p, q: "是\nok", min_interval_days=0)
    assert gate.approve(str(img), "第一次换头像")["ok"] is True

    strict = AvatarGate(store, describer=lambda p, q: "是\nok")
    blocked = strict.approve(str(img), "隔一天又想换")
    assert blocked["ok"] is False
    assert blocked["stage"] == "frequency"
    assert blocked["days_left"] > 6


def test_g14b_frequency_allows_after_window(store, tmp_path):
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "a.png")
    gate = AvatarGate(store, describer=lambda p, q: "是\nok", min_interval_days=0)
    gate.approve(str(img), "第一次换头像", now=datetime(2026, 10, 1, 12, 0, 0))

    later = datetime(2026, 10, 9, 12, 0, 0)
    assert gate.approve(str(img), "一周后换风格", now=later)["ok"] is True


def test_g14c_reason_is_a_semantic_gate_not_a_format_gate(store, tmp_path):
    """理由太短直接拒，且**在视觉调用之前**拒（省一次花钱的确认）。"""
    from src.services.avatar_gate import AvatarGate

    calls = {"n": 0}

    def _describer(path, prompt):
        calls["n"] += 1
        return "是\nok"

    img = _make_png(tmp_path / "a.png")
    gate = AvatarGate(store, describer=_describer, min_interval_days=0)
    result = gate.approve(str(img), "好")
    assert result["ok"] is False
    assert result["stage"] == "reason"
    assert calls["n"] == 0


# ── 尺寸闸门 ──────────────────────────────────────────────────

def test_size_gate_rejects_tiny_images(store, tmp_path):
    from src.services.avatar_gate import AvatarGate

    img = _make_png(tmp_path / "icon.png", size=(160, 160))
    gate = AvatarGate(store, describer=lambda p, q: "是\nok", min_interval_days=0)
    result = gate.approve(str(img), "这张图挺合适的")
    assert result["ok"] is False
    assert result["stage"] == "size"


def test_size_gate_accepts_missing_file_as_failure(store):
    from src.services.avatar_gate import AvatarGate

    gate = AvatarGate(store, describer=lambda p, q: "是\nok", min_interval_days=0)
    result = gate.evaluate("/definitely/not/here.png")
    assert result["ok"] is False
    assert result["stage"] == "size"


# ── 状态层 ────────────────────────────────────────────────────

def test_set_avatar_records_history_and_clears_candidate(store, tmp_path):
    first = _make_png(tmp_path / "1.png")
    second = _make_png(tmp_path / "2.png")
    store.add_candidate(str(second), source="wiki", reason="看着像我")
    store.set_avatar(str(first), "第一次换头像", source="local",
                     now=datetime(2026, 10, 1, 12, 0, 0))
    store.set_avatar(str(second), "一周后换了张", source="web",
                     now=datetime(2026, 10, 9, 12, 0, 0))

    data = __import__("json").loads(store.path.read_text(encoding="utf-8"))
    assert data["avatar"]["current"] == str(second)
    assert len(data["avatar_history"]) == 1
    assert data["avatar_history"][0]["reason"] == "第一次换头像"
    # 用掉的那张不该还留在候选池里
    assert all(c["path"] != str(second) for c in store.candidates)


def test_set_avatar_rejects_empty_reason(store, tmp_path):
    with pytest.raises(ValueError):
        store.set_avatar(str(_make_png(tmp_path / "a.png")), "  ")


def test_candidates_are_deduped_and_capped(store, tmp_path):
    from src.services.persona_self import MAX_CANDIDATES
    for i in range(MAX_CANDIDATES + 5):
        store.add_candidate(str(tmp_path / f"{i}.png"), source="bing")
    store.add_candidate(str(tmp_path / "0.png"), source="bing")  # 重复
    assert len(store.candidates) == MAX_CANDIDATES
    paths = [c["path"] for c in store.candidates]
    assert len(paths) == len(set(paths))


def test_current_avatar_path_falls_back_to_assets(tmp_path):
    from src.services.persona_self import PersonaSelf

    assets = tmp_path / "assets"
    assets.mkdir()
    _make_png(assets / "银狼.png", size=(64, 64))
    store = PersonaSelf("银狼", path=tmp_path / "self.json")
    assert store.current_avatar_path(fallback_dir=assets) == assets / "银狼.png"

    own = _make_png(tmp_path / "mine.png")
    store.set_avatar(str(own), "自己找的图")
    assert store.current_avatar_path(fallback_dir=assets) == own


def test_longnick_history(store):
    store.set_longnick("不会做游戏就不要做", reason="看完那个游戏")
    store.set_longnick("今天排位连跪", reason="心情不好")
    data = __import__("json").loads(store.path.read_text(encoding="utf-8"))
    assert data["longnick"] == "今天排位连跪"
    assert data["longnick_history"][0]["text"] == "不会做游戏就不要做"


# ── G-17（数据层）：GUI 该读到她自己的头像 ────────────────────

def test_g17_avatar_path_prefers_self_chosen(store, tmp_path):
    own = _make_png(tmp_path / "self.png")
    store.set_avatar(str(own), "自己换的")
    assert store.current_avatar_path() == own


# ── 全链路：找图 → 下载 → 三道闸门 → 生效 ─────────────────────

def test_refresh_avatar_from_web_end_to_end(store, tmp_path):
    """searcher/downloader 注入假件，全链路跑通且不碰网络。

    变异方式：把 ``gate.approve`` 换成直接 ``set_avatar`` → 断言"不过闸门也能
    换上"会立刻红（本用例只提供会通过的图，另有 G-13 守坏图）。
    """
    from src.services.avatar_gate import AvatarGate, refresh_avatar_from_web

    def _searcher(character, limit=6):
        assert character == "银狼"
        return [{"url": "https://example.invalid/a.png", "source": "biligame"}]

    def _downloader(url, dest):
        return _make_png(Path(dest), size=(400, 400))

    gate = AvatarGate(store, describer=lambda p, q: "是\n银发蓝挑染", min_interval_days=0)
    result = refresh_avatar_from_web(
        store, "银狼", "wiki 上翻到一张挺像的",
        searcher=_searcher, downloader=_downloader, gate=gate,
        workdir=tmp_path / "avatars")
    assert result["ok"] is True
    # 落盘文件名由序号决定（`candidate_0.png`），不是原始 URL 的名字
    assert store.current_avatar.endswith("candidate_0.png")


def test_refresh_avatar_from_web_no_candidates(store):
    from src.services.avatar_gate import refresh_avatar_from_web

    result = refresh_avatar_from_web(
        store, "银狼", "随便换个头像",
        searcher=lambda *a, **k: [], workdir=None)
    assert result["ok"] is False
    assert result["stage"] == "search"


def test_refresh_avatar_from_web_respects_frequency(store, tmp_path):
    """频率没过时**连图都不下** —— 变异方式：把 check_frequency 挪到下载之后。"""
    from src.services.avatar_gate import refresh_avatar_from_web

    called = {"n": 0}

    def _searcher(*a, **k):
        called["n"] += 1
        return []

    placeholder = _make_png(tmp_path / "placeholder.png")
    store.set_avatar(str(placeholder), "先占个位")

    result = refresh_avatar_from_web(store, "银狼", "还想再换一次",
                                     searcher=_searcher)
    assert result["ok"] is False
    assert result["stage"] == "frequency"
    assert called["n"] == 0


# ── G-15 跨实例刷新（2026-10-27）────────────────────────────────
# core 与工具各自 new 一个 PersonaSelf；写盘方不是读盘方时，缓存实例
# 必须按文件戳重载，否则"她换了头像，同步器看不见"。

def test_g15_external_avatar_write_is_visible_to_cached_instance(tmp_path):
    """变异：删掉 PersonaSelf._ensure_fresh 的文件戳比较 → 本用例红。"""
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    cached = PersonaSelf("银狼", path=path)
    tool = PersonaSelf("银狼", path=path)
    assert cached.avatar.get("current") == ""
    tool.set_avatar(str(tmp_path / "new.png"), "换张新头像")
    assert cached.avatar.get("current") == str(tmp_path / "new.png")


def test_g15b_external_longnick_and_status_are_visible(tmp_path):
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    cached = PersonaSelf("银狼", path=path)
    tool = PersonaSelf("银狼", path=path)
    tool.set_longnick("今天也在打排位")
    tool.set_status("busy")
    assert cached.longnick == "今天也在打排位"
    assert cached.status.get("kind") == "busy"


def test_g15c_setter_does_not_clobber_external_field(tmp_path):
    """A 还拿着空快照，B 先改了签名；A 再换头像时不能把签名写回空。"""
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    a = PersonaSelf("银狼", path=path)
    b = PersonaSelf("银狼", path=path)
    b.set_longnick("别写回空")
    a.set_avatar(str(tmp_path / "a.png"), "换个新头像")
    fresh = PersonaSelf("银狼", path=path)
    assert fresh.longnick == "别写回空"
    assert fresh.avatar.get("current") == str(tmp_path / "a.png")


def test_g15d_deleted_file_falls_back_to_defaults(tmp_path):
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    s = PersonaSelf("银狼", path=path)
    s.set_longnick("先写一句")
    assert s.longnick == "先写一句"
    path.unlink()
    assert s.longnick == ""


def test_g15e_status_setter_does_not_clobber_external_field(tmp_path):
    """set_status 不读任何属性，必须自己先刷新；否则会把外部签名写回空。"""
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    a = PersonaSelf("银狼", path=path)
    b = PersonaSelf("银狼", path=path)
    b.set_longnick("别写回空")
    a.set_status("busy")
    fresh = PersonaSelf("银狼", path=path)
    assert fresh.longnick == "别写回空"
    assert fresh.status.get("kind") == "busy"


def test_g15f_status_is_visible_without_reading_other_fields(tmp_path):
    """status 必须是第一个被读的字段 —— 不能靠 longnick 顺手刷新带出来。"""
    from src.services.persona_self import PersonaSelf

    path = tmp_path / "银狼_self.json"
    cached = PersonaSelf("银狼", path=path)
    tool = PersonaSelf("银狼", path=path)
    tool.set_status("busy")
    assert cached.status.get("kind") == "busy"


# ── G-16 换头像工具：同步函数不能 await（2026-10-27 真机崩）─────────

def test_g16_avatar_tool_without_image_path_does_not_await_dict(monkeypatch, tmp_path):
    """不给 image_path 时走 refresh_avatar_from_web（同步）—— 不能 await。

    真机证据：10:59:52 / 11:00:10 两次 `TypeError: object dict can't be
    used in 'await' expression`，每次还把事件循环阻塞 15 秒。
    """
    import asyncio
    from src.tools import builtin_qq
    from src.tools.spec import ToolContext
    import src.services.avatar_gate as ag

    seen = {}

    def _fake_refresh(store, character, reason):
        seen["character"] = character
        return {"ok": True, "avatar": {"current": str(tmp_path / "x.png")}}

    monkeypatch.setattr(ag, "refresh_avatar_from_web", _fake_refresh)

    class _Store:
        persona = "银狼"

    class _Sync:
        async def sync_once(self):
            return {"ok": True, "pushed": ["avatar"]}

    ctx = ToolContext(persona_name="银狼", persona_self=_Store(),
                      extras={"profile_sync": _Sync()})
    res = asyncio.run(builtin_qq._change_avatar(
        {"reason": "换个新头像"}, ctx))
    assert res.ok, res.text
    assert seen["character"] == "银狼"
    assert "自己找了张图" in res.text


def test_g16b_avatar_tool_offloads_both_sync_paths():
    """给图和上网找图两条同步链都必须进线程池，不许卡事件循环。"""
    import inspect
    from src.tools import builtin_qq

    src = inspect.getsource(builtin_qq._change_avatar)
    assert src.count("asyncio.to_thread") >= 2, \
        "换头像的同步调用没有全部挪到线程池，会阻塞事件循环"


# ── 视觉调用预算（2026-10-29 事故：max_tokens=300 被思考链吃光，正文变空串）──
# 原先在 tests/test_vision_budget.py；快档文件数上限 120 已满，合并到这里。

import sys as _vb_sys
from types import SimpleNamespace as _VbNS


class _VbFakeCfg:
    """替身 ConfigManager：只回答 describe_image_base64 会问的三件事。"""

    def __init__(self):
        self.config = _VbNS(
            deepseek_base_url="", deepseek_vision_model="deepseek-flash")

    def get_api_key(self, name):
        return "sk-test" if name == "deepseek" else ""


def _vb_install_fakes(monkeypatch, captured, content="是\n符合特征"):
    """把 ConfigManager 与 openai.OpenAI 都换成记账假件。"""
    from src.models import config as cfg_mod

    monkeypatch.setattr(cfg_mod, "ConfigManager", _VbFakeCfg)

    class _Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            msg = _VbNS(content=content, reasoning_content="")
            return _VbNS(choices=[_VbNS(message=msg, finish_reason="stop")])

    class _Chat:
        def __init__(self):
            self.completions = _Completions()

    class _OpenAI:
        def __init__(self, **kwargs):
            captured["_client"] = kwargs
            self.chat = _Chat()

    monkeypatch.setitem(_vb_sys.modules, "openai", _VbNS(OpenAI=_OpenAI))
    return captured


def test_g17a_vision_budget_leaves_room_for_reasoning(monkeypatch):
    """预算必须 ≥800 —— 300 会被思考链吃光，正文变空串。"""
    captured: dict = {}
    _vb_install_fakes(monkeypatch, captured)
    import src.services.vision_service as vs

    out = vs.describe_image_base64("iVBORw0KGgoAAAANSUhEUg==", prompt="是或否")
    assert out == "是\n符合特征"
    assert captured["model"] == "deepseek-flash"
    assert captured["max_tokens"] >= 800, f"预算 {captured['max_tokens']} 又掉回危险区"


def test_g17b_vision_uses_png_mime_for_png_payload(monkeypatch):
    """PNG 的 base64 前缀 iVBOR 要映射成 image/png，不然某些网关按 jpeg 解会歪。"""
    captured: dict = {}
    _vb_install_fakes(monkeypatch, captured)
    import src.services.vision_service as vs

    vs.describe_image_base64("iVBORw0KGgoAAAANSUhEUg==", prompt="x")
    parts = captured["messages"][0]["content"]
    url = next(p["image_url"]["url"] for p in parts if p["type"] == "image_url")
    assert url.startswith("data:image/png;base64,")
