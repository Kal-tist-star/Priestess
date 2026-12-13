"""记忆写入单一入口的静态门禁（第 2 批：统一写入入口）

`save_memory(...)` 只允许在 `src/services/write_gate.py` 里被调用。
本文件用 Python AST 扫描 `src/` 下的全部 `.py`：纯 stdlib，不导入 GUI、
不导入业务服务，不读配置、数据库或角色文件。

改造前基线（2026-12-13 只读扫描，仅作对照，断言不写死行号与数量）：
    src/core/chat_parts/post_reply_fanout.py:101
    src/services/fact_extractor.py:135
    src/services/slang_learner.py:308
    src/services/write_gate.py:247      ← 唯一合法入口，保留
    src/tools/builtin_memory.py:76
本测试在改造前**预期失败**（4 处违规）。断言只认"入口之外有没有调用"，
不得把这 4 个文件加进白名单来换绿。

恢复一个直接写入点会怎样：
    在 `src/` 下任意非入口模块里写回 `storage.save_memory(persona_id=..., ...)`
    —— 多行 kwargs、`self._storage.save_memory(...)`、跨行属性访问
    `storage\\n    .save_memory(...)`、以及 `from ... import save_memory` 之后的
    裸名调用都算 —— 违规清单立刻多出 `<相对路径>:<行号>`，
    `test_no_direct_save_memory_outside_gate` 以
    `Failed: 发现 N 处绕过统一入口的 save_memory 调用` 变红并逐行打印位置。
    反过来，把入口里唯一那处调用删掉或改名，`allowed` 变空，同一个用例以
    "扫描失效"变红 —— 防止扫描器坏掉、`src/` 被清空或入口被误删时门禁假绿。

静态检查的边界（有意不覆盖，别当成已验）：
    `getattr(storage, "save_memory")(...)`、先把方法对象存进变量再调用、
    以及 `exec`/`eval` 拼出来的调用，AST 静态扫描看不到。拦这一类要靠运行时
    埋点（入口计数、存储层 owner 断言），不在本文件范围内。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_ROOT = _REPO_ROOT / "src"
_GATE_REL = "src/services/write_gate.py"
_TARGET_ATTR = "save_memory"


# ══════════════════════════════════════════════════════════
#  扫描器（测试与自测共用，避免自测验的是另一套逻辑）
# ══════════════════════════════════════════════════════════

def _iter_python_files(src_root: Path):
    """src/ 下全部 .py，按路径排序 —— 违规清单的顺序才稳定。"""
    return sorted(p for p in Path(src_root).rglob("*.py") if p.is_file())


def _rel_posix(path: Path, src_root: Path) -> str:
    """相对仓库根的 posix 路径，如 `src/services/fact_extractor.py`。"""
    return Path(path).relative_to(Path(src_root).parent).as_posix()


def _parse_module(path: Path) -> ast.AST:
    """读并用 AST 解析；utf-8-sig 吃掉 BOM，写在 BOM 文件里的调用也要扫到。"""
    return ast.parse(Path(path).read_text(encoding="utf-8-sig"), filename=str(path))


def _call_sites(src_root: Path):
    """返回按 (相对路径, 行号) 排序的 save_memory 调用点。

    命中两类：`obj.save_memory(...)`（含 self.storage / self._storage / 跨行写法）
    与裸名 `save_memory(...)`（import 之后直调，同样绕入口）。

    天然排除（AST 里根本不是 Call 节点）：注释、字符串字面量、
    `def save_memory(...)` 方法定义、`x.save_memory = ...` 赋值，
    以及 `save_memory_like` / `_save_memory` 这类同前缀不同名的方法。
    解析失败直接 fail —— 扫不全的扫描器不许给出"绿"。
    """
    sites = []
    for path in _iter_python_files(src_root):
        try:
            tree = _parse_module(path)
        except SyntaxError as exc:
            pytest.fail(
                f"AST 解析失败，无法证明该文件没有直接写入：{path}（{exc}）",
                pytrace=False,
            )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == _TARGET_ATTR:
                sites.append((_rel_posix(path, src_root), node.lineno))
            elif isinstance(func, ast.Name) and func.id == _TARGET_ATTR:
                sites.append((_rel_posix(path, src_root), node.lineno))
    return sorted(sites)


def _evaluate(sites, gate_rel: str = _GATE_REL):
    """把调用点分成"入口内/违规"，返回 (allowed, violations, problems)。

    problems 为空才算通过。入口内一个都没有，本身就是一个问题：
    否则把 src 清空、把扫描根指错、把入口调用删掉，测试都会假绿。
    """
    allowed = [s for s in sites if s[0] == gate_rel]
    violations = [s for s in sites if s[0] != gate_rel]
    problems = []
    if not allowed:
        problems.append(
            f"扫描失效：没有在 {gate_rel} 里找到 save_memory 调用。"
            "入口被删空/被改名，或扫描根指错了 —— 这种状态必须红。"
        )
    if violations:
        listing = "\n".join(f"  {path}:{line}" for path, line in violations)
        problems.append(
            f"发现 {len(violations)} 处绕过统一入口的 save_memory 调用"
            f"（只允许 {gate_rel}）：\n{listing}"
        )
    return allowed, violations, problems


# ══════════════════════════════════════════════════════════
#  门禁本体
# ══════════════════════════════════════════════════════════

def test_no_direct_save_memory_outside_gate():
    """src/ 下 save_memory 只出现在 write_gate.py，且那里至少有一处。

    改造未完成时这里会列出 post_reply_fanout / fact_extractor / slang_learner /
    builtin_memory 的调用点；改造完成后转绿。把其中任一文件写回直接调用，
    本条立刻红，并在失败信息里给出行号。
    """
    allowed, violations, problems = _evaluate(_call_sites(_SRC_ROOT))
    if problems:
        pytest.fail("\n\n".join(problems), pytrace=False)
    assert len(allowed) >= 1, "入口内必须至少有一处调用（problems 为空时不会到这里）"


# ══════════════════════════════════════════════════════════
#  自测：误报 / 漏报 / 空扫描 / BOM
#  用合成小树，不碰真实 src，也不需要真实调用点存在
# ══════════════════════════════════════════════════════════

def _write_tree(tmp_path: Path, files: dict) -> Path:
    for rel, body in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return tmp_path / "src"


def test_detector_ignores_comments_strings_and_definitions(tmp_path):
    """误报防线：注释、字符串、docstring、方法定义、赋值、同前缀方法都不算调用。"""
    src = _write_tree(tmp_path, {
        "src/services/write_gate.py": (
            "def _handle(storage):\n"
            "    storage.save_memory(persona_id='p')\n"
        ),
        "src/services/noise.py": (
            '"""docstring 里写着 storage.save_memory(persona_id=\'p\') 也不算调用"""\n'
            "# storage.save_memory(persona_id='p')\n"
            "TEXT = \"storage.save_memory(persona_id='p')\"\n"
            'F = f"{TEXT} storage.save_memory("\n'
            "class Store:\n"
            "    def save_memory(self, persona_id):\n"
            "        return persona_id\n"
            "def save_memory(persona_id):\n"
            "    return persona_id\n"
        ),
        "src/services/name_confusion.py": (
            "def _touch(storage, ctx):\n"
            "    storage.save_memory_like(persona_id='p')\n"
            "    ctx._save_memory(persona_id='p')\n"
            "    ctx.save_memory_factory(persona_id='p')\n"
            "    storage.save_memory = None\n"
        ),
    })
    assert _call_sites(src) == [("src/services/write_gate.py", 2)]


def test_detector_catches_multiline_nested_and_imported_calls(tmp_path):
    """漏报防线：多行 kwargs、深层嵌套、跨行属性访问、import 后的裸名调用都要抓到。"""
    src = _write_tree(tmp_path, {
        "src/services/write_gate.py": (
            "def _handle(s):\n"
            "    s.save_memory(persona_id='p')\n"
        ),
        "src/core/chat_parts/fanout.py": (
            "def _fan(self):\n"
            "    self.storage.save_memory(\n"
            "        persona_id='p',\n"
            "        user_msg='今天好累',\n"
            "    )\n"
        ),
        "src/services/nested.py": (
            "def _learn(storage):\n"
            "    try:\n"
            "        with open('x') as fh:\n"
            "            if True:\n"
            "                storage.save_memory(persona_id='p')\n"
            "    except Exception:\n"
            "        pass\n"
        ),
        "src/tools/wrapped.py": (
            "def _remember(storage):\n"
            "    storage\\\n"
            "        .save_memory(persona_id='p')\n"
        ),
        "src/utils/bare.py": (
            "from src.services.storage_memory import save_memory\n"
            "\n"
            "def _write():\n"
            "    save_memory(persona_id='p')\n"
        ),
    })
    sites = _call_sites(src)
    assert ("src/core/chat_parts/fanout.py", 2) in sites      # 多行：行号在调用起始行
    assert ("src/services/nested.py", 5) in sites             # 深层嵌套
    assert ("src/tools/wrapped.py", 2) in sites               # 跨行属性访问
    assert ("src/utils/bare.py", 4) in sites                  # 裸名调用
    assert ("src/services/write_gate.py", 2) in sites
    # 入口在，所以只报违规、不报"扫描失效"
    problems = _evaluate(sites)[2]
    assert len(problems) == 1
    assert "扫描失效" not in problems[0]


def test_empty_scan_fails_closed(tmp_path):
    """空扫描防线：src/ 里一个可解析文件都没有时，必须报"扫描失效"。"""
    (tmp_path / "src").mkdir()
    sites = _call_sites(tmp_path / "src")
    assert sites == []
    allowed, violations, problems = _evaluate(sites)
    assert allowed == [] and violations == []
    assert len(problems) == 1 and "扫描失效" in problems[0]


def test_missing_gate_call_is_reported_even_with_violations(tmp_path):
    """入口被删/改名时，即使还有违规，也要同时报"扫描失效"，不能只报违规。"""
    src = _write_tree(tmp_path, {
        "src/services/write_gate.py": "def _handle(storage):\n    return 'consumed'\n",
        "src/services/fact_extractor.py": (
            "def _write(storage):\n"
            "    storage.save_memory(persona_id='p')\n"
        ),
    })
    allowed, violations, problems = _evaluate(_call_sites(src))
    assert allowed == []
    assert violations == [("src/services/fact_extractor.py", 2)]
    assert len(problems) == 2
    assert "扫描失效" in problems[0]
    assert "fact_extractor.py:2" in problems[1]


def test_utf8_bom_module_is_scanned(tmp_path):
    """BOM 防线：带 UTF-8 BOM 的模块也要被解析到（外部工具常写 BOM）。"""
    src = tmp_path / "src"
    (src / "services").mkdir(parents=True)
    (src / "services" / "bom_writer.py").write_bytes(
        b"\xef\xbb\xbfdef _write(storage):\n"
        b"    storage.save_memory(persona_id='p')\n"
    )
    assert _call_sites(src) == [("src/services/bom_writer.py", 2)]
