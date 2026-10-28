# 逆向报告存档

**本目录只存档，不代表已排期。** 每份报告开头有状态行；下表是截至 2026-10-28 的落地对照。

| 报告 | 来源对象与版本 | 抓取日期 | 原始产物 |
|---|---|---|---|
| [2026-10-28-AstrBot-4.29.3-逆向报告.md](2026-10-28-AstrBot-4.29.3-逆向报告.md) | AstrBot（github.com/AstrBotDevs/AstrBot）4.29.3，AGPL-3.0-or-later，浅克隆 `D:\AI\astrbot`，377 行 | 2026-10-28 | AST 大纲 `D:\AI\astrbot\_re\o_*.md` 7 份 |
| [2026-10-28-Obsidian-1.14.5-逆向报告.md](2026-10-28-Obsidian-1.14.5-逆向报告.md) | Obsidian 1.14.5 官方 `obsidian-1.14.5.asar.gz`（9.02 MiB → 解包 371 文件），279 行 | 2026-10-28 | `D:\AI\obsidian\unpacked\`（app.pretty.js 182,521 行）+ `tools\re\` 4 个脚本 |

## AstrBot 报告 · 落地对照（P0–P6）

| 路线 | 状态 | 去向 |
|---|---|---|
| P0 上下文预算 | **已落地**（2026-10-28） | `src/core/context_budget.py` + `ChatManager._fit_context`，提交 82a5b1c；门禁 `tests/test_context_budget.py` + `tests/test_chat_manager.py` 接线三条 |
| P1 MCP 桥接 | **判为不排期** | `docs/superpowers/specs/2026-10-28-mcp-bridge-backlog.md`（触发条件两条，写在文内） |
| P2 Pipeline 洋葱 | 未做 | 处置见 `docs/superpowers/specs/2026-10-28-astrbot-p2-p6-disposition.md` |
| P3 工具超时 | **部分落地**（超时那半，2026-10-28） | `GROUP_TIMEOUTS` + `ToolSpec.timeout`，提交 4eaec93，门禁 `tests/test_tools_spec.py` / `tests/test_tool_loop.py`。**取消机制与中途插话（FollowUpTicket）两小件未做** |
| P4 限流 stall 语义 | 未做（等 NapCat 新版，无可测对象） | 同上处置文档 |
| P5 分段间隔对数化 | 未做（最便宜，一函数的活） | 同上处置文档 |
| P6 后台写库 | 未做（需先摸清写库点分布） | 同上处置文档 |

注意：AstrBot 报告第 0 节的**许可证约束仍然生效**——AGPL-3.0 传染，只抄结构与语义、实现自己写，不粘贴 AstrBot 源码。

## Obsidian 报告 · 落地对照

**结论：全部未动。** 三条路线（A 客户端侧改造 / B 服务端协议复现 / C 读源码二开）一条都没开工，当前没有任何排期或触发条件。读它只为搞清 Sync 数据面的加密栈与 API 面，属于知识储备。

报告自带的 5 条已知缺口在引用其行号与结论时必须记得：无 `index.js`（`package.json` 的 `main` 字段是开发残留，主进程实际入口是 `main.js`）、无 `node_modules`（`btime`/`get-fonts` 未随 asar 发布）、Electron fuses 状态未知、**所有 API 端点均为静态提取、未发请求验证响应形状**、bundle 单行导致行号只对 `*.pretty.js` 有效。
