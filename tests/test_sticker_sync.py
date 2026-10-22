"""B2.2 收藏表情同步 —— 门禁。

覆盖五件事（前三条对应 spec §9 的 G-25/26/27）：
1. **G-25 幂等**：同一个文件（md5 相同）只推一次收藏；换图才重推。
2. **G-26 不降级**：台账项缺 ``package_id``/``emoji_id``/``key`` 时
   ``face_segment()`` 返回 None，调用方退回图片 —— 绝不用图片冒充表情。
3. **G-27 只删自己的**：``prune()`` 永不删 ``source == "assets"``。
4. **断线不发 action**：``connections == 0`` 时三个接口一个都不发，台账不动。
5. **失败不推进**：推失败的那张不进台账，下次还会再试。

全部用假桥（``_FakeBridge``），真 NapCat 不进测试。桥的接口契约
（``connections`` / ``call_action``）由 ``tests/test_qq_bridge.py`` 钉着。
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
    face_segment,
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


# ── 2. G-26 不降级 ─────────────────────────────────────────


def test_face_segment_requires_all_four_fields():
    full = {"package_id": 7, "emoji_id": "abc", "key": "k", "tag": "开心"}
    seg = face_segment(full)
    assert seg == {
        "type": "mface",
        "data": {"emoji_package_id": 7, "emoji_id": "abc", "key": "k",
                 "summary": "开心"},
    }
    for missing in ("package_id", "emoji_id", "key"):
        broken = dict(full)
        broken.pop(missing)
        assert face_segment(broken) is None, f"缺 {missing} 仍返回了段"


def test_face_segment_rejects_non_int_package_id():
    # package_id 是 "abc" 这种非数字时也不能硬塞给 schema
    assert face_segment({"package_id": "abc", "emoji_id": "1", "key": "k"}) is None
    assert face_segment(None) is None


def test_face_by_tag_skips_expired_and_picks_newest(sync):
    now = datetime(2026, 10, 22, 12, 0, 0)
    ledger = sync.load_ledger()
    ledger["faces"] = {
        "old": {"tag": "开心", "package_id": 1, "emoji_id": "a", "key": "k1",
                "added_at": "2026-10-01T00:00:00", "expires_at": None},
        "new": {"tag": "开心", "package_id": 2, "emoji_id": "b", "key": "k2",
                "added_at": "2026-10-20T00:00:00", "expires_at": None},
        "gone": {"tag": "开心", "package_id": 3, "emoji_id": "c", "key": "k3",
                 "added_at": "2026-10-21T00:00:00",
                 "expires_at": (now - timedelta(days=1)).isoformat()},
    }
    sync._save_ledger(ledger)

    picked = sync.face_by_tag("开心", now=now)
    assert picked["res_id"] == "new"
    assert picked["package_id"] == 2
    assert sync.face_by_tag("不存在", now=now) is None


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
        {"resId": "r1", "emojiId": "e1", "emojiPackageId": 3,
         "emojiKey": "k1", "md5": "aaa", "faceName": "老图"},
        {"resId": "r2", "emojiId": "e2", "emojiPackageId": 4},
    ]
    _seed_ledger(sync, {
        "r2": {"tag": "开心", "md5": "zzz", "source": SOURCE_ASSETS,
               "added_at": "2026-01-01T00:00:00"},
    })

    res = asyncio.run(sync.pull())
    assert res == {"ok": True, "added": 1, "seen": 2}
    faces = sync.faces()
    assert faces["r1"]["tag"] == ""          # 新项不猜 tag
    assert faces["r1"]["source"] == "qq"
    assert faces["r1"]["package_id"] == 3
    assert faces["r2"]["tag"] == "开心"      # 已有项不被覆盖
    assert faces["r2"]["md5"] == "zzz"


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


def test_desc_written_for_annotated_tag(sync, monkeypatch):
    """有本地描述时，推完会调 ``set_custom_face_desc`` 写上。

    描述是给人看的：主人在 QQ 收藏夹里能认出这张图该在什么场合发。
    """
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "笑得像个傻子")
    sync._bridge.responses[ACTION_ADD] = {"resId": "r9"}

    asyncio.run(sync.push("开心"))

    adds = [c for c in sync._bridge.calls if c[0] == ACTION_ADD]
    assert adds and adds[0][1]["is_origin"] is True
    descs = [c for c in sync._bridge.calls if c[0] == ACTION_SET_DESC]
    assert len(descs) == 1
    assert descs[0][1]["res_id"] == "r9"
    assert descs[0][1]["desc"] == "笑得像个傻子"
    assert descs[0][1]["md5"] == sync.faces()["r9"]["md5"]
    assert sync.faces()["r9"]["tag"] == "开心"


def test_desc_failure_does_not_fail_push(sync, monkeypatch):
    """写描述失败要让推送仍然算成功 —— 能不能发出去才是要紧的。"""
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "有描述")
    sync._bridge.responses[ACTION_ADD] = {"resId": "r9"}
    sync._bridge.fail.add(ACTION_SET_DESC)

    res = asyncio.run(sync.push("开心"))
    assert res["ok"] is True
    assert res["pushed"] == ["r9"]


def test_no_desc_when_local_annotation_is_empty(sync, monkeypatch):
    monkeypatch.setattr(sync, "_local_desc", lambda tag: "")
    sync._bridge.responses[ACTION_ADD] = {"resId": "r9"}
    asyncio.run(sync.push("开心"))
    assert [c for c in sync._bridge.calls if c[0] == ACTION_SET_DESC] == []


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


def test_face_segment_summary_falls_back_to_tag():
    seg = face_segment({"package_id": 1, "emoji_id": "e", "key": "k",
                        "tag": "得意"})
    assert seg["data"]["summary"] == "得意"
