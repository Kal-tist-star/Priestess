# -*- coding: utf-8 -*-
"""最小「编排会话」替身 —— 只搬运、不思考（用于验证邮箱通路）

真编排会话是子代理：读 `out.jsonl` 的 call → 交给她的子代理 → 把回复写进
`in.jsonl`。这个脚本用固定模板顶上，只为证明**通路**（轮询、幂等、超时）
在生产代码的时序里也是通的。

    # 一个终端
    python scripts/sim/driver.py --box X --reply-source mailbox --rounds 3
    # 另一个终端（或 Start-Process）
    python scripts/sim/echo_agent.py --box X --max-calls 10 --timeout 120
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mailbox import Mailbox  # noqa: E402


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="邮箱回填（模拟编排会话）")
    ap.add_argument("--box", required=True)
    ap.add_argument("--max-calls", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=120.0)
    args = ap.parse_args(argv)

    box = Mailbox(Path(args.box))
    answered: set[int] = set()
    deadline = time.monotonic() + args.timeout

    while len(answered) < args.max_calls and time.monotonic() < deadline:
        for call in box._read_new(box.out_path, "out"):
            seq = call.get("seq")
            if not isinstance(seq, int) or seq in answered:
                continue
            answered.add(seq)
            last = (call.get("messages") or [{}])[-1].get("content", "")
            content = (f"[sim-agent] 第 {seq} 次调用：{len(call.get('messages') or [])} 条消息，"
                       f"system {call.get('system_chars')} 字。你刚说的是「{last[:40]}」。")
            box._append(box.in_path, {"seq": seq, "kind": "reply",
                                      "content": content, "ts": time.time()})
        time.sleep(0.2)

    print(json.dumps({"answered": sorted(answered)}, ensure_ascii=False))
    return 0 if answered else 1


if __name__ == "__main__":
    raise SystemExit(main())
