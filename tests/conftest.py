import ast
import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

_SRC = os.path.join(_ROOT, "src")


# ══════════════════════════════════════════════════════════
#  出口名悬挂检查(P3C-2d, 审查 I3)
# ══════════════════════════════════════════════════════════
# 为什么整条检查挂在 conftest 的 session 级 autouse 上, 而不是写进某个 test_*.py:
#   PyQt5 对**虚函数**(paintEvent / sizeHint 等)里未捕获的异常是 **abort 整个
#   进程**, 不是失败一个用例 —— 实测把 chat_widgets 的 px_font 改成 px_fontx
#   (悬挂名)后, 渲染类用例直接把解释器带走(0xC0000409, stderr 全空), 后面的
#   门禁连报红的机会都没有; 若悬挂的恰是 px 出口, 那些断言则**永远不会有红**。
#   所以这条检查必须: ①先于任何 Qt 用例执行(session 级 autouse fixture 在第一个
#   用例的其它 fixture 之前装配); ②不 import Qt(纯 AST, 毫秒级)。
#
# 规则: 凡**被调用**且名字里含 "font" 的标识符, 必须能在同模块内找到绑定 ——
#   import / from-import(含别名) / def / class / 赋值 / 参数 / for 目标 /
#   推导式目标 / with-as / except-as / global 声明。
# 也就是说: 改名(px_font -> px_fontx)或漏 import 都会在这里**先红**, 且进程活着。
# 已知盲区(与结构门禁同源): ①属性形态(styles.px_fontx(...))看不到 —— 但那种
# 写法在运行时是 AttributeError(响亮), 不是静默; ②`from x import *` 的模块
# 无法静态判定, 直接跳过(当前 src/ 无此写法)。
_FONT_HINT = "font"


def _bound_names(tree: ast.AST) -> set:
    """模块内出现过的所有绑定名(粗粒度: 只看有没有这个名字被绑过)"""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.Global):
            names.update(node.names)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def _has_star_import(tree: ast.AST) -> bool:
    return any(isinstance(n, ast.ImportFrom)
               and any(a.name == "*" for a in n.names) for n in ast.walk(tree))


def _dangling_font_calls() -> list:
    """→ ["src/gui/x.py:12 px_fontx(", ...] —— 被调用但模块内未绑定的字形名"""
    bad = []
    for dirpath, dirnames, filenames in os.walk(_SRC):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            tree = ast.parse(open(path, encoding="utf-8").read())
            if _has_star_import(tree):
                continue
            bound = _bound_names(tree)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                    continue
                name = node.func.id
                if _FONT_HINT in name.lower() and name not in bound:
                    rel = os.path.relpath(path, _ROOT).replace(os.sep, "/")
                    bad.append(f"{rel}:{node.lineno} {name}(")
    return bad


@pytest.fixture(scope="session", autouse=True)
def _font_exit_names_must_be_bound():
    """被调用的字体出口名必须在模块内被导入或定义 —— 悬挂即 abort, 故必须先红

    红的方式: 走到这里说明整个套件都不可信(渲染类用例会把进程带走),
    所以直接中止会话并只打**一份**读数 —— 不然 session 级 fixture 会被
    每个用例各报一次(169 条逐字相同的 traceback + 2 秒空跑, 信息量为零)。
    退出码 1 = 失败, 与普通红灯在 CI 上等价。
    """
    bad = _dangling_font_calls()
    if bad:
        pytest.exit(
            "字体出口名悬挂(模块内没有 import/定义) —— 这类名字一旦在 paintEvent "
            "等虚函数里被调到, PyQt5 会 abort 整个进程, 后面的门禁根本没机会报红。"
            "请补 import 或改回正确名字:\n  " + "\n  ".join(bad), returncode=1)
