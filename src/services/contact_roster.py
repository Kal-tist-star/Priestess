"""入站消息 → 联系人建档（B1 §2.1 的**生产写入端**）

为什么需要它
------------
`contacts` 表、`ContactRegistry.upsert/touch` 从 B1 P0 起就在，但一直到
B2.2 收尾都**没有生产调用者** —— 全仓只有 `qq_review_panel.py:52` 建了个
实例用来读显示名。后果是三件已经交付的功能在真机上永远走空分支：

- **B1「跨联系人社交事实」**：`contact_view._list_acquaintances` 读
  `list_for_persona`，表里除 owner 行没有别人 → 系统提示里那段
  「你认识的人」从未出现过
- **L1 的 `trust_tier <= 1` 白名单**：`row.get("trust_tier")` 恒为 None，
  所有 QQ 私聊都落到陌生人分支 → 这一路是死码（L1 只剩显式名单能生效）
- **审核面板显示名**：`info.get("display_name") or contact` → 永远显示
  `qq:3901285918` 这种原始串

这条缺口与 B2.2 的 mface 是同一类：**门禁全绿，功能不生效**。所以本模块
把三条边界直接写成门禁（`tests/test_contact_roster.py`）。

三条边界（改坏任何一条，门禁必须变红）
--------------------------------------
1. **建档不提升权限**。本模块从头到尾不写 `trust_tier`，新行一律取
   `upsert` 的默认值 2（陌生人）。陌生人来一百条消息仍是 2；变成 1 只能
   来自配置白名单或未来的显式提升 —— **不能由"聊得多"推出**。
2. **不覆盖已有的名字**。档案已存在时只 `touch`，`display_name` 一个
   字节都不动。主人手动改过的称呼不能被下一次 QQ 昵称刷掉。
3. **群消息给说话的人建档，不给群建档**。spec §4.3：tier 取 sender 的，
   所以档案也归 sender；否则"某某群"会变成通讯录里的一个人。

不做什么
--------
- 不调网络。昵称来自 OneBot message 事件自带的 `sender.nickname` /
  `sender.card`（`qq_bridge.normalize_event` 收进 `sender_name`），
  因此**不需要** `get_stranger_info` 这类额外 action。
- 不删人、不改关系、不写印象。建档只管"见过"。
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from .contact_registry import TIER_OWNER

#: 新建档案时的 `met_via`
MET_DIRECT = "direct"


def met_via_for(is_group: bool, group_id: str = "") -> str:
    """这个人是**在哪儿**第一次见到的（spec §2.1 的 met_via 取值）"""
    if is_group and str(group_id or "").strip():
        return f"group:{str(group_id).strip()}"
    return MET_DIRECT


def note_incoming(registry, *, persona_id: str, contact_id: str,
                  sender_id: str = "", sender_name: str = "",
                  group_id: str = "", is_group: bool = False,
                  trust_tier: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """给"这次说话的人"建档 + 计数。返回档案行；不该建档时返回 None。

    `registry` 是 `ContactRegistry` 实例（依赖注入：门禁用假库/真临时库都行）。

    返回 None 的两种正常情况：
    - **主人**：档案由 `ensure_owner` 懒建，`display_name` 是「你」，
      这条路一个字节都不能碰（G-11 主人路径逐字节不变）
    - 缺 persona / contact_id / sender（拼不出主键就不写，免得写出孤儿行）
    """
    if not persona_id or not contact_id:
        return None
    # 主人：config 里的 owner_uin 是唯一能让 tier=0 的来源（spec §4.1），
    # 这里只认这个结论，不从消息内容猜。
    if trust_tier == TIER_OWNER or str(contact_id).startswith("owner:"):
        return None

    who = str(sender_id or "") if is_group else str(contact_id)
    who = who.strip()
    if not who:
        return None

    name = str(sender_name or "").strip()
    existing = registry.get(who) or {}
    if existing:
        # 边界 2：只补空档，绝不覆盖。老行如果 display_name 是空的，
        # 这次拿到昵称才填 —— 填了之后同样不再改。
        if name and not str(existing.get("display_name") or "").strip():
            registry.upsert(who, display_name=name)
    else:
        # 边界 1：**不传 trust_tier** —— 新行落 upsert 的默认值 2（陌生人）。
        fields = {
            "persona_id": persona_id,
            "met_via": met_via_for(is_group, group_id),
        }
        if name:
            fields["display_name"] = name
        registry.upsert(who, **fields)

    registry.touch(who)
    return registry.get(who) or None
