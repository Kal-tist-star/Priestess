"""B2.3 自我形象同步 —— 本地 → QQ（单向），NapCat action 直连。

同步三类：头像 / 签名 / 在线状态。**不做反向覆盖**：QQ 侧被主人手动改过，
本地不动，只记一条 ``drift``（spec §6）。同步方向永远是从 ``{persona}_self.json``
出发 —— 它是"她长什么样"的唯一真相，QQ 只是投影。

为什么是快照比对，而不是在 ``PersonaSelf.set_*`` 里埋回调
---------------------------------------------------------
``PersonaSelf`` 的写入方不止一个（她自己换、主人手动、以后还可能从生活时钟
推），每加一个写入方就要求它记得调"同步"，漏一处就是静默不推。而"头像没同步"
这种故障不会报错，只会让人觉得"QQ 上的她还是三天前那个样子"。
快照比对是：每 30 秒读一次本地状态文件，与上次推成功的快照比字段。多花一次
文件读，换掉一整类"忘了调"。它天然可重入 —— 断线期间什么都没变，重连后
``pending()`` 自然为空。

头像为什么还要过尺寸闸门
------------------------
``AvatarGate.check_size`` 不调视觉模型、纯本地，但真的有用：160px 的图推到
QQ 会被裁成糊的，而她自己看不出"糊"。尺寸不够就不推，等她换到够大的图。
这是 B2.3 里唯一消费 ``avatar_gate`` 的地方 —— **换头像**这件事本身归
``AvatarGate.approve``（频率 + 尺寸 + 像不像她），同步层只管"把已经定下来的
样子送出去"，所以这里只查尺寸，不查频率、不查身份。

断线语义
--------
``bridge.connections == 0`` 时一次 action 都不发，返回 ``not_connected``。
快照不推进，下次连上继续。失败项也不推进 —— 重试的代价只是一次 action，
而"以为推成功了"的代价是永远不一致。
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.path_utils import data_root
from .avatar_gate import AvatarGate
from .persona_self import PersonaSelf

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
SYNC_INTERVAL_S = 30.0

ACTION_AVATAR = "set_qq_avatar"
# NapCat 4.18 没有 set_long_nick（实测回「不支持的Api set_long_nick」），
# 签名只能走 set_qq_profile 的 personal_note 字段。
ACTION_LONGNICK = "set_qq_profile"
ACTION_STATUS = "set_online_status"

# 本地 kind（PersonaSelf.set_status 的语义）↔ NapCat 的数值码。
# 码表来自 NapCat Extended Actions：10 在线 / 30 离开 / 40 隐身 / 50 忙碌 / 70 勿扰。
STATUS_CODES = {"online": 10, "away": 30, "busy": 50, "dnd": 70, "invisible": 40}
CODE_STATUS = {code: name for name, code in STATUS_CODES.items()}


def qq_status_kind(data: Any) -> str:
    """把 ``get_user_status`` 的返回值读成本地 kind；读不出返回空串。

    NapCat 的响应形状不唯一（``{"status": 10}``、直接给数字、``{"online": true}``
    都见过），所以这里只认能确认的两种，其余一律当"读不到"——猜错的代价是
    一条假 drift，比不报更糟。
    """
    raw: Any = None
    if isinstance(data, (int, str)):
        raw = data
    elif isinstance(data, dict):
        raw = data.get("status")
        if raw is None and isinstance(data.get("ext_status"), int):
            raw = data.get("status")
    try:
        code = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    return CODE_STATUS.get(code, "")


class QqProfileSync:
    """把本地自我形象推到 QQ，并把 QQ 侧的偏离记成 drift。

    Args:
        bridge: 有 ``connections`` 与 ``async call_action(action, params)`` 的桥
        store: 她的 ``PersonaSelf``
        state_path: 快照落盘路径；默认 ``data/memories/{persona}_qq_profile.json``
        gate: 尺寸闸门；测试可注入
    """

    def __init__(self, bridge, store: PersonaSelf, *,
                 state_path: Optional[str] = None,
                 gate: Optional[AvatarGate] = None):
        self._bridge = bridge
        self._store = store
        self._path = Path(state_path) if state_path else (
            data_root() / "memories" / f"{store.persona}_qq_profile.json")
        self._gate = gate or AvatarGate(store)

    # ── 快照 ──────────────────────────────────────────────────

    def load_state(self) -> Dict[str, Any]:
        data = load_json_or(self._path, {}) or {}
        return data if isinstance(data, dict) else {}

    def _save_state(self, **patch: Any) -> None:
        state = self.load_state()
        state.update(patch)
        state["schema_version"] = SCHEMA_VERSION
        state["persona"] = self._store.persona
        save_json_atomic(self._path, state)

    def _snapshot(self) -> Dict[str, str]:
        avatar = self._store.avatar
        return {
            "avatar": str(avatar.get("current") or ""),
            "avatar_since": str(avatar.get("since") or ""),
            "longnick": str(self._store.longnick or ""),
            "status": str((self._store.status or {}).get("kind") or ""),
        }

    def pending(self) -> List[str]:
        """本地与上次成功快照不一致的项（按 avatar → longnick → status）。"""
        state = self.load_state()
        now = self._snapshot()
        kinds: List[str] = []
        if now["avatar"] and (now["avatar"], now["avatar_since"]) != (
                state.get("avatar"), state.get("avatar_since")):
            kinds.append("avatar")
        if now["longnick"] and now["longnick"] != state.get("longnick"):
            kinds.append("longnick")
        if now["status"] and now["status"] != state.get("status"):
            kinds.append("status")
        return kinds

    # ── 同步 ──────────────────────────────────────────────────

    async def sync_once(self) -> Dict[str, Any]:
        """推一次本地改动。返回 ``{"ok", "pushed", "skipped", "errors"}``。

        每一项独立成败：头像推失败不该连累签名，反之亦然。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected",
                    "pushed": [], "skipped": {}, "errors": {}}

        kinds = self.pending()
        if not kinds:
            return {"ok": True, "pushed": [], "skipped": {}, "errors": {}}

        snap = self._snapshot()
        pushed: List[str] = []
        skipped: Dict[str, str] = {}
        errors: Dict[str, str] = {}

        for kind in kinds:
            try:
                verdict = await self._push_one(kind, snap)
            except Exception as exc:  # noqa: BLE001 - 单项失败转成 errors，不中断
                errors[kind] = str(exc)
                logger.warning("QQ 形象同步失败（%s）: %s", kind, exc)
                continue
            if verdict.get("ok"):
                pushed.append(kind)
                self._advance(kind, snap)
            else:
                skipped[kind] = str(verdict.get("reason") or "未通过")
                logger.info("QQ 形象同步跳过（%s）: %s", kind, skipped[kind])

        return {"ok": not errors, "pushed": pushed,
                "skipped": skipped, "errors": errors}

    async def _push_one(self, kind: str, snap: Dict[str, str]) -> Dict[str, Any]:
        if kind == "avatar":
            return await self._push_avatar(snap["avatar"])
        if kind == "longnick":
            # NapCat 的 set_qq_profile 把 nickname 列为必填（少传回
            # "Schema compilation error: Expected required property"），
            # 所以先读当前昵称原样带回去，只动 personal_note。
            nick = ""
            try:
                info = await self._bridge.call_action("get_login_info", {})
                if isinstance(info, dict):
                    nick = str(info.get("nickname") or "")
            except Exception:  # noqa: BLE001 - 读不到就当没有，不阻断推送
                nick = ""
            params: Dict[str, Any] = {"personal_note": snap["longnick"]}
            if nick:
                params["nickname"] = nick
            await self._bridge.call_action(ACTION_LONGNICK, params)
            return {"ok": True}
        if kind == "status":
            code = STATUS_CODES.get(snap["status"])
            if code is None:
                return {"ok": False, "reason": f"未知在线状态: {snap['status']}"}
            await self._bridge.call_action(ACTION_STATUS, {
                "status": code, "ext_status": 0, "battery_status": 100,
            })
            return {"ok": True}
        return {"ok": False, "reason": f"未知同步项: {kind}"}

    async def _push_avatar(self, raw_path: str) -> Dict[str, Any]:
        path = Path(raw_path)
        if not path.is_absolute():
            # 相对路径按项目根解析（assets/avatars/... 是随包素材）
            path = Path(__file__).resolve().parents[2] / path
        verdict = self._gate.check_size(str(path))
        if not verdict.get("ok"):
            return verdict
        await self._bridge.call_action(ACTION_AVATAR, {"file": str(path)})
        return {"ok": True}

    def _advance(self, kind: str, snap: Dict[str, str]) -> None:
        """只推进成功的那一项 —— 失败项留在 pending 里等下次。"""
        patch: Dict[str, Any] = {
            "synced_at": datetime.now().isoformat(timespec="seconds"),
        }
        if kind == "avatar":
            patch["avatar"] = snap["avatar"]
            patch["avatar_since"] = snap["avatar_since"]
        elif kind == "longnick":
            patch["longnick"] = snap["longnick"]
        elif kind == "status":
            patch["status"] = snap["status"]
        self._save_state(**patch)

    # ── 反向读：只记 drift，不改本地 ──────────────────────────

    async def pull(self) -> Dict[str, Any]:
        """读 QQ 侧在线状态，与本地不一致时记一条 ``drift``。

        **不反向覆盖本地**：主人在 QQ 上手动改过的东西只记账，本地仍是真相。
        读不到（接口不支持 / 未连接）时静默返回，不写 drift —— 猜错比不报更糟。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected"}
        settings = getattr(self._bridge, "settings", None)
        uin = str(getattr(settings, "self_uin", "") or "")
        if not uin:
            return {"ok": False, "reason": "no_self_uin"}
        try:
            data = await self._bridge.call_action("get_user_status",
                                                  {"user_id": uin})
        except Exception as exc:  # noqa: BLE001 - 接口不存在是常态，不告警
            logger.debug("get_user_status 不可用（%s）", exc)
            return {"ok": False, "reason": "unsupported"}
        qq_kind = qq_status_kind(data)
        local_kind = str((self._store.status or {}).get("kind") or "")
        if not qq_kind or not local_kind or qq_kind == local_kind:
            return {"ok": True, "qq_status": qq_kind,
                    "local_status": local_kind, "drift": False}
        drift = {
            "qq_status": qq_kind,
            "local_status": local_kind,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self._save_state(drift=drift)
        logger.info("QQ 侧在线状态与本地不一致（drift，不反向覆盖）: qq=%s local=%s",
                    qq_kind, local_kind)
        return {"ok": True, "qq_status": qq_kind,
                "local_status": local_kind, "drift": True}
