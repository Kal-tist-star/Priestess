# -*- coding: utf-8 -*-
"""user_profile 提取防御门禁 —— 历史翻车句式回归钉(2026-09-21 脏数据清理批次)

历史脏数据(已清): name="起床"(「叫我起床就好」请求句式误抓) ·
city="道我住在"(代词混入) · hobbies=["游戏","打游戏"](包含重复)。
"""
import json

from src.services.user_profile import UserProfile


def _profile(tmp_path, seed=None):
    p = tmp_path / "银狼_user_profile.json"
    if seed is not None:
        p.write_text(json.dumps(seed, ensure_ascii=False), encoding="utf-8")
    return UserProfile("银狼", path=p), p


def test_g1_name_request_patterns_rejected():
    import pathlib
    import tempfile
    up = UserProfile("银狼", path=pathlib.Path(tempfile.mkdtemp()) / "p.json")
    # 历史翻车句式: 请求被当昵称
    assert up._extract_name("叫我起床就好") is None
    assert up._extract_name("叫我安静点就行") is None
    # 代词混入
    assert up._extract_name("我是你们的朋友") is None
    # 正常昵称仍然工作
    assert up._extract_name("我叫小明") == "小明"
    assert up._extract_name("叫我阿狼就好") == "阿狼"


def test_g2_city_garbage_rejected():
    import pathlib
    import tempfile
    up = UserProfile("银狼", path=pathlib.Path(tempfile.mkdtemp()) / "p.json")
    # 历史翻车: 代词混入(「难道我住在北边」类)
    assert up._extract_city("难道我住在北边？") is None
    # 动词尾垃圾: 第 1 条模式贪心抓「杭州上班」被动词尾 continue, 第 2 条补位干净抓「杭州」
    assert up._extract_city("我在杭州上班") == "杭州"
    assert up._extract_city("我在上海工作") == "上海"
    # 正常城市仍然工作
    assert up._extract_city("天气不错，我在苏州。") == "苏州"


def test_g3_hobby_containment_dedup(tmp_path):
    up, _ = _profile(tmp_path, seed={"hobbies": ["游戏"]})
    up.update_from_message("我周末就打游戏")
    assert up._profile["hobbies"] == ["游戏"], "包含重复不应再入"
    up2, _ = _profile(tmp_path, seed={"hobbies": []})
    up2.update_from_message("我周末就打游戏")
    assert up2._profile["hobbies"] in (["游戏"], ["打游戏"]), \
        "首个入表的词保留, 后续包含词被挡"


def test_g4_roundtrip_and_empty_text(tmp_path):
    up, p = _profile(tmp_path)
    up.update_from_message("我叫小明，我在苏州，平时爱看书")
    assert up._profile["name"] == "小明"
    up2, _ = _profile(tmp_path, seed=json.loads(p.read_text(encoding="utf-8")))
    assert up2._profile["name"] == "小明"
    text = up2.get_profile_text()
    assert "小明" in text and "苏州" in text
    # 全空 profile(无数据文件)文本不崩且不出 None 行
    sub = tmp_path / "empty"
    sub.mkdir()
    up3, _ = _profile(sub)
    t3 = up3.get_profile_text()
    assert t3 == "" and "None" not in t3


def test_g5_job_extraction_untouched():
    """防御加固不得误伤职业提取(相邻能力回归); {2,10} 要求职业词前有 2 字, 历史行为如此"""
    import pathlib
    import tempfile
    up = UserProfile("银狼", path=pathlib.Path(tempfile.mkdtemp()) / "p.json")
    assert up._extract_job("我是一名医生") is not None
    assert up._extract_job("我在医院工作") == "上班族" or \
        up._extract_job("我在医院工作") is not None
