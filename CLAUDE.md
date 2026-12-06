# 普瑞赛斯 (Puresis) — 项目指令

PyQt6 桌面 AI 聊天伴侣。多角色人设 + 语音 + 屏幕感知 + 游戏模式 + 深/浅双主题。
本文件只放**约束、命令、结构**；设计与历史材料在别处（下一节）。
（2026-09-12 瘦身：原 16k 字符里的样例代码与通用论述已搬到 `docs/superpowers/legacy/claude-md-samples.md`
 —— 那些内容每轮都注入却**已与仓库不符**，留着会误导。）

## 权威文档（冲突时以它们为准，不要以本文件里的概述为准）

| 要什么 | 读哪 |
|---|---|
| **当前视觉语言（v3「台面」）** — 锚/令牌/布局/验收/踩坑 | `docs/superpowers/plans/2026-11-02-视觉语言v3-台面.md` |
| 设计规格（v1/v2 历史，令牌层沿革与断点口径仍有效） | `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` |
| 阶段计划与**逐任务完成记录** | `docs/superpowers/plans/` |
| 当前进度、已登记的坑、下一步 | memory: `ui-redesign-state.md`（+ `qt-*.md` 那几条 Qt 陷阱） |
| 历史样例代码（**勿据此写码**，已过时） | `docs/superpowers/legacy/claude-md-samples.md` |

## 环境

- Python 3.12+（PEP 585 泛型与 PEP 604 联合类型已在用；anthropic 1.x / openai 3.x 亦要求
  `Requires-Python >=3.10`）；依赖 `pip install -r requirements.txt`
- PyQt6（GUI）/ anthropic 1.x + openai 3.x（两家 API，DeepSeek 走 OpenAI 兼容口）/ qasync（事件循环）

## 常用命令（都已验证可用）

```bash
python main.py                 # 跑应用（pythonw main.py 无控制台）
python -m pytest tests/ -q     # 全量测试 —— **唯一入口**（2172 个测试，约 5-6 分钟）
                               # ⚠️ 根目录**没有** test_gui.py / test_api.py / test_speech_recognition.py
                               #    （旧文档让跑的那几个不存在，别找了）

# 快速验证（开发时推荐）
python -m pytest -m smoke -q                              # 核心冒烟：22 条，启动/渲染/发消息/流式/主题（约 10s）
                               #   ↑ `-m smoke` 只收集带该标记的文件：全量收 155 个文件要 3.2s，会挤掉这份预算
python -m pytest tests/test_chat_glass.py -q              # UI 契约层（约 10s）
python -m pytest tests/test_reply_pipeline.py -q          # 回复管线（约 5s）
python -m pytest tests/test_smoke_glass.py -q             # 冒烟测试（约 2s）

python -m pytest tests/test_chat_glass.py -q -k "关键词"  # 单文件/单用例
python scripts/preview_main.py      # 整窗预览（四角色 × 深浅）
python scripts/probe_bubble_clip.py # 现场探针：**退出码 != 0 就是有缺陷**
python scripts/token_ledger.py      # 会话 token 账单（只读；口径与实测基线写在 docstring 里）
```
打包：`build.bat`（= `scripts/build.py` 的入口）。**默认打干净包**：空库 + 脱敏
settings（凭证清空、去掉 `state.last_session_id`），构建后自检「包里不许有真实消息/
密钥」，不通过退出码 2。要打含自己聊天记录的自用包：`build.bat --with-user-data`。
`--skip-models` 跳过 1.4GB 模型复制，`--dry-run` 只看计划。
**不要再手工 `pyinstaller Puresis.spec`**：spec 单独跑会走「既无 staging 也无
staging 开关」的分支 → 两个用户数据文件都不打（能跑，但没有默认配置），
用 build.py 才会带上脱敏配置。备份走 `sqlite3.Connection.backup()`，不是 copy2
（WAL 下 copy2 实测丢 5/1149 条）。门禁：`tests/test_build_packaging.py`。

## 结构（只列会用到的）

```
main.py                  # 入口（含非致命 excepthook：渲染期异常会记 logs/ + crash.log）
src/core/                # 业务：chat_manager / api_client / …
src/models/              # 数据模型：persona / config
src/gui/                 # 视图：main_window / chat_view / chat_widgets / settings_panel /
                         #      glass_decor(契约) / design_tokens(令牌层) / styles / layout_breakpoints
src/services/            # 服务：storage / notification(游戏模式) / vision / sticker / …
config/default_personas.py   # 人设**唯一真源**（含 system prompt 与语音参数）
data/chats.db            # 聊天历史（明文 SQLite）
docs/superpowers/        # specs / plans / legacy
scripts/                 # preview_*.py（预览）/ probe_*.py（现场探针）/ 工具脚本
```

## 核心组件（一句话each）

- **API**：`src/core/api_client.py` —— Claude 与 OpenAI 兼容两种 provider，密钥加密存储。
- **人设**：`src/models/persona.py` 管配置；**四个角色是 银狼 / 凯尔希 / 流萤 / 普瑞赛斯**
  （旧文档写的"游戏伙伴/冷静分析师/幽默伙伴/叙事向导/竞争教练"是错的，别照抄）。
- **存储**：`src/services/storage_service.py` → `data/chats.db`（sessions / messages）。
- **游戏模式**：`src/services/notification_service.py`，`Ctrl+G` 切换，游戏态自动缩短回复。

## UI 口径（改界面之前必读；P1–P3 已落地）

- **令牌层**：`src/gui/design_tokens.py`（纯 stdlib，无 Qt 依赖）+ `src/gui/styles.py` 的
  `resolved_tokens() / set_persona_accent() / set_theme_mode()`。
  **禁止**新代码从旧 `Theme` 取色 —— 两套色板并存是过渡态，旧的那套正在退场。
- **字号一律 px 口径**：`px_font / px_mono_font / chat_font_px`。
  用 pt 会在本机（logicalDotsPerInch=120）被 ×1.667 —— 同一个界面两种字号的经典来源。
  **P6 起全仓只有这一把尺子**：`mono_font`/`sans_font`/`_try_mono_font` 已删除，
  全树（含 `scripts/`）不许再出现 `QFont(name, size)` 两参形态或 `setPointSize`。
- **控件字体走 `apply_px_font(widget, 设计值px, kind, bold=False)`，不要自己 `setFont(px_font(...))`**。
  后者是**烘焙式**的（构造那一刻把像素值写死），事后改字号设置**到不了**它 —— 那正是
  P6 修的缺陷。`apply_px_font` 会把设计值**登记在控件自己身上**，字号一变由
  `refresh_px_fonts()` 按当前 base 重发全界面。**凡影响那个 QFont 的东西都要一起登记**
  （字重就是靠 `bold=` 进登记的），否则第一次拨字号就被静默抹掉。
  唯一例外：控件的字号若由**契约 QSS** 下发（如 `#GlassInputHint`），就**别**登记 ——
  一个属性只许一个写入者。**"谁赢"不是时序问题**（2026-09-15 两处独立实测）：QSS 是
  确定性的赢家 —— 它声明过的那个属性，之后 `setFont` 写进去的值会被压回去（连显式
  `setFont(px_mono_font(99))` 都改不动它声明的字重）；所以"登记了但另有 QSS 在写它"
  是**形同虚设**，别指望它兜底。**字号由契约下发的那批控件，家族走 `px_family_font(kind)`**
  （只给家族、不给字号），如 `chat_view.py` 输入行那几个字形键。
  门禁：`test_chat_glass.py` 的
  `test_no_point_sized_fonts_anywhere` / `..._reaches_the_titlebar` /
  `test_every_registered_px_font_follows_the_setting` /
  `test_no_font_pinned_widget_outside_the_registry` / `test_qss_never_writes_a_registered_px_font` /
  `test_contract_font_sized_widgets_only_get_a_family`。
- **视觉契约**（v3 起名字里的"玻璃"只是历史包袱，配方里没有玻璃）：控件在
  `glass_decor.py` 认领 `objectName`，样式由 `glass_qss()` 从**祖先**下发；`glass_qss()`
  本身只是转调 `theme_v3.build_qss(t, scale)` —— **QSS 只有一个配方源**
  （`src/gui/theme_v3.py`），改视觉改那里，不要在各处内联表里打补丁。
  控件**不得**自带内联样式表：它落在更近的一层，声明的属性会以更高优先级压过契约
  （"就近级联覆盖"，不是"截断"）。
- **自带内联表的控件**（非契约件，如自建弹窗）：契约件禁止内联表；非契约件的内联表必须
  `#objectName` 限定（禁裸类型/裸声明），且不得与契约同名属性冲突。
  **豁免清单**（spec §6.2 的"`color` 形参自成一体的老约定"，构造时给色；2026-09-21 收窄：
  **2026-10-22 再收窄为仅 `NeonBadge`** —— `PixelDivider` / `NeonCorner` 已删，原文留 spec 不删）：
  `NeonBadge` —— 本条对它不适用，spec 为准。**别拿它当
  "裸选择器没事"的先例**：它是**叶子像素件**（自带表、无子孙、不嵌别的契约件），裸选择器
  的作用域里没有别人可伤；**自建弹窗不满足这一条**（它嵌真实子控件），按上文照收。
  为什么：裸选择器在**本控件子树**内相当于 `*{...}`，会连子孙一起匹配；而更近一层声明的
  同名属性即使选择器更弱也会赢 —— 于是远处一个不相干的控件悄悄改了契约件的颜色。
- **已踩过的 Qt 坑**（改 UI 前扫一眼 `memory/`）：`WA_StyledBackground` 不设则背景不画；
  首次 polish 前量尺寸/取字体是错的；`QScrollArea.setWidget()` 会顺手打开 autoFillBackground；
  `QTextEdit/QTextBrowser` 的 `setTextWidth()` 会被基类在 resize 时改成视口宽。

## 安全

- API 密钥：Windows DPAPI 加密（绑定当前用户，无明文文件）；环境变量
  `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` 优先级更高。
- `config/settings.json` 不进版本控制。`data/chats.db` 是**明文** SQLite，别外传。

## 工作纪律（都是这个仓真付过学费的）

1. **报障/提问 ≠ 改代码授权**：先把结论、证据、影响面说清楚，等一句明确的"改"再动手。
2. **验收必须落到像素/行为**：字符串层全绿而渲染全错，在这个仓发生过多次；
   断言要断"画出来了什么"，不是"规则写了什么"。
3. **每条修复配门禁 + 变异测试**：把修复改坏，门禁必须变红 —— 不红就是没测到点子上。
4. **流程按影响面分级**：改动跨文件、或有设计面（新组件、改口径）→ 实现 + 规格审查 +
   质量审查；纯局部（改一行取值、补门禁）→ 实现 + 变异自检 + 一次窄口径审查。
   **动常量/几何/限宽/色值一律算有设计面**（"就改一个数"最常掀翻别的门禁）。
5. **阶段收尾 = 测试绿 + 提交 + 更新 `memory/ui-redesign-state.md`**：状态要能从仓库
   重建，不能只活在对话里（会话会轮换）。
6. **省 token 的执行习惯**：互不依赖的命令并成一个消息发；测量写成"一次跑完只打印摘要"
   的脚本；大文件别整读（grep + 带 offset 读，或交给子代理）；别反复跑全量测试。
7. **汇合点必须过门禁，注入型子系统先冻结**：`PromptBuilder` 是所有子系统的汇合点，
   每轮"她看到了什么"由它决定（2026-10-24 事故：银狼底座 3022 tok，固定预算 3200
   下记忆段一轮不落被断尾裁掉且只有 debug 日志）。记忆/生活段是 **P1 保送层**，
   配饰段（游戏/节奏/实时信息/表情包）才可裁且裁了必须 WARNING；改它或新增注入段
   前先跑 `tests/test_prompt_budget_gate.py`；裁剪可见化收尾前不再新增注入 P2 的子系统。
