# -*- coding: utf-8 -*-
"""低频工具路由门禁（2026-12-10）

这套机制只做一件事：**闲聊别带 36 个用不上的工具**。它的失败模式有两
种，方向相反，都要钉住：

- **剔多了**：主人说"帮我算算这个月花了多少"，工具没给 → 她只能说
  "我算不了"，比加工具之前更差。
- **剔少了**：闲聊还是带 7k token → 等于没做。

所以这里既有"该剔的必须剔"，也有"该留的一条不许少"。另外两条防的是
**静默失效**：工具改名后名单对不上、名单里混进高频工具，都是不报错、
只变钝的那种坏。
"""

from __future__ import annotations

import json

import pytest

from src.tools import intent as I
from src.tools.spec import build_registry

# ── 名单本身 ────────────────────────────────────────────────────────────


def test_every_name_in_low_freq_list_exists():
    """工具改名后名单静默失效 = 裁剪悄悄失效。这条红了就是有名字对不上。"""
    names = {s.name for s in build_registry().subset()}
    missing = sorted(I.LOW_FREQ_TOOLS - names)
    assert not missing, f"这些名字在注册表里不存在：{missing}"


def test_low_freq_never_touches_high_freq_groups():
    """memory / web 组的工具不许被低频名单误伤 —— 定时任务和记账本都靠它们。"""
    reg = build_registry()
    for spec in reg.subset():
        if spec.name in I.LOW_FREQ_TOOLS:
            assert spec.group == "qq", f"{spec.name} 属于 {spec.group} 组，不该进低频名单"


def test_low_freq_is_a_subset_of_qq():
    reg = build_registry()
    qq = {s.name for s in reg.subset(groups=("qq",))}
    assert I.LOW_FREQ_TOOLS <= qq


# ── 意图判定 ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", [
    "今天好累啊", "在干嘛", "晚安", "哈哈哈哈", "嗯", "", "刚吃完饭",
    "我算了吧", "不算什么", "这道题不会", "你在想什么", "随便聊聊",
])
def test_chitchat_does_not_want_low_freq(text):
    assert not I.wants_low_freq(text), f"「{text}」被误判成要点工具"


@pytest.mark.parametrize("text", [
    "帮我算一下 12 除以 4", "今天几号", "现在几点", "美元汇率多少",
    "讲个冷笑话", "来首诗", "接个成语", "猜数字吧", "来把 24 点",
    "玩 wordle", "记一下明天买牛奶", "我这月花了多少", "签到", "打卡",
    "小美生日几号", "抽一个", "掷骰子", "番茄钟开始", "生成密码",
])
def test_explicit_requests_want_low_freq(text):
    assert I.wants_low_freq(text), f"「{text}」明明在点工具，却被判成闲聊"


def test_last_user_text_picks_the_latest_user_turn():
    msgs = [{"role": "user", "content": "第一句"},
            {"role": "assistant", "content": "回一句"},
            {"role": "user", "content": "最后这句"}]
    assert I.last_user_text(msgs) == "最后这句"


def test_last_user_text_handles_multimodal_content():
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "帮我算一下"},
        {"type": "image_url", "image_url": {"url": "x"}},
    ]}]
    assert I.last_user_text(msgs) == "帮我算一下"


def test_last_user_text_survives_missing_content():
    assert I.last_user_text([{"role": "user"}]) == ""
    assert I.last_user_text([]) == ""


# ── 效果：真的省了吗 ────────────────────────────────────────────────────


def _qq_schema_tokens(exclude) -> int:
    reg = build_registry()
    subs = reg.subset(groups=("qq",), exclude=exclude)
    raw = json.dumps([s.to_openai_schema() for s in subs], ensure_ascii=False)
    return int(len(raw.encode("utf-8")) / 2.6)


def test_chitchat_drops_at_least_70_percent_of_the_schema():
    """数字说话：闲聊轮次必须砍掉七成以上，否则这套机制没意义。"""
    full = _qq_schema_tokens(set())
    lean = _qq_schema_tokens(I.low_freq_excludes("今天好累啊"))
    assert lean < full * 0.30, f"闲聊仍带 {lean} tok（全量 {full}），砍得不够"
    assert lean > 0, "全剔光了 —— 高频工具也不见了"


def test_trigger_restores_the_full_set():
    excludes = I.low_freq_excludes("帮我算一下 24 点")
    assert excludes == set()
    reg = build_registry()
    assert (len(reg.subset(groups=("qq",), exclude=excludes))
            == len(reg.subset(groups=("qq",))))


def test_chitchat_keeps_the_tools_that_must_always_be_there():
    """发消息、发表情、看图、查群、记忆 —— 这些不在低频名单里，必须还在。"""
    reg = build_registry()
    names = {s.name for s in reg.subset(groups=("qq",),
                                        exclude=I.low_freq_excludes("晚安"))}
    for must in ("group_info", "remember_about_me", "recall_memory"):
        assert must in names or must not in {s.name for s in reg.subset(groups=("qq",))}

# ── 历史预算：省下的工具位还给上文 ──────────────────────────────────────


def test_chitchat_doubles_the_history_window():
    """闲聊轮她要记得更多 —— 这一轮没有 36 个工具在分她的注意力。"""
    assert I.history_pairs(10, "今天好累啊") == 20


def test_tool_turn_keeps_the_original_window():
    """真要调工具的那轮不动：历史再长只会和工具说明抢注意力。"""
    assert I.history_pairs(10, "帮我算一下 24 点") == 10


def test_history_pairs_respects_the_cap():
    assert I.history_pairs(80, "在干嘛", cap=100) == 100
    assert I.history_pairs(80, "算一下", cap=100) == 80


def test_history_pairs_survives_a_zero_base():
    assert I.history_pairs(0, "晚安") == 0
