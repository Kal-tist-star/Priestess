# scripts/sim —— 自博弈模拟（批次 1 MVP）

用**真实** `ChatManager` 跑对话，只把「她的大脑」换成 JSONL 邮箱。生产 `src/`
零改动（唯一例外是 `PURESIS_DATA_ROOT` 沙箱开关，见 `src/utils/path_utils.py`）。

```
编排会话（ZCode 每晚 01:30）
  ├─ 模拟用户子代理 ──写 in.jsonl──┐
  │                                ├─ driver 进程（真链路）
  └─ 她的子代理 ◄──读 out.jsonl────┘
                                    └─ transcript.jsonl / summary.json（裁判读）
```

## 文件

| 文件 | 作用 |
|---|---|
| `driver.py` | 单场进程：建 ConfigManager/PersonaManager/APIClient/ChatManager，把 `_chat_with_*` 打桩成邮箱往返，逐轮 `add_user_message` → `get_ai_response` |
| `mailbox.py` | JSONL 邮箱（`out.jsonl` 出站 / `in.jsonl` 回填），按 `seq` 幂等，坏行跳过 |
| `smoke.py` | 多进程编排：10 场 × N 轮，汇总 `smoke_report.json` |
| `rubric.md` | 裁判 rubric v1（五维权重 + 0–3 锚点 + verdict.json 格式） |
| `scenarios/` | 重放场景库（P2 起，每个修掉的 bug 沉淀一条） |

## 跑法

自检（不需要任何子代理，验证链路不炸）：

```powershell
python scripts\sim\driver.py --box D:\AI\_tmp\sim\s01 --rounds 3 --reply-source echo
python scripts\sim\smoke.py --root D:\AI\_tmp\sim\smoke-1029 --sessions 10 --rounds 50 --parallel 3
```

真跑（编排会话中继）：

```powershell
python scripts\sim\driver.py --box D:\AI\_tmp\sim\real01 --reply-source mailbox --reply-timeout 600
# 另一侧：读 out.jsonl 的 call，写 in.jsonl 的 {"seq": n, "content": "..."}
```

## 邮箱协议

`out.jsonl`（driver → 编排）：

```json
{"seq": 1, "kind": "call", "provider": "deepseek", "max_tokens": 2048,
 "system_chars": 3309, "messages": [{"role": "user", "content": "..."}], "ts": 1.7e9}
```

`in.jsonl`（编排 → driver）：

```json
{"seq": 1, "kind": "reply", "content": "...", "ts": 1.7e9}
```

**幂等**：按 `seq` 建索引，同一 seq 重读不重放 —— 编排会话中途死掉重启后，
从头读 `out.jsonl` 也不会重演已答过的轮次（计划书 §8）。

## 沙箱

`--sandbox`（默认 `<box>/sandbox`）会被设进 `PURESIS_DATA_ROOT`，`data/chats.db`
落在里面。**真 `data/` 一个字节都不碰**，`summary.json` 里的 `sandbox_used` 是
运行时实测落点，不是你以为的路径 —— 裁判与日报都以它为准。

## 危险面

打桩面必须**四条一起**，少一条就真出站（2026-10-29 实测踩过，真烧了 API）：

| 打桩点 | 谁在调 | 为什么漏 |
|---|---|---|
| `_chat_with_{deepseek,openai,claude,local}` | `api_client.chat()` 分发 | 最直觉的一条 |
| `chat_tools` | `tool_loop.py:110` | **自己拿 `client.chat.completions.create()`**，绕开 `_chat_with_*`；主回复走的就是这条 |
| `chat_stream` | `get_ai_response_stream` | 同样自己发请求 |
| `deepseek_client` / `openai_client` / `claude_client` | 上面的漏网路径 | 换哨兵 `_OutboundBlocked`，任何真调用抛 `RuntimeError: 模拟沙箱禁止出站` |

哨兵的作用不是"兜底能跑"，而是**把漏网变成红灯**：冒烟里出现
`RuntimeError: 模拟沙箱禁止出站` 就说明 `api_client` 又长了新方法，去
`install_stubs` 补一条。

除 `_chat_with_*` 之外的桩**一个都没有**：工具循环、记忆写入、情感分析、里程碑
都是真的。所以：

- 需要真机副作用的工具（`computer` 写操作、`web` 提交）**别在场景里触发**；
- QQ 桥不接（driver 根本不建 `QqResponder`），协议校验本来就断链；
- 每场是独立进程 —— SQLite 单写、日志 handler 不串味。

## 已知偏差

大脑是 GLM 不是 DeepSeek，人格一致性评分有系统性偏差；v1 只做批内相对排序与
绝对红线立案（详见 `rubric.md` §5）。行为类立案必须在真 provider 上抽查复核。
