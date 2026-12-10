"""handle 层长跑压测：300 条连续入站消息，看状态会不会长歪、outbox 会不会爆。

与 `scripts/group_soak.py` 的分工：

· `group_soak.py` 压**判定**——直接调 `_group_allowed`，几百轮毫秒级，验的是
  「该不该开口」的五道闸；
· 本脚本压**流程**——走完整的 `handle`：合并缓冲、串行锁、stats 记账、投递；
  再用真 `StorageService` + `Outbox` 走 300 条出站全生命周期，验的是
  「跑一夜之后还剩多少内存/多少行、落盘会不会拖慢」。

用法：python scripts/handle_soak.py
退出码：0 = 全绿；1 = 有断言不通过（打印在哪一步）。
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.services.qq_responder import QqResponder  # noqa: E402
from src.services.qq_bridge import QqBridgeSettings  # noqa: E402

FAILS: list[str] = []


def check(cond: bool, msg: str) -> None:
    if cond:
        print(f"  ok   {msg}")
    else:
        print(f"  FAIL {msg}")
        FAILS.append(msg)


def make_payload(text: str, *, sender="阿离", sid="qq:10001",
                 group="qq:group:7", is_group=True,
                 at_self=False, at_others=False) -> dict:
    p = {
        "text": text,
        "sender_name": sender,
        "sender_id": sid,
        "is_group": is_group,
        "at_self": at_self,
        "at_others": at_others,
    }
    if is_group:
        p["group_id"] = group
    return p


# ── 替身：只在 handle 用到的那几个方法上兑现 ──────────────────────


class _FakeResp:
    def __init__(self, content: str):
        self.content = content
        self.metadata = {}


class _FakeSink:
    def __init__(self):
        self.submitted: list[tuple[str, str]] = []

    def submit_reply(self, target, text):
        self.submitted.append((str(target), text))
        return True

    def cancel_voice(self):
        pass

    def take_voice_text(self):
        return None

    def submit_voice(self, *a, **k):
        return False


class _FakeCM:
    """handle 只需要五个入口：sink / 切会话 / 记发言人 / 落库 / 生成。"""

    def __init__(self, reply="嗯。"):
        self.sink = _FakeSink()
        self.reply = reply
        self.users = 0
        self.switches = 0

    def get_qq_reply_sink(self, persona):
        return self.sink

    def switch_persona(self, persona, contact_id=None):
        self.switches += 1

    def set_current_contact(self, contact_id, speaker=None):
        pass

    def add_user_message(self, text, **kw):
        self.users += 1

    async def get_ai_response(self):
        await asyncio.sleep(0)
        return _FakeResp(self.reply)


def soak_handle(n: int = 300) -> None:
    print(f"\n== A. handle 长跑 {n} 条 ==")
    settings = QqBridgeSettings(
        enabled=True, token="t", persona="银狼", self_uin="1", owner_uin="2",
        group_autonomy=True, group_min_interval_s=0, group_ambient_rate=1.0,
        merge_window_s=0.0,          # 关合并：否则 300 条要排 900 秒的队
    )
    cm = _FakeCM()
    resp = QqResponder(settings=settings, chat_manager=cm)

    groups = ["qq:group:7", "qq:group:8"]
    people = [("阿离", "qq:10001"), ("小满", "qq:10002"),
              ("老陈", "qq:10003"), ("阿青", "qq:10004")]
    plan: list[tuple[dict, str]] = []
    for i in range(n):
        who, sid = people[i % len(people)]
        if i % 5 == 4:                       # 每 5 条来一次私聊
            plan.append((make_payload(f"私聊第{i}条", sender=who, sid=sid,
                                      is_group=False), f"qq:{sid.split(':')[1]}"))
            continue
        gid = groups[i % 2]
        kind = i % 10
        if kind == 3:                        # 被 @
            p = make_payload(f"@{who} 在吗{i}", sender=who, sid=sid,
                             group=gid, at_self=True)
        elif kind == 5:                      # @ 别人
            p = make_payload(f"@{who} 你说呢{i}", sender=who, sid=sid,
                             group=gid, at_others=True)
        elif kind == 8:                      # 连续三条同一个人
            p = make_payload(f"刷屏{i}", sender="小满", sid="qq:10002", group=gid)
        else:
            p = make_payload(f"第{i}条随口说点什么", sender=who, sid=sid, group=gid)
        plan.append((p, gid))

    t0 = time.time()
    for p, cid in plan:
        asyncio.run(resp.handle(p, cid))
    dt = time.time() - t0

    st = dict(resp.stats)
    print(f"  耗时 {dt:.2f}s（{dt / n * 1000:.1f} ms/条）  stats={st}")

    answered = st["incoming"] - st["skipped"] - st["empty"] - st["errors"] - st["group_cooled"]
    check(st["incoming"] == n, f"incoming == {n}")
    check(st["errors"] == 0, "没有异常（errors == 0）")
    check(answered == st["replied"],
          f"记账自洽：接下的 {answered} 条 == replied {st['replied']}")
    # handle 本身**不该**投递：源码注释写明「回复由 get_ai_response 内部的
    # _route_reply_outbound 投进 outbox，这里再 submit 一次等于一条消息审两遍」。
    # 替身 cm 不投，正好把这条设计钉住。
    check(len(cm.sink.submitted) == 0,
          "handle 不重复投递（投递在 get_ai_response 内部）")
    check(len(resp._pending) == 0, f"合并缓冲不残留（_pending={len(resp._pending)}）")
    tails = {k: len(v) for k, v in resp._group_tail.items()}
    check(all(v <= 3 for v in tails.values()), f"每群发言者尾巴 ≤3：{tails}")
    names = {k: len(v) for k, v in resp._group_names.items()}
    check(all(v <= 40 for v in names.values()), f"每群名单 ≤40：{names}")
    check(set(resp._group_last) <= set(groups), f"只记了真开口过的群：{sorted(resp._group_last)}")


def soak_outbox(n: int = 300) -> None:
    print(f"\n== B. outbox 全生命周期 {n} 条 ==")
    from src.services.outbox import Outbox, STATUS_PENDING, STATUS_SENT
    from src.services.storage_service import StorageService

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        db = str(Path(d) / "chats.db")
        storage = StorageService(db_path=db)
        box = Outbox(storage)

        t0 = time.time()
        ids = []
        for i in range(n):
            ids.append(box.submit(f"qq:{10000 + i % 10}", "text",
                                  {"text": f"第{i}条回复"}))
        t_submit = time.time() - t0
        check(box.count(STATUS_PENDING) == n, f"入库 {n} 条 pending")

        t0 = time.time()
        # pending 必须先由主人 approve 才能被 claim —— 这就是 L0 门禁本身，
        # 不是脚本额外加的仪式。
        for oid in ids:
            box.approve(oid, "owner")
        sent = 0
        while True:
            item = box.claim_next(accept=lambda cid, pay: True)   # accept 是 (contact_id, payload) 两参
            if item is None:
                break
            box.mark_sent(item["id"])
            sent += 1
        t_drain = time.time() - t0

        check(sent == n, f"逐条审批并发出 {sent}/{n}")
        check(box.count(STATUS_PENDING) == 0, "队列排空")
        check(box.count(STATUS_SENT) == n, f"sent 计数 {n}")

        # 消费完再入库一批新消息 —— 真实运行里这就是"第二天早上"
        t0 = time.time()
        for i in range(50):
            box.submit(f"qq:{10000 + i % 10}", "text", {"text": f"新{i}"})
        t_again = time.time() - t0
        check(box.count(STATUS_PENDING) == 50, "旧记录不影响新入库")

        size_kb = os.path.getsize(db) / 1024
        print(f"  submit {n} 条 {t_submit:.2f}s（{t_submit / n * 1000:.2f} ms/条）")
        print(f"  claim+mark {n} 条 {t_drain:.2f}s（{t_drain / n * 1000:.2f} ms/条）")
        print(f"  再入 50 条 {t_again:.2f}s（{t_again / 50 * 1000:.2f} ms/条）")
        print(f"  chats.db {size_kb:.0f} KB（{size_kb * 1024 / (n + 50):.0f} B/条）")
        check(size_kb < 8 * 1024, f"库文件 {size_kb:.0f} KB 没失控（<8MB）")
        try:
            storage.close()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    print("handle / outbox 长跑压测")
    soak_handle(300)
    soak_outbox(300)
    print()
    if FAILS:
        print(f"❌ {len(FAILS)} 条不通过：")
        for f in FAILS:
            print(f"   - {f}")
        return 1
    print("✅ 全绿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
