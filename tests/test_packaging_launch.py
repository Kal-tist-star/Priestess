"""打包可启动性门禁 — 只读位置/低权限下也必须能起来

**为什么单独一个文件**：这一批的全部缺陷都只在"打包版 + 非提权 + 目录不可写"
时出现，本仓的测试全在开发树里跑，天然照不到。它们各自的后果又都是**整程序起不来**
（不是某个功能降级），所以必须钉死在门禁里。

2026-10-20 实测的事故链（真机复现，不是推测）：
`dist/Puresis/Puresis.exe` 双击启动 → 弹 `Unhandled exception in script` →
`Failed to execute script 'main' due to unhandled exception:
[WinError 5] 拒绝访问。: '...\\dist\\Puresis\\_internal\\logs'` → 退出码 1。

根因有三层，本文件逐层覆盖：

1. `src/utils/logger.py:_setup_root_logger()` 在 `RotatingFileHandler(...)` 上抛
   `PermissionError`。它在**模块 import 期**被 `get_logger(__name__)` 调用 ——
   于是"日志目录不可写"升级成"程序无法启动"。
2. `project_root()` 在 frozen 下返回 `sys._MEIPASS`（`_internal/`，PyInstaller 的
   **只读资源区**），而 `main.py` 只往 exe 旁建目录 → **两套应用根**：日志写
   `_internal/logs`（不可写）、数据库/记忆写 exe 旁 `data/`。同一个进程两处根，
   排查时"日志说在 A、数据在 B"。
3. `main.py` 的 setup_environment 用 `copytree` 把 `_internal/data`（含
   SenseVoiceSmall 896MB + faster-whisper-small 464MB + vosk 65MB = 1.4GB）与
   `assets`（111MB）整份复制到 exe 旁 → dist 膨胀到 4.4GB，首次启动卡 30s+，
   且复制出来的那份**没人读**（voice_service 有自己的 `_data_dir()` 回落）。
"""

import ast
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
LOGGER_PY = ROOT / "src" / "utils" / "logger.py"
PATH_UTILS_PY = ROOT / "src" / "utils" / "path_utils.py"
MAIN_PY = ROOT / "main.py"


# ── 1. 日志 handler：目录不可写必须降级，不许抛 ────────────────────────

_FROZEN_BAD_DIR = textwrap.dedent(
    '''
    """模拟打包版：日志目录不可写（低权限往高完整性 _internal/ 写）"""
    import sys, types, pathlib

    # 伪装成 PyInstaller 打包进程：project_root() 会走 frozen 分支
    sys.frozen = True
    sys.executable = str(pathlib.Path(r"{exe}"))
    sys._MEIPASS = r"{meipass}"

    # 把临时目录也指到一个不可写的占位，确保"两级回落"都失败
    import tempfile
    tempfile.tempdir = r"{no_write}"

    from src.utils.logger import get_logger, active_log_path
    get_logger("probe")
    get_logger("probe").info("hello")
    print("LOGGER_OK")
    print("ACTIVE", active_log_path())
    '''
)


def _run_probe(tmp_path: Path, body: str, timeout: int = 120):
    script = tmp_path / "probe.py"
    script.write_text(body, encoding="utf-8")
    env = {"PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1",
           "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    import os
    env = dict(os.environ, **env)
    return subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=timeout,
        encoding="utf-8", errors="replace", env=env,
    )


def test_logger_survives_unwritable_log_dir(tmp_path):
    """最硬的一条：日志目录不可写时 import 与打日志都必须活着

    这条如果红了，打包版在只读位置/低权限下**启动即崩**，窗口都建不出来。
    """
    # 造一个"存在且不可写"的目录：建好之后把路径本身当文件用是行不通的，
    # 这里直接指向一个**文件**当目录 —— mkdir 必失败（Windows/Linux 一致）。
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x", encoding="utf-8")
    meipass = blocker / "internal"          # blocker 是文件 → 其下任何目录都不可建

    body = _FROZEN_BAD_DIR.format(
        exe=str(tmp_path / "Puresis.exe"),
        meipass=str(meipass),
        no_write=str(blocker / "temp"),
    )
    proc = _run_probe(tmp_path, body)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"日志目录不可写不该打死进程：\n{out[-3000:]}"
    assert "LOGGER_OK" in out, out[-3000:]


def test_logger_falls_back_to_temp_dir(tmp_path):
    """项目根 logs/ 不可写时，必须降级到别的**可写**落点并写进 active_log_path()

    "日志静默消失"和"程序起不来"是两种故障；前者更难查。所以要有一个能被
    程序自己念出来的落点（active_log_path）。

    降级顺序是 `<应用根>/logs` → `%LOCALAPPDATA%/Puresis/logs` →
    `%APPDATA%/Puresis/logs` → `<临时目录>/Puresis/logs`。这条测试**不钉死**
    最终落在哪一级（开发机上 LOCALAPPDATA 通常可写，绿色部署才轮到临时目录），
    只钉两件真正重要的事：① 不是那个不可写的主落点；② 文件真的被创建了。
    钉死"必须在临时目录"会在任何能写 LOCALAPPDATA 的机器上假红。
    """
    logs_blocker = tmp_path / "root" / "logs"
    logs_blocker.parent.mkdir(parents=True)
    logs_blocker.write_text("blocker", encoding="utf-8")   # logs 是个文件 → mkdir 失败
    fake_local = tmp_path / "localappdata"

    body = textwrap.dedent(
        f'''
        import os, sys, pathlib, tempfile
        # 本探针自建临时应用根、用户目录和回落路径。继承 pytest 的数据根
        # 会直接绕过下方故意设置的不可写 logs 文件。
        os.environ.pop("PURESIS_DATA_ROOT", None)
        # 把用户目录也钉进 tmp，避免这条测试真的往 %LOCALAPPDATA% 里写日志
        os.environ["LOCALAPPDATA"] = {str(fake_local)!r}
        os.environ["APPDATA"] = {str(fake_local / "roaming")!r}
        sys.frozen = True
        sys.executable = {str(tmp_path / "root" / "Puresis.exe")!r}
        sys._MEIPASS = {str(tmp_path / "root" / "internal")!r}
        tempfile.tempdir = {str(fake_local / "temp")!r}

        from src.utils import path_utils
        # project_root() 会返回 exe 旁 = tmp/root，其下 logs 是文件 → 主落点必败
        from src.utils.logger import get_logger, active_log_path
        get_logger("probe").info("hello")
        p = active_log_path()
        print("ACTIVE", p)
        print("OFF_PRIMARY", p is not None and {str(logs_blocker)!r} not in p)
        print("UNDER_TMPROOT", p is not None and {str(tmp_path)!r} in p)
        print("FILE_EXISTS", p is not None and pathlib.Path(p).exists())
        '''
    )
    proc = _run_probe(tmp_path, body)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-3000:]
    assert "OFF_PRIMARY True" in out, (
        "主日志目录不可写时仍返回了那个落点（日志会静默丢失），实际：\n" + out[-3000:]
    )
    assert "UNDER_TMPROOT True" in out, out[-3000:]
    assert "FILE_EXISTS True" in out, (
        "降级落点只是字符串，日志文件根本没建出来：\n" + out[-3000:]
    )


def test_logger_never_raises_from_file_handler_creation():
    """静态钉住：开文件 handler 的那段必须捕获 OSError

    `PermissionError` 是 `OSError` 的子类。这里不查具体行号（那段会重排），
    只要求 `_open_file_handler` 体内存在 `except ... OSError` —— 把 except 收窄
    成别的类型就等于把这个 bug 放回去了。
    """
    tree = ast.parse(LOGGER_PY.read_text(encoding="utf-8"))
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == "_open_file_handler"), None)
    assert fn is not None, "logger.py 里找不到 _open_file_handler（改造后请同步本门禁）"
    caught = []
    for node in ast.walk(fn):
        if isinstance(node, ast.ExceptHandler) and node.type is not None:
            caught.append(ast.unparse(node.type))
    joined = " ".join(caught)
    assert "OSError" in joined, (
        f"_open_file_handler 必须捕获 OSError（PermissionError 的父类），实际捕获：{caught}"
    )


def test_logger_candidate_dirs_survive_missing_tempdir(tmp_path):
    """没有可用临时目录时，`_candidate_log_dirs()` 不许把异常抛给调用方

    坑很隐蔽：`tempfile.gettempdir()` 在**一个可写临时目录都没有**的机器上
    直接抛 `FileNotFoundError`。它在**生成器**里被 yield，一次迭代一次求值 ——
    调用方的 `try` 包住的是 `d.mkdir()`，包不到生成器取值，于是异常穿透成
    import 期崩溃。2026-10-20 在本机实测栽过（改 logger 时自己引入的）。
    """
    body = textwrap.dedent(
        '''
        import sys, tempfile
        from src.utils import logger as L

        def boom():
            raise FileNotFoundError(2, "No usable temporary directory found")
        tempfile.gettempdir = boom

        dirs = list(L._candidate_log_dirs())
        print("DIRS_OK", len(dirs))
        fh, info = L._open_file_handler()     # 也必须活着返回
        print("HANDLER_OK", fh is not None or info is not None)
        '''
    )
    proc = _run_probe(tmp_path, body)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"生成器把 gettempdir 的异常抛了出来：\n{out[-3000:]}"
    assert "DIRS_OK" in out, out[-3000:]
    assert "HANDLER_OK" in out, out[-3000:]


def test_main_pins_usable_tempdir_before_third_party_imports(tmp_path):
    """`main.py` 必须在 import 第三方包之前把临时目录兜底好

    否则 torch / PyQt / logging 的初始化链里任何一个 `tempfile` 调用都会在
    import 期抛 `FileNotFoundError`，打包版弹窗即死。两件事都要钉：
    ① 静态：兜底调用点必须早于 PyQt6 导入；
    ② 动态：在"没有临时目录"的进程里跑 `ensure_usable_tempdir()`，它必须
       真的钉出一个**可写**目录（不是返回一个看着像路径的字符串）。
    """
    src = MAIN_PY.read_text(encoding="utf-8-sig")
    call_at = src.index("_ensure_usable_temp()")
    guard = src.index("from PyQt6.QtWidgets import QApplication")
    assert call_at < guard, (
        "main.py 里临时目录兜底的调用必须早于 PyQt6 导入 —— "
        "否则三方库初始化时 tempfile 仍会炸"
    )

    body = textwrap.dedent(
        f'''
        import os, sys, tempfile
        from pathlib import Path

        # 让"默认临时目录"彻底不可用（真机上的形态就是抛异常，不是返回空）
        def boom(*a, **k):
            raise FileNotFoundError(2, "No usable temporary directory found")
        tempfile.gettempdir = boom
        tempfile.tempdir = None

        # 模拟"用户目录可写、系统目录不可写"的普通机器：
        # 本仓 CI 跑在低完整性令牌下，连 %LOCALAPPDATA% 都写不了，
        # 那种机器上兜底确实无处可落 —— 这里要测的是**分支逻辑**，
        # 所以给它一个真实可写的候选。
        os.environ["LOCALAPPDATA"] = {str(tmp_path / "appdata")!r}
        Path({str(tmp_path / "appdata")!r}).mkdir(parents=True, exist_ok=True)

        from src.utils.path_utils import ensure_usable_tempdir
        d = ensure_usable_tempdir()
        print("PINNED", d)
        assert d, "没钉出可用临时目录"
        p = Path(d)
        assert p.is_dir(), f"钉出来的目录不存在：{{d}}"
        probe = p / "probe.tmp"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
        assert tempfile.tempdir == d, f"tempfile.tempdir 没被钉住：{{tempfile.tempdir}}"
        print("WRITABLE True")
        '''
    )
    proc = _run_probe(tmp_path, body)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-3000:]
    assert "WRITABLE True" in out, out[-3000:]


def test_main_dot_py_calls_tempdir_guard_at_column_zero():
    """静态钉住 `main.py` 里兜底调用不带缩进（模块顶层，import 期就执行）"""
    src = MAIN_PY.read_text(encoding="utf-8-sig")
    lines = src.splitlines()
    hits = [ln for ln in lines if ln.strip() == "_ensure_usable_temp()"]
    assert hits, "main.py 里找不到 _ensure_usable_temp() 的调用"
    assert any(ln == "_ensure_usable_temp()" for ln in hits), (
        "该调用必须在模块顶层（不能缩进在函数里），否则 import 期不生效"
    )


# ── 2. 应用根：frozen 下只有一处 ──────────────────────────────────────

def test_project_root_in_frozen_mode_is_beside_exe(tmp_path):
    """frozen 下 project_root() 必须是 exe 所在目录，**不是** _internal

    返回 `_MEIPASS` 会让写盘类模块（logger / storage / memories）指向只读资源区，
    而 main.py 只往 exe 旁建目录 —— 两套根就是这么来的。
    """
    exe = tmp_path / "Puresis.exe"
    exe.write_text("", encoding="utf-8")
    internal = tmp_path / "_internal"
    (internal / "data").mkdir(parents=True)

    body = textwrap.dedent(
        f'''
        import sys
        sys.frozen = True
        sys.executable = {str(exe)!r}
        sys._MEIPASS = {str(internal)!r}
        from src.utils.path_utils import project_root, bundle_root
        print("ROOT", project_root())
        print("BUNDLE", bundle_root())
        '''
    )
    proc = _run_probe(tmp_path, body)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-3000:]
    assert f"ROOT {tmp_path}" in out, (
        f"frozen 下 project_root() 应当是 exe 所在目录 {tmp_path}，实际：\n{out[-3000:]}"
    )
    assert f"BUNDLE {internal}" in out, (
        "只读资源根应当另给一个 bundle_root()，别再让 project_root() 兼任"
    )


def test_no_module_writes_through_meipass_directly():
    """除 path_utils 外，src/ 下不许再有 `sys._MEIPASS` 的**代码级**引用

    手写 `sys._MEIPASS` 等于绕开 `bundle_root()`，下次改路径规则又漏一处。
    用 AST 取 `Attribute` 节点而不是字符串匹配 —— 注释里提到 `_MEIPASS`
    是说明文字（解释"为什么不再用它"），不该算违规。
    """
    offenders = []
    for py in (ROOT / "src").rglob("*.py"):
        rel = py.relative_to(ROOT).as_posix()
        if rel == "src/utils/path_utils.py":      # 就是这个函数的正当实现
            continue
        tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Attribute) and node.attr == "_MEIPASS"
                    and isinstance(node.value, ast.Name) and node.value.id == "sys"):
                offenders.append(f"{rel}:{node.lineno}")
    # config.py 与 audio_player.py 都曾各写一份，统一收到 bundle_root() 之后
    # **一个都不该剩** —— 哪天加了会在这里红，而不是等打包版路径出错。
    assert offenders == [], (
        f"这些位置仍在代码里用 sys._MEIPASS：{offenders}。请改用 path_utils.bundle_root()"
    )


def test_config_reads_bundled_settings_via_bundle_root():
    """config 的打包内只读候选必须走 bundle_root()（统一入口）"""
    src = (ROOT / "src" / "models" / "config.py").read_text(encoding="utf-8")
    assert "bundle_root" in src, (
        "config.py 仍在用裸 sys._MEIPASS —— 换成 path_utils.bundle_root()"
    )


# ── 3. 打包启动不许复制大模型 ────────────────────────────────────────

def test_setup_environment_skips_large_model_copies():
    """main.py 复制 _internal → exe 旁时，必须把大模型目录排除掉

    实测体积：SenseVoiceSmall 896.5MB + faster-whisper-small 463.7MB +
    vosk-model-small-cn-0.22 65.1MB = 1.4GB；assets 另 111MB。整份 copytree 让
    dist 长到 4.4GB，首次启动卡 30s+，而复制出来的那份没人读。
    """
    src = MAIN_PY.read_text(encoding="utf-8-sig")
    assert "ignore_patterns" in src, (
        "setup_environment 的 copytree 没带 ignore —— 会把 1.4GB 模型复制一份"
    )
    for name in ("SenseVoiceSmall", "faster-whisper", "vosk-model", "huggingface_cache"):
        assert name in src, f"ignore_patterns 里漏了 {name}"


def test_voice_service_keeps_internal_fallback():
    """大模型不复制之后，voice_service 的 `_internal/` 回落就是**唯一**活路

    这条防的是"顺手清理死代码"把回落删掉 —— 删了之后 whisper/vosk 在打包版里
    直接找不到模型，而开发模式（没有 _internal/）测不出来。
    """
    src = (ROOT / "src" / "services" / "voice_service.py").read_text(encoding="utf-8")
    assert '"_internal"' in src or "'_internal'" in src, (
        "voice_service 的 _data_dir() 必须保留 _internal/ 回落"
    )
    # 三个大模型路径都必须经 _data_dir()，不能写死 _BASE / "data" / ...
    for var, pat in (
        ("_WHISPER_MODEL_SRC", 'data/faster-whisper-small'),
        ("_SENSEVOICE_MODEL_SRC", 'data/SenseVoiceSmall'),
    ):
        assert f'{var} = _data_dir("{pat}")' in src, (
            f"{var} 没走 _data_dir() —— 打包版会指向不存在的 exe 旁目录"
        )


# ── 4. spec 侧的两条硬约束（回归防线） ──────────────────────────────

def test_spec_excludes_second_qt_binding():
    """spec 必须排除 PyQt5 全家（qasync/pyperclip 源码里有 import PyQt5 分支）

    PyInstaller 的 modulegraph 不看运行期条件，扫到就执行 hook-PyQt5；
    而 hook-PyQt6 已经跑过 → "multiple Qt bindings" 直接中止构建。
    """
    spec = (ROOT / "Puresis.spec").read_text(encoding="utf-8")
    for name in ("'PyQt5'", "'PyQt5.QtCore'", "'PyQt5.QtGui'", "'PyQt5.QtWidgets'"):
        assert name in spec, f"Puresis.spec 的 excludes 里缺 {name}"


def _spec_excludes() -> set:
    """从 Puresis.spec 里解析出真实的 excludes 集合（**排除注释里的文字**）

    这一点踩过一次：第一版门禁用 `"'pyarrow'" in spec` 判存在，结果注释里那句
    `collect_submodules('pyarrow')` 就把它满足了 —— 把真正那一行删掉门禁照样绿。
    """
    tree = ast.parse((ROOT / "Puresis.spec").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "excludes":
            for elt in getattr(node.value, "elts", []):
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    names.add(elt.value)
    return names


def test_spec_excludes_pyarrow_family():
    """spec 必须排除 pyarrow/polars/datasets（它们谁都没 import，却会炸构建）

    2026-10-24 实测：机器上装着 `datasets`，pyinstaller-hooks-contrib 就顺手去
    `collect_submodules('pyarrow')`；那一步会真 import `pyarrow.parquet`，然后在
    Analysis 阶段
        CRITICAL: Failed to collect submodules for 'pyarrow.parquet'
        ... command terminated unexpectedly (exit code: 3221226505)
    3221226505 = 0xC0000409（栈缓冲溢出/快速失败）。连续两次复现（92.5s / 92.7s，
    同一处），不是偶发；源码里对这三个包 0 引用（AST 扫过），排除不掉任何功能。
    """
    excludes = _spec_excludes()
    for name in ("pyarrow", "polars", "datasets"):
        assert name in excludes, (
            f"Puresis.spec 的 excludes 里缺 {name} —— "
            "装了这个包的环境上构建会以 0xC0000409 崩在 Analysis 阶段"
        )


def test_spec_excludes_nothing_the_source_imports():
    """排除清单不能误伤源码真用到的包（尤其 pyarrow 这种"长得像但没用"的）

    这条与上一条是一对：上一说"必须排"，这一说"排之前先确认真的没人用"。
    """
    excludes = {n.split(".")[0] for n in _spec_excludes()}
    used = set()
    for py in list((ROOT / "src").rglob("*.py")) + [ROOT / "main.py"]:
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8", errors="replace"))):
            if isinstance(node, ast.Import):
                for a in node.names:
                    used.add(a.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                used.add(node.module.split(".")[0])
    # 历史上这批被排除是有据可查的：llama_cpp 有 hook 崩、PyQt5 撞 Qt 绑定、
    # torch/transformers 是几百 MB 且不进包。它们都出现在源码里，但排除是对的。
    KNOWN_INTENTIONAL = {
        "llama_cpp", "PyQt5", "torch", "torchaudio", "torchvision",
        "transformers", "pip", "pytest",
    }
    clash = (excludes & used) - KNOWN_INTENTIONAL
    assert not clash, f"spec 排除了源码真在 import 的包（运行时会 ImportError）: {sorted(clash)}"


def test_spec_keeps_console_false():
    """打包 exe 必须是 GUI 子系统（console=True 会弹黑框）

    与 `logger.py` 的 `sys.stdout or sys.stderr` 那条是一对：console=False 时
    两个流都是 None，挂 StreamHandler(None) 会在每条日志上抛 AttributeError
    （被 logging 内部吞掉 → 日志静默丢失）。
    """
    spec = (ROOT / "Puresis.spec").read_text(encoding="utf-8")
    assert "console=False" in spec
    src = LOGGER_PY.read_text(encoding="utf-8")
    assert "sys.stdout or sys.stderr" in src, (
        "console=False 的 exe 里 sys.stdout 是 None，必须回落 stderr"
    )
