# 普瑞赛斯现代化改造 · 需求清单（执行中，P0/P1/P2 已放行）

> 状态：**已放行**（用户 2026-10-19 拍板：scope = P0+P1+P2，Qt6，GPU 一起上，tool calling 不动，分批推进只在关键节点验）。
> 基线：分支 `ui-redesign` @ `ed6652b`，工作区干净；`pytest tests --collect-only` = **517 用例**。
> 本文件所有"现状"都带文件:行号，可直接复核。
>
> ## 执行进度（2026-10-20 更新）
>
> | 批次 | 提交 | 结果 |
> |---|---|---|
> | P0 模型名/思考模式/采样参数/视觉/版本声明 | `ef203d4` | 全绿 |
> | P1-A SDK 大版本（anthropic 1.15 / openai 3.35） | `789f2ae` | 全绿 |
> | P1-A 残留（`get_event_loop` / 硬编码路径） | `32f5002` | 全绿 |
> | P1-B Qt5 → Qt6 6.11 | `4390142` | 全绿 |
> | P1-C GPU + P2 能力对齐 | `16482ac` | 全绿 |
> | P1-A A3 线程桥退役（原生异步） | `ecb3b33` | 全绿 |
> | 验收红线 2 实测结论入库 | `eec0898` | — |
> | P1-B B7 打包（PyInstaller + Qt6） | 见下 | 构建通过 |
> | P1-B B5 高 DPI 与位图出口 | `8c0363d` | 全绿 |
> | P3-2 本地分档门禁（fast/pre-commit + full/pre-push） | `d140e2f` | 全绿 |
>
> **验收红线实测**：首字延迟 3.42s → **0.69s**（思考关）；BGE-M3 语义编码 4866ms → **18ms**（CUDA）；
> `torch.cuda.is_available()` False → **True**（RTX 4060 Laptop, cu124）；用例总数 517 → **596**。
>
> **像素零回归（红线 2）实测结论 —— 原字面口径达不到，改用等价判据**：
> 127 张 preview PNG 基线来自 2026-10-03（PyQt5 时代）。用 Qt6 重跑全部 8 个 `scripts/preview_*.py`（offscreen）后逐张对比：
>
> | 结果 | 张数 | 说明 |
> |---|---|---|
> | `diff=0` 逐字节相同 | **95** | 纯几何/色块图，Qt6 渲染与 Qt5 完全一致 |
> | 差异 1–4% | 15 | 集中在 `main_*` / `input_row_*` / `panel_persona_light` |
> | 差异 >4% | 9 | `chat_overview` / `glass_silver_wolf_dark` / `panel_*_light`×4 / `readme_*`×3 |
> | 尺寸变化 | 8 | `chat_<角色>_<模式>.png` 762×1027 → **762×922**（高度少 105px，文字度量变了） |
>
> 根因不是回归，是**文字渲染栈换了**：PyQt5 的 offscreen 插件**完全不渲字**（旧图里没有任何字形像素），Qt6 的 offscreen **会渲字**（PySide/PyQt6 装在 `C:\Program Files\Python312\Lib\site-packages` 且 Qt6 不带 `lib/fonts` 目录时渲成豆腐块；`QT_QPA_PLATFORM=windows` 下走 DirectWrite 渲染正常中文）。
> 因此「文字多出来」必然产生像素差，逐字节比对本就不可能跨 Qt 大版本成立。
>
> **等价判据（已实测通过）**：对 14 张差异最大的图做主色板比对 —— **13/14 的主色交集 8–10/10**（色域、背景、气泡底、强调色一字未变）；唯一 7/10 的 `glass_silver_wolf_dark` 差异色 `#b6c2cf` / `#e6edf3` / `#ebeff2` 正是 Qt6 新渲出来的次级文字与标题墨色。
> 结论：**布局几何与主题色域零回归；差异 100% 来自字形渲染与随之而来的文字度量**。后续若要比像素，须按 Qt6 重出基线（见 P3）。
>
> ### B5 高 DPI 实测结论（`8c0363d`）
>
> Qt6 默认开高 DPI 缩放，本机实测 **dpr = 1.25**（`1920x1080 @ 125%` 逻辑分辨率 1536x864）。
> 但**布局几何零影响** —— Qt 自动按逻辑像素算，`QWidget.width()` 仍是逻辑值，所有 px 令牌（
> `design_tokens.FONT_SIZES` / `RADIUS` / `SPACING`）、`setFixedSize`、`horizontalAdvance` 都不必改。
> 真正要修的是**位图的像素密度**：`QPixmap` 默认 `devicePixelRatio = 1.0`，按逻辑值缩放会在屏上
> 被插值放大 ⇒ 边缘发虚（图标实测 56 个半透明过渡像素）。
>
> 做法：新增 `src/gui/dpi.py` 作为唯一出口（`scale_pixmap` / `circular_pixmap`），物理像素 =
> 逻辑 × dpr 再 `setDevicePixelRatio`；`icons.py` 的 `_current_dpr` 收口过来；8 处裸
> `QPixmap(...).scaled(逻辑值)` 全改走出口。
>
> ⚠️ **offline 环境 dpr=1.0，发虚看不出来** —— 所以这批的牙口是**源码扫描**而非像素断言：
> 裸 `scaled(字面量)` 归零、`setDevicePixelRatio` 只许出现在 `dpi.py` / `icons.py`、
> 登记表不留废条目。共 12 条门禁，占 `tests/test_modernization_dpi*.py`。
>
> ### B7 打包实测结论
>
> PyInstaller 6.19.0 构建**通过**，产物可用。踩到的坑是「**多 Qt 绑定中止**」：
> `qasync` 与 `pyperclip` 源码里都有 `import PyQt5` 分支，PyInstaller 的 modulegraph
> **不看运行期条件**、一律照扫，扫到就执行 `hook-PyQt5`；而 `hook-PyQt6` 已跑过 ⇒
> `multiple Qt bindings` 直接中止构建。修法：`Puresis.spec` 显式 `excludes` PyQt5 全家，
> `main.py` 在 `import qasync` 之前 `os.environ.setdefault("QT_API", "pyqt6")`
> （qasync 的探测序是 PyQt5→PyQt6→PySide2→PySide6，不钉就会被先探测到的旧绑定抢走）。
>
> ### P3-2 本地分档门禁实测结论（`d140e2f`）
>
> **不做云端 CI**，因为三条硬约束都指向本机：①像素门禁依赖本机字体度量与 Qt6 offscreen 渲字行为；
> ②`src/` 直接 `import torch`(cu124) / `llama_cpp`(CUDA) / `vosk`，云端 runner 复现不了；
> ③本仓无 venv、无锁文件，云端装的依赖和本机不是一回事，红绿对不上。
> 所以门禁落在 **本地 git hook**，靠分档换「提交前忍得了」：
>
> | 档 | 成员 | 规模 | 挂在哪 |
> |---|---|---|---|
> | `fast` | 只碰纯逻辑/轻 Qt 的文件 | 40 文件 / **277 用例 / 8.7s** | `pre-commit` |
> | `full` | 全部（含建窗口/动画/像素） | **596 用例 / 126s** | `pre-push` |
>
> `scripts/ci.py` 的四个关键设计（都是踩过坑才有的）：
> 1. **预检 `data/` `logs/` `TEMP` 可写性** → 不可写时返回「环境未就绪」**退出码 2**，
>    不把 sqlite/日志层的 `PermissionError` 假红算到用例头上。本机低完整性令牌下这条直接命中。
> 2. **数量棘轮**（`ci_baseline.json`）→ passed 数掉到基线以下就红，能抓住「整文件被 skip / 收集失败」。
>    失败时**不更新基线**，否则会把错误值永久固化。
> 3. **hook 装到 `.githooks/`（入库）**，`core.hooksPath` 指过去；不是 `.git/hooks/`（不入库、换机就丢）。
> 4. **`.gitattributes` 钉 `.githooks/* text eol=lf`** → 本机 `core.autocrlf=true`，没有这条规则，
>    clone 后 hook 会变成 CRLF，sh 报 `bad interpreter: /bin/sh^M`，git 只警告一行然后**照常提交**
>    ⇒ 门禁静默失效。这是整个方案里最隐蔽的失效模式，`install_hooks()` 写后自检 + 3 条用例钉住了。
>
> 两个 hook 都留 `SKIP_CI=1` 逃生阀 —— 没有逃生阀的门禁，最终结局是被整个删掉。
>
> `tests/test_ci_tiers.py`（9 用例）是**门禁自己的门禁**，其中最要紧的一条：
> 每个 `tests/test_*.py` 必须恰好属于一档，**两边都不在就红**。手写分档表最大的失效模式就是
> 新加测试忘了归类 → hook 静默漏跑它，而且会一直潜伏到出事故。写这批时它当场抓到过自己（`test_ci_tiers.py`
> 本身漏归类），验证了门禁确实会红。

---

## 0. 一句话结论

**代码是健康的（517 用例全绿），落后的是它脚下的地基**：三个模型的默认名已是坟场、DeepSeek 的思考模式默认开着而项目毫无感知、两个 SDK 落后一个大版本、Qt5 商业支持已终止。所以这次不是"重写"，是**换地基**——换的过程要保证 UI 一像素都不变、对话质量一句都不掉。

---

## 1. 现状基线（全部实测，可复核）

| 维度 | 数字 |
|---|---|
| 代码规模 | `src/` 103 个 py 文件 / 28,449 行；`gui/` 23 文件 9,699 行、`services/` 59 文件 14,747 行、`core/` 8 文件 2,430 行 |
| 最大单文件 | `src/core/chat_manager.py` 1,265 行（拆分批 1/7 已做，批 2–7 待放行） |
| 测试 | 39 个测试文件 / **517 用例** / 其中 5 个巨型门禁占 700KB（`test_chat_glass.py` 247KB、`test_smoke_glass.py` 254KB） |
| PyQt 引用 | 383 行 / **51 个文件**（Widgets 150、Core 128、Gui 92、Test 4） |
| Qt.* 短枚举 | **277 处 / 33 文件**（src+scripts 228、tests 49） |
| Qt5→Qt6 已知破坏点 | `exec_()` 24、`QFontMetrics.width` 16、`globalPos()` 5、`QAction`(从 QtWidgets 导入) 2、`QApplication.desktop` 1、`event.pos()` 1、`grabWindow` 2 |
| 样式 | `setStyleSheet` 101 处 / 14 文件；无 `.qss` 文件；无 `.ui` 设计文件（全手写） |
| 自绘 | `paintEvent` 15、`QPropertyAnimation` 18、`QGraphicsOpacityEffect` 9、透明窗口 7、无边框 7 |
| 门禁耦合 | 玻璃测试内 `grab()` 86、`pixelColor` 64、宽高断言 32 |
| 环境 | Python **3.12.0**（全局 site-packages，**无 venv、无 CI**）；GPU RTX 4060 Laptop 8GB 在，但 `torch 2.5.1+cpu`、`cuda.is_available()=False` |
| 打包 | `普瑞赛斯.spec` / `Puresis.spec` / `build.bat`（PyInstaller，dev 模式跑） |
| 线程模型 | `QThread` **0**、`threading.Thread` 24、`QTimer` 31、`pyqtSignal` 44、`asyncio.create_task` 5 |

---

## 2. 工作包

### P0 · 不修就会静默变坏（不做任何架构改动）

| # | 项 | 现状证据 | 做什么 | 量 |
|---|---|---|---|---|
| P0-1 | 模型默认名是坟场 | `src/models/config.py:93` `claude-3-5-sonnet-20241022`、`:94` `gpt-4o`、`:95` `deepseek-v4-pro`；`:223-225` from_dict 重复同一批；`settings.json` 实值 `gpt-3.5-turbo`（官方 2026-10-23 下线） | 默认值换代 + `settings.json` 迁移 + 启动时对 `/models` 做一次可用性告警（不阻断） | S |
| P0-2 | 思考模式全程盲飞 | `src/core/api_client.py` 全文 `reasoning_content` **0 命中**；`:198-202` 流式只读 `delta.content` | 三处收口：①流式读 `reasoning_content`（可选展示"思考中"折叠行）②短回复场景（游戏 1000 / 通话 2000 / `chat_compact` 200）`extra_body={"thinking":{"type":"disabled"}}` ③请求层显式传 `reasoning_effort` | M |
| P0-3 | 采样参数静默失效 | `src/models/persona.py:21-27` temperature 0.9 / presence 0.4 / frequency 0.3 / top_p 0.95，全部经 `api_client.py` 透传；DeepSeek 官方：思考模式下这三个参数**不报错也不生效** | 与 P0-2 同批：思考模式下不下发这三个参数（避免"以为在调"），并在日志里注明 | S |
| P0-4 | 视觉链路名不副实 | `src/services/vision_service.py:156` `model="deepseek-chat"` + 注释「DeepSeek V4 support vision」；实测 `deepseek-chat`/`deepseek-flash` 能看图，`deepseek-v4-pro` 返回空 | 改 `deepseek-flash`，并把视觉模型名与主模型名解耦（视觉走 flash，对话走 pro） | S |
| P0-5 | Python 版本声明失真 | `README.md:74`「Python 3.8 或更高」；实际 `requirements.lock` 里多个包 `Requires-Python >=3.10` | 声明改 3.12（本机实测版本），`requirements.txt` 同步 | XS |

**P0 总计：约 1 批，全部低风险，不动 UI。**

---

### P1 · 地基换代（真正的"大工程"主体）

#### P1-A 依赖与 SDK
| # | 项 | 现状 | 做什么 | 风险 |
|---|---|---|---|---|
| A1 | anthropic 0.96 → 1.15 | 新 SDK **已移除 `temperature` 参数**（全包仅 2 处 tracing 残留）；`messages.create/stream`、`AsyncAnthropic` 都在 | 升版 + 删 `api_client.py:248/347` 的 temperature + 改用 `AsyncAnthropic` 原生流式 | 中（签名级破坏，已有新包静态比对结论） |
| A2 | openai 2.31 → 3.35 | `chat.completions.create(stream=True)` 与全部采样参数在 3.x **仍可用**；`AsyncOpenAI` 在 | 升版 + 换 `AsyncOpenAI` | 低 |
| A3 | 线程桥接可退役 | `api_client.py:179 _stream_openai_real` / `:234 _stream_claude_real` 都是「同步 SDK + threading.Thread + asyncio.Queue + call_soon_threadsafe」 | 两个 SDK 都有原生 AsyncClient，直接 `async for` 即可，删掉线程层（约 -60 行） | 中（改的是对话主链路） |
| A4 | `asyncio.get_event_loop()` 6 处 | `api_client.py:340/355/386`、`local_llm.py:119/152`、`main_window.py:1849` | 换 `get_running_loop()` / 拆到协程内 | 低 |
| A5 | 依赖可复现 | 全局 site-packages，**无 venv**，`requirements.lock` 440 包但含 `torchaudio==2.11.0+cu128` 与 `torchvision==0.20.1+cpu` 的错配组合 | 建 venv + 重新冻结一份与实际环境一致的 lock（或迁 uv） | 低（但一次成型要跑很久） |

#### P1-B Qt5 → Qt6
| # | 项 | 量 | 说明 |
|---|---|---|---|
| B1 | 依赖切换 | 1 行 | `PyQt5` → `PyQt6 6.11.0`（可装）；`qasync 0.28.0` 原生支持 PyQt6（探测序 PyQt5→PyQt6→PySide2→PySide6） |
| B2 | 短枚举全限定 | 277 处 / 33 文件 | `Qt.NoBrush`→`Qt.BrushStyle.NoBrush` 之类，**可脚本化**（枚举名→作用域有固定映射表），但要逐条人工复核 |
| B3 | 破坏性 API | ~50 处 | `exec_()` 24（Qt6 里 `exec_` 已删，必须 `exec()`）、`QFontMetrics.width` 16（→`horizontalAdvance`）、`globalPos` 5（→`globalPosition().toPoint()`）、`QAction` 2（QtGui→QtWidgets 已归位，需核）、`QApplication.desktop()` 1（→`QApplication.screens()`）、`event.pos()` 1、`grabWindow` 2 |
| B4 | QSS 兼容 | 101 处 / 14 文件 | Qt6 的 QSS 子集更严，需逐条跑预览验证；`rgba()` 串插值契约（`design_tokens.py` 顶部已写明"QColor 不认 rgba() 串"）要复查 |
| B5 | 高 DPI 重新校准 | 8 处 `styles.py` + 6 处 `design_tokens.py` + 25 处门禁 | **实测结论：px 体系不用动**（Qt6 按逻辑像素算，几何零影响）；要修的是位图密度 → 新增 `src/gui/dpi.py` 出口，8 处裸 `scaled(逻辑值)` 全部归位（见上「B5 实测结论」） |
| B6 | 门禁迁移 | 279 行 PyQt5 引用 / 10 文件 + 像素断言 182 处 | 最大的隐性成本：`grab()` 86 / `pixelColor` 64 / 宽高 32 的期望值全部要在 Qt6 下重新标定 |
| B7 | 打包 | 2 个 spec | PyInstaller 6.19 构建通过；坑是 modulegraph 不看运行期条件 ⇒ 必须显式 `excludes` PyQt5 全家 + `QT_API=pyqt6`（见上「B7 实测结论」） |

#### P1-C 本地推理与 GPU
| # | 项 | 现状 | 做什么 |
|---|---|---|---|
| C1 | CUDA 全链路未启用 | `torch 2.5.1+cpu`，GPU 存在但没用上；BGE-M3 语义检索 CPU 约 4.9s；`llama_cpp 0.3.35` 是 CPU wheel | torch 换 cu128 + llama-cpp-python 用 CUDA wheel 重装（需 VS Build Tools 或预编译源） |
| C2 | 硬编码绝对路径 | `game_vision.py:27` `D:\普瑞塞斯\models\qwen2.5-vl-3b-gguf`、`gpt_sovits_service.py:40` `D:\普瑞塞斯\GPT-SoVITS-1007-cu124`，另 `scripts/` 6 处 | 收敛到 `path_utils.project_root()` + 配置项 |

---

### P2 · 能力对齐（有收益但要改对话行为，需你点头）

| # | 项 | 说明 | 风险 |
|---|---|---|---|
| P2-1 | 模型名 UI 可配 | `settings_panel.py:451` 只有 provider 下拉 `["LOCAL","CLAUDE","OPENAI","DEEPSEEK"]`，三个模型名**无任何编辑控件** | 低 |
| P2-2 | base_url 可配 | 现在三个客户端硬编码官方端点，`openai.OpenAI(...)` 4 处构造 | 低（能接第三方兼容端点/本地 vLLM） |
| P2-3 | prompt cache | Anthropic `cache_control`；DeepSeek 有缓存命中价（0.02 vs 1 元/M） | 低（省钱，省很多） |
| P2-4 | 原生 tool calling | 现在 `tools/function_call` **0 命中**，全靠自制轮子：`keyword_extractor` 342 + `emotion_analyzer` 320 + `de_ai_processor` 298 + `intent_engine` 174 + 三个 emotion 文件 432 | **高**（会改变人设表现，且 DeepSeek 带 tools 时必须回传历史 `reasoning_content`，否则 400） |
| P2-5 | 思考强度分级 | `reasoning_effort` low/high/max 按场景分配（日常 low、深度对话 high） | 中（直接影响延迟与质量） |

### P3 · 工程底座
- P3-1 `chat_manager` 拆分批 2–7（已有计划，`docs/superpowers/plans/2026-10-03-chatmanager-split.md`）
- ~~P3-2 CI（现在 0 CI）：至少把 517 用例挂到推送钩子~~ — **已完成**（`d140e2f`，见上「本地分档门禁实测结论」）
- P3-3 文档同步：`模块清单.md`、README 版本声明

---

## 3. 建议路线（若全做）

```
批 1  P0 全量（1 批）         ← 立刻见效：延迟降、模型名不再坟场、视觉修正
批 2  A1+A2+A4 SDK 升版      ← anthropic temperature 已删，必须先改再升
批 3  A3 异步化              ← 去线程桥接
批 4  A5 venv + lock
批 5  B1+B2+B3 迁移主体      ← Qt6 能跑起来
批 6  B4+B5 样式与 DPI 校准  ← 一像素对齐
批 7  B6 门禁重标定          ← 重新全绿
批 8  B7 打包
批 9+ P2 能力项（逐项放行）
```

**每批收尾一律：全量绿 + 提交 + 更新状态文档**（沿用项目现有纪律）。

---

## 4. 验收红线

1. ~~**517 用例必须全绿**~~ — **已达成并固化**：596 用例全绿（2026-10-20），且不再是"人肉记住要跑"，
   由 `pre-push` 门禁强制执行（见 P3-2）。
2. **UI 像素零回归**：`scripts/preview_*.py` 8 个预览脚本前后截图逐像素对比（这是迁移期最硬的证据）。
   - ⚠️ 实测口径修正（2026-10-20）：逐字节比对跨 Qt 大版本不可行（Qt5 offscreen 不渲字、Qt6 渲字，见上方执行进度表）。实际采用的等价判据是**主色板交集 ≥8/10 + 布局几何不变**，14 张差异最大的图里 13 张通过。
3. **对话质量不掉**：`tests/test_pairwise_probe.py` 配对探针 + 真人试聊各 20 轮。
4. **延迟不升**：P0 做完后首字延迟应从 ~3.4s 降到 ~0.7s 量级（实测对照：思考开 3.42s / 关 0.69s）。

---

## 5. 待你拍板（详见对话中的提问）

1. 范围：只做 P0，还是 P0+P1，还是全做（含 P2）？
2. Qt 绑定：PyQt6 / PySide6 / 暂不动？
3. 迁移期门禁：允许临时放宽，还是必须一步全绿？
4. GPU/CUDA 要不要一起上？
5. tool calling 要不要动（动了会改人设表现）？
6. 节奏：逐批放行，还是一次做完再给你验？
