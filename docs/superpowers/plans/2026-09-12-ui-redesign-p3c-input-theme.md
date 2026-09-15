# UI 重设计 · P3C 输入行 + 主题刷新 + 字号收口 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ① **回车能发送**（`eventFilter` 被重定义覆盖 → 回车只换行，用户实测报告）；② 修掉"切浅色后聊天区/输入行/发送键不跟随"（用户实测报告）；③ 把聊天区字号收成**一处来源、px 不 pt**（同一个屏幕上用户气泡 13px / AI 气泡 24px / 时间戳 26px 的三套尺子）；④ 输入行与聊天区底迁到玻璃令牌层并消费断点（`visible_input_tools` / `CHAT_MAX_WIDTH`）；⑤ 快捷键补齐（`Ctrl+1..4` 切角色 / `Esc` 中止朗读）。

**Architecture:** 四组互相独立的改动。
- **刷新路径**（T1）：`chat_view` 里 6 处样式表是"构造时下发一次、此后永不刷新"，而 `main_window._propagate_theme()` 一行都没碰 `chat_view` → 主题切换只换掉一半界面。收敛成 `ChatView.refresh_theme()`，构造与切换共用一个出口。
- **字号口径**（T2）：聊天区一律 **px**（QSS 的 `px` + `QFont.setPixelSize`），且**唯一来源** = 令牌 `font_sizes` × 用户缩放（`base/13`）。当前 `sans_font/mono_font` 把 px 当 pt 用，在 120 DPI 屏幕上被 ×1.667（比设计大 25%）；AI 气泡的字号来自 markdown HTML 的行内 `font-size:{base}px`，用户气泡来自 QSS 的 `13px` 常量 —— 两套来源必然分叉。
- **换皮**（T3/T4/T5/T7）：输入行工具组按 spec §4.1 顺序落地、发送键取角色色实心、聊天区底认领 `GlassScroll` 并限宽 760 居中、声波/思考/通话态去霓虹色。
- **键盘**（T6）：`Esc` 已有"收抽屉"语义，需补"朗读中优先中止朗读"；`Ctrl+1..4` 切角色为本轮新增。

**Tech Stack:** PyQt5 QSS · 离屏渲染（`QT_QPA_PLATFORM=offscreen`）· pytest

**设计源:** `docs/superpowers/specs/2026-09-10-ui-redesign-design.md` §4.1（输入行工具组顺序：`麦克风 · 通话 · 游戏模式 · 宠物 · ⋯(溢出) · 发送`；发送=点缀色实心）、§4.2（断点 800/1200；聊天居中 max-width 760）、§5（气泡/时间戳字号）、快捷键一节（`Ctrl+Enter` 发送 / `Esc` 关抽屉·中止朗读 / `Ctrl+1..4` 切角色）

**前置状态:** P3B 完成（提交 `3b4725b`，153 测试全绿）。契约 19 个见 `glass_decor.OBJECT_NAMES`。

**范围外（P4/P5 另写，见文末登记）:** 记忆视图换皮（含"中间层样式表截断"）、`settings_panel` 的两处缺陷（角色页死控件、`_add_form_row` 的框套框）、退出确认对话框半截皮、标题栏/角色头部旧主题取色、splash/toast/宠物、`#GlassDrawerSurface` 右缘线、`⋯` 菜单指示三角。

---

## ⚠️ 开场前必须记住的四条既有口径（都踩过，别重犯）

1. **中间层样式表截断**：Qt 取样式表的规则是"**最近的、身上有样式表的祖先**"，不是合并。谁身上挂了 `setStyleSheet`，**它整棵子树**的契约就都断了。P3B 为此删掉了消息行链上的 5 处内联样式表；本轮给聊天区加"居中包装层"时，**包装层不得带样式表**。
2. **`WA_StyledBackground`**：自定义 `QWidget` 子类不设它，QSS 的 `background` 根本不画。`apply_glass` 已统一处理，新写的容器控件若继承 `QWidget` 要确认被它覆盖到。
3. **断言像素前先 `grab()` 一帧**：否则 `mapTo` 给的是陈旧坐标，采样点会落偏（可能"假通过"）。
4. **门禁要量"实际"**：写完规则不等于画得出来。每条验收都必须落到**像素**或**变异测试**，不接受"字符串里有就算过"。

## 🔴 需要你拍板的四个点（默认按推荐执行，不否决就照此动工）

| # | 问题 | 推荐 |
|---|---|---|
| 1 | 聊天正文字号：跟随用户设置，还是钉死令牌值？ | **跟随**（`font_sizes.sub` × `base/13`）—— 用户设了 19 就该是 19，且 AI 侧本来就跟 |
| 2 | 时间戳字号 | `font_sizes.hint`(11) × `base/13`，**用 px**（当前是 16pt → 120 DPI 下 ≈26px） |
| 3 | 聊天区底：本轮换 `#GlassScroll` 还是留给 P4？ | **本轮换**（T1 本来就要动这条样式表的刷新路径，一次改到位，避免改两遍） |
| 4 | `Ctrl+P`：toggle（再按关掉）还是常开？ | **toggle** —— 与 `Ctrl+H`/`Ctrl+G` 同构；当前是"永远打开"，连按两次无反馈 |

---

## File Structure

- Modify: `src/gui/chat_view.py` — **主战场**：`refresh_theme()`、字号、输入行换皮、工具组、断点、键盘
- Modify: `src/gui/styles.py` — 新增 `px_font()` / `px_mono_font()` / `chat_font_px()`（px 口径的唯一出口）+ `DESIGN_BASE_PX` 基准常数归一；`get_input_area_style` ✅ 已删（P3C-3 后零调用者）；**`get_neon_button_style` 并未退场**（`persona_view.py` 三处仍在用）—— 计划原文把两者并列写"退场"是错的，已按事实更正
- Modify: `src/gui/glass_decor.py` — `glass_qss(t, scale=1.0)` 参数化（气泡字号随用户设置）；新增输入行契约
- Modify: `src/gui/design_tokens.py` — 新增纯函数 `scaled_px(px, base)`
- Modify: `src/gui/main_window.py` — `_propagate_theme` 调 `chat_view.refresh_theme()`；`Ctrl+1..4`；宠物开关
- Modify: `src/gui/chat_widgets.py` — `WaveformWidget` 渐变改令牌取色
- Modify: `tests/test_chat_glass.py` — 主题刷新 A/B、字号一致性、输入行像素门禁
- Modify: `tests/test_glass_decor.py` — 契约/scale 参数门禁
- Modify: `tests/test_layout_breakpoints.py` — 若消费方式改变接口则同步
- Create: `tests/test_chat_theme_switch.py` — 主题切换的整窗 A/B 门禁（用 `test_smoke_glass.main_window` 的同款沙箱）
- Create: `tests/test_no_shadowed_methods.py` — 全仓 AST 门禁：同一类里不得重定义同名方法（Task 0 的通用防线）
- Create: `scripts/preview_input_row.py` — 输入行三态预览（深/浅 × 宽/窄档）
- Modify: `模块清单.md`、spec §4.1/§4.2/§5（补落地口径）

---

### Task 0: 回车发送（死代码复活 + 防重定义门禁）✅ 已完成（提交 `a6cd84a`，批外热修）

> P3C 执行到这一步时**只做复核、不重写**：跑 `pytest tests/test_chat_glass.py tests/test_no_shadowed_methods.py -q` 确认仍绿，并确认 `grep -c "def eventFilter" src/gui/chat_view.py` == 1。

**落地记录（下面的四步已按此执行完）**
- `chat_view.py`：两份 `eventFilter` 合并为一份（`call_status_label` 点击 → 回车/小键盘回车/Ctrl+回车发送、Shift+回车放行换行），后半段那份删掉并留了指向注释。
- **合并时踩到的新坑（已修 + 已上门禁）**：合并后第二支会读 `self.input_field`，而过滤器**装在 `call_status_label` 上的时刻（`:115`）早于 `input_field` 创建（`:184`）** → 构造期到达该标签的 polish/paint 事件让过滤器抛 `AttributeError`，一次构造连撞数条（日志记成"未捕获的异常"）。修法是 `field = getattr(self, "input_field", None)` 后再比（**不是**防御性写法，是必需），并由 `test_event_filter_survives_construction_window` 钉住。
- 新增门禁：`tests/test_no_shadowed_methods.py`（全仓 AST 扫"同类重名方法"，含扫描器自检 + property setter 不误报两条）。**全仓扫过，`ChatView.eventFilter` 是唯一一处**，所以门禁修完即绿。
- 新增用例 8 条（3 条回车参数化 + 构造期 + 朗读中止 + 3 条门禁）；**全量 161 passed**。
- **变异核对**：把 `self._send()` 改成不调用的表达式 → 两条"应发送"用例变红（Shift 那条保持绿，符合预期）→ 还原后 `grep -n "self._send()"` 核对为 379 行 ✓。
- **待手测（我无法在离屏环境验证）**：中文输入法**候选框开着时按回车选词**会不会误发。Qt 在 Windows 上通常会把该按键交给 IME（过滤器根本收不到），但若实测会误发，就需要在过滤器里加"preedit 非空则不发送"的守卫 —— 请在日常输入里留意一次。

**Files:**
- Modify: `src/gui/chat_view.py:353-360` 与 `:1017-1024`（合并成**一个** `eventFilter`）
- Test: `tests/test_chat_glass.py`、`tests/test_no_shadowed_methods.py`（新建）

**背景（2026-09-12 实测）:** `ChatView` 里 `eventFilter` 定义了**两次** —— `:353`（回车发送）与 `:1017`（朗读中点击中止）。Python 后定义者覆盖前者，实际生效的是 `:1017` 那份（实测 `ChatView.eventFilter.__code__.co_firstlineno == 1017`）。后果：**回车只是插了个换行，永远发不出去**，而输入框 placeholder 还写着"Enter 发送, Shift+Enter 换行"。四态实测（沙箱里发真 `QKeyEvent`）：

| 动作 | 结果 |
|---|---|
| 回车 | 发出 **0** 条，输入框剩 `'\n测试一'` ← **只换行，不发送** |
| Shift+回车 | 发出 0 条（同上） |
| Ctrl+回车 | 发出 0 条（spec 要求发送） |
| 朗读中点状态标签 | 中止信号 1 次 ✓（活着的这份工作正常） |

引入时间：`git log -S"朗读中点击状态标签"` → 提交 `e48d3c4`（语音链路可靠性重构轮），**不是 P3A/P3B 引入**。

- [ ] **Step 1: 先写回归测试**（修复前必须是红的）

```python
@pytest.mark.parametrize("mods, 应发送, 应留字", [
    (Qt.NoModifier,      True,  False),   # 回车 = 发送并清空
    (Qt.ControlModifier, True,  False),   # Ctrl+回车 = 发送(spec)
    (Qt.ShiftModifier,   False, True),    # Shift+回车 = 换行
])
def test_enter_sends_message(chat, mods, 应发送, 应留字):
    """回车必须能发出去 —— 原先 eventFilter 被重定义覆盖, 回车只换行"""
```

- [ ] **Step 2: 合并成一个 `eventFilter`** —— 先判 `call_status_label` 的 `MouseButtonPress`，再判 `input_field` 的 `KeyPress`。回车/小键盘回车 → `_send()`（Shift 放行换行）；**两处行为一个都不能丢**（合并时最容易顺手删掉朗读中止那一支，Step 1 的第 4 条用例就是它的哨）。

- [ ] **Step 3: 防重定义门禁（这类 bug 的通用防线）** —— 新建 `tests/test_no_shadowed_methods.py`：AST 扫 `src/` 全部类，**同一个类里不得出现同名方法定义两次**。

**⚠️ 执行提示:** 这条是全仓级门禁，很可能立刻抓到别的既有重定义（`main_window.py` 1700+ 行、`settings_view.py` 774 行是重灾区）。抓到后**逐个判断**是"真死代码"还是"有意的平台/版本分支"，**不要一律删** —— 处理不了的记进文末 P4/P5 登记，别在本任务里顺手改。

- [ ] **Step 4: 变异核对** —— 把合并后的回车分支注释掉 → 用例必须变红；再往任一文件临时插一个重名方法 → 门禁必须变红；两处都要 **grep 核对后还原**（本机 `core.autocrlf=true`，"变异 + `git checkout --`"不是逐字节还原）。

---

### Task 1: 主题切换刷新（修用户实测的 bug）✅ 已完成（5 个提交）

> **提交链**：`20b852f`（`refresh_theme()` + 接线 + 门禁）→ `ab6ba2d`（启动路径补刷新）→ `a487411`（启动路径补齐标题栏/角色头部 + 门禁升级为期望色断言）→ `726ecc8`（收敛为唯一出口）→ `9d82079`（门禁三处加固 + `personaHeader` 样式单出口）。全量 **164 passed**。
>
> **设计口径（本轮定盘，后续沿用）**：主窗口自身的主题面刷新**唯一出口 = `MainWindow.apply_theme()`**（全局主题 + 主窗 QSS + 字号 + `chat_view.refresh_theme()` + `_refresh_theme_surfaces()`）；启动与切换都必经它。`_propagate_theme()`（订阅 `theme_changed`）只做附属面板/抽屉/Rail —— **别再往里加刷新调用**（`main_window.py` 原位置有"别再加回来"的指路注释）。
>
> **实施中挖出并一并修掉的两处**：
> 1. **启动路径同症**（规格审查的探针）：`init_ui()` 早于 `apply_theme()`，用户存过 `ui.theme="light"` 时重启后聊天区/输入行/发送键/标题栏/角色头部仍是深色，要手动切一次才修好。
> 2. `_style_input_box` 整体并入 `refresh_theme()` 后删除（唯一调用者）。`init_ui` 里 `thinking_row.setStyleSheet("background: transparent;")` **刻意豁免**（不在七处内、与主题无关；但它是"中间层挂样式表"，Task 7 动那三个控件前必须先删）。
>
> **门禁强度（逐行删除矩阵，每行单独删、跑整个主题用例文件，无一行全绿）**：
> ```
> C1 scroll / C2 input_container / C3 tool_menu_btn / C4 input_field /
> C5 char_count / C6 image_btn / C7 send_btn        -> 各杀 3 条(全部)
> H-titlebar 标题栏底 / H-headerbg 角色头部底        -> 各杀 2 条(切换+启动)
> H-name / H-desc / H-tagline 头部三处文字色        -> 各杀 2 条
> A-chat / A-surfaces = apply_theme 的两处刷新调用  -> 各杀 2 条
> ```
> 首轮门禁只钉住七处里的 **1** 处（采样点量到的是**层叠结果**而非目标控件：删滚动区样式后采样点落到同样随主题变的中央渐变），升级为"期望色断言 + `childAt` 顶层判定"后才全部杀红。
>
> **计划自身的三处订正（实施中推翻）**：① 计数统一为**七处**（Architecture 段原写"6 处"）；② grep 门禁要写明 `thinking_row` 是刻意豁免；③ **变异基线更新** —— "注释掉接线必须变红"在收敛为唯一出口后不再成立，正确基线是"删 `apply_theme()` 里的 `chat_view.refresh_theme()` / `_refresh_theme_surfaces()`"（各自杀 2 条）。
>
> **残余风险（登记）**：期望色来自**旧 `Theme` 对象** —— Task 3/5 把这七面迁到玻璃契约时这些等值断言会响亮地红（这正是它该有的行为，届时同步更新样式来源表）；按钮 hover 态（发送键/⋯键/图片键走另一组渐变）未纳入期望值，Task 3/4 动输入行时按同一口径补。
>
> **下面 Step 1–4 是原始任务书**（实际执行时按上述口径扩了：启动路径、七处计数、门禁升级）。



**Files:**
- Modify: `src/gui/chat_view.py`（新增 `refresh_theme()`；`__init__` 改调它）
- Modify: `src/gui/main_window.py:1413`（`_propagate_theme` 里加一行）
- Test: `tests/test_chat_theme_switch.py`（新建）

**背景（实测证据）:** 离屏沙箱里跑真主窗口、走真信号链切一次主题，像素如下：

| 位置 | 深色 | 切浅色后 | |
|---|---|---|---|
| 标题栏 / 图标栏 / 角色头部 | `#1c1230` / `#292042` | `#ede4ff` / `#f7f8fc` | ✅ |
| AI 气泡 | 深卡 | `#ffffff` | ✅（玻璃件跟随） |
| **聊天区底** | `#1a1035` | **`#1a1035`** | ❌ |
| **输入行** | `#221840` | **`#221840`** | ❌ |
| **发送键** | `#00d0e7` | **`#00d0e7`** | ❌ |

根因：`chat_view.py` 的 `:82`(scroll) `:143`(input_container) `:159`(tool_menu_btn) `:191`(char_count) `:202`(image_btn) `:223`(send_btn) `:281`(`_style_input_box`) 都是**构造时下发一次**；`main_window._propagate_theme()` 只覆盖 settings_panel / 标题栏 / centralWidget / 抽屉 / Rail / 角色头部，**没碰 chat_view**；`apply_theme()` 只重排消息（所以玻璃件跟得上，这几条跟不上）。

**往返是好的**（浅→深能完整回去），不是单向损坏。

- [ ] **Step 1: 写失败测试** `tests/test_chat_theme_switch.py`

用 `test_smoke_glass.py::main_window` 的同款沙箱（tmp `settings.json` + tmp `chats.db`，`_auto_start_wechat`/`_check_api_health`/`_update_realtime_info`/`_db_health_check` 四个 monkeypatch，`game_mode_enabled=False`，收尾停子定时器）。断言三条：

```python
def test_chat_area_follows_theme_switch(main_window):
    """切到浅色后, 聊天区底/输入行/发送键必须跟着变 —— 否则就是半截皮

    用户实测报告: 切'浅紫白天'后聊天区仍是深色 #1a1035, 白气泡贴在深底上。
    """
    # 采样点必须在 grab() 一帧之后再取
    dark_chat = _px(main_window, 600, 400)
    main_window.settings_panel._theme_combo.setCurrentIndex(1)   # 走真实信号链
    _pump(main_window)
    assert _px(main_window, 600, 400) != dark_chat, "聊天区底没跟随主题"
    assert _px(main_window, 600, 700) != dark_input, "输入行没跟随主题"
    assert _px(main_window, 1160, 690) != dark_send, "发送键没跟随主题"
```

- [ ] **Step 2: 实现 `ChatView.refresh_theme()`**

把上面 6 处 `setStyleSheet` 全部搬进 `refresh_theme(self)`，内部先取 `t = theme()`；`init_ui()` 末尾调一次 `self.refresh_theme()`。**注意 `:278` 的 `apply_glass(self.msg_container)` 不要并进来**（它有自己的令牌来源，且 `apply_theme()` 已重排消息覆盖气泡）。

- [ ] **Step 3: 接线** —— `main_window._propagate_theme()` 里加 `self.chat_view.refresh_theme()`（放在 `self._refresh_rail()` 附近，注释写明"chat_view 的样式表是构造期下发的，必须在切换时重发"）。

- [ ] **Step 4: 门禁**

```bash
python -m pytest tests/test_chat_theme_switch.py -q
python -m pytest tests/ -q          # 全量 153+ 不得回归
```

**变异测试（必须做）:** ① 注释掉 `_propagate_theme` 里那行 → 测试必须变红；② 把聊天区底的像素断言改成"和深色相同"→ 必须变红（防"断言写反了还全绿"）；③ **grep 核对**：`grep -n "setStyleSheet" src/gui/chat_view.py` 的输出里，构造期裸调用必须只剩 `refresh_theme` 内部那些。

---

### Task 2: 字号收口（一处来源 · px 不 pt）✅ 已完成（4 个提交）

> **提交链**：`85d267c`（主体：`scaled_px` + 三个 px 出口 + `glass_qss(t, scale=1.0)` + 气泡/时间戳改 px）→ `79b0a7d`（时间戳**恢复等宽家族** + 聊天区残留 pt 收口 + 结构门禁）→ `316dfab`（头像字形收口 + 门禁扩面/两向检查）→ `01ad71a`（门禁收窄声明 + `DESIGN_BASE_PX` 归一 + 出口名悬挂检查 + 四处 docstring）。全量 **169 passed**。
>
> **落地口径**：`design_tokens.scaled_px(px, base)`（纯 stdlib）+ `DESIGN_BASE_PX = 13`（**唯一基准常数**，8 处字面量已归一）+ `styles.chat_font_px()` / `px_font()` / `px_mono_font()`（一律 `setPixelSize`；家族跟随换皮前的选择 —— 气泡/头像=无衬线，时间戳/分隔线/里程碑/加载更多=等宽）。实际取值：
>
> | base | 正文（气泡） | 时间戳（hint 档） |
> |---|---|---|
> | 13（设计基准） | 13px | 11px |
> | 19（用户验收档） | 19px | 16px |
> | 12（app 默认） | 12px | 10px |
>
> **实测坐实的根因**：`mono_font(11)` 在 base=19 下 = 16pt → **120 DPI 下 26.7px** —— 正是用户截图里"时间戳比正文还大"的数。
>
> **五条实测结论（都写进了代码注释/门禁，别再重新发现）**：
> 1. **QSS 的 `font-size` 会在 polish 时覆写控件字体** → 字号断言必须**渲染前**读，只查 `grab()` 之后会被 QSS 悄悄盖住（变异②假绿）。
> 2. **Qt 的 HTML CSS `px` 与 `setPixelSize` 同单位**（同一 nowrap 片段 `idealWidth` 60.0 vs 60.0；pt 口径 96.0 ≈1.6×）→ 这就是 AI 气泡 `setFont` 也要改 px 的理由（量自然宽度的 span 不带 font-size、继承控件字体）。
> 3. **虚函数（`paintEvent` 等）里未捕获异常 → 进程静默 abort**（`0xC0000409`，stderr 全空、连 `faulthandler` 都拿不到 traceback）→ 所以"出口名悬挂"必须用**不渲染**的静态检查先拦（见下）。
> 4. 本机离屏 `_available_families() == set()`（家族数 0）→ 无衬线侧落兜底 `"sans-serif"`（不在表内），**无衬线方向的家族断言在本机不成立**（等宽侧能断言只因兜底项恰在表内）；今后要补这个方向，请照头像那条测试去断"出口函数被调用"。
> 5. `round()`（px 侧）与 `int()` 截断（pt 侧）同设计值会差 1px；`round()` 是银行家舍入（当前各档不落 `.5`）—— 见 M3 登记。
>
> **新增门禁**：`test_bubble_fonts_scale_from_one_source`（逐档三源同值）、`test_chat_text_fonts_are_px_from_one_source`、`test_chat_stream_chrome_fonts_are_px`、`test_avatar_glyph_uses_px_exit`（自绘字形挂钩出口调用）、**`test_no_unexempted_pt_fonts_in_chat_view_and_widgets`**（AST 扫调用形态 + `pt-ok:` 白名单 + 两向检查 + 豁免点计数）、**`tests/conftest.py` 的 session 级 autouse 悬挂检查**（凡被调用且名字含 `font` 的标识符必须在同模块内有绑定；`pytest.exit(returncode=1)` 单条报告，先于任何 Qt 用例执行）。
>
> **与任务书的出入（实施中修正）**：① Step 4 原写 `px_font(...)`，实际用 `px_mono_font(...)`（裁定 A：只改单位、不改观感）；② Step 3 之外还改了 **AI 气泡的 `setFont`** —— 必要性已由规格审查的独立探针证实（非镀金）；③ 门禁"断言墨迹高度"按改写口径执行（本机离屏无字体）。
>
> **登记（未做）**：M3（两把尺子的取整规则不同，T8 收口时对齐）、M7（里程碑图标与头像字形是**判断性设计值**，需真机目视；"字形 = 头像尺寸/4"作为设计意图记在此处 —— 测试注释是它此前唯一的出处）、`glass_qss(t, bubble_px=None)` 的签名建议（比 float `scale` 更"字面同源"，暂不动）、生产侧给自绘/定时器路径加 try/except 落 `crash.log`（excepthook 够不着虚函数异常）。
> **未覆盖面（已写进门禁的 `_KNOWN_GAPS`）**：`sw_decor.PixelLabel` 三处（思考中/`■ STOP`/通话状态）→ **Task 7**；`radial_menu.py:32` 的 `mono_font(16)`（⋯ 菜单）→ **Task 3**。



**Files:**
- Modify: `src/gui/design_tokens.py`（新增纯函数 `scaled_px`）
- Modify: `src/gui/styles.py`（新增 `px_font()` / `chat_font_px()`）
- Modify: `src/gui/glass_decor.py`（`glass_qss(t, scale=1.0)`）
- Modify: `src/gui/chat_view.py:637-650`（用户气泡宽度）、`:707`（时间戳字号）
- Test: `tests/test_chat_glass.py`、`tests/test_glass_decor.py`

**背景（实测）:** 同一个屏幕上三套尺子 —— 用户气泡 13px（QSS 常量）、AI 气泡 ≈24px（markdown HTML 的 `font-size:{base}px`，`markdown_renderer.py:238-240`）、时间戳 ≈26px（`chat_view.py:707` 的 `mono_font(11)`，而 `styles.py:251` 是 `QFont(name, actual_size)` —— **QFont 第二个参数是 pt**）。

再叠一层：本机 `logicalDotsPerInch = 120`（Windows 125%）而 `devicePixelRatio = 1.0` → 所有 **pt** 字号按 120/72 换算（×1.667 而非 ×1.333），比设计稿大 25%；QSS 的 **px** 不受影响。**"契约用 px + 旧代码用 pt"混用必然错位。**

- [ ] **Step 1: 纯函数 + 单一出口**

```python
# design_tokens.py —— 纯 stdlib, 可无 QApplication 测试
def scaled_px(px: int, base: int) -> int:
    """设计值 → 实际像素: 按用户字体设置相对默认 13 线性缩放, 下限 8。

    只做整数像素, 不走 pt —— 本机 120 DPI 下 pt 会被 ×1.667, 与 QSS 的 px 对不上。
    """
    return max(8, round(px * base / 13))

# styles.py
def chat_font_px(design_px: int = FONT_SIZES["sub"]) -> int:
    """聊天区字号唯一出口(px): 令牌值 × 用户缩放"""

def px_font(design_px: int) -> QFont:
    """返回**像素字号**的 QFont(不是 pt); 家族解析沿用 _available_families"""
```

**约定：聊天区内禁止再出现 `sans_font` / `mono_font`**（它们是 pt 口径，留给聊天区外的旧代码）。

- [ ] **Step 2: 气泡字号走同一个数** —— `glass_qss(t, scale=1.0)` 里两条气泡契约的 `font-size` 改为 `scaled_px(t['font_sizes']['sub'], round(13*scale))`；`apply_glass()` 计算 `scale = styles.get_base_font_size()/13` 传入。`markdown_renderer` 改为调 `chat_font_px()`（当前是 `get_base_font_size()`，数值相同但来源要收敛成一个）。

- [ ] **Step 3: 修气泡宽度** —— `chat_view.py:639` 的 `bubble.setFont(sans_font(13))` 改为 `px_font(...)`，使 `bubble.fontMetrics()`（:643）量到的就是真正会渲染的字号。当前量到的是 19pt → 固定宽度约 1.5 倍过量（实测：`你好` 26px 的字装在 101px 的气泡里；沙箱里复现为 88px vs 应有的 50px）。

- [ ] **Step 4: 时间戳改 px** —— `mono_font(FONT_SIZES["hint"])` → `px_font(FONT_SIZES["hint"])`。

- [ ] **Step 5: 门禁**（加进 `tests/test_chat_glass.py`）

```python
def test_bubble_and_timestamp_font_sizes_are_consistent(chat):
    """同一屏三个字号必须同源: AI 正文 == 用户正文, 时间戳明显更小

    这条是"用户气泡只有 AI 一半"那类缺陷的唯一防线 —— 两套来源(QSS 常量 vs
    markdown 行内 px)天然会分叉, 只能靠"渲染出来的墨高"对齐。
    """
    # 断言像素: 两个气泡正文的墨迹高度差 <= 1px; 时间戳墨高 < 正文墨高
```

**变异测试:** ① 把 `glass_qss` 的 scale 写死 1.0 → AI/用户字号一致性用例必须变红；② 把 `px_font` 改回 `setPointSize` → 必须变红（这正是本机 25% 偏大的成因）。

---

### Task 3: 输入行换皮（玻璃契约 + 角色色发送键）✅ 已完成（4 个提交）

> **提交链**：`346ca3e`（主体：三契约 + 容器契约 + 输入行内联样式全删 + 下发点进 `refresh_theme()` + `radial_menu` 取色迁令牌）→ `7356eae`（白名单逐项双射 + 两处理由校正 + ⋯/◇ hover 像素门禁）→ `84ae0cc`（径向菜单 `popup()` 按当前令牌重刷 + 删死函数 `get_input_area_style` + 三件套家族回等宽 + 六条顺手）→ `78b4b30`（`setWidthF` 修每帧异常 + **渲染级门禁** + 四处加固）→ `4dc5b27`（渲染门禁去 record 保留 + `paintEvent` 加 `try/finally: p.end()` + 钩子立论更正 + M11 改按令牌推导）。全量 **187 passed**。
>
> ⚠️ **门禁自身的坑（本轮踩到并修掉）**：那个渲染级门禁起初**证伪了自己的承诺** —— 变异态下全量 pytest 有 ~40% 概率 SIGSEGV 静默死（`exit=139` 无 summary）。机制：异常抛在 `p.end()` 之前 → `QPainter` 未收尾 → **`caplog` 保留的 LogRecord 经 `exc_info` → traceback → 帧**把它吊住 → 活过控件销毁 → GC 时打到已销毁的 paint device。修法两侧都做：门禁改用**不碰 `exc_info`** 的 `_ErrorSpy`（并 `caplog.clear()`），生产侧 `paintEvent` 加 `try/finally: p.end()`。修后变异 L **连跑 5 次**全是 `1 failed / 186 passed`、exit 1。**"断日志记录"的用例都可能踩这个坑，Task 7 加同类门禁时复用 `_ErrorSpy` 的形状。**
>
> **契约**：`OBJECT_NAMES` 19→22（`GlassIconBtn` / `GlassSendBtn` / `GlassInputHint`）、`CONTAINER_NAMES` 2→3（`inputContainer`）。发送键 = `primary` 实心 + `emphasis_text`（spec §4.1）；字数统计超限态走**动态属性选择器** `[over="true"]` → `error`（全仓第一处 `setProperty`，一举消掉"两个写入者 + 硬编码霓虹粉"）。
>
> **计划外但必需**：`main_window._update_persona_ui` 补一行 `chat_view.refresh_theme()` —— 输入行契约按"当时的令牌"烘，切角色不重发就停在旧角色色（实测：启动时角色已是普瑞赛斯、发送键却是构造期的银狼紫）。规格审查独立复现，判定为真缺陷。
>
> **挖出并修掉的既有缺陷**：① `radial_menu.py` 的 `pen.setWidth(1.5)`（PyQt5 的 `setWidth` 只收 int）**每帧抛 `TypeError`**（源自 `7752165`）→ 中心圆描边永远画不出来 + 展开动画期间每帧刷错误日志 + `grab()` 路径下可**静默 abort 进程**（裸进程 `exit=127` / pytest `exit=139`）。**这很可能就是日志里那几条"未捕获的异常"的来源**。② 附带发现：**搜索高亮自 P3B-4 起静默失效**（气泡不再有内联样式表 → `_show_search` 的 `replace` 成空操作）→ 见 P4 清单第 11 条。
>
> **新门禁**：输入行像素（发送键四角色 × 深浅、hover、子控件按 alpha 合成）、结构（输入行 `setStyleSheet` 计数 0 + AST 全文件）、家族（三件套 ∈ `MONO_FAMILIES`，另加 `⋯` 的**反向断言**）、字号、`neon-ok:` 白名单**逐项双射**（堵掉"换手"绕过）、径向菜单项跟随角色、**渲染级门禁**（popup + `processEvents` + 断言无 ERROR）、`item_qss` 纯函数断言、`set_persona_accent` **单一漏斗门禁**（AST 扫全 `src/`，只允许 `_update_persona_ui` 调用）。
>
> **口径落定**：① `refresh_theme()` 的**准入线** = 只允许 `apply_glass(玻璃根)` 与"非样式来源的可见状态重算"（当前唯一例子 `_update_char_count`）—— Task 5 把滚动区改成认领 `#GlassScroll` 时应走同一形状，别再添内联；② **被缓存且带样式的浮层必须在每次显示时按当前令牌重出**（径向菜单即此形状）；③ 口径纠正：`get_neon_button_style` **没有**退场（`persona_view.py` 三处仍在用），`get_input_area_style` 已删。
>
> **登记**：`⋯` 是否也统一成等宽（**观感变更**、非回归）→ T4/T8 设计决策；深色档发送键 hover 墨色对比 ≈2.98（银狼）—— 沿用先于本轮的主按钮配方，动它会牵动主按钮/Nav/Rail 选中态 → ~~P5 或独立设计决策~~ **[2026-09-15 注：此处原指向的 P5 不是这件事的落点，悬空，作废。实际落点是 spec `2026-09-10-ui-redesign-design.md` §8.2：口径拆成「3:1 只管**常态**」（两档 × 四角色，渲染级 + 算术级各一条门禁）与「hover **逐档登记 + 双向比对**」（`test_chat_glass.py::_SEND_HOVER_BELOW_3`），配方本身由 `test_send_button_hover_uses_the_primary_recipe` 逐像素钉住。]**；渲染级门禁扩到 `sw_decor`/`WaveformWidget` 等自绘件 → T7；**无致命钩子时某些用例的异常会 abort 整个 pytest**（`exit=139`、无 summary）—— 排查此类"静默死亡"时的已知现象。



> **开工前必读（Task 1/2 落地后的三处前置）**：
> 1. **玻璃样式怎么下发**：输入行现在没有任何 `apply_glass` 覆盖（样式是内联的）。换成契约后必须有下发点 —— 建议在 `ChatView.refresh_theme()` 里对输入行容器 `apply_glass(...)`，这样"构造 + 主题切换"仍共用 Task 1 建立的唯一出口；**别**再留内联样式表做兜底（那样两个来源会再次分叉）。
> 2. **会顶红的三处既有断言，必须同步更新（不是删）**：① `tests/test_chat_glass.py` 的 `_PT_ALLOWED_SITES` 白名单里那三件套（`char_count`/`image_btn`/`send_btn`）—— 换契约后它们不该再豁免，删掉豁免并让结构门禁保持两向检查通过；② `tests/test_chat_theme_switch.py` 的期望色**取自旧 `Theme`**，输入行那几面迁到令牌后必然变红 —— 改成从令牌推导（这正是它该有的行为）；③ 若有断言钉着 `get_input_area_style` / `get_neon_button_style` 的输出，一并迁。
> 3. **`radial_menu.py:32` 的 `mono_font(16)`**（⋯ 菜单）已登记给本任务 —— 它随工具组/菜单一起换（Task 4 也会碰这块，两者协调：菜单项文字归本任务的取色口径，工具组显隐归 Task 4）。


**Files:**
- Modify: `src/gui/chat_view.py:143-296`（input_container / tool_menu_btn / input_field / char_count / image_btn / send_btn）
- Modify: `src/gui/glass_decor.py`（新增契约）
- Test: `tests/test_chat_glass.py`、`tests/test_glass_decor.py`

**背景:** 输入行四处内联 QSS（`:159` `:202` `:223` `:281`）全部取旧 `Theme`；发送键是 `get_neon_button_style("primary")` = **霓虹青 `#00d0e7`**，是整屏唯一与角色无关的高饱和色。spec §4.1：**发送按钮 = 点缀色实心**。

- [ ] **Step 1: 新增契约** —— `GlassIconBtn`（输入行圆形工具键：⋯ / ◇ / 麦克风 / 通话 / 游戏 / 宠物）、`GlassSendBtn`（角色色实心 + `emphasis_text` 墨色）。`GlassInput` 复用给输入框（`QTextEdit` 也吃 `#GlassInput`，`:focus` 边框取角色色）。
- [ ] **Step 2: 顶掉内联样式** —— 四处 `setStyleSheet` 删掉，改 `setObjectName(...)`；**前提**是 T1 的 `refresh_theme()` 已落地（否则删了就不刷新了，两个 bug 叠一起）。
- [ ] **Step 3: 像素门禁** —— 发送键底 = 当前角色色（四角色各跑一遍，与 `resolved_tokens()['primary']` 比色，容差 ≤ 2/通道）；浅色档下发送键墨色对比度 ≥ 3.0（照 `test_primary_button_readable_in_light_mode` 的算法）。**[2026-09-15 注：只跑浅色档是当时的写法 —— 深色档常态因此从来没被看过。已由 spec §8.2 裁决扩成「两档 × 四角色」，门禁实名 `test_chat_glass.py::test_send_button_resting_ink_is_readable_in_both_themes` + 算术级 `test_glass_decor.py::test_send_button_resting_ink_readable_in_both_themes_token_arithmetic`。本条留作历史记录，口径以 spec 为准。]**
- [ ] **Step 4: 结构门禁（AST/正则）** —— `chat_view.py` 输入行区段内 `setStyleSheet` 计数为 0；全文件不得出现 `#00e5ff`/`#ff2d78`/`neon_` 取色。

---

### Task 4: 工具组按断点显示（消费 `visible_input_tools`）✅ 已完成（3 个提交）

> **提交链**：`2a56022`（feat 主体）→ `d73fd19`（docs 措辞）→ `563cc36`（docs 更正两处不实描述 + 修 `radial_menu` 过期注释；**零行为变化**）→ `4799669`（test 层副作用修复 + 四处加固 + 盲区变真门禁）。全量 **196 passed**。
>
> ⚠️ **任务 4 质量审查挖出的测试层副作用（已修）**：新加的 `:checked` 门禁直接调 `game_mode_button.setChecked(...)` → 触发**真实** `_on_game_mode_toggled` → `ChatManager.start_screen_monitoring()` → `init_screen_service()`，而 `chat` fixture 的 manager 是 `__new__` 造的、没有 `screen_service` → 每次全量多两条"未捕获的异常"（正是 P3C-3 追的那个签名）。修法 = fixture 里把两个屏幕监控手柄换 no-op。**⚠️ 别用 `manager.screen_service = None` "顺手修回来"** —— 那条路会让 `init_screen_service()` 趁 `None` 构造**真** `ScreenService` 并 `start_monitoring()`，等于在单元测试里对用户桌面每 5 秒截图 + OCR（`test_smoke_glass` 有一条断言存在的意义正是防这个）。
> **量它的正确口径**：`pytest -q | grep -c '^Traceback'` **修前修后都是 0**（pytest 会捕获通过用例的 stdout/stderr）—— 必须加 **`-s`** 才看得到那 2 条；真实日志 `logs/puresis.log` 的增量是另一个可用读数。别再用不带 `-s` 的命令得出"没有副作用"的结论。
>
> **落地**：六键按 spec §4.1 顺序进输入行（`chibi | 输入框 | 字数 | ◇ | 🎙 ☎ 🎮 🐾 ⋯ | ↑`）—— mic/call/game **复用**原三只游离控件（原先不挂在任何布局里）、新增 `pet_btn`，四只都认领 `GlassIconBtn`（**该契约 `:checked` 分支的第一个生产者**）；`⋯` 收成溢出菜单（只剩 搜索消息 / 微信连接，`popup()` 重刷入口保留）；`_relayout_tools(mode)` 只 `setVisible`、只在跨档时动手；宠物开关 `chat_view.pet_toggled` → `main_window._handle_pet_toggle` → `pet_overlay.setVisible`（含启动态与浮层可见性一致）；`main_window.resizeEvent` 转达档位；`Ctrl+G` 落点保持 + AST 门禁。
>
> **家族定盘（一次性）**：行内**所有**字形键（含 `⋯`）统一等宽 `px_mono_font(sub)` —— 解掉 P3C-3 登记的"`⋯` 是 app 默认无衬线、是行内唯一例外"。
>
> **两处判断的结论**：① **窄档不隐藏 `◇`/字数统计** —— spec §4.2 的"只留"主语是 §4.1 定义的工具组六键（`_ALL_TOOLS` 就是它的落地），且 §4.1 的 ASCII 速写图里本就没有 `◇`/字数；规格审查认可此判断（收掉它们还得在纯函数之外另立一套显隐规则）。② **窄档照字面隐藏 `⋯`**（`_NARROW_TOOLS` 不含 `more`）—— 这是"照字面执行已获批准的纯函数（P3A-1 起被门禁逐字钉住）"，但它与 spec §4.2 那句"收进 ⋯"**确有冲突**（收东西的容器不能在收的过程中消失）→ 见登记 ②。
>
> **新知识：`setVisible` 也会烘样式（本轮踩到并修掉）** —— `setVisible` 触发 `ensurePolished`，而 QSS 样式在**首次 polish 那一刻**烘下；而 ChatView 构造期令牌层还停在 light（`settings_panel` 构造会翻转模式、`apply_theme()` 之后才归位）→ **构造期被拨过的键把浅色样式带进深色档**（实测五只键画成 `#ffffff` 底 + 浅色墨，4 条既有主题门禁红）。修法 = **跳过"已是目标状态"的键**（去因）。同类的 `unpolish/polish` 三行在 `_relayout_tools` 的位置**无效**（那里跑在 `apply_theme()` 之前），放进 `refresh_theme()` 那种"切换之后"的位置才生效 ⇒ 属治标，故删除。
> **不变量**：**首次 `_relayout_tools` 不得需要把某只键显示出来**（今天恒成立：六键初始都可见，首调最多只会隐藏）—— `skip` 恰好保证它。
>
> **新门禁（8 条）**：三档可见集合（字面表 **与** 纯函数双向）、摆放顺序、同档空转、不重建控件/开关态存活、窄档保留未治理件、`refresh_theme()` 不得复活隐藏键、`:checked` 像素证据、溢出菜单项集 + 重刷入口、`pet_toggled`、`Ctrl+G` 落点（AST）、真主窗口 `resize → 转达 → 三档` + 宠物键真开合浮层。
>
> **登记**：① 窄档下 `Ctrl+G` 会拨到**看不见的** `game` 键（状态变了、界面无反馈）；② **窄档 `⋯` 与 spec §4.2 的冲突**要上层定案（收口点建议：把微信/搜索收进**图标栏那只 `⋯`**（现装"数据仪表盘 + 新建会话"），比"窄档保留 `⋯`"更贴 §4.1 的"⋯ 收纳低频入口"）；③ **窄档在交付形态下不可达**（`setMinimumSize(900, 600)` > 800 → `<800` 永不触发，属"纯函数前瞻"；收口时把这条事实补进 spec §4.2，否则读者会以为窄档是活行为）；④ 宠物键状态与桌宠**右键"隐藏"**脱钩（那条路径直连 `hide()`）→ P4/P5；⑤ 实现者按"假门禁不留"口径删掉了一条从未变红的"早可见"烟测 —— 该场景作为显式盲区记在此处。



**Files:**
- Modify: `src/gui/chat_view.py`（`_show_tool_menu` 区段 + 新增 `_relayout_tools(mode)`）
- Modify: `src/gui/main_window.py`（resizeEvent 取宽度 → 问档位 → 转达）
- Test: `tests/test_chat_glass.py`

**背景:** spec §4.1 固定顺序 `麦克风 · 通话 · 游戏模式 · 宠物 · ⋯(溢出) · 发送`；§4.2 `<800px` 时工具组收进 ⋯，只留 `麦克风 + 发送`。`layout_breakpoints.visible_input_tools(mode)` 已写好（`_ALL_TOOLS` / `_NARROW_TOOLS`）但**零生产消费者**。当前真实形态是：行内只有 `⋯ / ◇(图片) / ↑(发送)`，工具藏在 `RadialMenu`（`:303`：语音/通话/游戏/搜索/微信）。

- [ ] **Step 1: 把工具做成行内按钮** —— 复用已有的可勾选按钮（`voice_btn`→mic、`call_btn`→call、`game_mode_button`→game、新增 `pet_btn`→pet），按 `visible_input_tools(mode)` 顺序摆进输入行；`⋯` 保留为溢出菜单（装 `wechat`、`搜索`）。**宠物开关要在 `main_window` 新增**（当前 `pet_overlay` 只 `show()`，没有 toggle）。
- [ ] **Step 2: `_relayout_tools(mode)`** 只做显隐（不重建控件），并在 widht 跨档时才执行（避免每次 resize 都重排）。
- [ ] **Step 3: 门禁** —— `layout_mode` 三档各断言一次可见工具集合；**变异测试**：把 `visible_input_tools` 的窄档改回全量 → 必须变红。
- [ ] **Step 4: 既有快捷键对齐** —— `Ctrl+G` 目前直接 `chat_view.game_mode_button.toggle()`；若按钮换了容器，这条要同步（顺手加断言，防 `AttributeError` 静默）。

---

### Task 5: 聊天区底 + 限宽 760（消费 `CHAT_MAX_WIDTH`）✅ 已完成（3 个提交）

> **提交链**：`113bc0d`（feat 主体）→ `ee0c463`（docs 跟改 `main_window` 过期注释）→ `55b9822`（docs 四处"零内联"口径改准 + autofill 注释按实测重写 + **修预览脚本的视口假定**）。全量 **200 passed**，`-q -s | grep -c '^Traceback'` = 0。
>
> **落地**：`scroll` 认领 `#GlassScroll`（构造期与 `refresh_theme()` 里的滚动区内联样式表**整条移除**，不留兜底）；**玻璃根上移到 ChatView**（`apply_glass(self)`，写在 `refresh_theme()` 里）—— 滚动区与消息区是**两兄弟分支**，`msg_container` 的契约到不了滚动区；`scroll` 与 `msg_container` 之间插居中包装层 `msg_wrap`（**零样式表、零 objectName**），`msg_container.setMaximumWidth(CHAT_MAX_WIDTH)`。实测量：1600→列恰好 760（左右 420:420）、900→760（左右 70:70）、760→760、600→600。
>
> **两个实测坑（都写进注释）**：
> 1. **居中包装层的 stretch 因子是承重的** —— `addStretch()+addWidget(列)+addStretch()` 时列只拿 sizeHint（空消息流 = 40px，限宽形同虚设）；列给因子 1 才对（1/1/1 是三等分，也错；因子 ≥2 被 `maximumWidth` 封顶）。
> 2. **`QScrollArea.setWidget()` 会给被滚动的 widget 打开 `autoFillBackground`** → 零样式表的包装层按**调色板 Window 色**整块填（`#efefef`，与深浅档无关）—— 这是 P3A-5 那条机制的**第三个现场**（视口 → 滚动区 widget）。显式 `setAutoFillBackground(False)`。注意：**只在裸 ChatView 量得到**（真主窗口里包装层继承的 `Window` 画刷 alpha=0 ⇒ autoFill 是空操作），保留该行是因为"纯几何层不该赌环境调色板恰好透明"。
>
> **白板门禁的方法学（重要，别再退回旧写法）**：`grab()` **会先铺一遍调色板 Window 色** ⇒ 在裸视图里"采样 ≠ `#efefef`"**恒真**、零区分度。正确做法是 `render(DrawChildren)` 渲进**预填标记色**的 QImage，再断"标记色必须原样保留"（删掉 `#GlassScroll` 认领 → 立刻变 `#efefef`，门禁红）。
>
> **修掉的一条活代码缺陷（本轮造成、本轮修）**：`scripts/preview_chat.py` 的 `content.render(p)` 用**默认 flags** → 先把整图按调色板 Window 色铺一遍 → **预览图一直是白板**（修前深色档 91.4% 面积亮底、AI 气泡面 `#f0f0f0`；修后 1.1% / `#292042`，时间戳对比 2.70→5.84）。根因：P3C-5 之前消息列**就是**滚动区的 widget（继承到 alpha=0 画刷 ⇒ 铺了也看不见），改成挂在包装层下后同一行把深色图铺成亮底。修法 = `flags=QWidget.DrawChildren` + 底色按中央渐变两端色铺。
>
> **登记**：
> ① **浅色档时间戳对比度跌破 3.0（2.704）** —— 时间戳直接坐在聊天区底上，而那底现在是**主窗口中央渐变**（仍取自旧 `Theme`：`#ede4ff → #e2d8f6`）；而**令牌层**的浅色渐变是 `#f2f4f9 → #e9ecf5`，`text_hint` 对它 **3.125** ✅。即**令牌层的对比度门禁是绿的，屏幕上画的却是旧色板的渐变** —— 这是"两套色板并存"的直接后果，正解是 **P5 把主窗口渐变也换成令牌层**（不是调 `text_hint` 把数字压过去）。
> ② 认领 `#GlassScroll` **顺带换了滚动条配方**（旧 4px/圆角2/min-height 30/`:hover→primary` → 新 8px/圆角4/min-height 24、**hover 高亮规则消失**）—— 评估是否需要在 Task 8 或 P4 补回 hover 反馈。
> ③ `get_scrollable_style()` 现**零消费者**（`persona_view.py:17` 只剩悬空 import、`scripts/preview_chat.py:26` 是过期注释）→ P5 一并删。
> ④ `模块清单.md` 的 bg_grid/scanline 记账 + 那句已失效的"仍未换皮：聊天区底/输入行仍走旧 `Theme`"（现在**是假的**）→ Task 8。
> ⑤ **质量审查的加强版（已按它的建议归位）**：
>   - ① 的可见区间是渐变的 **frac≈0.16–0.9**（`centralWidget` 的 `stop:0` 在标题栏之上）⇒ 浅色档**几乎整片**都在 3.0 之下（读数 2.75–2.98），不只是最暗端。**P5 迁移渐变后最坏也只有 3.125（只高于线 4%）** ⇒ "再低 8 个百分点怎么办"（微调浅色 `text_hint`，或给时间戳一个底色/气泡而不是直接坐在裸底上）这条**残余决策写进 spec §5**，别留给实现者猜。
>   - ② 的正确修法是给**契约**加一条规则：`#GlassScroll QScrollBar::handle:vertical:hover { background: {p}; }` —— 一次把六个认领方的 hover 反馈都补回来；**别只给聊天区的滚动条打补丁**（那正是本阶段在消灭的"两个来源"）。归 Task 8/P4。
>   - **M2**：`tests/test_chat_theme_switch.py` 里两处还写着聊天区代理是"那片平底（`bg_gradient_start`，它本身是纯色）"，现在是渐变 ⇒ 理由已过期（`tol` 公式仍成立且更保守）→ Task 8 一并改。
>   - **M3**：`src/gui/bg_grid.py:37` 的六边形底纹是硬编码霓虹青 `QColor(0,229,255,5)`，而**它的可见性是本轮才出现的**（旧皮肤是不透明视口，把它盖住了）—— 它不在 Task 7 的霓虹门禁扫描面（只扫 `chat_view.py`）内 ⇒ 记进 Task 7/P5 范围（"底纹的色调也是霓虹遗产，且现在看得见"）。
>   - **M4**：`scripts/preview_chat.py` 的 docstring 声称"限宽 760 之后列与视口同宽（折行一致）"**不成立**：视口实测 **752**（8px 滚动条）而真实应用是封顶的 **760** ⇒ 永久 8px 折行差，与本脚本"跨场景比像素"的用途相悖 → Task 8 修。
>   - **M1**：`apply_glass(self)`（ChatView 根）实际只有 `#GlassScroll` 一条规则可达，其余 ~10KB 契约在该支永远用不上（每次主题切换还要重解析/重 polish）⇒ 在注释里点明"本份契约在本支只被 `#GlassScroll` 消费"，或将来抽一份 scope 化的滚动区专用表。**M5**：`msg_container` 只有 max-width 没有 min，极小宽度下内容会把列顶出视口（今天 `setMinimumSize(900,600)` 使其不可达，与 Task 4 登记③ 同一处境）—— 两者都归 Task 8 的文档轮。



**Files:**
- Modify: `src/gui/chat_view.py`（`:82` 滚动区 + 消息区包装）
- Test: `tests/test_chat_glass.py`

**背景:** spec §4.2「聊天居中 max-width 760」。`CHAT_MAX_WIDTH` 已定义、**零消费者**。P3B 的注释（`chat_view.py` 末尾）明确写过：滚动区一旦认领 `#GlassScroll`（底 transparent），聊天区底色就改为"透出主窗口渐变"，当时判给 P4；现在按决策 3 在本轮做（T1 本来就在改这条样式表）。

- [ ] **Step 1:** `self.scroll.setObjectName("GlassScroll")` 且**删掉** `:82` 的 `setStyleSheet(get_scrollable_style())` —— 滚动区自己带样式表会把整棵子树的契约截断（口径 1）。
- [ ] **Step 2:** 在 scroll 与 `msg_container` 之间插入**居中包装层**（`QWidget` + `QHBoxLayout` + 两侧 stretch），`msg_container.setMaximumWidth(CHAT_MAX_WIDTH)`。**包装层不得带任何样式表**；`apply_glass` 的目标仍是 `msg_container`。
- [ ] **Step 3: 门禁** —— ① 像素：视口不得是调色板 Window 色 `#efefef` 白板（P3A-5 同款机制，深色档正文对比度 1.04:1 那次）；② 结构：宽 1600 时 `msg_container.width() == 760`，宽 900 时 ≤ 760 且居中（两侧留白差 ≤ 2px）。
- [ ] **Step 4: 背景底纹的归属** —— `bg_grid`(六边形) / `scanline` 是否保留，属 P5（"停掉扫描线/网格默认渲染"）；本轮**不动**，但要在 `模块清单.md` 里点明它们还在画。

---

### Task 6: 键盘（`Ctrl+1..4` 切角色 / `Esc` 中止朗读 / `Ctrl+Enter` 门禁 / `Ctrl+P` 定案）✅ 已完成（3 个提交）

> **提交链**：`eddbeec`（实现 + 7 门禁）→ `6bdfb5b`（补一条共存断言）→ `96179a7`（面板补 `Ctrl+Enter` + **两条交叉门禁** + 四处措辞改准）→ `8e58b6b`（交叉门禁改准覆盖口径 + 幽灵条目护栏 + 补决定性命中理由）。全量 **209 passed**，`-q -s | grep -c '^Traceback'` = 0。（注：提交标题里出现了两个 `P3C-6b`，历史不改写，记作 6b/6c。）
>
> **`Esc` 两态之争 —— 已定案：保留现行为**（质量审查**独立推翻**了规格审查的建议，理由是本仓的几何事实）：抽屉的遮罩是 `(轨道右缘, 0, 剩余宽, 全高)` 且 `open()` 里 `raise_()` 过 ⇒ **它盖住输入行与 `call_status_label`**，那个状态下"鼠标点状态标签停朗读"本就被物理挡住。若改成"先收浮层"，**朗读中 + 抽屉开时没有任何一次按键/点击能停音频**；而现行为下抽屉还有三条退路（`Ctrl+P` / 点遮罩 / 再按一次 Esc）。这条理由已写进 `_on_esc` 的 docstring（原先只写了"信号顺序不可靠"，那是另一个论点）。
>
> **两条交叉门禁的覆盖口径已改准**（质量审查指出"宣称大于实际"）：① Enter 家族的扫描作用域从"整个 `chat_view.py`"收到 **`ChatView.eventFilter` 的方法子树**（原先三条共用 `Key_Return` ⇒ 退化成"文件里出现过该键名"，删掉 Ctrl+Enter 分支仍绿）；② `Ctrl+1..4` 四条令牌**全核**（原先只核 `Key_1`）；③ 沙箱发现的轴从"谁写了那个循环形状"换成 **"谁构造了 `MainWindow()`"**（那才是沙箱的定义；今天恰好 3 个文件，第 4 份一出生就被管）；④ `_PANEL_GHOSTS` 从"一行就能闭嘴"改成**逐条带理由 + 计数断言**（故意的摩擦）。门禁自己的边界也已自曝：不核修饰键分支语义、按名不认别名。
>
> **一条可复用的测试事实（本轮实测，别再重新发现）**：`QTest.keyClick` 的送达门槛在本机离屏下是 **`isVisible()`**，**不是** `isActiveWindow()` —— 用例中途弹 Toast 会让 `QApplication.activeWindow()` 变成那只 `ToastWidget`（真机不会：Toast 带 `WA_ShowWithoutActivating`），但按键照样送达；而 `hide()` 之后按键真的不到。`_press` 的前置断言据此写成 `assert win.isVisible()`（写成 `isActiveWindow()` 会假红）。


>
> **落地**：`Esc` = **状态判据的显式两态**（`CallState.SPEAKING` → `speak_stop_requested.emit()`；否则 `_on_nav_chat`）；`Ctrl+1..4` → `_switch_persona_by_index`（顺序**现取** `persona_manager.get_all_personas()`、不硬编码；越界早退；落点复用 `_on_persona_card_clicked` → **`_update_persona_ui` 唯一漏斗**，运行时实测恰好 1 次）；`Ctrl+P` → `_toggle_persona_drawer`（开着走 `_on_nav_chat`、关着走 `_on_nav_persona`）；`Ctrl+K` 面板同步（含 `Ctrl+Enter`）。
> **两处判断的实测结论**：① `Ctrl+P`（摆出列表）与 `Ctrl+1..4`（直接换人）**语义正交**，无需互斥；抽屉开着切人时抽屉保持打开、**卡片高亮也跟着走**（机制：`_update_persona_ui` 尾部重开还开着的那只）。② **连按以最后一次为准**：第二次按下重入 `_animate_persona_transition`，`setGraphicsEffect` 换目标 + `_persona_fade_*` 重绑 ⇒ 第一对动画失去引用、`finished` 不触发；终态 session/label/令牌层三者一致、`graphicsEffect() is None`。
>
> **新门禁（9 条）**：`Ctrl+1..4` 逐位（断言淡出期未落库 + 令牌层跟随）、越界空操作、抽屉开着切人不关抽屉、`Esc` 三态、`Ctrl+P` 开→关→再开、连按取最后一次、`Ctrl+K` 面板列新键，**外加两条交叉门禁**：
> - `test_shortcut_panel_entries_are_backed_by_an_implementation` —— 面板每条键必须在**实现处**（`QShortcut` 键位实参 / 事件过滤器）找得到；未分类的键直接红；已知幽灵条目（`Caps Lock` 按住说话，**全仓查无实现**）显式登记在 `_PANEL_GHOSTS`。**这条当场逮到本实现自己一处**：`Ctrl+1..4` 原先是 `for` 循环、键名藏在 `enumerate` 元组里，AST 扫不到 → 改成四条显式注册（顺带免了 lambda 捕获循环变量）。
> - `test_sandbox_patches_every_delayed_callback` —— 自动发现所有含该 patch 形状的测试文件（三份，将来第 4 份也覆盖），其回调集合必须等于 `MainWindow` 里 `QTimer.singleShot(ms, self.<方法>)` 的 AST 集合。红线口径 = "**新增第 5 个不算错，但三份必须同时补**"（把 P4 登记项 7 的人工红线上成了机器门禁）。
>
> **登记**：
> ① **`Esc` 两态的不一致（待用户拍板）** —— 计划 Step 1 的字面读法是"朗读中优先中止朗读"，但它使**同语义的两条入口行为相反**（点遮罩收抽屉 / 朗读中按 Esc 只中止朗读、不收抽屉），且不可逆动作压过了可逆动作。规格审查给出两个备选：**(首选) 有浮层开着就先收、否则再中止朗读**；或"两件都做"（实测 `_on_nav_chat` 的副作用插进中止动作无害）。改它要同步改 `test_esc_...` 的名字与第二条断言。**保留现行为，等用户定。**
> ② `Caps Lock` 幽灵条目（面板写了、全仓无实现）→ 已在门禁里登记；若要真做 push-to-talk 是独立功能。
> ③ `_switch_persona_by_index` 只挡上界（`index=-1` 会负索引绕尾）；键盘表只喂 0..3 故不可达。
> ④ 漏斗门禁只认**直接调用**形态（别名/`getattr` 盲区，门禁 docstring 已自曝）。
> ⑤ **第 3 份主窗口沙箱 fixture**（`tests/test_chat_glass.py` 新段）：规格审查建议**接受**（搬进 smoke 是本仓明文否决的反模式；现在抽共享模块时机不对，且 T7 马上要动 `chat_view/chat_widgets`）。它已与另两份**分叉**（多 `show/setActiveWindow`、令牌层归位、Toast 清账、无 `resolved_tokens` 探针）⇒ P4 登记项 7 抽取时必须把这四点一并保住。



**Files:**
- Modify: `src/gui/main_window.py:243-263`（快捷键表）、`chat_view.py:353`（Enter 分支）
- Test: `tests/test_chat_glass.py`（键位） + 一条主窗口级断言

**背景:** `Esc` 已接"收抽屉"（`main_window.py:263`），**未接**"中止朗读"（现在只能鼠标点 `call_status_label`，`chat_view.py:1017`）；`Ctrl+1..4` **完全不存在**。回车发送那条死代码由 **Task 0** 单独修（它的根因是"重定义覆盖"，不属于本任务的键位扩充）。

- [ ] **Step 1:** `Esc` 语义升级：朗读中优先 `speak_stop_requested.emit()`，否则沿用 `_on_nav_chat`。**必须写成显式分支**，别靠信号顺序碰运气。
- [ ] **Step 2:** `Ctrl+1..4` → 切第 1..4 个角色（顺序以 `PersonaManager` 的列表为准，**不许硬编码角色名**）。切角色已有路径 `set_persona_accent` + 抽屉重建，直接复用。
- [ ] **Step 3:** `Ctrl+P` 改 toggle（决策 4）。
- [ ] **Step 4: 门禁** —— 每条快捷键一条断言（含"`Ctrl+Enter` 发送后输入框清空"）；`Esc` 的三态（朗读中 / 抽屉开 / 都没有）各一条。

---

### Task 7: 声波/思考/通话态去霓虹色 ✅ 已完成（4 个提交）

> **提交链**：`6eab904`（实现）→ `6261009`（8 条门禁）→ `9143a48`（行号引用改准）→ `e375e14`（收口：`try/finally` + 门禁改断像素 + 删不可达 API + **口径改准与判别门禁**）→ `95e8f7c`（质量审查四条：旧因果措辞收尾 + 新契约子规则门禁 + 像素断言容差 + 七条顺手）。全量 **219 passed**，`-q -s | grep -c '^Traceback'` = 0。
>
> **质量审查四条的落地要点**：① 被推翻的旧因果**仍躺在本轮重写过的文件里**（`test_chat_glass.py` 与 `chat_view.py` 各一处）—— 已在原处改成 refutation 措辞（"旧措辞…是反的，P3C-7e 改准"），并把 **Task 8 的清扫范围从"未碰文件"扩成"未碰文件 + 碰过文件里本轮漏改的同类措辞"**；② 三条新契约的 5 条子规则补进 `test_required_subrules_present`（删 `:pressed` 实测变红）；③ 底纹像素断言从"逐字节相等"改 **±1 容差**（点阵圆心落在像素角上、覆盖率实测 236/255 ⇒ 余量只有 ~2.5%）；④ 判别表**补第八行**"中间层只声明 `padding`（不碰 `color`）"⇒ 契约赢（这是"只压它声明了的属性"这半句的闭环）。`PixelButton.ink()` → 读 `palette().color(ButtonText)`（与描边同源）+ 新门禁"光晕用调色板墨色"。波形门禁补**末柱**取样（原先只采第 0 根 ⇒ `bubble_me_stops[1]` 写死也能全绿）。`test_all_contract_names_present` 反向检查**改剥注释**（松绑后塞私增 `#GlassBogus` 仍红）。
>
> **登记补**：`GlowCard`/`GlowBorderWidget` **也是零调用者**（除 `PixelDivider`/`NeonCorner` 外的另两个，P5 死代码清单要补上）；`95e8f7c` 的提交前缀用了 `docs(ui):` 但内容是代码 + 测试（历史不改写，记一笔）；判别门禁用 `QPalette.WindowText` 属间接观测（Qt 若改调色板映射会假红）—— 价值远大于风险，保留，但**别当"像素证据"引用**。
>
> **两种形状（按控件能不能自绘分派）**：① **真自绘件 paint 时读 `resolved_tokens()`**（下一帧就跟随，无刷新钩子）—— `WaveformWidget` 渐变 → `bubble_me_stops` 两端逐柱过渡；`NeonRing` 弧 → `emphasis_stops`、跟踪环 → `text_hint`@α50；`BackgroundGrid` → `tint_color()` 单出口（primary@α5，**保持观感权重只换色相**，理由是不另立第二套配色真相源）。② **QSS 型控件认领契约**（`#GlassCallStatus`/`#GlassThinkingLabel`/`#GlassStopBtn`）—— 理由：自绘件的色只能靠内联样式表，而控件自己挂样式表会**就近覆盖**契约；走契约则 `refresh_theme()` 里**一行都不用加**。因此**删掉了 `thinking_row` 的中间层样式表**（登记项 9 的前置）。`PixelLabel`/`PixelButton` 字号改 px 出口（`_KNOWN_GAPS` 的 sw_decor **文件级**登记保留是对的 —— `NeonBadge` 仍是 pt 且在聊天区外）。
>
> ## 🔴 重大口径更正：「中间层样式表截断」→「**就近级联覆盖**」
>
> P2 时期写下的"中间层一旦自带样式表，祖先的契约规则整棵子树都到不了"**因果是错的**。Task 7 规格审查用合成控件树 + 读 Qt 5.15.2 `qstylesheetstyle.cpp` 判定：
> 1. `styleRules(obj)` 沿 `parentObject()` **把所有祖先的样式表合并进来**，**与本层有没有样式表无关**；② 合并时按位置赋 `depth` ⇒ **越近的祖先优先级越高，且先于选择器特异度**；③ **裸声明式样式表**（无选择器的 `background: transparent;`）会被解析成 **`* { … }`** ⇒ 匹配整棵子树。
>
> ⇒ **正确口径：中间层的样式表不是截断，是就近级联覆盖** —— 它**声明了的属性**且**选择器匹配到子孙**的，以更高优先级压过契约；**没声明的属性照常从契约来**。这解释了本项目此前全部观察：**为什么恰好 `background: transparent` 出事、而 `padding: 2px` 不出事**。
>
> **判别门禁（已落地，七场景两向）**：`tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_not_truncation` —— 中间层无样式表 / 裸声明 / `QPushButton{…}`（不匹配）/ `QWidget#unrelated{…}`（不匹配）/ `QWidget#mid{…}`（只匹配自己）⇒ **契约赢**；`QWidget{…}`（类型选择器匹配子孙）/ `#CascadeTarget{…}`（ID 匹配子孙）⇒ **中间层赢**；另有背景条证 `background: transparent` 会压透契约底。
>
> **三条推论**：① 纪律"链上不许有中间层样式表"**结果上仍然对**（对裸声明式表而言），但**理由是错的、代价被高估**；真正的危险判据 = **"中间层声明了契约也声明的属性，且选择器匹配到认领控件"**。② **"color 能穿过中间层"是脆的，不能引用** —— 那只是那行没声明 `color`；**它只要写一个 `color` 就赢**（第 7 行即反证）。③ 中间层样式表**真会**打破契约的 `:hover`/`:pressed`（实测：`thinking_row` 那行让 STOP 键 `:pressed` 底从实心 `#6f7bff` 变 `#000000`）—— 这条今天只由结构链断言兜，**没有专门门禁**。
> 受影响的注释已改准（`chat_view.py` 六处、`glass_decor.py` 的长注释与 P3C-7 契约段、`sw_decor.py` 两处 docstring、测试四处）；**未碰文件里的旧措辞清扫归 Task 8**。记忆层也已更正（`qt-qss-intermediate-truncation` 重写为真机制 + 判别表）。
>
> **两处实测陷阱（已修）**：① 深色档的 `border/border_soft/scrollbar_*` 是**只给 QSS 的 `rgba(...)` 串**，`QColor("rgba(...)")` **解析失败且不报错** → 喂 `QPen` 静默画黑（跟踪环整圈 33 个 `#000000`）。② "抓帧不得有纯黑"这类断言**会误伤合法透明底**（控件没有底时 grab 画布本身就是黑的）→ 改成"取色出口 + 像素合成期望"两条一起断。
>
> **收口轮的四条**：`try/finally: p.end()` 补齐（`WaveformWidget`/`NeonRing`/`BackgroundGrid` + `PixelButton`；注入异常后连跑 **5/5 都是"报红且进程活着"**，此前 2/3 概率 `exit=139` 静默死）；两条门禁从"只断取色出口"升级为**也断像素**（原先两条绕过实测全绿：绘制层回霓虹 / 绕开 `track_color()`）；删掉本次新引入的**不可达 `color` API**（`color` 形参 + 两分支 + `PixelLabel._color` + `BackgroundGrid._color`/`set_tint`/`set_color`，`ink()` 收敛）；`#GlassStopBtn` 的注释改成**逐条如实**（色 目的 · 圆角 6→9px 令牌归位 · `letter-spacing` —— **Qt 的 QSS 根本不支持它，新旧两处都是空转** · hover 底旧 5.9%→新 25%/10% **更亮**、原"同档"说法是错的 · pressed 旧 12% 纱→新**实心 primary**，差异最明显）。
>
> **登记**：① 三条契约规则进了全 App 契约表却只被 ChatView 一支消费 ⇒ 加重 plan M1 的"10KB 契约只有一条可达"，M1 做 scope 拆分时要一起看；② `PixelDivider`/`NeonCorner` 仍是零调用者且带 `color` 形参的旧装饰类（P5 死代码清扫）；③ `test_all_contract_names_present` 的反向检查**不剥注释**（在注释里写选择器形状会被当契约外选择器打红）—— 收口时定；④ 提交正文有一处笔误 `buf_grid`（历史不改写）。



**Files:**
- Modify: `src/gui/chat_widgets.py`（`WaveformWidget.paintEvent` 的 cyan→pink 硬编码渐变）
- Modify: `src/gui/chat_view.py`（`call_status_label` 的 `#00e5ff`、`thinking_label`/`stop_btn` 的 `#ff2d78`、`NeonRing`）

**背景:** `WaveformWidget` 的渐变是算式硬编码（`r=0→255, g=229→0, b=255`），随角色切换不会变；`PixelLabel`/`PixelButton` 直接吃十六进制串。禁止逐帧动画的约定只针对桌宠，这里的 30fps 重绘是既有行为，**不改**。

- [ ] **Step 1:** 渐变端点改取 `resolved_tokens()['primary']` 与 `['bubble_me_stops']`（或 primary 的两档透明度），在 `set_persona_accent` 后生效。
- [ ] **Step 2:** 三处霓虹串改令牌取色。
- [ ] **Step 3: 门禁** —— 四角色各渲染一次，波形条的**非背景像素主色**必须随角色变（"四角色同一个色"即失败）；`call_status_label` 的墨色 = 令牌 `primary`。

---

### Task 8: 收口 ✅ 已完成（2 个提交）

> **提交链**：`0f12bea`（六件：预览脚本 / `模块清单.md` / spec 同步 / 旧口径清扫 / 测试日志导 tmp / 终验）→ `39a2745`（三处回填：预览脚本死常量 / 底纹取色口径 / spec 限宽读数）。全量 **219 passed**，`-q -s | grep -c '^Traceback'` = 0，`logs/puresis.log` **+0**。
>
> **六件落地要点**：
> 1. **`scripts/preview_input_row.py`**：深/浅 × 宽/窄四张 + 总览；两个坑按 `preview_chat` 的修法办（`flags=QWidget.DrawChildren`、沙箱自铺中央渐变两端色），窄档靠 `setMinimumSize(0,0)` 造出。自检读数：发送键面 = 令牌 `primary` Δ0（墨 `emphasis_text`，深 5.44:1 / 浅 3.46:1）、输入框面/输入行底 Δ0~1、宽档 6 键 / 窄档 `mic+send`、深色亮底 0.1%。
> 2. **`模块清单.md`**：契约 **25 条**（= `len(OBJECT_NAMES)`；我在任务书里写的 22 是错的）+ 容器 3 条；补主题刷新链与断点消费者；**删掉**已失效的"仍走旧 `Theme`"那句；新增"零调用者"表（`GlowCard`/`GlowBorderWidget`/`PixelDivider`/`NeonCorner`/`get_scrollable_style` + 悬空 import）；测试条数 153 → **219**。
> 3. **spec 同步**：§4.1/§4.2/§4.3/§5/§6.2/§9 六处（注：实现者上轮把像素件那段误记成 §6.3，**实际落在 §6.2**，内容无误、标签错，历史不改写）；四条新事实全部落纸 —— 窄档不可达 / 像素件改"需认领契约" / 浅色时间戳对比度残余决策 / `Esc` 优先级定案 + 理由。§6.2 的"哪一阶段加了哪几条契约"经规格审查**逐提交核对属实**（P2 11 + P3A 5 + P3B 3 + P3C-3 3 + P3C-7 3 = 25），不是猜的。
> 4. **旧口径清扫**：改 6 处（`test_chat_theme_switch` ×2、`preview_chat` ×1、drawer ×3），旧因果在 code 与规格/清单里已无残留；**未误伤**"`setStyleSheet` 是替换不是合并"这类正确说法（说的是同一控件再写一份，真·替换语义）。
> 5. **测试日志导 tmp**：`tests/conftest.py` **落点在导入期钉住**（handler 可能尚未建），session 级 autouse fixture 只做核对，与既有的"字体出口名悬挂"检查并存。读数：**改前 `20224→20318（+94）` → 改后 `+0`**；规格审查另用"抢先建 handler"的反例验证门禁**会红（219 errors）**，非空转。
> 6. **终验**：219 passed（多次一致）、traceback 0、预览脚本 `QT_QPA_PLATFORM=windows` 跑通 0 告警。
>
> **顺带修掉的既有缺陷**：`preview_chat.py` 在本机 GBK 控制台**本来就崩**（`UnicodeEncodeError`，且那条 traceback 会经 `sys.excepthook` **落进用户真实日志**）→ 已补编码守卫；`VIEW_W 760→768`（旧值恒差 8px 滚动条）；落了 Task 5 登记给 Task 8 的 M1/M2/M4/M5。
>
> **登记**：`scripts/preview_*.py` **自身**导入 src 时仍按真实 `project_root()` 建 handler（异常路径会写用户日志，测试侧已导 tmp，脚本侧未）→ 后续；`tests/test_chat_glass.py` 的辅助逻辑仍按"最近的带样式祖先"向上找（**充分非必要**，docstring 已带新口径说明）；`.superpowers/preview/` 留有两张未跟踪草稿 PNG（无害）；预览四张里**窄档是纯函数前瞻**（720 宽窗口在交付形态下不可达）—— 看图时别当活行为。

### Task 9（终审收口）：整个 P3C 的最终审查结论与收口 ✅ 已完成（1 个提交 `bdb4d06`）

> 终审（区间 `3b4725b..HEAD`，含 Task 0 热修）判定：**八件任务合起来自洽，代码 ready**。它给出的两条 Important 已在 `bdb4d06` 修掉，全量 **221 passed**、`-q -s` traceback 0、真实日志 +0。
>
> **C1（Important，修掉）**：`AvatarLabel.paintEvent` 是全仓**唯一被本阶段改过却没补 `try/finally: p.end()`** 的 paintEvent（Task 2c 改过其字号行、Task 7 改同文件的 `WaveformWidget` 时漏了它）。终审实测：注入异常 → `Windows fatal exception 0xc0000374`（**堆损坏**）/ exit 127 / **零红灯**，整套 219 条被带走；而它是**生产里被画得最多的控件**（`crash.log` 里 7683 条 `_tick_all`）。补齐后连跑 **5/5 都是"报红且进程活着"**，并新增渲染级门禁 `test_avatar_label_paints_without_raising`（`_ErrorSpy` 形态）。
>
> **C2（Important，修掉）**：计划里登记给 P4/P5 的前提"**excepthook 够不着虚函数异常**"**被本仓自己的 `crash.log` 证伪**。终审量了两支：**默认钩子**下确会 exit 127 静默死；**`main.py` 装的自定义钩子能收到异常、进程存活**——`crash.log`（2.3 MB）里就有 **162 条 `radial_menu.py ... in paintEvent`** 的 traceback，与 `main.py` 的写入格式逐字对应，**那正是用户报障前最后一次运行的现场**（一个阶段没人读过）。正确口径已改进 6 处代码/测试注释；**新事实登记**：`crash.log` **2.3 MB / 7893 条、自 2026-06-03 起没轮转、没有任何代码或脚本读它**。
>
> **新增门禁：契约生产者可达性**（`test_every_contract_has_a_reachable_producer`，AST 扫 `setObjectName("<契约名>")` 字面量）—— 把 M1/登记① 的"10KB 契约只有一条可达"从注释变成**读数**：**零生产者 2 条**（`GlassPrimaryBtn` 只在预览沙箱里；`GlassTab` 唯一生产点在零导入的死文件 `settings_view.py`）+ **单生产者 13/25**（终审给的数字核实属实）。口径：零生产者 → 红（配显式登记表 + **两向计数**：缺口新增红、缺口被填上也红，逼人删登记，同 `_PANEL_GHOSTS`）；单生产者 → **只钉读数**（新增消费者是正常演进，报红会惩罚改善）。
>
> **其余回填**：日志门禁失败形态统一为 `pytest.exit(returncode=1)` 单条读数（原先是 219 errors，与同文件邻居相反）；`模块清单.md` 两个零导入死文件（`settings_view.py` 774 行、`persona_view.py` 741 行）进了零调用者表 + 补上 Task 8 要的**仍留旧皮清单**；`_KNOWN_GAPS` 由文件级收窄到 `sw_decor.py:500` 并配"登记不腐"两核；两条同名异实用例改名（`..._token_arithmetic` / `..._rendered`）；预览脚本总览图注标明**窄档不可达**。
>
> **终审的第三条 Minor（C3）—— 记为 P5 的必做依据**：Task 2 的整个立论是"一处来源"，但聊天区底/标题栏/角色头部/中央渐变**仍取旧 `Theme`**，而 Task 1/Task 5 的期望色**从旧色板推导** ⇒ **门禁把"两套色板"从临时状态升格成了受保护的事实**。后果就是浅色档时间戳对比度 2.704（令牌层 3.125 ⇒ 门禁绿、屏幕不达标）。**P5 迁渐变不是可选项** —— 不迁，这条缝就是永久的（迁时这 3 个面**必然响红**，按设计）。
>
> **终审的"若只允许再做三件事"**：① AvatarLabel 收尾（已做）；② 契约生产者门禁（已做）；③ 日志门禁失败形态 + C2 前提更正 + 给 `crash.log` 登记（已做）。
>
> **终审未报、但值得记的门禁体检结论**：本阶段新增约 **67 条用例**、约 20 个门禁族，期望值几乎全部"从令牌/纯函数现算"，**未发现"宣称 > 实际"的假门禁**，反而抓到两处**主动删假门禁**（"命中数==白名单数"恒真后删除；"总数相等"升级为**逐项一对一**堵换手）。唯一近重复是一对同名异实用例（已改名）。
>
> **仍在生产树里的同类隐患（终审登记，未做）**：`chat_view.py` 里还有 5 处"中间层样式表"（里程碑行裸声明、里程碑卡片 `QWidget{…}` **类型选择器会匹配子孙**、时间分隔线、贴纸、加载更多）—— 今天无害**只因为子孙各自带着内联样式表**；谁哪天"清理"掉那几行，卡片的 `padding: 6px 16px` 就会当场吃到标签上。





- [ ] `scripts/preview_input_row.py`：深/浅 × 宽/窄档四张 + 网格总览（照 `preview_chat.py` 的沙箱口径，`QT_QPA_PLATFORM=windows` 才有字）。
- [ ] `模块清单.md`：更新 GUI 段落（新契约、刷新路径、断点消费者、仍留旧皮的清单）。
- [ ] spec §4.1/§4.2/§5：把"发送=角色色实心""限宽 760 落地""字号=令牌×用户缩放"三条从设计口径写成落地口径。
- [ ] 全量 `python -m pytest tests/ -q` + 一次真机手测（启动 App，深/浅各截一张，与上一轮那 5 张对照）。

---

## 附：P4 / P5 登记（本轮不做，但不许丢）

**P4（周边）**
1. 记忆视图换皮 —— 含"中间层样式表截断"（`memory_view.py` 卡片拿不到契约）。
2. `settings_panel.py:299` **角色页死控件**：`_persona_list` 全仓零 `addItem`，点设置→角色永远是个空框（真正的角色卡在图标栏头像抽屉里）。
3. `settings_panel.py:196-200` **`_add_form_row` 框套框**：容器挂内联 `padding: 8px` → 整行子树收不到契约；且每行一个 `GlassCard` 边框，标签看着像输入框。
4. **退出确认对话框半截皮**：深色主体 + 白色系统标题栏 + 白底黑字按钮。
5. 标题栏下缘青色分隔线、角色头部取色（浅色 tagline 对比度偏低）、`#GlassDrawerSurface` 右缘线被填充子控件盖住、`⋯` 菜单指示三角。
6. **标题栏 logo 的 `color: {t.neon_cyan}`**（Task 1 质量审查实测）：两条路径都不刷 —— `_propagate_theme` 只重发 `get_titlebar_style()`，不含子控件，所以**切主题后 ◆ 字形仍是旧色**。属文字色、离屏无字体不可像素断言。
7. **沙箱 fixture 抽取**：`tests/test_chat_theme_switch.py` 与 `tests/test_smoke_glass.py` 的 MainWindow 沙箱逐字重复约 150 行 → 抽 `tests/_mw_sandbox.py` 供两边调用（保留"不 import 对方 fixture"的初衷）。⚠️ **在那之前 MainWindow 不得新增第 5 个延迟回调** —— 现为 4 个（`_db_health_check`/`_check_api_health`/`_auto_start_wechat`/`_update_realtime_info`），两份沙箱各 patch 一次，新增一处漏一边就是沙箱逃逸。
8. 命名不统一：`ChatView.refresh_theme()` vs `MainWindow/SettingsPanel.apply_theme()` vs `MainWindow._refresh_theme_surfaces()` —— 后来人写新视图时会掷硬币，收口时统一。

**归 Task 7（声波/思考/通话换色）的前置**
9. `thinking_row` 那行 `background: transparent`（`chat_view.py:120`）**必须先删**，否则 `thinking_label`/`stop_btn`/`NeonRing` 拿不到祖先契约（中间层截断）。
10. ~~`char_count` 的颜色有**两个写入者**~~ ✅ **已由 P3C-3 修掉**（改成动态属性选择器 `[over="true"]` → `error` 令牌，两个写入者归一；并补了超限态门禁）。
11. **搜索高亮自 P3B-4 起静默失效**（P3C-3 规格审查实测）：`_show_search` 靠对气泡的**内联样式表**做 `replace` 来高亮，而 P3B-4 之后气泡已无内联样式表 → `styleSheet()` 为 `''`、`''.replace(...)` 仍是 `''` → 高亮那半段是空操作（搜索框本身仍会弹）。`chat_view.py` 里该处已标注"失效(P3B-4 起) → 已登记"，免得后人当无主垃圾删掉。修法需重新设计高亮载体（气泡现在没有内联样式表可改）→ 归 P5 清理时一并处置。
12. **测试期会写用户真实的 `logs/puresis.log`**（P3C-3 实测：变异 5 连跑后该文件累计 **45 条**"未捕获的异常"）。原因：`src/utils/logger.py` 的 `setup_logger` 把 handler 指到 `project_root()/logs`，而 pytest 会话从**收集期**起就已装上 app 的钩子与 RotatingFileHandler（模块级 `get_logger` 触发），测试沙箱只管 `settings.json`/`chats.db`/记忆目录，**不管日志**。`logs/` 在 `.gitignore` 内（不污染仓库）但确实是真实目录 → 收口时把测试期日志导到 tmp。
13. **渲染级门禁扩面**（P3C-3 登记）：`sw_decor.PixelLabel` / `WaveformWidget` 等自绘件还没有"渲染一帧且无 ERROR"的覆盖 —— Task 7 动那批时按 `test_radial_menu_paints_without_raising` 的形态补（**记得用 `_ErrorSpy` 的不留 record 形状**）。


**P5（清理）**
6. 停掉 `bg_grid`（六边形）/ `scanline` 的默认渲染。
7. 删死文件 `settings_view.py`(774 行，全仓零实例化)、死 import（`get_global_stylesheet`、`get_sidebar_nav_style`）、孤儿服务（`audio_routing_service.py`、`rvc_service.py`，含 `Puresis.spec` 的 hiddenimports）。

**顺带记一笔（本轮范围外，但要有人认领）**
8. `vision_service.py` 的 GUI 链路（`describe_image_base64`）用不到 Claude Vision、且把 `config.deepseek_model` 传给了被忽略的 `model` 形参（`main_window.py:1603`）；日志里 `Vision` 记录为 0，这条路从未跑过。
