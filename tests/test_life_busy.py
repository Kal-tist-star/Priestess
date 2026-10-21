"""A 线 P4 —— 可被打断（"在忙"）门禁（服务层）。

设计边界（`docs/superpowers/specs/2026-10-20-her-own-life-design.md` §6.2）：

> **只影响话术，不影响调度。** 不做延迟回复、不做"已读不回"。

所以这里钉的两件事都不是"让她回得慢"：
1. `get_life_text()` 在事件还没结束时多出一段「## 你现在」，让她嘴上说得出
   "我这把打完"；
2. 你在她忙的时候连说两句，`note_user_tapped()` 才把事件标成 `interrupted`
   —— 一次打扰不算，两次才算（一次都算的话，她连"等我两分钟"都来不及说）。

`ChatManager` 那一侧的接线门禁（打断真的推动心情、而且不延迟回复）在
`tests/test_chat_manager.py`，因为那个文件本来就要 import ChatManager。
"""

from datetime import datetime, timedelta

from src.services.life_simulator import LifeEvent, LifeSimulator


def _sim(tmp_path, *, activity="在打排位", duration_min=30, ago_min=10):
    sim = LifeSimulator("银狼", path=tmp_path / "银狼_life.json")
    # 先垫一条早就结束的事: 「你最近的生活」和「你现在」要能同时出现
    assert sim.append_event(LifeEvent(
        ts=(datetime.now() - timedelta(hours=3)).isoformat(),
        text="她三点多的时候在煮面, 还差点糊锅",
        activity="在煮面",
        duration_min=20,
        source="tick",
    ))
    ts = datetime.now() - timedelta(minutes=ago_min)
    assert sim.append_event(LifeEvent(
        ts=ts.isoformat(),
        text="她排位打到一半, 鼠标点得很快",
        activity=activity,
        duration_min=duration_min,
        source="tick",
    ))
    return sim


# ── G-13: 忙的时候话术里要有"你现在" ──

def test_g13_busy_activity_is_injected(tmp_path):
    sim = _sim(tmp_path)
    act = sim.current_activity()
    assert act is not None
    assert act["activity"] == "在打排位"
    assert act["interruptible"] is False, "排位要打完, 不是随便能放下的"

    text = sim.get_life_text()
    assert "## 你现在" in text
    assert "在打排位" in text
    assert "大概还有" in text
    # 「最近的生活」和「你现在」是两段, 不是同一行
    assert text.index("## 你最近的生活") < text.index("## 你现在")


def test_g13a_busy_without_history_still_keeps_the_you_now_block(tmp_path):
    """只有一条事件且她正忙时, 「最近的生活」是空的 —— 但「你现在」不能连坐消失。

    这是 P4 写测试时第一版就抓到的真 bug: 原来 `if not lines: return ""`
    把整段吞了，她刚开一把排位反而说不出"我这把打完"。
    """
    sim = LifeSimulator("银狼", path=tmp_path / "银狼_life.json")
    assert sim.append_event(LifeEvent(
        ts=datetime.now().isoformat(),
        text="她刚开了一把排位",
        activity="在打排位",
        duration_min=30,
        source="tick",
    ))
    text = sim.get_life_text()
    assert "## 你现在" in text
    assert "## 你最近的生活" not in text
    assert text.startswith("## 你现在")


def test_g13b_finished_activity_is_not_busy(tmp_path):
    sim = _sim(tmp_path, duration_min=30, ago_min=60)
    assert sim.current_activity() is None
    assert "## 你现在" not in sim.get_life_text(), "事都过半小时了还说'正在打排位'就是编造"


def test_g13c_interruptible_activity_is_flagged(tmp_path):
    sim = _sim(tmp_path, activity="在刷论坛")
    act = sim.current_activity()
    assert act is not None
    assert act["interruptible"] is True, "刷论坛随时能放下"


def test_g13d_zero_duration_is_never_busy(tmp_path):
    sim = _sim(tmp_path, duration_min=0)
    assert sim.current_activity() is None


# ── G-14: 连说两句才算打断 ──

def test_g14_first_tap_does_not_interrupt(tmp_path):
    sim = _sim(tmp_path)
    assert sim.note_user_tapped() is False
    assert sim.current_activity() is not None, "说一句就放下手柄, 那她根本没在忙"
    ev = sim.data["events"][-1]
    assert ev.get("interrupted") is not True


def test_g14b_second_tap_interrupts(tmp_path):
    sim = _sim(tmp_path)
    assert sim.note_user_tapped() is False
    assert sim.note_user_tapped() is True
    ev = sim.data["events"][-1]
    assert ev["interrupted"] is True
    assert sim.current_activity() is None, "被打断之后就不算'正在忙'了"
    # 不改 duration_min: 被打断是事实, 抹掉就让"她刚才在忙什么"无从追溯
    assert ev["duration_min"] == 30


def test_g14c_interruptible_activity_is_never_marked(tmp_path):
    sim = _sim(tmp_path, activity="在刷论坛")
    assert sim.note_user_tapped() is False
    assert sim.note_user_tapped() is False
    assert sim.data["events"][-1].get("interrupted") is not True


def test_g14d_taps_reset_when_activity_changes(tmp_path):
    sim = _sim(tmp_path, activity="在打排位")
    assert sim.note_user_tapped() is False
    # 换了一件不可打断的事: 计数要重来, 不能把上一条的第一次算到这一条头上
    assert sim.append_event(LifeEvent(
        ts=datetime.now().isoformat(),
        text="又开了一把, 这次是双排",
        activity="在打排位",
        duration_min=40,
        source="tick",
    ))
    assert sim.note_user_tapped() is False
    assert sim.data["events"][-1].get("interrupted") is not True
