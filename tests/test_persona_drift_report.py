import json
import os
import subprocess
import sys


def invoke(src, dst, raw):
    src.write_text(raw, encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    return subprocess.run([sys.executable, "scripts/persona_drift_report.py", str(src), "--out", str(dst)],
                          capture_output=True, text=True, encoding="utf-8", env=env)


def jl(*rows):
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"


def test_dual_personas_and_no_sentinel_leak(tmp_path):
    sentinel = "SENTINEL_TEXT_9f3a"
    raw = jl({"persona": "银狼", "reply": sentinel + "甲"}, {"persona": "银狼", "reply": "乙"},
             {"persona": "流萤", "reply": sentinel + "丙"}, {"persona": "流萤", "reply": "丁"})
    src, dst = tmp_path / "in.jsonl", tmp_path / "out.json"
    p = invoke(src, dst, raw)
    assert p.returncode == 0, p.stderr
    text = dst.read_text(encoding="utf-8")
    out = json.loads(text)
    assert out["total"] == 4 and set(out["personas"]) == {"银狼", "流萤"}
    for name in ("银狼", "流萤"):
        st = out["personas"][name]
        assert st["count"] == 2 and 0 <= st["mean_score"] <= 1 and 0 <= st["flagged"] <= 2
    assert sentinel not in text + p.stdout + p.stderr


def test_broken_json_nonzero_and_preserves_existing_output(tmp_path):
    src, dst = tmp_path / "in.jsonl", tmp_path / "out.json"
    old = '{"previous": "已有输出"}\n'
    dst.write_text(old, encoding="utf-8")
    raw = '{"persona":"银狼","reply":"正常"}\n{"persona":"流萤","reply":\n'
    p = invoke(src, dst, raw)
    assert p.returncode != 0
    assert dst.read_text(encoding="utf-8") == old


def test_unknown_persona_rejected_without_report(tmp_path):
    src, dst = tmp_path / "in.jsonl", tmp_path / "out.json"
    raw = '{"persona":"银狼","reply":"正常"}\n{"persona":"未知角色","reply":"拒绝"}\n'
    p = invoke(src, dst, raw)
    assert p.returncode != 0
    assert not dst.exists()
