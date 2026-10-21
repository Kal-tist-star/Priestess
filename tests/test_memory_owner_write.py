"""B1 P2 补漏门禁 —— 记忆写入必须带归属（owner_id）

事故（2026-10-21 真库审计发现）：`memories.owner_id` 的检索过滤做好了，但
**桌面端两个写入点都没传 owner_id**，新记忆恒为 NULL；而 NULL 的语义是
"未归属 = 对所有对话可见"。后果是主人从 QQ 说话时（owner_id='owner:银狼'）
查不到桌面端刚写的记忆，P2 建的隔离对"主人自己这条路"是漏的。

为什么不用"看代码"验收：漏传 owner_id 不会报错、不会变红、检索仍然有返回
（NULL 对所有人生效），静态读代码也看不出来 —— 必须真跑一条消息再查库。

改坏方式：
- 把 `chat_manager.get_ai_response` 里 `owner_id=_scope or ...` 整行删掉
  → `test_g2b_...` 红（owner_id 落 NULL）
- 把 `fact_extractor.save_facts` 里 `owner_id=owner_id` 删掉
  → `test_g2c_...` 红
- 把 `read_recent_fingerprints` 的 owner 过滤删掉
  → `test_g2d_...` 红（B 的事实被当成 A 的"已记过"）
"""

import asyncio

import pytest

from src.core.chat_manager import ChatManager
from src.models.chat_message import ChatMessage
from src.models.config import ConfigManager
from src.models.persona import PersonaManager
from src.services.fact_extractor import read_recent_fingerprints, save_facts
from src.services.storage_service import StorageService

USER_MSG = "我今天下午在项目里把记忆写入的归属补上了，顺便清了一堆脏数据"


class MockAPI:
    """固定回复，不打真 API"""

    def __init__(self):
        self.calls = []

    async def chat(self, messages, persona, **kwargs):
        self.calls.append(messages)
        return "总算补了。归属这种东西，漏一次就是静默污染。"


def _row_owner(storage, needle):
    with storage._get_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT owner_id, visibility FROM memories WHERE user_msg LIKE ?",
            (f"%{needle}%",),
        )
        return cur.fetchall()


def _patch_background(monkeypatch):
    """把后台编排全换成空实现 —— 本门禁只验主写入路径，不让副作用串进来"""

    async def noop_async(*a, **k):
        return []

    async def noop_semantic(*a, **k):
        return 0

    monkeypatch.setattr("src.services.core_memory.maybe_apply_edits", noop_async)
    monkeypatch.setattr("src.services.life_simulator.maybe_simulate", noop_async)
    monkeypatch.setattr(
        "src.services.memory_consolidator.MemoryConsolidator.upgrade_semantic_evidence",
        noop_semantic)
    monkeypatch.setenv("PURESIS_FACT_EXTRACT", "0")


def _manager(tmp_path, monkeypatch):
    _patch_background(monkeypatch)
    cm = ChatManager(MockAPI(), PersonaManager(), ConfigManager())
    cm.storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    cm.new_session_for_current_persona()
    return cm


def _persona(cm):
    return cm.current_session.persona_id


# ══════════════════════════════════════════════════════════
#  G-2b  桌面端（主人）写记忆必须落 owner:<persona>，不许 NULL
# ══════════════════════════════════════════════════════════
def test_g2b_desktop_memory_write_is_owned(tmp_path, monkeypatch):
    cm = _manager(tmp_path, monkeypatch)
    persona = _persona(cm)

    cm.current_session.add_message(ChatMessage(role="user", content=USER_MSG))
    asyncio.run(cm.get_ai_response())

    rows = _row_owner(cm.storage, "归属补上了")
    assert rows, "记忆没写进去 —— 本用例失效（先确认主写入路径还活着）"
    owners = {r[0] for r in rows}
    assert owners == {f"owner:{persona}"}, \
        f"桌面端新记忆必须归属主人，实际 {owners}（NULL 会对所有对话可见）"
    assert all(r[1] == "shared" for r in rows), "默认可见性必须仍是 shared"


# ══════════════════════════════════════════════════════════
#  G-2c  事实抽取写入同样带归属
# ══════════════════════════════════════════════════════════
def test_g2c_fact_save_carries_owner(tmp_path):
    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    save_facts(storage, "银狼",
               [{"fact": "主人住在浦东新区金科路", "significance": 0.8}],
               owner_id="owner:银狼")

    rows = _row_owner(storage, "浦东新区")
    assert len(rows) == 1
    assert rows[0][0] == "owner:银狼"

    # 不传 owner_id 时保持老行为（NULL）—— 老调用点不受影响，但新调用点必须给
    save_facts(storage, "银狼", [{"fact": "主人喜欢打三角洲行动"}])
    legacy = _row_owner(storage, "三角洲行动")
    assert legacy and legacy[0][0] is None


# ══════════════════════════════════════════════════════════
#  G-2d  跨重启去重必须按归属分区
#    改坏方式：read_recent_fingerprints 里删掉 `AND owner_id = ?`
# ══════════════════════════════════════════════════════════
def test_g2d_cross_restart_dedup_is_owned(tmp_path):
    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    save_facts(storage, "银狼", [{"fact": "A 说他在准备考研"}], owner_id="qq:A")

    seen_a = read_recent_fingerprints(storage, "银狼", owner_id="qq:A")
    seen_b = read_recent_fingerprints(storage, "银狼", owner_id="qq:B")

    assert seen_a, "A 自己的事实必须能被自己读到（否则自己重复记）"
    assert not seen_b, "B 不能看到 A 去重集合 —— 否则 B 该记的事被静默跳过"
