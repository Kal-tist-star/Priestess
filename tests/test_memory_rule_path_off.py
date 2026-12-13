# -*- coding: utf-8 -*-
"""S5′ 门禁：规则事实路已关 + 自动事实日配额 8 条（2026-12-10）

变异点：
  M1 把 record_exchange 里那句注释换回真实调用（恢复 _extract_facts）
     → 该函数已不存在，import 期就炸；若有人重新实现规则路，
     test_record_exchange_does_not_write_json_facts 会红。
  M2 删掉 save_facts 的配额分支 → test_daily_quota_caps_at_eight 红
  M3 配额只判断一次不递减 → test_daily_quota_caps_at_eight 仍绿（这是
     "批量 10 条"的盲区）→ 用 test_quota_counts_each_saved_fact 补上：
     写 8 条后第 9 条必须停，且 storage 收到 exactly 8 次。
"""
from src.services.fact_extractor import DAILY_FACT_QUOTA, save_facts
from src.services.memory_service import MemoryService


class FakeStorage:
    def __init__(self, used=0):
        self.saved = []
        self.used = used

    def count_memories_since(self, persona, since_iso, kind=None):
        return self.used

    def save_memory(self, **kw):
        self.saved.append(kw)
        return len(self.saved), True  # 与 1B 的 (memory_id, inserted) 契约一致


def _facts(n):
    return [{"fact": f"用户在测试第{i}条事实", "significance": 0.6}
            for i in range(n)]


def test_record_exchange_does_not_write_json_facts(tmp_path):
    ms = MemoryService()
    ms._dir = tmp_path
    ms._cache.clear()
    ms.record_exchange("测试角色", "我最近在玩银河城，很上头", "好玩吗")
    data = ms._load("测试角色")
    assert data["facts"] == [], "规则事实路又回来了 —— facts 段会被琐事淹没"
    assert data["total_exchanges"] == 1


def test_daily_quota_caps_at_eight():
    st = FakeStorage()
    saved = save_facts(st, "普瑞塞斯", _facts(10))
    assert len(saved) == DAILY_FACT_QUOTA == 8
    assert len(st.saved) == DAILY_FACT_QUOTA


def test_quota_counts_each_saved_fact():
    """配额必须逐条递减：一次给 10 条，第 9 条起不能落库。"""
    st = FakeStorage()
    save_facts(st, "普瑞塞斯", _facts(10))
    assert len(st.saved) == 8
    assert all("第8条" not in kw["user_msg"] and "第9条" not in kw["user_msg"]
               for kw in st.saved)


def test_daily_quota_exhausted_writes_nothing():
    st = FakeStorage(used=DAILY_FACT_QUOTA)
    saved = save_facts(st, "普瑞塞斯", _facts(3))
    assert saved == []
    assert st.saved == []


def test_clean_facts_is_idempotent(tmp_path, monkeypatch, capsys):
    """Q8 存量清洗必须幂等：已标 tone_only 的条目再跑一遍不能再计数。

    2026-12-11 `--apply` 之后立刻 dry-run，仍打印「tone 8 / keep 45」——
    看上去像没写进去。根因是 classify 不看 `tone_only`，每条都重新判一次。
    """
    import json
    import sys

    import scripts.clean_facts as cf

    mem = tmp_path / "memories"
    mem.mkdir()
    payload = {"facts": [
        {"text": "外面在下雨，我伞忘在公司了", "count": 1, "tone_only": True},
        {"text": "我在学吉他", "count": 3},
    ]}
    (mem / "普瑞塞斯.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    before = (mem / "普瑞塞斯.json").read_text(encoding="utf-8")

    monkeypatch.setattr(cf, "data_root", lambda: str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["clean_facts.py"])
    cf.main()
    out = capsys.readouterr().out

    assert "tone 0" in out and "keep 2" in out
    # dry-run 不写盘：文件逐字节不变，也不该留 .bak
    assert (mem / "普瑞塞斯.json").read_text(encoding="utf-8") == before
    assert not list(mem.glob("*.bak.*"))
