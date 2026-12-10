# -*- coding: utf-8 -*-
"""B1 P4 —— 表情包时机 / 频控 / 三件套标注 / 看懂

门禁编号对齐设计文档 §11：
  G-15  时机与频控（不该发的时候绝不注入，该发的时候只给几个候选）
  G-16  标注缺失回退到"文件名即 tag + 一句通用描述"（P4 之前行为等价）

每一条都写法是"改坏必须变红"：
  - G-15 的变异方式 = 删掉 stranger 分支 / 把 `< 3` 改成 `<= 3`；
  - G-16 的变异方式 = 让 `load_sticker_meta` 永远返回 `{}`。
"""
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.services import sticker_service as svc  # noqa: E402


def test_recommendations_only_show_offered_stickers(fake_stickers, monkeypatch):
    monkeypatch.setattr(svc, "recommend_sticker", lambda **_: "happy")
    text = svc.get_sticker_recommendation_text(persona="测试", tags=["sleep"])
    assert "[sticker:sleep]" in text
    assert "[sticker:happy]" not in text
    assert not svc.get_sticker_recommendation_text(persona="测试", tags=["missing"])


def test_companion_keeps_text_when_limiting_stickers():
    text = "这句在前[表情包:meh]\n这句在后[sticker:greet]"
    assert svc.limit_reply_stickers(text, True) == "这句在前[表情包:meh]\n这句在后"
    assert svc.limit_reply_stickers(text, False) == "这句在前\n这句在后"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """把落盘目录钉到 tmp，并清掉两级缓存（否则跨用例串味）"""
    root = tmp_path / "data"
    (root / "memories").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(svc, "data_root", lambda: root)
    svc._meta_cache.clear()
    svc.invalidate_cache()
    yield root
    svc._meta_cache.clear()


@pytest.fixture
def fake_stickers(tmp_path, monkeypatch):
    """造一个只有两张图的小图库，可挂 stickers.json"""
    book = tmp_path / "stickers" / "测试"
    book.mkdir(parents=True)
    (book / "happy.png").write_bytes(b"not-a-real-png")
    (book / "sleep.png").write_bytes(b"not-a-real-png")
    monkeypatch.setattr(svc, "STICKERS_DIR", tmp_path / "stickers")
    # PACKS_DIR 在导入期就绑成了真实路径，不一起换掉的话真实梗图库会漏进用例
    monkeypatch.setattr(svc, "PACKS_DIR", tmp_path / "stickers" / "_packs")
    svc._meta_cache.clear()
    svc._pack_cache.clear()
    svc.invalidate_cache()
    yield book
    svc._meta_cache.clear()


# ── G-15 时机与频控 ──────────────────────────────────────────────

def test_g15_stranger_never_offers():
    """刚认识就不发表情包 —— 这是"距离感"的硬线，不是概率"""
    assert svc.should_offer_sticker(
        relation_stage="stranger", mood="calm", user_emotion="",
        last_sticker_turn=-999, turn_index=100, got_image=False, roll=0.0,
    ) is False


def test_g15_negative_mood_never_offers():
    """心情 cold/annoyed 时不发图：这种时候发表情包像在演"""
    for mood in ("cold", "annoyed"):
        assert svc.should_offer_sticker(
            relation_stage="friend", mood=mood, user_emotion="",
            last_sticker_turn=-999, turn_index=100, got_image=False, roll=0.0,
        ) is False


def test_g15_three_turn_gap():
    """连发抑制：距上次发图不足 3 轮不发"""
    assert svc.should_offer_sticker(
        relation_stage="friend", mood="calm", user_emotion="",
        last_sticker_turn=97, turn_index=99, got_image=False, roll=0.0,
    ) is False
    assert svc.should_offer_sticker(
        relation_stage="friend", mood="calm", user_emotion="",
        last_sticker_turn=97, turn_index=100, got_image=False, roll=0.0,
    ) is True


def test_g15_turn_reset_correction():
    """重启后 turn 从 0 数，last_sticker_turn 却是上一进程的绝对值

    不校正的话 `turn - last` 恒为负，"连发抑制"永久失效。
    """
    assert svc.should_offer_sticker(
        relation_stage="friend", mood="calm", user_emotion="",
        last_sticker_turn=500, turn_index=1, got_image=False, roll=0.0,
    ) is True


def test_g15_got_image_overrides():
    """对方刚发了图 —— 回一张是对话礼节，可以压过概率"""
    assert svc.should_offer_sticker(
        relation_stage="friend", mood="calm", user_emotion="",
        last_sticker_turn=-999, turn_index=10, got_image=True, roll=0.99,
    ) is True


def test_g15_roll_against_frequency():
    """概率是可调参数：roll 落在频率之内才发"""
    kwargs = dict(relation_stage="friend", mood="calm", user_emotion="",
                  last_sticker_turn=-999, turn_index=10, got_image=False,
                  freq=0.3)
    assert svc.should_offer_sticker(roll=0.29, **kwargs) is True
    assert svc.should_offer_sticker(roll=0.31, **kwargs) is False
    assert svc.should_offer_sticker(roll=0.99, freq=0.0, **{k: v for k, v in kwargs.items() if k != "freq"}) is False


def test_g15_decision_is_deterministic():
    """同一个 (persona, turn) 必须给同一个答案

    用 random 的话每构建一次 prompt 决定就变：G-11 快照会红，线上重试还会
    莫名多一张图。
    """
    kwargs = dict(relation_stage="friend", mood="calm", user_emotion="",
                  last_sticker_turn=-999, turn_index=7, got_image=False,
                  persona="银狼", freq=0.5)
    first = svc.should_offer_sticker(**kwargs)
    for _ in range(5):
        assert svc.should_offer_sticker(**kwargs) is first


# ── G-16 三件套标注与回退 ───────────────────────────────────────

def test_g16_happy_path_reads_json(fake_stickers):
    """有 stickers.json 时按标注读，描述不是文件名"""
    (fake_stickers / "stickers.json").write_text(
        '{"tags": {"happy": {"emotion": ["happy"], '
        '"description": "银狼眯着眼笑", "recommendation": "开心时"}}}',
        encoding="utf-8")
    svc._meta_cache.clear()
    meta = svc.load_sticker_meta("测试")
    assert meta["happy"]["description"] == "银狼眯着眼笑"
    assert meta["happy"]["emotion"] == ["happy"]
    assert meta["happy"]["recommendation"] == "开心时"


def test_g16_missing_json_falls_back(fake_stickers):
    """没有标注文件 = P4 之前的行为：文件名即 tag + 一句通用描述"""
    meta = svc.load_sticker_meta("测试")
    assert set(meta) == {"happy", "sleep"}
    assert meta["happy"]["description"] == svc._FALLBACK_DESC["happy"]
    assert meta["happy"]["emotion"] == []


def test_g16_partial_json_fills_missing_tags(fake_stickers):
    """只标了一部分也要能用：缺的 tag 用回退描述补上"""
    (fake_stickers / "stickers.json").write_text(
        '{"tags": {"happy": {"description": "只标了这个"}}}', encoding="utf-8")
    svc._meta_cache.clear()
    meta = svc.load_sticker_meta("测试")
    assert meta["happy"]["description"] == "只标了这个"
    assert meta["sleep"]["description"] == svc._FALLBACK_DESC["sleep"]


# ── 看懂对方发的图 ──────────────────────────────────────────────

def test_understand_sticker_hit(fake_stickers):
    (fake_stickers / "stickers.json").write_text(
        '{"tags": {"happy": {"emotion": ["happy"], '
        '"description": "Q版角色捧着一颗金色爱心，微笑"}}}',
        encoding="utf-8")
    svc._meta_cache.clear()
    got = svc.understand_sticker("Q版角色捧着一颗金色爱心，微笑", "测试")
    assert got is not None
    assert got["tag"] == "happy"
    assert got["score"] >= 0.9


def test_understand_sticker_miss_returns_none(fake_stickers):
    """不像就明确说"没认出来" —— 猜错比认不出更难收场"""
    (fake_stickers / "stickers.json").write_text(
        '{"tags": {"happy": {"description": "Q版角色捧着爱心微笑"}}}',
        encoding="utf-8")
    svc._meta_cache.clear()
    assert svc.understand_sticker("一张建筑工地的施工照片", "测试") is None
    assert svc.understand_sticker("", "测试") is None


# ── 候选收窄 ────────────────────────────────────────────────────

def test_resolve_sticker_tags_is_narrow(fake_stickers):
    """只给 3-5 个候选，别把 20 个 tag 全塞进 prompt"""
    tags = svc.resolve_sticker_tags("测试", user_emotion="happy", limit=1)
    assert tags == ["happy"]
    tags = svc.resolve_sticker_tags("测试", limit=10)
    assert len(tags) <= 10
    assert set(tags) <= {"happy", "sleep"}


# ── 使用记录与冷却 ──────────────────────────────────────────────

def test_iter_sticker_tags():
    assert svc.iter_sticker_tags("好啊[sticker:smug]加上这个[表情包:Happy]") == ["smug", "happy"]
    assert svc.iter_sticker_tags("没有标签") == []
    assert svc.iter_sticker_tags(None) == []


def test_note_sticker_used_roundtrip(isolated):
    svc.note_sticker_used("银狼", "smug", contact_id="qq:1", turn_index=5)
    svc.note_sticker_used("银狼", "happy", contact_id="qq:1", turn_index=9)
    usage = svc.load_usage("银狼")
    assert usage["turn"] == 9
    assert usage["last_sticker_turn"] == 9
    assert [r["tag"] for r in usage["recent"]] == ["smug", "happy"]


def test_cooldown_is_per_tag_and_per_contact(isolated):
    from datetime import datetime, timedelta

    now = datetime(2026, 10, 21, 12, 0, 0)
    svc.note_sticker_used("银狼", "smug", contact_id="qq:1", now=now)
    assert svc.sticker_on_cooldown("银狼", "smug", "qq:1", now=now) is True
    # 同一个人的别的图不受影响
    assert svc.sticker_on_cooldown("银狼", "happy", "qq:1", now=now) is False
    # 换个人也不算重复 —— 一个人刚看过不代表另一个人看过
    assert svc.sticker_on_cooldown("银狼", "smug", "qq:2", now=now) is False
    # 6 小时后解禁
    later = now + timedelta(hours=6, seconds=1)
    assert svc.sticker_on_cooldown("银狼", "smug", "qq:1", now=later) is False


def test_offer_is_read_only(isolated):
    """prompt 每轮都构建，这里写盘会把 data/ 刷烂"""
    svc.offer_sticker_for_prompt(persona="银狼")
    assert not (isolated / "memories" / "银狼_sticker.json").exists()


def test_turn_only_advances_on_reply(isolated):
    """轮次在"回复落地"时前进，不在构建 prompt 时前进

    否则同一轮里构建两次 prompt，连发抑制和概率掷骰都会漂移。
    """
    assert svc.offer_sticker_for_prompt(persona="银狼")["turn_index"] == 1
    assert svc.offer_sticker_for_prompt(persona="银狼")["turn_index"] == 1
    assert svc.bump_sticker_turn("银狼") == 1
    assert svc.offer_sticker_for_prompt(persona="银狼")["turn_index"] == 2


# ── 接进 PromptBuilder ──────────────────────────────────────────

def _build(**kw):
    from src.core.prompt_builder import PromptBuilder
    return PromptBuilder.build("你是银狼。", "银狼", **kw)


def test_prompt_injects_sticker_only_when_offered(monkeypatch):
    monkeypatch.setattr(
        svc, "offer_sticker_for_prompt",
        lambda **kw: {"offer": False, "tags": [], "turn_index": 1})
    assert "表情包使用指南" not in _build()

    monkeypatch.setattr(
        svc, "offer_sticker_for_prompt",
        lambda **kw: {"offer": True, "tags": ["smug"], "turn_index": 2})
    text = _build()
    assert "表情包使用指南" in text
    assert "[sticker:smug]" in text


def test_prompt_kaomoji_is_not_emoji():
    """emoji 纪律原来会被模型泛化成"少用符号"，把颜文字一起压掉"""
    text = _build()
    assert "颜文字" in text
    assert "不受此限" in text


# ── 真实素材自检：文件名与标注不许再对不上 ────────────────────

def test_g16c_real_assets_match_their_annotations():
    """真实图库里每个 tag 都必须有标注，且标注不许挂在不存在的 tag 上

    2026-10-21 的教训：4 个文件名和画面内容不符（sleep 与 love 字节相同、
    angry_2 其实是举钞票、firefly 的 love 是萨姆机甲、sad 是闭眼微笑）。
    那次的根因不是标注写错，而是**没有人检查文件名与标注是否同一套**。
    以后改素材名忘了改 JSON（或反过来），这条会红。
    """
    checked = 0
    for persona in ("银狼", "流萤"):
        installed = set(svc._get_stickers_for_persona(persona))
        if not installed:
            continue
        meta = svc.load_sticker_meta(persona)
        assert installed == set(meta), (
            f"{persona}: 文件里的 tag 与 stickers.json 的 key 不一致\n"
            f"  只在文件里: {sorted(installed - set(meta))}\n"
            f"  只在 JSON 里: {sorted(set(meta) - installed)}")
        for tag, item in meta.items():
            assert item.get("description"), f"{persona}/{tag} 缺 description"
            assert item.get("emotion"), f"{persona}/{tag} 缺 emotion"
            assert item.get("recommendation"), f"{persona}/{tag} 缺 recommendation"
        checked += 1
    assert checked >= 1, "一个表情包目录都没扫到，说明 assets/stickers 路径变了"


# ── 共用梗图库（pack）──────────────────────────────────────────

def test_g16d_pack_tags_are_namespaced_and_complete():
    """梗图库的 tag 必须带包前缀、文件必须存在、三件套必须齐

    命名空间是硬要求：梗图和人设自画像都叫 ``happy`` 的话，"她发的是自己的脸
    还是别人的梗图"就分不出来了，换素材时也没法只换一边。
    """
    packs = svc._scan_packs()
    assert packs, "没扫到共用梗图库（assets/stickers/_packs）"
    meta = svc.load_pack_meta()
    assert set(packs) == set(meta), "梗图库的文件与 stickers.json 不是同一套"
    for tag, files in packs.items():
        assert tag.startswith("bqb_"), f"{tag} 少了梗图库前缀"
        assert files and all(os.path.exists(f) for f in files), f"{tag} 的图不见了"
        item = meta[tag]
        assert item["description"], f"{tag} 缺 description"
        assert item["emotion"], f"{tag} 缺 emotion"
        assert item["recommendation"], f"{tag} 缺 recommendation"


def test_g16e_pack_is_shared_by_every_persona():
    """梗图库是共用的：流萤自己只有 4 张脸，也不该没有反应图可发"""
    pack_tags = set(svc._scan_packs())
    for persona in ("银狼", "流萤"):
        assert pack_tags <= set(svc._get_stickers_for_persona(persona))
    # 反过来：人设自有 tag 不许因为并库而消失
    assert "cool" in svc._get_stickers_for_persona("银狼")
    assert "sam" in svc._get_stickers_for_persona("流萤")


def test_underscore_tag_roundtrip():
    """带下划线的 tag 要能被解析（老正则会在下划线处截断成 ``bqb``）"""
    clean, paths = svc.parse_stickers("好耶 [sticker:bqb_deyi] 就这样", "银狼")
    assert "[sticker:" not in clean
    assert len(paths) == 1 and os.path.exists(paths[0])
    assert svc.iter_sticker_tags("[sticker:bqb_deyi]") == ["bqb_deyi"]
    assert svc.strip_sticker_tags("[sticker:bqb_deyi] 嗯") == "嗯"


def test_pack_still_visible_after_meta_cache_hit():
    """缓存命中那条返回路径也要合并梗图库

    ``load_sticker_meta`` 有两条 return（缓存命中 / 重新解析）。只在其中一条里
    合并的话，第二次调用梗图库就凭空消失 —— 表现出来是"她发着发着不会用梗图了"。
    """
    first = set(svc.load_sticker_meta("银狼"))
    second = set(svc.load_sticker_meta("银狼"))
    assert first == second
    assert any(t.startswith("bqb_") for t in second)

