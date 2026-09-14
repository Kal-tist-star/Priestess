# UI 重设计 · P5 收尾（死代码退场 + 旧主题残余） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 兑现 spec §7 的 P5 验收 —— **「无死代码引用，模块清单同步」** —— 并清掉 P3A/P3B/P3C 一路记在案上、明确划给 P5 的那几处旧 `Theme` 残余。

**本轮的核心手法：把"清理"做成 TDD。** 先立一条门禁「`src/` 下不得有零导入模块」，让它**红着列出今天所有该退场的文件**，再删到绿。这样"删干净了"不是我说了算，是门禁说了算；而且下次有人再留死文件，它会当场红。

**Architecture:** 三组，按**视觉影响面**而非文件数分组 —— 分组依据是"这条改完画面会不会变"，因为二者的验收判据完全不同。
- **A 组（零视觉变化）**：整文件/整函数退场，验收 = **删前删后 `preview_main.py` 出的 8 张图 sha256 逐张相同** + 全量测试绿 + 新门禁绿。这一组可以自动判定，不需要人看图。
- **B 组（改画面）**：旧 `Theme` 取色的活代码、契约缺失的交互态、内联表违反自家规矩的那几处。每一条都要你**先圈**再动 —— 它们不是"清理"，是**设计决定**。
- **C 组（只登记）**：把读数写进 `模块清单.md`，不动代码。

**Tech Stack:** PyQt5 QSS · 离屏渲染（`QT_QPA_PLATFORM=offscreen`）· pytest · AST 静态扫描

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §7（迁移路径表，P5 行逐字：*移除扫描线/网格默认启用、旧霓虹组件减少引用、文档更新* / 验收 *无死代码引用，模块清单同步*）、§6.2（内联表豁免名单）、§2 与 §5（气泡 130°）

**前置状态:** P3C 完成；本轮之前的「凯尔希换装」已提交 `97bb6dc` 并推送 `origin/ui-redesign`（346 测试绿）。全量测试入口 = `python -m pytest tests/ -q`。

**本计划的每一条事实性断言都经过一轮独立复核**（按当前树逐条核，未采信任何文档描述）。复核推翻了我此前的两处怀疑，都写在 §B 里。

---

## ⚠️ 开场前必须记住的五条既有口径

1. **P5 那行的原文只点名三件事**：扫描线/网格的默认启用、旧霓虹组件的引用数、文档。**"删掉所有零引用函数"不在 spec 里** —— 它是我的加法，所以要单独给你看（§C），别默认它获准了。
2. **`_SINGLE_PRODUCER_READING = 13` 必须不动，而这不是"凑"**：该门禁算 `live` 时本来就写死了 `if s.split(":")[0] not in _DEAD_SOURCE_FILES` —— 死文件的产出**早被滤掉**。所以删死文件后逐项重算应当**完全相同**；数字一旦动了，说明我顺手删了别的东西，那是红牌不是更新。
3. **动常量/几何/限宽/色值一律算有设计面**（CLAUDE.md 工作纪律 4）。B 组每条都是这一类，都要门禁 + 变异自检。
4. **`grab()` 会强制整树重绘** —— 像素门禁看不见"漏了刷新钩子"。A 组靠"删前删后同图"成立，恰恰因为它**不改**任何刷新路径；B 组谁碰了刷新路径，谁就得单独补 spy 断 `update()`。
5. **`persona_view.py` 里挂着 `get_scrollable_style` 的 import**。这个 import 是**活引用**（AST 看得见），所以 `get_scrollable_style` 在扫描表里不算"零引用" —— 它是"**只被死文件引用**"。删文件与删函数必须**同一批**做，否则中间态会造出一个真的零引用函数而门禁看不见。

---

## ✅ 已拍板（2026-09-14，用户看过对照板之后）

用户原话：**「都一起做」**。此前先出了四张对照板给他看效果：
`.superpowers/preview/p5_board_{B1,B2,B3,B7}.png`

| 决定 | 结论 |
|---|---|
| **B1 退出确认框** | **做**。悬停 霓虹青 `#00e5ff` → 角色色；框底 旧 `Theme` → 令牌 |
| **B2 角色头部** | **做**。深色 tagline `#4a3870`(1.77:1) → 令牌值 —— **这是修可读性，不只是统一口径** |
| **B7 `NeonDivider`** | **做**（与 B1/B2 同源：chrome 上的旧 `Theme` 取色） |
| **B3 背景网格** | **做**，且**降级进 A 组**（见下 —— 实测它只有 ~1% 幅度） |
| **A 组删除边界** | 做到 **③ 档**（三件死文件 + 只被死文件引用的函数 + `src/gui/` 的零引用类） |
| **不做 ④ 档** | `src/services/` 那 38 条是公开 API 形状，风险类别不同 |
| **`crash.log` 轮转** | **暂缓** —— 它是唯一动**存量数据**的一条，单独等一句话 |

⚠️ 出这四张图**没有把任何改动留在仓库里**：B1/B2 的"改后"是临时把补丁打进
`main_window.py` 截的图，截完立刻还原，sha 与开工前**逐字节一致**（`a5362f2b213beb44`）。
补丁工具按**行号**定位 + 逐行断言 —— 第一版按子串替换被 dry-run 拦下：`color: {t.text_primary};`
这种串在别的控件里也有同名的一份，按串换会**误伤 5 处**。

---

## A 组 · 零视觉变化（本组判据：**删前删后同图**）

### 判据定义（先写清楚，后面每条复用）

```
1) python scripts/preview_main.py        # 4 组合 = 4 整窗 + 4 抽屉 + 1 总览 = **9 张**
2) **稳定像素掩膜内逐字节比对**（不是 sha256 —— 见下）
3) python -m pytest tests/ -q            # 全绿，条数只减不增(删测试不算)
4) python -m pytest tests/test_smoke_glass.py -q -k reachable_producer   # 见 T1-3
```

#### ⚠️ 判据 2 的订正：原写的「8 张图 sha256 逐张相同」**是错的，两处都错**

**错一：张数。** `ALL_COMBOS` 只有 **4 组**（银狼/流萤 × 深浅），产出是 4 整窗 + 4 抽屉 + **1 总览** = **9 张**。
手抄组合表还会连累比对 —— `.superpowers/preview/` 里躺着**更早某轮**留下的 `main_kelsier_*.png` / `main_puresis_*.png`，按文件名 glob 会一起算进来，于是每次都"缺 2 张"。
**修法**：名单从 `preview_main.ALL_COMBOS` 推，不手写。

**错二（要紧的）：`preview_main.py` 的输出不是逐字节可复现的。**

同一份代码、干净环境（**不设 `QT_QPA_PLATFORM`**，让 `preview_main.py:82` 的 `setdefault(..., "windows")` 生效）连跑两次，**9/9 张 sha256 全不同**。实测差异谱（全 9 张合计，4,644,080 像素）：

| 阈值 | d≥1 | d≥8 | d≥32 | d≥64 | d≥128 |
|---|---|---|---|---|---|
| 像素数 | 4,588 | 3,519 | 1,668 | 738 | **120** |
| 占比 | 0.0988% | 0.0758% | 0.0359% | 0.0159% | 0.0026% |

**内容其实是确定的**（逐块放大看过：图标集合、文字、布局全同），差的是**抗锯齿** —— 图标边缘与 `bg_grid` 的稀疏点阵。
**关键**：d≥128 都还有 120 个像素 ⇒ **任何"幅值阈值"判据都分不开噪声与信号**，一个小改动（~120 像素）会整个淹在噪声里。

**试过"稳定像素掩膜"，结论是：不够稳，不能当严格判据。** 两次测量：

| 建掩膜 | 颗粒度 | 靶（独立一次跑） | 结果 |
|---|---|---|---|
| N=2 | 逐**像素** | 第 3 次 | 掩膜覆盖 99.957%，**违约 0 / 4,644,080 像素** |
| N=3 | 逐**字节** | 第 4 次 | 掩膜覆盖 99.935%，**违约 2,786 / 32,976,320 字节** |

N=2 那次"零违约"**是运气** —— 一次留出样本为 0，不等于集合稳定。N=3 换了颗粒度（逐字节的掩膜是逐像素掩膜的**超集**，更容易放进"其实会飘"的字节）后就被打穿。
**⇒ "稳定像素"这个前提在本工具上不成立**，掩膜只能把噪声从 0.076% 压到 0.008%，**压不到 0**。任何"掩膜内必须逐字节相同"的判据都会假红。

**已排除的两个嫌疑**（都实测过，都不是）：
- **窗口屏幕位置**：`win.move(80,60)` 固定后连跑两次，输出**仍然不同**；`devicePixelRatio` 稳定为 1.0。
- **`bg_grid` 的漂移动画**：`enable_drift()` 全仓**零调用者**（`_drift_enabled` 一直是 `__init__` 的 `False`），定时器从未启动，栅格相位恒为 0。

**抖动长什么样**（8× 放大逐个看过）：**头像边缘整体错开约 1 个像素**（抗锯齿随之变），**`bg_grid` 的某个格点落在像素边界上时着色与否不同**。是**亚像素相位**层面的抖动，不是内容差异 —— 文字、图标集合、布局全都一致。

### ⇒ A 组判据改成"**证明为主，像素为辅**"

1. **主判据 —— 证明，不是测量**：被删的每个模块由 T1 门禁证明**零导入**（`_importers_of` 空集），函数由 `grep` 证明全仓零引用。**没人 import 的文件不会被执行，也就不可能改变任何一个像素** —— 这比像素比对**更强**：像素比对只能证明"这次没看出变化"，证明能保证"不可能有变化"。
2. **辅判据 —— 全量测试绿**：346+ 条里含玻璃契约的像素级断言（`test_smoke_glass.py` 那批），它们断的是**画出来了什么**。
3. **烟雾 —— preview 跑得完、不崩，且掩膜内违约 ≤ 校准上限**（3 次基线跑的留出样本实测 2,786 字节，取 3× ⇒ **上限 8,000 字节**）。
   ⚠️ **这条的分辨率下限必须写明**：它**只能**发现有面积的变化；小于约 0.01% 画面的改动（一个图标、一小段字的颜色）**它看不见**。**不许拿它当"零视觉变化"的证据** —— 那是第 1 条的活。

> ⚠️ 上面那轮"preview 不可复现"的测量我**自己先踩了一次坑**：第一版核验脚本在父进程 `os.environ.setdefault("QT_QPA_PLATFORM","offscreen")` 之后用 `subprocess` 起 preview —— **子进程继承了 offscreen**，而那个平台**根本没有字体**（`preview_main.py:82` 的注释写着"要文字就得上真实平台"，`setdefault` 只认第一个写的值）。于是"run B"整窗文字全没画，量出 1~2% 的假差异。**子进程要显式 `env.pop("QT_QPA_PLATFORM")`**。

⚠️ **这条判据的边界要写在门禁的 docstring 里**：`preview_main.py` 只覆盖**主窗口 + 聊天区 + 抽屉**。它**看不见**退出确认框、设置面板、splash。所以 A 组只放"这些面之外的东西"；谁碰了那些面，谁就不许用这条判据（B 组各自单算）。

---

### - [x] T1 · 先立门禁：`src/` 下不得有零导入模块（**这条要红着开始**）· 2026-09-14 已落地

**Files:** `tests/test_smoke_glass.py`（新增用例，与既有的 `test_every_contract_has_a_reachable_producer` 同文件同风格）

**为什么放这个文件**：那里已经有 `_importers_of()` 这个按 AST 判 import 的 helper（它的 docstring 明说"注释里提一句不算"），P5 要的正是同一把尺子 —— 别另写一个。

1. **写用例 `test_no_module_is_unimported`**：遍历 `_app_source_files()`（已是 `src/**/*.py` + `main.py`，且已用 `utf-8-sig` 读 —— **`main.py` 带 BOM，裸 utf-8 会 `SyntaxError`**），对每个**模块**用 `_importers_of()` 求导入者集合，空集即红，报出文件名。
2. **跑一次，把红出来的清单逐字抄进本计划**（我预期是 `download_dialog.py`；其余以实测为准）。
3. **允许一份显式白名单**，口径同 `_UNPRODUCED_CONTRACTS`：每条带**理由**，且**数量钉死**（新增会红、被填上也会红）。第一批白名单只放"确实是入口或动态加载、静态看不见"的模块。
4. **变异自检（这条门禁的牙齿）**：随便新建一个 `src/gui/_p5_scratch.py` → 门禁**必须红**；删掉 → 绿。再在白名单里塞一个假条目 → 数量断言**必须红**。

---

#### ✅ T1 实测结果（2026-09-14）—— 我预期错了两处

**用例名落地为 `test_no_source_module_is_unimported`**（原计划的 `test_no_module_is_unimported` 与文件里既有的命名风格不合，改成 `_source_` 更好搜）。**红着跑出来的清单是 4 条，不是我预期的 1 条**：

| 零导入的模块 | 判定 |
|---|---|
| `src/gui/settings_view.py` | ✅ 计划内（③档：`src/gui/` 零引用） |
| `src/gui/persona_view.py` | ✅ 计划内 |
| `src/gui/download_dialog.py` | ✅ 计划内 |
| `src/services/audio_routing_service.py` | ⚠️ **计划外** —— `src/services/` **不在 ③档边界内**（拍板写的是"`src/gui/` 的零引用类"）。→ 走 T7 登记，**本轮不删** |

**⚠️ 更正 1（第 5 条，被门禁当场抓住）**：`src/services/rvc_service.py` 第一版**被判成死的** —— 而它**真的**被 `scripts/rvc_server.py:23,30` import，那支脚本又被**活代码** `voice_service.py:1065-1075 _ensure_rvc_server()` 以子进程拉起（`-p 9870 -d cuda`）。
**根因在我的门禁口径**：第一版把"导入者"也限制成 `_app_source_files()`（`src/` + `main.py`），**把 `scripts/` 整个排除**了。这条口径是从上面那条**契约**门禁抄来的 —— 那里排除 `scripts/` 是对的（预览沙箱认领了也没有用户可见的界面吃到），但**"模块存活"不是这么回事**：一支被 app 启动的脚本是**进程外的入口**，不是沙箱。
**修法**：`subjects`（被检对象）仍只算 `src/` + `main.py`；**`importers` 扩成 `subjects + scripts/**/*.py`**。修完 `rvc_service.py` 合法转绿。

**⚠️ 更正 2（文档层，归 T7 修）**：`模块清单.md:88` 写的「`src/services/rvc_service.py` 零引用（RVC 链路已下线）」——**"零引用"这半句是错的**（"链路已下线"那半句对：`voice_service.py:1039-1040` 的启动线程是注释掉的，写着「RVC 服务器暂时禁用」）。
这条错字被本计划 §T7 的 ⚠️ 引作"互证"，所以它**污染了两处**：T7 的 A 类表要按实测改口。
**RVC 是"停用"不是"拆除"**：机制四件套（`voice_service._ensure_rvc_server` → `scripts/rvc_server.py` → `rvc_service.py`，加 `speech_synthesis._rvc_postprocess_sync`）**都还在**，删它 = 拆一条 665 行的服务链路，**不属于 A 组"零视觉变化"**，也不是本轮范围。

**白名单读数**：`_ENTRY_MODULES` / `_ENTRY_MODULE_COUNT` 已建，T1 当时为空表。T2 删完三件后应只剩 `audio_routing_service.py` 一条待登记（见上表）。

> ⚠️ 踩过的坑照旧：变异夹具读写一律走**字节**（`read_text/write_text` 会 CRLF↔LF 来回翻译，每条变异的 sha 核对都会误报漂移）；锚点别切到行首（会把行尾换行一起吃掉，替换串不补 `\n` 就制造语法错）；写盘前先 `compile()` 一遍（**变异体编译不过也报"红"**，长得跟被杀一样）。

---

### - [x] T2 · 删三件死文件 + 三处引用（含 `persona_view` 那条悬空 import）· 2026-09-14 已落地

**Files:**
- 删 `src/gui/settings_view.py`（774 行）、`src/gui/persona_view.py`（741 行）、`src/gui/download_dialog.py`（181 行）
- `src/gui/styles.py:650-686` 删 `get_scrollable_style()`（37 行）—— 与 `persona_view.py:17` 那条 import **同批**做（见 §⚠️5）
- `Puresis.spec` 的 `hiddenimports` 里删 `'src.gui.settings_view', 'src.gui.persona_view'` 两行
- `CLAUDE.md` 删「死文件（全仓零导入，勿在此投入）：…」那一行
- `docs/模块清单.md` 对应两行
- `src/gui/styles.py:908` 那条注释里对死文件的提名
- `tests/test_smoke_glass.py`：`_DEAD_SOURCE_FILES` → `()`；`_UNPRODUCED_CONTRACTS["GlassTab"]` 的**理由文本要重写**（它现在写的是"唯一生产点在死文件 settings_view.py 里"，删完这句就成假的了）；`GlassPrimaryBtn` 那条理由**不动**（它的生产点在 `scripts/preview_glass.py`，而 `_app_source_files()` 只扫 `src/` + `main.py`，从未把它算进 `live`）

**⚠️ 三处连带影响必须先算清，别等门禁红了才查**（口径见 §⚠️2）：
- `_SINGLE_PRODUCER_READING` 删完后**必须仍是 13**。逐项重算应当**完全相同**，因为 `live` 构造时已经滤掉了死文件的产出。
- `_UNPRODUCED_CONTRACTS` 的**键集合必须仍是 `{GlassPrimaryBtn, GlassTab}`**：`GlassTab` 的生产者在死文件里 ⇒ 删完仍零生产；`GlassPrimaryBtn` 从未进过 `live`。
- `_DEAD_SOURCE_FILES` 变成 `()` 后，用例开头那个"登记表的前提：必须真的零导入"的循环**变成空转** —— 这是**牙齿的净损失**，由 T1 的新门禁接手（"任何模块零导入即红"比"这两条登记是真的"更强）。

**判据**：A 组判据（同图 sha 全同）。**删除前后各跑一次 preview，比对。**

#### ✅ T2 实测结果（2026-09-14）—— 两条预测全对，但**删出了计划没预料的 3 个孤儿**

**删掉**：`settings_view.py`(774) / `persona_view.py`(741) / `download_dialog.py`(181) 三件整文件 + `styles.py` 的 `get_scrollable_style()`（39 行，与 `persona_view.py:17` 那条悬空 import **同批**，见 §⚠️5）。
**改掉 5 处**：`styles.py:908` 注释 / `Puresis.spec:51` hiddenimports / `CLAUDE.md:50` 死文件行 / `模块清单.md:98-100` / `test_smoke_glass.py`（`_DEAD_SOURCE_FILES` → `()`、`GlassTab` 理由重写、表头注释半条退场）。`Puresis.spec:57` 的 `src.services.audio_routing_service` **故意留着**（那个文件没删）。

**验收算术**：`python -m pytest tests/ -q` → **347 passed in 112.21s**，全绿、**零 skip**。346 → 347 = **+1**，正好是 T1 那条门禁。**T2 没有删掉任何含断言的旧用例** —— 三件死文件全仓零导入，也就没有任何测试 import 过它们，故**没有需要逐条说明的减少**（验收条文里那句「减少的必须逐条说明」本轮为空转）。

**上面「三处连带影响」的两条预测都对了**：
- 元门禁 `-k reachable_producer` → **1 passed**。`_SINGLE_PRODUCER_READING` 仍是 **13**、键集合仍是 `{GlassPrimaryBtn, GlassTab}` —— 逐项重算**完全相同**，正如那条证明所要求的。
- 新门禁删完三件后**恰好只剩 1 条**：`src/services/audio_routing_service.py`。已按立表时的口径登记进 `_ENTRY_MODULES`、`_ENTRY_MODULE_COUNT` `0 → 1`，门禁转绿。

**⚠️ 登记 ≠ 无罪**（这句已写进 `_ENTRY_MODULES` 表头注释）：`audio_routing_service.py` **确实零导入** —— 它进白名单只说明「本轮够不着」（④档：`src/services/` 是公开 API 形状，风险类别不同），**不说明它该活着**。条数断言 `_ENTRY_MODULE_COUNT` 保证下次再有人加一条会当场红。

#### ⚠️ T2 的连带面：三件死文件是 `styles.py` 若干公开出口的**最后消费者**

删文件 ⇒ 这些函数当场变零引用，而**没有任何门禁看得见** —— T1 那条门禁管**模块**，不管**符号**。这是本轮新暴露的一类盲区，读数如下。

**口径**：AST 代码层扫描（`ast.Name` / `ast.Attribute`，注释与 docstring 天然剥离）；分母 = `src/` + `scripts/` + `tests/` + `main.py`。**踩过的坑**：第一版把**字符串常量**也当引用，于是 `test_smoke_glass.py:1639` 的 `assert "get_progress_bar_style" not in src` 这种**反向断言**被读成了「有人用」—— 黑名单条目伪装成消费者。字符串层单列，不进分母。

`styles.py` 46 个顶层符号中 **22 个零外部代码引用**，分三级：

| 级别 | 条数 | 明细 |
|---|---|---|
| **① T2 直接造成** | **3** | `get_glass_input_style`(:557) / `get_neon_button_style`(:484) / `get_theme_colors`(:929) |
| **② T2 之前就是死的** | 14 | `color_hex_alpha` / `get_global_stylesheet` / `get_chat_bubble_user` / `get_chat_bubble_ai` / `get_input_card_style` / `get_panel_style` / `get_glass_card_style` / `get_gaming_checkbox_style` / `get_gaming_tab_style` / `get_progress_bar_style` / `get_slider_style` / `get_sidebar_nav_style` / `get_common_styles` / `get_tooltip_styles` |
| **③ 仅 styles.py 自用** | 5 | `Theme` / `THEME_DAY` / `SANS_FAMILIES` / `_px_font` / `FONTS` |

①的归因不是推测：用 `git show HEAD:<被删文件>` 把三件文件取回来跑**同一套** AST 扫描，`persona_view.py` 命中 `get_glass_input_style` / `get_neon_button_style` / `get_theme_colors`，`settings_view.py` 命中 `get_theme_colors`，`download_dialog.py` 无命中。

**① 那 3 条字面上落在 ③档**（拍板原文：「只被死文件引用的函数」）。**但我没有动它们**，两条理由：
1. ③档那句话的语境是 `src/gui/` 的**件**，而这三条是 `styles.py` 的**公开样式 API** —— 与 ④档（`src/services/` 公开 API 形状）是**同一类风险**：删掉一个「当前没人调」的公开出口，与删掉一个**从来没接过线**的文件，回退成本不同。
2. 本计划 §⚠️1 自己写着：**「删掉所有零引用函数」不在 spec 里，它是加法，别默认获准**。

⇒ **等一句话**。②那 14 条更是完全不在这轮拍板范围内，一并登记待裁。

**顺带一条读数（不是缺陷）**：旧 `Theme` 类现在**全仓零代码消费者**，外部命中全是散文注释 —— P5-A/P5-B 的取色迁移把它真正掏空了，它比记录里更接近可退场。但它仍被 `styles.py` **内部**使用，所以退场是 `styles.py` 的一次内部重构，不是删一个孤立件。

#### ✅ T2 补删（2026-09-14，用户裁决后）

**裁决原话**：只删①那 3 条。②那 14 条（T2 之前就死的）**登记待裁，不动**。

**删掉**（`styles.py` 996 → **865** 行，−131）：

| 函数 | 行 | 删掉的行 |
|---|---|---|
| `get_neon_button_style`(:484) | 484-542 | 65 行 —— **含 480-482 那个已成孤儿的段头** `# 银狼风格组件样式`（该段只有它一个成员） |
| `get_glass_input_style`(:557) | 557-589 | 35 行 |
| `get_theme_colors`(:929) | 929-957 | 31 行 |

外加 `styles.py:11` 模块 docstring 的旧代码示例 `from .styles import COLORS, FONTS, get_theme_colors` → 去掉末一个名字（`COLORS` / `FONTS` 仍在，不动）。
`tests/test_chat_glass.py:1608-1609` 那条**已变成假话**的 docstring（原文写 `get_neon_button_style()`「**没有**退场: persona_view 三处仍在用」）**等行数改写**：说明它已随 T2 补删退场，并写明下面 `legacy_exits` 里那条**仍然留着当禁令**（chat_view 不许把它捡回来）。sha：`styles.py` `3123de07f21f` → `beea65720cc5`；`test_chat_glass.py` `f62eff61d77b` → `eb843ac7b37b`。

**复核**：两个文件 `compile()` 通过；`test_smoke_glass.py + test_chat_glass.py` → **158 passed**；重跑同一套 AST 扫描，顶层符号 **46 → 43**、代码层零外部引用 **22 → 19**，被删的三个名字全部消失，剩下的 19 = ②那 14 条 + ③那 5 条，**与预期逐条对上**。

#### ⚠️ 更正 3：上面那个「22」是**下界**，不是全量

这套扫描用的是**名字匹配**，所以**别处一个同名局部变量就能让一个死符号看起来还活着**。
实测抓到的例子：`COLORS` 被判「有外部引用」，但那处引用是 **`sw_decor.py:225` 自己的局部变量 `COLORS = {...}`**（:281 的 `self.COLORS` 也是它），**根本不是 `styles.COLORS`**。
⇒ **②那 14 条是下界**：真死的可能更多。这条边界要跟着读数一起进 T7 的表头，别让后来者拿它当全量清单用。
（反向的假阳性也没完全排除：`getattr(mod, "<计算出来的名字>")` 看不见 —— 已 grep 过 `getattr(styles` 一类形态，零命中。）

---

### - [x] T3 · `_try_mono_font` 搬家，然后删 `splash_screen.py` · 2026-09-14 已落地

**Files:** `src/gui/splash_screen.py` → 删；`_try_mono_font` 搬到 `src/gui/styles.py`（那里已有 `px_mono_font`，是它天然的邻居）；三个导入点各改一行：`src/gui/settings_panel.py:20`、`src/gui/sw_decor.py:39`、`src/gui/download_dialog.py:9`（**最后这个随 T2 一起消失**）。

**为什么不能整删**：`splash_screen.py` **不是**零消费者 —— `_try_mono_font` 被**三个**文件 import（我原先记的"两处"漏了 `download_dialog`）。零引用的是 `class SplashScreen`（`:74`）与自用的 `_try_pixel_font`；`main.py` 只导 `MainWindow`，从不建闪屏。
**函数原样搬家、不改一行实现** —— 这是 A 组"零视觉变化"的前提。

**判据**：A 组判据。**并且** `settings_panel` 与 `sw_decor` 都是 preview 覆盖到的面 —— 字体若变了图就会变，判据有区分度。

#### ✅ T3 实测结果（2026-09-14）—— 计划漏了**两件**，其中一件会**毁掉 A 组判据**

**改动**：`splash_screen.py`（170 行）删除 + `styles.py` 插入 30 行 + `settings_panel.py:19-20` / `sw_decor.py:39-40` 各把两行 import 并成一行（−1 行）。sha：`styles.py` `beea65720cc5` → `71114820e27c`；`settings_panel.py` `d1a44b55846f` → `e6cd95c91524`；`sw_decor.py` `342c1074727d` → `437e6ed32ee2`。

**⚠️ 更正 4：`_try_mono_font` 不是「一个能单独搬的函数」。** 它依赖 `_get_families()` → `_available_families()` → 模块级缓存 `_FAMILIES`。计划只写了搬一个函数；只搬那一个，`NameError` 当场就来。**但 `styles.py` 里已经有一个逐字节相同（连 `except` 分支的 `return set()` 都一样）的 `_available_families()`**（:235-240）⇒ 实际搬的是 **`_FAMILIES` + `_get_families` + `_try_mono_font` 三件**，而 `_get_families` 改为复用本模块那份，**不造第二个家族缓存**。

**⚠️ 更正 5（这条更要紧）：它和 `mono_font` 并不等价，顺手合并就是视觉变化。** 两处不同：
- **候选表不同**：`_try_mono_font` 是 `["JetBrains Mono","Consolas","Courier New"]`，而 `MONO_FAMILIES` 中段多一个 `"Cascadia Code"`；
- **尺子不同**：`_try_mono_font` 收 **pt** 直接进 `QFont`；`mono_font` 先按 `_base_font_size` 缩放。

⇒ 合并会在**装了 Cascadia / 改过字号缩放**的机器上换掉字体 —— 而那正是 A 组要排除的东西。计划里「那里已有 `px_mono_font`，是它天然的邻居」这句很容易被读成「顺手统一一下家族」，**必须挡掉**：已把这条理由写成代码注释**钉在函数上方**（`styles.py:277-287`），并在注释里点明「要统一家族是设计决定，另开一轮」。

**两处对计划的偏离（都不动判据）**：
1. **落点在 `mono_font`/`sans_font` 之后**，不是计划说的 `px_mono_font` 旁边 —— 它是 **pt 口径**的助手，和那两个同族；放进 px 区反而更容易被误合并。
2. **没有改名**（保留 `_` 前缀）。跨模块 import 一个下划线名不好看，但改名是设计决定，且要动 2 个调用点；A 组判据要求「一个字都不改」，所以原样搬。

**⚠️ 门禁当场抓到一处行号漂移（这条记下来，它是好现象）**：`test_chat_glass.py` 的 `_KNOWN_GAPS` 按**行号**登记 `src/gui/sw_decor.py:509`，而 T3 在 `sw_decor.py:39` 删掉一行 ⇒ 整段下移 ⇒ 那条登记指到了 `self._update_style()`，门禁报红：**「那一行已经没有 pt 口径的调用，请删/改这条登记」**。按门禁自己的口径（:863-864 写着「必须把号改到新位置，**而不是**删登记」）**改号到 508**，并更新了那段注释（记 P5-A `500 → 509`、P5-T3 `→ 508`）。**这正是该门禁设计出来要抓的东西** —— 行号登记会随上方改动漂移，而它不静默漂。

**残留引用核查**：全仓 `grep splash_screen\|SplashScreen` 只剩 `styles.py:277` **我自己写的来源注释**。`Puresis.spec` 从未列过它，`模块清单.md` 只在 T7 待写的复核表里提到 `SplashScreen` 这个名字。`class SplashScreen`(:74)、`PixelProgressBar`(:53)、`_try_pixel_font`(:43) 三者全仓零引用，随文件一起走。
**T1 门禁删完仍绿**（`splash_screen.py` 确实零导入）。

---

### - [x] T4 · `AvatarLabel` 的 `color="#00e5ff"` 默认值 → 必填 · 2026-09-14 已落地

**Files:** `src/gui/chat_widgets.py:85`（`color` 是**第 2** 个形参）；`tests/test_chat_glass.py:1402` 的 `AvatarLabel("测", size=48)` 改成显式传色。

**为什么只有这一处**：同名默认值全仓共 **4 处**（不是我以为的 2 处）——另三处在 `sw_decor.py:136/504/698`，分别属于 `PixelDivider` / `NeonBadge` / `NeonCorner`，而这三件**是 spec §6.2 明文的豁免名单**（"`color` 形参自成一体的老约定"）。**动它们要先改 spec 和 CLAUDE.md，不是本轮的事。**

**为什么这处该改**：`src/` 里的调用者**全部显式传色**（`chat_view.py:914`、`main_window.py:414/509`），默认值**只有测试在用** —— 也就是一个纯地雷：谁哪天在 src 里漏传一个，就静默得到旧霓虹青。改成必填后漏传当场报错。

**判据**：A 组判据。

#### ✅ T4 实测结果（2026-09-14）—— 计划漏了一条**语法上的强制连带**；另有**一次我自己的事故**

**计划的核心断言复核通过**：全仓 6 个 `AvatarLabel(` 调用点逐条核过，**只有 1 个**吃默认值 —— `tests/test_chat_glass.py:1402` 的 `AvatarLabel("测", size=48)`。另 5 个本来就显式传色：`chat_view.py:914`（`avatar_fill`）、`main_window.py:414` / `:509`（`resolved_tokens()["primary"]`）、`test_chat_glass.py:808`、`test_smoke_glass.py:1198`。

**⚠️ 更正 6：`color` 变必填，`text` 必须「跟着」变必填 —— 计划没写这一条。** Python 不允许无默认值的形参跟在有默认值的后面，而 `color` 是第 2 个形参、`text` 是第 1 个 ⇒ 只删 `color` 的默认值是 **SyntaxError**，不是「少改一处」。好在 6 个调用点全都传了 `text`，所以这一步是**强制且安全**的。新签名：`def __init__(self, text, color, size=36, image_path=None, ring_color=None)`。
这条已写进代码注释（`chat_widgets.py:88`），免得下次有人只盯着 `color` 发问。

**改动**：`chat_widgets.py`（+5 行：4 行理由注释 + 签名）+ `test_chat_glass.py:1402`（等行数替换）。sha：`chat_widgets.py` `b3be21161513` → `a2af37d82388`；`test_chat_glass.py` `90fbb36d43ef` → `d7a0405bbdf9`。

##### ⚠️ 事故记录：我第一版补丁**覆盖掉**了 4 行，而不是插入

`p5_t4_patch.py` 里的辅助函数按 `parts[ln-1+k] = ...` **逐行覆盖**写入，多行 block 会吃掉后面的行。我把「4 行注释 + 新签名」共 5 行写进原本只占 1 行的位置（85 行），于是原 86-89 行被静默吃掉：
`ring_color=None):` / `super().__init__()` / `self._text = text` / `self._bg_color = color`。

**根因是一次我自己删掉的护栏**：T2 那版 `p5_t2_patch.py` 的 `putn()` 里有一条
`assert len(sub) == n, "block 是 X 行, 要替的是 Y 行(不等会漂行号)"` —— 正是为了挡这件事。写 T4 脚本时我把等行数约束当成了「因为这次要插入，所以不适用」而**去掉了护栏，却没补上插入语义**。
**教训：等行数断言不是「规矩」，是「我的写入原语只会覆盖」这个事实的补偿。原语不变，护栏就不能撤。**

**修复**：4 行内容以 `git show HEAD:src/gui/chat_widgets.py` 为**准**（不凭记忆）取回，用**真插入**（`parts[:89] + ins + parts[89:]`）补回，再 `compile()` 通过。最终以 `git diff -U2` 复核：该文件对 HEAD 的差异**只有**那 4 行注释 + 签名那一行，函数体逐行与 HEAD 相同 ⇒ 覆盖已完全复原，**没有残留下游损伤**。

---

### - [x] T5 · 摘掉扫描线三层（**它今天一条线都不画**） · 2026-09-14 已落地

**Files:** `src/gui/chat_view.py:161-163`（`self.scanline = ScanlineOverlay(...)` 三行）；另两处在 `sw_decor.py:549`（`ScanlineOverlay.paintEvent`）与 `main_window.py:1611`（`MainWindow.paintEvent`）的**消费侧**—— 那两处是 `if not t.scanline_enabled: return`，随实例一起退场。

**为什么算零视觉变化**：`ScanlineOverlay.paintEvent` 首行就按 `theme().scanline_enabled` 早退，而**该令牌深浅两档都是 `False`**（`styles.py:154` DAY / `:198` NIGHT 都 `=False`）⇒ 今天它**一条线都不画**。`chat_view.py:150-155` 的 P3C-5 记账里已经把这件事写明，并把"停掉扫描线/网格默认渲染"划给了 P5。
**这条判据的区分度是自证的**：`preview` 8 张图里扫描线本来就 0 贡献，删完必须**逐字节相同**；一旦不同，说明我多删了别的。—— ⚠️ **后半句已由 P5-T5 实测作废**：`preview_main.py` 的输出**逐字节不可复现**（掩膜内 d≥128 噪声 = 120 px），「逐字节相同」永远不可能成立。口径改为 **证明为主 + 像素烟雾 ≤ 8,000 字节**（同 T6 第 2 条）。

**⚠️ 不删 `scanline_enabled` 令牌字段**：删完实例后它确实零读者了，但它长在**旧 `Theme`** 上，而旧 Theme 整体退场是另一个更大的动作。本轮**登记**（写进 T7 的表），不动。

#### ✅ T5 实测结果（2026-09-14）—— 计划的三处清单**只对了一半**，且**又一次**是「删 A 静默孤儿 B」

**改动**：3 文件 5 处，净 **−77 行**。`chat_view.py`（−5 行实例 + 记账注释改写 + import 去掉 `ScanlineOverlay`）、`sw_decor.py`（−42 行：`ScanlineOverlay` 整类 + 段头 + docstring 清单一行）、`main_window.py`（−39 行：`MainWindow.paintEvent` 整件 + 从 QtGui import 摘掉 `QColor`/`QPen`）。
sha：`chat_view.py` `84be0a0f6acd` → `4c4e58390904`；`sw_decor.py` `437e6ed32ee2` → `0882156e95ec`；`main_window.py` `a5362f2b213b` → `700047b3cfdd`。

##### ⚠️ 更正 7：计划书 §T5 的三处清单只对了一半

1. **两条 `scanline_enabled` 守卫不是同一个类的。** `sw_decor.py:548` 属 `ScanlineOverlay`（删），而 `:589` 属 **`GlowBorderWidget`**（**不删**）—— 后者整件是 P3C 就登记过的零调用者（进 T7 的 A 类表），不是 T5 说的那层「扫描线」。计划把两处并成一处写了。（另：计划写的 `sw_decor.py:549` 是旧号 —— T3 在 `:39` 删过一行，实测落在 `:548`。）
2. **计划漏了 `chat_view.py:32` 的 import。** 不摘它，删完类就是 `ImportError`。
3. **计划漏了这次删除会孤儿两个 import 名字。** 删掉 `MainWindow.paintEvent` 后，`QColor` 与 `QPen` 在 `main_window.py` 里**零使用**（全仓仅 `:1625`/`:1636`/`:1628`/`:1638` 四行，全在删掉的那段里）⇒ 一并从 QtGui import 摘掉。**这是 T2 那个盲区类（「删 A 静默孤儿 B」）的又一次现身 —— 这次它长在 import 名字这一层，而 T1 的门禁只看模块，看不见它。**

##### 判据执行：证明为主，不靠出图

待删分支的守卫条件都是**常量 False**（`styles.py:154` DAY / `:198` NIGHT 两档都 `=False`）⇒ 这些分支**从未执行过** ⇒ 删掉它们**不可能**改变一个像素。这是**结构性证明**：不看图也算数。
`MainWindow.paintEvent` 另有一条更直接的等价证明：摘掉守卫后它**只剩** `super().paintEvent(event)`（纯转发），而删掉整个覆写 = 让 Qt 直接调到**同一个**基类实现 ⇒ 逐像素等价。

##### ⚠️ 门禁又抓了我一次（与 T3 同型）：`_KNOWN_GAPS` 行号漂移

T5 在 `sw_decor.py` 的组件清单 docstring 里删掉的那一行（`- ScanlineOverlay: 扫描线覆盖层`）在 `508` **上方** ⇒ 整表上移一行，`_try_mono_font(9)` 由 `508` 落到 `507`。门禁 `test_no_unexempted_pt_fonts_in_chat_view_and_widgets` **当场变红并指名这条登记**（落地后首跑 `1 failed / 346 passed`，红的就是它）。
按它自己的口径**改号不删登记**：`_KNOWN_GAPS` 里的 `sw_decor.py:508` 改成 `507`，并把漂移史补进旁边那句注释。**同一类事故在本阶段第二次发生**（T3 一次、T5 一次）——只要在 `sw_decor.py:508` **上方**增删行，它必红。这不是缺陷，是登记制的设计使然：它宁可变红，也不肯静默指向一个错的号。

##### ⚠️ 顺带发现（**不在 T5 范围，未动**）：B3 的「做法」尚未执行，且它写的那 3 行一删就会撞门禁

B3 标着 `- [x]`（读作「裁决已闭合」），但代码里 `chat_view.py:156-158` 的 `BackgroundGrid` **仍在构造**、`bg_grid.py` **仍在**。更关键的是：`tests/test_chat_glass.py:3161`（`test_bg_grid_tint_follows_the_tokens`）**正读着 `chat.bg_grid`**，而 B3 的「做法」里**没提这条门禁**。按「没点头别动」，本轮只把「网格是另一笔」写进记账注释，代码一行不动。

##### 登记（进 T7 的表）

1. **`scanline_enabled` 令牌字段** —— 删完实例后零读者，但它长在**旧 `Theme`** 上，随旧 Theme 整体退场。
2. **`_tick_glow` / `_glow_timer` / `_glow_phase` / `_glow_intensity`** —— `paintEvent` 没了之后，它们成了「活着的空转」（50ms 一次 `self.update()`）。**本轮不动**：删计时器不在「零视觉变化」的证明范围内，属独立一笔。

##### 写入原语换代（T4 那次事故的直接产物）

本轮把补丁原语从 T4 那种「逐行覆盖 `parts[ln-1+k] = ...`」换成**切片赋值** `parts[a-1:b] = [...]` ——一次吃掉整段再吐出新段，**结构上**不存在「多行 block 吃掉后面几行」。锚点也从「区间两端」改成**与区间无关的 (行号, 须含) 表**，于是能顺手核区间**外**的上下文 ——本轮正是靠它立刻发现「`chat_view.py:159` 是空行、注释在 160」这个把锚点钉错一行的错误。
**过程留痕**：第一版 `p5_t5_patch.py` 把 `# 扫描线覆盖` 的锚点钉在 159、实际在 160 ⇒ 断言当场拦下，**没有写盘**；改成独立锚点表后 dry-run 全绿才 apply。

##### 测试

落地后首跑 **1 failed / 346 passed**（红的正是上面那条 `_KNOWN_GAPS` 门禁）；改号后复跑 **347 passed**（101.61s，0:01:41）。

---

### - [x] T6 · A 组收尾：跑齐四条判据 · 2026-09-14 已落地

1. 全量测试绿
2. **像素烟雾**（不是"同图"）：`preview_main.py` 9 图跑得完、不崩，且**当场自校准**的违约上限 ——
   ⚠️ 原写的「掩膜内违约 ≤ **8,000 字节**」**已实测作废**（该数低于本工具自身的运行间噪声底，见 §T6 实测结果）：
   口径见上面 §A 组判据第 3 条。原写的「sha256 逐张相同」**已被实测推翻**（该工具的输出逐字节不可复现），别再照它跑。
3. 新门禁 `test_no_source_module_is_unimported` 绿（用例名以实际落地为准，见 T1 实测结果）
4. T1-4 的变异自检**全部红过**（新建零导入文件 / 假白名单条目 / 把那三件文件之一加回来 → 门禁必须红）

#### ✅ T6 实测结果（2026-09-14）—— 四条判据**全过**，其中第 2 条的口径被打翻重定标

**本轮零生产代码改动**（T6 是收尾判定，只跑判据 + 变异夹具）。

| # | 判据 | 结果 |
|---|---|---|
| 1 | 全量 `python -m pytest tests/ -q` | **347 passed**（102.28 s，0 failed） |
| 2 | 像素烟雾（**自校准版**，见下） | **比值 1.17× ≤ K=3.0 ⇒ 过**；3 次 preview 全部 exit 0 |
| 3 | 新门禁 `test_no_source_module_is_unimported` | 绿（未变异时 `1 passed in 27.77s`） |
| 4 | T1 门禁的**变异自检**（3 个变异体） | **3/3 全红** |

##### 判据 2 的口径被实测推翻 → 改成**自校准**（用户 2026-09-14 拍板）

原口径「掩膜内违约 ≤ **8,000 字节**」，这个数是拿**一次**留出样本（2,786）乘 3 定的。
P5-T5 期间用**同一份代码**在不同时刻量运行间噪声，得 **7,834 / 16,554 / 24,281**（全字节，运行间两两最大差）：
① 该工具的输出本就**不是逐字节可复现**的；② 噪声底**自己会漂**，量级跨 3 倍；③ 于是 8,000 落在噪声底**以下**，**任何固定常数都会无差别变红** ⇒ 判据失去区分度。

新口径（`p5_judge_cal.py`，**当场量**而不是拍常数）：
1. 连跑 N 次 `preview_main.py`，**每次都必须 exit 0** ——「跑得完、不崩」是这条判据的另一半；
2. 噪声底 `F` = N 次运行**两两差异的最大值**；
3. 判据 `候选 vs 基线 ≤ K × F`（N=3, K=3），并**强制报出比值** —— 只看红绿看不见余量。

**实测两次（同一仓库状态）**：

| 时刻 | 运行间两两 | 噪声底 F | 候选 vs 基线 | 比值 |
|---|---|---|---|---|
| 首跑（T5 落地后判定时） | 未留存 | 未留存 | 未留存 | **0.72×** |
| 复跑（T6 记录时） | 14,427 / 8,738 / 16,896 | **16,896** | **19,687** | **1.17×** |

两次都过，但**比值自己在 0.5~1.2 之间游走** —— 这正是"必须报比值、且 K 要留到 3 而不是贴着 1"的理由。
（掩膜只是把噪声从 0.076% 压到 0.008%，压不到 0；F 与候选用**同一把尺子**，比值不受它影响。）
⚠️ 复跑那一列的三个数里 `14,427` 与 `8,738` 差了一倍 —— **N=3 的 max 是个偏乐观估计量**：样本少时 `F` 可能整好抽到小值。真要收紧判据，该加 N，而不是调 K。

##### 判据 4：T1 门禁的变异自检（三个变异体全红）

夹具 `p5_t6_mutants.py`。**前置**：未变异时先跑一次必须绿（`1 passed in 27.77s`）—— 这是"判据有区分度"的前提条件。

| 变异体 | 内容 | 结果 |
|---|---|---|
| M1 | 新建零导入模块 `src/gui/_p5_scratch.py` | rc=1，**1 failed** ✅ |
| M2 | 往 `_ENTRY_MODULES` 塞一条假登记、**不动** `_ENTRY_MODULE_COUNT` | rc=1，**1 failed** ✅ |
| M3 | 从 HEAD 加回被 T2 删掉的 `src/gui/splash_screen.py` | rc=1，**1 failed** ✅ |

**"红"的判据本身写成 `rc == 1` 且输出里真有 `1 failed`** —— 只看 rc 会放进两种假红：rc=5（没收集到用例 / `-k` 静默 deselect）、以及 collection error。
夹具另守三条：每个变异体**先 `compile()` 再写盘**（编译不过也报"红"，那是假红）；一律**字节**读写；`finally` 里恢复并核 sha。
**过程留痕**：M1 的载荷最初写成 `b"…中文…"` —— Python 3 的 bytes 字面量**只许 ASCII**，那个夹具自己先炸在 SyntaxError 上（"变异体编译不过也报红"这条纪律当场自证了一次）。改成 `str` 再 `.encode("utf-8")`。
**恢复核对**：`test_smoke_glass.py` 跑前跑后 `ba5909586e03` **一致**；`_p5_scratch.py` / `splash_screen.py` **无残留**；`__pycache__` 清干净。

##### 与判据 1 的次序关系

全量测试是在变异夹具**跑完并核过 sha 之后**才跑的 ⇒ 347 passed 是**当前树**的读数，不是继承 T5 那次。

---

## B 组 · 改画面（**已拍板：B1 + B2 + B7**；B3 已划归 A 组）

> 本组每条都是"旧 `Theme` 取色"或"契约缺一条规则"，**画面会变**，所以不能用 A 组那条"同图 sha"判据 —— 每条各写自己的像素判据。

### - [x] B1 · 退出确认框迁令牌层 · 2026-09-14 已落地

`src/gui/main_window.py:2251 closeEvent` 里一个内联 `QMessageBox`，`:2261 t = theme()` 走**旧 `Theme`**，`:2269-2290` 的内联表逐字取 `t.bg_card`/`t.text_primary`/`t.bg_hover`/`t.border`，hover 取 **`t.neon_cyan`**。
**对照**：同一个仓里另外**三处**删除确认框（`history_panel.py:226/303/393`）在 P3A-6 就已经改走令牌层了 —— 这一处是**漏网的第四处**，不是新设计。
**判据**：真机触发退出确认 → 取 hover 色像素 == `resolved_tokens()["primary"]`（深浅两档各一次）。注意 `t.neon_cyan` → `tok["primary"]` 是**语义变化**（从"主题霓虹"变"角色色"），所以判据要断**角色色**，不能只断"不是霓虹青"。


#### ✅ B1 实测结果（2026-09-14）

**改了什么**：`closeEvent` 的 `t = theme()` → `t = resolved_tokens()`，内联表里 **8 处取值**
逐字 1:1 换成键访问（`bg_card` / `text_primary` ×3 / `bg_hover` / `border` / `primary` ×2），
hover 从 `t.neon_cyan` 改成 `t['primary']`。

⚠️ **这是一处语义变化，不是同色改名**（指令里已经点到，实测确认）：

| | 旧 `theme()` | 新 `resolved_tokens()` |
|---|---|---|
| 深色 `bg_card` | `#221840`（紫） | `rgba(255,255,255,0.06)` |
| 深色 hover | `#00e5ff` —— **与角色无关** | 银狼 `#6f7bff` / 流萤 `#2ee6d6` / 普瑞赛斯 `#a98cf0` / 凯尔希 `#b9c2c9` |
| 浅色 hover | `#6c5ce7` —— 同上 | 银狼 `#4f5bd5` / 流萤 `#0d9589` / 普瑞赛斯 `#6a48c8` / 凯尔希 `#7b8692` |

`text_primary` 深色 `#f0e8ff` → `#e6edf3`；浅色 `#1a1a2e` → `#23272f`。

**两条门禁**（原来这条路径**一条都没有**）：

1. `test_exit_confirm_is_tokenized` —— 同一只对话框在**两个角色**下各出一张表，断
   ① 两张表**必须不同**、② 每张表逐点含六个期望串（期望值**现算** `resolved_tokens()`）。
   断的是**取值来源与键的对应**，不是字面量形式 —— 所以"换错令牌键"也活不下来。
2. `test_exit_confirm_buttons_do_what_they_say` —— 三只键的**行为**：
   「隐藏到托盘」要 `hide()` 且 `event.ignore()`（写成 accept 就等于真退出，与按钮文字承诺相反）、
   「退出程序」要 accept、「取消」什么都不做。B1 动的就是这个函数，顺带把契约钉住。

**变异自检 5/5 全红**：hover 回退旧霓虹青 · 换错令牌键（`bg_card` 写成 `bg_hover`）·
完整回退成 `theme()`+`getattr`（行为 == 修复前）· 「隐藏到托盘」不 `hide()` ·
「隐藏到托盘」改成 `accept()`。两次跑完都核了 `main_window.py` 的 sha（一致、无残留）。

**全量**：`349 passed in 102.87s`（原 347 + 新增 2 条）。`theme()` 仍被 `:491/:1250/:1672`
使用，import 没变成孤儿。

##### ⚠️ 更正 10：指令里那条"取 hover 色**像素**"判据**没做成** —— 如实记原因

指令写的是「真机触发退出确认 → 取 hover 色像素 == `resolved_tokens()["primary"]`」。
**这一条我没做到**，四条门禁里它缺席。原因（都在 `tests/test_smoke_glass.py` 那个宿主里实测到）：

1. **`dlg.show()` 稳定崩**：挂在 `main_window` 下的对话框一 `show()` 就是 access violation
   （`test_smoke_glass` 宿主里可复现；同一个进程里**游离的** `QMessageBox.show()` 正常）。
   `setAttribute(WA_DontShowOnScreen)` 也崩。
2. **不 `show()` 就量不到令牌色**：QSS 不 polish 到子件，抓下来的按钮是**原生 Windows 灰**
   （`rgba(171,171,171,255)` 渐变），不是 `rgba(255,255,255,0.10)` 叠出来的那一层。
3. **在 `exec_` 里做渲染会重入 `closeEvent`**，同样 access violation（第一次就是这么崩的）。

顺带一处**假发现的撤回**：出图过程中我曾据"按钮块与对话框底量到同一个值"判定
「`QPushButton` 的 `background` 根本没生效」——**那是错的**。真实原因是采样矩形取了
`QPushButton.geometry()`，而它是相对**内部 buttonbox** 的，我拿它当对话框坐标用，
量到的是标题区。孤立harness 里用 `mapTo` 修正坐标后，红底/蓝边/绿字三个通道逐位命中
（红底 3203px、蓝边 580px、绿字 342px），**表一直是好的**。
这条正好是这个仓的老毛病：**量错了只会给出一个看着很合理的数**。

⇒ 本轮 B1 由 ①QSS 层（逐点钉死 + 取值来源）②行为层 两条覆盖。
**这不是新缺口**：另外三处确认框（`history_panel.py`）自 P3A-6 起同样只有 QSS 层门禁，
没有像素门禁 —— 要补得四张一起补，属独立一笔，登记在此。

### - [x] B2 · 角色头部迁令牌层 · 2026-09-14 已落地

`src/gui/main_window.py:491 t = theme()`、`:519 color: {t.text_primary}`、`:537 color: {t.text_hint}`、`:1707-1710` 重发时**仍从旧 Theme 取色**。
**复核结论**：`preview_main.py` 里那条 P3A-6 清单的 b 条**只过时了一半** —— "取色仍在旧 Theme"**属实**；"切主题不重刷"**已过时**（`:1705-1710` 已有重刷路径）。改的时候别照着旧描述去"补刷新"，那只刷新已经在了。
**判据**：preview 出图，头部 tagline 像素对令牌拟合的**残差** <1（用 `memory/qt-live-window-capture.md` 那条残差口径，不是"看着像"）。

#### ✅ B2 实测结果（2026-09-14）—— 比计划大一圈：**这条路径原来那条门禁在锁死缺陷**

**改了什么**：三条文字样式收成**单出口** `styles.get_persona_header_text_styles()`
（表 `PERSONA_HEADER_TEXT` 放在它与 `get_persona_header_style()` 旁边），构造期
（`_create_persona_header`）与刷新型（`_refresh_theme_surfaces`）两处都走它。
顺带删掉两处已成孤儿的 `t = theme()`（`:491`、`:1672`）。`theme()` 仍被
`_toggle_theme` 用着（它比的是 `THEME_NIGHT` 那个**对象身份**），import 没变孤儿。

⚠️ 同样**是语义变化，不是改名**。真平台（windows 平台）实测的**墨色众数**对合成底色：

| | 迁移前（旧 Theme） | 迁移后（令牌层） |
|---|---|---|
| name 深/浅 | 14.07:1 / 16.07:1 | 14.13:1 / 14.11:1 |
| desc 深/浅 | **4.27:1** / **4.77:1** | 9.14:1 / 7.12:1 |
| tagline 深/浅 | **1.65:1** / **2.63:1** | 5.38:1 / 3.48:1 |

tagline 的 **1.65:1** 连仓里那条 3.0 的非文本下限都不到 —— **这不是收口，是修一处
用户看得见的可读性缺陷**。（计划里记的是 1.77 / 2.27 / 4.13，与我量的差 10% 上下，
差额来自"对哪个底": 我取的是该标签矩形**合成后**的众数底色，不是令牌值本身。）

##### ⚠️ 真发现：原门禁 `_assert_surfaces_match_theme` **把缺陷锁住了**

`tests/test_chat_theme_switch.py` 里那条 `_TEXT_SURFACES` 循环，期望值算的是
`lg = styles.theme()` —— **旧色板**。于是它断的是"头部文字 == 旧 Theme 的色"，
代码在旧色上它就绿，**缺陷被写成契约**。这正是仓里那条
「断**取值来源**，不要断字面量形式」的反面。改法只有一词：`getattr(lg, token_name)`
→ `tk[token_name]`（`tk = resolved_tokens()` 本来就在同一个函数里躺着），`lg` 随之退场。
**改之前先跑了一遍，3 条用例一起变红** —— 门禁的区分度是当场证出来的，不是推的。

##### 两条门禁

1. `test_chat_area_follows_theme_switch` / `test_theme_switch_round_trips` /
   `test_startup_honors_saved_light_theme`（**既有，翻来源**）—— 取值来源 + 深浅两档。
2. `test_persona_header_text_styles_come_from_one_source`（**新**）—— 构造期与刷新型
   下发的必须是**同一份**；期望值现算 `get_persona_header_text_styles()`。

**为什么第 2 条不是摆设**（变异矩阵里的 M3 就是证据）：构造期那条路径既有的门禁
**碰不到**（它跑的是 `_on_theme_switch` 之后的刷新路径）。把构造期那行改回内联字面量，
**门禁 1 是绿的**、只有门禁 2 红 —— 缺陷的原始形态（两处各一份）只靠第 1 条会漏。

##### ⚠️ 更正 11：像素判据**做成了，但只能在真实平台**（离屏本机不渲字）

计划写的判据是「preview 出图，头部 tagline 像素对令牌拟合的**残差** <1」。
它可达 —— 但**不在 pytest 宿主里**：`tests/test_smoke_glass.py` 开头自己就写着
「用 offscreen 平台…**本机 offscreen 无字体渲染**」。实测确认：头部 grab 里三条标签
是**纯底色**（name 矩形 1584/1584 像素同一个值，一个字都没有），`lab.grab()` 更是
全 `(0,0,0,0)`。所以字符串层能核样式表，**像素只能落在 `preview_main.py` 那条真实平台的路径上**
（它 `:95` 也写着「要文字就得上真实平台」）。

⇒ 给 `preview_main.py` 加了 `_header_text_report()` + `_chan_delta()`：逐条取
**离底色够远的像素里的众数**（不是"最远那个" —— 最远那个被 ClearType 的 RGB 镶边
带偏，实测同一格字最远像素偏红/偏蓝），报残差与屏上对比度，残差非 0 或对比度 <3.0
就进 `bad`。**四组合 × 三标签 = 12 处，残差全部 0**；抽屉态那三张因为头部被
`_Backdrop` 压住，正确报「被盖住」而不是给一个假读数。

##### 变异自检 4/4 全红（矩阵本身有信息量）

| | 门禁1(取值来源) | 门禁2(单一出口) |
|---|---|---|
| M1 单出口取色回退旧 Theme（语义==迁移前） | 红 | 红 |
| M2 `PERSONA_HEADER_TEXT` 换错令牌键 | 红 | 绿 |
| M3 **构造期**重新内联字面量 | **绿** | 红 |
| M4 **刷新型**重新内联字面量 | 红 | 红 |

M2 只打红门禁 1、M3 只打红门禁 2 —— **两条门禁各自负责一半**，不是重复。
锚点踩过一次坑：8 空格的构造期那行是 12 空格的刷新型那行的**子串**，
不带前导换行的锚点一次命中两处（断言拦住了，没写盘）。

##### 顺带清掉的一处不一致

`main_window.py` 里混着 **8 个裸 LF**（7 个是 B1 那次插 docstring 留下的、1 个是本次
插入留下的）—— `
` 文件里混裸 LF 会让以后每次"salt 核对"都误判漂移。全部归一化回
CRLF，行数 2337 不变。`preview_main.py` 里另有 **14 个裸 LF（既有，非本轮引入）**，
本轮**没动**（那会把 14 行无关的换行改动混进 diff），改用字节级锚点插入。

**全量**：`350 passed in 103.42s`（B1 后 349 + 新增 1 条）。


### - [x] B3 · 背景网格（**已更正：它不是"看得见的底纹"，归 A 组**）

**我最初写这条时判断错了，这里留痕更正。** 原话是"网格是活的、`chat_view.py:150-155` 记着它会从消息列两侧透出来"，据此把它单列成"要你看图再定的视觉取舍"。

**实测（`p5_board_B3.png` 下半张是 ×40 放大的差异图）**：`BackgroundGrid` **确实在画一张六边形格阵**、均匀铺满聊天区，但**最大通道差只有 2~3/255（≈1%）** —— 肉眼分不出来，×40 放大才看得见格。
根因在 `src/gui/bg_grid.py:23`：`TINT_ALPHA = 5`，且注释写明这是 **P3C-7 有意保持"观感权重不动"**（只换色相不换浓淡）—— **不是 bug**。

⇒ **关掉它几乎零视觉变化**，所以它从"设计取舍"降级为**纯删除**，走 A 组判据（同图 sha256）。
做法：删 `chat_view.py:156-158`（3 行）；`bg_grid.py` 整文件由 T1 的新门禁判零导入后一并退场。

> ⚠️ spec §7 的原文是"移除扫描线/网格**默认启用**"—— 字面上也可以读成"给它加个开关、默认关"。
> 但 `BackgroundGrid` 今天**根本没有开关注入点**（类 docstring 明写 `set_tint/set_color` 已按"不可达分支"删掉，
> `set_mode`/`enable_drift` 全仓零调用者）。所以本轮按"停画"执行；"要不要给它做开关"是**新功能**，
> 不在 P5 清理的范围内，登记在 T7 表里。

### - [x] B4 · `#GlassScroll` 补 hover · 2026-09-14 已落地

契约层只有 3 条 `#GlassScroll` 滚动条规则（`glass_decor.py:435-442`），**全无 `:hover`**；旧 `Theme` 层有一条（`styles.py:375-377`，在**活的** `get_global_stylesheet()` 里），但按本仓已实证的"**就近级联覆盖**"，它来自最远的祖先、被更近的契约规则压住 ⇒ **玻璃滚动条今天没有 hover 反馈**。
**不是遗漏，是过渡态**：补 3 行即可，但会撞上 `tests/test_glass_decor.py` 的契约几何门禁（需同步补断言）—— 属于"加交互态"而非"清理"，**登记**。

**✅ 落地**：契约里补 `#GlassScroll QScrollBar::handle:vertical:hover { background: {t['primary']}; }`（`glass_decor.py:459`，值前有注记写明下面那条"抓不到像素"的实测）。值取 `primary` —— 与 `#GlassRailItem:checked`、`#GlassNav::item:selected` **同源：角色色即交互色**，不是新语义。
- 门禁在 QSS 层，两条：`test_required_subrules_present` 把该选择器**加进必选清单**（少一条规则就红）；`test_key_rules_use_the_expected_token` 断 `background: {t['primary']}` 落在该规则体内（**变异实测口径：换成 `scrollbar_thumb` / `bg_hover` 都必须红**）。
- ⚠️ **这条进不了像素门禁，如实登记（不假装覆盖）**：`widget.grab()` 走 `QWidgetPrivate::render()`，自建 `State_None` 的 `QStyleOption` ⇒ **hover 态永远抓不到**（实测把该规则改成品红，逐字节不变）；换 `drawComplexControl(CC_ScrollBar, opt | State_MouseOver)` 也只证明**基态**规则生效（改基态色会变），**子控件上的 `:hover` 不认** —— 那条走 `QStyleSheetStyle` 自己的事件跟踪，灌不进去。
- ⚠️ **顺带堵的一个假红（B6 带出来的）**：`test_glass_decor.py` 的几何两条扫 `宽高: 值;` 时不剥注释，而 B6 那段注记里恰好有"…那 20 个像素…"且前面出现过 `width: 0` ⇒ 正则一路吞成 `width: 20`，**门禁对着注释报了一次假红**。抽成共用的 `_strip_qss_comments()`（`test_qss_uses_accent_from_tokens` 早就单方面剥了注释，几何那两条没有）。口径：**门禁扫的是"下发了什么样式"，不是"文件里出现过什么字"** —— 顺带堵住"把规则删掉、只在注释里留一句 `border-radius: 12px`"那条假绿。

### - [ ] B5 · `_add_form_row` 的框套框（登记）

`src/gui/settings_panel.py:196-200`：容器已经 `setObjectName("GlassCard")` **认领了契约**，又在**同一个对象**上挂内联 `setStyleSheet("padding: 8px;")` —— 正是 CLAUDE.md 禁止的那件事（"控件**不得**自带内联样式表"）。**11 个调用点**（`:265,273,342,347,372,381,405,412,418,424`）。
**不是"就删一行"**：去掉 8px 会挪动整页版式 ⇒ 设计面。**登记**。

### - [x] B6 · 图标栏「⋯」的菜单指示三角 · 2026-09-14 已落地

`main_window.py:446` 建 `QPushButton("⋯")`，`:466` `setMenu(more_menu)` ⇒ 右下角多出一个小三角压在 `⋯` 上。全仓 `grep "menu-indicator" src/` **零命中** —— 从来没压过。

**✅ 落地**：契约里补 `#GlassRailItem::menu-indicator { image: none; }`（`glass_decor.py`，值前有长注释记着下面这两条实测）。
- 门禁 `test_smoke_glass.py::test_rail_more_paints_no_platform_menu_indicator` —— **差分像素**：`setMenu(None)` 前后各 `grab()` 一次整条 Rail 求差，断言"按钮区域多出来的**任何**墨只可能是指示器"（外加两条前置：菜单真挂着、`⋯` 真在抓图范围内 —— 空 diff 不算绿）。**RED 原文：`⋯ 上多画了 20 个像素(平台菜单三角), 落在 x31..38 y609..612`**。
- 离屏平台**不渲字体**（`⋯` 自己不落墨）反而让这条判据更干净。
- ⚠️ **实测否掉了"顺手补 `width: 0`"**：平台仍报 `PM_MenuButtonIndicator=12`，看着像"挤偏 6px"，但拿 icon 当量尺、在「纯图标」与「图文混排」两条分支各量一次，**质心 Δx 都是 0.0** ⇒ 补宽高今天是个**空操作**，只会多一句没人能验证的声明。**不改代码去迁就猜测。**

### - [x] B7 · `NeonDivider`（标题栏正下方那条 3px）迁令牌层 · 2026-09-14 复核：**P5-A 已落地**，本轮只补门禁

**这条是我出图过程中新发现的，复核 agent 没扫到** —— 它核的是 `desktop_overlay.py` 与 `wechat_controller.py`，而这条的线索就写在 `scripts/preview_main.py` 自己的 docstring 里：*"条**正下方**那道 3px `NeonDivider`：`sw_decor.NeonDivider.paintEvent` 读 `theme().neon_cyan / neon_pink` —— 跟主题、**不跟角色**（四角色下众数逐字节相同），是这条 chrome 上第三处取色出口，属 P5。"*

**为什么与 B1/B2 同批做**：三处是**同一件事** —— chrome（标题栏那一带）上残留的旧 `Theme` 取色，正是 spec §7 说的"旧霓虹组件减少引用"。分开做等于把同一条 chrome 的收口分两轮验证，白付一次验收成本。

**判据**：四角色 × 深浅各出一次图，那条 3px 的**众数色必须逐字节等于 `resolved_tokens()["primary"]`，且四个角色互不相同**。这条判据自带区分度 —— 今天的实现四角色众数**逐字节相同**（跟主题不跟角色），所以变异"把角色色写死成常量"必然红。
⚠️ 它与标题栏本体不同：标题栏（`get_titlebar_style()` 那套）**P4-3 已收口**，这条是**漏在下面的一条**，别把两者混为一条。

#### ✅ B7 复核结果（2026-09-14）—— **这条 P5-A 就做完了；本条目写晚了**

**先说实话**：`sw_decor.NeonDivider` 早在 `4ed45b9`（P5-A 第 4 项）就迁完了 ——
`paintEvent` 今天读的是单出口 `accent_color()`，而它是
`QColor(resolved_tokens()["primary"])`；`:173-175` 的 docstring 也写着换皮前后。
**本条目从头到尾是照抄一句过期注释写的**：`scripts/preview_main.py` P3A-6 清单里那句
「仍未收口的是条正下方那道 3px `NeonDivider` … 读 `theme().neon_cyan / neon_pink`」
—— T9 更新了它上面 §2 那一节、**漏了这条 ⚠️**，于是它描述的还是 P5-A 之前的状态。
评论里那句「这条是我出图过程中新发现的，复核 agent 没扫到」**也是错的**：不是新发现，
是读了一句自己没跟进更新的注释。已就地订正（字节级替换，14 个裸 LF 原样不动）。

⇒ **本轮做的不是"再迁一遍"，是"补门禁 + 订正过期注释"。**

##### 已有的那条门禁只覆盖了一半

`tests/test_chat_theme_switch.py::test_neon_divider_takes_the_persona_accent_at_low_alpha`
（P5-A 随批加的）管的是**角色轴**：把实测像素对「角色色 ↔ 身后中央渐变」做最小二乘拟合
（残差 ≤3），加上、下两条线的 alpha 之比 = 150/80，最后切到流萤要求像素**真的变**并重新
拟合。它**从不切档** —— fit 的是"当时活着"的 token，深浅两档对它都成立，所以
**模式轴在像素上一条门禁都没有**。（`test_smoke_glass.py::test_titlebar_accent_follows_a_theme_switch`
管的是条上的 ◆ logo 与 v4 徽记，不是条下面这条线。）

##### 新增门禁：`test_neon_divider_follows_the_theme_axis_too`

同一套拟合口径，**目标换成两档各自的 primary**（`resolve(persona, mode)["primary"]`，
该键在 `design_tokens.py:278` 按模式折叠），深浅各量一次，并要求浅色档 alpha > 0.05。
两条合起来 = 两个轴各一条，都不重复。

⚠️ **更正 12：判据原文那句"众数色必须逐字节等于 `resolved_tokens()["primary"]`"做不到**
（口径问题，不是缺陷）：这条线是**按 alpha 画的**（设计值上线 150/255、下线 80/255；
中段拟合实测 0.293~0.296 —— 正好是 150/255 被抗锯齿按半格覆盖摊掉），所以
**没有任何一个像素等于纯 primary**。可用的形式是**拟合**（拟合目标 = primary），
也就是仓里既有那条已经在用的口径。与更正 11（"像素判据只能在真实平台"）不同类：
这条线是**纯色块、不渲字**，离屏平台量得准，所以它进得了 pytest 宿主。

##### 变异自检（`src/gui/sw_decor.py`，全字节级锚点，跑完核 sha `0882156e95ec`）

| 变异体 | 新条(模式轴) | 兄弟条(角色轴) |
|---|---|---|
| **M3 忽略模式折叠**（改取 `resolve_accent(tok["persona"]).primary`，永远拿未折叠的） | **红** | **绿** |
| M1 构造期烘死（`__init__` 里缓存，`accent_color` 返回缓存） | 红 | 红 |
| M2 整条回退成迁移前的旧霓虹常量（`theme().neon_cyan`） | 红 | 红 |

**M3 是区分度的证据**：深色档下 `resolve_accent(p).primary == resolved["primary"]`，
兄弟条照样绿，只有模式轴抓得到 ⇒ 新条不是重复。
**M1/M2 都红 —— 如实记**：它们说明新条对"烘死 / 整条回退"也没瞎，但**不构成**区分度。
（我原本预测 M1 会只红新条，实测被兄弟条"切角色后像素必须变"那半抓住了 —— **预测错了
就照实写**，不改夹具去迁就预测。）

##### 四角色 × 深浅实测（**测量**，不是门禁）

门禁断"类"不断"档"（P4-3 的教训），枚举 4×2 不进常驻门禁；这张表是回应本条目
"四角色 × 深浅各出一次图"那句，一次性量出来的：

| 角色 | 档 | primary(令牌) | 实测像素 | 拟合 alpha | 残差 |
|---|---|---|---|---|---|
| 银狼 | dark | `#6f7bff` | `#292f5b` | 0.293 | 0.30 |
| 银狼 | light | `#4f5bd5` | `#c1c7ef` | 0.295 | 0.61 |
| 凯尔希 | dark | `#b9c2c9` | `#3f444b` | 0.293 | 0.31 |
| 凯尔希 | light | `#7b8692` | `#ced4db` | 0.293 | 0.40 |
| 流萤 | dark | `#2ee6d6` | `#164f4f` | 0.294 | 0.13 |
| 流萤 | light | `#0d9589` | `#aed8d9` | 0.293 | 0.77 |
| 普瑞赛斯 | dark | `#a98cf0` | `#3c2f5e` | 0.295 | 0.21 |
| 普瑞赛斯 | light | `#6a48c8` | `#c9c1eb` | 0.296 | 0.50 |

八格残差全部 **< 1/255**（门禁容差是 3），alpha 全部落在 0.293~0.296；
四角色两档的 primary **两两不同（深 4 种 / 浅 4 种）**。


---

## C 组 · 只登记，不动代码

### - [x] T7 · 把读数写进 `模块清单.md` · 2026-09-14 已落地

复核产出的两张表原样落进文档，**不删任何一个**：

- **A 类（全仓零引用，30 条）**：6 个类（`DownloadDialog`/`IconWidget`/`PersonaView`/`SettingCard`/`SettingsView`/`SplashScreen`/`PixelDivider`/`GlowCard`/`GlowBorderWidget`/`NeonCorner`/`MessageGrouper`/`AudioRoutingService`/`ConvReluNorm`）+ 24 个函数。**其中被 A 组删掉的划掉留痕**（照 `preview_main.py` 那条 P3A-6 清单的写法：~~删除线~~ + 注明哪一轮修的）。
- **B 类（仅本文件内引用，38 条）**：多数是**服务层的公开 API 形状**（`sticker_service` 的 `get_random_sticker` 等），**风险类别与 A 类不同 —— 不许按"零引用就删"处理**。这条口径要写在表头。

> ⚠️ 扫描口径是**文本层**（注释/docstring 已剥离）：动态 `getattr(模块, "名字")` 看不见。复核已逐条 grep 复核过这批名字**连字符串形式都零命中**，故结论成立；但这条边界要写进表头，别让后来者以为它是证明。
> ~~⚠️ `rvc_service.py` 整个文件与 `audio_routing_service.py` 已由 `模块清单.md:85-88` 判为"零引用/链路已下线"，与本表**互证**。~~ → **P5-T7 就地作废**：那半句「零引用」**本身是错的**（见 §T1 更正 1/2），**不能**拿来互证。`audio_routing_service.py` 那半句仍然成立。

#### ✅ T7 实测结果（2026-09-14）—— 落表时**重扫了一遍**，发现上一版的表有两处不齐

**落进 `模块清单.md`（§五整节重写，127 → 244 行）**：A 类表、B 类表、`styles.py` 的第二批读数、
「已随 P5 退场（留痕）」表、「活着的空转 / 未执行项」表、以及复现口径四条。

##### ⚠️ 更正 8：T7 这条指令里写的 30 / 38 **是上一版的数**，今天重扫是 **27 / 37**

原指令说「A 类 30 条 / B 类 38 条，原样落进文档」。落表前按老规矩**重扫了一遍**（口径照抄本计划
§T2 记的那套 AST 文本层），结果 **A 27 / B 37**。差额**逐条有账**，不是扫描不可靠：

- **A 少 5**：`DownloadDialog` / `PersonaView` / `SettingCard` / `SettingsView` / `SplashScreen`
  —— 正是 P5-T2/T3 删掉的那三件文件里的符号。**它们已经从树里消失了**，不是"扫描没扫到"。
- **A 多 2**：`get_progress_bar_style` / `get_slider_style` —— 上一版把它们收在 `styles.py` 那张
  **分表**里，没并进 A 类。两张表当时就**互相不齐**。
- **B 少 1**：`download_dialog.PixelBlockProgressBar`，随文件退场。
- 我按同一套口径重跑，`styles.py` 那张分表的 **②14 条逐名对上**（这正是仪器可信的旁证）。

##### ⚠️ 更正 9：原指令那句「6 个类（……13 个名字……）」本身自相矛盾

`473` 行括号里列了 **13 个类名**却写「6 个类」。落表时按**实测**表来，不照抄这个数。

##### ⚠️ 本节最值得记的一条：**扫描器首版有个洞 —— `from X import name` 没算引用**

那版只统计 `ast.Name` / `ast.Attribute` 的使用点，而 `from .styles import get_global_stylesheet`
**没有 `Name` 节点**，于是「只被 import、从没被调用」的符号被误判成零引用。当场抓出**三个假阳性**：

| 假阳性 | 真相 |
|---|---|
| `get_global_stylesheet` | `main_window.py:20` 的 `from .styles import (...)` 里挂着它 |
| `get_sidebar_nav_style` | 同上，`:21` |
| `hardware_profile.detect` | `main.py:35 from src.services.hardware_profile import detect as detect_hardware`（**别名 import**，更隐蔽） |

删掉定义会让那条 import 当场 `ImportError` ⇒ **它当然是引用**。修好后 A 由 31 落回 28（公开名 27）。

##### ⚠️ 由此暴露的一对口径，**两个都留着**（写进了文档）

`get_global_stylesheet` 与 `get_sidebar_nav_style` 是「**被 import 但从没被调用**」：
- 按**使用**口径（§T2 那张 `styles.py` 分表用的）⇒ 它们是死的，进 **②那 14 条**；
- 按**存活**口径（本次 A 类表用的）⇒ 它们**不是**，删了会 `ImportError`。
**两个口径说的都对**，所以文档里两处都写，并写明各自在说哪件事。这也是"表头必须写口径"的一个实例。

##### 落表时顺带修掉的三处假话

1. **`rvc_service.py` 那半句「零引用」** —— 照 §T1 更正 2 的原计划改口：它**真的**被 `scripts/rvc_server.py:23,30`
   import，而该脚本被**活代码** `voice_service.py:1065-1075 _ensure_rvc_server()` 以子进程拉起。
   「链路已下线」那半句仍对（`voice_service.py:1039-1040` 的启动线程是注释掉的）。**RVC 是「停用」不是「拆除」**。
2. **`Puresis.spec` 那条注** —— 原文说 hiddenimports 里"仍列有上面两个孤儿服务的名字"；实际
   `src.gui.settings_view` / `src.gui.persona_view` 两行**已随 P5-T2 删除**，只剩
   `src.services.audio_routing_service`（`:57`）**故意留着**（那个文件本轮没删）。
3. **`模块清单.md:227` 的「测试（219 项…）」** → 实测 **347 项**。

##### 路径更正（文档层）

本条的标题原写 `docs/模块清单.md`，实际文件在**仓库根** `模块清单.md`（`git status` 里那份 `M "模块清单.md"`）。
计划书标题已改；§T2 记录里引的「`模块清单.md:98-100`」本来就写对了。

##### 边界：本轮**没动任何生产代码**（C 组 = 只登记）

那份重扫脚本留在临时目录，**没有**收进 `scripts/` —— 往 `scripts/` 加工具属生产代码，要配门禁 + 变异自检，
不在 T7 范围内。复现靠的是文档里那四条口径，不是脚本本身。

### - [x] T8 · `crash.log` 轮转 · 2026-09-14 已落地（用户批准「⑤」）

现状实测：**2,315,326 字节 / 7,893 条**，首条 `2026-06-03 14:34:10`、末条 `2026-09-12 00:28:44`。唯一写者是 `main.py:103` 的自定义 `excepthook`，`open(..., "a")` + **无 size 判断、无轮转**；**全仓零读取者**（`grep -rn crash` 只有 `main.py:95/99/103` + 两处注释 + 测试注释）。`main.py:99` 已有明文登记。
**做法**：换成 `logs/` 旁边已经在跑的 `RotatingFileHandler` 那套（`puresis.log` / `.log.1` / `.log.2` 三档），或复用 `src/utils/logger.py`；存量 2.3MB **改名归档，不删**。
**注**：末几条纹路是 `radial_menu.py:142 pen.setWidth(1.5)` 的 `TypeError: argument 1 has unexpected type 'float'` —— 那是**历史现场**，不代表今天还有这个 bug（改前先核 `radial_menu.py:142` 现状）。

**✅ 落地** —— 走过的路线与上面那两段预案都不同，**落点选 `src/utils/logger.py`**（新增 `CRASH_LOG_MAX_BYTES` / `rotate_crash_log` / `write_crash_log`），`main.py` 的 excepthook 改成一行转调：
- **为什么不在 `main.py` 里做，也不用 `RotatingFileHandler`**：`main.py` 一 import 就 `ctypes.CDLL` 预载 torch 的 DLL，拿它当被测量量的宿主太贵，还会把"轮转对不对"和"torch 装没装"绑在一起；`RotatingFileHandler` 的 `doRollover` 是"改名链 + 删最老"（5MB×5 那套），跟这里要的"只留一份现场快照"不是同一个形状。
- **口径刻意不同于 `logs/puresis.log` 的 5MB×5**：crash.log **只留一份 `.1`** —— 它是"用户报障前**最后一次运行**"的现场快照，不是审计流水；留五份只会让人不知道该看哪份。阈值 **2MiB**（存量 2.3MB 首次写入即触发一次轮转，存量**改名归档不删**）。`os.replace` ⇒ 上一份 `.1` 被覆盖，不是堆积。
- 写入格式**逐字未动**（crash.log 已有的 7,893 条就是这个格式，`tests/conftest.py` 顶部的 P3C-9 更正按它比对过）。`write_crash_log` **不抛异常**（`rotate` 吞 `OSError`、`open` 段整体 try）：这条路只在未捕获异常里走，日志自己再炸一次没意义。
- 门禁 `tests/test_crash_log_rotation.py`（**5 条**，纯文件行为、不 import Qt/main）：`test_under_the_limit_just_appends` / `test_the_threshold_is_exact_at_the_byte` / `test_over_the_limit_rotates_and_keeps_exactly_one_backup` / `test_first_ever_crash_creates_the_file` / `test_oversized_existing_file_is_rotated_before_writing`。
- ⚠️ **一条变异存活逼出来的**：夹具第一版拿 `"甲" * MAX` 当超限文件，而"甲"在 UTF-8 里是 **3 字节** ⇒ 实际 600 字节，`getsize(path) < max_bytes` 改成 `<=` **全绿存活** —— 阈值边界（`<` vs `<=`）根本没被碰到。改成**字节级**夹具并新增 `test_the_threshold_is_exact_at_the_byte`（`b"a"*(MAX-1)` → 不轮转、`b"a"*MAX` → 轮转）。**用字节造字节。**
- **`radial_menu.py:142` 现状已核**：今天全仓 `setWidth(<浮点>)` **零命中** ⇒ 那条 `TypeError` 确属历史现场。

### - [x] T9 · `preview_main.py` docstring 的 P3A-6 清单更新（doc-only）· 2026-09-14 已落地

`:44-72` 那 5 条，复核逐条比对了现状：
- **d 条已完全过时**：写着"聊天区与输入行整体仍是旧主题（属 P3B）"，而 P3B/P3C 已完成 —— 聊天区已认领 `#GlassUserBubble`/`#GlassAiBubble`/`#GlassScroll`，输入行已认领 `#inputContainer`/`#GlassInput`/`#GlassSendBtn`，`chat_view.py` 已零内联主题表。**这条该划掉。**
- **b 条一半过时**（见 B2）、**e 条仍准确**（见 B6）、**a/c 条已划掉且与现状相符**。
- 照原文档的写法：`~~删除线~~` + 注明哪一轮修的。

#### ✅ T9 实测结果（2026-09-14）—— 计划书猜的「b 条一半过时」**猜错了**，b 仍然准确

**改了 `scripts/preview_main.py` 的模块 docstring**（`sha 9f4a1d8b060f -> 0b2fd50fa5fb`，`ast.parse` 通过；
只动注释，零生产逻辑）：

| 条 | 计划书的预判 | 实测 | 落到文档的样子 |
|---|---|---|---|
| **d** | 已完全过时 | ✅ 对 | 划线 + 注明 **P3B/P3C** 修的，并列出四个契约认领点（`chat_view.py:225/238/254/315`） |
| **b** | 「一半过时」 | ❌ **错 —— 仍准确** | **正文一字不改**，只加一条复核注，写明它**要等 B2 落地后才作废** |
| **e** | 仍准确 | ✅ 对 | 不动 |
| **a / c** | 已划掉且相符 | ✅ 对 | 不动 |

**b 为什么说计划书猜错了**：实测取色点 `main_window.py:491 t = theme()`、`:519/:533/:537` 取旧 Theme 的
`text_primary`/`text_secondary`/`text_hint`，**切主题的重发路径 `:1672-1680` 同样从旧 Theme 取** ⇒
深色 tagline 那行依旧读不出来。b 原文写的正是这件事（它甚至已经点明「`_propagate_theme` 确实会重刷，
但取的是旧 Theme」）⇒ **它现在是对的**。计划书那句「一半过时」大概是照 B2 是待办项反推的，
但「待办」不等于「原文过时」—— **这条区别值一次复核**。

**顺带**：前言那句「其余属 P4/P3B，本脚本不改生产代码」也**已经空了**（P4-3 修了 a、P3A-6 收口修了 c、
P3B/P3C 做了 d）⇒ 改成一句明说「今天真正还活着的只剩 b（等 B2），e 的三角仍在（B6，纯装饰）」。
---

---

## D 组 · P5 复核新发现（本计划书圈选时**没有**这三条）

> A/B/C 三组是本计划书写下时圈定的。下面三条是 **P5 执行中复核新发现的**，经用户批准（「⑥ ⑦ 一起做」「⑯ 追认」）随本批落地，补记在此 —— 否则"这一批到底改了什么"在仓库里重建不出来。

### - [x] ⑥ · 内联表"裸选择器"判据自己的两个洞（`test_toast_pet_surfaces._selectors`）· 2026-09-14 已落地

判据本身是 P4 微信批次立的（自建弹窗的内联表必须 `#objectName` 限定，禁裸类型/裸声明）。本轮**拿它去量，量出来的却是判据自己漏**：

| 方向 | 形态 | 为什么当时绿 |
|---|---|---|
| **漏判** | `"#A{...} background: green;"` —— 裸声明挂在花括号**之后** | `([^{}]+)\{` 一个字符都抓不到。而裸声明的作用域是本控件**子树**（等价 `*{...}`），落在花括号前还是后**没有区别** |
| **过严** | 合规的 `QLabel#ToastMsg` 被算成不合规 | 原判据是 `sel.startswith("#")`。这个写法比裸 `#ToastMsg` **还窄**（把类型也钉死了），却判成违规 —— **过严的门禁会教人绕开它，比漏判更坏** |

- 判据改成 `_is_scoped()`：**逐段**要求 `#`（不是整串看）。`#Toast QLabel` 含 `#`，但后一段是裸类型 —— 它匹配的是 `#Toast` 子树里的**全部** QLabel，正是要禁的那种作用域。
- **判据自己的判据**：新增 `test_scoped_selector_criterion_itself`，过松 / 过严**两个方向各造样例**，都要能被打红（不建控件、不碰 qapp —— 故意让它在没有 Qt 的宿主里也能跑）。
- 顺带：判之前先剥注释（`/* ... */` 不是声明，与 `test_glass_decor` / `test_chat_theme_switch` 同一口径），否则"表尾跟一句注释"会被误报成裸声明。

### - [x] ⑦ · 微信二维码弹窗的裸类型选择器 · 2026-09-14 已落地

`wechat_controller.py` 里那个自建 QDialog：`QDialog {…}` / `QLabel {…}` 两条**裸类型** + 标题那行**整张表就是裸声明**（`f"color: {p}; font-weight: bold;"`）—— 而同一个弹窗里两个按钮反倒是 `#wxQrCopy` / `#wxQrClose` **限定过的**。
**它不在 spec §6.2 的豁免里**：那条豁免只给 `NeonBadge` / `PixelDivider` / `NeonCorner` 三件**叶子像素件**（自带表、无子孙、不嵌别的契约件，裸选择器的作用域里没有别人可伤）；自建弹窗**嵌真实子控件**，裸选择器在本子树内相当于 `*{...}`。

- 三个标签各认领 `#wxQrTitle` / `#wxQrHint` / `#wxQrLink`、弹窗自己认领 `#wxQrDialog`；"给所有 QLabel 上色"那条共享规则**随之删掉** —— 谁要什么色写在谁头上。
- 门禁 `test_chat_theme_switch.py::test_qr_dialog_uses_tokens_and_qualified_selectors` **当场点名过这三条**（RED 原文：`弹窗 用了裸选择器 'QDialog'…` / `QLabel#0 用了裸选择器 'color: #a98cf0; font-weight: bold;'…`）。
- 同批补的一条判据：自带表**必须至少有一条规则点名控件自己** —— 防 `#wxQrTitle`→`#wxQrHint` 这类**错配**（改名改错一个，上面那些判据一条都不报）。

### - [x] ⑯ · 主底渐变的角度：追认竖直 + 让渲染真读常量（用户裁决 **A′**）· 2026-09-14 已落地

**前提修正**：这条原本登记成"spec 文本旧了"（spec §3.1 写 `140deg`、代码写竖直）。查下来比"旧账"更糟 —— **三条源各说各话**：

- 令牌层 `BG_ANGLE = 140  # 主底渐变角度(**唯一真相源**)` 是个**死常量**：全仓只有 `__all__`、它自己的注释、和一条 `assert dt.BG_ANGLE == 140` 三个读者 —— **常量对常量，结构上断不出"没人用"**，于是那句"真相源"是假的、且一直绿着；
- 渲染（`main_window._apply_window_base`）**硬写竖直**、从不读它；
- 像素门禁（`test_chat_theme_switch._central_gradient_at`）**按 y 插值**算期望 —— 把"竖直"又抄了一份进测试。

**裁决 A′**：竖直是**实现 + 像素门禁 + 历次验收**三方都在用的方向（140° 从来没实现过）⇒ **追认竖直**，常量改 `180`、**让渲染真的读它**，spec §3.1/§3.2 同步更正 —— **视觉零变化**。

- **换算函数改名**：`bubble_gradient_line(angle_deg=BUBBLE_ME_ANGLE)` → **`gradient_line(angle_deg)`**（角度改**必传**），新增 `bg_gradient_line()` = `gradient_line(BG_ANGLE)`，**每次调用现读模块级常量**（不烘进默认参数）。一个叫 "bubble" 的函数去画窗口背景，正是 `BG_ANGLE` 那类"名不副实"的同类病。
- **两条门禁都靠"拨动常量"，不靠值比对** —— 这是本条最值钱的一句：**竖直 180° 的换算结果 `(0.5, 0.0, 0.5, 1.0)` 与原来硬写的那四个数逐字节相同** ⇒ 拿当前值比对**分辨不出"读了常量"与"硬写了一串恰好相同的数"**。所以：
  - `test_window_base_axis_comes_from_the_token` —— 把常量拨到 90°，**表里的轴必须跟着走**（带一条前置：90° 与当前角度换出的坐标必须不同，否则拨动分辨不出任何东西）；
  - `test_window_base_pixels_turn_with_the_token` —— 拨到 90°，同一 y 上**左右两点必须不再同色**（只断字符串证明不了"画的就是那层"）。
- **顺带收掉第二处隐藏的"竖直"副本**：`_central_gradient_at` 改成经通用的 `_gradient_at(win, x, y, angle)` 从 `BG_ANGLE` 推导。**180° 下 `t = v`（含 clamp 逐项相同）⇒ 与旧的按 y 插值已证等价**，7 处既有采样点取值零变化 —— 这条是**证明**，不是"没测到"。
- 变异自检 **4/4 全红**：① 渲染把轴硬写回竖直 ② `BG_ANGLE` 退回 140 ③ 换算函数 y 分量不取负 ④ `bg_gradient_line` 把角度烘死。**另声明 1 条已证等价变异**（`_central_gradient_at` 退回按 y 插值）并写明理由 —— 证得出来的从"存活"里剔除，不硬凑门禁。
- 完整来龙去脉另见 `模块清单.md` §四那条与 spec §3.1 的 **P5 更正（2026-09-14）**。

---

## 执行顺序

1. **T1 先红** —— 新门禁跑出今天的零导入清单，抄进本计划（这一步是"发现"，不改任何生产代码）
2. **T2 → T3 → T4 → T5**，每步**前后各跑一次 preview** 存图比对
3. **T6 收尾四条判据**
4. ⛔ **检查点**：B 组圈选结果（拍板 2、3）—— 圈中的做 B1/B2/B3，其余进 T7 登记表
5. **T7/T9 文档同步**；T8 待拍板 4 —— **2026-09-14 全部收口**（T8 已批准落地；另补 **D 组**三条新发现：⑥ ⑦ ⑯）
6. 全量测试 + 提交 + 更新 `memory/ui-redesign-state.md`

## 验收

- `python -m pytest tests/ -q` 全绿（346 → 约 348：**新增 T1 一条门禁**；T2/T3 若删掉含断言的旧用例，条数会减，**减少的必须逐条说明**） —— **P5-T6 实测：347 passed**（102.28 s，0 failed）；**P5 尾巴批次收尾实测：360 passed**（135.82 s，0 failed）—— 351 → 360，**+9 逐条对得上**：B6 门禁 1（差分像素）+ T8 门禁 5（`test_crash_log_rotation.py`）+ ⑥ 判据自检 1 + ⑯ 门禁 2；B4 与 ⑦ 是**改既有门禁**（必选清单加一条、判据收紧），不增条数
- **A 组硬判据**：~~`scripts/preview_main.py` 的 8 张图 sha256 **与开工前存档逐张相同**~~ —— **P5-T6 实测作废**（该工具输出逐字节不可复现），改判**当场自校准**的违约上限，见 §T6 实测结果
- **新门禁有牙齿**：新建一个零导入 `src/` 文件 → 红；加回 `settings_view.py` → 红 —— **P5-T6 已实跑**：M1/M3 均 `rc=1, 1 failed`，另加 M2（假登记条目），**3/3 全红**
- `python -m pytest tests/test_smoke_glass.py -q -k reachable_producer` 绿，且 `_SINGLE_PRODUCER_READING` **仍是 13**（见 §⚠️2）
- **真跑一次** `python main.py`：主窗口起得来、聊天能发、切角色、切主题、右键桌宠 —— 删除类改动**只有真跑才算验过**（preview 覆盖不到退出确认框）

## 不做的

- **不删 B 类那 38 条**（服务层公开 API 形状，风险类别不同）
- **不动 `NeonBadge`/`PixelDivider`/`NeonCorner` 的 `color` 形参** —— spec §6.2 明文豁免；要动先改 spec 与 CLAUDE.md
- **不删旧 `Theme` 本身**（`styles.py` 的 `theme()`/`Theme`/`get_global_stylesheet`）—— 它退场要以 B1/B2 做完为前提，是**下一个阶段**不是本轮
- **不删 `scanline_enabled` 令牌字段**（长在旧 Theme 上，随它一起走）
- **`pt→px` 迁移** —— 约 60 处跨 13 文件的独立阶段，另写计划
- **`master` 与 `ui-redesign` 的合并** —— 你的决定
- **`003_kalts_boc#6`**（素材坏，等重下）
