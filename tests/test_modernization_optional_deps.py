"""可选依赖降级门禁 — 本地推理层不可用时不许拖垮整个程序

**为什么单独一个门禁文件**：`llama-cpp-python` 是可选层（本地 GGUF 推理、
本地 VLM 都靠它）。它的两种"不可用"形态不一样：

- 没装包 → `ModuleNotFoundError`（ImportError 的子类）
- 装了但 DLL 加载失败 → **`RuntimeError`**（不是 ImportError）

旧写法 `except ImportError` 只接得住第一种。实测本机（0.3.36 CUDA 轮子，
`ggml-cuda.dll` 依赖 torch\\lib 里的 cudart/cublas）在不预加载 torch\\lib 时，
`from src.core import local_llm` 会抛 RuntimeError **直接打死进程** ——
于是"本地模型是可选功能"这句话在代码里是假的：用户不想要本地模型，
也得先把它修好才能启动 GUI。

这类回归没有任何运行时反馈（只有用户报"打不开"），所以钉成门禁。
"""

import ast
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.core import local_llm


ROOT = Path(__file__).resolve().parents[1]
LOCAL_LLM = ROOT / "src" / "core" / "local_llm.py"


# ── 静态：捕获的异常类型 ────────────────────────────────────────────

def _import_guard_handler_types(path: Path) -> list[str]:
    """取出 `try: from llama_cpp import ...` 那个 Try 节点的 handler 异常名"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        imports_llama = any(
            isinstance(n, ast.ImportFrom) and (n.module or "").startswith("llama_cpp")
            for n in ast.walk(node)
        )
        if not imports_llama:
            continue
        names = []
        for h in node.handlers:
            if h.type is None:
                names.append("BaseException")            # 裸 except
            elif isinstance(h.type, ast.Name):
                names.append(h.type.id)
            else:
                # 元组写法的 except (A, B): 逐项取
                names.extend(e.id for e in getattr(h.type, "elts", []) if isinstance(e, ast.Name))
        return names
    pytest.fail("local_llm.py 里找不到 `from llama_cpp import ...` 的 try 块")
    return []


def test_llama_import_guard_catches_more_than_import_error():
    """必须宽捕获 —— RuntimeError（DLL 加载失败）不是 ImportError

    这条断言是纯静态的，所以它不会受"本机恰好装得好"影响：换台机器、
    换个轮子，结论不变。
    """
    caught = set(_import_guard_handler_types(LOCAL_LLM))
    assert caught, "llama_cpp 的 import 没有任何异常保护"
    wide = {"Exception", "BaseException"}
    assert caught & wide, (
        f"llama_cpp 的 import 只捕获了 {sorted(caught)}。"
        "必须至少捕获 Exception：DLL 加载失败抛的是 RuntimeError，"
        "漏掉它会让可选依赖直接打死进程。"
    )


def test_module_exposes_import_failure_reason():
    """失败原因要留得下来 —— 否则用户只看到"不可用", 不知道该修什么"""
    assert hasattr(local_llm, "_LLAMA_IMPORT_ERROR"), (
        "local_llm 要记下导入失败的原因，供 LocalLLM 报错时展示"
    )
    err = local_llm._LLAMA_IMPORT_ERROR
    assert isinstance(err, str)
    # 二者必居其一：要么可用(则原因为空), 要么不可用(则原因非空)
    if local_llm.LLAMA_AVAILABLE:
        assert err == "", f"可用却记了失败原因: {err!r}"
    else:
        assert err, "不可用却没记失败原因"


def test_local_llm_error_message_mentions_how_to_fix():
    """报错文本要给出可执行的修复路径（含 cu124 轮子源）"""
    src = LOCAL_LLM.read_text(encoding="utf-8")
    assert "_LLAMA_IMPORT_ERROR" in src
    # 让人能照抄的一条命令
    assert "extra-index-url" in src, "报错里要带 CUDA 轮子的安装命令"
    assert "cu124" in src


# ── 运行时：DLL 坏掉时进程仍能活下去 ─────────────────────────────────

_STUB = textwrap.dedent(
    '''
    import sys, types

    # 造一个"装了但 DLL 加载不起来"的 llama_cpp：导入即抛 RuntimeError。
    # 这正是 0.3.36 CUDA 轮子在缺 cudart/cublas 时的真实表现。
    class _Boom(types.ModuleType):
        def __getattr__(self, name):
            raise RuntimeError(
                "Failed to load shared library '...\\\\llama_cpp\\\\lib\\\\llama.dll'"
            )

    sys.modules["llama_cpp"] = _Boom("llama_cpp")

    from src.core import local_llm
    print("IMPORTED_OK")
    print("AVAILABLE", local_llm.LLAMA_AVAILABLE)
    print("REASON", local_llm._LLAMA_IMPORT_ERROR)

    try:
        local_llm.LocalLLM(model_path="whatever.gguf")
    except RuntimeError as e:
        print("RAISED_RUNTIME_ERROR", "cu124" in str(e))
    except Exception as e:
        print("RAISED_OTHER", type(e).__name__)
    else:
        print("RAISED_NONE")
    '''
)


def test_broken_dll_does_not_kill_the_importer(tmp_path):
    """最硬的一条：模拟 DLL 加载失败，import 必须成功、构造才报错"""
    script = tmp_path / "probe.py"
    script.write_text(_STUB, encoding="utf-8")
    # 子进程的 sys.path[0] 是脚本所在目录（tmp_path），不补 PYTHONPATH 会
    # 找不到 src 包 —— 那测的就不是我们要测的东西了。
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    proc = subprocess.run(
        [sys.executable, str(script)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        encoding="utf-8", errors="replace", env=env,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, (
        "导入本地推理层不该让进程崩掉。实际输出：\n" + out[-3000:]
    )
    assert "IMPORTED_OK" in out, out[-3000:]
    assert "AVAILABLE False" in out, out[-3000:]
    assert "RAISED_RUNTIME_ERROR True" in out, (
        "构造 LocalLLM 时应当抛 RuntimeError 且带上修复指引：\n" + out[-3000:]
    )


# ── 依赖声明 ────────────────────────────────────────────────────────

def test_requirements_does_not_declare_llama_cpp_twice():
    """requirements.txt 里同一个包只能出现一次

    本仓曾把 `llama-cpp-python>=0.3.0` 同时写在"本地 LLM"和"视觉理解"两节，
    pip 不报错，但 `pip install -r` 的输出里会打两行，且改版本时极容易只改一处。
    """
    lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    seen = {}
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        name = s.split(">=")[0].split("==")[0].split("<")[0].split(">")[0].strip().lower()
        if not name:
            continue
        seen[name] = seen.get(name, 0) + 1
    dups = {k: v for k, v in seen.items() if v > 1}
    assert not dups, f"requirements.txt 有重复依赖声明: {dups}"
