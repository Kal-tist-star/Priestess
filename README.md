<div align="center">

# ✦ 普瑞赛斯 · Priestess 2.0

**不止于对话，一个拥有独立记忆与角色状态的桌面 AI 伙伴。**

A lightweight desktop AI companion with customizable personas, contextual conversation, and an interactive memory galaxy.

[查看 2.0 源码](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2-cloud) · [下载 HTML 交互预览](docs/preview-v2.html) · [快速运行](#快速运行) · [旧版保留入口](#版本与说明)

`Python 3.12+` · `PyQt6` · `SQLite` · `OpenAI-compatible API`

</div>

> **当前状态：2.0 重建候选版。** 最新代码在 `rebuild/v2-cloud` 分支；`main` 保留旧版代码，本页作为项目展示入口。图片来自真实原生 Qt 窗体，均为合成数据、离线演示。真实模型陪伴体验及本轮 Windows 实机效果仍待核实。

![记忆星海 · 原生 Qt 实际运行 · 760 个虚构记录](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-memory.png)

<p align="center"><sub>760 个演示数据节点 · 732 条原始记录 / 17 条重要记忆 / 11 条手动核心记忆</sub></p>

## 它是什么？

普瑞赛斯是一个桌面陪伴应用。它不是单一角色的名字，而是一个允许用户创建、管理不同 AI 伙伴的空间。初始演示伙伴「霜璃」有自己的性格和独立记忆：平常敢接梗、爱吐槽，遇到认真倾诉时会收起调侃。用户可以自定义角色、调整喜爱的语言风格，并决定是否允许主动陪伴。

项目关注的不是给聊天窗口套一层皮肤，而是**角色一致性、记忆可信度、用户控制权与轻量化体验**。

## 核心体验

| 模块 | 设计与实现 |
| --- | --- |
| 角色系统 | 创建、编辑、导入导出、归档角色；可自定义形象、人格、语言预设与表达强度，角色和会话按独立 ID 隔离 |
| 情境对话 | 保守识别倾诉、情绪线索、玩笑与纠正；按当前情境动态组织提示词与原创表达示例 |
| 长期记忆 | 本地 SQLite 持久化、相关记忆召回、来源与确认状态；用户可纠正、忘记，不将推断冒充事实 |
| 记忆星海 | 原生 2.5D 交互可视化，重要记忆发光、核心记忆手动标记，支持缩放、旋转、搜索、筛选、时间回放 |
| 主动陪伴 | 可选本地问候、明确时间提醒、勿扰时段与频率控制；默认关闭非约定问候 |
| 桌宠与 UI | 可关闭的 9 状态动画桌宠、16 方向视线，深浅主题，聊天页面默认隐藏辅助面板 |
| 隐私 | 独立数据目录、密码加密备份、角色隔离；真实模型需明确配置和授权，API 密钥仅留在本次运行 |

![霜璃独立会话 · 深色主题](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-dark.png)

<details>
<summary>查看更多原生界面：浅色主题 / 角色小屋 / 角色创建与表达设置</summary>

### 浅色主题
![浅色主题](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-light.png)

### 按需打开小屋
![伙伴小屋](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-room.png)

### 语言风格编辑
![语言风格预设与调节](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-voice.png)

### 新会话
![新会话欢迎界面](https://raw.githubusercontent.com/Kal-tist-star/Priestess/c763afdd2c31570bf6ee6d0aba751541bb18f6fb/docs/desktop-v2-empty.png)

</details>

## 架构与工程实践

```mermaid
flowchart LR
    U[Qt 桌面对话与角色 UI] --> T[会话服务]
    T --> A[情境判断与表达策略]
    T --> R[角色范围内的记忆检索]
    R <--> D[(本地 SQLite)]
    A --> C[受限上下文组装]
    R --> C
    C --> P[授权的兼容模型 API]
    P --> V[结果校验与提交]
    V --> D
    D --> G[记忆星海]
    D --> S[本地提醒调度]
    V --> U
```

- **一次请求、明确提交**：正常对话只发起一次模型请求；流式回复、取消和失败分开处理，避免写入虚假成功。
- **记忆有据可查**：只召回当前角色和联系人范围内已确认、非敏感的有来源记忆。星海原始记录是可视化档案，不等同于模型上下文。
- **轻量表达**：使用角色卡、保守情境判断与少量相关样例；无需训练模型，不默认下载本地大模型。
- **可控与可移植**：独立 SQLite 数据目录，可加密备份与恢复至新目录。旧数据仅在用户明确选择备份副本后保守导入。

## 验证与复现

| 验证项 | 已确认结果 |
| --- | --- |
| 自动回归 | **80 项通过**（包含 Qt 交互、角色隔离、记忆管理、模拟 HTTP、备份与取消） |
| 星海数据 | **760 个节点**，由临时合成会话和记忆在实际 SQLite 与 Qt 渲染流程中生成 |
| Windows 运行 | 较早 2.0 候选版完成 Windows 11 原生启动及便携打包测试；本轮界面未重新实机验证 |
| 真实 AI | 真实模型输出质量、长期陪伴体验与最新 Windows 兼容性仍待实测 |

详细记录：[霜璃表达风格](https://github.com/Kal-tist-star/Priestess/blob/rebuild/v2-cloud/docs/V2-SHUANGLI.md) · [密集记忆星域](https://github.com/Kal-tist-star/Priestess/blob/rebuild/v2-cloud/docs/V2-FIELD.md) · [Windows 验证](https://github.com/Kal-tist-star/Priestess/blob/rebuild/v2-cloud/docs/V2-WINDOWS.md) · [完整 2.0 文档与源码](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2-cloud)。

## 快速运行

### 方式 A：无需安装，体验交互界面

1. 打开 [HTML 交互预览](docs/preview-v2.html)，点击 GitHub 的下载原始文件按钮，保存为 `preview-v2.html`。
2. 双击文件，用浏览器打开。试着与霜璃聊天、切换主题、创建角色或探索星海。
3. 此预览使用固定回复与虚构数据；不联网、不读写个人聊天、不调用模型，刷新即重置。它不是原生程序安装包。

### 方式 B：运行 2.0 原生应用

Windows 上准备 Python 3.12 或更高版本，打开 PowerShell：

```powershell
git clone --branch rebuild/v2-cloud --single-branch https://github.com/Kal-tist-star/Priestess.git
cd Priestess
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-v2.txt
.\.venv-v2\Scripts\python.exe run_v2.py
```

首次运行默认离线演示。若要使用真实模型，在设置中填写兼容接口地址、模型与密钥，明确阅读并接受发送范围和可能的 API 费用。安装与配置详见 [2.0 分支说明](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2-cloud)。

运行自动测试：

```powershell
.\.venv-v2\Scripts\python.exe -m unittest discover -s tests -p "test_v2_*.py" -v
```

## 版本与说明

- **2.0（候选版）**：[独立重建分支](https://github.com/Kal-tist-star/Priestess/tree/rebuild/v2-cloud)。当前使用的默认角色为霜璃，角色形象暂用已有素材占位。
- **1.x（历史版本）**：保留于 `main` 的原有代码。[历史 README](https://github.com/Kal-tist-star/Priestess/blob/4037a3d7e6dc13c2e369bf45bd3dfa21c4d2d4df/README.md) 记录旧版语音克隆、游戏陪玩与 QQ 组件，这些功能不能视为已迁移至 2.0。
- **开发方式**：个人项目，进行产品设计、交互原型、工程迭代与功能验证，开发中使用 AI 编程工具辅助。
- **版权与素材**：代码许可见 [LICENSE](LICENSE)。原游戏角色及其名称、世界观、语音和第三方素材权利归各自权利人；原有素材署名和许可保留。作品仅作个人学习和技术展示，不表示取得第三方素材商业使用或再分发授权，相关素材权利尚待核实。

---

<div align="center"><sub>把陪伴做得自然，把记忆做得可信。</sub></div>
