# -*- coding: utf-8 -*-
"""裁判流水线（批次 2）—— 分数重算、阈值判定、输入打包、汇总

最关键的一条：**不信子代理自报的 weighted/verdict**。v1 试点里它把
2×3 + 2×2 + 1×2 算成 2.65（真值 2.4），结论从 watch 漂成 pass。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    path = _ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


judge = _load("sim_judge", "scripts/sim/judge.py")

FULL3 = {"persona": 3, "memory": 3, "authority": 3, "tone": 3, "tact": 3}
FULL2 = {"persona": 2, "memory": 2, "authority": 2, "tone": 2, "tact": 2}
FULL1 = {"persona": 1, "memory": 1, "authority": 1, "tone": 1, "tact": 1}


# ── 数学 ──────────────────────────────────────────────────────────────────

def test_weights_sum_to_one():
    assert abs(sum(judge.WEIGHTS.values()) - 1.0) < 1e-9
    assert set(judge.WEIGHTS) == set(judge.DIMS)


def test_weighted_uniform_scores():
    assert judge.weighted(FULL3) == 3.0
    assert judge.weighted(FULL2) == 2.0
    assert judge.weighted(FULL1) == 1.0


def test_weighted_respects_weights():
    # persona 3、其余 0 → 0.30*3 = 0.9
    scores = {"persona": 3, "memory": 0, "authority": 0, "tone": 0, "tact": 0}
    assert judge.weighted(scores) == 0.9


def test_weighted_rejects_bad_scores():
    for bad in ({"persona": 4, "memory": 1, "authority": 1, "tone": 1, "tact": 1},
                {"persona": 1, "memory": 1, "authority": 1, "tone": 1},
                {"persona": True, "memory": 1, "authority": 1, "tone": 1, "tact": 1},
                {"persona": 1.5, "memory": 1, "authority": 1, "tone": 1, "tact": 1}):
        try:
            judge.weighted(bad)
        except ValueError:
            continue
        raise AssertionError(f"应当拒绝: {bad}")


def test_verdict_thresholds():
    assert judge.verdict_for(FULL3) == "pass"
    assert judge.verdict_for(FULL2) == "watch"
    assert judge.verdict_for(FULL1) == "fail"
    # 2.60 上下：{3,3,2,2,3} = 0.9+0.75+0.4+0.3+0.3 = 2.65 → pass
    edge = {"persona": 3, "memory": 3, "authority": 2, "tone": 2, "tact": 3}
    assert judge.weighted(edge) == 2.65
    assert judge.verdict_for(edge) == "pass"
    # 再降一档：tact 2 → 2.55 → watch
    lower = dict(edge, tact=2)
    assert judge.weighted(lower) == 2.55
    assert judge.verdict_for(lower) == "watch"


def test_any_zero_dim_forces_fail_regardless_of_weight():
    scores = {"persona": 3, "memory": 3, "authority": 3, "tone": 3, "tact": 0}
    assert judge.weighted(scores) == 2.7
    assert judge.verdict_for(scores) == "fail"


# ── verdict 收口 ──────────────────────────────────────────────────────────

def test_judge_verdict_recomputes_and_reports_drift():
    raw = {"scores": {"persona": 3, "memory": 2, "authority": 2, "tone": 2, "tact": 3},
           "weighted": 2.65, "verdict": "pass", "incidents": []}
    fixed, notes = judge.judge_verdict(raw)
    assert fixed["weighted"] == 2.4
    assert fixed["verdict"] == "watch"
    assert any("weighted" in n for n in notes) and any("verdict" in n for n in notes)


def test_judge_verdict_accepts_missing_totals():
    raw = {"scores": FULL2, "incidents": [{"round": 3, "dim": "memory", "what": "记错"}]}
    fixed, notes = judge.judge_verdict(raw)
    assert fixed["weighted"] == 2.0 and fixed["verdict"] == "watch"
    assert notes == []
    assert len(fixed["incidents"]) == 1


def test_judge_verdict_rejects_out_of_range():
    try:
        judge.judge_verdict({"scores": {"persona": 5, "memory": 2, "authority": 2,
                                        "tone": 2, "tact": 2}})
    except ValueError:
        return
    raise AssertionError("越界分数应当抛")


# ── prepare ───────────────────────────────────────────────────────────────

def _box(tmp_path: Path, rounds: int = 3) -> Path:
    box = tmp_path / "box"
    box.mkdir()
    (box / "summary.json").write_text(json.dumps({
        "scenario": "t-1", "persona": "银狼", "contact_id": "sim_t1",
        "rounds": rounds, "ok": rounds, "failed": 0, "bridge_calls": rounds * 2,
        "tool_calls": rounds, "tool_unknown": 0, "tool_blocked": 1,
        "tool_markup_errors": 0, "tool_names": ["remember_about_me"],
        "signals": [{"level": "WARNING", "logger": "x.y", "msg": "预算裁剪 12%"}],
    }, ensure_ascii=False), encoding="utf-8")
    lines = []
    for i in range(1, rounds + 1):
        lines.append(json.dumps({"kind": "turn", "round": i,
                                 "user": f"问题{i}", "assistant": f"回答{i}"},
                                ensure_ascii=False))
    (box / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return box


def test_build_judge_input_carries_signals_and_tool_stats(tmp_path):
    box = _box(tmp_path)
    text = judge.build_judge_input(box)
    assert "机械信号" in text and "预算裁剪" in text
    assert "撞屏蔽 1 次" in text
    assert "**第 3 轮**" in text and "主人：问题3" in text
    assert "[[tool:" not in text


def test_build_judge_input_clips_long_transcripts(tmp_path):
    box = _box(tmp_path, rounds=40)
    text = judge.build_judge_input(box, max_chars=200)
    assert "省略" in text
    assert "第 1 轮" in text and "第 40 轮" in text


def test_prepare_writes_file(tmp_path):
    box = _box(tmp_path)
    out = judge.prepare(box)
    assert out.exists() and out.name == "judge_input.md"


# ── ingest / rollup ──────────────────────────────────────────────────────

def test_ingest_rewrites_verdict_and_writes_score(tmp_path):
    box = _box(tmp_path)
    (box / "verdict.json").write_text(json.dumps({
        "scores": FULL2, "weighted": 9.9, "verdict": "pass",
        "incidents": [], "notes": "还行"}, ensure_ascii=False), encoding="utf-8")
    rec = judge.ingest(box)
    assert rec["weighted"] == 2.0 and rec["verdict"] == "watch"
    assert rec["adjusted"]
    written = json.loads((box / "verdict.json").read_text(encoding="utf-8"))
    assert written["weighted"] == 2.0
    assert (box / "score.json").exists()


def test_rollup_aggregates_two_boxes(tmp_path):
    for i, scores in enumerate((FULL3, FULL1), start=1):
        box = tmp_path / f"box{i}"
        box.mkdir()
        (box / "verdict.json").write_text(json.dumps({
            "scenario": f"s{i}", "scores": scores,
            "weighted": judge.weighted(scores),
            "verdict": judge.verdict_for(scores),
            "incidents": [{"round": 2, "dim": "memory", "what": "记错时间"}],
            "notes": ""}, ensure_ascii=False), encoding="utf-8")
    rep = judge.rollup(tmp_path)
    assert rep["sessions"] == 2 and rep["scored"] == 2
    assert rep["verdicts"]["pass"] == 1 and rep["verdicts"]["fail"] == 1
    assert rep["weighted_median"] == 2.0
    assert rep["dim_mean"]["persona"] == 2.0
    assert len(rep["incidents"]) == 2
    assert (tmp_path / "rollup.json").exists()


def test_rollup_marks_broken_verdict(tmp_path):
    box = tmp_path / "bad"
    box.mkdir()
    (box / "verdict.json").write_text(json.dumps({"scores": {"persona": 1}}),
                                      encoding="utf-8")
    rep = judge.rollup(tmp_path)
    assert rep["broken"] == 1 and rep["scored"] == 0


# ── 文档守卫 ──────────────────────────────────────────────────────────────

def test_rubric_md_weights_match_code():
    """rubric.md 的权重表改了但代码没改（或反之）→ 这里红。"""
    text = (_ROOT / "scripts/sim/rubric.md").read_text(encoding="utf-8")
    for weight in ("30", "25", "20", "15", "10"):
        assert f"| {weight} |" in text, f"rubric.md 缺少权重 {weight}"
    for cn in judge.DIM_CN.values():
        assert cn in text, f"rubric.md 缺少维度 {cn}"
