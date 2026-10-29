# -*- coding: utf-8 -*-
"""工具标记协议（批次 2）—— `[[tool:name {...}]]` 的解析与渲染

这层的失败模式都是静默的：标记没被识别 → 工具一次没调 → 整场"通过"但其实
什么都没测。所以每条断言都掐在"标记到底有没有变成调用"上。
"""
from __future__ import annotations

import importlib.util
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


tm = _load("sim_tool_markup", "scripts/sim/tool_markup.py")


def test_plain_text_passes_through():
    res = tm.parse("今天有点累。")
    assert res.clean == "今天有点累。"
    assert res.calls == [] and res.errors == []
    assert res.ok


def test_single_call_is_parsed_and_stripped():
    text = '先记一下 [[tool:remember_about_me {"fact":"她怕黑"}]] 好了。'
    res = tm.parse(text)
    assert "[[tool:" not in res.clean
    assert res.clean.endswith("好了。")
    assert res.calls == [{"name": "remember_about_me", "arguments": {"fact": "她怕黑"}}]
    assert res.ok


def test_empty_arguments_are_allowed():
    res = tm.parse("[[tool:list_my_reminders]]")
    assert res.calls == [{"name": "list_my_reminders", "arguments": {}}]
    assert res.clean == ""


def test_multiple_calls_on_separate_lines():
    text = (tm.render("a_tool", {"x": 1}) + "\n中间一句话\n" + tm.render("b_tool"))
    res = tm.parse(text)
    assert [c["name"] for c in res.calls] == ["a_tool", "b_tool"]
    assert "中间一句话" in res.clean
    assert "[[tool:" not in res.clean


def test_brace_inside_string_does_not_confuse_scanner():
    text = '[[tool:search_memory {"q": "}} 不是结尾"}]]'
    res = tm.parse(text)
    assert res.calls[0]["arguments"] == {"q": "}} 不是结尾"}


def test_bad_json_records_error_and_drops_call():
    res = tm.parse('[[tool:remember_about_me {"fact": }]]')
    assert res.calls == []
    assert [e.reason for e in res.errors] == ["bad-json"]
    assert res.clean == ""


def test_non_object_arguments_rejected():
    # 注意：参数以 `]` 结尾会先撞上闭合符，所以用字符串字面量构造"合法 JSON 但不是对象"
    res = tm.parse('[[tool:x "just-a-string"]]')
    assert res.calls == []
    assert [e.reason for e in res.errors] == ["not-object"]


def test_bad_name_rejected():
    res = tm.parse("[[tool:9lives {}]]")
    assert res.calls == []
    assert [e.reason for e in res.errors] == ["bad-name"]


def test_unclosed_markup_is_stripped_and_reported():
    res = tm.parse('前面可以 [[tool:a {"x":1}\n后面不该被吞掉')
    assert res.errors and res.errors[0].reason == "unclosed"
    # 未闭合的标记只剔到行尾：下一行必须活着
    assert "后面不该被吞掉" in res.clean
    assert "[[tool:" not in res.clean


def test_too_long_body_rejected():
    big = "x" * (tm.MAX_BODY + 10)
    res = tm.parse('[[tool:a {"q": "' + big + '"}]]')
    assert [e.reason for e in res.errors] == ["too-long"]
    assert res.calls == []


def test_known_flag_marks_unknown_tool_but_keeps_call():
    res = tm.parse(tm.render("no_such_tool"), known={"remember_about_me"})
    assert res.calls == [{"name": "no_such_tool", "arguments": {}, "known": False}]


def test_render_roundtrip():
    text = tm.render("remind_me_at", {"what": "牙医", "at": "2026-10-29 15:00"})
    assert text.startswith("[[tool:remind_me_at ")
    res = tm.parse(text)
    assert res.calls[0]["arguments"] == {"what": "牙医", "at": "2026-10-29 15:00"}


def test_strip_keeps_only_prose():
    assert tm.strip("a[[tool:x {}]]b") == "ab"


def test_blank_runs_collapsed():
    res = tm.parse("第一行\n\n\n\n第二行 [[tool:x {}]]")
    assert res.clean == "第一行\n\n第二行"
