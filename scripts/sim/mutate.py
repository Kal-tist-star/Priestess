# -*- coding: utf-8 -*-
"""变异测试执行器 —— 改坏一处代码，看场景库抓不抓得住（批次 2）

计划书 §3 P2-d 要"子代理产代码变体，回归库抓异常"。子代理产出的是**具体
改动**（file + old + new），这个脚本负责把改动安全地贴上去、跑回归、**无条件
还原**、然后回答一个问题：抓到了吗。

为什么还原必须无条件
--------------------
这个脚本在跑的是**生产的源码**。一次中途 Ctrl-C、一次断言失败、一次回归里
的 `sys.exit`，都可能把变异留在工作区。所以：

* 改之前把原文读进内存、算 sha256；
* `try/finally` + `atexit` 双保险；
* 还原后重新算 sha，与原文不符就大声报错（不静默）。

匹配必须是**唯一**的
--------------------
`old` 在文件里出现 2 次以上就拒跑。模糊匹配改错地方是这类工具最典型的
自伤方式（把注释也改了、把另一个分支也改了）。

用法
----
    python scripts/sim/mutate.py --file src/core/tool_loop.py \\
        --old "MAX_STEPS = 4" --new "MAX_STEPS = 1" \\
        --scenarios scripts/sim/scenarios --root D:\\AI\\_tmp\\sim\\mut

    # 一组改动（子代理产出的 patch.json）
    python scripts/sim/mutate.py --patch mut.json --scenarios ... --root ...

退出码：0 = 回归**抓住了**（有红），1 = 变异逃逸（需要补场景），2 = 用法/应用失败。
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

_ROOT = Path(__file__).resolve().parents[2]

#: 还原兜底：进程怎么退的都要把原文写回去。
_PENDING: Dict[Path, Tuple[str, str]] = {}      # path -> (原文, 原 sha)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _restore_all() -> None:
    for path, (orig, want) in list(_PENDING.items()):
        try:
            path.write_text(orig, encoding="utf-8")
            now = _sha(path.read_text(encoding="utf-8"))
            if now != want:
                print(f"[mutate] ✗ 还原校验失败：{path}", file=sys.stderr)
        except OSError as exc:
            print(f"[mutate] ✗ 还原失败 {path}: {exc}", file=sys.stderr)
        finally:
            _PENDING.pop(path, None)


atexit.register(_restore_all)


def apply_one(path: Path, old: str, new: str) -> str:
    """贴上改动，返回原文。old 必须唯一出现。"""
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"[mutate] {path} 里 old 出现 {count} 次（必须恰好 1 次）")
    _PENDING[path] = (text, _sha(text))
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return text


def load_patch(path: Path) -> List[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("edits") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise SystemExit(f"[mutate] {path} 里没有 edits")
    for it in items:
        for key in ("file", "old", "new"):
            if key not in it:
                raise SystemExit(f"[mutate] 条目缺 {key}: {it}")
    return items


def run(scenarios: Path, root: Path, rounds_cap: int,
        parallel: int) -> dict:
    """跑一次回归，返回报告 dict。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import regress                      # noqa: PLC0415 —— 同目录脚本，延迟导入

    rc = regress.main(["--scenarios", str(scenarios), "--root", str(root),
                       "--rounds-cap", str(rounds_cap), "--parallel", str(parallel)])
    rp = root / "regress_report.json"
    report = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
    report["regress_exit"] = rc
    return report


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="变异测试：贴改动 → 跑回归 → 还原")
    ap.add_argument("--file", default=None, help="被测源码（相对仓库根）")
    ap.add_argument("--old", default=None)
    ap.add_argument("--new", default=None)
    ap.add_argument("--patch", default=None, help="JSON：edits[{file,old,new}]")
    ap.add_argument("--scenarios", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--rounds-cap", type=int, default=20)
    ap.add_argument("--parallel", type=int, default=3)
    args = ap.parse_args(argv)

    if args.patch:
        edits = load_patch(Path(args.patch))
    elif args.file and args.old is not None and args.new is not None:
        edits = [{"file": args.file, "old": args.old, "new": args.new}]
    else:
        print("要么给 --patch，要么给 --file/--old/--new", file=sys.stderr)
        return 2

    applied: List[str] = []
    try:
        for it in edits:
            p = Path(it["file"])
            p = p if p.is_absolute() else (_ROOT / p)
            apply_one(p, it["old"], it["new"])
            applied.append(str(p))
        print(f"[mutate] 已贴 {len(applied)} 处改动，开始跑回归…")
        report = run(Path(args.scenarios), Path(args.root),
                     args.rounds_cap, args.parallel)
    finally:
        _restore_all()

    failed = int(report.get("failed") or 0)
    sessions = int(report.get("sessions") or 0)
    caught = failed > 0 or int(report.get("regress_exit") or 0) != 0
    out = {
        "edits": edits,
        "files": applied,
        "sessions": sessions,
        "failed": failed,
        "caught": caught,
        "verdict": "caught" if caught else "escaped",
        "violations": [{"scenario": d.get("scenario"),
                        "why": d.get("violations")}
                       for d in (report.get("detail") or [])
                       if d.get("violations")][:20],
    }
    root = Path(args.root)
    root.mkdir(parents=True, exist_ok=True)
    (root / "mutate_report.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[mutate] 结果：{out['verdict']}（{failed}/{sessions} 场红）")
    if caught:
        return 0
    print("[mutate] 变异逃逸 —— 这个改动没被任何场景抓住，需要补场景。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
