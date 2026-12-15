"""3B：以实际回复处理器为准。保护内容、格式、标签与安全上限。"""
import pytest

from src.services.de_ai_processor import DeAIPostProcessor
from src.utils.text_cleaner import clean_for_storage


@pytest.mark.parametrize("raw", [
    "最后一班车走了", "我抢到了最后一张票", "我再次确认过", "他首先想到的是你",
    "总的预算还剩五块", "我没说过“首先”", "你说得对。", "很高兴为您服务。",
    "好耶！！", "等我\n\n刚出门", "等等，，我看看", "（手还搭在键盘上）差点赢了",
    "你说得对面那个人吗？", "我理解你的感受力很强", "这是一个好问题吗？",
    "他说：“先别走。最后，关上门。”", "我想说的是\n```\n首先，保留。\n```",
    "第一行\n    缩进  和  空格", "行　我去看看", "首先，", "你说得对。🙂",
])
def test_keep_meaning_and_tone(raw):
    assert DeAIPostProcessor().process(raw) == raw


@pytest.mark.parametrize("raw,expected", [
    ("首先，去左边。其次，等我。最后，一起走。", "去左边。等我。一起走。"),
    ("作为一个AI助手，我理解你的感受，今天挺难熬的", "今天挺难熬的"),
    ("您好，请问有什么可以帮助您的吗？我在呢", "我在呢"),
    ("我在呢。如果您还有其他问题，请随时联系我。", "我在呢。"),
    ("别急。很高兴为您服务。", "别急。"),
    ("综上所述，今天休息", "今天休息"),
    ("好的，总的来说，今天休息。希望对你有帮助。", "今天休息。"),
    ("明白了，简单来说，等我。还有其他问题随时告诉我！", "等我。"),
    ("收到。如果你需要帮助，请随时联系我。", "收到。"),
    ("首先，这么做。\n\n其次，别着急。", "这么做。\n\n别着急。"),
])
def test_customer_service_openers_and_closers_removed(raw, expected):
    assert DeAIPostProcessor().process(raw) == expected


@pytest.mark.parametrize("marker", ["[情绪:开心]", "【情绪：开心】", "[sticker:happy]"])
def test_metadata_cannot_be_the_only_remainder(marker):
    raw = "你说得对。" + marker
    out = DeAIPostProcessor().process(raw)
    assert out == raw
    assert clean_for_storage(out)[0].startswith("你说得对。")


def test_cleanup_failure_preserves_bounded_original(monkeypatch):
    p = DeAIPostProcessor()
    def broken(*args):
        raise ValueError("test")
    monkeypatch.setattr(p, "_remove_ai_slop", broken)
    assert p.process("原文！！") == "原文！！"
    assert len(p.process("长" * 801)) == 800

def test_trace_only_counts_removal_when_it_survives_fallback():
    trace = {}
    processor = DeAIPostProcessor()
    assert processor.process("首先，等我", trace=trace) == "等我"
    assert trace == dict(length_before=5, length_after=2, slop_removed=True,
                         truncated=False, fallback=False)
    assert processor.process("你说得对。", trace=trace) == "你说得对。"
    assert trace["fallback"] and not trace["slop_removed"]
