"""实体接线。撤掉原话 id、归属过滤或把回填移到事实配额之后，以下用例必须失败。"""
import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.services import fact_extractor as fe
from src.services import keyword_extractor as kw
from src.services.memory_usage import row_tokens
from src.services.storage_service import StorageService
from src.services.write_gate import WriteGate


@pytest.fixture
def db(tmp_path):
    return StorageService(db_path=str(tmp_path / "entities.db"))


def utterance(db, text):
    ok, reason, rid = WriteGate(db).admit_memory(
        dict(persona_id="角色", user_msg=text, ai_msg="这次的安排看起来很有意思。"), "qq:A")
    assert ok, reason
    return rid


def extract(db, rid, text, payload, *, owner="qq:A", seen=None, failure=None):
    model = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(payload), side_effect=failure))
    manager = SimpleNamespace(get_persona=lambda name: SimpleNamespace())
    result = asyncio.run(fe.maybe_extract_and_save(
        model, manager, "角色", text, "小陆有空吗？", db,
        owner_id=owner, memory_id=rid, seen=seen))
    model.chat.assert_awaited_once()
    args = model.chat.await_args.kwargs
    assert args["scene"] == "extract"
    assert "JSON 对象" in args["persona"].system_prompt
    assert "entities" in args["messages"][0]["content"]
    return result


def rows(db):
    with db._get_connection() as c:
        return [dict(r) for r in c.execute("SELECT * FROM memories ORDER BY id")]


def test_structured_and_legacy_payloads():
    facts = [{"fact": "用户定居在南京", "significance": 0.7}]
    payload = {"facts": facts, "entities": {
        "地名": [" 南京 ", "南京", "地名", "那里", 123, "成都", "青岛", "苏州", "杭州", "厦门"],
        "人名": ["我", "你们", "用户", "朋友", "准备去"], "注入": ["类别名"]}}
    raw = "```json\n" + json.dumps(payload) + "\n```"
    parsed, tags = fe.parse_payload(raw)
    assert tags == {"地名": ["南京", "成都", "青岛", "苏州", "杭州"]}
    assert parsed == fe.parse_facts(json.dumps(facts)) == fe.parse_facts(raw)
    for malformed in ('{"facts":[{"fact":"用户住在南京"}]', 'garbage', None, '{}'):
        assert fe.parse_payload(malformed) == ([], {})


def test_usage_reads_values_from_both_formats():
    row = {"entities": {"人名": ["小岚"]},
           "entity_tags": json.dumps({"地名": ["西湖", "西湖"], "事件": ["赏花会"]})}
    assert set(row_tokens(row)) == {"小岚", "西湖", "赏花会"}
    assert row_tokens({"entity_tags": "not-json"}) == []


def test_entities_survive_empty_duplicate_and_full_quota(db, monkeypatch):
    msg = "我和小岚约好了去西湖参加赏花会。"
    fact = {"fact": "用户和小岚计划参加赏花会"}
    for i, (facts, seen) in enumerate([([], set()), ([fact], {fe.fingerprint(fact["fact"])}),
                                        ([fact], set())]):
        if i == 2:
            monkeypatch.setattr(fe, "DAILY_FACT_QUOTA", 0)
        text = f"第{i}次约定，" + msg
        rid = utterance(db, text)
        assert not extract(db, rid, text, {"facts": facts, "entities": {
            "人名": ["小岚", "小陆"], "事件": ["赏花会"]}}, seen=seen)
        row = rows(db)[-1]
        assert json.loads(row["entity_tags"]) == {"人名": ["小岚"], "事件": ["赏花会"]}
        assert "赏花会" in row["keywords"]
    assert len(rows(db)) == 3


def test_only_matching_entities_are_attached_to_each_fact(db):
    text = "我和小岚在西湖散步，也养了一只叫豆豆的猫。"
    rid = utterance(db, text)
    payload = {"facts": [{"fact": "用户养了一只叫豆豆的猫"}],
               "entities": {"人名": ["小岚", "豆豆"], "地名": ["西湖"]}}
    assert len(extract(db, rid, text, payload)) == 1
    original, fact = rows(db)
    assert "西湖" in row_tokens(original)
    assert "豆豆" in row_tokens(fact) and "西湖" not in row_tokens(fact)
    assert fact["owner_id"] == "qq:A" and fact["kind"] == "fact"


def test_wrong_owner_missing_id_and_error_leave_original_intact(db):
    text = "我下周约了小岚在西湖旁边拍照。"
    rid = utterance(db, text)
    original = rows(db)
    payload = {"facts": [], "entities": {"地名": ["西湖"]}}
    for source_id, options in [(rid, {"owner": "qq:B"}), (None, {}), (rid, {"failure": TimeoutError()})]:
        assert not extract(db, source_id, text, payload, **options)
        assert rows(db) == original


def test_keyword_fallback_and_limit(monkeypatch):
    monkeypatch.setitem(sys.modules, "jieba.analyse", None)
    assert kw.dialogue_keywords("这次买的是一台天文望远镜") == []
    assert "我们" not in kw.extract_keywords("我们去公园玩。")["entities"].get("人名", [])
    words = [f"编号{i}" for i in range(12)]
    monkeypatch.setitem(sys.modules, "jieba.analyse",
                        SimpleNamespace(extract_tags=lambda *a, **k: ["我们", *words]))
    assert kw.dialogue_keywords("我们" + " ".join(words)) == words[:8]


def test_background_order_and_capacity(db):
    """分词不能挤掉用户原话中的实体。两项后台工作完成顺序不同也应得到相同索引。"""
    groups = [{"关键词": [f"词组{i}" for i in range(8)]}, {"事物": ["天文望远镜"]}]
    results = []
    for i, tasks in enumerate((groups, groups[::-1])):
        payload = dict(persona_id="角色", user_msg=f"第{i}天我带天文望远镜去山上看星星。",
                       ai_msg="记得带好保暖衣服。", keywords=[f"旧词{j}" for j in range(15)])
        rid = WriteGate(db).admit_memory(payload, "qq:A")[2]
        for tags in tasks:
            assert db.set_memory_entities(rid, tags, persona_id="角色", owner_id="qq:A")
        with db._get_connection() as c:
            row = c.execute("SELECT * FROM memories WHERE id=?", (rid,)).fetchone()
            assert "天文望远镜" in row_tokens(row)
            assert len(json.loads(row["entity_tags"])["关键词"]) == 8
            results.append(row["keywords"].split(","))
    assert results[0] == results[1]
    assert len(results[0]) == 15 and results[0][0] == "天文望远镜"


def test_twenty_synthetic_entities_round_trip(db):
    """模拟输出只证明原话行回填，不代表模型抽取准确率。"""
    groups = {"人名": ["小岚", "林舟", "许棠", "陈青", "阿遥"],
              "地名": ["西湖", "洱海", "青岛", "苏州", "漓江"],
              "事物": ["铜哨", "望远镜", "陶笛", "钢笔", "纸鸢"],
              "事件": ["赏花会", "音乐节", "读书会", "绘画展", "校运会"]}
    for category, values in groups.items():
        for value in values:
            text = f"我在明年的旅行日记里单独留了一页记录{value}。"
            rid = utterance(db, text)
            extract(db, rid, text, {"facts": [], "entities": {category: [value]}})
            assert json.loads(rows(db)[-1]["entity_tags"]) == {category: [value]}
    assert len(rows(db)) == 20


def test_real_fanout_keeps_contact_after_switch(db, monkeypatch):
    """在生成后、抽取前切会话。编号、归属与事实必须留在原联系人。"""
    from src.core import tool_reply
    from src.core.chat_manager import ChatManager
    from src.models.config import ConfigManager
    from src.models.persona import PersonaManager

    monkeypatch.setenv("PURESIS_FACT_EXTRACT", "1")
    monkeypatch.setattr("src.core.chat_manager.StorageService", lambda: db)
    monkeypatch.setattr(tool_reply, "reply_with_tools", AsyncMock(return_value="你给它取了个好名字。"))
    payload = {"facts": [{"fact": "用户养了名叫松露的猫"}], "entities": {"人名": ["松露"]}}
    api = SimpleNamespace(chat=AsyncMock(return_value=json.dumps(payload)))
    cm = ChatManager(api, PersonaManager(), ConfigManager())
    cm.switch_persona("大肥鱼", contact_id="qq:12345")
    session = cm.current_session.id
    cm.add_user_message("我家新收养的小猫刚刚取好了名字，叫松露。", contact_id="qq:12345")
    pending = []

    def hold(coro):
        if coro.cr_code.co_name in ("maybe_extract_and_save", "index_dialogue"):
            pending.append(coro)
        else:
            coro.close()

    monkeypatch.setattr(cm, "_spawn", hold)
    monkeypatch.setattr(fe, "dialogue_keywords", lambda text: ["小猫"])

    async def run():
        await cm.get_ai_response()
        cm.current_session = cm._build_session("大肥鱼", contact_id="qq:54321")
        await asyncio.gather(*pending)

    asyncio.run(run())
    assert len([c for c in api.chat.await_args_list if c.kwargs.get("scene") == "extract"]) == 1
    stored = rows(db)
    assert [(r["kind"], r["owner_id"], r["session_id"]) for r in stored] == [
        ("utterance", "qq:12345", session), ("fact", "qq:12345", session)]
    tags = json.loads(stored[0]["entity_tags"])
    assert "松露" in tags["人名"] and "小猫" in tags["关键词"]
