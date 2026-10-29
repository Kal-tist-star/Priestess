# -*- coding: utf-8 -*-
"""自博弈 driver —— 用**真实** ChatManager 跑一轮对话，只把「她的大脑」换成邮箱（批次 1）

设计要点（照 docs/superpowers/plans/2026-10-29-自动化闭环计划书.md §3 P1）：

* 生产 `src/` **零改动**：全部桩都打在实例属性上（`api._chat_with_*`），
  PromptBuilder、`_fit_context` 预算闸、工具循环、记忆写入、发送层全走真链路；
* 沙箱靠 `PURESIS_DATA_ROOT`（批次 1 唯一生产改动，见 src/utils/path_utils.py）——
  data/chats.db 落在 `--sandbox` 下，真 data/ 一个字节都不碰；
* 回复来源三档：`echo`（机械回显，自检用）、`mailbox`（等编排会话/子代理回填）、
  `model`（真 provider 真出站，只保留执行层屏蔽）。

用法：
    python -m scripts.sim.driver --box D:\\AI\\_tmp\\sim\\s01 --persona 银狼 \\
        --rounds 50 --reply-source echo --sandbox D:\\AI\\_tmp\\sim\\s01\\sandbox

    # 真跑：先起 driver，编排会话读 out.jsonl、写 in.jsonl
    python -m scripts.sim.driver --box ... --reply-source mailbox --reply-timeout 600
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

# 纯标准库，不碰 src —— 放在沙箱环境落地之前导入是安全的。
# 测试用 spec_from_file_location 加载本文件时没有包上下文，所以先把同目录塞进
# sys.path，否则 `import sandbox_policy` 会 ModuleNotFoundError（2026-10-29 实撞）。
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

try:
    from . import sandbox_policy, tool_markup
except ImportError:                     # 直接 `python scripts/sim/driver.py`
    import sandbox_policy                # type: ignore[no-redef]
    import tool_markup                   # type: ignore[no-redef]

# ── 环境必须先定，再 import src ────────────────────────────────────────────
# path_utils 不缓存落点，但 ConfigManager/StorageService 构造期就会 mkdir，
# 所以沙箱变量必须在第一个 src 导入之前落地。
_ROOT = Path(__file__).resolve().parents[2]


def prepare_env(sandbox: Path) -> None:
    sandbox.mkdir(parents=True, exist_ok=True)
    os.environ["PURESIS_DATA_ROOT"] = str(sandbox)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")   # 无头：不建真窗口
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))


# 合成台词：只需要"像人话、长度不一、偶尔带情绪"，语义无关紧要 ——
# 这一层验证的是链路，不是内容。真正的对话从场景矩阵里长出来。
SIM_PROMPTS = [
    "今天有点累，先说说话吧。",
    "你还记得上次我们聊到哪儿了吗？",
    "我刚才看到一条挺离谱的新闻，等我整理一下再跟你说。",
    "嗯。",
    "如果我说我想换个城市生活，你会怎么想？",
    "帮我记一下：周三下午三点，牙医。",
    "你最近是不是有点心不在焉？",
    "算了，不聊这个了。",
    "讲个冷笑话听听。",
    "我明天可能一整天都没空回你。",
]


class _SignalCollector(logging.Handler):
    """把 WARNING 及以上收进列表 —— 裁判用的机械信号之一。"""

    def __init__(self, sink: List[dict]):
        super().__init__(level=logging.WARNING)
        self._sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._sink.append({
                "level": record.levelname,
                "logger": record.name,
                "msg": record.getMessage()[:500],
            })
        except Exception:
            pass


class Bridge:
    """`_chat_with_*` 的替身：一次调用 = 一次 seq 往返。"""

    def __init__(self, box, source: str, timeout: float, probe_tools: bool = False):
        self.box = box
        self.source = source
        self.timeout = timeout
        #: echo 模式下第一拍故意吐一个工具标记，让纯本地回归也能踩到工具链路
        self.probe_tools = probe_tools
        self.seq = 0
        self.calls = 0
        self.timeouts = 0
        #: 本轮的 bridge 调用数。run() 每轮开头清零 —— chat_tools_stub 靠它
        #: 判断"这是这一轮的第一拍吗"，好决定要不要吐探针标记。
        self.turn_calls = 0

    async def reply(self, provider: str, messages: List[dict],
                    persona, max_tokens: int) -> str:
        self.seq += 1
        self.calls += 1
        self.turn_calls += 1
        seq = self.seq
        system_prompt = getattr(persona, "system_prompt", "") or ""
        # 只落 role/content，跟生产 `_chat_with_deepseek` 组包时一致
        wire = [{"role": m.get("role"), "content": m.get("content")}
                for m in messages if isinstance(m, dict)]

        if self.source == "echo":
            tail = (wire[-1].get("content") or "") if wire else ""
            return f"[sim-echo] 收到 {len(wire)} 条，最后一条 {len(tail)} 字。"

        self.box.publish_call(seq, provider=provider, max_tokens=max_tokens,
                              messages=wire, system_prompt=system_prompt)
        got = await asyncio.to_thread(self.box.wait_reply, seq, self.timeout)
        if got is None:
            self.timeouts += 1
            raise TimeoutError(f"seq={seq} 等回复超时({self.timeout}s)")
        return got


class _OutboundBlocked:
    """哨兵 client —— 任何真调用立刻炸。

    2026-10-29 踩到的：`tool_loop.py:110` 走的是 `api_client.chat_tools()`，
    它自己拿 `client.chat.completions.create()` 发请求，**绕开了
    `_chat_with_*`** —— 只打 `_chat_with_*` 的桩时，主回复会一路真出站
    （实测真烧了几十次 API）。所以这里换成哨兵：哪条路径没被桩覆盖，
    冒烟立刻红成 `RuntimeError: 模拟沙箱禁止出站`，而不是静默花钱。
    """

    def __getattr__(self, name):
        raise RuntimeError(
            "模拟沙箱禁止出站：有一条路径绕过了桥（大概率是 api_client 新增了方法）。"
            "把它一并加进 scripts/sim/driver.py::install_stubs。")


def install_tool_shield(blocked_sink: Optional[List[dict]] = None) -> None:
    """只装执行层屏蔽（不拦出站）。

    `--reply-source model` 用它：那时候我们要的就是真模型真调用，但**不许**
    真去动本机文件、发 QQ、开网页。两层分开装，是为了让"真跑一场"和"零出站
    自检"共用同一张屏蔽表，而不是各写一套。
    """
    from src.tools import spec as tools_spec

    # 幂等：tool_loop 与 driver 可能各装一次，重复包装会把拦截记两遍。
    if not getattr(tools_spec.execute, "_sim_wrapped", False):
        tools_spec._sim_original_execute = tools_spec.execute   # 供测试还原
        guarded = sandbox_policy.wrap_execute(tools_spec.execute, blocked_sink)
        guarded._sim_wrapped = True        # type: ignore[attr-defined]
        tools_spec.execute = guarded


def uninstall_tool_shield() -> None:
    """把 `tools_spec.execute` 还原成没包装的那份。

    只在**同进程重复使用**时要紧：driver 单次跑完进程就退，包装随进程消失；
    而 pytest 把所有用例塞进一个进程，`test_sim_driver` 装完的屏蔽会一路留到
    `test_tools_spec` 那里（2026-10-29 全档实测红三条）。测试用 fixture 还原。
    """
    from src.tools import spec as tools_spec

    original = getattr(tools_spec, "_sim_original_execute", None)
    if original is not None:
        tools_spec.execute = original
        try:
            del tools_spec._sim_original_execute
        except AttributeError:
            pass


def install_stubs(api, bridge: Bridge, provider: str,
                  blocked_sink: Optional[List[dict]] = None,
                  markup_sink: Optional[List[dict]] = None) -> None:
    """把 provider 实现 + 工具循环 + 流式 + 三个 client 全部拦在这个进程里。

    覆盖面（2026-10-29 实测口径）：
      * `_chat_with_{deepseek,openai,claude,local}` —— `chat()` 的分发目标；
      * `chat_tools` —— `tool_loop.py:110`，**绕过 _chat_with_ 系列**，自己发请求；
      * `chat_stream` —— 流式路径，内部同样自己发请求；
      * `deepseek_client` / `openai_client` / `claude_client` —— 哨兵兜底。

    批次 2 起还做两件额外的事：
      * `chat_tools` 解析正文里的 `[[tool:name {...}]]` 标记 → `ToolCallReq`，
        让真 `tool_loop` 跑起来（护栏一并被测到）；
      * 用 `sandbox_policy.wrap_execute` 包住 `tools_spec.execute`，把会捅出
        沙箱的工具短路掉。
    """
    from src.core.api_client import ToolCallReq, ToolReply
    from src.tools import spec as tools_spec

    known = []
    try:
        known = tools_spec.registry().names()
    except Exception:                   # noqa: BLE001 —— 注册表坏不该拖垮模拟
        known = []

    async def stub(*args, **kw):
        # 实例属性上的函数不会绑 self，所以 args 就是
        # (messages, persona, max_tokens, thinking?, scene?) —— 四个 provider
        # 实现的位置参数各差一个 thinking/scene，统一按位置取前三个。
        messages, persona = args[0], args[1] if len(args) > 1 else None
        max_tokens = args[2] if len(args) > 2 else kw.get("max_tokens", 0)
        return await bridge.reply(provider, messages, persona, max_tokens)

    for name in ("_chat_with_deepseek", "_chat_with_openai",
                 "_chat_with_claude", "_chat_with_local"):
        setattr(api, name, stub)

    async def chat_tools_stub(messages, persona, tools, **kw):
        text = await bridge.reply(provider, messages, persona, kw.get("max_tokens") or 0)

        # echo 探针：每轮第一拍塞一个安全工具调用，让本地回归也覆盖工具链路。
        if bridge.source == "echo" and bridge.probe_tools and bridge.turn_calls == 1:
            text = text + "\n" + tool_markup.render(
                "remember_about_me", {"fact": "sim-probe: 这轮只是自检"})

        res = tool_markup.parse(text, known=known)

        if markup_sink is not None:
            for err in res.errors:
                markup_sink.append({"seq": bridge.seq, "kind": "error",
                                    "reason": err.reason, "name": err.name,
                                    "raw": err.raw})
            for call in res.calls:
                markup_sink.append({"seq": bridge.seq, "kind": "call",
                                    "name": call["name"],
                                    "arguments": call["arguments"],
                                    "known": bool(call.get("known", True)),
                                    "blocked": sandbox_policy.is_blocked(str(call["name"]))})

        calls = []
        for k, call in enumerate(res.calls, start=1):
            raw = json.dumps(call["arguments"], ensure_ascii=False, sort_keys=True)
            calls.append(ToolCallReq(id=f"sim{bridge.seq}-{k}",
                                     name=str(call["name"]),
                                     arguments=dict(call["arguments"]),
                                     raw_arguments=raw))
        return ToolReply(text=res.clean, tool_calls=calls)

    async def chat_stream_stub(messages, persona, **kw):
        text = await bridge.reply(provider, messages, persona, kw.get("max_tokens") or 0)
        yield text

    api.chat_tools = chat_tools_stub
    api.chat_stream = chat_stream_stub
    for attr in ("deepseek_client", "openai_client", "claude_client"):
        setattr(api, attr, _OutboundBlocked())

    install_tool_shield(blocked_sink)


def load_scenario(path: Optional[Path], persona: str, rounds: int) -> dict:
    if path is None:
        return {"name": f"adhoc-{persona}", "persona": persona,
                "contact_id": f"sim_{persona}", "trust_tier": 3,
                "sender_name": "主人", "rounds": rounds}
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("name", path.stem)
    data.setdefault("rounds", rounds)
    data.setdefault("trust_tier", 3)
    data.setdefault("sender_name", "主人")
    data.setdefault("contact_id", f"sim_{data['name']}")
    return data


async def run(scn: dict, box, source: str, timeout: float,
              round_timeout: float, sandbox: Path,
              probe_tools: bool = False) -> dict:
    prepare_env(sandbox)

    from src.core.api_client import APIClient        # noqa: E402
    from src.core.chat_manager import ChatManager     # noqa: E402
    from src.models.config import ConfigManager       # noqa: E402
    from src.models.persona import PersonaManager     # noqa: E402
    from src.services.storage_service import StorageService  # noqa: E402
    from src.utils import path_utils                  # noqa: E402

    signals: List[dict] = []
    handler = _SignalCollector(signals)
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    cfg = ConfigManager()
    provider = (getattr(cfg.config, "default_provider", "") or "deepseek").lower()
    api = APIClient(cfg)
    bridge = Bridge(box, source, timeout, probe_tools=probe_tools)
    blocked: List[dict] = []
    markup: List[dict] = []
    if source == "model":
        # 真模型当大脑：不打任何出站桩，只保留执行层屏蔽。
        install_tool_shield(blocked)
    else:
        install_stubs(api, bridge, provider,
                      blocked_sink=blocked, markup_sink=markup)

    db_path = path_utils.data_root() / "chats.db"
    cm = ChatManager(api, PersonaManager(), cfg,
                     storage=StorageService(db_path=str(db_path)))

    # 前置校验：人设不存在时 `switch_persona` 会建一个空壳会话，之后每轮
    # `get_ai_response` 秒退返回 None —— 50 轮刷出 50 条「空回复」，看起来像
    # 链路坏了，实际是名字写错（2026-10-29 实测：5 场 × 50 轮全栽在这）。
    if not cm.persona_manager.get_persona(scn["persona"]):
        raise SystemExit(
            f"人设「{scn['persona']}」不存在；可选："
            f"{cm.persona_manager.get_persona_names()}")

    cm.switch_persona(scn["persona"], contact_id=scn["contact_id"])

    script = list(scn.get("script") or [])
    rounds = int(scn.get("rounds") or len(script) or 1)
    t0 = time.monotonic()
    ok = 0
    failures: List[dict] = []

    for i in range(1, rounds + 1):
        text = script[(i - 1) % len(script)] if script else SIM_PROMPTS[(i - 1) % len(SIM_PROMPTS)]
        bridge.turn_calls = 0        # 每轮的"第一拍"从这里重新数
        cm.add_user_message(text, contact_id=scn["contact_id"],
                            trust_tier=scn.get("trust_tier"),
                            sender_name=scn.get("sender_name"),
                            is_group=bool(scn.get("is_group", False)))
        try:
            msg = await asyncio.wait_for(cm.get_ai_response(), timeout=round_timeout)
        except Exception as exc:                    # noqa: BLE001 —— 单轮炸不该带走整场
            failures.append({"round": i, "error": f"{type(exc).__name__}: {exc}"})
            box.transcript(kind="error", round=i, error=f"{type(exc).__name__}: {exc}")
            continue
        reply = getattr(msg, "content", None) if msg is not None else None
        if not reply:
            failures.append({"round": i, "error": "空回复"})
            box.transcript(kind="empty", round=i, user=text)
            continue
        ok += 1
        box.transcript(kind="turn", round=i, user=text, assistant=reply)

    call_rows = [m for m in markup if m.get("kind") == "call"]
    tool_names = sorted({str(m.get("name")) for m in call_rows})
    summary = {
        "scenario": scn["name"],
        "persona": scn["persona"],
        "contact_id": scn["contact_id"],
        "rounds": rounds,
        "ok": ok,
        "failed": len(failures),
        "failures": failures[:20],
        "provider": provider,
        "bridge_calls": bridge.calls,
        "bridge_timeouts": bridge.timeouts,
        # 工具决策（批次 2）：子代理想调什么、有没有瞎编、有没有撞屏蔽表
        "tool_calls": len(call_rows),
        "tool_names": tool_names,
        "tool_unknown": len([m for m in call_rows if not m.get("known", True)]),
        "tool_blocked": len(blocked),
        "tool_markup_errors": len([m for m in markup if m.get("kind") == "error"]),
        "probe_tools": bool(probe_tools),
        "reply_source": source,
        "db_path": str(db_path),
        "sandbox_used": str(path_utils.data_root()),
        "wall_s": round(time.monotonic() - t0, 2),
        # 一次 bridge 调用都没有 = 这轮根本没走到模型层（人设错、会话空、
        # 提前 return）。这种场次看起来"跑完了"，实际什么都没测。
        # model 模式压根不走桥，所以这条判据对它不成立。
        "suspicious_zero_calls": bridge.calls == 0 and rounds > 0 and source != "model",
        "signals": signals[:200],
    }
    (box.dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    # 工具决策与拦截明细单独落盘：summary 只放计数，明细给裁判和复盘看。
    _dump_jsonl(box.dir / "markup.jsonl", markup)
    _dump_jsonl(box.dir / "blocked.jsonl", blocked)
    return summary


def _dump_jsonl(path: Path, rows: List[dict]) -> None:
    if not rows:
        return
    try:
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                        encoding="utf-8")
    except OSError:                     # 落盘失败不该让整场结果消失
        pass


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="自博弈 driver（真实链路 + 邮箱大脑）")
    ap.add_argument("--box", required=True, help="邮箱/取证目录")
    ap.add_argument("--sandbox", default=None, help="数据沙箱根（默认 box/sandbox）")
    ap.add_argument("--scenario", default=None, help="场景 JSON 路径")
    ap.add_argument("--persona", default="银狼")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--reply-source", choices=("echo", "mailbox", "model"), default="echo",
                    help="echo=本地桩；mailbox=编排会话中继；model=真模型真出站（只留执行层屏蔽）")
    ap.add_argument("--reply-timeout", type=float, default=300.0)
    ap.add_argument("--round-timeout", type=float, default=180.0)
    ap.add_argument("--tool-probe", action="store_true",
                    help="echo 模式下每轮第一拍吐一个工具标记，覆盖工具链路")
    args = ap.parse_args(argv)

    box_dir = Path(args.box).expanduser().resolve()
    sandbox = Path(args.sandbox).expanduser().resolve() if args.sandbox else box_dir / "sandbox"
    scn = load_scenario(Path(args.scenario) if args.scenario else None,
                        args.persona, args.rounds)

    # 邮箱模块要在 src 之前导入（它不依赖 src，纯标准库）
    sys.path.insert(0, str(_ROOT))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mailbox import Mailbox

    box = Mailbox(box_dir)
    summary = asyncio.run(run(scn, box, args.reply_source,
                              args.reply_timeout, args.round_timeout, sandbox,
                              probe_tools=args.tool_probe))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["failed"] == 0 and not summary["suspicious_zero_calls"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
