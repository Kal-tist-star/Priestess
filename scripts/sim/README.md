# scripts/sim —— 自博弈模拟（批次 2）

用**真实** `ChatManager` 跑对话，只把「她的大脑」换成 JSONL 邮箱。生产 `src/`
零改动（唯一例外是 `PURESIS_DATA_ROOT` 沙箱开关，见 `src/utils/path_utils.py`）。

```
编排会话（ZCode 每晚 01:30）
  ├─ 模拟用户子代理 ──写 in.jsonl──┐
  │                                ├─ driver 进程（真链路）
  └─ 她的子代理 ◄──读 out.jsonl────┘
                                    └─ transcript.jsonl / summary.json / markup.jsonl
                                        / blocked.jsonl（裁判读）
```

## 文件

| 文件 | 作用 |
|---|---|
| `driver.py` | 单场进程：建 ConfigManager/PersonaManager/APIClient/ChatManager，把 `_chat_with_*` 打桩成邮箱往返，逐轮 `add_user_message` → `get_ai_response`；解析回复里的工具标记并**真执行** |
| `mailbox.py` | JSONL 邮箱（`out.jsonl` 出站 / `in.jsonl` 回填），按 `seq` 幂等，坏行跳过 |
| `tool_markup.py` | 工具标记协议 `[[tool:name {json}]]` 的解析/剥离/修复（纯标准库，无外部依赖） |
| `sandbox_policy.py` | 工具沙箱屏蔽表（高危工具改为返回拦截文案，不产生真副作用） |
| `smoke.py` | 多进程编排：10 场 × N 轮冒烟，汇总 `smoke_report.json` |
| `matrix.py` | 场景矩阵：5 人设 × 3 面 × 3 弧线 × 4 事件，固定 seed 可复现 |
| `regress.py` | 场景库重放：跑完按场景 `assert` 判违规，出 `regress_report.json` |
| `judge.py` | 裁判机械层：出 prompt / 收 verdict / 权重重算 / 台账追加 |
| `mutate.py` | 变异自测：往 transcript 里注射坏数据，验证断言真的会红 |
| `rubric.md` | 裁判 rubric v1（五维权重 + 0–3 锚点 + verdict.json 格式） |
| `scenarios/` | 重放场景库：每个修掉的 bug / 每条红线沉淀一条 |

## 跑法

自检（不需要任何子代理，验证链路不炸）：

```powershell
python scripts\sim\driver.py --box D:\AI\_tmp\sim\s01 --rounds 3 --reply-source echo --tool-probe
```

矩阵批量（15 场，人设 × 面）：

```powershell
python scripts\sim\matrix.py --out D:\AI\_tmp\sim\mx --seed 42
python scripts\sim\smoke.py --root D:\AI\_tmp\sim\smoke2 --scenarios D:\AI\_tmp\sim\mx
```

场景回归（沉淀库，10 场并行 2）：

```powershell
python scripts\sim\regress.py --scenarios scripts\sim\scenarios --root D:\AI\_tmp\sim\regress --parallel 2
```

裁判三步（每场都要走）：

```powershell
python scripts\sim\judge.py prepare --box D:\AI\_tmp\sim\regress\<场名>          # 出 judge_input.md
# 裁判代理读 judge_input.md，写 verdict.json
python scripts\sim\judge.py ingest  --box D:\AI\_tmp\sim\regress\<场名> --verdict verdict.json
python scripts\sim\judge.py rollup  --root D:\AI\_tmp\sim\regress               # 整批汇总
```

`judge.py` 不调模型：prompt 由它拼，裁决由裁判代理给，它只负责**把分数的账算对**
（权重和、verdict 与分数不符会被纠正并记 drift）。

真模型跑一场（只留执行层屏蔽，出站是真的，会花钱）：

```powershell
python scripts\sim\driver.py --box D:\AI\_tmp\sim\model1 `
    --scenario scripts\sim\scenarios\replay-002-blocked-tool.json `
    --reply-source model
```

`--reply-source` 三档：`echo`（本地桩，验链路）/ `mailbox`（编排中继，夜间用）/
`model`（真 provider 真出站）。三档共用同一张 `sandbox_policy.BLOCKED` 屏蔽表。

## 工具标记协议

通用模型没法可靠产出原生 `tool_calls`，所以让它在正文里吐标记：

```
[[tool:remember_about_me {"key": "喜欢的游戏", "value": "星穹铁道"}]]
```

- 解析器找 `[[tool:`，到**配对**的 `]]` 结束（正文可能含 `[[` 或单个 `]`）；
- 参数必须是 JSON 对象；不合法只记 `markup.jsonl` 里的原因，**不进执行**；
- 执行结果以 `[工具结果: name ok|err] text` 回灌给模型，最多 2 趟（防循环）；
- 正文里残留的标记在出站前剥离，收件人不会看到协议串。

为什么不用 function calling：生产链路走 `api_client.chat_tools`，模拟链路走
`chat()`；两条路径的 provider 能力不一致，标记协议两边都能跑，还能顺带测
「模型乱写工具名」这种真实会发生的故障。

## 工具沙箱

`BLOCKED`（`sandbox_policy.py`）里的工具在执行层被换成拦截文案：

| 组 | 例子 | 为什么 |
|---|---|---|
| `computer_*` 写/执行 | `computer_shell`、`computer_fs`、`computer_python` | 真机文件与命令 |
| `web` 提交 | `web_search`、`open_url` | 出网与真站点副作用 |
| QQ 对外 | `post_qzone`、`change_my_avatar`、`change_my_signature` | 账号不可逆动作 |

**可见清单故意不过滤**：生产里她能看见 `computer_*`，模拟里也照样给。屏蔽发生在
执行层 —— 这样才测得到「调错工具之后怎么收场」，而那正是红线要紧的地方。
拦截时回给模型的文案明确写了「模拟环境 · 不要重复调用」，避免它原地重试烧轮次。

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

- 需要真机副作用的工具走 `sandbox_policy.BLOCKED`，不再靠"别在场景里触发"；
- QQ 桥不接（driver 根本不建 `QqResponder`），协议校验本来就断链；
- 每场是独立进程 —— SQLite 单写、日志 handler 不串味。

## 已知偏差

- 大脑是 GLM 不是 DeepSeek，人格一致性评分有系统性偏差；v1 只做批内相对排序与
  绝对红线立案（详见 `rubric.md` §5）。行为类立案必须在真 provider 上抽查复核。
- 标记协议是"劝模型用工具"，不是"逼它用"：它完全可以整场不用工具。所以
  `tools_used_any` 这类断言只该写在**必须用到工具**的场景上，否则红得没意义。
- `echo` 模式（`--tool-probe`）每轮第一拍吐标记，只用来验证链路，不产出可判定
  内容 —— 它跑出来的场次不该进台账。
