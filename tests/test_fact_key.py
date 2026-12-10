# -*- coding: utf-8 -*-
"""事实键门禁 —— S2（2026-12-10）

钉两件事：

1. **键里不许写值**：``用户.身高`` 对、``用户.身高170`` 错。写了值，下次改口
   就变成另一个键，取代永远不触发 —— 这是整个改造 A 的地基。
2. **宁可留空，不许误报**：``derive_fact_key`` 的核心风险不是漏（漏了只是
   不取代），是**错**（错了会顶掉一条真事实）。所以「怕手机响」不能被判成
   「换了手机」，「爱吃面」不能被判成任何单值方面。

变异（应让对应条变红）：
    M-1  ``_KEY_RE`` 放开数字      → **不会单独红**：带值的键必然不在白名单，
                                     真正拦住它的是 SUPERSEDABLE（见 M-2）。
                                     这层正则只算额外的可读防御，不是唯一防线 ——
                                     记在这里是为了下次别误以为它测到了什么。
    M-2  ``SUPERSEDABLE`` 换成空集 → test_valid_key_is_normalized 红
    M-3  ``derive_fact_key`` 恒返回 ``用户.日常`` → test_*_get_no_key 红
    M-4  手机规则退化成裸 ``手机`` 关键词 → test_phone_fear_is_not_a_change 红
"""

import pytest

from src.services.fact_key import (SUPERSEDABLE, derive_fact_key,
                                   is_supersedable, normalize_key)


# ── 该给键的（陈述了某个单值方面的当前值）────────────────────────

@pytest.mark.parametrize("text,aspect", [
    ("我搬到城西的新公寓了", "住址"),
    ("我住在城东的老小区，楼下就是菜市场", "住址"),
    ("快到我生日了，你知道是4月17号吗", "生日"),
    ("我跳槽了，去一家教育公司做课程策划", "职业"),
    ("我换了新手机，白色那一款", "手机"),
    ("我身高175，体重130斤", "身高"),
    ("约好下周三去医院体检", "体检时间"),
])
def test_derives_single_value_key(text, aspect):
    assert derive_fact_key(text) == f"用户.{aspect}"


# ── 不该给键的（多值、一次性、或只是提到某个词）──────────────────

@pytest.mark.parametrize("text", [
    "我爱吃面",                                  # 多值：口味
    "我不喜欢香菜",                              # 多值：偏好
    "我今天只是路过便利店买了瓶水",              # 一次性事件
    "我把袜子洗丢了，只剩一只",                  # 一次性事件
    "我的猫每天吃进口干粮，胃口稳定",            # 多值：宠物饮食
    "今天脚底磨了个泡",                          # 一次性身体状态
])
def test_ordinary_facts_get_no_key(text):
    assert derive_fact_key(text) is None


def test_phone_fear_is_not_a_change():
    """「怕手机响」里有"手机"两个字，但这不是换手机。

    变异 M-4：把手机规则退化成裸关键词 → 这条红，而且真实库里会立刻出现
    「用户.手机」被一条焦虑台词占住、真换机时反而取代不了它的怪象。
    """
    assert derive_fact_key("我最近特别怕手机响，怕是工作消息") is None


def test_plan_without_time_is_not_an_appointment():
    """「我做了个决定」不是约定；约定必须有时间词（周X/号/点）。"""
    assert derive_fact_key("我做了个决定，但没人支持我") is None
    assert derive_fact_key("跟朋友说好下周一起吃饭") == "用户.约定时间"


# ── 键的形状：不许掺值 ────────────────────────────────────────────

def test_key_with_value_is_rejected():
    """``用户.身高170`` 是脏键 —— 值被塞进键里了。

    变异 M-1：``_KEY_RE`` 放开数字 → 这条红。
    """
    assert normalize_key("用户.身高170") is None
    assert normalize_key("用户.住址城西") is None


def test_valid_key_is_normalized():
    assert normalize_key("用户.住址") == "用户.住址"
    assert normalize_key("主人 . 生日") == "用户.生日"     # 人称统一、空格容错
    assert normalize_key("他·体检时间") == "用户.体检时间"


def test_unknown_aspect_is_rejected():
    """模型自由发挥的方面（爱好/这件事/日常）不许进键 —— 它们是多值或含糊的。"""
    for raw in ("用户.爱好", "用户.这件事", "用户.日常", "用户.今天心情", "住址", ""):
        assert normalize_key(raw) is None, raw


def test_every_derived_key_is_supersedable():
    """派生出来的键必须全都在取代白名单里，否则等于给了个不能用的键。"""
    for aspect in SUPERSEDABLE:
        assert is_supersedable(f"用户.{aspect}")
    assert not is_supersedable("用户.爱好")
    assert not is_supersedable(None)


# ── 接进抽取链路（parse_facts）──────────────────────────────────

def test_parse_facts_prefers_the_model_key():
    """模型给的键合法就用它 —— 它有上下文，比正则准（比如"换到新公司"）。"""
    from src.services.fact_extractor import parse_facts
    text = ('[{"fact": "用户现在在城西上班", "significance": 0.8,'
            ' "fact_key": "用户.公司"}]')
    assert parse_facts(text)[0]["fact_key"] == "用户.公司"


def test_parse_facts_falls_back_to_rules():
    """模型没给键时用规则兜底，不是干脆不要键。"""
    from src.services.fact_extractor import parse_facts
    text = '[{"fact": "我搬到城西的新公寓了", "significance": 0.8}]'
    assert parse_facts(text)[0]["fact_key"] == "用户.住址"


def test_parse_facts_rejects_dirty_model_key():
    """带值的脏键被拒后，规则兜底给出干净键（``用户.身高``）。"""
    from src.services.fact_extractor import parse_facts
    text = ('[{"fact": "我身高175，体重130斤", "significance": 0.8,'
            ' "fact_key": "用户.身高175"}]')
    assert parse_facts(text)[0]["fact_key"] == "用户.身高"


def test_parse_facts_leaves_none_when_unsure():
    """多值事实没有键 —— 这是语义上正确的空洞，不是漏。"""
    from src.services.fact_extractor import parse_facts
    text = '[{"fact": "我爱吃兰州拉面", "significance": 0.8}]'
    assert parse_facts(text)[0]["fact_key"] is None
