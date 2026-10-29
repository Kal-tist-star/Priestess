# -*- coding: utf-8 -*-
"""工具决策标记协议 —— 让"她的脑子"(子代理)能表达"我要调工具"（批次 2）

为什么需要这一层
----------------
批次 1 的 `chat_tools_stub` 只回正文、`tool_calls=[]`：子代理写得再像人，
**工具链路一次都没被走过** —— 记忆检索、提醒、未来任务、技能，全部空转。
而 `tool_loop.py` 的护栏（未知工具、坏参数、同名重复、4 拍上限）也就一条
都没被测到。

做法：子代理在正文里内嵌标记，driver 侧解析成 `ToolCallReq`，交给真
`tool_loop` 执行。这样沙箱里跑的是**真的工具表、真的执行器、真的护栏**，
只有"谁决定调什么"这一件事由子代理代劳。

协议
----
    [[tool:remember_about_me {"fact": "她怕黑"}]]

* 一行一个标记，标记之后可以有正文，也可以什么都没有；
* 参数是 JSON 对象，省略等于 `{}`；
* 标记会被**从正文里剔掉**（`clean`）—— 子代理写在标记里的东西不该出现在
  回复里，也不该进裁判读的 transcript；
* 坏标记（JSON 不合法、超长、没闭合）一律**不静默吞**：记进 `errors`，
  driver 会把它算成一次「工具决策失败」的机械信号。

为什么不用正则一把梭
--------------------
`[[tool:x {"q": "}}" }]]` 里 `}` 会骗过非贪婪正则。所以这里用**行内扫描**
（标记不许跨行），逐字符找 `]]`，再把 name 之后的部分整体交给 `json.loads`。
不认识的部分宁可当坏标记，也不猜。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

#: 标记开头。改这里等于改协议，子代理的提示词要跟着改。
MARK_START = "[[tool:"

#: 单个参数的字符上限。正常工具参数没有超过这个数的；超了基本是子代理
#: 把整段对话塞进参数里（或者标记没闭合把后文吞了）。
MAX_BODY = 8000

#: 未闭合的标记占位：解析时会把从 `[[tool:` 到行尾整段剔掉。
_UNCLOSED_NOTE = "unclosed"

_NAME_RE = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*")

#: 剔除标记后可能留下的孤儿空白。收敛成单行，别把空行灌进回复里。
_BLANK_RUN = re.compile(r"\n{3,}")


@dataclass
class MarkupError:
    """一个没能变成工具调用的标记。`raw` 只留前 200 字，够定位。"""

    name: str
    reason: str          # bad-name / bad-json / too-long / not-object / unclosed
    raw: str = ""

    def __str__(self) -> str:      # 日志/报告里直接 print
        return f"{self.reason}({self.name or '?'})"


@dataclass
class ParseResult:
    """`clean` 给正文，`calls` 给工具循环，`errors` 给裁判的机械信号。"""

    clean: str = ""
    calls: List[Dict[str, object]] = field(default_factory=list)
    errors: List[MarkupError] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _tidy(text: str) -> str:
    lines = [ln.rstrip() for ln in text.splitlines()]
    out = "\n".join(lines)
    out = _BLANK_RUN.sub("\n\n", out)
    return out.strip()


def parse(text: str, known: Optional[Iterable[str]] = None) -> ParseResult:
    """把一段正文拆成「干净正文 + 工具调用列表 + 错误」。

    `known` 给了就顺手标出未知工具 —— 但**不**因为未知而丢弃调用：
    未知工具该由 `tool_loop` 回一句"没有叫 X 的工具"给她，那才是真护栏。
    这里只把名字记下来，方便裁判看"她是不是在瞎编工具"。
    """
    if not text:
        return ParseResult(clean="")

    known_set: Optional[Set[str]] = set(known) if known is not None else None
    res = ParseResult()
    parts: List[str] = []
    i = 0
    n = len(text)
    start_len = len(MARK_START)

    while i < n:
        j = text.find(MARK_START, i)
        if j < 0:
            parts.append(text[i:])
            break

        eol = text.find("\n", j)
        line_end = n if eol < 0 else eol
        close = text.find("]]", j + start_len, line_end)

        if close < 0:
            raw = text[j:line_end]
            res.errors.append(MarkupError(
                name=raw[start_len:start_len + 40].strip(),
                reason=_UNCLOSED_NOTE, raw=raw[:200]))
            parts.append(text[i:j])
            i = line_end + (1 if eol >= 0 else 0)
            continue

        parts.append(text[i:j])
        raw = text[j:close + 2]
        body = text[j + start_len:close]
        i = close + 2

        m = _NAME_RE.match(body)
        if not m:
            res.errors.append(MarkupError(name="", reason="bad-name", raw=raw[:200]))
            continue
        name = m.group(1)
        rest = body[m.end():].strip()

        if not rest:
            args: Dict[str, object] = {}
        else:
            if len(rest) > MAX_BODY:
                res.errors.append(MarkupError(name=name, reason="too-long", raw=raw[:200]))
                continue
            try:
                loaded = json.loads(rest)
            except (ValueError, TypeError):
                res.errors.append(MarkupError(name=name, reason="bad-json", raw=raw[:200]))
                continue
            if not isinstance(loaded, dict):
                res.errors.append(MarkupError(name=name, reason="not-object", raw=raw[:200]))
                continue
            args = loaded

        call: Dict[str, object] = {"name": name, "arguments": args}
        if known_set is not None:
            call["known"] = name in known_set
        res.calls.append(call)

    res.clean = _tidy("".join(parts))
    return res


def strip(text: str) -> str:
    """只要干净正文。给 transcript / 裁判输入用。"""
    return parse(text).clean


def render(name: str, arguments: Optional[Dict[str, object]] = None) -> str:
    """反向：把一次调用写成标记。给测试、示例和子代理提示词用。"""
    payload = json.dumps(arguments or {}, ensure_ascii=False, separators=(",", ":"))
    return f"{MARK_START}{name} {payload}]]"


def summarize(res: ParseResult) -> str:
    """一行话，写日志/报告用。"""
    names = ", ".join(str(c["name"]) for c in res.calls) or "-"
    errs = "; ".join(str(e) for e in res.errors) or "-"
    return f"calls=[{names}] errors=[{errs}] clean={len(res.clean)}ch"
