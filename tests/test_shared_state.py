# -*- coding: utf-8 -*-
"""B 路线第二批门禁：人设级状态跨实例共享（生活片段 / 认知块）

为什么单独一个文件：`tests/test_life_simulator.py` 与 `tests/test_core_memory.py`
测的是"单实例正确性"；这里测的是**两个实例**（桌面端 / QQ 侧）之间的可见性与
不丢失。同一类 bug 在那边永远是绿的 —— 内存各算各的，单实例当然自洽。

G-S1..G-S6
"""
import json
from datetime import datetime

from src.services.core_memory import CoreMemoryBlocks
from src.services.life_simulator import LifeSimulator


# ── 生活片段 ──

def test_gs1_two_instances_see_the_same_life(tmp_path):
    """G-S1：QQ 侧过了一段生活，桌面端那个**没被重建**的对象要读到它。

    变异方式：删掉 `get_life_text()` 里的 `self._refresh()` → 本用例红。
    """
    p = tmp_path / "银狼_life.json"
    desktop = LifeSimulator("银狼", path=p)
    assert desktop.get_life_text() == "", "前提：还没有任何生活"

    qq = LifeSimulator("银狼", path=p)
    qq.apply("刚在楼下便利店买了个饭团", "买吃的",
             now=datetime(2026, 10, 21, 12, 0, 0))

    text = desktop.get_life_text()
    assert "饭团" in text, "桌面端没看到 QQ 侧刚过的那段生活"


def test_gs2_second_instance_does_not_clobber_first(tmp_path):
    """G-S2：两边先后各过一段生活，两条都不能丢。

    这是整批里最险的一条：`apply()` 是"读旧 + 追加 + 整份覆盖"。QQ 侧写完、
    桌面端那份缓存还停在旧内容，直接追加就会把 QQ 侧那条**覆盖掉**（不是看不到，
    是真的没了）。变异方式：删掉 `apply()` 里的 `self._refresh()` → 本用例红。
    """
    p = tmp_path / "银狼_life.json"
    desktop = LifeSimulator("银狼", path=p)
    qq = LifeSimulator("银狼", path=p)

    qq.apply("刚打完一局排位，手感正好", "打排位",
             now=datetime(2026, 10, 21, 14, 0, 0))
    desktop.apply("在窗边发呆，看楼下的人来来往往", "发呆",
                  now=datetime(2026, 10, 21, 16, 0, 0))

    recent = json.loads(p.read_text(encoding="utf-8"))["recent"]
    assert len(recent) == 2, f"有一条被覆盖掉了（只剩 {recent}）"
    assert any("排位" in r for r in recent), "QQ 侧那条被桌面端盖掉了"
    assert any("发呆" in r for r in recent)


def test_gs3_cooldown_is_shared_across_instances(tmp_path):
    """G-S3：4 小时冷却跨实例生效，别两边各跑一次。

    变异方式：删掉 `should_run()` 里的 `self._refresh()` → 本用例红
    （桌面端那份缓存还停在 last_sim=None，于是判成"首跑，该模拟"）。
    """
    p = tmp_path / "银狼_life.json"
    desktop = LifeSimulator("银狼", path=p)   # 先起：构造期读到的是空文件
    assert desktop.should_run(), "前提：首跑必触发"

    qq = LifeSimulator("银狼", path=p)
    qq.apply("刚吃完午饭", "吃饭", now=datetime(2026, 10, 21, 12, 0, 0))

    assert not desktop.should_run(now=datetime(2026, 10, 21, 13, 0, 0)), \
        "QQ 侧刚模拟过，桌面端一小时内不该再跑一次"


def test_gs4_life_text_still_empty_when_no_file(tmp_path):
    """G-S4：没有文件时 `get_life_text()` 必须仍是 `""`。

    `PromptBuilder.build()` 对 life_text 是 `if life_text:` 判空，返回 None
    或 "None" 之类都会让"零预算"变成"每轮多一段"。变异方式：`_refresh` 里
    把 `if sig != self._file_sig` 改成恒重读 → 不红（这条是防回归的护栏，
    守的是空文件路径没被顺手改坏）。
    """
    p = tmp_path / "银狼_life.json"
    sim = LifeSimulator("银狼", path=p)
    assert sim.get_life_text() == ""
    assert sim.data == {"schema": 2, "recent": [], "last_activity": None,
                        "last_sim": None, "events": []}


# ── 认知块 ──

def test_gs5_two_instances_see_the_same_blocks(tmp_path):
    """G-S5：QQ 侧维护了认知，桌面端那个没被重建的对象要读到。

    变异方式：删掉 `get_blocks_text()` 里的 `self._refresh()` → 本用例红。
    """
    p = tmp_path / "银狼_core_blocks.json"
    desktop = CoreMemoryBlocks("银狼", path=p)
    assert "芒果" not in desktop.get_blocks_text(), "前提：还没有任何认知"

    qq = CoreMemoryBlocks("银狼", path=p)
    qq.apply_and_save([{"op": "append", "block": "human",
                        "text": "他对芒果过敏"}])

    assert "芒果" in desktop.get_blocks_text(), "桌面端没看到 QQ 侧刚维护的认知"


def test_gs6_second_instance_does_not_clobber_first(tmp_path):
    """G-S6：两边先后各维护一条认知，两条都要在。

    `apply_and_save()` 同样是"读旧 + 应用 ops + 整份覆盖"，不先刷新就会把
    对方刚写的那行整份盖掉。变异方式：删掉 `apply_and_save()` 里的
    `self._refresh()` → 本用例红。
    """
    p = tmp_path / "银狼_core_blocks.json"
    desktop = CoreMemoryBlocks("银狼", path=p)
    qq = CoreMemoryBlocks("银狼", path=p)

    qq.apply_and_save([{"op": "append", "block": "human", "text": "他对芒果过敏"}])
    desktop.apply_and_save([{"op": "append", "block": "self",
                             "text": "他累的时候不太爱说话"}])

    blocks = json.loads(p.read_text(encoding="utf-8"))["blocks"]
    assert blocks["human"] == ["他对芒果过敏"], "QQ 侧那条被桌面端盖掉了"
    assert blocks["self"] == ["他累的时候不太爱说话"]
