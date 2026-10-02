"""死符号扫描 —— 刷新 模块清单.md 第五节 A/B 表的复现脚本

用法: python scripts/dead_symbol_scan.py [--all]

口径(2026-10-03 固化; 与 2026-09 手工扫描的对账见 模块清单.md 第五节):
- 对象   = src/ 下顶层 class/def(方法不算; 顶层常量赋值不收)
- 引用面 = src + scripts + tests + main.py + run_wechat_bot.py 的 AST 代码层
           (注释/docstring/字符串常量不算引用)
- 名字匹配 = ast.Name ∪ ast.Attribute.attr ∪ ImportFrom 别名
- A 类 = 全仓零出现; B 类 = 仅定义文件内出现(默认只列公开名, --all 连私有)
- 结论是**下界**: 同名局部变量会假活(现成例子: FONTS ← tests 里的局部变量),
  getattr 动态派发看不见
"""
import argparse
import ast
import glob
import os
import sys
from collections import defaultdict


def collect_objects():
    objs = []
    for p in sorted(glob.glob("src/**/*.py", recursive=True)):
        p2 = p.replace("\\", "/")
        tree = ast.parse(open(p2, encoding="utf-8-sig").read(), p2)
        for n in tree.body:
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                objs.append((n.name, p2, n.lineno))
    return objs


def collect_uses():
    ref = sorted(set(
        glob.glob("src/**/*.py", recursive=True)
        + glob.glob("scripts/**/*.py", recursive=True)
        + glob.glob("tests/**/*.py", recursive=True)
        + ["main.py", "run_wechat_bot.py"]))
    uses = defaultdict(set)
    for p in ref:
        if not os.path.exists(p):
            continue
        p2 = p.replace("\\", "/")
        tree = ast.parse(open(p2, encoding="utf-8-sig").read(), p2)
        names = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Name):
                names.add(n.id)
            elif isinstance(n, ast.Attribute):
                names.add(n.attr)
            elif isinstance(n, ast.ImportFrom):
                names.update(a.name for a in n.names)
        for nm in names:
            uses[nm].add(p2)
    return uses


def main():
    ap = argparse.ArgumentParser(description="死符号扫描(模块清单第五节)")
    ap.add_argument("--all", action="store_true",
                    help="B 类连私有名(_前缀)一起列; 默认只列公开名")
    args = ap.parse_args()
    os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    objs = collect_objects()
    uses = collect_uses()

    zero, own = [], []
    for name, p, line in objs:
        f = uses.get(name, set())
        if not f:
            zero.append((name, p, line))
        elif f <= {p}:
            own.append((name, p, line))

    print("A 类(全仓零出现) %d 条:" % len(zero))
    for name, p, line in zero:
        print("   %-38s %s:%d" % (name, p, line))

    pub = [t for t in own if not t[0].startswith("_")]
    hid = [t for t in own if t[0].startswith("_")]
    if args.all:
        print("\nB 类(仅定义文件内出现) 全量 %d 条:" % len(own))
        show = own
    else:
        print("\nB 类(仅定义文件内出现) 公开 %d 条(私有 %d 条, --all 才列):"
              % (len(pub), len(hid)))
        show = pub
    for name, p, line in show:
        print("   %-38s %s:%d" % (name, p, line))

    sty = "src/gui/styles.py"
    pubn = [(n, l) for (n, p, l) in objs if p == sty and not n.startswith("_")]
    ext = [n for (n, l) in pubn if uses.get(n, set()) - {sty}]
    print("\nstyles.py 顶层公开 def/class %d; 有外部使用 %d; 仅本文件/零: %s"
          % (len(pubn), len(ext),
             ", ".join(n for (n, l) in pubn if n not in ext)))


if __name__ == "__main__":
    sys.exit(main())
