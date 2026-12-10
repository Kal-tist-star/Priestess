# -*- coding: utf-8 -*-
"""低频工具的路由（2026-12-10）

**为什么需要它**：qq 组从 6 件涨到 43 件之后，每轮 QQ 消息要带
7393 token 的工具说明。里面 39 件是"主人明确提起才用"的东西 ——
算命、冷笑话、24 点、记账、换头像。可它们**每句话都在场**。

后果不是崩，是**变钝**：主人说"今天好累"，模型要先在 43 道选择题里
确认"要不要调番茄钟"，再组织一句像人说的话。省下的这 7000 token
还给历史对话与记忆段，比多给 39 个用不上的工具值。

**规则只有一条**：这一句里出现了触发词 → 全量工具；没出现 → 只给
高频那批。宁可多给（触发词写得宽），也不许把"主人真要算命时找不到
工具"做成新故障。

**名单是硬编码的，所以门禁盯着它**：`tests/test_tool_intent.py` 校验
每个名字都真实存在于注册表。2026-12-10 第一版就是凭印象写的
（`fortune` / `joke` / `poem`），实际叫 `draw_fortune` / `cold_joke` /
`recite_poem` —— 20 个名字全对不上，裁剪等于没生效，而代码不报错。
那条测试就是为这个写法加的。
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Set

#: 只在主人明说时才该出现的工具。不在这里的都属于高频，必须永远在场。
#:
#: 留下的是四件"聊天本身会用到"的：查群资料、读群历史、看自己的形象、
#: 查缩写。其余 39 件全是"提起来才用"。
LOW_FREQ_TOOLS: Set[str] = frozenset({
    # 账本 / 备忘 / 生日 / 签到
    "ledger", "memo", "birthday", "signin",
    # 时间 / 专注
    "pomodoro", "tell_time",
    # 算 / 换算
    "calc", "convert_currency", "unit_convert", "base_convert", "morse_code",
    # 游戏
    "guess_number", "bomb_game", "wordle", "blackjack", "roulette",
    "roll_dice", "flip_coin",
    # 文字娱乐
    "idiom_chain", "recite_poem", "quote_line", "hitokoto", "cold_joke",
    "brain_teaser", "poison_soup",
    # 玄学
    "draw_tarot", "draw_fortune", "meihua_yishu", "draw_lots", "omikuji",
    "zodiac_sign", "gacha_member",
    # 杂项
    "color_card", "gen_password", "ping_host",
    # 改形象 / 发说说 / 收表情
    "change_my_avatar", "change_my_signature", "post_qzone",
    "collect_stickers_to_qq",
})

#: 命中任一 → 当轮给全量工具。写得宽：漏判的代价是"她要算命时没工具"，
#: 误判的代价只是这一轮多带 7k token。前者更丢人。
TRIGGERS: tuple = (
    # 算 / 换算 / 编码
    "算一下", "算算", "帮我算", "计算", "等于多少", "换算", "汇率",
    "人民币", "美元", "日元", "欧元", "港币", "英寸", "斤换", "公斤",
    "进制", "十六进制", "摩斯", "密码", "生成密码", "ping",
    # 时间 / 日期
    "几点", "几号", "周几", "星期几", "倒计时", "还有几天", "多少天", "时间",
    # 玄学
    "运势", "算命", "塔罗", "抽签", "占卜", "吉凶", "梅花", "御神签",
    "星座", "抽卡", "运气", "求签",
    # 段子 / 文学
    "笑话", "冷笑话", "段子", "谜语", "脑筋急转弯", "毒鸡汤", "一言",
    "成语", "接龙", "古诗", "来首诗", "背首", "名言", "语录", "谁说",
    # 游戏
    "猜数字", "数字炸弹", "玩个游戏", "来一把", "开一局", "24 点", "24点",
    "二十四点", "wordle", "猜单词", "21 点", "21点", "二十一点", "黑杰克",
    "转盘", "抽一个", "随机选", "掷骰", "骰子", "抛硬币", "掷硬币",
    "真心话", "大冒险",
    # 记账 / 备忘 / 生日 / 签到
    "记账", "记一笔", "花了", "这月花", "这个月花", "收入", "工资", "报销",
    "记一下", "帮我记", "别忘了", "待办", "备忘", "生日", "签到", "打卡",
    # 专注
    "番茄钟", "专注",
    # 形象 / 说说 / 表情包
    "头像", "签名", "改个名", "换名字", "说说", "朋友圈", "发个动态",
    "表情包", "收藏这个表情", "色卡", "颜色",
    # 其他
    "缩写", "什么意思",
)

_TRIGGER_RE = re.compile("|".join(re.escape(t) for t in TRIGGERS), re.IGNORECASE)


def text_of(content: Any) -> str:
    """消息 content 可能是 str，也可能是多模态 list。只取文本部分。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") in ("text", "input_text"):
                    parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return " ".join(parts)
    return ""


def last_user_text(messages: Iterable[Dict[str, Any]]) -> str:
    for msg in reversed(list(messages)):
        if str(msg.get("role")) == "user":
            return text_of(msg.get("content"))
    return ""


def wants_low_freq(text: str) -> bool:
    """这句话是不是在点某个低频工具。"""
    return bool(_TRIGGER_RE.search(text or ""))


def low_freq_excludes(text: str) -> Set[str]:
    """要传给 `ToolRegistry.subset(exclude=...)` 的名单。

    命中触发词 → 空集（全给）；否则 → 低频那批。
    """
    return set() if wants_low_freq(text) else set(LOW_FREQ_TOOLS)

def history_pairs(base_pairs: int, text: str, cap: int = 100) -> int:
    """闲聊轮把历史条数翻倍 —— 工具被裁掉腾出的预算，还给上文。

    为什么是这里：qq 组闲聊时少带 36 件工具（约 6800 token），这些空位不
    该闲着。她不需要在 43 道选择题里挑工具，就该更记得住刚才聊了什么。
    触发轮不动：那一轮真的要调工具，历史再长只会和工具说明抢注意力。

    返回的是"多少轮对话"，调用方按 ×2 取消息条数（user+assistant 各一条）。
    """
    if base_pairs <= 0:
        return base_pairs
    wanted = base_pairs if wants_low_freq(text) else base_pairs * 2
    return min(wanted, cap)
