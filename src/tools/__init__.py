# -*- coding: utf-8 -*-
"""工具层 —— 让她能自己动手做事（2026-10-27）

一个包解决一件事：**让她的输出里能带"我要做点什么"，而不只是文字。**

在此之前，全仓没有一处解析 `tool_call`。她想做的事只能写成句子（"我记住了"、
"我帮你定个提醒"），然后靠后置抽取器去猜那句话是不是认真的。这条路有三个
天然缺陷：

1. **猜错没人知道** —— 抽取器返回 `[]` 时，看起来和"确实没什么可做"一模一样，
   于是静默失效（extract 场景那个 bug 就这么埋了一周）。
2. **她无法知道结果** —— 说"记下了"的时候，其实还没落盘；落盘失败了她照样说。
3. **能力边界不可见** —— 她能做什么取决于 prompt 里写没写，而不是一张能点数的清单。

工具层把这三条翻过来：能力是可枚举的注册表，调用有结构化的成败，结果回灌到
下一轮让她自己说。

模块分工
--------
- `spec.py`      —— 规格 / 注册表 / 参数校验 / 审计 / `execute()` / `build_registry()`
- `builtin_qq.py` —— 她的门面：换头像、改签名、收表情包、看自己的样子
- `builtin_reminder.py` —— 到点提醒（一次性 + 周期）
- `builtin_memory.py`   —— 当面让她记住一件事
- `computer.py`  —— 她的手：文件 / shell / python（默认不开，见 `PURESIS_TOOLS`）

用法
----
    from src.tools.spec import build_registry, execute, ToolContext
    reg = build_registry()
    specs = reg.openai_schemas(groups=..., entry="chat")
    result = await execute(reg.get("remind_me_at"), args, ctx)
"""

from __future__ import annotations

from .spec import (  # noqa: F401  （对外导出的常量与类型）
    DANGER_CONFIRM,
    DANGER_DESTRUCTIVE,
    DANGER_SAFE,
    DANGERS,
    GROUP_COMPUTER,
    GROUP_MEMORY,
    GROUP_QQ,
    GROUP_WEB,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    audit,
    build_registry,
    enabled_groups,
    execute,
    registry,
    tools_enabled,
    validate_args,
)

__all__ = [
    "DANGER_SAFE", "DANGER_CONFIRM", "DANGER_DESTRUCTIVE", "DANGERS",
    "GROUP_QQ", "GROUP_MEMORY", "GROUP_COMPUTER", "GROUP_WEB",
    "ToolContext", "ToolRegistry", "ToolResult", "ToolSpec",
    "audit", "build_registry", "enabled_groups", "execute", "registry",
    "tools_enabled", "validate_args",
]
