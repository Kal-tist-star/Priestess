# -*- coding: utf-8 -*-
"""批次 C 门禁 —— 她看得见图片（2026-10-26）

桌面端图片链路早就有（describe_image_base64 → [系统: …] 进上下文），
QQ 侧此前只给 `[图片]` 占位。本门禁钉三件事：
  G-I1: 带图消息的 prompt 里出现图片描述；无图消息正文原样。
  G-I2: 下载失败/描述失败 → 占位降级，零异常，聊天照常。
  G-I3: 表情包段（sub_type=sticker）不重复描述（bridge 已给 [表情包]）。

变异方式:
  G-I1: annotate_images 不拼描述（她瞎了）
  G-I2: 描述失败抛异常（炸聊天）
  G-I3: sticker 也走描述（重复噪声）
"""

from src.services import qq_vision
from src.services.qq_vision import annotate_images


class _NoNetwork:
    """把下载/读文件都掐断——G-I2 的降级路径。"""


def test_gi1_text_without_images_untouched():
    assert annotate_images("在吗", None) == "在吗"
    assert annotate_images("在吗", []) == "在吗"


def test_gi1b_image_with_desc_appended(monkeypatch):
    monkeypatch.setattr(qq_vision, "describe_qq_image",
                        lambda img: "一只蓝色鲸鱼娘玩偶")
    out = annotate_images("看看这个", [{"url": "http://x/y.jpg"}])
    assert "看看这个" in out
    assert "蓝色鲸鱼娘玩偶" in out
    assert "[系统: 对方发来了图片" in out


def test_gi1c_text_only_image_becomes_placeholder(monkeypatch):
    """只发图不打字：正文变占位 + 描述，不再是空的。"""
    monkeypatch.setattr(qq_vision, "describe_qq_image",
                        lambda img: "白米饭")
    out = annotate_images("", [{"url": "http://x/rice.jpg"}])
    assert out.startswith("[系统:") and "白米饭" in out


def test_gi2_download_failure_degrades_quietly(monkeypatch):
    """下载挂了 → 占位（知道有图但没看清），不抛异常。"""
    monkeypatch.setattr(qq_vision, "describe_qq_image",
                        lambda img: None)
    out = annotate_images("", [{"url": "http://x/broken.jpg"}])
    assert "没看清" in out
    # 带文字时正文保留
    out2 = annotate_images("图呢", [{"url": "http://x/broken.jpg"}])
    assert out2.startswith("图呢") and "没看清" in out2


def test_gi2b_describe_exception_never_escapes(monkeypatch):
    """描述器炸了也不许逃出 annotate_images。"""
    def boom(img):
        raise RuntimeError("vision down")
    monkeypatch.setattr(qq_vision, "describe_qq_image", boom)
    out = annotate_images("看", [{"url": "http://x/y.jpg"}])
    assert "看" in out and "没看清" in out


def test_gi3_sticker_intent_described(monkeypatch):
    """表情包段要被描述——NapCat 只给 emoji_id 不给名字，VLM 是唯一意图来源
    （2026-10-26 用户问「发表情包她能不能识别意图」后翻转原语义）。"""
    def fake_desc(img):
        return "一只柴犬嘲讽地笑"
    monkeypatch.setattr(qq_vision, "describe_qq_image", fake_desc)
    out = annotate_images("哈哈", [{"file": "x.gif", "url": "",
                                    "sub_type": "sticker"}])
    assert "表情包" in out and "柴犬" in out
    assert "哈哈" in out


def test_gi3b_max_three_descriptions_per_message(monkeypatch):
    """九图党一条消息最多描述 3 张——物理上限，防烧 token。"""
    calls = []

    def fake_desc(img):
        calls.append(img)
        return f"图{len(calls)}"
    monkeypatch.setattr(qq_vision, "describe_qq_image", fake_desc)
    imgs = [{"url": f"http://x/{i}.jpg"} for i in range(9)]
    out = annotate_images("九图预警", imgs)
    assert len(calls) == 3, f"描述了 {len(calls)} 张——上限失效"
    assert "图1" in out and "图3" in out and "图4" not in out
