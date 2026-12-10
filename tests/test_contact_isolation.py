"""B1 P1 门禁 —— 会话隔离（G-10）与关系实例隔离（G-12）

对应设计 `docs/superpowers/specs/2026-10-20-b1-relationship-model-design.md`
§11 的 G-10 / G-12。两条都在守同一件事：**同一个人设、不同的对话者，不能串**。

为什么不用"看代码"验收：
- G-10 的失效形态是"没报错，只是把 A 的会话给了 B"—— 静态读代码看不出来，
  必须真写两个会话再按 contact_id 取回来比 id。
- G-12 的失效形态是"实例共用了，于是 A 的亲密度涨了 B 也跟着涨"—— 只看
  `a is not b` 不够（两个对象可以写同一个文件），必须断言**落盘路径不同**。

落盘隔离：三个服务都是模块级 `from ..utils.path_utils import data_root`，改
`path_utils.data_root` 对它们无效（名字已经绑进各自模块），所以 `_isolate_memories`
逐个模块换掉 `data_root` —— 否则这些用例会写进真实 `data/memories/`（本机实测
会落到 `%TEMP%/Puresis/data`，跨用例串味）。
"""

import json

import pytest

from src.core.chat_manager import ChatManager
from src.services.contact_registry import TIER_UNKNOWN
from src.services.storage_service import StorageService


@pytest.fixture
def memories_dir(tmp_path, monkeypatch):
    """把三个服务的落盘根钉到 tmp —— 与生产路径结构一致（`<root>/memories/`）"""
    root = tmp_path / "data"
    (root / "memories").mkdir(parents=True, exist_ok=True)
    root_fn = lambda: root                                    # noqa: E731
    for mod in ("relationship_stage", "episodic_memory", "user_profile"):
        monkeypatch.setattr(f"src.services.{mod}.data_root", root_fn)
    return root / "memories"


def _bare_manager(storage):
    """不走 `__init__`（它要 api_client/persona_manager/config_manager 三件套）。

    只装配本文件用得到的属性 —— 这也顺带证明 P1 的改动没有偷偷依赖新状态：
    `switch_persona` / `add_user_message` 在只给 storage 时就能跑。
    """
    cm = ChatManager.__new__(ChatManager)
    cm.current_session = None
    cm.storage = storage
    cm.is_game_mode = False
    return cm


# ══════════════════════════════════════════════════════════
#  G-10  会话隔离：A 的会话不能给 B
#  改坏方式：把 load_latest_session_by_persona 里那段
#            `AND json_extract(s.metadata, '$.contact_id') = ?` 删掉
# ══════════════════════════════════════════════════════════
def test_g10_sessions_are_isolated_per_contact(tmp_path):
    svc = StorageService(db_path=str(tmp_path / "db.sqlite"))
    cm = _bare_manager(svc)

    session_a = cm.switch_persona("银狼", contact_id="qq:A")
    cm.add_user_message("我是 A，今天去拿快递", contact_id="qq:A",
                        trust_tier=TIER_UNKNOWN)

    session_b = cm.switch_persona("银狼", contact_id="qq:B")
    cm.add_user_message("我是 B，排位连跪", contact_id="qq:B",
                        trust_tier=TIER_UNKNOWN)

    assert session_a.id != session_b.id, "两个联系人不该拿到同一个会话"

    loaded_a = svc.load_latest_session_by_persona("银狼", contact_id="qq:A")
    loaded_b = svc.load_latest_session_by_persona("银狼", contact_id="qq:B")

    assert loaded_a is not None and loaded_a.id == session_a.id
    assert loaded_b is not None and loaded_b.id == session_b.id

    # 内容的隔离才是真正要的隔离 —— id 不同也可能两条都塞进同一个会话
    a_texts = [m.content for m in loaded_a.messages if m.role == "user"]
    b_texts = [m.content for m in loaded_b.messages if m.role == "user"]
    assert a_texts == ["我是 A，今天去拿快递"]
    assert b_texts == ["我是 B，排位连跪"]

    # 消息上的归属标记（"这条话是谁说的"唯一落点）
    assert loaded_a.messages[0].metadata["contact_id"] == "qq:A"
    assert loaded_b.messages[0].metadata["contact_id"] == "qq:B"


def test_g10b_contact_filter_does_not_prefix_match(tmp_path):
    """`qq:A` 不能命中 `qq:AB` —— 这是 LIKE '%qq:A%' 会犯的错，必须用相等"""
    svc = StorageService(db_path=str(tmp_path / "db.sqlite"))
    cm = _bare_manager(svc)

    cm.switch_persona("银狼", contact_id="qq:AB")
    cm.add_user_message("我是 AB", contact_id="qq:AB")

    # qq:A 从没说过话 —— 查它必须是 None，而不是把 AB 的会话交出来
    assert svc.load_latest_session_by_persona("银狼", contact_id="qq:A") is None


def test_g10c_owner_path_is_unchanged(tmp_path):
    """不给 contact_id 时仍走老路径（按消息数挑会话），桌面端不许变"""
    svc = StorageService(db_path=str(tmp_path / "db.sqlite"))
    cm = _bare_manager(svc)

    cm.switch_persona("银狼", contact_id="qq:A")
    cm.add_user_message("A 一句", contact_id="qq:A")

    old_way = svc.load_latest_session_by_persona("银狼")
    assert old_way is None, "桌面不能恢复其他联系人的私聊"


# ══════════════════════════════════════════════════════════
#  G-12  关系实例隔离：两个对象 + 两份文件
#  改坏方式：把 _get_relationship 的 key 改回只用 persona（丢掉 contact_id）
# ══════════════════════════════════════════════════════════
def test_g12_relationship_instances_are_isolated(memories_dir):
    cm = ChatManager.__new__(ChatManager)
    cm._relationship_stages = {}

    a = cm._get_relationship("银狼", "qq:A")
    b = cm._get_relationship("银狼")

    assert a is not b, "不同联系人必须是不同实例"
    assert a._persistence_path != b._persistence_path, \
        "不同实例必须落两份文件，否则隔离只是假象"
    assert b._persistence_path.name == "银狼_relationship.json", \
        "主人（contact_id=None）必须仍是老文件名 —— 老数据不迁移"
    assert a._persistence_path.name == "银狼_relationship_qq_A.json"
    assert a._persistence_path.parent == memories_dir

    # 幂等：同一个键重复取，拿到同一个对象（否则每轮都读盘重开）
    assert cm._get_relationship("银狼", "qq:A") is a
    assert cm._get_relationship("银狼") is b


def test_g12b_relationship_progress_does_not_leak(memories_dir):
    """给 A 加亲密度，B 的值与文件都不许动"""
    cm = ChatManager.__new__(ChatManager)
    cm._relationship_stages = {}

    a = cm._get_relationship("银狼", "qq:A")
    b = cm._get_relationship("银狼")

    b_before_value = b.intimacy
    b_before_file = (b._persistence_path.read_text(encoding="utf-8")
                     if b._persistence_path.exists() else None)

    a.add_intimacy(12.5)

    assert a.intimacy >= 12.5
    assert b.intimacy == b_before_value, "A 的亲密度涨到了 B 身上"
    b_after_file = (b._persistence_path.read_text(encoding="utf-8")
                    if b._persistence_path.exists() else None)
    assert b_after_file == b_before_file, "B 的文件被 A 的写入改动了"

    # A 的进度确实落盘了（不是只活在内存里）
    saved = json.loads(a._persistence_path.read_text(encoding="utf-8"))
    assert saved["intimacy"] >= 12.5


def test_g12c_episodic_and_profile_are_isolated(memories_dir):
    cm = ChatManager.__new__(ChatManager)
    cm._episodic_memories = {}
    cm._user_profiles = {}

    a = cm._get_episodic("银狼", "qq:A")
    b = cm._get_episodic("银狼")
    assert a is not b
    assert a._persistence_path != b._persistence_path

    pa = cm._get_user_profile("银狼", "qq:A")
    pb = cm._get_user_profile("银狼")
    assert pa is not pb
    assert pa._path != pb._path

    # 对 A 的画像绝不能出现在 B 那边 —— 那是最直接的隐私泄露
    pa.update_from_message("我叫小明，住在上海")
    assert pa._profile["name"] == "小明"
    assert pb._profile["name"] is None


# ══════════════════════════════════════════════════════════
#  G-12d  "此刻在跟谁说话"必须能被取件层看见
#  改坏方式：把 _current_contact_scope 改成恒返回 None
# ══════════════════════════════════════════════════════════
def test_g12d_scope_falls_back_to_session_metadata(memories_dir):
    """两个来源：显式 set_current_contact > 当前会话自己的 metadata > None

    为什么必须有第二条：会话是按 contact_id 建的，它自己就记得这是谁。只认
    显式那个的话，任何一条忘了调 set_current_contact 的路径（比如以后 B2 的
    QQ 处理器写漏一行）都会把陌生人的话记进**主人**的画像 —— 静默污染。
    """
    cm = ChatManager.__new__(ChatManager)
    cm.storage = StorageService(db_path=str(memories_dir.parent / "db.sqlite"))
    cm.is_game_mode = False
    cm._relationship_stages = {}
    cm._emotion_trackers = {}
    cm._episodic_memories = {}
    cm._user_profiles = {}
    cm.current_session = None

    # 1) 什么都没有 → 主人（None）
    assert cm._current_contact_scope("银狼") is None
    assert cm._current_contact_context("银狼") is None, \
        "主人必须走 build() 那条没碰过的分支"

    # 2) 只有会话 metadata → 也能认出来
    cm.switch_persona("银狼", contact_id="qq:A")
    assert cm.current_session.metadata["contact_id"] == "qq:A"
    assert cm._current_contact_scope("银狼") == "qq:A"

    ctx = cm._current_contact_context("银狼")
    assert ctx is not None and ctx.owner_id == "qq:A"
    assert not ctx.is_owner, "A 不是主人"

    # 3) 显式设的优先于会话（同一会话里切人时用得上）
    cm.set_current_contact("qq:B")
    assert cm._current_contact_scope("银狼") == "qq:B"
    cm.set_current_contact(None)
    assert cm._current_contact_scope("银狼") == "qq:A", "清掉显式值要落回会话"



def test_learning_uses_recent_complete_pairs_of_one_contact(tmp_path):
    from src.models.chat_message import ChatSession, ChatMessage
    svc = StorageService(str(tmp_path / "local.db"))
    for sid, cid, turns in (
        ("legacy", "", [("user", "老问题"), ("assistant", "老回复"), ("user", "未回答")]),
        ("owner", "owner:P", [("assistant", "独立消息"), ("user", "新问题"), ("assistant", "新回复")]),
        ("other", "qq:7", [("user", "外部私聊"), ("assistant", "外部回复")]),
    ):
        svc.save_session(ChatSession(id=sid, persona_id="P", title=sid, metadata={"contact_id": cid} if cid else {}))
        for role, content in turns:
            svc.add_message(sid, ChatMessage(role=role, content=content))
    pairs = svc.get_all_messages_for_learning("P")
    assert [(r["user"], r["ai"]) for r in pairs] == [("老问题", "老回复"), ("新问题", "新回复")]
    assert svc.get_all_messages_for_learning("P", limit=1) == pairs[-1:]
    assert svc.get_all_messages_for_learning("P", contact_id="qq:7")[0]["user"] == "外部私聊"
def test_qq_owner_history_spans_split_sessions_without_showing_other_contacts(tmp_path):
    from datetime import datetime

    from src.models.chat_message import ChatMessage, ChatSession
    from src.services.storage_service import StorageService

    storage = StorageService(db_path=str(tmp_path / "owner-history.db"))
    sessions = [("older", "大肥鱼", "owner:大肥鱼", 1, "早一点"),
                ("latest", "大肥鱼", "owner:大肥鱼", 3, "后来"),
                ("misrouted", "银狼", "owner:大肥鱼", 2, "被旧版本串线的消息"),
                ("stranger", "大肥鱼", "qq:100001", 2, "别人的私聊"),
                ("desktop", "大肥鱼", "", 2, "桌面窗口自己的记录"),
                ("wolf", "银狼", "owner:银狼", 2, "另一角色")]
    for sid, persona, contact, second, text in sessions:
        session = ChatSession(sid, sid, persona, metadata={"contact_id": contact})
        session.add_message(ChatMessage("assistant", text, datetime(2026, 12, 10, 1, 0, second)))
        assert storage.save_session(session)

    assert [m.content for m in storage.load_qq_owner_messages("大肥鱼")] == ["早一点", "后来"]
    assert [m.content for m in storage.load_qq_owner_messages("大肥鱼", exclude_session_id="latest")] == ["早一点"]
    assert [m.content for m in storage.load_qq_owner_messages("大肥鱼", include_misrouted=True)] == [
        "早一点", "被旧版本串线的消息", "后来",
    ]


def test_desktop_qq_history_displays_owner_messages_read_only(monkeypatch):
    from types import SimpleNamespace

    from PyQt6.QtWidgets import QDialog, QPlainTextEdit, QWidget
    from src.gui.history_panel import HistoryPanelMixin
    from src.models.chat_message import ChatMessage

    class Host(HistoryPanelMixin, QWidget):
        def _current_persona_name(self):
            return "大肥鱼"

    host = Host()
    scopes = []

    def load(persona, *, include_misrouted):
        scopes.append((persona, include_misrouted))
        return [ChatMessage("user", "我的 QQ 消息"), ChatMessage("assistant", "角色回复")]

    host.chat_manager = SimpleNamespace(storage=SimpleNamespace(load_qq_owner_messages=load))

    def inspect(dialog):
        records = dialog.findChild(QPlainTextEdit)
        assert records.isReadOnly()
        text = records.toPlainText()
        assert text.index("我的 QQ 消息") < text.index("角色回复")

    monkeypatch.setattr(QDialog, "exec", inspect)
    host._show_qq_owner_history()
    assert scopes == [("大肥鱼", True)]
    host.close()
