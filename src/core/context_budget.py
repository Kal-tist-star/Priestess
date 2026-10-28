# -*- coding: utf-8 -*-
"""上下文预算 —— 历史消息这一侧的上限（2026-10-28）

`prompt_builder` 管的是 system prompt：P0/P1 保送、P2 按有效预算逐段裁。
可 messages 这一侧此前**没有任何上限**：摘要没触发时按 `max_history // 2`
轮全量发出去。本地模型 `n_ctx=32768`（src/core/local_llm.py:46），一轮
长对话配一次长回复就能顶爆。顶爆不是优雅降级 —— provider 直接抛异常，
那一轮她的回复凭空消失，界面上只剩"没反应"。

所以这里只做一件事：**量出历史消息要花多少 token，超了就整轮丢最旧的**。
丢谁、留谁属于记忆系统的判断（summary_service / episodes / 长期印象），
不在这里。这里只是水位的最后一道闸。

口径与 `prompt_builder.estimate_tokens` 共用同一把尺。全仓已经有
`max_history` 在 dataclass 写 200、`from_dict` 写 500 的先例（两处默认值
漂移到今天没人发现），估算器不开第二把。

为什么留 SAFETY_RATIO 而不是用满 window：
  1. 估算本身有误差 —— 中文 1.5 字/token 是均值，代码块和 URL 差得远；
  2. 输出吃的是同一个 window，`persona.max_tokens` 最高 12288
     （src/models/persona.py:95 DEEP 模式）；
  3. Claude 的 prompt cache 要求前缀逐字节相同才命中 —— 只丢尾部既省
     token 又不砸缓存（api_client.py:432 那段 cache_control 的前提）。

emoji 单列的理由：`estimate_tokens` 把非中文非英文字母一律归进 `other`
（0.5 tok/个），而 emoji 在主流 tokenizer 里吃 1~3 个，ZWJ 组合的更高。
她说话 emoji 密度很高，低估一档就是裁得不够、照样顶爆。差额在
`_emoji_extra` 里补，**不动 prompt_builder 那把已有的尺** —— 改它会同时
移动 tests/test_prompt_budget_gate.py 的红线和主人路径快照的基线。

门禁：tests/test_context_budget.py；接入点见 ChatManager._fit_context。
"""

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from .prompt_builder import estimate_tokens

# ── 模型能吃多少 ────────────────────────────────────────────────────────

#: 未知 provider 时的保守值。宁可早裁一点，也不要让请求在路上 400。
DEFAULT_CONTEXT_WINDOW = 128_000

#: 本地 llama 的上下文（与 src/core/local_llm.py:46 的 `n_ctx` 默认值对齐）。
#: 真跑起来 `n_ctx` 可以从下面传进去覆盖，这里只是没被告知时的兜底。
LOCAL_CONTEXT_WINDOW = 32_768

#: provider → 上下文窗口。数字取各家公开的上下文长度，**不是**输出上限。
PROVIDER_WINDOWS: Dict[str, int] = {
    "claude": 200_000,
    "openai": 128_000,
    "deepseek": 128_000,
    "local": LOCAL_CONTEXT_WINDOW,
}

#: 输入最多占窗口的这个比例，其余留给输出与估算误差。
SAFETY_RATIO = 0.72

#: 每条消息的结构开销（role、分隔符、chat template 里那些固定 token）。
MESSAGE_OVERHEAD = 4

#: 再怎么裁也要留这么多轮（一轮 = 一条 user + 它的回复）。
#: 低于 2 她就接不上话：留 1 轮等于只有当前这句，前文全断。
MIN_KEEP_ROUNDS = 2

#: emoji 计价（见模块 docstring 最后一段）。
EMOJI_TOKEN_ESTIMATE = 2.0
EMOJI_PATTERN = re.compile(
    "[\u200d\u2600-\u27bf\ufe00-\ufe0f\U0001f000-\U0001faff]")


# ── 计价 ────────────────────────────────────────────────────────────────

def _emoji_extra(text: str) -> int:
    """`estimate_tokens` 对 emoji 少算的部分。"""
    hits = len(EMOJI_PATTERN.findall(text))
    if not hits:
        return 0
    already_paid = hits / 2.0          # other 桶：0.5 tok/个
    return max(0, int(hits * EMOJI_TOKEN_ESTIMATE - already_paid))


def estimate_text(text: str) -> int:
    """一行正文要花多少 token（含 emoji 修正）。"""
    if not text:
        return 0
    return estimate_tokens(text) + _emoji_extra(text)


def estimate_message(message: Dict) -> int:
    """一条 API 形状的消息要花多少 token。

    只吃 `{"role", "content"}` 这一层 —— 她的 `to_api_format()`
    （src/models/chat_message.py）就出这两个键，没有 tool_calls 那一套。
    真遇上别的形状（工具循环里的临时消息）按 content 降级，不抛。
    """
    content = message.get("content", "")
    if not isinstance(content, str):
        # 多模态块列表：只算文本部分，图片在普瑞赛斯这边先经
        # vision_service 转成文字了（message_flow.py:177），不会走到这。
        content = "".join(
            part.get("text", "") for part in content
            if isinstance(part, dict))
    return estimate_text(content) + MESSAGE_OVERHEAD


def estimate_messages(messages: Sequence[Dict]) -> int:
    return sum(estimate_message(m) for m in messages)


# ── 切轮 ────────────────────────────────────────────────────────────────

def split_into_rounds(messages: Sequence[Dict]) -> List[List[Dict]]:
    """按 `user` 切轮。

    以 user 为界是刻意的：一轮 = 她该看到的「你说的话 + 她怎么答的」。
    她的主动消息（proactive）没有对应的 user，会自然挂进上一轮，跟着
    上一轮一起被丢 —— 正确，主动消息的价值本来就在于"当时"。

    开头若有 assistant（历史从半截开始、或会话被摘要后重新拼接），
    单独成一轮留在最前面，不丢内容也不破坏顺序。
    """
    rounds: List[List[Dict]] = []
    current: List[Dict] = []
    for msg in messages:
        role = msg.get("role")
        if role == "system":
            continue
        if role == "user" and current:
            rounds.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        rounds.append(current)
    return rounds


def _flatten(rounds: Sequence[Sequence[Dict]]) -> List[Dict]:
    out: List[Dict] = []
    for r in rounds:
        out.extend(r)
    return out


# ── 闸门 ────────────────────────────────────────────────────────────────

@dataclass
class TrimResult:
    """裁完的结果 + 账本。

    `dropped_rounds` 是**事实**，不是告警等级的选择题：被裁掉的轮次这一轮
    真的没有到达模型。普瑞赛斯这边的先例是 P2 记忆段被静默裁了一个月
    （prompt_builder 模块 docstring），所以调用方必须把它写进日志。
    """

    messages: List[Dict]
    budget: int
    before_tokens: int
    after_tokens: int
    dropped_rounds: int = 0
    dropped_tokens: int = 0
    window: int = 0

    @property
    def clipped(self) -> bool:
        return self.dropped_rounds > 0

    @property
    def over_budget(self) -> bool:
        """裁到只剩 MIN_KEEP_ROUNDS 轮仍然超 —— 光靠丢历史救不回来。"""
        return self.after_tokens > self.budget


def trim_to_budget(
    messages: Sequence[Dict],
    budget: int,
    *,
    min_keep_rounds: int = MIN_KEEP_ROUNDS,
) -> TrimResult:
    """整轮丢最旧的，直到装得下。最后一轮永远保留。"""
    msgs = list(messages)
    before = estimate_messages(msgs)
    if before <= budget:
        return TrimResult(msgs, budget, before, before)
    # budget <= 0 **不**等于"不限制"：system prompt 大到吃光窗口时 usable
    # 会算成负数，那时最该裁。要不要设上限由调用方决定（不调就是不限）。

    system_msgs = [m for m in msgs if m.get("role") == "system"]
    rounds = split_into_rounds(msgs)
    if not rounds:
        # 只有 system（或空）—— 没得裁，如实上报。
        return TrimResult(msgs, budget, before, before)

    system_tokens = estimate_messages(system_msgs)
    round_tokens = [estimate_messages(r) for r in rounds]
    total = system_tokens + sum(round_tokens)

    dropped_rounds = 0
    while len(rounds) > min_keep_rounds and total > budget:
        total -= round_tokens.pop(0)
        rounds.pop(0)
        dropped_rounds += 1

    # 账本用「裁前 - 裁后」重算，不靠上面那个滚动累加 —— 一个游标错位
    # 就会写出"丢了 0 轮但少了 8000 token"这种日志，比没有日志更误导。
    kept = _flatten(rounds)
    after_msgs = system_msgs + kept
    after = estimate_messages(after_msgs)
    return TrimResult(
        messages=after_msgs,
        budget=budget,
        before_tokens=before,
        after_tokens=after,
        dropped_rounds=dropped_rounds,
        dropped_tokens=max(0, before - after),
    )


# ── 窗口与高层入口 ──────────────────────────────────────────────────────

def window_for(provider: str, *, is_local: bool = False,
               override: Optional[int] = None) -> int:
    """这个 provider 的上下文窗口有多大。"""
    if override and override > 0:
        return override
    if is_local:
        return LOCAL_CONTEXT_WINDOW
    return PROVIDER_WINDOWS.get((provider or "").lower(), DEFAULT_CONTEXT_WINDOW)


def fit_messages(
    messages: Sequence[Dict],
    *,
    system_prompt: str = "",
    provider: str = "",
    is_local: bool = False,
    max_output_tokens: int = 0,
    window_override: Optional[int] = None,
    min_keep_rounds: int = MIN_KEEP_ROUNDS,
) -> TrimResult:
    """给 ChatManager 用的入口：把 system + messages + 输出一起算账。

    `system_prompt` 必须传进来。`api_client` 各分支是把 `persona.system_prompt`
    单独塞进 `oai_msgs` 的第一条 / Claude 的 `system=` 参数，它和 messages
    共享同一个窗口，漏算它就等于预算凭空多出一截 —— 大 persona 上正好是
    顶爆的那一截（银狼 P0≈3022 tok，prompt_builder 模块 docstring 记过）。
    """
    window = window_for(provider, is_local=is_local,
                        override=window_override)
    usable = int(window * SAFETY_RATIO)
    usable -= estimate_text(system_prompt)
    usable -= max(0, int(max_output_tokens or 0))
    result = trim_to_budget(messages, usable,
                            min_keep_rounds=min_keep_rounds)
    result.window = window
    return result
