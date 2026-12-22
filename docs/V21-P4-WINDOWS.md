# 2.1 P4：Windows x64 便携候选验收

## 本次结果（2026-12-23）

Windows 真实本机运行，Qt 原生 offscreen；所有记录为独立合成数据，不读取旧项目、不使用 API Key。此候选不合并 main 或 2.0 分支，无公开二进制发布。

![本次实际便携 EXE 首次启动截图](v21-p4-windows-preview.jpg)

| 检查 | 实测 |
| --- | --- |
| 新版自动测试 | 171/171，通过 |
| 三次独立数据目录首次启动至截图 | 0.416, 0.357, 0.333 秒 |
| 默认便携数据目录首次启动 | 0.332 秒；EXE 同目录数据库校验 ok |
| 空闲持续时间（含重启检查） | 301.8 秒；146 次采样 |
| 空闲物理内存工作集（进程及子进程） | 中位 63.45 MiB；峰值 63.5 MiB |
| 空闲 CPU（相对一个逻辑核心） | 中位 0.0%；采样峰值 0.8% |
| 观察到的进程互联网连接数 | 最大 0 |
| 相同目录重复启动 | 正确拒绝 |
| 正常退出、SQLite 完整性、重启 | 全部通过；重启截图 0.257 秒 |
| 清洁便携文件夹 | 151.74 MiB；307 文件 |
| 压缩包 | 68.31 MiB；CRC 与 EXE 内容 SHA256 一致 |

主机：Windows x64、16 逻辑核、内存 16116 MiB，Python 3.12.0、PyQt6 6.11.0、PyInstaller 6.19.0。启动时间为测试模式到 PNG 生成，非真实桌面首屏计时；CPU 是采样值，不是瞬间峰值。空闲数据不代表模型对话/星海密集操作的负载。

## 修复与隔离

- 使用独立便携数据目录，源代码运行仍使用 PriestessV21 独立用户目录；不迁移旧数据。同数据目录由 QLockFile 防止重复启动。
- 固定之前的合成场景文件 LF 换行，解决 Windows Git 自动 CRLF 导致冻结校验失败；原始场景内容不变。
- 初次打包虽启动成功，离屏字体显示为方块，拒绝该候选。第二次使用官方原版 OFL Noto Sans CJK SC 字体，注册并检查中文、ASCII 字形，兼容菱形标记。171 项测试及最终 EXE 截图验收通过。
- 便携构建排除大型 ML 依赖与 Qt WebEngine；不含模型、密钥、聊天记录、旧项目或测试数据库。可选本地嵌入模型不在便携候选中。
- [官方固定版本 Noto Sans CJK SC](https://github.com/notofonts/noto-cjk/blob/523d033d6cb47f4a80c58a35753646f5c3608a78/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf) 与 [SIL OFL 许可](https://github.com/notofonts/noto-cjk/blob/523d033d6cb47f4a80c58a35753646f5c3608a78/LICENSE) 随构建下载并校验 Git blob，且随包附带许可；字体不提交到仓库。字体 SHA256：2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b。
- 本次私人候选压缩包 SHA256：`147038edcba161c882bd810f275b428648224ffba5496375f40bce6d7cbbf25c`；EXE SHA256：`8775708b72f4f18b76208e8cc5af5edb51a67e8066dcc681252f486839c0d249`。

## 复现（Windows x64，Python 3.12.0）

在独立 2.1 源码目录执行；输出及验收目录必须是新目录。脚本首次需下载固定官方字体，安装依赖需正常网络。

```powershell
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-v21-win64.lock.txt
.\.venv-v2\Scripts\python.exe scripts/prepare_v21_fonts.py
$env:QT_QPA_PLATFORM="offscreen"
.\.venv-v2\Scripts\python.exe -m unittest discover -s tests -p "test_v2*.py"
.\.venv-v2\Scripts\python.exe scripts/build_v21_portable.py --output-root ..\p4-build
.\.venv-v2\Scripts\python.exe scripts/verify_v21_portable.py --exe ..\p4-build\dist\PriestessV21\PriestessV21.exe --scratch ..\p4-verify --seconds 300
```

## 仍未核实

可见 Windows 桌面及系统托盘实际交互、休眠/唤醒、连续数天陪伴、真实用户主观人格/记忆体验、长期 API 使用及真实模型异常占用、第三方图像/IP 与 Qt 等依赖的正式公开分发许可。此版未签名，私人测试，不是公开正式发布；不关闭系统安全防护。建议先按随包使用说明打开离线演示，再自行启用 DeepSeek 测试，关注自然性、打扰频次、记忆纠错和长会话。
