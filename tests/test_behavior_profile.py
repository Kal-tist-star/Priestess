"""行为档案（修饰器 → 调用参数）的契约。

这一层的价值全在"真的改变了参数"。所以测试分两半：
  · 换算本身：单调、有界、退化行为与以前一致
  · 接线本身：`api_client` 的两个 max_tokens 计算点**必须**经过这里
    （用源码契约钉住 —— 一旦有人把那两行改回去，这里立刻红）
"""

import inspect

import pytest

from src.core import api_client as api_module
from src.services import behavior_profile as bp


@pytest.fixture(autouse=True)
def _clean_registry():
    bp.clear_providers()
    yield
    bp.clear_providers()


# ── 换算：单调与边界 ──

def test_neutral_inputs_reproduce_the_old_behaviour():
    """没有状态时必须是"和以前一模一样" —— 这是退化路径的安全阀。"""
    for base in (256, 1000, 4096, 12288):
        prof = bp.build_profile(base)
        assert prof.max_tokens == base
        assert prof.length_hint == bp.HINT_NORMAL


def test_longer_reply_length_never_lowers_max_tokens():
    base = 4096
    prev = 0
    for reply_length in (0.2, 0.4, 0.6, 0.8, 1.0, 1.2, 1.5, 2.0):
        prof = bp.build_profile(base, mood_mods={"reply_length": reply_length})
        assert prof.max_tokens >= prev
        prev = prof.max_tokens


def test_max_tokens_has_a_floor_and_a_ceiling():
    low = bp.build_profile(4096, mood_mods={"reply_length": 0.01},
                           homeo={"energy": 0.0, "fatigue": 1.0})
    assert low.max_tokens >= bp.LENGTH_MIN_TOKENS

    high = bp.build_profile(4096, mood_mods={"reply_length": 99.0})
    assert high.max_tokens <= 4096


def test_floor_never_exceeds_base():
    """base 本身比地板小时，不能反过来把它抬上去。"""
    prof = bp.build_profile(128, mood_mods={"reply_length": 0.2})
    assert prof.max_tokens == 128


def test_tired_she_says_less_than_lively_she():
    lively = bp.build_profile(4096, mood_mods={"reply_length": 1.0},
                              homeo={"energy": 1.0, "fatigue": 0.0})
    tired = bp.build_profile(4096, mood_mods={"reply_length": 1.0},
                             homeo={"energy": 0.0, "fatigue": 0.9})
    assert tired.max_tokens < lively.max_tokens


def test_delay_is_bounded_and_grows_with_exhaustion():
    rested = bp.build_profile(4096, homeo={"energy": 1.0, "fatigue": 0.0})
    spent = bp.build_profile(4096, homeo={"energy": 0.0, "fatigue": 1.0})
    assert spent.first_token_delay > rested.first_token_delay
    for prof in (rested, spent):
        lo, hi = bp.DELAY_RANGE
        assert lo <= prof.first_token_delay <= hi


def test_delay_cap_is_the_product_decision():
    """封顶 1.2 秒是产品决定（再长用户会以为卡了），不是随手写的数。"""
    assert bp.DELAY_RANGE[1] == pytest.approx(1.2)


def test_proactive_bias_rises_when_she_is_lonely():
    social = bp.build_profile(4096, mood_mods={"proactive": 0.1},
                              homeo={"social": 0.0})
    not_social = bp.build_profile(4096, mood_mods={"proactive": 0.1},
                                  homeo={"social": 0.6})
    assert social.proactive_bias > not_social.proactive_bias
    assert 0.0 <= social.proactive_bias <= 1.0


def test_length_hint_has_three_buckets():
    short = bp.build_profile(4096, mood_mods={"reply_length": 0.3})
    normal = bp.build_profile(4096, mood_mods={"reply_length": 1.0})
    long = bp.build_profile(4096, mood_mods={"reply_length": 1.3},
                            homeo={"energy": 1.0, "fatigue": 0.0})
    assert short.length_hint == bp.HINT_SHORT
    assert normal.length_hint == bp.HINT_NORMAL
    assert long.length_hint == bp.HINT_LONG


def test_garbage_state_does_not_explode():
    prof = bp.build_profile(4096, mood_mods={"reply_length": "很长"},  # type: ignore[dict-item]
                            homeo={"energy": None, "fatigue": "累"})
    assert prof.max_tokens > 0
    assert prof.first_token_delay >= 0


# ── 注册表 ──

def test_unregistered_persona_falls_back_to_neutral():
    prof = bp.profile_for("没人注册过", 4096)
    assert prof.max_tokens == 4096


def test_registered_provider_is_used():
    bp.register_provider("银狼", lambda base: bp.build_profile(
        base, mood_mods={"reply_length": 0.4}))
    prof = bp.profile_for("银狼", 4096)
    assert prof.max_tokens < 4096


def test_provider_that_raises_falls_back_instead_of_crashing():
    def boom(_base):
        raise RuntimeError("状态服务挂了")

    bp.register_provider("银狼", boom)
    prof = bp.profile_for("银狼", 4096)
    assert prof.max_tokens == 4096      # 退化，不让聊天链路跟着挂


# ── 接线：源码契约 ──

def test_both_max_tokens_sites_go_through_the_profile():
    """`api_client` 里有两个算 max_tokens 的地方，都必须经过 `profile_for`。

    这不是风格检查：少接一处，那一整条链路（流式 / 非流式）的情绪就白算了，
    而且不报错 —— 只有对着界面盯半个月才会发现"她心情差的时候话也没变短"。
    """
    source = inspect.getsource(api_module)
    sites = [line for line in source.splitlines()
             if line.strip().startswith("max_tokens = persona.get_max_tokens_for_mode")]
    assert len(sites) == 2, f"max_tokens 计算点数量变了: {sites}"
    assert source.count("profile_for(persona") == 2, "有一处 max_tokens 没走行为档案"
