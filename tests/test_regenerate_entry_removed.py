# -*- coding: utf-8 -*-
"""「重新生成」入口必须保持删除（2026-10-24 用户拍板）

历史：右键菜单里的「🔄 重新生成」从来没有实现过重新生成 ——
它的槽 `_regenerate_last()` 只有一行 `self.message_sent.emit("[重新生成上一条回复]")`，
下游把这句话当成**用户消息**落库并塞进 prompt。点一次 = 对 AI 说了一句
"[重新生成上一条回复]"，还污染了聊天记录。

用户先说过"没必要但并不做、代码也别删"，后来改口彻底丢掉（m02013）。
本门禁锁住"彻底丢掉"这个终态，防止哪天又被当成"未实现的好功能"加回来。
"""

import inspect

from src.gui import chat_view as cv


def _source():
    return inspect.getsource(cv)


# ── G1: 槽方法不得存在 ─────────────────────────────────────────────
def test_g1_regenerate_slot_is_gone():
    assert not hasattr(cv.ChatView, "_regenerate_last"), (
        "_regenerate_last 又回来了 —— 它只会 emit 一句字面量，不是真的重新生成"
    )


# ── G2: 菜单项不得存在 ─────────────────────────────────────────────
def test_g2_no_regenerate_menu_action():
    src = _source()
    assert 'addAction("🔄 重新生成")' not in src, "「重新生成」菜单项又挂回右键菜单了"


# ── G3: 那句会被当用户消息的字面量不得再出现在可执行代码里 ──────────
def test_g3_no_pseudo_user_message_emit():
    """`"[重新生成上一条回复]"` 不许再作为字符串字面量被 emit。

    注释里提到它是可以的（说明历史），但必须不在 `emit(` 的参数上。
    """
    src = _source()
    for line in src.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        assert 'emit("[重新生成上一条回复]")' not in stripped, (
            f"又在 emit 伪用户消息了: {stripped}"
        )
