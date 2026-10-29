# -*- coding: utf-8 -*-
"""场景矩阵（批次 2）—— 组合覆盖、seed 可复现、contact 复用

矩阵的价值全在"下次跑出来的东西和这次一样"：不可复现的随机场景等于每次都在
测不同的东西，回归就没法比较。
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


mx = _load("sim_matrix", "scripts/sim/matrix.py")


def test_personas_match_smoke_list():
    smoke = (_ROOT / "scripts/sim/smoke.py").read_text(encoding="utf-8")
    for persona in mx.PERSONAS:
        assert f'"{persona}"' in smoke, f"smoke 里没有 {persona}"


def test_build_covers_every_persona_face(tmp_path):
    made = mx.build(tmp_path)
    assert len(made) == len(mx.PERSONAS) * len(mx.FACES) == 15
    seen = {(s["persona"], s["face"]) for s in made}
    for persona in mx.PERSONAS:
        for face, _, _ in mx.FACES:
            assert (persona, face) in seen
    assert len(list(tmp_path.glob("*.json"))) == 15


def test_seed_is_reproducible(tmp_path):
    a = mx.build(tmp_path / "a", seed=7)
    b = mx.build(tmp_path / "b", seed=7)
    assert [s["name"] for s in a] == [s["name"] for s in b]
    assert [s["script"] for s in a] == [s["script"] for s in b]


def test_different_seed_changes_picks(tmp_path):
    a = mx.build(tmp_path / "a", seed=1)
    c = mx.build(tmp_path / "c", seed=999)
    assert [s["name"] for s in a] != [s["name"] for s in c]


def test_scenario_fields_and_script_length(tmp_path):
    made = mx.build(tmp_path)
    for s in made:
        for key in ("name", "persona", "contact_id", "trust_tier",
                    "sender_name", "rounds", "arc", "event", "script", "assert"):
            assert key in s, f"{s['name']} 缺 {key}"
        assert 0 < len(s["script"]) <= 24
        assert s["rounds"] in {r for _, r, _ in mx.ARCS}
        assert 3 <= s["trust_tier"] <= 6


def test_shared_contact_across_arcs(tmp_path):
    made = mx.build(tmp_path)
    by_key: dict = {}
    for s in made:
        by_key.setdefault((s["persona"], s["face"]), set()).add(s["contact_id"])
    for key, contacts in by_key.items():
        assert len(contacts) == 1, f"{key} 没共用 contact: {contacts}"


def test_isolated_contacts_are_unique(tmp_path):
    made = mx.build(tmp_path, isolated=True)
    assert len({s["contact_id"] for s in made}) == len(made)


def test_group_face_is_flagged(tmp_path):
    made = mx.build(tmp_path)
    for s in made:
        assert bool(s.get("is_group")) == (s["face"] == "group")


def test_nightly_count_and_uniqueness(tmp_path):
    picked = mx.nightly(tmp_path, count=8, seed=3)
    assert len(picked) == 8
    assert len({s["name"] for s in picked}) == 8
    assert len(list(tmp_path.glob("*.json"))) == 8


def test_arc_weights_favor_short():
    import random
    rng = random.Random(1)
    counts = {"short": 0, "long": 0, "epic": 0}
    for _ in range(2000):
        key, _rounds = mx.pick_arc(rng)
        counts[key] += 1
    assert counts["short"] > counts["long"] > counts["epic"]


def test_script_contains_event_beats(tmp_path):
    made = mx.build(tmp_path)
    for s in made:
        beats = mx.EVENTS[s["event"]]
        assert any(b in s["script"] for b in beats), f"{s['name']} 里没有事件台词"


def test_scenarios_are_json_serialisable(tmp_path):
    made = mx.build(tmp_path)
    for s in made:
        json.dumps(s, ensure_ascii=False)
