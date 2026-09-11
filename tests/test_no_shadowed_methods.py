"""全仓门禁: 同一个类里不得重定义同名方法(2026-09-12)

由来: `ChatView.eventFilter` 被定义了**两次** —— `:353` 的"回车发送"与 `:1017`
的"朗读中点击中止"。Python 后定义者胜, 于是前一份是**静默死代码**: 表现是
"回车永远发不出去, 只插一个换行", 而输入框 placeholder 一直写着 "Enter 发送"。
这类缺陷字符串测试看不见、渲染测试也看不见(控件没坏, 只是没接线), 只有 AST 能看见。

维护口径: 抓到重定义**不要一律删** —— 先判断是真死代码还是有意为之的平台/版本分支;
判不动的记进 P3C 计划文末的 P4/P5 登记, 别在门禁任务里顺手改。
"""
import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# property 的 setter/getter/deleter 是**合法**的同名重定义(惯用写法), 不算覆盖
_PROPERTY_ACCESSORS = ("setter", "getter", "deleter")


def _is_property_accessor(item) -> bool:
    """@x.setter / @x.getter / @x.deleter —— 装饰器是 <名字>.<accessor> 形态"""
    for dec in item.decorator_list:
        if (isinstance(dec, ast.Attribute)
                and dec.attr in _PROPERTY_ACCESSORS
                and isinstance(dec.value, ast.Name)
                and dec.value.id == item.name):
            return True
    return False


def _duplicates(path: str):
    """返回 [(类名, 方法名, 首次行, 重复行)] —— 只报**真覆盖**"""
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        seen = {}
        for item in node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if _is_property_accessor(item):
                continue
            if item.name in seen:
                out.append((node.name, item.name, seen[item.name], item.lineno))
            else:
                seen[item.name] = item.lineno
    return out


def test_no_shadowed_methods_in_src():
    hits = []
    for root, _dirs, files in os.walk(os.path.join(ROOT, "src")):
        for f in sorted(files):
            if not f.endswith(".py"):
                continue
            path = os.path.join(root, f)
            try:
                found = _duplicates(path)
            except SyntaxError as exc:                      # 语法坏了的文件另有门禁管
                hits.append(f"{os.path.relpath(path, ROOT)}: 解析失败 {exc}")
                continue
            for cls, name, first, again in found:
                hits.append(f"{os.path.relpath(path, ROOT)}: 类 {cls} 的 {name}() "
                            f"先在 {first} 行定义、又在 {again} 行重复定义"
                            f"(后者会静默覆盖前者)")
    assert not hits, "同名方法被重定义:\n" + "\n".join(hits)


def test_scanner_detects_a_planted_duplicate(tmp_path):
    """门禁自身的哨 —— 种一个重定义进去, 扫描器必须抓到

    没有这条, 扫描器哪天因为 AST 改动而失明, 门禁会静默变绿(本项目已踩过
    "门禁只管声明、不管实际"的一系列坑)。
    """
    sample = tmp_path / "sample.py"
    sample.write_text(
        "class A:\n"
        "    def f(self):\n"
        "        return 1\n"
        "    def f(self):\n"          # 第 4 行: 覆盖
        "        return 2\n",
        encoding="utf-8")
    assert _duplicates(str(sample)) == [("A", "f", 2, 4)]


def test_property_accessors_are_not_flagged(tmp_path):
    """property 的 setter 与 getter 同名是合法写法, 不得误报"""
    sample = tmp_path / "prop.py"
    sample.write_text(
        "class B:\n"
        "    @property\n"
        "    def x(self):\n"
        "        return self._x\n"
        "    @x.setter\n"
        "    def x(self, v):\n"
        "        self._x = v\n",
        encoding="utf-8")
    assert _duplicates(str(sample)) == []
