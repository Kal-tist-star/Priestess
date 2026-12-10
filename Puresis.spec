# -*- mode: python ; coding: utf-8 -*-
# 路径全部相对 SPECPATH, 任意机器/用户可构建 (vosk DLL 动态定位)

import glob
import importlib.util
import os

ROOT = SPECPATH
_join = lambda *p: os.path.join(ROOT, *p)

# ── 用户数据：默认**不打包**（2026-10-24）───────────────────────────────
# `data/chats.db` 与 `config/settings.json` 是**用户自己的东西**：前者是真实
# 聊天记录（本机实测 926 条消息 / 164 条记忆），后者含 DPAPI 加密的 API 密钥
# 密文。老版本直接 `_join('data','chats.db')` 打进包里 —— 于是任何一次
# "把 exe 发给别人试试"都等于把自己的聊天记录和凭据副本一起发了出去。
#
# DPAPI 绑定当前 Windows 账户，换台机器解不开密钥（那部分还行），但聊天记录
# 是明文 SQLite，谁都能读。
#
# 现在的口径:
#   · `PURESIS_USER_DATA=1` → 仍走老行为（打自己的包自用），build.py 的
#     `--with-user-data` 会显式设置它并打印警告；
#   · 否则这两个文件来自 `PURESIS_STAGING`（build.py 生成的干净副本：
#     空 schema 的库 + 脱敏的 settings.json）；
#   · 都没有 → 干脆不打进 datas。运行时 `main.py.setup_environment()` 会在
#     exe 旁建空目录、`StorageService` 自己建表，所以缺这两个文件**不会崩**，
#     只是首次启动没有历史记录 —— 这正是新装用户该有的样子。
_WITH_USER_DATA = os.environ.get("PURESIS_USER_DATA") == "1"
_STAGING = os.environ.get("PURESIS_STAGING") or ""
_PUBLIC = os.path.join(_STAGING, "public") if _STAGING and not _WITH_USER_DATA else None
if not _WITH_USER_DATA and (not _PUBLIC or not os.path.isdir(_PUBLIC)):
    raise SystemExit("请用 python scripts/build.py 生成公开发布所需的精选资源")
_CONTENT_ROOT = _PUBLIC or ROOT
_PERSONA_MODULES = ['config.default_personas', 'config.persona_language_skills'] if _PUBLIC else []

if _WITH_USER_DATA:
    _cfg_src = _join("config", "settings.json")
    _db_src = _join("data", "chats.db")
elif _STAGING:
    _cfg_src = os.path.join(_STAGING, "settings.json")
    _db_src = os.path.join(_STAGING, "chats.db")
else:
    _cfg_src = None
    _db_src = None

_personas_src = _join("data", "personas.json") if _WITH_USER_DATA else os.path.join(_STAGING, "personas.json")


def _user_data_datas():
    """用户数据那两条 datas —— 缺文件就不列，别让 PyInstaller 因找不到而中止。"""
    out = []
    if _cfg_src and os.path.exists(_cfg_src):
        out.append((_cfg_src, "config"))
    if _db_src and os.path.exists(_db_src):
        out.append((_db_src, "data"))
    if os.path.exists(_personas_src):
        out.append((_personas_src, "data"))
    return out



def _vosk_binaries():
    """定位 vosk 包内的 DLL(随安装位置变化, 不能硬编码)"""
    try:
        spec = importlib.util.find_spec('vosk')
        if spec and spec.submodule_search_locations:
            d = list(spec.submodule_search_locations)[0]
            found = [(p, 'vosk') for p in glob.glob(os.path.join(d, '*.dll'))]
            if found:
                return found
    except Exception:
        pass
    # 兜底: 用户级 site-packages
    import sysconfig
    cand = os.path.join(sysconfig.get_paths()['purelib'], 'vosk')
    return [(p, 'vosk') for p in glob.glob(os.path.join(cand, '*.dll'))]


a = Analysis(
    [_join('main.py')],
    pathex=[ROOT],
    binaries=_vosk_binaries(),
    datas=[(os.path.join(_CONTENT_ROOT, 'config', 'default_personas.py'), 'config'),
           (os.path.join(_CONTENT_ROOT, 'config', 'persona_language_skills.py'), 'config'),
           (os.path.join(_CONTENT_ROOT, 'assets'), 'assets'),
           (_join('data', 'SenseVoiceSmall'), 'data/SenseVoiceSmall'),
           (_join('data', 'vosk-model-small-cn-0.22'), 'data/vosk-model-small-cn-0.22'),
           (_join('data', 'faster-whisper-small'), 'data/faster-whisper-small'),
           (os.path.join(_CONTENT_ROOT, 'data', 'reference_audio'), 'data/reference_audio'),
           (_join('tesseract'), 'tesseract')] + _user_data_datas(),
    hiddenimports=['anthropic', 'openai', 'qasync', 'vosk',
                   'sounddevice', 'soundfile', 'edge_tts',
                   'pyautogui', 'psutil', 'pytesseract', 'PIL',
                   'faster_whisper', 'ctranslate2',
                   'src.core.api_client', 'src.core.chat_manager',
                   'src.models.config', 'src.models.persona', 'src.models.chat_message',
                   'src.gui.main_window', 'src.gui.chat_view',
                   'src.gui.memory_view', 'src.gui.sw_decor', 'src.gui.styles',
                   'src.utils.path_utils',
                   'src.services.storage_service', 'src.services.notification_service',
                   'src.services.voice_service', 'src.services.gpt_sovits_service',
                   'src.services.gpt_sovits_runtime',
                   'src.services.cosyvoice_service', 'src.services.speech_synthesis',
                   'src.services.memory_service',
                   'src.services.audio_player', 'src.services.screen_service', 'src.services.game_service',
                   # core 常驻链（2026-10-28）: `Puresis.exe --core` 从 main.py
                   # 顶部函数内 import puresis_core 转入；提醒链从
                   # src/core/chat_parts/post_reply_fanout.py 的函数内
                   # from ...services import reminders 进来。modulegraph 现在
                   # 跟得到 inline import，但哪天有人把它们挪进
                   # importlib.import_module / 字符串表，包会在无人察觉的情况
                   # 下丢掉整条功能链（不报错，只是提醒不响）—— 显式登记是
                   # 零成本保险（门禁: tests/test_build_packaging.py 的
                   # hiddenimports 覆盖用例）。dist/ 下 `_stale_1024_no_corehost`
                   # 就是这条缺口上一次咬人的现场。
                   'puresis_core', 'src.services.core_host',
                   'src.services.reminders', 'src.services.future_tasks',
                   'src.services.permissions', 'src.services.skills',
                   'src.services.proactive_peers', 'src.services.qzone_requests',
                   'src.tools.builtin_reminder', 'src.tools.builtin_future_task',
                   'src.tools.builtin_skills', 'src.tools.builtin_qzone'],
    hookspath=[_join('hooks')],
    hooksconfig={},
    runtime_hooks=[_join('hooks', 'runtime_add_site_packages.py')],
    excludes=['onnxruntime', 'onnxruntime_gpu',
              # pyarrow 家族（2026-10-24 实测）: 源里**没有任何模块 import 它们**,
              # 是 pyinstaller-hooks-contrib 见磁盘上装着 `datasets` 就顺手去
              # collect pyarrow 的子模块。collect_submodules('pyarrow') 会真
              # import 一遍 `pyarrow.parquet`, 那一步在 16GB 机器上直接
              #   `CRITICAL: Failed to collect submodules ... command terminated
              #    unexpectedly (exit code: 3221226505)`  ← 0xC0000409 栈溢出
              # 连续两次复现（92.5s / 92.7s 同一处），所以不是偶发。
              # 排除后 import 会落回系统 site-packages（runtime hook 已把系统
              # site-packages 加进 sys.path），与 llama_cpp 的取舍一致。
              'pyarrow', 'pyarrow.config', 'pyarrow.parquet', 'pyarrow.dataset', 'pyarrow.compute',
              'polars', 'datasets',
              # 可选的数据分析链。普瑞塞斯入口不使用这两个模块，
              # Windows 依赖扫描实测停在 umap 导入触发的 Numba 编译。
              'umap', 'pynndescent',
              # llama_cpp 必须排除, 否则打出来的包**启动即崩**（2026-10-20 实测）:
              # PyInstaller 会把 llama_cpp 的 .py 塞进 PYZ, 但没有任何 hook 去收集
              # llama_cpp/lib/*.dll（CUDA 轮子里是 ggml-base/ggml-cpu/ggml-cuda/
              # llama/mtmd ≈ 900MB）。于是 `llama_cpp._ctypes_extensions` 会去算
              # `_internal/llama_cpp/lib` 这个并不存在的目录, add_dll_directory
              # 直接抛 `FileNotFoundError: [WinError 3]`；又因为它不是 ImportError,
              # 当时 local_llm.py 的 `except ImportError` 接不住 → 主窗口还没建就退出。
              # 排除之后 import 会落回系统 site-packages（runtime hook 已把系统
              # site-packages 加进 sys.path），DLL 与 torch\lib 的 cudart/cublas
              # 都还在原位, 本地推理照常可用。
              'llama_cpp', 'llama_cpp.llama_cpp', 'llama_cpp._ctypes_extensions',
              'llama_cpp.llama_chat_format', 'llama_cpp.mtmd_cpp',
              # Qt6 迁移后必须显式排除 PyQt5 全家: qasync 与 pyperclip 的源码里都有
              # `import PyQt5` 分支, PyInstaller 的 modulegraph 不看运行期条件、
              # 一律照扫, 扫到就执行 hook-PyQt5 —— 而 hook-PyQt6 已跑过, PyInstaller
              # 遇到第二套 Qt 绑定会直接中止("multiple Qt bindings")。
              'PyQt5', 'PyQt5.QtCore', 'PyQt5.QtGui', 'PyQt5.QtWidgets',
              'lightning', 'torch', 'torchaudio', 'torchvision', 'transformers',
              'tensorflow', 'keras', 'modelscope', 'matplotlib', 'pandas', 'scipy',
              'scikit-learn', 'jupyter', 'jedi', 'ipython', 'pip', 'nose', 'pytest',
              'tkinter', 'tcl', *_PERSONA_MODULES],
    noarchive=False,
    optimize=0,
)
# ---- 过滤系统 DLL ----
_SYSTEM_DLL_BLACKLIST = {
    'api-ms-win-core-console-l1-1-0.dll', 'api-ms-win-core-datetime-l1-1-0.dll',
    'api-ms-win-core-debug-l1-1-0.dll', 'api-ms-win-core-errorhandling-l1-1-0.dll',
    'api-ms-win-core-file-l1-1-0.dll', 'api-ms-win-core-file-l2-1-0.dll',
    'api-ms-win-core-handle-l1-1-0.dll', 'api-ms-win-core-heap-l1-1-0.dll',
    'api-ms-win-core-libraryloader-l1-1-0.dll', 'api-ms-win-core-memory-l1-1-0.dll',
    'api-ms-win-core-processenvironment-l1-1-0.dll', 'api-ms-win-core-processthreads-l1-1-0.dll',
    'api-ms-win-core-string-l1-1-0.dll', 'api-ms-win-core-synch-l1-1-0.dll',
    'api-ms-win-core-sysinfo-l1-1-0.dll', 'api-ms-win-core-timezone-l1-1-0.dll',
    'api-ms-win-core-util-l1-1-0.dll',
    'api-ms-win-crt-conio-l1-1-0.dll', 'api-ms-win-crt-convert-l1-1-0.dll',
    'api-ms-win-crt-environment-l1-1-0.dll', 'api-ms-win-crt-filesystem-l1-1-0.dll',
    'api-ms-win-crt-heap-l1-1-0.dll', 'api-ms-win-crt-locale-l1-1-0.dll',
    'api-ms-win-crt-math-l1-1-0.dll', 'api-ms-win-crt-runtime-l1-1-0.dll',
    'api-ms-win-crt-stdio-l1-1-0.dll', 'api-ms-win-crt-string-l1-1-0.dll',
    'api-ms-win-crt-time-l1-1-0.dll', 'ucrtbase.dll', 'VCOMP140.DLL',
}
a.binaries = [(name, path, typ) for (name, path, typ) in a.binaries if name not in _SYSTEM_DLL_BLACKLIST]

pyz = PYZ(a.pure)

exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='Puresis',
          debug=False, strip=False, upx=True, console=False,
          icon=[os.path.join(_CONTENT_ROOT, 'assets', 'icon.ico')])

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name='Puresis')
