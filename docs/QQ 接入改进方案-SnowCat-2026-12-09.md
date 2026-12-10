# QQ 接入改进方案：NapCat → SnowCat

> 日期：2026-12-09
> 状态：**待实施**（本文件只描述方案，不含代码改动）
> 前置文档：`docs/QQ 接入故障记录 2026-12-09.md`
> 目标读者：接手实施的工程师 / 模型。自包含，不必回看对话记录。

---

## 0. 一句话

普瑞塞斯现在用 NapCat 4.18 注入 QQ 9.9.33-52230，QQ 在 4 秒内自杀；**NapCat 全系都救不了这个版本，上游已于 2026-11-10 停止维护并清空仓库**。改用社区接力的 **SnowCat 雪猫**（NapCat 4.18.28 底座 × SnowLuma，适配 QQ 9.9.37-54395），它走 `winmm.dll` + V8 编译器通道注入，完全不碰 `qqnt.json` 清单校验，因此不会触发当前这个崩溃点。

---

## 1. 背景：为什么必须换协议端，而不是修配置

### 1.1 故障现象

- 本机 QQ：`D:\AI\napcat\qq-alias\versions\9.9.33-52230`，版本 `9.9.33-52230`，buildVersion `52230`。
- 注入 NapCat 后：约 1.7 秒出二维码，约 4 秒进程消失。
- Windows 事件日志（5 次采样一致）：
  ```
  Faulting application: QQ.exe
  Faulting module:     QQNT.dll
  Exception code:      0x80000003
  Fault offset:        0x0000000007776276
  ```
  `0x80000003` = `STATUS_BREAKPOINT`。

### 1.2 崩溃点已反汇编确认

`QQNT.dll`（214,599,728 B，ImageBase `0x180000000`）在 RVA `0x07776276` 的字节是 **`CC 0F 0B`**，即 MSVC 的 `int3; ud2`（`__fastfail` 桩）。所在函数的执行序列：

```
07776174  call 0x77760a0            ; 取全局单例
07776179  mov  rcx, [rax+0x10]
0777617d  cmp  rcx, [rax+0x18]
07776181  je   0x7776276            ; ← 容器为空 → 直接跳 int3
0777625a  lea  rcx, [rip+0x32e983f] ; → RVA 0xaa5faa0 (.rdata)
07776261  call 0x538be40            ; _Xout_of_range("string_view::substr")
07776271  call 0x52f6480            ; __security_check_cookie
07776276  int3                       ; ← 崩溃点
```

**语义：QQ 在解析注入的 `package.json` 时某个容器为空 / 下标越界，主动 abort。** 偏移固定，是确定性失败，不是竞态。

### 1.3 已验证的死路

| 组合 | 结果 |
|---|---|
| NapCat 4.18.38 + 自带 `qqnt.json`（version 9.9.31-49738） | 1.66 s 出码 → 4.11 s 进程消失 |
| NapCat 4.18.38 + 把清单 version 对齐成 9.9.33-52230 | 1.89 s 出码 → 3.95 s 消失 |
| NapCat 4.18.41 + 对齐清单 | 2.0 s 出码 → 4.06 s 消失 |
| 纯 QQ，不加载 NapCat | 9.16 s 存活，3 进程常驻 |

**为什么对齐清单没用**：`qqnt.json` 只是第一道门，4.18.38 的 `napcat.mjs` 内部所有 hook 偏移都是按 9.9.31 编译的，manifest 改不动它们。

**为什么换 NapCat 小版本没用**：`NapNeko/NapCatQQ` 于 2026-11-10 宣布 Ending，11-12 清空仓库（Releases / Tags 全删）。最后一个完整版本对应 **QQ 9.9.26-44498**，永远不会出现支持 9.9.33-52230 的版本。

**注意**：本机那个名为 `NapCat.52230.Shell` 的目录是误导——其内部 `qqnt.json` 写的仍是 `"version": "9.9.22-40990"`，所谓「52230 适配」只是把 QQ 9.9.33 放进去了，manifest 没动。

---

## 2. 方案总览

### 2.1 SnowCat 是什么

- 仓库：`https://github.com/DandanLLab/SnowCatQQ`（最新 `v6.0.0`，2026-11-11 发布）
- 构成：**NapCat 4.18.28 底座 + SnowLuma 独门能力**（QZone、群相册、精华、打卡、装扮、闪照、收藏等 56 项额外动作）
- 适配：**QQ 9.9.37-54395（官方最新版），QQ 本体一字节未改**
- 协议：OneBot v11 全动作 —— 正向 / 反向 WebSocket、HTTP、HTTP SSE、MCP（Streamable HTTP `/mcp`）
- 管理界面：WebUI，`http://127.0.0.1:6099/webui/`

### 2.2 注入原理（与本方案可行性直接相关）

```
QQ.exe
 └─ winmm.dll（SnowCat 放的同名代理，QQ 静态导入且不在 KnownDLLs → 侧加载）
     └─ MinHook 挂 QQNT.dll 导出的 v8::ScriptCompiler::Compile*
         └─ 在「解密后的 JS 正要被编译」时拿到明文源码
             └─ 命中 app_launcher/index.js → 把 Source::source_string_ 换成「引导脚本 + 原文」
                 └─ 引导脚本动态 import napcat.mjs → NapCat 在 QQ 主进程内启动
```

**关键差异**：NapCat 4.18 走「替换 `resources/app/package.json` 为伪造清单」，QQ 会校验，版本对不上就 abort。SnowCat 不改清单，只改内存里即将被编译的源码字符串，**绕开了整条校验链**。这就是它能上 9.9.37 的原因。

### 2.3 顺带修的环境问题

脚本会禁用 `resources\app\dbghelp.dll` 与 `dbgeng.dll`（这两个是坏文件），改走系统版本。否则 `LightQuic.dll`、`broadcast_ipc.dll` 加载失败（错误 193），`wrapper.node` 无法 `dlopen`，注入链断在第一步。

### 2.4 目标架构

```
普瑞塞斯（PyQt6）
  ├─ OneBot v11 客户端 ←─ 反向 WS ── SnowCat（QQ 主进程内）
  └─ 登录窗口            ←─ WebUI API / 手动扫码 ── SnowCat WebUI :6099

SnowCat 启动链：
  D:\SnowCat.Portable\
    ├─ SnowCat.9.9.37-54395.Shell\   ← QQ 便携版（unpack 脚本产出）
    │    ├─ QQ.exe
    │    ├─ winmm.dll                ← run 脚本部署
    │    ├─ snowcat-boot.js
    │    ├─ static\                  ← WebUI 前端
    │    └─ versions\9.9.37-54395\
    └─ tools\
         ├─ snowcat-qq-unpack.ps1
         └─ build\
              ├─ snowcat-run.ps1
              ├─ winmm-v8.dll
              ├─ snowcat-boot.js
              └─ static-dist\
```

---

## 3. 落地步骤（5 个阶段，每阶段独立验收）

### P1 — 部署并跑通 SnowCat（不改普瑞塞斯任何代码）

**前置**：`7z` 在 PATH 或装在 `C:\Program Files\7-Zip\`；能访问 `im.qq.com`（官网 CDN 对脚本流量可能 403，需浏览器手动下载）。

```powershell
# 1) 取仓库
git clone --depth 1 https://github.com/DandanLLab/SnowCatQQ.git D:\SnowCat

# 2) 摆到脚本写死的路径（snowcat-run.ps1 里 $Build 硬编码为 D:\SnowCat.Portable\tools\build）
New-Item -ItemType Directory D:\SnowCat.Portable -Force
Copy-Item D:\SnowCat\release-tools D:\SnowCat.Portable\tools -Recurse -Force

# 3) 抓官网最新 QQ 并解包
powershell -File D:\SnowCat.Portable\tools\snowcat-qq-unpack.ps1 -FromOfficial
# 产出：D:\SnowCat.Portable\SnowCat.9.9.37-54395.Shell

# 4) 启动
powershell -File D:\SnowCat.Portable\tools\build\snowcat-run.ps1 -QqUin 3976910655
# 45 秒内应看到：SnowCat WebUI 已就绪 → http://127.0.0.1:6099/webui/
```

**注意点**：
- `snowcat-qq-unpack.ps1` 的 `-Proxy` 默认是 `http://127.0.0.1:7890`。本机没有这个代理就传 `-Proxy ''`，否则会连不上。
- 若官网 CDN 403：用浏览器打开 `https://im.qq.com/index/#/windows` 下 `Windows 64位`，然后 `-Installer "下载路径\QQ_xxx.exe"`。
- `snowcat-run.ps1` 的 `$Shell` 默认指向 `SnowCat.9.9.37-54395.Shell`。若官网已出更高版本，解包目录名会变，必须显式传 `-Shell`。

**P1 验收**：
- [ ] `-Status` 显示 QQ 进程 ≥ 1 且 6099 返回 200
- [ ] `nc-boot.log` 有注入成功记录
- [ ] WebUI 页面能打开

### P2 — 二维码存活验证（关键分水岭）

在 WebUI 里走登录流程，出二维码后**计时**。

**P2 验收**：
- [ ] 二维码展示 ≥ 30 秒不消失（当前 NapCat 是 4 秒死）
- [ ] 手机扫码成功，账号状态变在线
- [ ] 掉线后能重新出码

这一条通过，方案才算成立。不通过就停在这里，回退到 B 方案（Linux 容器 + 旧版 QQ）。

### P3 — OneBot 反向 WS 桥接

在 SnowCat WebUI 的网络配置里加一条 **WebSocket Client（反向 WS）**：

| 字段 | 值 |
|---|---|
| URL | `ws://127.0.0.1:<普瑞塞斯 OneBot 监听端口>` |
| Token | 与普瑞塞斯侧配置一致 |
| messagePostFormat | `array`（必须，否则消息段解析会错） |
| 重连间隔 | 3000 ms |

**P3 验收**：
- [ ] 普瑞塞斯日志出现 OneBot 连接建立
- [ ] 私聊发一条消息，普瑞塞斯收到事件
- [ ] 普瑞塞斯回一条，QQ 端收到

### P4 — 改造普瑞塞斯启动链

只改启动与配置注入，不动聊天业务逻辑。

**改动清单见 §4。**

**P4 验收**：
- [ ] 从普瑞塞斯界面点「启动 QQ」能拉起 SnowCat 并进 WebUI
- [ ] 退出普瑞塞斯时 QQ 进程按预期处理（不残留、不被误杀）
- [ ] 冷启动（电脑重启后）能自动进到可扫码状态

### P5 — 回归与门禁

- [ ] `python -m pytest -m smoke -q` 全绿（22 条）
- [ ] `python -m pytest tests/test_reply_pipeline.py -q` 全绿
- [ ] 针对 `napcat_launcher.py` 的新逻辑补门禁：路径解析、进程识别、配置写入
- [ ] 变异测试：把新逻辑改坏，门禁必须变红

---

## 4. 代码影响面（逐文件）

### 4.1 `src/services/napcat_launcher.py`（主战场）

| 位置 | 现状 | 改法 |
|---|---|---|
| `_SIDECAR_DIR` | `D:\AI\napcat\shell-dafeiyu` | 改为可配置路径，默认 `D:\SnowCat.Portable` |
| `_SIDECAR_TASK` | `PuresisNapCatDafeiyu` | 计划任务内容换成调 `snowcat-run.ps1` |
| `_SIDECAR_BAT` | `start-dafeiyu-qq.bat` | 删掉，或改为调用 `snowcat-run.ps1` 的包装 |
| `_LAUNCHERS` | `launcher-user.bat` / `launcher-win10-user.bat` / `launcher.bat` | SnowCat 没有这套；改为 `snowcat-run.ps1` 单入口 |
| `is_napcat_directory()` | 按 NapCat 一键装结构判定 | 加 SnowCat 结构判定：存在 `SnowCat.*.Shell\QQ.exe` + `tools\build\snowcat-run.ps1` |
| `configure_local_onebot()` | 写 `config/onebot11_<uin>.json` 的 `network.websocketClients` | **SnowCat 配置存储未知**（见 §5-R2），改成优先走 WebUI HTTP API 写配置，兜底写文件 |
| `scan_qq_process()` | psutil 找 `NapCatWinBootHook.dll` 判 hooked/bare/unknown/none | 改找 `winmm.dll` 是否在 QQ 进程模块列表；SnowCat 的 `nc-boot.log` 也可作辅助信号 |
| `launch_qq()` | 调 `NapCatWinBootMain.exe` | 改调 `powershell -File ...\snowcat-run.ps1 -QqUin <uin>` |
| `launch_at_sign_in()` | 开机自启 | 保留语义，换执行体 |

### 4.2 `src/gui/qq_login.py`

现在走 NapCat 本机 WebUI 换码，鉴权是 `sha256(token + ".napcat")`。

**SnowCat 的 WebUI 是 React + HeroUI 重制版，接口路径与鉴权方式大概率不是 NapCat 那套**（见 §5-R1）。两条路：

1. **优先**：实测 SnowCat WebUI 的登录/取码接口，按实际契约改。
2. **兜底**：放弃自动取码，改为「打开 SnowCat WebUI 让用户手动扫码」，普瑞塞斯只做状态轮询。这会让体验退化一步，但零风险。

### 4.3 配置与会话

- 若 SnowCat 的 OneBot 反向 WS 配置不能由程序写入，就把「配 OneBot」做成一次性手动步骤，写进首次使用指引。
- 普瑞塞斯侧 OneBot 监听端口/token 保持现有配置项不变，避免连锁改动。

### 4.4 不改的东西

- 所有聊天业务逻辑、PromptBuilder、记忆/生活段注入。
- `data/chats.db`。
- QQ 本体（SnowCat 也不改它，只在目录里多一个 `winmm.dll`）。

---

## 5. 未验证风险清单（实施前必须逐条实测）

| 编号 | 风险 | 影响 | 验证方式 |
|---|---|---|---|
| **R1** | SnowCat WebUI 的鉴权与取码接口是否兼容 NapCat（`/api/auth/login`、`sha256(token+".napcat")`、`/api/QQLogin/GetQQLoginQrcode`） | 决定二维码能否在普瑞塞斯窗口自动显示；不兼容就得手动扫码 | 起 SnowCat 后抓 WebUI 的 XHR，比对现有 `qq_login.py` 的调用 |
| **R2** | SnowCat 的 OneBot 配置存放位置与格式 | 决定 `configure_local_onebot` 能否继续程序化注入 | 在 WebUI 里配一条反向 WS，看它写到哪个文件、什么结构 |
| **R3** | `winmm.dll` 侧加载是否被本机安全软件拦 | 拦了就连注入都进不去 | 先 `-Status` 看 QQ 进程是否带 `winmm.dll` 模块 |
| **R4** | `snowcat-run.ps1` 硬编码 `$Build` / `$Shell` | 装到非默认路径会跑不起来 | 要么装到 `D:\SnowCat.Portable`，要么改脚本 |
| **R5** | QQ 后续升级（9.9.38+）是否仍被支持 | offset 表逐版本维护，升级即可能失效 | 关掉 QQ 自动更新，或每次升级后重跑 P2 |
| **R6** | 多账号隔离（`--q` 参数传 uin 的行为） | 影响 `launch_qq` 的参数拼装 | 实测 `-QqUin` 是否真的免扫码进号，还是仍需扫码 |

---

## 6. 验收标准（按故障记录里的顺序）

1. **二维码可持续使用** —— 出码后 ≥ 30 秒仍在，可重复刷新。
2. **手机扫码成功** —— 账号在 SnowCat WebUI 里显示在线。
3. **OneBot 建连** —— 普瑞塞斯侧连接状态为已连接，心跳正常。
4. **实际私聊收发** —— 双向各 3 条，含图片一条，消息段解析正确。
5. **掉线恢复** —— 手动断网 30 秒后恢复，OneBot 自动重连，二维码流程可重入。

全部通过才算完成。任一条不过，停在 P2 就回退。

---

## 7. 明确不做的事

- 不试图修复 NapCat 4.18 的 `qqnt.json` / hook 偏移 —— 已证死路，投入无回报。
- 不改 QQ 本体文件（`QQNT.dll` 等），不做字节级 patch。
- 不为了「保持原样」去强行 pin 9.9.33-52230 —— 那个版本没有任何可用的协议端。
- 不碰官方机器人路线（审核制、专用 bot 号，不适合「养自己的号」这个场景）。

---

## 8. 回滚方案

1. 保留 `D:\AI\napcat\shell-dafeiyu` 与 `onekey\NapCat.52230.Shell` 原样不动，SnowCat 全部装在新目录 `D:\SnowCat.Portable`。
2. 普瑞塞斯侧把启动器路径做成配置项，回滚 = 改一个配置值。
3. 注意：`D:\AI\napcat\qq-alias-before-20261209` 现在指向 `D:\普瑞塞斯`，**不是 QQ 目录**，别拿它当备份。

---

## 附录 A：命令速查

```powershell
# 解包（官网自动下载）
powershell -File D:\SnowCat.Portable\tools\snowcat-qq-unpack.ps1 -FromOfficial -Proxy ''

# 解包（本地安装包）
powershell -File D:\SnowCat.Portable\tools\snowcat-qq-unpack.ps1 -Installer "D:\Downloads\QQ_9.9.37_xxxx_x64_01.exe"

# 启动
powershell -File D:\SnowCat.Portable\tools\build\snowcat-run.ps1 -QqUin 3976910655

# 状态 / 停止
powershell -File D:\SnowCat.Portable\tools\build\snowcat-run.ps1 -Status
powershell -File D:\SnowCat.Portable\tools\build\snowcat-run.ps1 -Stop
```

## 附录 B：事实来源

| 结论 | 来源 |
|---|---|
| 崩溃点 `0x07776276` = `int3; ud2` | 本地 `QQNT.dll` 反汇编（capstone 5.0.7 + pefile） |
| NapCat 上游停更 | `NapNeko/NapCatQQ` 2026-11-10 Ending / 11-12 清空；恢复副本 `vb2250158/NapCatQQ` README |
| SnowCat 适配 9.9.37 | `DandanLLab/SnowCatQQ` README + `release-tools/build/snowcat-run.ps1` 注释 |
| 注入原理 | 同上脚本头部注释（WINMM 侧加载 → MinHook `v8::ScriptCompiler::Compile*`） |
| 本机 QQ 版本 | `D:\AI\napcat\qq-alias\versions\9.9.33-52230\resources\app\package.json` |

## 附录 C：给实施者的一句话

**先做 P1 + P2，只做这两步，别碰普瑞塞斯代码。** 二维码能活过 30 秒，这个方案就成立，剩下的都是适配工作；活不过 30 秒，说明 QQ 又一次改了防护，直接回退，不要在这条路上继续投时间。
