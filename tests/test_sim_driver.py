# -*- coding: utf-8 -*-
"""模拟 driver 的接口门禁（2026-10-29 批次 1）

不跑真链路（那要 5–20 秒一场，属于冒烟不属于门禁），只钉住四件容易腐化的接口：

  S-1 邮箱幂等：同一 seq 重读不重放 —— 编排会话重启后不会重演已答轮次；
  S-2 坏行不卡场：JSONL 里混进半截记录时，后面的有效回复仍能取到；
  S-3 四个 provider 全被打桩：漏一个就会在沙箱里真出站；
  S-4 场景默认值与沙箱变量：`PURESIS_DATA_ROOT` 必须在 import src 前落地。
"""
import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mailbox_mod = _load("sim_mailbox_for_test", "scripts/sim/mailbox.py")
driver_mod = _load("sim_driver_for_test", "scripts/sim/driver.py")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _restore_tools_execute():
    """install_stubs 会把 `tools_spec.execute` 换成屏蔽包装，替换是进程级的。

    driver 单次跑完进程就退，没影响；但 pytest 全档是一个进程，包装会一路留到
    后面的 `test_tools_spec`（2026-10-29 实测红三条：危险工具不再被判危险）。
    每个用例结束都把原函数还原回去。
    """
    yield
    driver_mod.uninstall_tool_shield()


# ── S-1 / S-2 邮箱 ────────────────────────────────────────────
def test_mailbox_reply_is_idempotent(tmp_path):
    box = mailbox_mod.Mailbox(tmp_path / "box")
    box.publish_call(1, provider="deepseek", max_tokens=8,
                     messages=[{"role": "user", "content": "在吗"}],
                     system_prompt="你是银狼")

    box.in_path.write_text(json.dumps({"seq": 1, "content": "在"}),
                           encoding="utf-8")
    assert box.wait_reply(1, timeout=0.5) == "在"
    # 同一 seq 再问一次：不许因为文件里还有旧行而重放/串味
    assert box.wait_reply(1, timeout=0.5) == "在"

    box.in_path.write_text(
        json.dumps({"seq": 1, "content": "在"}) + "\n"
        + json.dumps({"seq": 2, "content": "嗯"}) + "\n", encoding="utf-8")
    assert box.wait_reply(2, timeout=0.5) == "嗯"


def test_mailbox_skips_malformed_lines(tmp_path):
    box = mailbox_mod.Mailbox(tmp_path / "box")
    box.in_path.write_text(
        '{"seq": 3, "content": "半截\n'
        '{"seq": 4, "content": "完整"}\n', encoding="utf-8")
    assert box.wait_reply(4, timeout=0.5) == "完整", "一条坏行把整场卡死了"


def test_mailbox_call_record_shape(tmp_path):
    box = mailbox_mod.Mailbox(tmp_path / "box")
    box.publish_call(7, provider="deepseek", max_tokens=2048,
                     messages=[{"role": "user", "content": "x"}],
                     system_prompt="sys")
    row = json.loads(box.out_path.read_text(encoding="utf-8").strip())
    assert row["seq"] == 7 and row["kind"] == "call"
    assert row["system_chars"] == 3
    assert row["messages"] == [{"role": "user", "content": "x"}]


# ── S-3 打桩覆盖面 ───────────────────────────────────────────
def test_install_stubs_covers_all_providers(tmp_path):
    api = SimpleNamespace()
    box = mailbox_mod.Mailbox(tmp_path / "box")
    bridge = driver_mod.Bridge(box, "echo", timeout=1)
    driver_mod.install_stubs(api, bridge, "deepseek")

    for name in ("_chat_with_deepseek", "_chat_with_openai",
                 "_chat_with_claude", "_chat_with_local"):
        fn = getattr(api, name, None)
        assert callable(fn), f"{name} 没被打桩 —— 沙箱会真出站"
        out = asyncio.run(fn([{"role": "user", "content": "hi"}],
                             SimpleNamespace(system_prompt="s"), 128))
        assert out.startswith("[sim-echo]"), out
    assert bridge.calls == 4


def test_install_stubs_takes_extra_positional_args(tmp_path):
    """生产调用带 thinking/scene 位置参数 —— stub 必须吃得下（真炸过一次）。"""
    api = SimpleNamespace()
    box = mailbox_mod.Mailbox(tmp_path / "box")
    bridge = driver_mod.Bridge(box, "echo", timeout=1)
    driver_mod.install_stubs(api, bridge, "deepseek")

    out = asyncio.run(api._chat_with_deepseek(
        [{"role": "user", "content": "hi"}],
        SimpleNamespace(system_prompt="s"), 128, True, "base"))
    assert out.startswith("[sim-echo]")


def test_install_stubs_blocks_tool_and_stream_paths(tmp_path):
    """工具循环与流式路径自己拿 client 发请求 —— 2026-10-29 实测真出站过。

    `tool_loop.py:110` 走 `chat_tools()`，它内部 `client.chat.completions.create()`，
    完全绕开 `_chat_with_*`。只打 provider 桩时主回复会一路真出站（真烧了 API），
    所以这两条路径必须单独钉住，client 本身也要换哨兵。
    """
    import pytest

    api = SimpleNamespace(deepseek_client=object(), openai_client=object(),
                          claude_client=None)
    box = mailbox_mod.Mailbox(tmp_path / "box")
    bridge = driver_mod.Bridge(box, "echo", timeout=1)
    driver_mod.install_stubs(api, bridge, "deepseek")

    reply = asyncio.run(api.chat_tools(
        [{"role": "user", "content": "hi"}],
        SimpleNamespace(system_prompt="s", max_tokens=8), []))
    assert reply.text.startswith("[sim-echo]"), reply.text
    assert reply.tool_calls == []

    async def drain():
        return [chunk async for chunk in api.chat_stream(
            [{"role": "user", "content": "hi"}], SimpleNamespace(system_prompt="s"))]
    assert asyncio.run(drain()) == ["[sim-echo] 收到 1 条，最后一条 2 字。"]

    for attr in ("deepseek_client", "openai_client", "claude_client"):
        with pytest.raises(RuntimeError, match="禁止出站"):
            getattr(api, attr).chat


# ── S-4 场景与沙箱 ───────────────────────────────────────────
def test_load_scenario_fills_defaults(tmp_path):
    p = tmp_path / "s1.json"
    p.write_text(json.dumps({"persona": "银狼"}), encoding="utf-8")
    scn = driver_mod.load_scenario(p, "谁", 7)
    assert scn["rounds"] == 7
    assert scn["contact_id"] == "sim_s1"
    assert scn["sender_name"] == "主人"
    assert scn["trust_tier"] == 3


def test_prepare_env_pins_data_root(tmp_path, monkeypatch):
    sandbox = tmp_path / "sandbox"
    monkeypatch.setenv("PURESIS_DATA_ROOT", "旧值")
    driver_mod.prepare_env(sandbox)
    import os
    assert os.environ["PURESIS_DATA_ROOT"] == str(sandbox)
    assert sandbox.is_dir()
    assert str(ROOT) in sys.path
