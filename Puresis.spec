# -*- mode: python ; coding: utf-8 -*-
# 路径全部相对 SPECPATH, 任意机器/用户可构建 (vosk DLL 动态定位)

import glob
import importlib.util
import os

ROOT = SPECPATH
_join = lambda *p: os.path.join(ROOT, *p)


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
    datas=[(_join('config', 'default_personas.py'), 'config'),
           (_join('config', 'persona_language_skills.py'), 'config'),
           (_join('config', 'settings.json'), 'config'),
           (_join('assets'), 'assets'),
           (_join('data', 'personas.json'), 'data'),
           (_join('data', 'chats.db'), 'data'),
           (_join('data', 'SenseVoiceSmall'), 'data/SenseVoiceSmall'),
           (_join('data', 'vosk-model-small-cn-0.22'), 'data/vosk-model-small-cn-0.22'),
           (_join('data', 'faster-whisper-small'), 'data/faster-whisper-small'),
           (_join('data', 'reference_audio'), 'data/reference_audio'),
           (_join('tesseract'), 'tesseract'),
           (_join('scripts', 'rvc_convert.py'), 'scripts')],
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
                   'src.services.cosyvoice_service', 'src.services.speech_synthesis',
                   'src.services.audio_routing_service', 'src.services.memory_service',
                   'src.services.audio_player', 'src.services.screen_service', 'src.services.game_service'],
    hookspath=[_join('hooks')],
    hooksconfig={},
    runtime_hooks=[_join('hooks', 'runtime_add_site_packages.py')],
    excludes=['onnxruntime', 'onnxruntime_gpu',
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
              'tkinter', 'tcl'],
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
          icon=[_join('assets', 'icon.ico')])

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True, name='Puresis')
