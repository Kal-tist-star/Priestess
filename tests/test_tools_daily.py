# -*- coding: utf-8 -*-
"""过日子四件套门禁（2026-12-10）

这四件的危险不是崩溃，是**记错了还理直气壮**：

1. 账本把"花了 30"记成收入 —— 月底一算倒赚。
2. 生日 `02-29` 在非闰年被跳过 —— 四年才响一次等于没记。
3. 签到重复点加数 —— 连续天数从此不可信。
4. 两个角色的账本串味 —— 换个角色聊天看见别人的账。

另外钉住一条产品边界：**备忘不等于提醒**。memo 只写字，不排闹钟；
到点叫她的是 remind_me_at。两者混了就会"记了但没人叫"。
"""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from src.services.life_store import LifeStore
from src.tools import builtin_daily as D
from src.tools.spec import ToolContext, build_registry

DAILY = ("memo", "ledger", "birthday", "signin")


def _run(coro):
    return asyncio.run(coro)


def _ctx(tmp_path, persona: str = "普瑞赛斯",
         cid: str = "qq:group:1001:2002") -> ToolContext:
    return ToolContext(contact_id=cid, is_group=True, persona_name=persona,
                       extras={"life_root": tmp_path})


def _call(tool: str, ctx: ToolContext, **args):
    reg = build_registry()
    spec = reg.get(tool)
    assert spec is not None, tool
    return _run(spec.handler(args, ctx))


# ── 注册与描述 ──────────────────────────────────────────────────────────


def test_all_registered():
    reg = build_registry()
    for name in DAILY:
        assert reg.get(name) is not None, name


def test_descriptions_say_when_to_use():
    reg = build_registry()
    for name in DAILY:
        spec = reg.get(name)
        assert spec.description, name
        assert "用" in spec.description, f"{name} 没说什么时候用它"


def test_memo_points_at_reminder_instead_of_doing_both():
    """备忘不许偷偷兼做提醒，也不许和 remember_about_me 抢活。"""
    desc = build_registry().get("memo").description
    assert "remind_me_at" in desc
    assert "remember_about_me" in desc


# ── 备忘 ────────────────────────────────────────────────────────────────


def test_memo_add_list_done(tmp_path):
    ctx = _ctx(tmp_path)
    r = _call("memo", ctx, action="add", text="买牛奶", due="2026-12-15")
    assert r.ok
    assert "买牛奶" in r.text

    r = _call("memo", ctx, action="list")
    assert "买牛奶" in r.text
    assert "2026-12-15" in r.text

    r = _call("memo", ctx, action="done", id="n1")
    assert r.ok
    assert "划掉" in r.text

    r = _call("memo", ctx, action="list")
    assert "买牛奶" not in r.text.split("已经做完")[0]
    assert "做完 1 条" in r.text


def test_memo_short_date_gets_current_year(tmp_path):
    ctx = _ctx(tmp_path)
    _call("memo", ctx, action="add", text="交房租", due="01-05")
    notes = LifeStore("普瑞赛斯", tmp_path).load()["notes"]
    assert notes[0]["due"].startswith(str(date.today().year))


def test_memo_rejects_unparsable_date_rather_than_guessing(tmp_path):
    r = _call("memo", _ctx(tmp_path), action="add", text="体检", due="下周三")
    assert not r.ok
    assert "日期" in r.text


def test_memo_empty_text_rejected(tmp_path):
    assert not _call("memo", _ctx(tmp_path), action="add", text="  ").ok


def test_memo_unknown_id_says_so(tmp_path):
    r = _call("memo", _ctx(tmp_path), action="done", id="n99")
    assert not r.ok


def test_memo_isolation_between_personas(tmp_path):
    _call("memo", _ctx(tmp_path, "普瑞赛斯"), action="add", text="她的秘密事项")
    other = _call("memo", _ctx(tmp_path, "银狼"), action="list")
    assert "她的秘密事项" not in other.text


# ── 账本 ────────────────────────────────────────────────────────────────


def test_ledger_expense_is_not_income(tmp_path):
    ctx = _ctx(tmp_path)
    _call("ledger", ctx, action="add", amount=35, category="吃饭")
    s = LifeStore("普瑞赛斯", tmp_path).ledger_summary()
    assert s["expense"] == 35
    assert s["income"] == 0


def test_ledger_income_kind(tmp_path):
    ctx = _ctx(tmp_path)
    _call("ledger", ctx, action="add", amount=8000, kind="income", category="工资")
    _call("ledger", ctx, action="add", amount=20, category="打车")
    s = LifeStore("普瑞赛斯", tmp_path).ledger_summary()
    assert s["income"] == 8000
    assert s["expense"] == 20


def test_ledger_rejects_zero_and_negative(tmp_path):
    ctx = _ctx(tmp_path)
    for bad in (0, -5):
        r = _call("ledger", ctx, action="add", amount=bad)
        assert not r.ok, bad


def test_ledger_rejects_absurd_amount(tmp_path):
    assert not _call("ledger", _ctx(tmp_path), action="add", amount=99_999_999).ok


def test_ledger_summary_today_matches_added_items(tmp_path):
    ctx = _ctx(tmp_path)
    _call("ledger", ctx, action="add", amount=12.5, category="早饭")
    _call("ledger", ctx, action="add", amount=7.5, category="地铁")
    r = _call("ledger", ctx, action="summary", period="today")
    assert r.ok
    assert "20.00" in r.text
    assert "早饭" in r.text


def test_ledger_deleted_item_leaves_summary(tmp_path):
    ctx = _ctx(tmp_path)
    _call("ledger", ctx, action="add", amount=100, category="鞋")
    _call("ledger", ctx, action="del", id="l1")
    s = LifeStore("普瑞赛斯", tmp_path).ledger_summary()
    assert s["count"] == 0


def test_ledger_summary_splits_by_period(tmp_path):
    store = LifeStore("普瑞赛斯", tmp_path)
    store.add("ledger", {"amount": 10.0, "kind": "expense", "category": "a",
                         "date": "2026-11-03"}, "l")
    store.add("ledger", {"amount": 20.0, "kind": "expense", "category": "b",
                         "date": "2026-12-03"}, "l")
    assert store.ledger_summary("2026-12")["expense"] == 20.0
    assert store.ledger_summary()["expense"] == 30.0


# ── 生日 ────────────────────────────────────────────────────────────────


def test_birthday_stores_month_day_only(tmp_path):
    ctx = _ctx(tmp_path)
    r = _call("birthday", ctx, action="add", name="小美", date="1998-3-5")
    assert r.ok
    rows = LifeStore("普瑞赛斯", tmp_path).load()["birthdays"]
    assert rows[0]["date"] == "03-05"


def test_birthday_upcoming_sorted_by_days_left(tmp_path):
    store = LifeStore("普瑞赛斯", tmp_path)
    store.add("birthdays", {"name": "近", "date": "12-12"}, "b")
    store.add("birthdays", {"name": "远", "date": "12-20"}, "b")
    rows = store.upcoming_birthdays(30, today=date(2026, 12, 10))
    assert [r["name"] for r in rows] == ["近", "远"]
    assert rows[0]["in_days"] == 2


def test_birthday_feb29_lands_on_feb28_in_common_year():
    """四年一次的日子在非闰年必须出现 —— 否则等于没记。"""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.add("birthdays", {"name": "闰日", "date": "02-29"}, "b")
        rows = store.upcoming_birthdays(30, today=date(2026, 2, 20))
        assert rows, "非闰年 02-29 被跳过了"
        assert rows[0]["in_days"] == 8      # 2026-02-28


def test_birthday_feb29_kept_on_real_leap_day():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.add("birthdays", {"name": "闰日", "date": "02-29"}, "b")
        rows = store.upcoming_birthdays(30, today=date(2028, 2, 20))
        assert rows[0]["in_days"] == 9      # 2028-02-29


def test_birthday_crosses_new_year():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.add("birthdays", {"name": "元旦", "date": "01-01"}, "b")
        rows = store.upcoming_birthdays(10, today=date(2026, 12, 28))
        assert rows and rows[0]["in_days"] == 4     # 跨到 2027-01-01


def test_birthday_bad_date_rejected(tmp_path):
    assert not _call("birthday", _ctx(tmp_path), action="add",
                     name="谁", date="三月十五").ok


def test_birthday_today_is_zero_days(tmp_path):
    today = date.today()
    store = LifeStore("普瑞赛斯", tmp_path)
    store.add("birthdays", {"name": "就是今天",
                            "date": today.strftime("%m-%d")}, "b")
    rows = store.upcoming_birthdays(7, today=today)
    assert rows[0]["in_days"] == 0
    r = _call("birthday", _ctx(tmp_path), action="upcoming")
    assert "就是今天" in r.text


# ── 签到 ────────────────────────────────────────────────────────────────


def test_signin_first_time(tmp_path):
    r = _call("signin", _ctx(tmp_path))
    assert r.ok
    assert "第 1 天" in r.text


def test_signin_twice_same_day_does_not_add(tmp_path):
    ctx = _ctx(tmp_path)
    _call("signin", ctx)
    r = _call("signin", ctx)
    assert "已经签过" in r.text
    ck = LifeStore("普瑞赛斯", tmp_path).load()["checkin"]
    assert ck["streak"] == 1
    assert ck["total"] == 1


def test_signin_streak_increments_on_consecutive_days():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.checkin(date(2026, 12, 8))
        store.checkin(date(2026, 12, 9))
        info = store.checkin(date(2026, 12, 10))
        assert info["streak"] == 3
        assert info["total"] == 3


def test_signin_streak_resets_after_a_gap():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.checkin(date(2026, 12, 1))
        store.checkin(date(2026, 12, 2))
        info = store.checkin(date(2026, 12, 10))
        assert info["streak"] == 1
        assert info["total"] == 3


def test_checkin_history_is_capped():
    import tempfile
    from src.services.life_store import CHECKIN_KEEP
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.save({"schema": 1, "notes": [], "ledger": [], "birthdays": [],
                    "checkin": {"last": "", "streak": 0, "total": 0,
                                "days": [f"d{i}" for i in range(CHECKIN_KEEP + 50)]}})
        store.checkin(date(2026, 12, 10))
        assert len(store.load()["checkin"]["days"]) == CHECKIN_KEEP


# ── 存储健壮性 ──────────────────────────────────────────────────────────


def test_corrupt_file_does_not_explode(tmp_path):
    store = LifeStore("普瑞赛斯", tmp_path)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{ 这不是 json", encoding="utf-8")
    assert store.load()["notes"] == []
    # 还能继续写，不会因为一次坏读从此打不开
    store.add("notes", {"text": "还能记"}, "n")
    assert LifeStore("普瑞赛斯", tmp_path).load()["notes"][0]["text"] == "还能记"


def test_persona_name_cannot_escape_directory(tmp_path):
    store = LifeStore("../../../etc/passwd", tmp_path)
    assert ".." not in store.path.name
    assert store.path.parent == tmp_path


def test_store_caps_items():
    import tempfile
    from src.services.life_store import MAX_ITEMS
    with tempfile.TemporaryDirectory() as tmp:
        store = LifeStore("普瑞赛斯", tmp)
        store.save({"schema": 1, "ledger": [], "birthdays": [],
                    "notes": [{"id": f"n{i}"} for i in range(MAX_ITEMS)],
                    "checkin": {"last": "", "streak": 0, "total": 0, "days": []}})
        with pytest.raises(ValueError):
            store.add("notes", {"text": "满"}, "n")
