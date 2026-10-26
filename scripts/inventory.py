"""统计模块清单数据: 文件数/行数/被引用次数/孤儿文件

用法: python scripts/inventory.py
"""
import glob
import os
import re


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(root)
    # 入口件：puresis_core.py 是无头核心宿主（批次 2a），2026-10-25 替换
    # 掉已删除的 run_wechat_bot.py（批次 2d 微信线下线）。入口件不计孤儿。
    entries = ['main.py', 'puresis_core.py']
    files = [p.replace('\\', '/') for p in
             glob.glob('src/**/*.py', recursive=True) + entries]
    files = [p for p in files if os.path.exists(p)]
    _entry_stems = {os.path.splitext(p)[0] for p in entries}
    files.sort()
    loc = lambda p: sum(1 for _ in open(p, encoding='utf-8', errors='ignore'))
    texts = {p: open(p, encoding='utf-8', errors='ignore').read() for p in files}
    svc = [p for p in files if p.startswith('src/services/')]
    print(f'FILES {len(files)}  LINES {sum(loc(p) for p in files)}  SERVICES {len(svc)}')
    orphans, per_dir = [], {}
    for p in files:
        name = os.path.splitext(os.path.basename(p))[0]
        per_dir.setdefault(os.path.dirname(p), []).append(name)
        if name in _entry_stems:
            continue
        pat = re.compile(r'\b' + re.escape(name) + r'\b')
        cnt = sum(1 for q, t in texts.items()
                  if q != p and pat.search(t) and name in t)
        if cnt == 0:
            orphans.append(p)
    print('ORPHANS:')
    for p in orphans:
        print('  ', p)
    print('PER_DIR:')
    for d, names in sorted(per_dir.items()):
        print(f'  {d}: {len(names)}')
    print('SCRIPTS:')
    for p in sorted(glob.glob('scripts/*.py')):
        print('  ', p.replace('\\', '/'))


if __name__ == '__main__':
    main()
