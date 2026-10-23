"""L2（只对 QQ 好友全自动）用的好友名单缓存。

L2 和 L1 的区别不在"放行条件"而在"名单从哪来"：L1 是用户在
`qq_bridge.l1_allow` 里手填的号码，L2 用 NapCat 里真实的好友列表。
所以 `QqBridge` 连上后拉一次 `get_friend_list` 写进这里，`QqReplySink`
在提交回复那一刻只读。

**拉不到 = 不生效**：`fetched()` 为 False 时 `is_friend()` 恒 False，
所有私聊回到人工审核。宁可多审一条，也不要把陌生人当好友放出去 ——
这正是 L2 与"无脑全自动"的区别，也是它敢开在真实 QQ 号上的原因。
"""

from __future__ import annotations

import threading
from typing import Iterable

_LOCK = threading.Lock()
_FRIENDS: frozenset = frozenset()
_FETCHED = False


def set_friends(uins: Iterable) -> None:
    """覆盖好友名单。`uins` 可能是数字也可能是字符串，统一存成字符串。"""
    global _FRIENDS, _FETCHED
    cleaned = frozenset(
        str(u).strip() for u in (uins or ()) if str(u).strip())
    with _LOCK:
        _FRIENDS = cleaned
        _FETCHED = True


def clear() -> None:
    """忘掉名单（断线/换号时调用）。之后 L2 退化为人工审核。"""
    global _FRIENDS, _FETCHED
    with _LOCK:
        _FRIENDS = frozenset()
        _FETCHED = False


def fetched() -> bool:
    with _LOCK:
        return _FETCHED


def is_friend(uin) -> bool:
    with _LOCK:
        return str(uin).strip() in _FRIENDS


def count() -> int:
    with _LOCK:
        return len(_FRIENDS)
