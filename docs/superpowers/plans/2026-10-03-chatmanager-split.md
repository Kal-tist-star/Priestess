# chat_manager 拆分 · 批 1/7（服务取件器） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `src/core/chat_manager.py`（3187 行 god file）按**职责分片**拆出。第一刀 = 块 C1「服务取件器」（26 个 `_get_*` 懒加载 + `_is_local` 属性）——**公开面零变化、行为零变化**，只改"住在哪"。

**机制（本轮唯一设计决定）：分片 mixin** —— `class ChatManager(ServiceGettersMixin, …)`。为什么不整模块抽出（`prompt_builder` 那种）：

- 62 个方法与 23 个每人设 dict 缓存 + 懒加载属性深度耦合（`self.xxx` 满天飞），模块函数化要全改；
- 测试/脚本用 `ChatManager.__new__(ChatManager)` 造桩直调方法（不跑 `__init__`）——mixin 下属性解析不变，这套桩全线照旧；
- 公开面零变化：`from src.core.chat_manager import ChatManager` / `__init__` 签名 / `main_window` 7 处私有 `_get_*` 调用（1914/1510/1535/1565/1496/1522/1544 行）/ `wechat_bot` 的 `hasattr(_get_memory)` 探测 / `chat_manager.StorageService`·`logger` 等模块属性（scripts 沙箱在 patch）全部照旧。

**不变量（红线）：**

- `wechat_bot.py` 不碰；`storage = StorageService()` 直 new、函数级懒导入时机、静默 try/except 语义全部保留；
- **逐字节搬移**：注释/空行节奏原样；不顺手改名、清理、格式化；
- 每批收尾 = 全量绿 + 提交 + 更新 `memory/ui-redesign-state.md`；门禁随迁（pyflakes 目标列表逐批扩面）；
- **批 2–7 由用户看完批 1 的 diff 逐一放行**。

**前置状态:** `ui-redesign` = `master` = `ad5356f`（本地/远端同头）；全量 509 passed / 3 skipped（2026-10-03 两遍同读数）。

**批次表：**

| 批 | 内容 | 行量 | 风险 |
|---|---|---|---|
| **1（本批）** | C1 服务取件器：26 `_get_*` + `_is_local`（物理行 311–680） | ~370 | 低（纯模式化） |
| 2 | C4 文本后处理（`_humanize_response` 等，~50 条正则） | ~344 | 中（无现存测试 ⇒ 须同进程配对探针） |
| 3 | C7+C8+C9 游戏/屏幕/杂项小件 | ~200 | 中 |
| 4 | C2 会话管理（switch/load/save） | ~254 | 中 |
| 5 | C5 记忆胶水（含 get_ai_response 内嵌记忆段） | ~226 | 高 |
| 6 | C6 情绪管线（含内嵌段） | ~230 | 高 |
| 7 | C3 `get_ai_response` 编排 + stream 去重 | 最大 | 最高（主菜最后动） |

**批 1 执行详案（本提交逐条负责）：**

- 搬移：物理行 311–680（`_get_memory` … `_get_de_ai_processor` 的 `return`），含中段分节注释，逐字节；
- 删除：物理行 311–683（多删其与下一分节之间的 3 个空行），使 `_spawn` → `# 人设切换与会话管理` 的间距落回文件既有分节节奏（3 空行 + 注释块 + 3 空行；与 L352–363「情感AI引擎懒加载」分节同款）；
- 新文件：`src/core/chat_parts/service_getters.py`（类 `ServiceGettersMixin`）+ 空 `__init__.py`；src 树 EOL = CRLF。脚手架（模块/类 docstring）按仓内常规风格（`api_client.py` 旁证），**搬移块保留原节奏**；
- `ChatManager` 类行改组合；顶部加一行相对导入（`from .chat_parts.service_getters import ServiceGettersMixin`）；
- 验收：全量绿（期望 513 passed / 3 skipped）· 取件器归位门禁（27 名住 mixin 且不回流类体 + ChatManager 可达）· pyflakes 扩面后绿 · LOC 棘轮上线（钉 ≤ 2810，此后每批下调）；
- 行号门禁勘察：`test_pet_emotion.py` 三处（:251/:372/:418）按 **AST 内容寻址**，不受行移影响；按**路径**读该文件的只有 pyflakes 夹具一处（已扩面）。`test_chat_glass.py:2101` 只是注释里提到文件名，无关。

**风险与缓解：**

- import 环：本片零顶层 import，结构上无环（约定：各片一律不 import chat_manager）；
- MRO 遮蔽：`test_no_shadowed_methods` 只查类内重复；子类不再定义这 27 名 ⇒ 唯一来源 = mixin。归位门禁条款①钉住；
- 排布差异：脚手架常规排布 vs 搬移块原节奏 —— 有意为之（逐字节纪律），别当脏数据顺手清。

---

（批 1 完成记录见提交信息与 `memory/ui-redesign-state.md`；本文件随批次推进追加记录。）

## 批 1 执行记录（2026-10-03，本笔提交）

**结果**：`chat_manager.py` 3187 → **2810 行**；`src/core/chat_parts/service_getters.py` 新增 392 行（含脚手架 docstring）+ 空 `__init__.py`；26 个 `_get_*` + `_is_local`（物理 311–680，370 行块）逐字节搬入 `ServiceGettersMixin`。chat_manager 侧仅两处实质改动：类行组合 `class ChatManager(ServiceGettersMixin):` + 顶部一行 import；公开面零变化。

**执行中两处发现**（计划外，均已验证处置）：

1. **深层包相对导入**：块内 25 处函数级懒导入须加深一层（`from ..services.X` → `from ...services.X`）—— 懒导入只在真调用时才炸，浅层测试全绿、唯 G1 全链路红。已记入 mixin docstring「唯一例外」。
2. **文件级死 import 显形**：死 import 门禁口径是「同文件内被使用」；`_get_config` 搬走后，chat_manager 里 3 处 `ConfigManager` import（原 427/597/1881）从「被同文件用法掩盖」变成真死。逐处删 import + 1 空行（恢复搬走后的原节奏），2816 → 2810。

**门禁**：归位 4 条（tests/test_chat_manager.py：27 名⊆mixin ∧ ∩类体=∅ ∧ ChatManager 可达 ∧ 牙口自检）· LOC 棘轮 `_LOC_PIN = 2810` 上线（此后每批下调）· pyflakes 目标扩面（chat_manager + chat_parts/service_getters）。

**审查补漏（独立只读审查发现，本批修复）**：`tests/test_get_ai_response_smoke.py` 的 pyflakes 夹具存在**真空通道**（预先存在，本批扩面后仍在其上）—— 只过滤 stdout 的 `undefined name` 标签，而 pyflakes 缺失/路径漂移时 rc=1、stdout 0 字节 ⇒ 过滤恒空 ⇒ 静默变绿。实测复现：`python -m pyflakes_missing_xyz` 与 `python -m pyflakes no/such/file.py` 均 rc=1 / stdout 0 / 真话在 stderr。修法：共享运行器三关（模块在 / 路径在 / stderr 空）+ 牙口自检（模块缺失、路径漂移必须红）。

**验证读数**：

- 全量 **514 passed / 3 skipped**（509 拆前 + 归位 4 + 真空通道牙口 1），退出码 0；
- 变异 4 组（全部还原后 sha 复核）：M1 `_get_dashboard` 改名 → 红 · M2 摘 `@property` → 红 · M3 类体植 `_get_zzz` 存活体 → 红 · M4 纯注释负控 → 绿；
- 搬移块 vs HEAD 逐行 diff = 恰 25 处、全部 `..`→`...`、0 意外（独立审查程序化核验）；
- 独立只读审查（子代理，HEAD=ad5356f；自陈边界：未跑测试，纯静态 + 探针）：A/B/C/E/F/G/I 过、D 过；「513」读数与其静态核到的事实自洽。

**范围外注记（登记不动）**：

- `模块清单.md` 整体陈旧（手工快照 2026-09-12，含 `keywords_to_string` 这类已不存在的引用）——待一次独立刷新，不随批次零敲 —— **已完成（2026-10-03 `9f04c60`：总览重统计 + 第五节脚本化重扫，A/B 表全部换代）**；
- 归位门禁的 `_class_body_defs` 牙口自检只测 happy path（审查注记）—— 反例可证伪性由变异 M1/M3 在真实仓库上的红实测覆盖，暂不另造；
- chat_manager 存留 1 条既有 pyflakes 告警（`conv_mode` 未用变量，HEAD 同款、非本批引入），未触碰。

**批 2–7**：待用户过目本批 diff 后逐一放行（计划原文：批 2 = C4 文本后处理，须配同进程配对探针）。

---

## 批 2–6 执行记录（2026-10-22 一并补记）

批 2–6 在 2026-10-22 一天内连续落地，**每批独立提交、独立过门禁**，公开面零变化。批次表的原始行量估算与最终实测有出入（原表按方法量估，实测按物理行），以实测为准：

| 批 | 提交 | 内容 | 新片 | chat_manager 行数 |
|---|---|---|---|---|
| 2 | `cf3d4c1` | C4 文本后处理（`_humanize_response`） | `text_postprocess.py` | 2806 → 2681 |
| 3 | `3e5f300` | C7/C8/C9 游戏回退 / 屏幕监听 / 杂项（14 方法） | `game_misc.py` | 2681 → 2452 |
| 4 | `db46745` | C2 会话管理（7 方法） | `session_ops.py` | 2452 → 2245 |
| 5 | `7f5e217` | C5 系统提示构建 + 记忆总结（5 方法） | `prompt_context.py` | 2245 → 1849 |
| 6 | 本批 | C6 回复后副作用扇出（`get_ai_response` 内 387 行 / 33 条顶层语句） | `post_reply_fanout.py` | 1849 → 1489 |

**累计：3187 → 1489 行（−1698，−53%）**，公开面零变化，全量门禁 937 通过。

### 各批的执行要点（与批 1 的差异）

- **批 2**：唯一需要「配对快照」的一批（`tests/test_chat_text_postprocess.py` 15 条，期望值 = 拆前同进程实测输出）。快照顺带暴露三处既有行为——`根据我的分析，` / `这是一个非常好的问题！` / `让我们一起共同努力吧！` 原正则本就匹配不到、原样保留。这属于既有行为，不在拆批范围，**未改**。
- **批 3**：`game_misc.py` 首次出现「一批多职责」的情况（游戏回退 + 屏幕监听 + 杂项 14 方法），按原文件的连续分节边界搬，未按语义再切。
- **批 4**：`uuid` 的归属随 `_build_session` 一起迁走；`chat_manager` 侧删死 import。**行尾**：批 2/3 新建的片是 LF，本批统一转 CRLF（项目源码树 EOL 约定）。
- **批 5**：这批方法依赖 PromptBuilder / Storage / API 等外部服务，**没有独立快照门禁**，行为只由既有全量用例覆盖。事后证明这是唯一的薄弱点，见下条。
- **批 6**：扇出段不是独立方法而是 `get_ai_response` 里的一整段（10 个各自吞异常的 `try` + 23 条普通语句），抽成方法后**调用点必须留在原 `try:` 里** —— 段内 10 个 `try` 各吞各的，但段外语句仍靠外层 `except Exception as e: logger.error(f"AI 回复失败: {e}")` 兜底，搬走就等于改异常边界。新增门禁 `test_post_reply_fanout_call_stays_inside_outer_try` 钉住。随迁两个 import：`import os`（全文件只在扇出段用，chat_manager 侧删除）与 `SummaryService`（chat_manager 另有两处用，保留）。

### 批 5 留下的一处真 bug（批 6 发现并修复）

`_summarize_conversation` 搬进 `prompt_context.py` 后，它引用的 `SummaryService` 导入**没跟着走**，仍留在 `chat_manager.py`。后果：`await SummaryService.summarize(...)` 每次调用都是 `NameError`，而这个 `NameError` 被该函数自己的 `except Exception` 吃掉，只记一条日志——**全量用例照样全绿**。

为什么门禁没抓到：分片 mixin 没有 `__init__` 可兜底，测试也从不进这条路径（要真跑摘要）。批 6 修了导入，并补了两条通用门禁（`tests/test_chat_manager.py`）：

- `test_chat_parts_mixins_have_no_undefined_globals` —— 用 `symtable` 扫 `src/core/chat_parts/*.py`，凡是「函数里当全局读、但模块级既没赋值也没导入」的名字一律报出来。实测该判据在 `HEAD` 版 `prompt_context.py` 上确实报 `['SummaryService']`，在修复后为空；全 `src/` 126 个文件扫下来只剩 `__file__` 这种 dunder 误报（已加白名单）。
- `test_undefined_global_scanner_has_teeth` —— 漏导入必须红、正常导入必须绿。

**教训（给后续批次）**：逐字节搬移的「唯一例外」不止相对导入深度。**方法里引用的每一样东西都要核对归属**——尤其是那些「搬走方还留着一份、所以看起来还在」的 import。批 1–4 没出事只是因为被搬的方法恰好没用到 chat_manager 独有的导入。

---

## 批 7：判定不做（2026-10-22）

原表把批 7 写成「C3 `get_ai_response` 编排 + stream 去重 | 最大 | 最高（主菜最后动）」，只有这一行，从无执行详案。做完批 6 后判定**不做**，三条理由：

1. **剩下的是主菜，不是可搬的整块**。批 6 之后 `get_ai_response` 余下约 859 行，结构是「准备段（算她带着什么状态开口）约 450 行 + `api_client.chat` 主调用 + `ChatMessage` 构造与返回」。准备段在逻辑上就是一件事，再切成 mixin 只会得到一堆共享十几个局部变量的 `_xxx_part1/2/3`。
2. **「与 stream 去重」是改语义，不是搬移**。`get_ai_response` 与 `get_ai_response_stream` 实测确实有 54 条语句逐字相同（占 stream 107 条非空语句的 50%）、6 段连续 ≥3 行共 34 行，但两边的 `api_messages` 构造、`recent` 切片、`max_history` 处理有微妙差异。抽公共准备函数就得统一这些差异 —— 那是行为变更，需要重新定义两档的语义边界，不属于「只改住在哪」的拆批。
3. **现有门禁会整片塌**。`tests/test_pet_emotion.py` 有 5 条 AST 门禁直接锚这两个方法名的子树：`:257`/`:376` 断言 `get_ai_response` 只有 1 个、`:422` 是 stream 版、`:272` 要求 `clean_for_storage` 在该函数子树内、`:378-395` 要求 `save_memory`/`try_encode`/`record_exchange`/`_calculate_significance` 四个调用都在该函数内且不送 `response_text`、`:438-442` 要求 `clean_text` 只来自 `clean_for_storage`。搬出去就要把扫描面扩到跨 mixin（批 6 对 E8 已经这么做过一次，但那是因为那四个调用**整体**迁走、判据本身没变），而批 7 是**拆散**主调用，等于把「这些写入必须和主调用在同一个函数里」这条判据直接废除。

收益不成立（拆完仍剩 900 行主逻辑），风险最高，判据要弱化 —— 三条都指向不做。`main_window`（2434 行）/ `chat_view`（1485 行）是更有价值的下一批目标。
