r"""ComfyUI 工具的门禁（2026-11-02）。

守三件"错了会很难查"的事：

1. **UI 格式 → API 格式的映射**。工作流文件里是 `nodes/links`，`/prompt` 要的是
   `{id: {class_type, inputs}}`。错一位（比如 seed 后面那格 `control_after_generate`
   没跳过），服务端不会说"你错位了"，它只会拿错的步数去跑，出图难看但不报错。
2. **长任务不能同步等**。视频 5~7 分钟，工具必须能"提交完先回去说话"。
3. **没起服务时要说人话**，而不是抛 URLError。
"""
from __future__ import annotations

import asyncio
import json

import pytest

from src.tools import builtin_comfy as C
from src.tools.spec import (
    DANGER_CONFIRM,
    DANGER_SAFE,
    GROUP_COMPUTER,
    ToolContext,
    ToolRegistry,
)

INFO = {
    "CheckpointLoaderSimple": {
        "input": {"required": {"ckpt_name": [["a.safetensors"]]}}
    },
    "CLIPTextEncode": {
        "input": {"required": {
            "text": ["STRING", {"multiline": True}],
            "clip": ["CLIP"],
        }}
    },
    "KSampler": {
        "input": {"required": {
            "model": ["MODEL"],
            "seed": ["INT", {"default": 0, "control_after_generate": True}],
            "steps": ["INT", {"default": 20}],
        }}
    },
}

UI = {
    "nodes": [
        {"id": 1, "type": "CheckpointLoaderSimple",
         "widgets_values": ["a.safetensors"], "inputs": []},
        {"id": 2, "type": "CLIPTextEncode",
         "widgets_values": ["一只猫"], "inputs": [{"name": "clip", "link": 1}]},
        {"id": 3, "type": "KSampler",
         # seed 后面那一格是前端的 control_after_generate（"randomize"/"fixed"），
         # 真实文件里一直有；不模拟它测不出错位。
         "widgets_values": [7, "randomize", 20],
         "inputs": [{"name": "model", "link": 2}]},
    ],
    "links": [
        [1, 1, 0, 2, 0, "CLIP"],
        [2, 1, 0, 3, 0, "MODEL"],
    ],
}


@pytest.fixture()
def ctx():
    return ToolContext(persona_name="银狼", contact_id="owner:银狼", is_owner=True)


@pytest.fixture()
def ws(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "data_root", lambda: tmp_path)
    return tmp_path


def _spec(name):
    reg = ToolRegistry()
    C.register_into(reg)
    spec = reg.get(name)
    assert spec is not None, f"{name} 没注册"
    return spec


# ── 注册面 ────────────────────────────────────────────────────
def test_all_six_tools_are_registered():
    reg = ToolRegistry()
    C.register_into(reg)
    names = {"comfy_status", "comfy_start", "comfy_run",
             "comfy_result", "comfy_free", "comfy_workflows"}
    got = set(reg.names()) if hasattr(reg, "names") else set()
    assert names <= got or all(reg.get(n) for n in names)


def test_tools_live_in_the_computer_group_and_are_owner_only():
    for name in ("comfy_status", "comfy_start", "comfy_run",
                 "comfy_result", "comfy_free", "comfy_workflows"):
        spec = _spec(name)
        assert spec.group == GROUP_COMPUTER, f"{name} 不在 computer 组"
        assert spec.owner_only is True, f"{name} 必须 owner_only —— 群里不能动显卡"


def test_workflows_lists_names_without_suffix(tmp_path, monkeypatch):
    """她要知道"有哪些模板"才用得上 comfy_run —— 只给一个例子等于只会那一个。"""
    wf = tmp_path / "workflows"
    (wf / "高质量文生图").mkdir(parents=True)
    (wf / "高质量文生图" / "写实人像.json").write_text("{}", encoding="utf-8")
    (wf / "H3稳定_5秒_通用.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(C, "workflow_dir", lambda: wf)
    res = asyncio.run(C._workflows({}, ToolContext(
        persona_name="银狼", contact_id="owner:银狼", is_owner=True)))
    assert res.ok
    assert res.data["count"] == 2
    assert "H3稳定_5秒_通用" in res.text
    assert "写实人像" in res.text and ".json" not in res.text
    assert "高质量文生图" in res.text


def test_only_status_and_result_are_safe():
    """查状态不该要确认；起服务、跑任务、放显存都算"动显卡"。"""
    assert _spec("comfy_status").danger == DANGER_SAFE
    assert _spec("comfy_result").danger == DANGER_SAFE
    for name in ("comfy_start", "comfy_run", "comfy_free"):
        assert _spec(name).danger == DANGER_CONFIRM


def test_run_timeout_covers_a_video_job():
    """一次视频 5~7 分钟，工具超时必须比它长，否则会被工具层自己掐断。"""
    assert _spec("comfy_run").timeout >= 600


# ── UI → API ─────────────────────────────────────────────────
def test_widget_order_matches_object_info_and_links_become_refs():
    api = C.ui_to_api(UI, INFO)
    assert api["2"]["inputs"]["text"] == "一只猫"
    assert api["2"]["inputs"]["clip"] == ["1", 0]
    assert api["3"]["inputs"]["model"] == ["1", 0]


def test_seed_skips_the_control_after_generate_slot():
    """seed 后面那格是前端控件，不进 inputs —— 不跳过就会把 steps 读成 7。"""
    api = C.ui_to_api(UI, INFO)
    assert api["3"]["inputs"]["seed"] == 7
    assert api["3"]["inputs"]["steps"] == 20, "错位了：control_after_generate 没跳过"


def test_meta_nodes_are_dropped():
    ui = {"nodes": [
        {"id": 1, "type": "Note", "widgets_values": ["备注"]},
        {"id": 2, "type": "Reroute"},
        {"id": 3, "type": "CheckpointLoaderSimple",
         "widgets_values": ["a.safetensors"], "inputs": []},
    ], "links": []}
    api = C.ui_to_api(ui, INFO)
    assert sorted(api) == ["3"]


def test_markdown_note_is_dropped_too():
    """H3 稳定档里那些带标题的说明框是 MarkdownNote；漏了整份工作流会被服务端打回。"""
    ui = {"nodes": [
        {"id": 11, "type": "MarkdownNote", "title": "MiniMax H3 Director · t2v",
         "widgets_values": ["# 说明"]},
        {"id": 3, "type": "CheckpointLoaderSimple",
         "widgets_values": ["a.safetensors"], "inputs": []},
    ], "links": []}
    api = C.ui_to_api(ui, INFO)
    assert sorted(api) == ["3"]


def test_bdgroup_occupies_a_slot_and_stays_required():
    """BDGROUP 是输入分组标题：它占 widgets_values 一格，**而且要写进 inputs**。

    漏了（或只占位不入参）会连锁两次：先 `invalid_input_type`（scheduler 的
    'simple' 被喂给 shift_audio），再 `required_input_missing: bd_grp_sample`。
    """
    info = {"G": {"input": {"required": {
        "bd_grp_sample": ["BDGROUP", {}],
        "cfg": ["FLOAT", {"default": 1.0}],
    }}}}
    ui = {"nodes": [{"id": 5, "type": "G", "widgets_values": ["采样设置", 3.5]}],
          "links": []}
    api = C.ui_to_api(ui, info)
    assert api["5"]["inputs"] == {"bd_grp_sample": "采样设置", "cfg": 3.5}


def test_dynamic_combo_counts_as_a_widget():
    """`COMFY_DYNAMICCOMBO_V3`（SaveVideo 的 format/codec）不认就缺 format。"""
    info = {"SaveVideo": {"input": {"required": {
        "video": ["VIDEO", {}],
        "filename_prefix": ["STRING", {"default": "video/x"}],
        "format": ["COMFY_DYNAMICCOMBO_V3", {}],
    }}}}
    ui = {"nodes": [{"id": 7, "type": "SaveVideo",
                     "widgets_values": ["稳定档/H3_5秒", "auto"],
                     "inputs": [{"name": "video", "link": 1}]}],
          "links": [[1, 6, 0, 7, 0, "VIDEO"]]}
    api = C.ui_to_api(ui, info)
    assert api["7"]["inputs"]["format"] == "auto"
    assert api["7"]["inputs"]["video"] == ["6", 0]


# ── 提示词注入 ────────────────────────────────────────────────
def test_timeline_prompt_is_rewritten():
    """真正的提示词在 timeline_data 的 global.prompt 里，不是 global_prompt 输入。"""
    import json
    raw = json.dumps({"version": 1, "global": {"prompt": "模板例句"},
                      "segments": [{"prompt": ""}]}, ensure_ascii=False)
    out = C._rewrite_timeline_prompt(raw, "雨夜黑猫")
    data = json.loads(out)
    assert data["global"]["prompt"] == "雨夜黑猫"
    assert data["segments"][0]["prompt"] == "雨夜黑猫"


def test_timeline_keeps_per_segment_prompts_for_multi_shot():
    import json
    raw = json.dumps({"global": {"prompt": "总述"},
                      "segments": [{"prompt": "第一镜：猫"}, {"prompt": ""}]},
                     ensure_ascii=False)
    data = json.loads(C._rewrite_timeline_prompt(raw, "新词"))
    assert data["global"]["prompt"] == "新词"
    assert data["segments"][0]["prompt"] == "第一镜：猫", "作者写好的分镜不要覆盖"
    assert data["segments"][1]["prompt"] == "新词"


def test_rewrite_timeline_ignores_non_json():
    assert C._rewrite_timeline_prompt("不是 JSON", "x") is None
    assert C._rewrite_timeline_prompt('{"a": 1}', "x") is None



# ── 工作流查找 ────────────────────────────────────────────────
def test_missing_workflow_lists_nearby_names(tmp_path, monkeypatch):
    wf = tmp_path / "user" / "default" / "workflows" / "稳定档工作流"
    wf.mkdir(parents=True)
    (wf / "H3稳定_5秒_通用.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(C, "workflow_dir", lambda: tmp_path / "user" / "default" / "workflows")

    ok, why = C.load_workflow("H3稳定_5秒_通用")
    assert ok == {}

    miss, why = C.load_workflow("不存在的东西")
    assert miss is None
    assert "H3稳定_5秒_通用" in why, "报错要把候选名带上，不然她只能干瞪眼"


# ── 产物解析 ─────────────────────────────────────────────────
def test_output_collection_reads_every_known_key():
    hist = {"p1": {"outputs": {
        "9": {"gifs": [{"filename": "a.mp4", "subfolder": "", "type": "output"}]},
        "10": {"images": [{"filename": "b.png", "subfolder": "x", "type": "output"}]},
        "11": {"videos": [{"filename": "c.webm", "subfolder": ""}]},
    }}}
    files = C._collect_outputs(hist, "p1")
    names = {f["filename"] for f in files}
    assert names == {"a.mp4", "b.png", "c.webm"}
    assert any(f["subfolder"] == "x" for f in files)


# ── 行为 ──────────────────────────────────────────────────────
def test_run_without_server_says_so_instead_of_crashing(ws, ctx, monkeypatch):
    monkeypatch.setattr(C, "server_up", lambda timeout=3.0: False)
    res = asyncio.run(C._run({"workflow": "whatever", "prompt": "x"}, ctx))
    assert res.ok is False
    assert "没在跑" in res.text


def test_run_long_job_returns_job_id_and_state(ws, ctx, monkeypatch):
    """交完没跑完时必须给 job_id，而不是干等或报错。"""
    monkeypatch.setattr(C, "server_up", lambda timeout=3.0: True)
    monkeypatch.setattr(C, "load_workflow", lambda name: (UI, ""))
    monkeypatch.setattr(C, "_object_info", lambda: INFO)
    monkeypatch.setattr(C, "_post", lambda path, payload, timeout=20.0: {"prompt_id": "p-1"})

    async def _never(prompt_id, wait_s):
        return {"done": False}

    monkeypatch.setattr(C, "_await_prompt", _never)
    res = asyncio.run(C._run({"workflow": "w", "prompt": "一只猫", "wait_s": 10}, ctx))
    assert res.ok is True
    assert res.data["status"] == "running"
    job = res.data["job_id"]
    assert C._state_path(job).is_file(), "状态要落盘，否则 comfy_result 查不到"
    assert C._read_state(job)["prompt_id"] == "p-1"


def test_result_reports_a_finished_job(ws, ctx, monkeypatch):
    C._write_state("job-x", status="done", prompt_id="p-1",
                   files=[{"path": "D:/out/a.mp4"}])
    res = asyncio.run(C._result({"job_id": "job-x"}, ctx))
    assert res.ok is True
    assert "a.mp4" in res.text


def test_result_of_unknown_job_says_so(ws, ctx):
    res = asyncio.run(C._result({"job_id": "nope"}, ctx))
    assert res.ok is False
    assert "nope" in res.text
