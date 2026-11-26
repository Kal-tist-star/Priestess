"""全仓门禁: `src/` 下不得有**没人读的 import**(2026-09-15)

由来: 清死代码时用 AST 扫了一遍, `src/` 里躺着 **152 条**未使用的 import(52 个文件),
其中最老的一条能追到 P3 之前。它们**不报错、不报警**, 只是每次都跟着被读一遍 ——
而真正危险的是它们会**伪装成消费者**: `_ENTRY_MODULES` 那条零导入门禁问"这个文件有人
import 吗", 一条悬空的 `from .styles import X` 会让一个零导入的模块看着像活的。

口径(与 `模块清单.md` §五「口径」同一套, 也踩过同一个坑):
  · **对象** = `src/**/*.py` 的 import 语句; 引用面 = **本文件自己**(import 是文件内的绑定,
    别的文件用不用这个名字与"本文件读了没"无关 —— 那件事归 `tests/test_smoke_glass.py`
    的 `test_no_source_module_is_unimported` 管)。
  · **AST 代码层**: 注释天然剥离。**字符串常量算引用** —— `__all__`、字符串化注解、
    `getattr(mod, "名字")` 都在这一层, 漏掉就会误报。
  · 方向是**宁可漏判不可误报**: 假红会逼人往登记表里塞条目, 那条单子一被塞就废了。
  · `from __future__ import ...` 天然带下划线语义, 排除。

维护口径: 抓到未使用 import **直接删**(它不是公开 API 形状, 删了不会断任何人的链 ——
再出口由下面的 `_REEXPORTS` 兜底)。真要留就登记进 `_REEXPORTS` 并写理由, 同时改
`_REEXPORT_COUNT`。
"""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 相对路径 → {名字: 理由}。**登记 ≠ 无罪**: 进了这张表只说明"这个 import 是给别人的",
# 不说明它该活着。**本表起步为空** —— 全仓再出口检查(对 152 个候选逐一问"有别人
# `from <本模块> import <这名字>` 吗")零命中, 所以今天一个都不需要豁免。
_REEXPORTS = {
    # chat_manager 把存储层抛的 UserMessageSaveError 再出口出去: GUI 输入链路
    # 只 import 核心层, 不该为了一个异常类型去摸 services；test_input_persistence
    # 也是从这个入口取的。删掉它测试立刻红, 所以是"给别的模块用的", 不是死码。
    "src/core/chat_manager.py": {
        "UserMessageSaveError": "GUI 输入链路与 test_input_persistence 从 chat_manager 取此错误类型",
    },
}
_REEXPORT_COUNT = 1


def _used_names(tree):
    """本文件里"读到过"的名字 —— Name 节点 ∪ 任意字符串常量"""
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    blob = "\n".join(n.value for n in ast.walk(tree)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str))
    return used, blob


def _unused_imports(path):
    """返回 [(行号, 名字)] —— 本文件 import 了但没读过的绑定"""
    with open(path, encoding="utf-8-sig") as fh:
        tree = ast.parse(fh.read(), path)
    used, blob = _used_names(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                name = a.asname or a.name.split(".")[0]
                if name not in used and name not in blob:
                    out.append((node.lineno, name))
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for a in node.names:
                if a.name == "*":
                    continue
                name = a.asname or a.name
                if name not in used and name not in blob:
                    out.append((node.lineno, name))
    return sorted(out)


def _src_files():
    for root, _dirs, files in os.walk(os.path.join(ROOT, "src")):
        for f in sorted(files):
            if f.endswith(".py"):
                yield os.path.join(root, f)


def test_no_unused_imports_in_src():
    hits = []
    for path in _src_files():
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        allow = _REEXPORTS.get(rel, {})
        try:
            found = _unused_imports(path)
        except SyntaxError as exc:                     # 语法坏了的文件另有门禁管
            hits.append(f"{rel}: 解析失败 {exc}")
            continue
        for lineno, name in found:
            if name in allow:
                continue
            hits.append(f"{rel}:{lineno}  {name}")

    assert len(_REEXPORTS) == _REEXPORT_COUNT, (
        f"再出口例外表条数变了: 实测 {len(_REEXPORTS)}, 钉住 {_REEXPORT_COUNT}"
        f" —— 每加一条都该有人看一眼: 加例外 = 给死 import 续命")

    assert not hits, (
        f"src/ 下有 {len(hits)} 条没人读的 import:\n  " + "\n  ".join(hits) +
        "\n(直接删。真要留 —— 比如它是给别的模块再出口的 —— 就登记进 _REEXPORTS "
        "并写理由, 同时改 _REEXPORT_COUNT。)")


def test_scanner_detects_a_planted_unused_import(tmp_path):
    """门禁自身的哨 —— 种一条未使用 import 进去, 扫描器必须抓到

    没有这条, 扫描器哪天因为 AST 改动而失明, 门禁会静默变绿
    (仓里已有先例: `test_no_shadowed_methods.py` 的同类哨)。
    """
    sample = tmp_path / "sample.py"
    sample.write_text(
        "import os\n"
        "import math\n"
        "\n"
        "\n"
        "def f():\n"
        "    return os.getcwd()\n",
        encoding="utf-8")
    assert _unused_imports(str(sample)) == [(2, "math")]


def test_scanner_does_not_flag_surviving_forms(tmp_path):
    """区分度自检的另一半: 下面每种都**是活的**, 一个都不许报

    这几种正是"看着像死的"的常客: 只出现在字符串里(`__all__` / 字符串化注解)、
    只作装饰器、只作基类、只在类型注解里。
    """
    sample = tmp_path / "alive.py"
    sample.write_text(
        "from __future__ import annotations\n"
        "import typing\n"
        "from enum import Enum\n"
        "from abc import ABC\n"
        "\n"
        "__all__ = ['Widget']\n"
        "\n"
        "\n"
        "class Base(ABC):\n"
        "    pass\n"
        "\n"
        "\n"
        "class Kind(Enum):\n"
        "    A = 1\n"
        "\n"
        "\n"
        "def deco(fn):\n"
        "    return fn\n"
        "\n"
        "\n"
        "@deco\n"
        "def helper(x: 'typing.Optional[int]' = None):\n"
        "    return x\n"
        "\n"
        "\n"
        "class Widget(Base):\n"
        "    kind = Kind.A\n",
        encoding="utf-8")
    assert _unused_imports(str(sample)) == []
