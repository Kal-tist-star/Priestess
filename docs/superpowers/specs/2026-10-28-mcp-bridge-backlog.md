# MCP 桥接 —— backlog 设计（工具生态扩展）

状态：**backlog，不排期**。
触发条件（两条都满足才动工）：
1. 手上出现 **≥3 个"非接不可"的具体 server**——不是"生态里有很多"，是有名字、有用途、缺了就不行；
2. **`tool_router`（工具 schema 按需加载）先落地**。顺序反了会把 2026-10-24 银狼事故重演一遍。

来源：2026-10-28 逆向 AstrBot 4.29.3 后评估（`astrbot/core/agent/mcp_client.py`，
`MCPClient` 在 `:393`、`MCPTool` 在 `:794`）。用户决定：方案保留、写进设计、等有需求再提上来。

---

## 结论先写在这里

**现在不做。** 三条理由，按分量排：

1. **她的能力面已经覆盖绝大多数 MCP server**——文件、shell、Python、网页搜索、
   网页抓取、记忆、提醒、技能自建，全都有（逐项对照见下节）。
2. **预算是负的**：现行 22 个工具的 schema 实测 **3184 tok**（`build_registry()` 全量序列化，
   占本地窗口 32768 的 10%、占银狼 system prompt 25333 的 13%）。接 3 个 server 约
   **+1500~3000 tok**，因为每个 server 带 5-50 个工具、description 100-500 tok/个。
   而这个仓库的记忆注入同样是预算内的（`prompt_builder.py:513` 的 P2 逐段试装），
   工具描述涨上去，被裁的就是"她记得你"那部分。
3. **安全模型对不上**——见「安全边界」。

---

## 现在的能力面（实测，不是估计）

| 能力 | 现状 | 对应 MCP server | 要不要接 |
|---|---|---|---|
| 文件读写/移动/删除 | **已有**：`computer_fs`（`src/tools/computer.py:107`，7 种 op） | `server-filesystem` | **不接**。她的版本还能写 Python 脚本 |
| 跑命令/脚本 | **已有**：`computer_shell`（`computer.py:197`）、`computer_python`（`:230`） | —— | 不接 |
| 网页搜索 | **已有**：`web_search`（`builtin_web.py:288`，Bing+百度 HTML 解析） | `server-brave-search` 等 | 不接 |
| 抓网页 | **已有**：`open_url`（`builtin_web.py:301`，html→text，含 SSRF 防护） | `server-fetch` | 不接 |
| 记忆/知识图谱 | **已有且更强**：`remember_about_me` / `search_memory` + intimacy/trust/chemistry 三维 + bge-m3 语义索引 | `server-memory` | **不接**。`server-memory` 是纯 KV，维度更少 |
| 提醒/日程 | **已有**：7 个工具（`builtin_reminder.py` / `builtin_future_task.py`） | `server-time` | 不接 |
| 自建工具 | **已有**：6 个（`builtin_skills.py`，她能给自己写工具） | —— | 不接 |
| QQ/Qzone 侧 | **已有**：6 个（`builtin_qq.py` / `builtin_qzone.py`） | —— | 不接 |
| B 站 | **已有**：`bili_direct.py` 走官方 web-interface API | 第三方 bili-mcp | 不接 |
| **真浏览器操作** | **缺**。`open_url` 只发 HTTP 拿 HTML，SPA / 要登录 / 要点按钮的页面全废 | Playwright MCP / Chrome DevTools MCP | **唯一明确值得的** |
| **第三方账号数据** | **缺**（要 OAuth 流程 + 各家 API 差异） | Calendar / Notion / Slack / Spotify / Home Assistant | 看你有没有这些账号在用 |

一句话：**MCP 的边际价值只有两处——「真的能操作浏览器」和「连你已有的第三方账号」。
其余她本来就能做，而且做得更贴合这个项目。**

---

## 前置条件：工具 schema 按需加载

在动 MCP 之前必须先做这个。实测现状：

```
22 个工具 → schema 全量序列化 = 3184 tok
  memory 组  14 个  2204 tok
  qq 组       6 个   730 tok
  web 组      2 个   250 tok
最大单个：future_task_create 350 tok（109 字描述 + 完整 JSON Schema）
```

`src/core/tool_loop.py:106 schemas = [s.to_openai_schema() for s in specs]` 每轮都跑。
你发一句"在吗"，22 份说明书已经出门了。

**选定做法：语义 top-k（不是"摘要+展开"）**，理由是仓库里 `models/bge-m3` 已经在跑，
`data/memories/银狼_semidx.npz` 就是现成的向量索引，基础设施成本约为零：

- 一个 `src/core/tool_router.py`：嵌入、建索引（进程内缓存）、按当前用户消息取 top-k；
- `tool_loop.py:106` 改成走它：命中的 k 个给完整 schema，其余只给 `{name, summary}`；
- 粗筛仍保留 `registry.subset(groups=..., entry=...)`（`tool_loop.py:99` 已经在用）——
  两组过滤是串行关系，不冲突。

预期：常驻从 3184 → 约 400~700 tok（k=5~8 + 目录）。约 150-200 行。

不选"摘要 + 展开"（让模型先调 `describe_tool`）的理由：多一次 API 往返，
而且模型得先"意识到自己需要查说明书"——它通常不会。

---

## 架构草案（真做的时候照这个来）

只做 stdio，不做 SSE/HTTP。理由：本地进程可控、无端口、无鉴权问题。

```
src/services/mcp_bridge.py
    ├─ MCPServerConfig      # name / command / args / env / enabled
    ├─ load_config()        # 从 settings.mcp.servers 读，白名单校验
    ├─ MCPClient            # spawn / initialize / list_tools / call_tool / close
    └─ to_tool_specs()      # 每个 remote tool → 本地 ToolSpec
```

必须照抄 AstrBot 的三处细节（都是踩过坑的）：

1. **名字 sanitize 但只用于对外**——`astrbot/core/agent/mcp_client.py:794` 附近：
   `llm_tool_name = re.sub(r"[^A-Za-z0-9_-]+", "_", mcp_tool.name)`。
   MCP 工具名常带 `.`（`server.tool`），而 OpenAI 系 function name 只收
   `[a-zA-Z0-9_-]`。**对外用 sanitize 后的名字，回调时用原名**——两套名字要分开存。
2. **`_prepare_stdio_env`**（`mcp_client.py:251`）：Windows 下环境变量名大小写不敏感，
   传 env 时不能简单覆盖，要按大写键去重，否则会同时存在 `PATH` 和 `Path`。
3. **`_normalize_mcp_input_schema`**（`mcp_client.py:340`）：MCP 的 inputSchema 不一定
   带 `type`，有的 server 只给 `properties`。本地 `ToolSpec._validate_parameters`
   （`src/tools/spec.py:204`）要求 `type: object`，得补。

我们的 `group` 怎么映射：新增 `GROUP_MCP = "mcp"`，进 `GROUP_TIMEOUTS` 给 60s
（远程进程 + 网络往返）。**不进 `_DEFAULT_GROUPS`**——和 computer 组同样的理由，
它该是主人亲手打开的开关。

---

## 安全边界

### 1. SSRF 防护会绕过去

`src/tools/builtin_web.py:88 _private_reason` 和 `:124 url_reject_reason` 能拦住
"她自己去访问内网"这件事，因为请求是她发出来的，代码在拦截点上。

MCP 是**独立进程自己发请求**。你把 URL 递进去，它自己连，不经过我们的任何检查。
接 `server-fetch` 或 Playwright 这类"能访问任意 URL"的 server 时，
这一层防护等于不存在。

对策（如果真接）：要么不接这类 server，要么在 `to_tool_specs` 里给带 URL 参数的
工具加一道参数级拦截——但那只是打补丁，因为 server 内部可能从别的地方拿 URL。

### 2. 权限模型是进程级，不是函数级

`src/tools/spec.py:51-54` 的 `DANGER_SAFE` / `DANGER_CONFIRM` / `DANGER_DESTRUCTIVE`
是**函数级**：注册时声明"这个操作危险，执行前问主人"（`execute()` 里 `:561` 调 `_danger_gate`）。

一个 stdio MCP server 是 `npx -y 某包` 起的独立进程。它内部干什么、读了什么文件、
连了什么网，我们看不见。`danger=` 只能标在"这个工具整体危不危险"这一层，
粒度粗得多。

对策：所有 MCP 工具一律 `DANGER_CONFIRM` 起步；`owner_only=True`；
新增 `GROUP_MCP` 默认不启用；配置里的 `command` 走白名单
（AstrBot 的做法是 `_get_stdio_command_allowlist`，`mcp_client.py:148`）。

### 3. 依赖风险

`npx -y` / `uvx` 拉的是别人发布的包，今天干净不代表下次是。要么锁版本号，
要么本地 vendor。这条没有廉价解法。

---

## 成本清单（做的时候要认下来）

| 项 | 量 |
|---|---|
| 新代码 | `mcp_bridge.py` 约 200 行（stdio only、text content only） |
| 配置 | `settings.mcp.servers` 新增 schema + 白名单 |
| 测试 | 至少 8 条：spawn 失败、list_tools 超时、名字 sanitize、env 大小写、schema 补 type、call 超时、重连、进程退出清理 |
| token | 每 server +500~1000 tok（取决于工具数）→ **这就是为什么必须先做 schema 按需加载** |
| 故障面 | 多一类"子进程没起来/起来了没响应/退出码非零"的排查路径 |

---

## 明确不做

- **SSE / streamable HTTP 传输**——本地用不上，多一套鉴权和端口管理。
- **MCP resources / prompts**——只做 tools。resources 是另一套抽象，她现在的
  记忆/文件系统已经能覆盖。
- **server 端安装管理**（装包、升级、列已装）——AstrBot 的 `PluginManager`
  那套（`star_manager.py:1620 install_plugin`）是给多用户平台做的，这里不需要。
- **图像/音频 content 类型**——只支持 text。她处理图片走的是 `vision_service`
  那条独立链路（`message_flow.py:186`），不从工具进。
- **MCP 作为插件系统**——她的插件系统已经是 `builtin_skills.py`（她能给自己写工具），
  别再造第二套。

---

## 决策记录

| 日期 | 决定 | 理由 |
|---|---|---|
| 2026-10-28 | 暂不实施，转 backlog | 能力面重复（10/12 项已有）+ 预算负（+1500~3000 tok）+ 安全模型对不上 |
| 2026-10-28 | 若实施，先做 `tool_router` | 否则接上来的工具描述会挤掉记忆注入，等于拆掉刚修好的 P0 |
| 2026-10-28 | 只做 stdio + text content | 最小可用面，其余都是没需求的复杂度 |
