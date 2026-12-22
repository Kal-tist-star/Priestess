<div align="center">

# 普瑞赛斯 · Priestess 2.1 候选（P0–P4 / P2.5 对话深化）

**会听你说话、记得你、拥有独立状态的轻量桌面 AI 伙伴。**

> 2.1 P0–P4 独立候选分支 · 保留 2.0 和旧版 main，默认独立 PriestessV21 数据目录。
> [可信记忆引擎说明与验收](docs/V21-MEMORY-P1.md)：时间锚定、显式事件、纠错、衰减、作用域和回放；100 个合成场景，已另行完成两轮真实 DeepSeek 评估（27 轮、26 次模型请求）。
> [P2 人格与真实对话验证](docs/V21-COGNITION-P2.md)：DeepSeek 官方轻量预设、对话协同、单请求未核实记忆建议及实测脚本。
> [P2.5 自然对话决策](docs/V21-DIALOGUE-P25.md)：语境、独立观点、交流偏好、重复与事实约束、匿名 A/B 比较。
> [霜璃贴吧式强互怼预设](docs/V21-SPICY-VOICE.md)：高档锋利反讽、适度粗口、用户边界与低落场景自动收敛；已完成两轮 10 条真实模型测试。
> [P3 主动陪伴与星海](docs/V21-PROACTIVE-P3.md)：真实来源计划回访、撤销、重启防重复、低负担星海与 10,000 合成记录实测。
> [P4 Windows 便携候选及验收](docs/V21-P4-WINDOWS.md)：171 项 Windows 自动化测试通过，原生离屏启动、便携数据目录、字体与后台性能验收。可见桌面/托盘交互、长期主观陪伴体验和未授权外部组件仍 **未核实**；未公开分发二进制。

</div>

![2.1 Windows 原生便携版首次启动（离线演示）](docs/v21-p4-windows-preview.jpg)

*Windows x64 未签名候选 EXE 的原生 offscreen 截图，无真实聊天数据。*

![实际原生 Qt 深色界面（合成离线演示）](docs/desktop-v2-dark.png)

*2.0 历史原生 PyQt6 窗体截图，使用虚构演示记录、角色与默认离线回应；聊天页默认隐藏小屋，不是网页概念图或真实用户聊天。*

<details>
<summary>浅色主题</summary>

![实际原生 Qt 浅色界面（离线示例）](docs/desktop-v2-light.png)

</details>

<details>
<summary>角色管理、记忆星图与设置</summary>

![真实可交互记忆星海（732 条虚构原文 + 28 条确认记忆）](docs/desktop-v2-memory.png)

![按需打开伙伴小屋](docs/desktop-v2-room.png)

![角色编辑](docs/desktop-v2-role.png)

![可切换语言预设](docs/desktop-v2-voice.png)

![新会话欢迎页](docs/desktop-v2-empty.png)

![陪伴设置](docs/desktop-v2-settings.png)

</details>

## 保留的 2.0 核心功能与 2.1 记忆升级

- **角色独立**：软件名仍为普瑞赛斯，首次只有一个默认演示角色「霜璃」；可创建、编辑、导入、导出、归档、恢复或明确删除角色。角色卡可调整性格、口吻、调侃、温柔、主动程度、示例、语言预设及头像。霜璃的形象暂用现有桌宠占位，最终形象未核实。
- **表达反差**：霜璃采用独立网络吐槽预设（原创短句、接梗、具体反驳、关心时收起挖苦）；按当前语境选择至多一个示例，常规角色不受影响，不引入训练、额外模型调用或外部语料。
- **对话**：显式配置并授权 OpenAI 兼容接口，支持流式文字、停止、异常回退；模型失败不会生成假回复。先用离线固定回应体验 UI。
- **情绪与关系**：本地保守识别倾诉、明确低落、玩笑、更正等，角色模拟心境独立；角色表达由模型和精简上下文决定，不宣称拥有真实意识。
- **独立长期记忆**：仅从有来源的明确陈述提取，推断/敏感记忆未核实；可以确认、纠正、忘记。记忆隔离在数据库层完成。默认轻量词法排序，可选本地语义检索，不默认下载模型。
- **实时记忆星图**：图来自真实 SQLite 中当前角色/联系人记录，提交后按 revision 更新，节点可点开，展开原生 2.5D 记忆星海，支持旋转、缩放、按类型与状态搜索、查看真实来源，标注最近一轮提供给对话的证据。原始记录成为普通星尘；重要、手动核心记忆以发光星球呈现，可按时间回放。未核实、已确认、被替代状态明确区分。
- **主动陪伴**：默认关闭非约定问候；可开启低频本地问候、勿扰与每日上限。明确时间的用户提醒、跨会话归属、取消与防重；运行中/可选系统托盘处理到期事件，不调用额外付费模型。
- **桌宠与主题**：独立可关闭的动态桌宠、9 种动作帧及 16 方向视线、深浅色、默认收起的小屋与独立星海入口；低动效模式。可选系统语音朗读，不默认启用或采集麦克风。
- **数据保护**：单独目录持久化；可选择旧版 SQLite 备份副本只读导入（不确定或跨联系人记录跳过、历史记忆标未核实）；密码加密备份可恢复到新目录。模型密钥仅本次运行，不写配置/日志。

## 首次运行（Windows）

要求 Python 3.12+。在这个分支的项目根目录：

```powershell
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-v2.txt
.\.venv-v2\Scripts\python.exe run_v2.py
```

也可以先双击 **安装2.0依赖.bat**（只在你启动时安装）再双击 **启动普瑞赛斯2.0.bat**。
安装依赖需要网络，但首次打开应用不访问模型 API；不安装本地推理权重、语音训练库、截图插件、游戏/QQ 运行时。

首次运行默认进入离线演示：它用固定示例回应，真实持久化模块和星图依然工作，但这不是 AI 聊天质量的证明。比如：
1. 输入「今天有点累」；
2. 输入「我喜欢喝咖啡」看到记忆节点；点开、纠正或忘记；
3. 新建另一个傲娇角色，检查其记忆列表空白；切回原角色；
4. 「1分钟后提醒我喝水」可测试真实本地定时提醒（程序需要运行）。

需要实际模型时在设置取消离线演示，输入你自己的 OpenAI 兼容 API Base URL（通常以 /v1 结尾）、模型及密钥，阅读并确认数据发送和可能收费提示，再开始聊天。支持 HTTPS 或显式本机 HTTP。密钥不存盘，重启需重新授权，**不会自动调用真实 API**。

默认数据目录为 Windows `%LOCALAPPDATA%\PriestessV21`（独立于 PriestessV2 及旧版目录）。请先备份，若要验证旧 2.0 数据请恢复到单独的候选目录，不直接打开原库。可用 `python run_v2.py --data-dir <专用新目录>` 创建隔离实例。生产数据不要提交仓库。原 `main.py` 与原始依赖仍可运行旧版，互不覆盖；不自动迁移用户旧数据。旧数据库导入务必先制作独立、完整的备份副本。

## 工程与验证

```
run_v2.py                 # 新版原生入口
src/core/v2/
  domain.py, appraisal.py, context.py, speech_profiles.py, orchestrator.py
  provider.py, workspace.py, store.py, retrieval.py
  proactive.py, memory_candidates.py, memory_v21.py, migration.py, backup.py
src/gui/v2_window.py      # 三栏 Qt 界面、记忆星图、动态桌宠
assets/v2/                # 用户此前选择的龙娘资产（原角色素材权利需单独核实）
tests/test_v2*.py         # 隔离功能、真实本机 mock HTTP、原生 Qt offscreen
```

运行新版测试（不跑旧版重依赖套件）：

```powershell
$env:QT_QPA_PLATFORM="offscreen"
python -m unittest discover -s tests -p "test_v2*.py" -v
```

可选语义检索：用户已有本地 sentence-transformers 兼容嵌入模型且自行安装相应依赖时，将
`PURESIS_V2_EMBED_MODEL` 配置为该**本地目录**。首次实际检索时才加载，禁止自动下载，失败回落词法。真实本地嵌入模型效果未核实。
系统语音是 Qt TextToSpeech 提供的系统语音，不是旧版克隆音色；QQ、游戏观战、语音识别/克隆、联网工具与远程后台属于旧版或后续独立扩展，不在本次轻量核心发布范围。

详细：[完整设计方案](docs/普瑞赛斯2.0-设计方案.md) · [云端验收与未核实项](docs/V2-VERIFICATION.md) · [Windows 验收](docs/V2-WINDOWS.md) · [陪伴体验优化](docs/V2-COMPANION.md) · [霜璃语言预设](docs/V2-SHUANGLI.md) · [UI 验收](docs/V2-UI.md) · [记忆星海](docs/V2-GALAXY.md) · [密集发光星域](docs/V2-FIELD.md) · [旧版说明](docs/LEGACY-README.md)。

## 版权与使用范围

本仓库延续原项目学习与技术研究用途。默认桌宠素材来自用户自己的 Priestess-Pet 项目，参考 IP 和第三方美术、语音的对外使用和再分发权利 **未核实**。不得将未获许可的第三方角色、图像或声音用于商业或公开传播。此分支不包含用户真实聊天、密钥、模型权重或打包好的 Windows 安装程序。
