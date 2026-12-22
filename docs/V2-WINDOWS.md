# 普瑞赛斯 2.0 · Windows 独立验收（2026-12-22）

测试基线：`9435e9adeeae0647e2ffd3ad09085bef1624c9c5`。独立 checkout 和独立合成测试数据库；没有读取或修改旧聊天数据库，没有真实 AI API 请求。

| 核查 | 结果 |
|---|---|
| Windows 11 / Python 3.12 / Qt 6.11 / cryptography 46.0.7 | 通过 |
| 全量 v2 unittest（含 Qt offscreen、SQLite、mock SSE、角色隔离、备份/恢复） | 55/55，9.873 秒 |
| 真正 Windows Qt 平台原生窗体（源码运行，1360×840） | 打开且可见，退出成功 |
| 首窗耗时 / 运行内存（单次样本） | 0.71 秒 / 109.2 MiB RSS |
| 重模型依赖 | 未加载 torch、transformers、llama_cpp、whisper、sentence_transformers |
| PyInstaller 6.19.0 onedir Windows EXE | 打包成功，完整目录 135.7 MiB |
| EXE 隔离 offscreen 启动 | 退出码 0、生成截图与独立 SQLite、0.6 秒；包含 12 个桌宠资源 |
| EXE Windows 可见窗口 | 隐藏启动后的窗口句柄未取得；正常可见交互仍 **未核实** |

以上性能是用户 Windows 单次测试样本，不是跨设备或长期运行基准。真实模型对话质量、长期记忆跨天行为、原版真实数据迁移、原生语音与托盘长时运行均 **未核实**。EXE 为未签名便携候选，不是正式安装器，不含可选本地嵌入大模型。二进制仍仅保存在独立本地测试目录，未提交仓库。

## 复现打包

从仓库根目录在 PowerShell 执行（需要已有 Python 3.12、requirements-v2.txt 和 PyInstaller）：

```powershell
$root = (Get-Location).Path
$pack = Join-Path $root 'build-v2-portable'
New-Item -ItemType Directory -Path $pack -ErrorAction Stop | Out-Null
$assets = (Join-Path $root 'assets\v2') + ';assets/v2'
python -m PyInstaller --onedir --windowed --name PriestessV2 `
  --distpath (Join-Path $pack 'dist') `
  --workpath (Join-Path $pack 'build') --specpath $pack `
  --add-data $assets `
  --exclude-module torch --exclude-module transformers `
  --exclude-module sentence_transformers --exclude-module llama_cpp `
  --exclude-module whisper --exclude-module tensorflow `
  --exclude-module numpy --exclude-module scipy --exclude-module sklearn `
  --exclude-module matplotlib --exclude-module pandas `
  (Join-Path $root 'run_v2.py')
```

完整保留 `dist/PriestessV2` 文件夹（含 `_internal`），不能只移动 EXE 文件。测试时显式使用新的 `--data-dir`，不要指向旧程序目录。
