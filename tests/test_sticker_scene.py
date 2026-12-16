"""3F · 合成图场景，禁止访问个人图库。"""
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from src.services import sticker_service as svc


def png(color="red"):
    stream = io.BytesIO()
    Image.new("RGBA", (12, 12), color).save(stream, "PNG")
    return stream.getvalue()


@pytest.fixture
def scene(tmp_path, monkeypatch):
    root = tmp_path / "assets"
    pack = root / "_packs" / "same"
    pack.mkdir(parents=True)
    tags = {}
    for tag, emotion, desc in [
        ("bqb_huachi", "love", "双眼冒出爱心"),
        ("bqb_shengqi", "angry", "小猫气得跺脚"),
        ("bqb_haha", "laugh", "捧腹大笑"),
    ]:
        (pack / f"{tag}.png").write_bytes(png())
        tags[tag] = dict(file=f"{tag}.png", emotion=[emotion], description=desc)
    (pack / "stickers.json").write_text(json.dumps({"tags": tags}), encoding="utf8")
    monkeypatch.setattr(svc, "STICKERS_DIR", root)
    monkeypatch.setattr(svc, "PACKS_DIR", pack.parent)
    monkeypatch.setattr(svc, "data_root", lambda: tmp_path / "data")
    svc.invalidate_cache()
    svc.invalidate_meta_cache()
    yield pack
    svc.invalidate_cache()
    svc.invalidate_meta_cache()


def test_no_scene_no_sticker(scene):
    assert svc.resolve_sticker_tags("大肥鱼", "平静", "happy") == []


def test_dafeiyu_angry_picks_shengqi(scene):
    assert svc.resolve_sticker_tags("大肥鱼", "生气") == ["bqb_shengqi"]

def test_save_user_sticker_dedupes_by_hash(scene):
    root = svc.data_root() / "stickers" / "_packs"
    assert svc.save_user_sticker(png(), "大肥鱼", "小猫气得跺脚") is None
    assert not root.exists()
    tag = svc.save_user_sticker(png(), "大肥鱼", "小猫气得跺脚", collection_root=root)
    assert tag.startswith("user_")
    assert svc.save_user_sticker(png(), "大肥鱼", "第二次", collection_root=root) == tag
    assert len(list(root.rglob("*.png"))) == 1
    assert svc.load_pack_meta(root)[tag]["emotion"] == ["angry"]
    assert tag not in svc.load_sticker_meta("大肥鱼")
    assert not svc.get_sticker_path(tag, "大肥鱼")
    assert not svc.get_sticker_path(tag, "银狼")


def test_collection_failure(scene, monkeypatch):
    root = svc.data_root()
    def fail(*args):
        raise OSError("simulated full disk")
    monkeypatch.setattr(svc, "save_json_atomic", fail)
    for blob, persona in [(png(), "大肥鱼"), (png(), "../a"), (b"broken", "银狼")]:
        assert svc.save_user_sticker(blob, persona, "梗图", collection_root=root) is None
    assert not list(root.rglob("*.*"))


def test_same_folder_and_mtime(scene):
    import os
    folder = svc.data_root() / scene.name
    folder.mkdir(parents=True)
    (folder / "unique.png").write_bytes(png("blue"))
    index = folder / "stickers.json"
    index.write_text(json.dumps({"tags": {
        "user_test": {"file": "unique.png", "emotion": "love"},
        "escape": {"file": str(scene / "bqb_haha.png")},
    }}), encoding="utf8")
    stamp = (scene / "stickers.json").stat().st_mtime_ns
    os.utime(index, ns=(stamp, stamp))
    assert set(svc._scan_packs(folder.parent)) == set(svc._scan_packs()) | {"user_test"}
    assert set(svc.load_pack_meta(folder.parent)) == set(svc._scan_packs(folder.parent))


def offer(**kwargs):
    return svc.offer_sticker_for_prompt(persona="大肥鱼", got_image=True,
        relationship=SimpleNamespace(get_stage=lambda: "friend"),
        meaning={"tag": "bqb_shengqi", "emotion": ["angry"]}, **kwargs)


def test_got_image_always_offers(scene):
    assert offer()["tags"] == ["bqb_shengqi"]
    assert not svc._usage_path("大肥鱼").exists()
    assert not offer(user_query="我今天很低落")["offer"]
    assert not offer(mood_engine=SimpleNamespace(mood="annoyed"))["offer"]
    text = svc.get_sticker_recommendation_text(persona="大肥鱼", tags=offer()["tags"])
    assert "30%" not in text and "3轮" in text and "低落" in text and "最多1张" in text


def test_rank_cap_and_cooldown_before_truncation(scene):
    index = scene / "stickers.json"
    raw = json.loads(index.read_text(encoding="utf8"))
    for i in range(5):
        name = f"extra{i}"
        (scene / f"{name}.png").write_bytes(png("green"))
        raw["tags"][name] = dict(file=f"{name}.png", emotion="angry",
                                 recommendation="又迟到了" if i == 4 else "皱起眉头")
    index.write_text(json.dumps(raw), encoding="utf8")
    tags = svc.resolve_sticker_tags("大肥鱼", "生气", user_query="他又迟到了", limit=8)
    assert tags[0] == "extra4" and len(tags) == 3
    svc.note_sticker_used("大肥鱼", "bqb_shengqi", "qq:1", turn_index=1)
    svc.bump_sticker_turn("大肥鱼")
    assert not offer(contact_id="qq:1")["offer"]
    svc.bump_sticker_turn("大肥鱼")
    assert offer(contact_id="qq:1")["turn_index"] == 4
    assert "bqb_shengqi" not in offer(contact_id="qq:1")["tags"]
    assert len(offer(contact_id="qq:1")["tags"]) == 3
    assert "bqb_shengqi" in offer(contact_id="qq:2")["tags"]


def test_disappeared_file_and_invented_tags(scene):
    tags = offer()["tags"]
    body = "等等[sticker:bqb_haha][sticker:bqb_shengqi][sticker:bqb_shengqi]"
    assert svc.limit_reply_stickers(body, True, offered=tags, persona="大肥鱼") == "等等[sticker:bqb_shengqi]"
    (scene / "bqb_shengqi.png").unlink()
    assert not offer()["offer"]
    assert svc.limit_reply_stickers(body, True, offered=tags, persona="大肥鱼") == "等等"


def test_qq_partial_and_failed_images(scene, monkeypatch):
    from src.services import qq_vision
    from src.models.chat_message import ChatMessage
    calls = []
    def describe(image):
        calls.append(image)
        return image.get("desc")
    monkeypatch.setattr(qq_vision, "describe_qq_image", describe)
    meta = {}
    text = qq_vision.annotate_images("看", [{}, {"desc": "小猫气得跺脚"}, {"desc": "蓝色杯子"}, {}],
                                     persona="大肥鱼", metadata=meta)
    prompt = ChatMessage("user", text, metadata=meta).to_api_format()["content"]
    assert len(calls) == 3 and "小猫" in prompt and "杯子" in prompt
    assert "sticker_meaning" not in meta
    meta = {}
    text = qq_vision.annotate_images("", [{}], persona="大肥鱼", metadata=meta)
    prompt = ChatMessage("user", text, metadata=meta).to_api_format()["content"]
    assert "没看清" in prompt and "小猫" not in prompt


@pytest.fixture
def chat(scene, tmp_path, monkeypatch):
    from test_get_ai_response_smoke import _make_chat_manager
    from src.core import tool_reply
    from src.services.relationship_stage import RelationshipStage
    cm = _make_chat_manager(tmp_path, monkeypatch)
    cm.switch_persona("大肥鱼")
    monkeypatch.setattr(cm, "_spawn", lambda coro: coro.close())
    monkeypatch.setattr(RelationshipStage, "get_stage", lambda self: "friend")
    monkeypatch.setattr(cm._get_proactive("大肥鱼"), "should_reply", lambda *a: True)
    calls = []
    async def reply(manager, persona, messages, **kwargs):
        calls.append((persona.system_prompt, messages[-1]["content"]))
        return "这小猫都跺脚了。[sticker:bqb_haha][sticker:bqb_shengqi][sticker:bqb_shengqi]"
    monkeypatch.setattr(tool_reply, "reply_with_tools", reply)
    return cm, calls


def desktop(cm):
    from src.gui.message_flow import MessageFlowMixin
    class Window(MessageFlowMixin):
        chat_manager = cm
        async def _display_reply(self, response, session):
            self.response = response
    return Window()


def test_understand_sticker_used_on_image_message(chat, monkeypatch):
    import asyncio
    import base64
    from src.services import vision_service
    cm, calls = chat
    window = desktop(cm)
    monkeypatch.setattr(vision_service, "describe_image_base64", lambda _: "小猫气得跺脚")
    asyncio.run(window._async_handle_image_message("", base64.b64encode(png()).decode()))
    session = cm.storage.load_session(cm.current_session.id)
    incoming, reply = session.messages[-2:]
    assert incoming.metadata["sticker_meaning"]["tag"] == "bqb_shengqi"
    assert calls[0][1].count("小猫气得跺脚") == 1 and "angry" in calls[0][1]
    assert "[sticker:bqb_shengqi]" in calls[0][0]
    assert svc.iter_sticker_tags(reply.content) == ["bqb_shengqi"]
    assert len(svc.parse_stickers(reply.content, "大肥鱼")[1]) == 1
    cm._note_sticker_usage(reply, "大肥鱼")
    assert svc.load_usage("大肥鱼")["turn"] == 1
    assert len(svc.load_usage("大肥鱼")["recent"]) == 1
    cm.add_user_message("下周二去图书馆")
    second = asyncio.run(cm.get_ai_response())
    assert "小猫气得跺脚" not in calls[-1][1] and "表情包使用指南" not in calls[-1][0]
    assert not svc.iter_sticker_tags(second.content)
    assert svc.load_usage("大肥鱼")["turn"] == 2


def test_qq_image_through_approval(chat, scene, monkeypatch):
    import asyncio
    from src.services import qq_vision
    from src.services.qq_responder import QqResponder
    from test_sticker_outbound import (Outbox, ContactRegistry, QqSender, QqReplySink,
                                       FakeBridge, FakeSettings, _approve_all, _rows)
    cm, calls = chat
    box = Outbox(cm.storage)
    sink = QqReplySink(box, ContactRegistry(cm.storage), "大肥鱼")
    monkeypatch.setattr(cm, "get_qq_reply_sink", lambda persona: sink)
    monkeypatch.setattr(qq_vision, "describe_qq_image", lambda _: "小猫气得跺脚")
    responder = QqResponder(SimpleNamespace(persona="大肥鱼", voice_enabled=False), cm)
    body = asyncio.run(responder.handle({"text": "看看这张", "images": [{"sub_type": "sticker"}]}, "qq:10001"))
    assert calls and "看看这张" in calls[0][1] and "angry" in calls[0][1]
    assert "[sticker:bqb_shengqi]" in calls[0][0]
    assert svc.iter_sticker_tags(body) == ["bqb_shengqi"]
    assert [r["kind"] for r in _rows(box)] == ["text", "sticker"]
    bridge = FakeBridge()
    sender = QqSender(bridge, box, FakeSettings())
    asyncio.run(sender.send_approved())
    assert not bridge.calls
    _approve_all(box)
    asyncio.run(sender.send_approved())
    asyncio.run(sender.send_approved())
    images = [seg for _, p in bridge.calls for seg in p["message"] if seg["type"] == "image"]
    assert len(images) == 1 and images[0]["data"]["file"].endswith("bqb_shengqi.png")
    assert svc.load_usage("大肥鱼")["recent"][0]["contact_id"] == "qq:10001"
    assert not (svc.data_root() / "stickers").exists()
    asyncio.run(responder.handle({"text": "看看今天的安排"}, "qq:10002"))
    assert "小猫气得跺脚" not in calls[-1][1] and "表情包使用指南" not in calls[-1][0]


@pytest.mark.parametrize("action", ["timeout", "cancel", "switch"])
def test_late_vision_cannot_cross_sessions(chat, monkeypatch, action):
    import asyncio
    import threading
    from src.gui import message_flow
    from src.services import vision_service
    from src.models.chat_message import ChatSession
    cm, calls = chat
    window = desktop(cm)
    started, release = threading.Event(), threading.Event()
    original = cm.current_session
    def delayed(_):
        started.set()
        release.wait(3)
        return "小猫气得跺脚"
    monkeypatch.setattr(vision_service, "describe_image_base64", delayed)
    monkeypatch.setattr(message_flow.Toast, "warning", lambda *a: None)
    if action == "timeout":
        monkeypatch.setattr(message_flow, "_IMAGE_TIMEOUT", 0.1)

    async def run():
        task = asyncio.create_task(window._async_handle_image_message("看", "synthetic"))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            if action == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            elif action == "switch":
                cm.current_session = ChatSession("other", "其他会话", "银狼")
                release.set()
                await task
                assert not cm.current_session.messages
            else:
                await task
        finally:
            release.set()
    asyncio.run(run())
    if action == "timeout":
        assert "没看清" in calls[0][1] and "表情包使用指南" not in calls[0][0]
        assert not svc.iter_sticker_tags(window.response.content)
    else:
        assert not calls and svc.load_usage("大肥鱼")["turn"] == 0
    assert ("sticker_meaning" in original.messages[-1].metadata) == (action == "switch")


def test_real_pack_labels_with_synthetic_files():
    # 实际包的标注与文件名契约。隔离验收归档中图像内容统一由夹具生成。
    tags = svc.resolve_sticker_tags("大肥鱼", "生气")
    assert "bqb_shengqi" in tags and "bqb_huachi" not in tags
    assert not svc.resolve_sticker_tags("大肥鱼", "平静", "happy", user_query="上午十点开会")
    assert not svc.resolve_sticker_tags("大肥鱼", "开心", user_query="其实我不开心")
    assert not svc.resolve_sticker_tags("大肥鱼", "生气", user_query="我没生气")


@pytest.mark.parametrize("description", [
    "厨房烧水，蒸汽直冒", "火车头蒸汽直冒", "捧着小钱包的手", "试卷上印着大问号",
    "水杯上有爱心", "一张建筑工地的施工照片", "抱着枕头的椅子", "桌面上有蓝碗",
])
def test_shared_objects_are_not_expressions(description):
    assert svc.sticker_meaning(description, "大肥鱼") is None


def test_separate_action_fragments():
    assert svc.sticker_meaning("叉着腰蒸汽直冒", "大肥鱼")["tag"] == "bqb_shengqi"
