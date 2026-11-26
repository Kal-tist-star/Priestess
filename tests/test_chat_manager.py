import ast
import pytest
import asyncio
from pathlib import Path
from types import SimpleNamespace

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatSession


def test_build_session():
    cm = ChatManager.__new__(ChatManager)
    s = cm._build_session("银狼", "测试会话")
    assert s.persona_id == "银狼"
    assert s.title == "测试会话"
    assert s.id  # uuid 非空


def test_get_ai_response_returns_none_without_session():
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = None
    assert asyncio.run(cm.get_ai_response()) is None


def test_add_user_message():
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = ChatSession(id="test-1", title="测试", persona_id="银狼")
    cm.is_game_mode = False
    cm.storage = SimpleNamespace(
        commit_user_message=lambda session, message, submission_id: (message, True),
    )

    msg = cm.add_user_message("你好")
    assert msg is not None
    assert msg.role == "user"
    assert msg.content == "你好"
    assert len(cm.current_session.messages) == 1
    assert cm.current_session.messages[0].content == "你好"


def test_set_game_mode():
    cm = ChatManager.__new__(ChatManager)
    cm.is_game_mode = False
    cm.set_game_mode(True)
    assert cm.is_game_mode is True
    cm.set_game_mode(False)
    assert cm.is_game_mode is False


# ── chat_manager 拆分批 1 门禁（2026-10-03）────────────────────────────
# 见 docs/superpowers/plans/2026-10-03-chatmanager-split.md：
# 服务取件器（26 个 _get_* + _is_local）已迁 src/core/chat_parts/service_getters.py。
# 本组门禁钉三件事：①27 名住 mixin、不回流 ChatManager 类体；②ChatManager 上仍可达；
# ③chat_manager.py 只许瘦不许涨（LOC 棘轮，每完成一批拆分的实测值下调）。

_GETTERS = (
    "_get_memory", "_get_config", "_get_emotion_analyzer", "_get_emotion_tracker",
    "_get_mood_engine", "_get_relationship", "_get_episodic", "_get_proactive",
    "_get_user_profile", "_get_core_memory", "_get_life_sim", "_get_insights_text",
    "_get_quality_scorer", "_get_topic_chain", "_get_dashboard",
    "_get_milestone_service", "_get_rep_detector", "_get_briefing",
    "_get_correction_learner", "_get_rhythm_analyzer", "_get_emotion_anchor",
    "_get_persona_evolution", "_get_personality_core", "_get_conversation_mode",
    "_get_inner_monologue", "_get_de_ai_processor", "_is_local",
)
_CM_PATH = "src/core/chat_manager.py"
_MIXIN_PATH = "src/core/chat_parts/service_getters.py"
_LOC_PIN = 1489  # 批 1 拆后 2810；2026-10-19 P0 补 scene= +4；2026-10-21 B2.1 三条回复
#                 出口各挂一行 _route_reply_outbound +2（功能性新增，逻辑在 chat_parts/
#                 contact_view.py）；2026-10-21 A 线 P3 在 add_user_message 里挂
#                 note_user_reply +3、同时把该函数内多余空行压掉 -6，净 -3 → 2813。
#                 2026-10-21 A 线 P4 在 add_user_message 里挂 note_user_tapped +7、
#                 并行压掉 14 个连续空行 -14，净 -7 → 2806。
#                 2026-10-22 批 2 把 C4 文本后处理（_humanize_response）搬进
#                 src/core/chat_parts/text_postprocess.py：-125 行，+2 行 import/基类，
#                 净 -123 → 2681。
#                 2026-10-22 批 3 把 C7/C8/C9（游戏回退/屏幕监听/杂项 14 个方法）搬进
#                 src/core/chat_parts/game_misc.py：-230 行，+2 行 import/基类，
#                 净 -228 → 2452。
#                 2026-10-22 批 4 把 C2 会话管理（7 个方法）搬进
#                 src/core/chat_parts/session_ops.py：-208 行，+2 行 import/基类，
#                 净 -206 → 2245。
#                 2026-10-22 批 5 把 C5 系统提示构建 + 记忆总结（5 个方法）搬进
#                 src/core/chat_parts/prompt_context.py：-395 行，+1 行 import，
#                 类声明同行追加基类，净 -396 → 1849。
#                 2026-10-22 批 6 把 C6 回复后副作用扇出（get_ai_response 里 387 行
#                 的 33 条顶层语句）搬进 src/core/chat_parts/post_reply_fanout.py：
#                 -387 行，+9 行调用块，+1 行 import，+1 行 `import os` 移出，
#                 净 -360 → 1489。
#                 此后仍只许下降；每完成一批拆分下调到新实测值


def _class_body_defs(path, cls_name):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"), path)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls_name:
            return {n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    raise AssertionError(f"{path} 里没找到类 {cls_name}")


def _assert_loc_within(path, pin):
    n = Path(path).read_bytes().count(b"\n")
    assert n <= pin, f"{path} 涨到 {n} 行(上限 {pin})——拆分棘轮只许下降"


def test_getters_live_in_mixin_not_chatmanager():
    """① 27 名归 mixin；ChatManager 类体不得再定义任何取件器"""
    mixin_defs = _class_body_defs(_MIXIN_PATH, "ServiceGettersMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_GETTERS) <= mixin_defs, "取件器流失在 mixin 之外"
    assert not (set(_GETTERS) & cm_defs), "取件器回流 ChatManager 类体"
    stragglers = sorted(n for n in cm_defs if n.startswith("_get_") or n == "_is_local")
    assert not stragglers, f"ChatManager 里出现未迁走的取件器: {stragglers}"


def test_getters_reachable_on_chatmanager():
    """② 公开面: 27 名在 ChatManager 上照样可达; _is_local 仍是 property"""
    for name in _GETTERS:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"
    assert isinstance(ChatManager._is_local, property)


def test_chatmanager_loc_ratchet():
    """③ god file 只许瘦: 行数 ≤ 批 1 后实测值"""
    _assert_loc_within(_CM_PATH, _LOC_PIN)


def test_split_gates_have_teeth(tmp_path):
    """区分度自检(反例必须红, 边界必须绿)——防判据失明"""
    planted = tmp_path / "planted.py"
    planted.write_text("class A:\n    def x(self):\n        pass\n", encoding="utf-8")
    assert _class_body_defs(str(planted), "A") == {"x"}
    five = tmp_path / "five.py"
    five.write_bytes(b"a\nb\nc\nd\ne\n")
    _assert_loc_within(str(five), 5)        # 边界: 恰等于上限须绿
    try:
        _assert_loc_within(str(five), 4)    # 超一行须红
    except AssertionError:
        pass
    else:
        raise AssertionError("棘轮比较器吃掉了超限反例 —— 判据失明")


# ── chat_manager 拆分批 2 门禁（2026-10-22）────────────────────────────
# C4 文本后处理（_humanize_response）已迁 src/core/chat_parts/text_postprocess.py。
# 行为锁定在 tests/test_chat_text_postprocess.py（拆前基线快照）。

_TEXT_METHODS = ("_humanize_response",)
_TP_MIXIN_PATH = "src/core/chat_parts/text_postprocess.py"


def test_text_postprocess_lives_in_mixin_not_chatmanager():
    """① C4 方法归 mixin；ChatManager 类体不得再定义 _humanize_response"""
    mixin_defs = _class_body_defs(_TP_MIXIN_PATH, "TextPostprocessMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_TEXT_METHODS) <= mixin_defs, "C4 文本后处理方法流失在 mixin 之外"
    assert not (set(_TEXT_METHODS) & cm_defs), "C4 文本后处理方法回流 ChatManager 类体"


def test_text_postprocess_reachable_on_chatmanager():
    """② 公开面: _humanize_response 在 ChatManager 上照样可达"""
    for name in _TEXT_METHODS:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"


# ── chat_manager 拆分批 3 门禁（2026-10-22）────────────────────────────
# C7/C8/C9（游戏回退 / 屏幕监听 / 杂项 14 个方法）已迁 src/core/chat_parts/game_misc.py。
# 行为锁定在 tests/test_chat_game_misc.py（拆前基线快照）。

_GAME_MISC = (
    "_build_game_context_fallback", "init_screen_service", "start_screen_monitoring",
    "_on_teammate_speech", "stop_screen_monitoring", "add_teammate_speech",
    "get_game_screen_summary", "toggle_game_mode", "set_game_mode",
    "_switch_tts_for_game_mode", "_ensure_session", "get_session_stats",
    "export_session", "get_all_persona_sessions",
)
_GM_MIXIN_PATH = "src/core/chat_parts/game_misc.py"


def test_game_misc_lives_in_mixin_not_chatmanager():
    """① C7/C8/C9 方法归 mixin；ChatManager 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_GM_MIXIN_PATH, "GameMiscMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_GAME_MISC) <= mixin_defs, "游戏/屏幕/杂项方法流失在 mixin 之外"
    assert not (set(_GAME_MISC) & cm_defs), "游戏/屏幕/杂项方法回流 ChatManager 类体"


def test_game_misc_reachable_on_chatmanager():
    """② 公开面: 14 名在 ChatManager 上照样可达"""
    for name in _GAME_MISC:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"


# ── chat_manager 拆分批 4 门禁（2026-10-22）────────────────────────────
# C2 会话管理（7 个方法）已迁 src/core/chat_parts/session_ops.py。

_SESSION_OPS = (
    "switch_persona", "_auto_backup_if_needed", "backup_now",
    "ensure_initial_session", "new_session_for_current_persona",
    "_build_session", "_maybe_update_session_title",
)
_SO_MIXIN_PATH = "src/core/chat_parts/session_ops.py"


def test_session_ops_lives_in_mixin_not_chatmanager():
    """① C2 方法归 mixin；ChatManager 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_SO_MIXIN_PATH, "SessionOpsMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_SESSION_OPS) <= mixin_defs, "会话管理方法流失在 mixin 之外"
    assert not (set(_SESSION_OPS) & cm_defs), "会话管理方法回流 ChatManager 类体"


def test_session_ops_reachable_on_chatmanager():
    """② 公开面: 7 名在 ChatManager 上照样可达"""
    for name in _SESSION_OPS:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"


# ── chat_manager 拆分批 5 门禁（2026-10-22）────────────────────────────
# C5 系统提示构建 + 记忆总结（5 个方法）已迁 src/core/chat_parts/prompt_context.py。
# 这些方法依赖 PromptBuilder/Storage/API 等外部服务，行为由既有全量用例覆盖；
# 这里只钉「归位 mixin、不在类体回流、ChatManager 上可达」。

_PROMPT_METHODS = (
    "_build_full_system_prompt", "_build_game_context", "_ai_self_reflection",
    "_summarize_conversation", "_ai_summarize_memories",
)
_PC_MIXIN_PATH = "src/core/chat_parts/prompt_context.py"


def test_prompt_context_lives_in_mixin_not_chatmanager():
    """① C5 方法归 mixin；ChatManager 类体不得再定义它们"""
    mixin_defs = _class_body_defs(_PC_MIXIN_PATH, "PromptContextMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_PROMPT_METHODS) <= mixin_defs, "C5 系统提示/记忆总结方法流失在 mixin 之外"
    assert not (set(_PROMPT_METHODS) & cm_defs), "C5 系统提示/记忆总结方法回流 ChatManager 类体"


def test_prompt_context_reachable_on_chatmanager():
    """② 公开面: 5 名在 ChatManager 上照样可达"""
    for name in _PROMPT_METHODS:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"


# ── chat_manager 拆分批 6 门禁（2026-10-22）────────────────────────────
# C6 回复后副作用扇出（记忆/关系/里程碑/情绪仪表盘/人格进化/总结，387 行 33 条顶层
# 语句）已迁 src/core/chat_parts/post_reply_fanout.py 的 _run_post_reply_fanout()。
# 调用点仍留在 get_ai_response 原来的 `try:` 里 —— 段内 10 个 try 各自吞异常，但
# 段外的语句仍要靠外层的 except 兜底，搬走 try 就等于改变异常边界。

_POST_REPLY = ("_run_post_reply_fanout",)
_PR_MIXIN_PATH = "src/core/chat_parts/post_reply_fanout.py"


def test_post_reply_fanout_lives_in_mixin_not_chatmanager():
    """① 扇出方法归 mixin；ChatManager 类体不得再定义它"""
    mixin_defs = _class_body_defs(_PR_MIXIN_PATH, "PostReplyFanoutMixin")
    cm_defs = _class_body_defs(_CM_PATH, "ChatManager")
    assert set(_POST_REPLY) <= mixin_defs, "回复后副作用扇出流失在 mixin 之外"
    assert not (set(_POST_REPLY) & cm_defs), "回复后副作用扇出回流 ChatManager 类体"


def test_post_reply_fanout_reachable_on_chatmanager():
    """② 公开面: _run_post_reply_fanout 在 ChatManager 上照样可达"""
    for name in _POST_REPLY:
        assert hasattr(ChatManager, name), f"ChatManager 丢失 {name}"


def test_post_reply_fanout_call_stays_inside_outer_try():
    """③ 调用点必须仍在 get_ai_response 的 try 块内(异常边界不变)

    反例自检: 把调用挪到 try 之外, 段外的失败就会越过
    `except Exception as e: logger.error(f"AI 回复失败: {e}")` 直接抛给调用方。
    """
    tree = ast.parse(Path(_CM_PATH).read_text(encoding="utf-8"), _CM_PATH)
    fn = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "ChatManager":
            for item in node.body:
                if isinstance(item, ast.AsyncFunctionDef) and item.name == "get_ai_response":
                    fn = item
    assert fn is not None, "ChatManager 里没找到 get_ai_response"

    calls_inside = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "_run_post_reply_fanout":
            calls_inside.append(node)

    assert len(calls_inside) == 1, f"扇出调用点有 {len(calls_inside)} 处(期望 1)"

    handlers = [n for n in ast.walk(fn) if isinstance(n, ast.Try)]
    inside = any(c in ast.walk(t) for t in handlers for c in calls_inside)
    assert inside, "扇出调用点不在任何 try 块里 —— 异常边界被改宽了"



# ── 拆分批的通用门禁: mixin 不得引用没导入的名字 ────────────────────────
# 由来: 批 5 把 _summarize_conversation 搬进 prompt_context.py 时, 它引用的
# SummaryService 导入留在 chat_manager.py 没跟着走 —— 一调用就是 NameError,
# 而那个 NameError 被函数自己的 `except Exception` 吃掉, 全量用例照样全绿。
# 分片 mixin 没有 __init__ 可兜底, 靠跑测试发现不了, 只能静态钉。


def _unresolved_globals(src, path):
    """返回函数里当全局读、但模块级既没赋值也没导入的名字(不含 builtin)。"""
    import builtins
    import symtable

    top = symtable.symtable(src, path, "exec")
    known = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__"}
    for sym in top.get_symbols():
        if sym.is_assigned() or sym.is_imported() or sym.is_namespace():
            known.add(sym.get_name())

    missing = []

    def walk(tbl):
        if tbl.get_type() == "function":
            for sym in tbl.get_symbols():
                if sym.is_global() and sym.get_name() not in known:
                    missing.append(sym.get_name())
        for child in tbl.get_children():
            walk(child)

    walk(top)
    return sorted(set(missing))


def test_chat_parts_mixins_have_no_undefined_globals():
    """每个分片 mixin 里被当全局读的名字都必须在本文件导入/定义"""
    offenders = {}
    for path in sorted(Path("src/core/chat_parts").glob("*.py")):
        src = path.read_text(encoding="utf-8")
        missing = _unresolved_globals(src, str(path))
        if missing:
            offenders[str(path)] = missing
    assert not offenders, (
        "分片 mixin 引用了没导入的名字, 调用时才会 NameError(且常被 except 吞掉): "
        f"{offenders}"
    )


def test_undefined_global_scanner_has_teeth(tmp_path):
    """区分度自检: 漏导入必须红, 正常导入必须绿"""
    bad = tmp_path / "bad.py"
    bad.write_text(
        "import os\n\n\ndef f():\n    return UndefinedThing(os.sep)\n", encoding="utf-8")
    assert _unresolved_globals(bad.read_text(encoding="utf-8"), str(bad)) == ["UndefinedThing"]

    good = tmp_path / "good.py"
    good.write_text("import os\n\n\ndef f():\n    return os.sep\n", encoding="utf-8")
    assert _unresolved_globals(good.read_text(encoding="utf-8"), str(good)) == []


# ── A 线 P4 接线: add_user_message 是打断的唯一入口 ──

class _FakeMood:
    def __init__(self):
        self.applied = []

    def apply_event(self, valence, source="life", weight=1.0, now=None):
        self.applied.append((valence, source, weight))


def _busy_manager(tmp_path, sim, mood):
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = ChatSession(id="p4-1", title="测试", persona_id="银狼")
    cm.is_game_mode = False
    cm.storage = SimpleNamespace(
        commit_user_message=lambda session, message, submission_id: (message, True),
    )
    cm._get_life_sim = lambda name: sim
    cm._get_mood_engine = lambda name: mood
    return cm


def _busy_sim(tmp_path):
    from datetime import datetime

    from src.services.life_simulator import LifeEvent, LifeSimulator

    sim = LifeSimulator("银狼", path=tmp_path / "银狼_life.json")
    assert sim.append_event(LifeEvent(
        ts=datetime.now().isoformat(),
        text="她排位打到一半",
        activity="在打排位",
        duration_min=30,
        source="tick",
    ))
    return sim


def test_p4_interrupt_pushes_mood(tmp_path):
    """G-14e: 连说两句才打断, 打断要真的推动心情. 设计稿 §6.3: +0.05"""
    sim = _busy_sim(tmp_path)
    mood = _FakeMood()
    cm = _busy_manager(tmp_path, sim, mood)

    cm.add_user_message("在吗")
    assert mood.applied == [], "一句不打断, 也不该改心情"
    cm.add_user_message("等你打完")
    assert len(mood.applied) == 1
    valence, source, weight = mood.applied[0]
    assert source == "interrupted"
    # apply_event 单条增益是 0.15, 故权重建模成 1/3 才是 +0.05
    assert abs(valence * 0.15 * weight - 0.05) < 1e-9
    assert sim.data["events"][-1]["interrupted"] is True


def test_p4_interrupt_never_delays_the_reply(tmp_path):
    """G-14f 红线: 打断不许滑成"已读不回"。"""
    sim = _busy_sim(tmp_path)
    mood = _FakeMood()
    cm = _busy_manager(tmp_path, sim, mood)
    cm.add_user_message("在吗")
    cm.add_user_message("算了你先打")
    msg = cm.add_user_message("打完了叫我")
    assert msg is not None and msg.role == "user"
    assert not asyncio.iscoroutine(msg), "add_user_message 必须同步返回, 不许挂起"


# ── 上下文水位闸接线门禁（2026-10-28，src/core/context_budget.py）────────
# 只测 context_budget 本身不够：把 ChatManager 里那两行 `_fit_context` 删掉,
# 单元测试照样全绿, 线上照样顶爆。所以这里既测闸门的判断, 也钉接线。

class _FitProbe(ChatManager):
    """最小可跑的 ChatManager —— 只覆盖 `_fit_context` 摸到的两个依赖。"""

    _is_local = False          # 覆盖 property, 免得触发真实配置读取

    def _get_config(self):
        return SimpleNamespace(
            config=SimpleNamespace(default_provider="local", max_history=200))


def _probe():
    return _FitProbe.__new__(_FitProbe)


def _bulky_rounds(rounds=20, size=400):
    """一轮 = 一大段 user + 一大段 assistant, 单位量级对齐真实长对话。"""
    out = []
    for i in range(rounds):
        out.append({"role": "user", "content": f"第{i}件。" + "聊得很细，" * size})
        out.append({"role": "assistant", "content": f"嗯{i}。" + "我记着呢，" * size})
    return out


def test_fit_context_trims_only_when_needed():
    """变异: 去掉 `fit_messages` 里的 before<=budget 短路, 第一条断言变红。"""
    cm = _probe()
    persona = SimpleNamespace(name="银狼", max_tokens=512)

    small = [{"role": "user", "content": "在吗"},
             {"role": "assistant", "content": "在"}]
    assert cm._fit_context(small, "你是银狼。", persona) == small, (
        "没超预算却动了消息 —— 短路失效, 正常对话会被无端裁掉")

    big = _bulky_rounds()
    kept = cm._fit_context(big, "你是银狼。", persona)
    assert len(kept) < len(big), "本地 32K 窗口下 20 轮长对话没被裁"
    assert kept[-1] == big[-1], "最后一轮（这一轮要回的话）被裁了"
    assert kept[0]["role"] == "user", "裁完开头成了 assistant —— 轮没切干净"


def test_fit_context_counts_system_prompt():
    """变异: `fit_messages` 漏算 system_prompt, 肥大 system 下不再多裁。"""
    cm = _probe()
    persona = SimpleNamespace(name="银狼", max_tokens=512)
    big = _bulky_rounds(rounds=10)

    lean = cm._fit_context(big, "你是银狼。", persona)
    fat = cm._fit_context(big, "设定段落。" * 8000, persona)   # ≈51200 tok
    assert len(fat) <= len(lean), "system prompt 撑大后没多裁 —— 漏算了它"
    assert fat[-1] == big[-1]


@pytest.mark.parametrize("streaming", [False, True])
def test_fit_context_is_wired_into_both_reply_paths(tmp_path, monkeypatch, streaming):
    """两种入口发送给模型的消息都必须经过唯一水位闸。"""
    import asyncio
    from test_reply_scope import make_manager
    cm = make_manager(tmp_path, monkeypatch)
    monkeypatch.setattr(cm, "_run_post_reply_fanout", lambda **kwargs: None)
    fitted, sent = [], []
    def fit(messages, *args):
        fitted.append(True)
        return [{"role": "system", "content": "水位闸已处理"}] + messages
    monkeypatch.setattr(cm, "_fit_context", fit)
    async def chat(messages, **kwargs):
        sent.append(messages)
        return "回复。"
    async def stream(**kwargs):
        yield await chat(**kwargs)
    cm.api_client.chat = chat
    cm.api_client.chat_stream = stream
    async def run():
        if streaming:
            return [part async for part in cm.get_ai_response_stream()]
        return await cm.get_ai_response()
    asyncio.run(run())
    assert fitted == [True]
    assert len(sent) == 1
    assert sent[0][0]["content"] == "水位闸已处理"
