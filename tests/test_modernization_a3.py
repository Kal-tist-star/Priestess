"""A3 门禁 — 流式/非流式走 SDK 原生异步，不再靠线程桥

这一批的失败模式同样是**静默的**：线程桥能跑通、测试也能绿，但从头到尾
多了一层线程 + 队列 + call_soon_threadsafe。它不会报错，只会带来：
· 每个并发请求多占一个 OS 线程（`_semaphore` 允许 3 并发 → 3 个常驻线程）；
· 线程里抛的异常必须手动搬回事件循环，漏一处就变成"流无声地断掉"；
· 队列的 `None` 哨兵与真实异常共用一条通道，边界一错就卡死。

判据分三层：①生产路径造出来的客户端必须是 async 版；②分派逻辑认得出 async
客户端（否则悄悄走兜底）；③兜底分支仍然存在（测试替身要用，不能一刀切删掉）。
"""

import ast
import inspect

from src.core import api_client


# ── 客户端必须是异步版 ───────────────────────────────────────────────

def test_initialize_builds_async_clients():
    """三处构造（claude / openai / deepseek）都必须是 AsyncXxx。

    退回同步客户端不会报错：`_is_async_openai()` 为 False，代码默默走线程桥
    兜底分支 —— 和迁移前一模一样，等于 A3 白做。
    """
    src = inspect.getsource(api_client.APIClient._initialize_clients)
    assert "anthropic.AsyncAnthropic" in src
    assert "openai.AsyncOpenAI" in src
    assert "anthropic.Anthropic(" not in src, "claude 客户端退回同步版了"
    assert "openai.OpenAI(" not in src, "openai 客户端退回同步版了"


def test_deepseek_init_uses_async_client():
    src = inspect.getsource(api_client.APIClient._init_deepseek)
    assert "openai.AsyncOpenAI" in src
    assert "openai.OpenAI(" not in src


def test_update_api_keys_uses_async_clients():
    src = inspect.getsource(api_client.APIClient.update_api_keys)
    assert "anthropic.AsyncAnthropic" in src
    assert "openai.AsyncOpenAI" in src


# ── 分派：认得出 async 客户端 ────────────────────────────────────────

def test_async_detector_recognizes_real_clients():
    """两个判定函数必须认得出真实 SDK 类型

    如果恒返回 False，生产环境永远走兜底线程桥，而且没有任何报错。
    """
    import anthropic
    import openai

    a = anthropic.AsyncAnthropic(api_key="sk-test")
    o = openai.AsyncOpenAI(api_key="sk-test")
    try:
        assert api_client._is_async_anthropic(a) is True
        assert api_client._is_async_openai(o) is True
    finally:
        # 同步版必须判 False —— 它们是兜底分支的输入
        sa = anthropic.Anthropic(api_key="sk-test")
        so = openai.OpenAI(api_key="sk-test")
        assert api_client._is_async_anthropic(sa) is False
        assert api_client._is_async_openai(so) is False


def test_async_detector_is_safe_on_duck_typed_test_doubles():
    """测试替身（SimpleNamespace）不能把判定函数炸掉"""
    from types import SimpleNamespace

    assert api_client._is_async_openai(SimpleNamespace()) is False
    assert api_client._is_async_anthropic(None) is False


def test_stream_and_chat_all_branch_on_async():
    """四个入口都要有 async 分支

    只改其中一个 = 一半流量仍走线程桥，而且从外部完全看不出来。
    """
    for fn in (
        api_client.APIClient._stream_openai_real,
        api_client.APIClient._stream_claude_real,
        api_client.APIClient._chat_with_openai,
        api_client.APIClient._chat_with_claude,
        api_client.APIClient._chat_with_deepseek,
    ):
        src = inspect.getsource(fn)
        assert "_is_async_openai(client)" in src or "_is_async_openai(self." in src \
            or "_is_async_anthropic(self." in src, f"{fn.__name__} 没有异步分支"


# ── 兜底分支必须保留（不是死代码） ──────────────────────────────────

def test_thread_fallback_survives_for_test_doubles():
    """线程桥兜底要留着

    既有几十个用例用 `SimpleNamespace` 造客户端，它们没有 `async for`。
    一刀切删掉兜底会让这些用例全红，而不是"更现代"。
    """
    openai_src = inspect.getsource(api_client.APIClient._stream_openai_real)
    claude_src = inspect.getsource(api_client.APIClient._stream_claude_real)
    assert "threading.Thread" in openai_src, "openai 流式兜底没了"
    assert "threading.Thread" in claude_src, "claude 流式兜底没了"


def test_non_stream_paths_have_a_sync_fallback():
    """非流式同理：async 客户端走 await，其余走 run_in_executor"""
    for fn in (
        api_client.APIClient._chat_with_claude,
        api_client.APIClient._chat_with_openai,
        api_client.APIClient._chat_with_deepseek,
    ):
        src = inspect.getsource(fn)
        assert "run_in_executor" in src, f"{fn.__name__} 的同步兜底没了"


def test_no_stray_get_running_loop_in_dead_code():
    """`get_running_loop()` 只应出现在兜底分支里"""
    tree = ast.parse(inspect.getsource(api_client))
    calls = [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get_running_loop"
    ]
    # 兜底分支每处一个（openai 流式 / claude 流式 / 三个非流式），
    # 数量变化本身不是错，但不该凭空暴涨 —— 说明有人又在主路径上拿了 loop
    assert len(calls) <= 8, f"get_running_loop 出现 {len(calls)} 次，主路径可能又在线程化"
