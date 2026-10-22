"""B2.2 收藏表情同步 —— 门禁。

覆盖五件事（第 1、3、4 条对应 spec §9 的 G-25/26/27）：

1. **G-25 幂等**：同一个文件（md5 相同）只推一次收藏；换图才重推。
2. **G-26 不硬凑**：``add_custom_face`` 不回 resId（实测只有
   ``{"result":0,"errMsg":"","isExist":0}``），所以推送后先落 ``md5:<hex>``
   占位键，再由一次 ``fetch`` 认领成真 resId；**占位键绝不去调
   ``set_custom_face_desc`` / ``delete_custom_face``** —— 拿假键去操作
   QQ 收藏等于盲删，比漏做一步糟得多。
3. **G-27 只删自己的**：``prune()`` 永不删 ``source == "assets"``。
4. **断线不发 action**：``connections == 0`` 时三个接口一个都不发，台账不动。
5. **失败不推进**：推失败的那张不进台账，下次还会再试。

全部用假桥（``_FakeBridge``），真 NapCat 不进测试。桥的接口契约
（``connections`` / ``call_action``）由 ``tests/test_qq_bridge.py`` 钉着。

**为什么没有 mface 相关用例**：2026-10-22 用真 QQ 实测，个人收藏表情拼不出
可渲染的 ``mface`` 段（内核 ``retcode 1200`` / ``EventRet.result = -13100``
拒收），出站一律走 ``image``。曾经的 ``face_segment()`` 已随那次实测删除。
"""

import asyncio
import hashlib
from datetime import datetime, timedelta

import pytest
from PIL import Image

from src.services.sticker_sync import (
    ACTION_ADD,
    ACTION_DELETE,
    ACTION_FETCH,
    ACTION_SET_DESC,
    FACE_SOFT_CAP,
    SOURCE_ASSETS,
    StickerSync,
    _face_from_item,
    is_placeholder_res_id,
    mask_res_id,
    md5_of,
)


class _FakeBridge:
    """只实现同步层依赖的两个属性 + 一个方法。"""

    def __init__(self, connections=1):
        self.connections = connections
        self.calls = []
        self.fail = set()
        self.responses = {}

    async def call_action(self, action, params=None, timeout=15.0):
        self.calls.append((action, dict(params or {})))
        if action in self.fail:
            raise RuntimeError(f"{action} 不支持")
        return self.responses.get(action, {})


def _make_png(path, color=(10, 20, 30), size=64):
    Image.new("RGB", (size, size), color).save(path)
    return str(path)


@pytest.fixture
def files(tmp_path):
    """``tag -> [路径]`` 的假取图函数。"""
    made = {}

    def _get(tag, persona=""):
        if tag not in made:
            path = tmp_path / f"{persona}_{tag}.png"
            _make_png(path, color=(len(made) * 17 % 255, 40, 60))
            made[tag] = [str(path)]
        return list(made[tag])

    _get.made = made
    _get.extra = {}

    def _factory(tag, persona=""):
        if tag in _get.extra:
            return list(_get.extra[tag])
        return _get(tag, persona)

    _factory.made = made
    _factory.extra = _get.extra
    return _factory


@pytest.fixture
def sync(tmp_path, files):
    return StickerSync(_FakeBridge(), "银狼",
                       ledger_path=str(tmp_path / "faces.json"),
                       sticker_files=files)


# ── 1. G-25 幂等 ───────────────────────────────────────────


def test_push_adds_local_face_once(sync, files):
    res = asyncio.run(sync.push("开心"))
    assert res["ok"] is True
    assert len(res["pushed"]) == 1

    adds = [c for c in sync._bridge.calls if c[0] == ACTION_ADD]
    assert len(adds) == 1
    assert adds[0][1]["file"] == files("开心")[0]

    # 第二次推同一个 tag：md5 已在台账里 → 一条 action 都不发
    sync._bridge.calls.clear()
    again = asyncio.run(sync.push("开心"))
    assert again["pushed"] == []
    assert [c for c in sync._bridge.calls if c[0] == ACTION_ADD] == []


def test_push_reuploads_when_local_file_changes(sync, files, tmp_path):
    asyncio.run(sync.push("开心"))
    # 换一张图（不同 md5）→ 必须重推
    new_path = tmp_path / "开心_v2.png"
    _make_png(new_path, color=(200, 10, 10))
    files.extra["开心"] = [str(new_path)]

    sync._bridge.calls.clear()
    res = asyncio.run(sync.push("开心"))
    assert len(res["pushed"]) == 1
    assert len([c for c in sync._bridge.calls if c[0] == ACTION_ADD]) == 1


def test_same_file_under_two_tags_pushed_once(sync, files):
    path = files("开心")[0]
    files.extra["得意"] = [path]  # 同一个文件挂到另一个 tag 上
    asyncio.run(sync.push("开心"))
    sync._bridge.calls.clear()
    res = asyncio.run(sync.push("得意"))
    assert res["pushed"] == []
    assert [c for c in sync._bridge.calls if c[0] == ACTION_ADD] == []


# ── 2. G-26 不硬凑：占位键不许盲操作 ───────────────────────


def test_placeholder_res_id_is_recognised():
    """``md5:<hex>`` 是「推进去了但还没查到 resId」的行，不是真键。"""
    assert is_placeholder_res_id("md5:0123456789abcdef") is True
    assert is_placeholder_res_id("") is False
    assert is_placeholder_res_id("1234567890") is False
    # resId 里带主人 QQ 号，日志里只露前几位
    assert mask_res_id("1234567890abcdef") == "1234567890ab…"
    assert mask_res_id("short") == "short"
    assert mask_res_id("md5:abc") == "md5:abc"


def test_push_lands_placeholder_when_fetch_cannot_claim(sync, files):
    """``fetch`` 没查到这张图时，台账里留占位行，且**不**写描述。

    ``add_custom_face`` 从不回 resId，所以「推完就写描述」这条路根本不存在；
    追认失败只能等下一次 ``pull()``。这条钉的就是那个等待态的形状。
    """
    sync._bridge.responses[ACTION_FETCH] = []  # 收藏列表里查不到
    res = asyncio.run(sync.push("开心"))

    assert res["ok"] is True
    faces = sync.faces()
    assert len(faces) == 1
    holder, face = next(iter(faces.items()))
    assert is_placeholder_res_id(holder)
    assert holder == "md5:" + md5_of(files("开心")[0])
    assert face["tag"] == "开心"
    assert face["placeholder"] is True
    # 占位键绝不拿去调 set_custom_face_desc
    assert [c for c in sync._bridge.calls if c[0] == ACTION_SET_DESC] == []


def test_placeholder_is_never_sent_to_qq_as_a_real_id(sync):
    """哪怕台账里硬塞一条占位行，``prune`` 也不能拿它去删。"""
    now = datetime(2026, 10, 22, 12, 0, 0)
    _seed_ledger(sync, {
        "md5:deadbeef": {"tag": "开心", "source": "qq",
                         "expires_at": (now - timedelta(days=1)).isoformat(),
                         "added_at": "2026-01-01T00:00:00"},
    })
    asyncio.run(sync.prune(now=now))
    deletes = [c for c in sync._bridge.calls if c[0] == ACTION_DELETE]
    assert deletes == [], "拿占位键去删 QQ 收藏等于盲删"


def test_expired_rows_stay_in_ledger_until_prune(sync):
    """过期不等于删除：``faces()`` 照旧返回，清理由 ``prune()`` 负责。

    这条钉的是分工——台账是账本，不是缓存；把过期项悄悄从读接口藏掉会让
    ``prune`` 再也看不到它们，收藏夹里的东西就永远没人清。
    """
    now = datetime(2026, 10, 22, 12, 0, 0)
    ledger = sync.load_ledger()
    ledger["faces"] = {
        "fresh": {"tag": "开心", "md5": "m1", "source": "qq",
                  "added_at": "2026-10-20T00:00:00", "expires_at": None},
        "gone": {"tag": "开心", "md5": "m2", "source": "qq",
                 "added_at": "2026-10-21T00:00:00",
                 "expires_at": (now - timedelta(days=1)).isoformat()},
    }
    sync._save_ledger(ledger)

    faces = sync.faces()
    assert set(faces) == {"fresh", "gone"}


# ── 3. G-27 只删自己的 ─────────────────────────────────────


def _seed_ledger(sync, faces):
    ledger = sync.load_ledger()
    ledger["faces"] = dict(faces)
    sync._save_ledger(ledger)


def test_prune_deletes_expired_public_but_never_assets(sync):
    now = datetime(2026, 10, 22, 12, 0, 0)
    past = (now - timedelta(days=5)).isoformat()
    _seed_ledger(sync, {
        "asset1": {"tag": "开心", "source": SOURCE_ASSETS, "expires_at": past,
                   "added_at": "2026-01-01T00:00:00"},
        "public1": {"tag": "", "source": "qq", "expires_at": past,
                    "added_at": "2026-02-01T00:00:00"},
    })

    res = asyncio.run(sync.prune(now=now))
    assert res["ok"] is True
    assert res["deleted"] == ["public1"]
    deletes = [c for c in sync._bridge.calls if c[0] == ACTION_DELETE]
    assert deletes == [(ACTION_DELETE, {"res_id": ["public1"]})]
    assert "asset1" in sync.faces(), "人设自带图被误删了"


def test_prune_keeps_unexpired_under_soft_cap(sync):
    now = datetime(2026, 10, 22, 12, 0, 0)
    _seed_ledger(sync, {
        "p1": {"tag": "", "source": "qq", "expires_at": None,
               "added_at": "2026-10-01T00:00:00"},
    })
    res = asyncio.run(sync.prune(now=now))
    assert res["deleted"] == []
    assert sync._bridge.calls == []


def test_prune_trims_oldest_public_when_over_cap(sync):
    now = datetime(2026, 10, 22, 12, 0, 0)
    faces = {}
    for i in range(FACE_SOFT_CAP + 3):
        faces[f"p{i:03d}"] = {"tag": "", "source": "qq", "expires_at": None,
                              "added_at": f"2026-01-{i + 1:03d}T00:00:00"
                              if i < 28 else f"2026-02-{i - 27:03d}T00:00:00"}
    faces["asset1"] = {"tag": "开心", "source": SOURCE_ASSETS,
                       "expires_at": None, "added_at": "2025-01-01T00:00:00"}
    _seed_ledger(sync, faces)

    res = asyncio.run(sync.prune(now=now))
    assert len(res["deleted"]) == 4  # 184 - 180
    assert "asset1" in sync.faces()
    # 删的是最旧的公共梗
    assert "p000" in res["deleted"]


def test_prune_failure_marks_orphan_not_deleted(sync):
    now = datetime(2026, 10, 22, 12, 0, 0)
    sync._bridge.fail.add(ACTION_DELETE)
    _seed_ledger(sync, {
        "p1": {"tag": "", "source": "qq",
               "expires_at": (now - timedelta(days=1)).isoformat(),
               "added_at": "2026-01-01T00:00:00"},
    })
    res = asyncio.run(sync.prune(now=now))
    assert res["ok"] is False
    assert res["deleted"] == []
    assert res["orphan"] == ["p1"]
    assert sync.faces()["p1"]["orphan"] is True


# ── 4. 断线不发 action ─────────────────────────────────────


def test_not_connected_sends_no_action(sync, files):
    sync._bridge.connections = 0
    assert asyncio.run(sync.push("开心"))["reason"] == "not_connected"
    assert asyncio.run(sync.pull())["reason"] == "not_connected"
    assert asyncio.run(sync.prune())["reason"] == "not_connected"
    assert asyncio.run(sync.sync_once())["reason"] == "not_connected"
    assert sync._bridge.calls == []
    assert sync.faces() == {}


# ── 5. 失败不推进 ──────────────────────────────────────────


def test_push_failure_leaves_ledger_empty(sync):
    sync._bridge.fail.add(ACTION_ADD)
    res = asyncio.run(sync.push("开心"))
    assert res["ok"] is False
    assert res["errors"]
    assert sync.faces() == {}


# ── 拉取与对账 ─────────────────────────────────────────────


def test_pull_records_unknown_faces_without_overwriting(sync):
    sync._bridge.responses[ACTION_FETCH] = [
        {"resId": "r1", "emoId": 0, "epId": "0", "md5": "aaa",
         "desc": "老图", "url": "http://example.invalid/a.gif"},
        {"resId": "r2", "emoId": 0, "md5": "bbb"},
    ]
    _seed_ledger(sync, {
        "r2": {"tag": "开心", "md5": "zzz", "source": SOURCE_ASSETS,
               "added_at": "2026-01-01T00:00:00"},
    })

    res = asyncio.run(sync.pull())
    assert res == {"ok": True, "added": 1, "claimed": 0, "seen": 2}
    faces = sync.faces()
    assert faces["r1"]["tag"] == ""          # 新项不猜 tag
    assert faces["r1"]["source"] == "qq"
    assert faces["r1"]["desc"] == "老图"     # 有 desc 就用，没有留空
    assert faces["r2"]["tag"] == "开心"      # 已有项不被覆盖
    assert faces["r2"]["md5"] == "zzz"


def test_pull_claims_placeholder_rows_by_md5(sync, files):
    """占位行遇到同 md5 的真项 → 换成真 resId，原标注不被覆盖。"""
    sync._bridge.responses[ACTION_FETCH] = []
    asyncio.run(sync.push("开心"))           # 先落一条占位行
    digest = md5_of(files("开心")[0])
    assert f"md5:{digest}" in sync.faces()

    sync._bridge.responses[ACTION_FETCH] = [
        {"resId": "r9", "emoId": 0, "md5": digest, "desc": "QQ 里的旧描述"},
    ]
    res = asyncio.run(sync.pull())
    assert res["claimed"] == 1
    faces = sync.faces()
    assert "r9" in faces
    assert f"md5:{digest}" not in faces
    assert faces["r9"]["tag"] == "开心"      # 我写的标注比 QQ 回读权威
    assert faces["r9"]["placeholder"] is False


def test_pull_unsupported_is_soft(sync):
    sync._bridge.fail.add(ACTION_FETCH)
    res = asyncio.run(sync.pull())
    assert res["ok"] is False and res["reason"] == "unsupported"


def test_sync_once_order_pull_prune_push(sync):
    sync._bridge.responses[ACTION_FETCH] = []
    asyncio.run(sync.sync_once())
    order = [c[0] for c in sync._bridge.calls]
    assert order[0] == ACTION_FETCH
    assert ACTION_ADD in order
    assert order.index(ACTION_FETCH) < order.index(ACTION_ADD)


def test_desc_written_for_annotated_tag(sync, monkeypatch, files):
    """推送后被 ``fetch`` 认领到真 resId 时，才写描述。

    描述是给人看的：主人在 QQ 收藏夹里能认出这张图该在什么场合发。
    链路是「add → 占位 → fetch 认领 → 写描述」，因为 ``add_custom_face``
    从不回 resId。
    """
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "笑得像个傻子")
    digest = md5_of(files("开心")[0])
    sync._bridge.responses[ACTION_FETCH] = [
        {"resId": "r9", "emoId": 0, "md5": digest},
    ]

    asyncio.run(sync.push("开心"))

    adds = [c for c in sync._bridge.calls if c[0] == ACTION_ADD]
    assert adds and adds[0][1]["is_origin"] is True
    descs = [c for c in sync._bridge.calls if c[0] == ACTION_SET_DESC]
    assert len(descs) == 1
    assert descs[0][1]["res_id"] == "r9"
    assert descs[0][1]["desc"] == "笑得像个傻子"
    assert descs[0][1]["md5"] == digest
    assert sync.faces()["r9"]["tag"] == "开心"


def test_desc_failure_does_not_fail_push(sync, monkeypatch, files):
    """写描述失败要让推送仍然算成功 —— 能不能发出去才是要紧的。"""
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "有描述")
    digest = md5_of(files("开心")[0])
    sync._bridge.responses[ACTION_FETCH] = [
        {"resId": "r9", "emoId": 0, "md5": digest},
    ]
    sync._bridge.fail.add(ACTION_SET_DESC)

    res = asyncio.run(sync.push("开心"))
    assert res["ok"] is True
    assert res["pushed"] == ["r9"]


def test_no_desc_when_local_annotation_is_empty(sync, monkeypatch, files):
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "")
    digest = md5_of(files("开心")[0])
    sync._bridge.responses[ACTION_FETCH] = [
        {"resId": "r9", "emoId": 0, "md5": digest},
    ]
    asyncio.run(sync.push("开心"))
    assert [c for c in sync._bridge.calls if c[0] == ACTION_SET_DESC] == []


def test_add_result_nonzero_is_a_failure(sync):
    """``add_custom_face`` 的 ``data.result`` 非 0 不能当作推进去了。

    ``call_action`` 只在 ``status != ok`` 时抛，而实测失败也可能包在
    ``status=ok`` + ``result=-1`` 里 —— 当成功会导致台账记了一条空图。
    """
    sync._bridge.responses[ACTION_ADD] = {"result": -1, "errMsg": "已存在"}
    res = asyncio.run(sync.push("开心"))
    assert res["ok"] is False
    assert res["pushed"] == []
    assert sync.faces() == {}


# ── 台账形状 ──────────────────────────────────────────────


def test_ledger_roundtrip_is_json_stable(sync, tmp_path):
    asyncio.run(sync.push("开心"))
    ledger = sync.load_ledger()
    assert ledger["schema_version"] == 1
    assert ledger["persona"] == "银狼"
    assert isinstance(ledger["faces"], dict)
    assert (tmp_path / "faces.json").exists()


def test_md5_of_matches_hashlib(tmp_path):
    path = tmp_path / "a.png"
    _make_png(path)
    expected = hashlib.md5(path.read_bytes()).hexdigest()
    assert md5_of(str(path)) == expected


def test_face_from_item_keeps_desc_and_emoji_id():
    """``fetch`` 的一项 → 台账项：``desc`` 优先，空则退回 ``modifyWord``。"""
    face = _face_from_item({"resId": "r1", "epId": "42", "md5": "abc",
                            "desc": "", "modifyWord": "改过的词"})
    assert face["md5"] == "abc"
    assert face["emoji_id"] == "42"
    assert face["desc"] == "改过的词"
    assert face["tag"] == ""
    assert face["source"] == "qq"
