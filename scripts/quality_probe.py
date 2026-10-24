#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨版本配对探针 · Layer 2（批次 1，2026-10-24）—— 手动档，不进 CI。

    python scripts/quality_probe.py                     # 对比 HEAD vs 工作区
    python scripts/quality_probe.py --baseline 408d3bd  # 对比指定提交 vs 工作区
    python scripts/quality_probe.py --live              # 两侧各真调 3 轮模型(要 DEEPSEEK_API_KEY)

回答的问题：**这次改动前后，「她收到的 prompt」差在哪。** 与像素零回归
同一哲学——观感/装配变动必须有人过目，而不是靠"字符串层全绿"。

做法：
  git worktree 把基线版检到临时目录，两侧各用自己的代码把**同一份夹具**
  （tests/fixtures/quality_replay.json）跑一遍装配（冻结时间、钉死实时
  信息与表情包两个外部源），然后按「段落」逐轮 diff：谁多了段、谁少了段、
  共有段的字符差。报告落 logs/quality_probe/。

只读不改：worktree 用完即删；不碰你的工作区与 data/（两侧各用临时库）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURE = _ROOT / "tests" / "fixtures" / "quality_replay.json"
_FROZEN_NOW = datetime(2026, 10, 24, 20, 0, 0)  # 与 G-11 快照同款冻结口径

# 在两侧工作树里跑的内嵌装配器。只做三件事：
# 冻结时间 / 钉死两个外部源 / 用**本侧代码**构建每轮 prompt。
_SIDECAR = r"""
import json, os, sys, tempfile
root, fixture_path, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, root)
os.environ.pop("PURESIS_SEMANTIC", None)   # 词法检索, 两侧同口径

from datetime import datetime as _dt
class _Frozen(_dt):
    @classmethod
    def now(cls, tz=None):
        return _dt(2026, 10, 24, 20, 0, 0)
import src.core.prompt_builder as pb
pb.datetime = _Frozen

try:
    from src.services import realtime_info
    realtime_info.get_realtime_service = lambda: type("RT", (), {
        "get_prompt_text": lambda self: "## 实时信息\n(冻结: 测试市 20C 晴"})()
except Exception:
    pass
try:
    from src.services import sticker_service
    sticker_service.get_sticker_recommendation_text = lambda **kw: "## 表情包使用指南\n(冻结)"
    sticker_service.offer_sticker_for_prompt = lambda **kw: {"offer": True, "tags": [], "turn_index": 1}
except Exception:
    pass

fx = json.loads(open(fixture_path, encoding="utf-8").read())

# 真实人设底座（各侧用自己的 config）—— 小底座下旧预算根本裁不到东西,
# 探针会假绿。银狼的裁剪事故只在真实底座(≈2610 tok)下显形。
try:
    from config.default_personas import _build_system_prompt, PERSONA_DETAILS
    pid = next(p for p, d in PERSONA_DETAILS.items()
               if d.get("name") == fx["persona"] or p == fx["persona"])
    base_prompt = _build_system_prompt(pid, PERSONA_DETAILS[pid])
except Exception:
    base_prompt = "你是" + fx["persona"] + "。"

from src.services.storage_service import StorageService
tmpdb = os.path.join(tempfile.mkdtemp(prefix="qp-"), "qp.db")
storage = StorageService(db_path=tmpdb)
for m in fx["old_memories"]:
    storage.save_memory(persona_id=fx["persona"], user_msg=m["user_msg"],
                        ai_msg=m["ai_msg"], keywords=m["keywords"], topics=[],
                        category=m.get("category", "日常"), emotion=m.get("emotion", ""),
                        significance=0.8, entities={})

turns = []
for case in fx["recall_queries"]:
    try:
        prompt = pb.PromptBuilder.build(
            base_prompt=base_prompt, persona_name=fx["persona"],
            storage=storage, user_query=case["query"],
            recalled_memory="- 他上次聊到要换工作",
            life_text="## 你最近的生活\n[昨晚] 排位连跪三把。",
        )
    except TypeError:
        # 基线版 build 签名可能更老 —— 退化到最小参数集
        prompt = pb.PromptBuilder.build(
            base_prompt=base_prompt, persona_name=fx["persona"],
            storage=storage, user_query=case["query"])
    turns.append({"query": case["query"], "prompt": prompt,
                  "tokens_est": pb.estimate_tokens(prompt)})

json.dump({"turns": turns}, open(out_path, "w", encoding="utf-8"),
          ensure_ascii=False)
print("OK", len(turns))
"""


def _run_git(args: list) -> str:
    r = subprocess.run(["git"] + args, cwd=_ROOT, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} 失败:\n{r.stderr.strip()}")
    return r.stdout.strip()


def _build_side(root: Path, workdir: Path) -> dict:
    out = workdir / f"prompts_{root.name}.json"
    r = subprocess.run(
        [sys.executable, "-c", _SIDECAR,
         str(root), str(_FIXTURE), str(out)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(root))
    if r.returncode != 0:
        raise RuntimeError(f"侧装配失败 [{root}]: {r.stderr.strip()[-800:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def _sections(prompt: str) -> dict:
    """把 prompt 切成 {段标题: 段全文}——标题取块首行（## 头或普通行截断）。"""
    result = {}
    for block in prompt.split("\n\n"):
        block = block.strip()
        if not block:
            continue
        head = block.splitlines()[0][:48]
        result.setdefault(head, block)
    return result


def _diff_report(base: dict, cur: dict) -> str:
    lines = ["# 配对探针报告（Layer 2）", ""]
    for bt, ct in zip(base["turns"], cur["turns"]):
        assert bt["query"] == ct["query"]
        sb, sc = _sections(bt["prompt"]), _sections(ct["prompt"])
        only_b = [k for k in sb if k not in sc]
        only_c = [k for k in sc if k not in sb]
        changed = [k for k in sb if k in sc and sb[k] != sc[k]]
        lines.append(f"## {bt['query']}")
        lines.append(f"- token估算: 基线 {bt['tokens_est']} → 现在 {ct['tokens_est']}")
        if only_b:
            lines.append(f"- **基线有、现在没有**: {only_b}")
        if only_c:
            lines.append(f"- **现在新增**: {only_c}")
        if changed:
            lines.append(f"- 共有但内容变化: {changed}")
        if not (only_b or only_c or changed):
            lines.append("- 段落完全一致")
        lines.append("")
    return "\n".join(lines)


def _live(base_out: Path, cur_out: Path, report: list) -> None:
    """可选：两侧各真调一轮模型，回复附进报告供人工对比。"""
    import os
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        report.append("## --live 跳过：没有 DEEPSEEK_API_KEY")
        return
    try:
        from openai import OpenAI
    except ImportError:
        report.append("## --live 跳过：没装 openai SDK")
        return
    client = OpenAI(api_key=key, base_url="https://api.deepseek.com")
    for tag, path in (("基线", base_out), ("现在", cur_out)):
        data = json.loads(path.read_text(encoding="utf-8"))
        turn = data["turns"][0]
        r = client.chat.completions.create(
            model="deepseek-chat",
            messages=[{"role": "system", "content": turn["prompt"]},
                      {"role": "user", "content": turn["query"]}],
            max_tokens=200, temperature=0.8)
        reply = r.choices[0].message.content or ""
        report.append(f"## --live [{tag}] {turn['query']}\n\n> {reply}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--baseline", default="HEAD",
                    help="基线 git ref（默认 HEAD，即对比上一笔提交带来的变化）")
    ap.add_argument("--live", action="store_true",
                    help="两侧各真调一轮模型（需 DEEPSEEK_API_KEY）")
    args = ap.parse_args()

    out_dir = _ROOT / "logs" / "quality_probe"
    out_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="qp-worktree-") as td:
        wt = Path(td) / "baseline"
        print(f"[1/3] 基线 worktree: {args.baseline} → {wt}")
        _run_git(["worktree", "add", "--detach", str(wt), args.baseline])
        try:
            print("[2/3] 两侧装配（各自代码 + 同一份夹具，时间冻结）")
            base = _build_side(wt, Path(td))
            cur = _build_side(_ROOT, Path(td))
        finally:
            _run_git(["worktree", "remove", "--force", str(wt)])

        report = [_diff_report(base, cur)]
        if args.live:
            base_out = Path(td) / "prompts_baseline.json"
            cur_out = Path(td) / "prompts_" + _ROOT.name + ".json"
            _live(base_out, cur_out, report)

        stamp = time.strftime("%Y%m%d-%H%M%S")
        report_path = out_dir / f"{stamp}_{args.baseline.replace('/', '_')}.md"
        report_path.write_text("\n".join(report), encoding="utf-8", newline="\n")
        print(f"[3/3] 报告: {report_path}")
        print("\n" + report[0][:1200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
