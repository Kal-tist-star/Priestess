# -*- coding: utf-8 -*-
"""手里有活（builtin_fun）的门禁（2026-12-10）

守三件事：
1. **23 个工具都在表里，且描述够长** —— 描述是模型唯一的选择依据，
   少写一句它就会在"有人问 128*3 等于多少"的时候自己心算然后算错。
2. **算数是算出来的，不是 eval 出来的** —— AST 白名单 + 限幅，
   `__import__` / `9**9**9` 这类必须被拦住（群聊里真会有人试）。
3. **词库是真词** —— 成语库曾一度混进"合二为一办""事出有因缘"这种
   捏造条目，接龙接出去会让群里安静三秒。这里按"四字 + 排除词"卡死。
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict

import pytest

from src.tools import builtin_fun as F
from src.tools import fun_corpus as C
from src.tools.spec import ToolContext, build_registry

EXPECTED = {
    "calc", "unit_convert", "base_convert", "morse_code", "gen_password",
    "lookup_abbr", "tell_time", "flip_coin", "roll_dice", "color_card",
    "ping_host", "draw_fortune", "draw_lots", "omikuji", "draw_tarot",
    "zodiac_sign", "meihua_yishu", "hitokoto", "cold_joke", "poison_soup",
    "brain_teaser", "recite_poem", "gacha_member",
}


def _run(coro):
    return asyncio.run(coro)


def _ctx(**kw) -> ToolContext:
    kw.setdefault("contact_id", "qq:group:1001:2002")
    kw.setdefault("is_group", True)
    kw.setdefault("persona_name", "普瑞赛斯")
    return ToolContext(**kw)


def _spec(name: str):
    return build_registry().get(name)


# ── 1. 注册完整性 ────────────────────────────────────────────


def test_all_fun_tools_registered():
    reg = build_registry()
    names = set(reg.names())
    missing = EXPECTED - names
    assert not missing, f"这些工具没进注册表：{sorted(missing)}"


def test_fun_tools_are_qq_group_and_safe():
    reg = build_registry()
    for name in EXPECTED:
        spec = reg.get(name)
        assert spec.group == "qq", f"{name} 应该在 qq 组"
        assert spec.danger == "safe", f"{name} 不该需要确认"
        assert spec.owner_only is False, f"{name} 在群里也能用，不该限主人"


def test_every_fun_handler_is_async_and_described():
    reg = build_registry()
    for name in EXPECTED:
        spec = reg.get(name)
        assert asyncio.iscoroutinefunction(spec.handler), f"{name} 的 handler 不是 async"
        assert len(spec.description) >= 20, f"{name} 的描述太短，模型没法选它"
        assert spec.parameters.get("type") == "object", f"{name} 的参数不是 object"


def test_fun_tools_survive_subset_query():
    """qq 入口能看见它们 —— 装配层真拿得到，不只是注册表里有。"""
    reg = build_registry()
    schemas = reg.openai_schemas(entry="qq", groups=("qq",))
    got = {s["function"]["name"] for s in schemas}
    assert EXPECTED <= got


# ── 2. 计算器：算对，且不炸 ─────────────────────────────────


@pytest.mark.parametrize("expr,expected", [
    ("1+1", "2"),
    ("(128*3+17)/5", "80.2"),
    ("2**10", "1024"),
    ("10%3", "1"),
    ("7//2", "3"),
    ("-3+1", "-2"),
    ("1,000+1", "1001"),          # 千分位
    ("（1+2）×3", "9"),            # 全角 + 中文乘号
])
def test_calc_correct(expr, expected):
    res = _run(F._calc({"expression": expr}, _ctx()))
    assert res.ok, res.text
    assert res.text.endswith(expected), res.text


@pytest.mark.parametrize("expr", [
    "__import__('os').system('dir')",
    "open('/etc/passwd')",
    "9**9**9",
    "1/0",
    "1+",
    "[1,2]",
    "1 if 1 else 2",
])
def test_calc_rejects_dangerous_or_invalid(expr):
    res = _run(F._calc({"expression": expr}, _ctx()))
    assert res.ok is False, f"{expr} 居然算过去了：{res.text}"


def test_calc_empty_input_fails_softly():
    res = _run(F._calc({"expression": "   "}, _ctx()))
    assert res.ok is False
    assert res.text  # 失败也要说人话


# ── 3. 单位换算 ────────────────────────────────────────────


def test_unit_convert_length():
    res = _run(F._unit_convert(
        {"value": 1, "from_unit": "公里", "to_unit": "英里"}, _ctx()))
    assert res.ok
    assert "0.621371" in res.text or "0.6214" in res.text


def test_unit_convert_temperature():
    res = _run(F._unit_convert(
        {"value": 100, "from_unit": "摄氏", "to_unit": "华氏"}, _ctx()))
    assert res.ok and "212" in res.text


def test_unit_convert_data():
    res = _run(F._unit_convert(
        {"value": 1, "from_unit": "GB", "to_unit": "MB"}, _ctx()))
    assert res.ok and "1024" in res.text


def test_unit_convert_cross_dimension_fails():
    res = _run(F._unit_convert(
        {"value": 1, "from_unit": "公里", "to_unit": "公斤"}, _ctx()))
    assert res.ok is False


# ── 4. 进制 / 摩斯 / 骰子 / 颜色 ───────────────────────────


def test_base_convert():
    res = _run(F._base_convert({"value": "FF", "from_base": 16}, _ctx()))
    assert res.ok
    assert "11111111" in res.text      # 二进制
    assert "255" in res.text           # 十进制


def test_morse_roundtrip():
    enc = _run(F._morse_code({"text": "SOS", "mode": "encode"}, _ctx()))
    assert enc.ok and enc.text == "... --- ..."
    dec = _run(F._morse_code({"text": enc.text, "mode": "decode"}, _ctx()))
    assert dec.ok and "SOS" in dec.text


def test_morse_rejects_chinese():
    res = _run(F._morse_code({"text": "你好", "mode": "encode"}, _ctx()))
    assert res.ok is False
    assert "拼音" in res.text   # 得告诉模型该怎么绕过去


@pytest.mark.parametrize("spec,lo,hi", [("1d6", 1, 6), ("2d20", 2, 40), ("3d8+2", 5, 26)])
def test_roll_dice_range(spec, lo, hi):
    for _ in range(30):
        res = _run(F._roll_dice({"dice": spec}, _ctx()))
        assert res.ok, res.text
        total = int(res.text.rsplit("=", 1)[1].strip())
        assert lo <= total <= hi


def test_roll_dice_rejects_garbage():
    for bad in ("abc", "d", "1d1", "99d6", "1d6x"):
        assert _run(F._roll_dice({"dice": bad}, _ctx())).ok is False


def test_color_card_hex():
    res = _run(F._color_card({"color": "#3A7BD5"}, _ctx()))
    assert res.ok
    assert "58, 123, 213" in res.text
    assert "&color#3A7BD5&" in res.text   # 给出 QQ 能直接用的写法


def test_color_card_rejects_junk():
    assert _run(F._color_card({"color": "蓝不蓝"}, _ctx())).ok is False


# ── 5. 连通性探测：只对外 ───────────────────────────────────


@pytest.mark.parametrize("host", [
    "127.0.0.1", "localhost", "10.0.0.5", "192.168.1.1",
    "172.20.0.1", "169.254.169.254", "::1",
])
def test_ping_host_refuses_private(host):
    res = _run(F._ping_host({"host": host}, _ctx()))
    assert res.ok is False, f"{host} 不该被允许探测"
    assert "内网" in res.text or "本机" in res.text


def test_ping_host_rejects_weird_input():
    res = _run(F._ping_host({"host": "a b; rm -rf /"}, _ctx()))
    assert res.ok is False


# ── 6. 运势 / 塔罗等：稳定、有话说、自曝玩法 ───────────────


def test_fortune_is_stable_within_the_same_day():
    a = _run(F._draw_fortune({}, _ctx()))
    b = _run(F._draw_fortune({}, _ctx()))
    assert a.text == b.text, "同一人同一天问两遍运势，答案必须一样"


def test_fortune_differs_between_people():
    a = _run(F._draw_fortune({}, _ctx(contact_id="qq:group:1001:1111")))
    b = _run(F._draw_fortune({}, _ctx(contact_id="qq:group:1001:2222")))
    assert a.text != b.text, "两个人的运势不该一模一样"


def test_fortune_discloses_it_is_random():
    res = _run(F._draw_fortune({}, _ctx()))
    assert "随机" in res.text or "图个乐" in res.text


def test_tarot_three_cards_labels():
    res = _run(F._draw_tarot({"count": 3}, _ctx()))
    assert res.ok
    for label in ("过去", "现在", "未来"):
        assert label in res.text


def test_tarot_count_clamped():
    res = _run(F._draw_tarot({"count": 99}, _ctx()))
    assert res.ok
    assert res.text.count("位") <= 6   # 最多 3 张，不会失控


def test_omikuji_and_lots_have_content():
    for fn, arg in ((F._omikuji, {}), (F._draw_lots, {})):
        res = _run(fn(arg, _ctx()))
        assert res.ok and len(res.text) > 20


def test_zodiac_boundaries():
    assert "摩羯" in _run(F._zodiac_sign({"birthday": "12-25"}, _ctx())).text
    assert "水瓶" in _run(F._zodiac_sign({"birthday": "1-25"}, _ctx())).text
    assert "狮子" in _run(F._zodiac_sign({"birthday": "8月1日"}, _ctx())).text


def test_meihua_has_trigrams_and_moving_line():
    res = _run(F._meihua_yishu({"question": "要不要去"}, _ctx()))
    assert res.ok
    assert "上卦" in res.text and "下卦" in res.text and "动爻" in res.text
    assert "玩法" in res.text   # 必须自曝不是预测


def test_gacha_refuses_in_private_chat():
    res = _run(F._gacha_member({}, _ctx(contact_id="qq:private:2002", is_group=False)))
    assert res.ok is False
    assert "群" in res.text


# ── 7. 词库健康度（防止再塞进捏造条目） ────────────────────


def test_idioms_are_four_chars():
    bad = [w for w in C.IDIOMS if len(w) != 4]
    assert not bad, f"成语库里有非四字条目：{bad[:10]}"


def test_idioms_are_all_unique():
    assert len(C.IDIOMS) == len(set(C.IDIOMS))


def test_idioms_have_no_obvious_fabrications():
    """造出来的"成语"通常长这样：带「一办/因缘/善事/为上」这类收尾。"""
    suspects = ("一办", "因缘", "为上", "为先", "之道", "多善", "人留", "得名")
    hits = [w for w in C.IDIOMS if w.endswith(suspects)]
    assert not hits, f"成语库里疑似捏造条目：{hits[:10]}"


def test_word5_pool_is_clean():
    assert all(len(w) == 5 and w.isalpha() and w.islower() for w in C.WORDS5)
    assert len(C.WORDS5) == len(C.WORD5_SET)


def test_abbr_table_has_no_duplicates_or_junk():
    assert len(C.ABBR) == len(set(C.ABBR))
    junk = ("awsl2", "xj", "682", "yydj")
    for key in junk:
        assert key not in C.ABBR, f"缩写表里还有垃圾条目 {key}"


def test_all_pools_are_populated():
    for name in ("IDIOMS", "WORDS5", "JOKES", "POISON_SOUP", "TEASERS",
                 "POEMS", "TAROT", "LOTS", "OMIKUJI", "ZODIAC",
                 "ABBR", "HITOKOTO", "TRIGRAMS"):
        pool = getattr(C, name)
        assert len(pool) >= 8, f"{name} 只有 {len(pool)} 条，太少了"


# ── 8. 通用：参数缺省时不许抛异常 ──────────────────────────


def test_every_tool_survives_empty_args():
    """模型偶尔会把参数整个漏掉。工具得说人话，不是抛 TypeError。"""
    reg = build_registry()
    for name in EXPECTED:
        spec = reg.get(name)
        if name in ("ping_host", "gacha_member", "calc"):
            continue  # 这三个空参数也走正常失败分支，下面单独覆盖
        res = _run(spec.handler({}, _ctx()))
        assert isinstance(res.ok, bool), f"{name} 没返回 ToolResult"


def test_calc_and_ping_empty_args_fail_cleanly():
    for name, args in (("calc", {}), ("ping_host", {}), ("gacha_member", {})):
        spec = build_registry().get(name)
        res = _run(spec.handler(args, _ctx()))
        assert res.ok is False
        assert res.text


def test_random_tools_forbid_self_invented_results():
    """随机类工具的描述必须写明「结果只看工具返回，别自己编」。

    动机：这类工具的输出**没法自证** —— 她要是自己编个 4 点，用户下一局
    再问，两个数字对不上，当场就穿帮。2026-12-10 压测的 20 轮真模型回复
    没触发（她老老实实调了工具），但五个描述里原本一个字都没提这件事，
    全靠模型自觉。
    """
    reg = build_registry()
    missing = [
        n for n in ("roll_dice", "flip_coin", "draw_lots", "omikuji", "draw_tarot")
        if "别自己编" not in ((reg.get(n).description if reg.get(n) else "") or "")
    ]
    assert not missing, f"这些随机工具没写明不许自编结果: {missing}"
