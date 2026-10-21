import ast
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
        add_message=lambda *a, **k: True,
        save_session=lambda *a, **k: True,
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
_LOC_PIN = 2813  # 批 1 拆后 2810；2026-10-19 P0 补 scene= +4；2026-10-21 B2.1 三条回复
#                 出口各挂一行 _route_reply_outbound +2（功能性新增，逻辑在 chat_parts/
#                 contact_view.py）；2026-10-21 A 线 P3 在 add_user_message 里挂
#                 note_user_reply +3、同时把该函数内多余空行压掉 -6，净 -3 → 2813。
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
