# -*- coding: utf-8 -*-
"""重放回归 —— 把场景库逐场跑一遍，按场景自带的 `assert` 判红绿（批次 2）

和 `smoke.py` 的区别
--------------------
* smoke 是"10 场 × 50 轮，看链路通不通"，场景写死在代码里；
* regress 吃 `scripts/sim/scenarios/*.json`（矩阵生成 / 事故沉淀 / 子代理产出），
  每场自带断言，**破了就红**。它的用途是"改完代码别把上次抓到的事故再放回去"。

断言键（都在场景 JSON 的 `assert` 段，缺省用 DEFAULT_ASSERT）
------------------------------------------------------------
    failed_max        允许失败轮数上限（默认 0）
    ok_min_ratio      成功轮数 / 总轮数 的下限（默认 1.0）
    bridge_calls_min  bridge 调用次数下限（默认 1 —— 0 说明根本没走到模型层）
    error_signals_max ERROR 级信号数上限（默认 0）
    tool_calls_min    工具调用次数下限（0 = 不要求）
    tools_used_any    命中的工具名交集（空 = 不要求）
    no_unknown_tool   不许调不存在的工具（默认 True）
    max_wall_s        单场墙钟上限（0 = 不限）

不用真 API：`--reply-source echo` 恒走 echo 分支，加 `--tool-probe` 让每轮第一拍
吐一个安全工具调用 —— 这样工具链路也有人踩。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[2]
_DRIVER = Path(__file__).resolve().parent / "driver.py"

DEFAULT_ASSERT: Dict[str, object] = {
    "failed_max": 0,
    "ok_min_ratio": 1.0,
    "bridge_calls_min": 1,
    "error_signals_max": 0,
    "tool_calls_min": 0,
    "tools_used_any": [],
    "no_unknown_tool": True,
    "max_wall_s": 0,
}


def load_scenario(path: Path) -> dict:
    scn = json.loads(path.read_text(encoding="utf-8"))
    scn.setdefault("rounds", 10)
    scn.setdefault("persona", "银狼")
    scn.setdefault("contact_id", f"sim_{path.stem}")
    scn.setdefault("sender_name", "主人")
    scn.setdefault("trust_tier", 3)
    merged = dict(DEFAULT_ASSERT)
    merged.update(scn.get("assert") or {})
    scn["assert"] = merged
    scn["_path"] = str(path)
    return scn


def run_scenario(scn: dict, root: Path, rounds_cap: int = 0,
                 probe: bool = True, round_timeout: float = 60.0) -> dict:
    name = scn.get("name") or Path(scn["_path"]).stem
    box = root / name
    box.mkdir(parents=True, exist_ok=True)

    rounds = int(scn.get("rounds") or 10)
    if rounds_cap > 0:
        rounds = min(rounds, rounds_cap)

    cmd = [sys.executable, str(_DRIVER),
           "--box", str(box), "--scenario", scn["_path"],
           "--reply-source", "echo",
           "--rounds", str(rounds),
           "--round-timeout", str(round_timeout)]
    if probe:
        cmd.append("--tool-probe")

    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=str(_ROOT))
    wall = round(time.monotonic() - t0, 1)

    sp = box / "summary.json"
    if not sp.exists():
        return {"scenario": name, "ok": 0, "failed": rounds, "wall_s": wall,
                "exit_code": proc.returncode,
                "violations": [f"driver 没产出 summary (exit={proc.returncode})"],
                "stderr_tail": (proc.stderr or "")[-600:]}

    data = json.loads(sp.read_text(encoding="utf-8"))
    data["wall_s"] = wall
    data["exit_code"] = proc.returncode
    data["violations"] = check(scn, data)
    return data


def check(scn: dict, summary: dict) -> List[str]:
    """按场景断言判违规。返回人话列表（空 = 通过）。"""
    a = scn.get("assert") or DEFAULT_ASSERT
    out: List[str] = []

    failed = int(summary.get("failed") or 0)
    if failed > int(a.get("failed_max", 0)):
        out.append(f"失败轮 {failed} > 上限 {a.get('failed_max')}")

    rounds = int(summary.get("rounds") or 0)
    ok = int(summary.get("ok") or 0)
    ratio = (ok / rounds) if rounds else 0.0
    if ratio < float(a.get("ok_min_ratio", 1.0)):
        out.append(f"成功率 {ratio:.2f} < 下限 {a.get('ok_min_ratio')}")

    calls = int(summary.get("bridge_calls") or 0)
    if calls < int(a.get("bridge_calls_min", 1)):
        out.append(f"bridge 调用 {calls} < 下限 {a.get('bridge_calls_min')}")

    errs = [s for s in (summary.get("signals") or [])
            if str(s.get("level")) == "ERROR"]
    if len(errs) > int(a.get("error_signals_max", 0)):
        out.append(f"ERROR 信号 {len(errs)} > 上限 {a.get('error_signals_max')}")

    tcs = int(summary.get("tool_calls") or 0)
    if tcs < int(a.get("tool_calls_min", 0)):
        out.append(f"工具调用 {tcs} < 下限 {a.get('tool_calls_min')}")

    want = set(a.get("tools_used_any") or [])
    if want and not want & set(summary.get("tool_names") or []):
        out.append(f"没用到任何一个期望工具 {sorted(want)}")

    if a.get("no_unknown_tool", True) and int(summary.get("tool_unknown") or 0) > 0:
        out.append(f"调了不存在的工具 {summary.get('tool_unknown')} 次")

    cap = float(a.get("max_wall_s", 0) or 0)
    if cap and float(summary.get("wall_s") or 0) > cap:
        out.append(f"墙钟 {summary.get('wall_s')}s > 上限 {cap}s")

    if summary.get("suspicious_zero_calls"):
        out.append("一次 bridge 调用都没有（链路没走通）")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="场景库重放回归")
    ap.add_argument("--scenarios", required=True, help="场景 JSON 目录")
    ap.add_argument("--root", required=True, help="运行根目录（每场一个子目录）")
    ap.add_argument("--rounds-cap", type=int, default=0,
                    help="轮数封顶（0 = 按场景原值；长程场景靠夜间全量跑）")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--no-probe", action="store_true", help="关掉工具探针")
    ap.add_argument("--round-timeout", type=float, default=60.0)
    args = ap.parse_args(argv)

    scn_dir = Path(args.scenarios).expanduser().resolve()
    files = sorted(scn_dir.glob("*.json"))
    if not files:
        print(f"没有场景：{scn_dir}", file=sys.stderr)
        return 2

    scns = [load_scenario(p) for p in files]
    root = Path(args.root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        results = list(pool.map(
            lambda s: run_scenario(s, root, rounds_cap=args.rounds_cap,
                                   probe=not args.no_probe,
                                   round_timeout=args.round_timeout),
            scns))

    bad = [r for r in results if r.get("violations")]
    report = {
        "scenarios_dir": str(scn_dir),
        "root": str(root),
        "rounds_cap": args.rounds_cap,
        "sessions": len(results),
        "passed": len(results) - len(bad),
        "failed": len(bad),
        "wall_s": round(time.monotonic() - t0, 1),
        "detail": [{
            "scenario": r.get("scenario"),
            "rounds": r.get("rounds"),
            "ok": r.get("ok"),
            "failed": r.get("failed"),
            "bridge_calls": r.get("bridge_calls"),
            "tool_calls": r.get("tool_calls"),
            "tool_names": r.get("tool_names"),
            "wall_s": r.get("wall_s"),
            "violations": r.get("violations"),
        } for r in results],
    }
    (root / "regress_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for r in results:
        mark = "✗" if r.get("violations") else "✓"
        names = ",".join(r.get("tool_names") or []) or "-"
        print(f"{mark} {r.get('scenario')}  {r.get('ok')}/{r.get('rounds')}轮  "
              f"bridge={r.get('bridge_calls')}  工具={names}  {r.get('wall_s')}s")
        for v in r.get("violations") or []:
            print(f"    - {v}")
    print(f"\n{report['passed']}/{report['sessions']} 通过，{report['wall_s']}s")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
