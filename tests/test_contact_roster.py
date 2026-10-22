"""B1 §2.1 门禁 —— 入站消息自动建档（`contact_roster.note_incoming`）

对应设计 `docs/superpowers/specs/2026-10-20-b1-relationship-model-design.md`
§2.1（`met_via` 取值）与 §4.1（tier 只来自配置的 owner_uin）。

为什么这批门禁值得写
--------------------
`contacts` 表与 `ContactRegistry.upsert/touch` 从 B1 P0 就存在，但**整整一个
B2 周期没有生产调用者**。后果是三件已交付的功能在真机上全走空分支：
「你认识的人」段为空、L1 的 `trust_tier <= 1` 分支永不命中、审核面板只显示
原始 QQ 号串。**门禁全绿而功能不生效**，和 B2.2 的 mface 是同一类事故。

所以这里守的不是"函数能跑"，而是三条不许被后人改坏的边界：

1. 建档不提升权限（新行恒为陌生人 2）
2. 不覆盖已有的名字（主人手改的称呼优先）
3. 群消息给说话的人建档，不给群建档

每条用例 docstring 注明"怎么改坏它"，改坏必须变红。
"""

import pytest

from src.services.contact_registry import (
    ContactRegistry,
    TIER_OWNER,
    TIER_UNKNOWN,
    TIER_VERIFIED,
    owner_id,
    qq_id,
)
from src.services.contact_roster import (
    MET_DIRECT,
    met_via_for,
    note_incoming,
)
from src.services.storage_service import StorageService

PERSONA = "银狼"


@pytest.fixture
def registry(tmp_path):
    return ContactRegistry(StorageService(db_path=str(tmp_path / "db.sqlite")))


# ══════════════════════════════════════════════════════════
#  边界 0：正常建档 —— 私聊第一次出现
# ══════════════════════════════════════════════════════════
def test_first_private_message_creates_a_row(registry):
    """第一次说话的人要有档案：名字、相遇处、计数、陌生人档位。

    变异方式：`note_incoming` 里删掉 `registry.upsert(...)` 新行分支
    ⇒ 返回 None，本用例红。
    """
    row = note_incoming(
        registry, persona_id=PERSONA, contact_id="qq:3901285918",
        sender_id="qq:3901285918", sender_name="小王",
    )

    assert row is not None
    assert row["id"] == "qq:3901285918"
    assert row["display_name"] == "小王"
    assert row["persona_id"] == PERSONA
    assert row["met_via"] == MET_DIRECT
    assert row["platform"] == "qq"
    assert row["msg_count"] == 1
    assert row["last_seen"]


def test_second_message_bumps_count_and_keeps_first_seen(registry):
    """第二条消息只加计数，不能换掉"认识多久"。

    变异方式：把 `registry.touch(who)` 删掉 ⇒ msg_count 停在 1，本用例红。
    """
    first = note_incoming(registry, persona_id=PERSONA,
                          contact_id="qq:1", sender_id="qq:1")
    second = note_incoming(registry, persona_id=PERSONA,
                           contact_id="qq:1", sender_id="qq:1")

    assert second["msg_count"] == 2
    assert second["first_seen"] == first["first_seen"]


# ══════════════════════════════════════════════════════════
#  边界 1：建档不提升权限
# ══════════════════════════════════════════════════════════
def test_new_row_is_a_stranger(registry):
    """新档案的 trust_tier 必须是 2（陌生人）。

    变异方式：`note_incoming` 新行分支里加 `fields["trust_tier"] = 1`
    ⇒ 本用例红。这条是"聊得多就变熟人"这类推论的防线。
    """
    row = note_incoming(registry, persona_id=PERSONA,
                        contact_id="qq:2", sender_id="qq:2")
    assert row["trust_tier"] == TIER_UNKNOWN


def test_caller_supplied_tier_never_grants_trust(registry):
    """哪怕调用方手滑传了 1，也不许落进库里。

    变异方式：新行分支把 `trust_tier` 直接塞进 `fields` ⇒ 本用例红。

    为什么防这一手：`payload["trust_tier"]` 目前只可能来自
    `normalize_event`（0 或 2），但将来若有人把"白名单命中"也写进同一
    字段并透传，一个疏忽就把陌生人升成可信 —— 提升必须走显式来源。
    """
    row = note_incoming(registry, persona_id=PERSONA,
                        contact_id="qq:3", sender_id="qq:3",
                        trust_tier=TIER_VERIFIED)
    assert row["trust_tier"] == TIER_UNKNOWN


def test_owner_is_never_touched(registry):
    """主人行由 `ensure_owner` 懒建，建档逻辑一个字节都不能碰。

    变异方式：删掉 `startswith("owner:")` 那个早退 ⇒ 主人的
    `display_name` 从「你」被改成 QQ 昵称，本用例红 —— 而且会连带打穿
    `tests/test_prompt_owner_baseline.py` 的 G-11 逐字节快照。
    """
    owner = registry.ensure_owner(PERSONA)
    before = dict(owner)

    result = note_incoming(
        registry, persona_id=PERSONA, contact_id=owner_id(PERSONA),
        sender_id=owner_id(PERSONA), sender_name="主人的QQ昵称",
    )

    assert result is None
    assert registry.get(owner_id(PERSONA)) == before


def test_owner_tier_from_config_also_short_circuits(registry):
    """tier=0 也早退 —— 主人的 contact_id 不一定长得像 `owner:xxx`。

    变异方式：只留 `startswith("owner:")` 判断 ⇒ 本用例红。
    """
    result = note_incoming(
        registry, persona_id=PERSONA, contact_id="qq:172379699",
        sender_id="qq:172379699", sender_name="主人", trust_tier=TIER_OWNER,
    )
    assert result is None
    assert registry.get("qq:172379699") is None


# ══════════════════════════════════════════════════════════
#  边界 2：不覆盖已有的名字
# ══════════════════════════════════════════════════════════
def test_existing_name_is_never_overwritten(registry):
    """主人手改过的称呼不能被下一次 QQ 昵称刷掉。

    变异方式：已存在分支改成无条件 `registry.upsert(who, display_name=name)`
    ⇒ 本用例红。
    """
    registry.upsert("qq:4", persona_id=PERSONA, display_name="老王")
    note_incoming(registry, persona_id=PERSONA, contact_id="qq:4",
                  sender_id="qq:4", sender_name="Wang Xiao")
    assert registry.get("qq:4")["display_name"] == "老王"


def test_blank_name_gets_filled_once(registry):
    """先见到一个没昵称的人，之后拿到昵称要能补上 —— 补过就锁住。

    变异方式：已存在分支直接 return、不补空档 ⇒ 第一条断言红；
    补空档时不做 `not existing.display_name.strip()` 判断 ⇒ 第二条断言红。
    """
    note_incoming(registry, persona_id=PERSONA, contact_id="qq:5",
                  sender_id="qq:5")
    assert not registry.get("qq:5")["display_name"]

    note_incoming(registry, persona_id=PERSONA, contact_id="qq:5",
                  sender_id="qq:5", sender_name="后来的昵称")
    assert registry.get("qq:5")["display_name"] == "后来的昵称"

    note_incoming(registry, persona_id=PERSONA, contact_id="qq:5",
                  sender_id="qq:5", sender_name="又改了")
    assert registry.get("qq:5")["display_name"] == "后来的昵称"


def test_whitespace_only_name_counts_as_blank(registry):
    """`sender_name="  "` 不能把名字写成空格串。

    变异方式：去掉 `.strip()` 判空 ⇒ `display_name` 变成 " "，本用例红。
    """
    note_incoming(registry, persona_id=PERSONA, contact_id="qq:6",
                  sender_id="qq:6", sender_name="   ")
    row = registry.get("qq:6")
    assert row is not None
    assert not row["display_name"]


# ══════════════════════════════════════════════════════════
#  边界 3：群消息给说话的人建档，不给群建档
# ══════════════════════════════════════════════════════════
def test_group_message_files_the_speaker_not_the_group(registry):
    """群里说话 → 档案归 sender，`met_via` 记下是哪个群。

    变异方式：`who = contact_id` 不区分 is_group ⇒ 建出 `qq:group:777`
    这一行，本用例红（那会让"某某群"变成通讯录里的一个人）。
    """
    row = note_incoming(
        registry, persona_id=PERSONA, contact_id="qq:group:777",
        sender_id="qq:20001", sender_name="群友",
        group_id="777", is_group=True,
    )

    assert row["id"] == "qq:20001"
    assert row["met_via"] == "group:777"
    assert registry.get("qq:group:777") is None


def test_group_without_group_id_still_files_the_speaker(registry):
    """缺 group_id 只影响 `met_via` 文案，不影响"档案归谁"。

    变异方式：`met_via_for` 在 group 但 group_id 空时返回 "" ⇒ 本用例红。
    """
    row = note_incoming(
        registry, persona_id=PERSONA, contact_id="qq:group:",
        sender_id="qq:20002", group_id="", is_group=True,
    )
    assert row["id"] == "qq:20002"
    assert row["met_via"] == MET_DIRECT


def test_met_via_for_is_pure():
    """纯函数不碰库、不该有隐藏状态。"""
    assert met_via_for(False) == MET_DIRECT
    assert met_via_for(False, "777") == MET_DIRECT
    assert met_via_for(True, "") == MET_DIRECT
    assert met_via_for(True, " 777 ") == "group:777"
    assert met_via_for(True, 777) == "group:777"


# ══════════════════════════════════════════════════════════
#  异常输入：不写孤儿行
# ══════════════════════════════════════════════════════════
@pytest.mark.parametrize("kwargs", [
    {"persona_id": "", "contact_id": "qq:7"},
    {"persona_id": PERSONA, "contact_id": ""},
    {"persona_id": PERSONA, "contact_id": "qq:group:9",
     "sender_id": "", "is_group": True},
])
def test_bad_keys_write_nothing(registry, kwargs):
    """拼不出主键就不写 —— 孤儿行比没行更难查。

    变异方式：删掉 `if not who: return None` ⇒ 群聊那组写出 `qq:` 空 id 行。
    """
    assert note_incoming(registry, **kwargs) is None
    assert registry.list_for_persona(PERSONA) == []


# ══════════════════════════════════════════════════════════
#  接线：真桥 → 入库 → 建档（这条才算"功能生效"）
# ══════════════════════════════════════════════════════════
class _Cfg:
    _data = {"qq_bridge": {
        "enabled": True, "token": "x", "owner_uin": "172379699",
        "persona": PERSONA, "self_uin": "3901285918",
    }}

    def get(self, key_path, default=None):
        return self._data.get(key_path, default)


class _Chat:
    def __init__(self, storage):
        self.storage = storage


def test_bridge_files_the_sender_end_to_end(tmp_path):
    """从 OneBot 事件走到 contacts 表：这是"她认识谁"真正开始有内容的地方。

    变异方式：`build_bridge._on_incoming` 里删掉 `note_incoming(...)`
    那段 ⇒ 本用例红（其余门禁全绿 —— 正是这一整批要防的形态）。
    """
    from src.services.qq_bridge import build_bridge

    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    bridge = build_bridge(_Cfg(), _Chat(storage))
    assert bridge is not None

    bridge.handle_event({
        "post_type": "message", "message_type": "private",
        "sub_type": "friend", "message_id": 9001,
        "user_id": 20001, "time": 1750000000,
        "sender": {"nickname": "小王", "card": ""},
        "message": [{"type": "text", "data": {"text": "在吗"}}],
    })
    bridge.drain_once()

    rows = ContactRegistry(storage).list_for_persona(PERSONA)
    assert len(rows) == 1
    assert rows[0]["id"] == "qq:20001"
    assert rows[0]["display_name"] == "小王"
    assert rows[0]["trust_tier"] == TIER_UNKNOWN


def test_bridge_files_image_only_message(tmp_path):
    """只发一张图也算见过 —— 建档在"文字为空"判断之前。

    变异方式：把 `note_incoming` 挪到 `if not text.strip(): return` 之后
    ⇒ 本用例红（只发图的陌生人永远进不了通讯录）。
    """
    from src.services.qq_bridge import build_bridge

    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    bridge = build_bridge(_Cfg(), _Chat(storage))

    bridge.handle_event({
        "post_type": "message", "message_type": "private",
        "message_id": 9002, "user_id": 20002, "time": 1750000001,
        "sender": {"nickname": "图图"},
        "message": [{"type": "image", "data": {"file": "a.jpg"}}],
    })
    bridge.drain_once()

    assert ContactRegistry(storage).get("qq:20002")["display_name"] == "图图"


def test_bridge_never_files_the_owner(tmp_path):
    """主人在 QQ 上跟她说话，不该长出一条"联系人"。

    变异方式：`_on_incoming` 里绕过 `note_incoming` 的 owner 早退
    ⇒ 本用例红。
    """
    from src.services.qq_bridge import build_bridge

    storage = StorageService(db_path=str(tmp_path / "db.sqlite"))
    bridge = build_bridge(_Cfg(), _Chat(storage))

    bridge.handle_event({
        "post_type": "message", "message_type": "private",
        "message_id": 9003, "user_id": 172379699, "time": 1750000002,
        "sender": {"nickname": "我"},
        "message": [{"type": "text", "data": {"text": "在吗"}}],
    })
    bridge.drain_once()

    reg = ContactRegistry(storage)
    assert reg.get("qq:172379699") is None
    # 主人行仍是懒建、且只有一行（`owner()` 找不到就建，找到就返回）
    assert reg.owner(PERSONA)["trust_tier"] == TIER_OWNER
    assert reg.get(owner_id(PERSONA))["id"] == owner_id(PERSONA)


def test_sender_display_name_prefers_card():
    """群名片优先于昵称（群里他自称什么更贴近语境）。

    变异方式：把 ("card", "nickname") 顺序反过来 ⇒ 本用例红。
    """
    from src.services.qq_bridge import sender_display_name

    assert sender_display_name({"sender": {"card": "老王", "nickname": "x"}}) == "老王"
    assert sender_display_name({"sender": {"card": "", "nickname": "小王"}}) == "小王"
    assert sender_display_name({"sender": {"card": "  ", "nickname": "小王"}}) == "小王"
    assert sender_display_name({"sender": {}}) == ""
    assert sender_display_name({}) == ""
    assert sender_display_name({"sender": "not a dict"}) == ""
