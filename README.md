<div align="center">

# ✦ 普瑞赛斯 · Priestess 2.1

**不止于对话：有独立角色、可信记忆与可控主动陪伴的轻量桌面 AI 伙伴。**

A lightweight desktop AI companion with independent personas, traceable memories, multimodal chat and opt-in proactive interactions.

`Python 3.12+` · `PyQt6` · `SQLite` · `OpenAI-compatible API`

[**查看 2.1 RC8 源码**](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2.1-companion) · [快速运行](#快速运行) · [体验与验证](#体验与验证) · [历史版本](#版本与范围)

</div>

> **当前状态：2.1 RC8 候选版（2026-12-25）。** 最新候选代码位于 `rebuild/v2.1-companion` 分支，见 [RC8 修订](https://github.com/Kal-tist-star/Priestess/commit/500328729fd5fd899cf139f9d5f2bd9a04479c45)；`main` 保留历史代码和项目展示入口。Windows 便携包已通过私人回归和启动测试，未公开分发；长期真实用户体验、素材公开分发许可仍待验证。

![普瑞赛斯 2.1 Windows 原生首次启动截图](https://raw.githubusercontent.com/Kal-tist-star/Priestess/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/v21-p4-windows-preview.jpg)

<p align="center"><sub>2.1 P4 阶段 Windows x64 便携候选原生 Qt 离屏实测 · 合成离线演示 · 非 RC8 最新截图</sub></p>

## 为什么做这个项目？

尝试解决 AI 陪伴产品的三个具体问题：**聊天语言机械、长期记忆不可信、主动问候令人打扰**。项目不依赖自训练模型，而是通过角色卡、上下文组织、记忆检索、交互设计及真实模型评测不断迭代。

普瑞赛斯是用于创建和管理多个独立 AI 伙伴的桌面空间，默认示例伙伴「霜璃」可以轻松接梗，也能在认真倾诉时收敛调侃。角色虚构设定与用户真实记忆分别存储；用户可以确认、纠正、遗忘记忆，也可以关闭或暂停普通主动陪伴。

**开发方式**：个人 AI 辅助开发实践；以产品设计、用户流程、交互原型、问题复现及迭代验证为重点，代码和测试借助 AI 编程工具完成并持续迭代。

## 2.1 核心体验

| 模块 | 设计与实现 |
| --- | --- |
| 角色与自然对话 | 独立人格及表达偏好；温柔、调侃、主动程度分开调节。结合当下语境选择继续话题、轻松互怼、倾听或分享观点，不强制多气泡、连续追问或虚构真实体验。 |
| 可信长期记忆 | 本地 SQLite 持久化；角色与联系人隔离、明确时间锚点、纠错与遗忘。仅相关、已确认、非敏感记忆可提供给模型；未核实条目与用户真实事实区分。 |
| 交互记忆星海 | 从实际数据库记录生成原生 2.5D 可视化，支持缩放、旋转、搜索、时间回放、来源追溯和事件回访状态。 |
| 多模态交互 | 可在配置并授权官方 DeepSeek Flash 后发送静态图像；支持预览、撤销、明确发送许可。数据库不保存原图或 base64，也不自动生成图像记忆。 |
| 主动陪伴 | 默认关闭普通主动问候；显式提醒、计划回访、撤销、勿扰、冷却、次数限制，重启防重复。可选独立授权的角色探索与反思；无自动外部发送。 |
| 轻量桌面体验 | 深浅主题、可伸缩聊天区、独立记忆星海、可关闭小屋与桌宠。9 种动画状态、16 方向视线；候选支持高 DPI 缓存、低动效模式。 |
| 数据保护与控制 | 独立数据目录、加密备份、保守迁移；API 密钥仅本次运行，不入数据库/日志。首次启动离线演示，不自动联网调用模型。 |

![记忆星海：计划事件和回访状态](https://raw.githubusercontent.com/Kal-tist-star/Priestess/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/v21-p3-followup-preview.jpg)

<p align="center"><sub>2.1 P3 阶段原生 Qt 星海 · 虚构计划事件及测试数据 · 来源、重要性与回访状态均可查看</sub></p>

<details>
<summary>早期 2.0 原生界面档案：交互星海、聊天、浅色主题及角色小屋</summary>

![记忆星海 · 760 个虚构记录](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-memory.png)

<sub>732 条原始记录 / 17 条重要记忆 / 11 条手动核心记忆（2.0 的合成示范数据）。</sub>

### 聊天界面

![霜璃独立会话 · 深色主题](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-dark.png)

### 浅色主题

![浅色主题](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-light.png)

### 伙伴小屋

![按需打开伙伴小屋](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-room.png)

### 角色表达与偏好设置

![语言风格编辑](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-voice.png)

### 新会话

![新会话欢迎页](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-empty.png)

以上均为 **2.0 历史原生 Qt 截图**，不是 2.1 RC8 截图或用户私人聊天。

</details>

## 体验与验证

### 从实际问题到迭代

| 测试中观察到的问题 | 2.1 的设计调整 | 验证依据 |
| --- | --- | --- |
| 同类追问反复出现、用户换题仍被拉回旧话题 | 区分回合策略与角色语气；明确换题时隔离旧主题，只在特定必要条件下允许一次有界修复 | [RC6 对话实测与修复](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC6-CONVERSATION.md)、[RC7 迭代](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC7-CONVERSATION.md) |
| 角色过度顺从、互怼啰嗦、倾诉变成诊断 | 保留有根据的独立观点；短玩笑简短具体；未求助的具体挫折先倾听而非安排复盘 | [人格校准](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-PERSONA-RC31.md)、[RC5 立场规则](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC5-STANCE.md)、[RC7 实测后热修](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC7-CONVERSATION.md) |
| 纠正偏好后仍召回旧事实、模型说“记住了”与落盘不一致 | 类型化记忆、来源绑定、原子提交及实际回执；区分偏好、事件和虚构角色设定 | [可信记忆设计](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-MEMORY-P1.md)、[对话可靠性重构](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-DIALOGUE-RELIABILITY.md) |
| 已纠正偏好再次改变却可能召回旧值；无依据揣测或闲聊反复说明感官限制 | 按真实话语来源时间比较、拒绝重放旧来源；减少凭聊天长短判断低落，保留能力直接提问与不确定表达 | [RC8 修复与专项用例](https://github.com/Kal-tist-star/Priestess/blob/500328729fd5fd899cf139f9d5f2bd9a04479c45/docs/V21-RC8-GROUNDING.md) |
| 仅展示聊天截图无法证明稳定性 | 增加真实 API、Qt 用户入口、模拟网络、取消与失败、Windows 打包和缩放专项验证，持续回放可复现问题 | [真实模型评测方法](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-LIVE-DIAGNOSTICS.md)、[桌面响应式布局](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC4-RESPONSIVE.md) |

### 测试证据与边界

| 验证项 | 公开记录 |
| --- | --- |
| 真实模型与自然对话 | **RC8 定向真实复测 14/14 请求成功**，合成输入的 Windows 原生界面旅程共 13 条聊天回复（含 1 条离线），另有连接测试与主动问候；偏好再次纠正后只召回最新值、两角色数据隔离。曾出现对挫折准备过程的猜测和过渡话题稍生硬，不能据此宣布达到真人水平。 [RC8 设计与专项回放](https://github.com/Kal-tist-star/Priestess/blob/500328729fd5fd899cf139f9d5f2bd9a04479c45/docs/V21-RC8-GROUNDING.md) |
| 记忆与对话场景 | 100 个合成评测场景蓝图（70 开发 / 30 留出），覆盖偏好、时间、纠错、边界等；不等于全部已做真实模型评测。[场景与方法](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-MEMORY-P1.md) |
| Windows 便携测试 | **RC8 301/301 回归通过，另有 12/12 缩放（100%、125%、150%）通过**；便携 EXE 隔离首启、SQLite 完整性、ZIP 校验成功。为未签名私人测试包，不公开分发。历史 [P4 验收](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-P4-WINDOWS.md)另见。 |
| 布局与数据规模 | RC4 逻辑布局模拟覆盖多尺寸与缩放，并复验 Windows 小数缩放；P3 对 100 / 1,000 / 10,000 条合成数据做星海查询与渲染抽样（限量渲染，不同时绘制全部记录）。[RC4](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC4-RESPONSIVE.md) · [P3](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-PROACTIVE-P3.md) |
| 多模态 | 图像请求、未授权/失败/取消、图像不入记忆均有专门的测试及合成真 API 识图用例。[视觉验证](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-VISION.md) |

真实模型评测使用虚构输入，非用户的私人聊天。**当前不能据此宣称已达到真人级陪伴、通用自然语言理解、量产可靠性或持续多日用户体验。** 真实模型依赖接口和额度；无人值守时的长期行为、不同设备兼容性及真实上线仍需评估。

## 架构与工程实践

```mermaid
flowchart LR
    U[Qt 聊天与角色 UI] --> T[会话编排]
    T --> A[语境和回合策略]
    T --> R[角色与联系人范围内的记忆检索]
    R <--> D[(本地 SQLite)]
    A --> C[受限上下文组装]
    R --> C
    C --> P[显式授权的兼容模型 API]
    P --> V[校验及有限修复]
    V --> D
    V --> U
    D --> G[交互记忆星海]
    D --> S[本地提醒与回访]
```

- **一次普通请求、明确提交**：普通模型聊天默认一次请求；指定少数异常条件允许一次有界修复，取消或失败不写入虚假成功。明确本地事实查询可不调用模型。
- **记忆可核对**：来源消息、时间、角色作用域、确认状态和实际提交回执；相关记忆有限召回，原始聊天不等同于模型上下文。
- **轻量与可控**：独立 SQLite 目录，不默认拉取本地模型；可选语义检索须使用已安装本地模型。联网探索和模型反思独立授权、预算限制与停止，不传送私人聊天与用户记忆。
- **预防版本覆盖**：2.1 保留独立数据目录，旧数据库迁移从明确备份副本开始；新候选不直接覆盖旧程序。

[探索日志](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-ROLE-LIFE.md) · [角色反思与预算](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-REFLECTION.md) · [桌宠渲染](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-PET-QUALITY.md) · [2.1 完整工程说明](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2.1-companion)

## 快速运行

### 方式 A：先体验历史 2.0 交互原型（无需安装）

1. 打开 [HTML 交互预览](docs/preview-v2.html)，在 GitHub 下载原文件，保存为 `preview-v2.html`。
2. 双击在浏览器打开，尝试切换主题、创建角色、探索星海。
3. 这是 **2.0 历史离线原型**，固定回复与虚构数据，不调用模型、不存私人聊天；不是 2.1 原生安装包。

### 方式 B：从 2.1 源码运行原生候选（Windows）

准备 Python 3.12+，打开 PowerShell：

```powershell
git clone --branch rebuild/v2.1-companion --single-branch https://github.com/Kal-tist-star/Priestess.git Priestess-v21
cd Priestess-v21
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-v2.txt
.\.venv-v2\Scripts\python.exe run_v2.py
```

首次运行默认离线演示；模型响应为固定示例，但本地记忆与界面功能可实际操作。若要体验真实模型，在设置中填写自己的兼容模型地址、模型与密钥，阅读并明确确认发送范围及可能费用，再启用模型。密钥不保存，正常关闭后需重新输入。图像及可选后台功能有各自的授权边界。

建议在新目录测试，本地默认数据目录为 Windows `%LOCALAPPDATA%\PriestessV21`；不要复制或覆盖旧版本数据库。详见 [2.1 运行说明](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2.1-companion)。

自动回归：

```powershell
$env:QT_QPA_PLATFORM="offscreen"
.\.venv-v2\Scripts\python.exe -m unittest discover -s tests -p "test_v2*.py" -v
Remove-Item Env:QT_QPA_PLATFORM
```

测试使用隔离数据及模拟接口；真实模型脚本需要另外获得 API 授权，不应自动执行。Windows 私人便携候选未公开发包，具体构建复现见 [P4 Windows 说明](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-P4-WINDOWS.md)。

## 版本与范围

| 版本 | 入口与状态 |
| --- | --- |
| **2.1 RC8（最新候选）** | [独立源码分支](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2.1-companion) · [RC8 修订](https://github.com/Kal-tist-star/Priestess/commit/500328729fd5fd899cf139f9d5f2bd9a04479c45) · [修复说明](https://github.com/Kal-tist-star/Priestess/blob/500328729fd5fd899cf139f9d5f2bd9a04479c45/docs/V21-RC8-GROUNDING.md) |
| 2.1 RC7（历史候选） | [最终修订](https://github.com/Kal-tist-star/Priestess/commit/8877cf67941e4a43b2efa83f7035a0cdc35b0f20) · [历史真实 API 复测与热修](https://github.com/Kal-tist-star/Priestess/blob/8877cf67941e4a43b2efa83f7035a0cdc35b0f20/docs/V21-RC7-CONVERSATION.md) |
| 2.0（历史候选） | [2.0 重建分支](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2-cloud) · [此前的首页展示](https://github.com/Kal-tist-star/Priestess/blob/230ade54475355c16140dbffec4a4c032f2069ea/README.md)，保留原有测试记录和截图 |
| 1.x（历史版本） | `main` 原有代码 · [历史说明](https://github.com/Kal-tist-star/Priestess/blob/4037a3d7e6dc13c2e369bf45bd3dfa21c4d2d4df/README.md)，其 QQ、游戏观战、克隆语音等能力不代表已迁移至新的轻量候选 |

**版权与素材**：代码许可见 [LICENSE](LICENSE)。项目用于个人学习、AI 产品实践与技术展示。原有游戏角色、名称、世界观、语音及其他素材权利归各自权利人；相关第三方素材商业使用和再分发许可尚待核查。当前不公开分发未签名私人测试包；2.1 候选源码不包含用户私聊、私人数据库、API 密钥或模型权重。

---

<div align="center"><sub>把陪伴做得自然，把记忆做得可信。</sub></div>
