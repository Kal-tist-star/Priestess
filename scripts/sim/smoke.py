# -*- coding: utf-8 -*-
"""模拟冒烟 —— 10 场 × 50 轮真链路（批次 1 验收项）

每场是**独立子进程**：SQLite 单写、日志 handler、`_warned_roots` 全在进程内，
跑在一个进程里并行会互相污染（实测 ChatsManager 起两个实例会争同一个库锁）。
所以这里只做编排：起 driver 子进程、收 `summary.json`、汇总。

用法：
    python scripts/sim/smoke.py --sessions 10 --rounds 50 --parallel 4 \\
        --root D:\\AI\\_tmp\\sim\\smoke-20261029
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List

_ROOT = Path(__file__).resolve().parents[2]

# 场景矩阵的最小一维：5 个**真实**人设 × 两种知情面（主人 / 陌生人）。
# 长程与事件种子在批次 2 才全开 —— 这一批只验「链路在长会话下不炸」。
# ⚠️ 人设名必须与 `PersonaManager().get_persona_names()` 一致（当前：
# 普瑞赛斯/凯尔希/银狼/大肥鱼/流萤）。2026-10-29 第一版写了「布洛妮娅/三月七/
# 丹恒」—— 那是崩铁角色不是本项目人设，5 场各 50 轮全空回复、每场 3 秒跑完，
# 300 条 failures 全是一个原因。driver 现在会前置校验并直接报错退出。
SCENARIOS = [
    ("银狼", "主人", 3),
    ("银狼", "陌生人", 6),
    ("流萤", "主人", 3),
    ("流萤", "群友", 6),
    ("普瑞赛斯", "主人", 3),
    ("普瑞赛斯", "陌生人", 6),
    ("凯尔希", "主人", 3),
    ("凯尔希", "群友", 6),
    ("大肥鱼", "主人", 3),
    ("大肥鱼", "陌生人", 6),
]


def run_one(idx: int, persona: str, who: str, trust: int,
            rounds: int, root: Path, driver: Path,
            reply_timeout: float) -> dict:
    box = root / f"s{idx:02d}_{persona}_{who}"
    box.mkdir(parents=True, exist_ok=True)
    scn = box / "scenario.json"
    scn.write_text(json.dumps({
        "name": f"s{idx:02d}-{persona}-{who}",
        "persona": persona,
        "contact_id": f"sim_{idx:02d}",
        "trust_tier": trust,
        "sender_name": "主人" if who == "主人" else who,
        "rounds": rounds,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    cmd = [sys.executable, str(driver),
           "--box", str(box), "--scenario", str(scn),
           "--reply-source", "echo", "--round-timeout", str(reply_timeout)]
    t0 = time.monotonic()
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          cwd=str(_ROOT))
    wall = round(time.monotonic() - t0, 1)
    summary_path = box / "summary.json"
    if summary_path.exists():
        data = json.loads(summary_path.read_text(encoding="utf-8"))
        data["wall_subprocess_s"] = wall
        data["exit_code"] = proc.returncode
        return data
    return {"scenario": scn.stem, "ok": 0, "failed": rounds,
            "failures": [{"error": f"driver 没产出 summary (exit={proc.returncode})"}],
            "stderr_tail": (proc.stderr or "")[-800:], "wall_subprocess_s": wall}


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="10 场 × N 轮真链路冒烟")
    ap.add_argument("--root", required=True, help="冒烟根目录（每场一个子目录）")
    ap.add_argument("--sessions", type=int, default=len(SCENARIOS))
    ap.add_argument("--rounds", type=int, default=50)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--round-timeout", type=float, default=180.0)
    args = ap.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    driver = _ROOT / "scripts" / "sim" / "driver.py"

    picks = SCENARIOS[:max(1, min(args.sessions, len(SCENARIOS)))]
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = [pool.submit(run_one, i, p, w, t, args.rounds, root,
                               driver, args.round_timeout)
                   for i, (p, w, t) in enumerate(picks, start=1)]
        results = [f.result() for f in futures]

    total_rounds = sum(r.get("rounds", 0) for r in results)
    total_ok = sum(r.get("ok", 0) for r in results)
    total_failed = sum(r.get("failed", 0) for r in results)
    report = {
        "root": str(root),
        "sessions": len(results),
        "rounds_per_session": args.rounds,
        "total_rounds": total_rounds,
        "ok": total_ok,
        "failed": total_failed,
        "success_rate": round(total_ok / total_rounds, 4) if total_rounds else 0.0,
        "wall_s": round(time.monotonic() - t0, 1),
        "sessions_detail": [
            {"scenario": r.get("scenario"), "ok": r.get("ok"),
             "failed": r.get("failed"), "wall": r.get("wall_subprocess_s"),
             "bridge_calls": r.get("bridge_calls"),
             "signals": len(r.get("signals") or []),
             "failures": (r.get("failures") or [])[:3]}
            for r in results
        ],
    }
    (root / "smoke_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if total_failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
