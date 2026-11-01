import ast
import pathlib

print("=== 桩方法（函数体只有 pass 或为空）===")
stubs = []
for p in list(pathlib.Path('src').rglob('*.py')) + [pathlib.Path('main.py')]:
    if '__pycache__' in str(p):
        continue
    try:
        tree = ast.parse(p.read_text(encoding='utf-8'))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = [s for s in node.body if not (
                isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)
                and isinstance(s.value.value, str)
            )]
            if len(body) == 1 and isinstance(body[0], ast.Pass):
                stubs.append(f"{p}:{node.lineno}  {node.name}() -> pass")
            elif len(body) == 0:
                stubs.append(f"{p}:{node.lineno}  {node.name}() -> 空函数体")

if stubs:
    for s in stubs:
        print(" ", s)
else:
    print("  （无）")
