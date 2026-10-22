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

这一层同步的是**个人收藏表情**（``personal_emoji``），不是商城表情包
------------------------------------------------------------------
2026-10-22 用真 QQ 实测过 ``fetch_custom_face_detail``：返回项里有
``resId`` / ``md5`` / ``emoId`` / ``epId`` / ``eId`` / ``desc`` / ``emoPath``，
**没有** ``package_id`` / ``emoji_id`` / ``key`` 这套商城表情字段。相应地
``mface`` 段发不出去 —— 构造出来的段被 NTQQ 内核以
``result: -13100`` 拒掉（对照组的 ``image`` 段同一条消息里发得掉）。
所以出站**一律走 ``image`` 段**，本模块不提供 mface 拼装（曾经有过一个
``face_segment()``，实测后删掉了：它拼出的段 100% 发不出去）。

那这套同步还有什么用？收藏夹是**账号级**的：推上去的图在手机 QQ、
其它客户端里都能看到、能直接选着发。这是"她的表情包不只在桌面端存在"
的落点，不是"让她在 QQ 里发原生表情"。

台账（``data/memories/{persona}_qq_faces.json``）
------------------------------------------------
``resId`` 是 QQ 侧的唯一键，``md5`` 是本地文件的唯一键，两者都可能变
（换了图/重新收藏），所以台账同时存两边：

    ``faces[res_id] = {tag, md5, emoji_id, desc, rtype,
                       source, added_at, expires_at}``

**add 拿不到 resId**（实测 ``add_custom_face`` 只回
``{"result": 0, "errMsg": "", "isExist": 0}``），所以推送成功后立刻
``fetch`` 一次、按 md5 认领自己刚加的那条，拿到真实 resId 再写描述。
认领不到就先落 ``md5:<hex>`` 占位键，下次 ``pull`` 按 md5 把它提升成
真 resId —— 台账里不会因此出现两行同一张图。

``source`` 决定寿命：``assets``（人设自带图）永久，其余（公共梗图库、
聊天记录导出、现生成）必须有 ``expires_at``。半年后还在发去年的梗，
比不发更露馅。

三条硬边界（对应 spec §9 的 G-25/26/27）
----------------------------------------
* **G-25 幂等**：``push()`` 对已在台账里的 md5 不再调 ``add_custom_face``
  —— QQ 收藏重复叠加会被主人一眼看出来。
* **G-26 定位不猜**：``set_custom_face_desc`` / ``delete_custom_face``
  都必须拿到**真实的** ``resId`` + ``md5``（实测 md5 是硬性必填、
  ``emoji_id`` 反而不参与匹配）。占位键（``md5:<hex>``）不许拿去调这两
  个接口 —— 那等于盲删/盲改。
* **G-27 只删自己的**：``prune()`` 永不删 ``source == "assets"``。

断线语义与 B2.3 一致：``bridge.connections == 0`` 时一次 action 都不发，
返回 ``not_connected``，台账不动。失败项也不推进台账 —— "以为推成功了"
的代价是永远不一致。
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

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


def is_placeholder_res_id(res_id: str) -> bool:
    """``md5:<hex>`` 是"推进去了但还没认领到真 resId"的占位键。

    这类键**不能**拿去调 ``set_custom_face_desc`` / ``delete_custom_face``：
    实测这两个接口靠 ``res_id`` + ``md5`` 定位，拿占位值去调等于盲操作。
    """
    return str(res_id or "").startswith("md5:")


def mask_res_id(res_id: str) -> str:
    """日志里只露前 12 位：resId 里带着主人 QQ 号。"""
    text = str(res_id or "")
    return text if len(text) <= 12 else text[:12] + "…"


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

    # ── 读：QQ 收藏 → 台账 ────────────────────────────────────

    async def pull(self, count: int = 96) -> Dict[str, Any]:
        """拉一次 QQ 收藏列表，认领/登记条目。

        两件事：

        1. **认领占位键**（``md5:<hex>``）：``add_custom_face`` 不给 resId，
           推送后只能先占位；这里按 md5 把占位行换成真 resId。认领时保留
           原来的 ``tag``/``source``/``expires_at`` —— 那是我写的，比 QQ
           回读的权威。
        2. **登记陌生项**（``source="qq"``，``tag`` 留空）：标注是人的活
           （spec §5.5 的半自动补货），程序不猜。
        """
        if not getattr(self._bridge, "connections", 0):
            return {"ok": False, "reason": "not_connected",
                    "added": 0, "claimed": 0, "seen": 0}
        try:
            data = await self._bridge.call_action(ACTION_FETCH, {"count": count})
        except Exception as exc:  # noqa: BLE001 - 接口不存在是常态
            logger.debug("%s 不可用（%s）", ACTION_FETCH, exc)
            return {"ok": False, "reason": "unsupported",
                    "added": 0, "claimed": 0, "seen": 0}

        items = _extract_face_list(data)
        if items is None:
            return {"ok": False, "reason": "unexpected_shape",
                    "added": 0, "claimed": 0, "seen": 0}

        ledger = self.load_ledger()
        faces: Dict[str, Dict[str, Any]] = ledger.setdefault("faces", {})
        by_md5 = {}
        for res_id, face in faces.items():
            if isinstance(face, dict) and face.get("md5"):
                by_md5.setdefault(str(face["md5"]), res_id)

        added = 0
        claimed = 0
        for item in items:
            res_id = _face_res_id(item)
            if not res_id:
                continue
            md5 = str(item.get("md5") or item.get("md5Str") or "")
            if res_id in faces:
                continue
            holder = by_md5.get(md5) if md5 else None
            if holder is not None and is_placeholder_res_id(holder):
                # 认领：占位行的内容留下，键换成真 resId
                face = dict(faces.pop(holder))
                face["md5"] = md5 or face.get("md5") or ""
                face["emoji_id"] = _face_emoji_id(item)
                face["placeholder"] = False
                faces[res_id] = face
                by_md5[md5] = res_id
                claimed += 1
                continue
            faces[res_id] = _face_from_item(item)
            if md5:
                by_md5.setdefault(md5, res_id)
            added += 1
        if added or claimed:
            self._save_ledger(ledger)
        return {"ok": True, "added": added, "claimed": claimed,
                "seen": len(items)}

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
        fresh_md5: List[str] = []
        desc = self._local_desc(tag)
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
            if not _added_ok(res):
                errors[path] = _added_message(res)
                continue
            # add 不回 resId（实测只有 {"result":0,"errMsg":"","isExist":0}），
            # 先落占位键；下面一次性 fetch 认领成真 resId。
            faces[f"md5:{digest}"] = {
                "tag": str(tag),
                "md5": digest,
                "emoji_id": "",
                # 描述取本地标注：主人在 QQ 收藏夹里也能看懂这张图是干嘛的。
                "desc": desc,
                "source": str(source),
                "added_at": now.isoformat(timespec="seconds"),
                "expires_at": expires,
                "placeholder": True,
            }
            known_md5.add(digest)
            fresh_md5.append(digest)
            pushed.append(f"md5:{digest}")

        if fresh_md5:
            # 一次 fetch 认领整批：比每张图各查一次省一半 action。
            claimed = await self._claim(fresh_md5, ledger)
            # pushed 里原本是占位键；认领成功的换成真 resId，没认领到的
            # 保留占位键（图确实推进去了，只是这次没查到）。
            pushed = [claimed.get(md5, f"md5:{md5}") for md5 in fresh_md5
                      if claimed.get(md5) or f"md5:{md5}" in faces]
            for digest in fresh_md5:
                res_id = claimed.get(digest)
                if not res_id:
                    continue
                face = faces.get(res_id)
                if isinstance(face, dict):
                    await self._write_desc(res_id, face, tag)

        if pushed or errors:
            self._save_ledger(ledger)
        return {"ok": not errors, "pushed": pushed, "errors": errors}

    async def _claim(self, digests: Sequence[str],
                     ledger: Dict[str, Any]) -> Dict[str, str]:
        """拉一次收藏列表，把占位键按 md5 换成真 ``resId``。

        返回 ``{md5: res_id}``（没认领到的 md5 不在里面）。认领失败不是错误：
        那张图确实推进去了，只是这次没查到，下次 ``pull()`` 会补上。
        """
        try:
            data = await self._bridge.call_action(ACTION_FETCH, {"count": 96})
        except Exception as exc:  # noqa: BLE001
            logger.info("认领收藏表情跳过（fetch 失败）: %s", exc)
            return {}
        items = _extract_face_list(data) or []
        faces: Dict[str, Dict[str, Any]] = ledger.setdefault("faces", {})
        want = {str(d) for d in digests}
        got: Dict[str, str] = {}
        for item in items:
            md5 = str(item.get("md5") or item.get("md5Str") or "")
            if not md5 or md5 not in want or md5 in got:
                continue
            res_id = _face_res_id(item)
            if not res_id:
                continue
            holder = f"md5:{md5}"
            face = faces.pop(holder, None)
            if not isinstance(face, dict):
                continue
            face["md5"] = md5
            face["emoji_id"] = _face_emoji_id(item)
            face["placeholder"] = False
            faces[res_id] = face
            got[md5] = res_id
        return got

    async def _write_desc(self, res_id: str, face: Dict[str, Any], tag: str) -> None:
        """把标注里的描述写到 QQ 收藏（``set_custom_face_desc``）。

        三个参数是实测出来的（2026-10-22，真 QQ）：
          · ``md5`` **必填** —— 省掉会被 schema 拒（``Expected required
            property``）；
          · ``emoji_id`` **不参与定位** —— 传 ``emoId`` / ``epId`` / ``eId`` /
            ``resId`` 甚至空串都成功，这里填台账里读到的 ``emo_id``；
          · ``res_id`` 必须是真的（占位键跳过，见 ``is_placeholder_res_id``）。

        失败不抛：描述是锦上添花（主人在 QQ 里能看懂这张图是干嘛的），
        没写成功不影响她能不能发出去。
        """
        desc = str(face.get("desc") or "").strip()
        if not desc or is_placeholder_res_id(res_id):
            return
        try:
            await self._bridge.call_action(ACTION_SET_DESC, {
                "emoji_id": face.get("emoji_id") or 0,
                "res_id": res_id,
                "md5": face.get("md5") or "",
                "desc": desc,
            })
        except Exception as exc:  # noqa: BLE001
            logger.info("收藏表情描述写入跳过（%s / %s）: %s",
                        tag, mask_res_id(res_id), exc)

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
            # 占位键（md5:<hex>）不是 QQ 的 resId，拿它去删等于盲删别人
            # 收藏夹里的随机一项。这种行留给下次 pull() 认领。
            if is_placeholder_res_id(res_id):
                continue
            if _expired(face, now):
                doomed.append(res_id)

        # 没到期的也可能要腾位置：按 added_at 从旧到新删公共梗
        if len(faces) - len(doomed) > soft_cap:
            rest = [(str(f.get("added_at") or ""), rid)
                    for rid, f in faces.items()
                    if isinstance(f, dict) and rid not in doomed
                    and str(f.get("source") or "") != SOURCE_ASSETS
                    and not is_placeholder_res_id(rid)]
            rest.sort()
            need = len(faces) - len(doomed) - soft_cap
            doomed.extend(rid for _at, rid in rest[:max(0, need)])

        if not doomed:
            return {"ok": True, "deleted": [], "orphan": []}

        try:
            await self._bridge.call_action(ACTION_DELETE, {"res_id": doomed})
        except Exception as exc:  # noqa: BLE001 - 整批失败也算孤儿
            logger.warning("收藏表情删除失败（%s 项，首个 %s）: %s",
                           len(doomed), mask_res_id(doomed[0]), exc)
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


def _face_emoji_id(item: Dict[str, Any]) -> str:
    """收藏项里的 ``emoji_id``。

    实测 ``EmojiInfo`` 里能当 emoji_id 用的是 ``emoId``（int 0）与 ``epId``
    （str "0"）；``eId`` 是空串。``emoji_id`` 不参与 ``set_custom_face_desc``
    的定位（五个变体都成功），存它只是让台账看得出这条是哪来的。
    """
    for key in ("emoId", "emojiId", "epId", "eId"):
        value = item.get(key)
        if value not in (None, ""):
            return str(value)
    return ""


def _face_from_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """``fetch_custom_face_detail`` 的一项 → 台账项（陌生项，``tag`` 留空）。"""
    return {
        "tag": "",
        "md5": str(item.get("md5") or item.get("md5Str") or ""),
        "emoji_id": _face_emoji_id(item),
        "desc": str(item.get("desc") or item.get("modifyWord") or ""),
        "source": "qq",
        "added_at": _now().isoformat(timespec="seconds"),
        "expires_at": None,
    }


def _added_ok(res: Any) -> bool:
    """``add_custom_face`` 是否成功。

    ``call_action`` 已经把 ``status != ok`` 变成异常了，走到这里的都是
    ``status=ok`` 的响应；但它的 ``data`` 里还带着自己的 ``result``
    （实测 0 = 成功，-1 = 已存在/失败），非 0 不能当作推进去了。
    """
    if not isinstance(res, dict):
        return True
    if "result" not in res:
        return True
    try:
        return int(res.get("result")) == 0
    except (TypeError, ValueError):
        return False


def _added_message(res: Any) -> str:
    if isinstance(res, dict):
        return str(res.get("errMsg") or res.get("message") or res)
    return str(res)

