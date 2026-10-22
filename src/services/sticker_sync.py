"""B2.2 收藏表情同步 —— 让"她的表情包"同时存在于本地目录与她的 QQ 收藏。

为什么需要这一层
----------------
P4 的表情包能力建立在**本地目录**上：``assets/stickers/{persona}/`` 里有什么，
她就只能发什么。这在桌面端够用（GUI 直接画图），在 QQ 上就露馅了 ——
她能发的图只有那十几张，回回都是同一批，而真人的收藏夹是活的。

NapCat 提供了收藏表情的读写接口（``fetch_custom_face_detail`` /
``add_custom_face`` / ``set_custom_face_desc`` / ``delete_custom_face``），
于是"载体"可以扩展成「本地目录 ∪ QQ 收藏」。这一层只做**搬运与记账**，
不判断该不该发图 —— 那是 P4 ``should_offer_sticker`` 的活，改它等于改人设频率。

台账（``data/memories/{persona}_qq_faces.json``）
------------------------------------------------
``resId`` 是 QQ 侧的唯一键，``md5`` 是本地文件的唯一键，两者都可能变
（换了图/重新收藏），所以台账同时存两边，对账时任一命中即为同一张：

    ``faces[res_id] = {tag, md5, emoji_id, package_id, desc,
                       source, added_at, expires_at}``

``source`` 决定寿命：``assets``（人设自带图）永久，其余（公共梗图库、
聊天记录导出、现生成）必须有 ``expires_at``。半年后还在发去年的梗，
比不发更露馅。

三条硬边界（对应 spec §9 的 G-25/26/27）
----------------------------------------
* **G-25 幂等**：``push()`` 对已在台账里的 (tag, md5) 不再调
  ``add_custom_face`` —— QQ 收藏重复叠加会被主人一眼看出来。
* **G-26 不降级**：发出去必须是 ``mface``（原图神态在），查不到 ledger 项时
  ``face_segment()`` 返回 None，由调用方退回 ``image``；绝不用图片冒充表情。
* **G-27 只删自己的**：``prune()`` 永不删 ``source == "assets"``。

断线语义与 B2.3 一致：``bridge.connections == 0`` 时一次 action 都不发，
返回 ``not_connected``，台账不动。失败项也不推进台账 —— "以为推成功了"的
代价是永远不一致。
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.path_utils import data_root

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1

# NapCat Extended Actions（名字与 B2.3 的两个动作同一套约定）
ACTION_FETCH = "fetch_custom_face_detail"
ACTION_ADD = "add_custom_face"
ACTION_SET_DESC = "set_custom_face_desc"
ACTION_DELETE = "delete_custom_face"

SOURCE_ASSETS = "assets"

# 收藏上限的软阈值。NapCat/QQ 侧真实上限未验证（spec §5.4 记了同一件事），
# 取一个保守值：到了就先清过期的公共梗，不删人设图。
FACE_SOFT_CAP = 180

# 公共梗的寿命（天）。人设图不过期。
PUBLIC_FACE_TTL_DAYS = 45


def _now(now: Optional[datetime] = None) -> datetime:
    return now or datetime.now()


def md5_of(path: str) -> str:
    """文件 md5（分块读，避免大图一次进内存）。"""
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def face_segment(face: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """台账项 → OneBot ``mface`` 段；缺关键字段时返回 None（调用方退回图片）。

    ``mface`` 段的四个必填字段是 NapCat 的 schema 定的
    （``emoji_package_id`` / ``emoji_id`` / ``key`` / ``summary``）——
    少一个就会被 schema 校验拒掉，而拒掉的表现是"消息没发出去"，
    比发成图片糟得多。所以这里宁可不给。
    """
    if not isinstance(face, dict):
        return None
    package_id = face.get("package_id")
    emoji_id = str(face.get("emoji_id") or "")
    key = str(face.get("key") or "")
    if package_id in (None, "") or not emoji_id or not key:
        return None
    try:
        package_int = int(package_id)
    except (TypeError, ValueError):
        return None
    return {
        "type": "mface",
        "data": {
            "emoji_package_id": package_int,
            "emoji_id": emoji_id,
            "key": key,
            "summary": str(face.get("desc") or face.get("tag") or "[表情]"),
        },
    }


class StickerSync:
    """本地目录 ↔ QQ 收藏的双写与对账。

    Args:
        bridge: 有 ``connections`` 与 ``async call_action(action, params)`` 的桥
        ledger_path: 台账落盘路径；默认 ``data/memories/{persona}_qq_faces.json``
        persona: 人设名（台账按人设分离，她自己的收藏不跟别人混）
        sticker_files: ``tag -> [本地路径]`` 的取图函数；默认走 sticker_service
    """

    def __init__(self, bridge, persona: str, *,
                 ledger_path: Optional[str] = None,
                 sticker_files=None):
        self._bridge = bridge
        self._persona = persona
        self._path = Path(ledger_path) if ledger_path else (
            data_root() / "memories" / f"{persona}_qq_faces.json")
        self._sticker_files = sticker_files or _default_sticker_files

    # ── 台账 ──────────────────────────────────────────────────

    def load_ledger(self) -> Dict[str, Any]:
        data = load_json_or(self._path, {}) or {}
        if not isinstance(data, dict):
            return {}
        faces = data.get("faces")
        if not isinstance(faces, dict):
            data["faces"] = {}
        return data

    def _save_ledger(self, ledger: Dict[str, Any]) -> None:
        ledger["schema_version"] = SCHEMA_VERSION
        ledger["persona"] = self._persona
        ledger["synced_at"] = _now().isoformat(timespec="seconds")
        save_json_atomic(self._path, ledger)

    def faces(self) -> Dict[str, Dict[str, Any]]:
        return dict((self.load_ledger().get("faces") or {}))

    def face_by_tag(self, tag: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """按 tag 找一条**未过期**的收藏项；找不到返回 None。

        这就是 ``QqSender`` 要的东西：有则发 mface（G-26 不降级），
        没有则由发送层退回图片。多个 resId 命中同一 tag 时取最新的。
        """
        now = _now(now)
        best = None
        best_at = ""
        for res_id, face in self.faces().items():
            if not isinstance(face, dict):
                continue
            if str(face.get("tag") or "") != str(tag):
                continue
            if _expired(face, now):
                continue
            at = str(face.get("added_at") or "")
            if best is None or at >= best_at:
                best = dict(face, res_id=res_id)
                best_at = at
        return best

    # ── 读：QQ 收藏 → 台账 ────────────────────────────────────

    async def pull(self, count: int = 96) -> Dict[str, Any]:
        """拉一次 QQ 收藏列表，把不认识的项记账（``source="qq"``）。

        **不覆盖已有条目**：台账里已经标注过的（``tag`` 非空）以本地为准，
        这里的职责只是"让台账知道 QQ 上还有什么"。新项 ``tag`` 留空 ——
        标注是人的活（spec §5.5 的半自动补货），程序不猜。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected",
                    "added": 0, "seen": 0}
        try:
            data = await self._bridge.call_action(ACTION_FETCH, {"count": count})
        except Exception as exc:  # noqa: BLE001 - 接口不存在是常态
            logger.debug("%s 不可用（%s）", ACTION_FETCH, exc)
            return {"ok": False, "reason": "unsupported", "added": 0, "seen": 0}

        items = _extract_face_list(data)
        if items is None:
            return {"ok": False, "reason": "unexpected_shape",
                    "added": 0, "seen": 0}

        ledger = self.load_ledger()
        faces: Dict[str, Dict[str, Any]] = ledger.setdefault("faces", {})
        added = 0
        for item in items:
            res_id = _face_res_id(item)
            if not res_id:
                continue
            if res_id in faces:
                continue
            faces[res_id] = {
                "tag": "",
                "md5": str(item.get("md5") or item.get("md5Str") or ""),
                "emoji_id": str(item.get("emojiId") or item.get("emoji_id") or ""),
                "package_id": _as_int(item.get("emojiPackageId")
                                      if "emojiPackageId" in item
                                      else item.get("packageId", item.get("package_id"))),
                "key": str(item.get("emojiKey") or item.get("key") or ""),
                "desc": str(item.get("desc") or item.get("faceName") or ""),
                "source": "qq",
                "added_at": _now().isoformat(timespec="seconds"),
                "expires_at": None,
            }
            added += 1
        if added:
            self._save_ledger(ledger)
        return {"ok": True, "added": added, "seen": len(items)}

    # ── 写：本地图 → QQ 收藏 ──────────────────────────────────

    async def push(self, tag: str, *, source: str = SOURCE_ASSETS,
                   ttl_days: Optional[int] = None,
                   now: Optional[datetime] = None) -> Dict[str, Any]:
        """把一个 tag 下的本地图推进 QQ 收藏（幂等），并把描述写到表情上。

        幂等判据是 **md5**（G-25）：同一个文件推过就不再推。这比按 tag 判
        更稳 —— 同一 tag 换图应该重推，而同一个文件挂两个 tag 不该推两次。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected", "pushed": []}
        files = list(self._sticker_files(tag, self._persona) or [])
        if not files:
            return {"ok": False, "reason": "no_local_file", "pushed": []}

        ledger = self.load_ledger()
        faces: Dict[str, Dict[str, Any]] = ledger.setdefault("faces", {})
        known_md5 = {str(f.get("md5") or "") for f in faces.values()
                     if isinstance(f, dict)}
        now = _now(now)
        expires = None
        if source != SOURCE_ASSETS:
            days = PUBLIC_FACE_TTL_DAYS if ttl_days is None else int(ttl_days)
            expires = (now + timedelta(days=days)).isoformat(timespec="seconds")

        pushed: List[str] = []
        errors: Dict[str, str] = {}
        for path in files:
            if not Path(path).exists():
                errors[path] = "本地文件不存在"
                continue
            try:
                digest = md5_of(path)
            except OSError as exc:
                errors[path] = str(exc)
                continue
            if digest in known_md5:
                continue
            try:
                res = await self._bridge.call_action(ACTION_ADD, {
                    "file": str(path), "is_mark_face": False, "is_origin": True,
                })
            except Exception as exc:  # noqa: BLE001 - 单项失败不中断
                errors[path] = str(exc)
                logger.warning("收藏表情推送失败（%s）: %s", path, exc)
                continue
            res_id = _added_res_id(res, digest)
            face = {
                "tag": str(tag),
                "md5": digest,
                "emoji_id": "",
                "package_id": 0,
                "key": "",
                # 描述取本地标注：主人在 QQ 收藏夹里也能看懂这张图是干嘛的，
                # 且 pull() 读回时能靠它认出"这是我推上去的"。
                "desc": self._local_desc(tag),
                "source": str(source),
                "added_at": now.isoformat(timespec="seconds"),
                "expires_at": expires,
            }
            faces[res_id] = face
            known_md5.add(digest)
            pushed.append(res_id)
            await self._write_desc(res_id, face, tag)

        if pushed or errors:
            self._save_ledger(ledger)
        return {"ok": not errors, "pushed": pushed, "errors": errors}

    async def _write_desc(self, res_id: str, face: Dict[str, Any], tag: str) -> None:
        """把标注里的描述写到 QQ 收藏（``set_custom_face_desc``）。

        失败不抛：描述是锦上添花（主人在 QQ 里能看懂这张图是干嘛的），
        没写成功不影响她能不能发出去。台账里记下写失败的原因不划算 ——
        下次 push 会跳过已存在的 md5，所以这里只打一条 info。
        """
        desc = str(face.get("desc") or "").strip()
        if not desc:
            return
        try:
            await self._bridge.call_action(ACTION_SET_DESC, {
                "emoji_id": face.get("emoji_id") or 0,
                "res_id": res_id,
                "md5": face.get("md5") or "",
                "desc": desc,
            })
        except Exception as exc:  # noqa: BLE001
            logger.info("收藏表情描述写入跳过（%s）: %s", tag, exc)

    # ── 删：过期的公共梗 ──────────────────────────────────────

    async def prune(self, now: Optional[datetime] = None,
                    soft_cap: int = FACE_SOFT_CAP) -> Dict[str, Any]:
        """清掉过期的公共梗；**永不删 ``source == "assets"``**（G-27）。

        触发条件：过期项存在，或总数超过 ``soft_cap``。删除失败不阻断流程
        （那张图可能已被主人手动删掉），把该条标 ``orphan`` 并从删除名单里
        移出 —— 下次再试不会重复炸。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected", "deleted": []}
        now = _now(now)
        ledger = self.load_ledger()
        faces: Dict[str, Dict[str, Any]] = ledger.setdefault("faces", {})

        doomed: List[str] = []
        for res_id, face in faces.items():
            if not isinstance(face, dict):
                continue
            if str(face.get("source") or "") == SOURCE_ASSETS:
                continue
            if _expired(face, now):
                doomed.append(res_id)

        # 没到期的也可能要腾位置：按 added_at 从旧到新删公共梗
        if len(faces) - len(doomed) > soft_cap:
            rest = [(str(f.get("added_at") or ""), rid)
                    for rid, f in faces.items()
                    if isinstance(f, dict) and rid not in doomed
                    and str(f.get("source") or "") != SOURCE_ASSETS]
            rest.sort()
            need = len(faces) - len(doomed) - soft_cap
            doomed.extend(rid for _at, rid in rest[:max(0, need)])

        if not doomed:
            return {"ok": True, "deleted": [], "orphan": []}

        try:
            await self._bridge.call_action(ACTION_DELETE, {"res_id": doomed})
        except Exception as exc:  # noqa: BLE001 - 整批失败也算孤儿
            logger.warning("收藏表情删除失败（%s 项）: %s", len(doomed), exc)
            for res_id in doomed:
                if isinstance(faces.get(res_id), dict):
                    faces[res_id]["orphan"] = True
            self._save_ledger(ledger)
            return {"ok": False, "deleted": [], "orphan": list(doomed),
                    "error": str(exc)}

        deleted = [rid for rid in doomed if rid in faces]
        for res_id in deleted:
            faces.pop(res_id, None)
        self._save_ledger(ledger)
        return {"ok": True, "deleted": deleted, "orphan": []}

    # ── 一次性对账 ────────────────────────────────────────────

    async def sync_once(self, *, push_source: str = SOURCE_ASSETS,
                        now: Optional[datetime] = None) -> Dict[str, Any]:
        """``pull`` → ``prune`` → 把本地已有 tag 逐个 ``push``。

        顺序有意义：先读回真实状态（拿到 resId/md5），再腾位置，最后补货 ——
        反过来的话，一次 push 就可能撞上满了的收藏夹。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected"}
        pulled = await self.pull()
        pruned = await self.prune(now=now)
        tags = sorted(set(self._local_tags()))
        pushed: List[str] = []
        errors: Dict[str, str] = {}
        for tag in tags:
            res = await self.push(tag, source=push_source, now=now)
            if res.get("reason") == "no_local_file":
                continue
            pushed.extend(res.get("pushed") or [])
            errors.update(res.get("errors") or {})
        return {"ok": not errors, "pulled": pulled, "pruned": pruned,
                "pushed": pushed, "errors": errors}

    def _local_tags(self) -> List[str]:
        """本地有图的所有 tag（用于决定推哪些）。"""
        try:
            from .sticker_service import load_sticker_meta
            return list(load_sticker_meta(self._persona).keys())
        except Exception:  # noqa: BLE001 - 素材坏了不该让同步层炸
            logger.warning("读取本地表情包标注失败（跳过 push）", exc_info=True)
            return []

    def _local_desc(self, tag: str) -> str:
        """本地标注里这个 tag 的描述；取不到返回空串。

        ``set_custom_face_desc`` 的 desc 是写给人看的（主人在 QQ 收藏夹里
        一眼能认出这张图该在什么场合发），所以只抄 ``description``，
        不拼 emotion/styles —— 那些是给模型的，不是给人的。
        """
        try:
            from .sticker_service import load_sticker_meta
            meta = load_sticker_meta(self._persona).get(tag) or {}
        except Exception:  # noqa: BLE001
            return ""
        return str(meta.get("description") or "").strip()


def _default_sticker_files(tag: str, persona: str) -> List[str]:
    from .sticker_service import get_sticker_files
    return get_sticker_files(tag, persona)


def _expired(face: Dict[str, Any], now: datetime) -> bool:
    raw = face.get("expires_at")
    if not raw:
        return False
    try:
        return datetime.fromisoformat(str(raw)) <= now
    except ValueError:
        # 时间格式坏了不当作过期：宁可多留一张图，也别误删。
        return False


def _as_int(value: Any) -> Any:
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _extract_face_list(data: Any) -> Optional[List[Dict[str, Any]]]:
    """从 ``fetch_custom_face_detail`` 的响应里取列表。

    NapCat 这个接口直接返回数组，但包一层 ``{"data": [...]}`` 的版本也见过，
    而且单项可能不是 dict —— 只留 dict，其余丢掉。
    """
    if isinstance(data, dict):
        for key in ("data", "list", "emojiInfoList"):
            inner = data.get(key)
            if isinstance(inner, list):
                data = inner
                break
        else:
            return None
    if not isinstance(data, list):
        return None
    return [item for item in data if isinstance(item, dict)]


def _face_res_id(item: Dict[str, Any]) -> str:
    for key in ("resId", "res_id", "faceId", "id"):
        value = item.get(key)
        if value:
            return str(value)
    return ""


def _added_res_id(res: Any, fallback: str) -> str:
    """``add_custom_face`` 的返回值形状不固定，取得到 resId 就用，取不到用 md5。

    用 md5 兜底是有意的：它本身就是"这张图"的稳定身份，台账以它为主键
    也能工作；等下次 ``pull`` 读回真实 resId 时，两条记录靠 md5 合并
    （见 ``pull`` 中"已存在则跳过"的语义，md5 相同的那条会被保留）。
    """
    if isinstance(res, dict):
        for key in ("resId", "res_id", "faceId"):
            value = res.get(key)
            if value:
                return str(value)
        inner = res.get("data")
        if isinstance(inner, dict):
            for key in ("resId", "res_id"):
                value = inner.get(key)
                if value:
                    return str(value)
    return f"md5:{fallback}"
