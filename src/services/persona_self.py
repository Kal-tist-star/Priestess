"""她自己的样子 —— identity 硬约束 / aesthetic 软约束 / 头像与签名史

为什么 identity 写死在代码里，而不是交给她自己改
------------------------------------------------
用户给的是"无限放权"，但"她可以自己决定改成什么"有一个前提：**改完还是她**。
所以把自我形象拆成两层：

* ``identity``（硬）：名字、发色、瞳色、基本轮廓。**她不能改**，也不参与
  "她想要什么"的判断，它的唯一用途是**换头像时当闸门** —— 视觉模型拿这几
  个字段去核"这张图里的是不是她"。
* ``aesthetic``（软）：风格标签与禁区。**可以漂移**，但漂移要有来自真实经历
  的理由（今天换了张赛博朋克风的图，是因为她刚打完那把赛博题材的排位）。

银狼的 identity 是校准过的，不是编的：
  Mar-7th/StarRailRes ``index_new/cn/characters.json``
  id=1006（经典版）/ id=1506（LV.999）
  发色 = 银色长发 + 蓝色挑染；瞳色 = 银灰；两版一致，变的只有服装与配色。
历史教训：本项目曾把布洛妮娅的「灰发红瞳」写成银狼的设定，被用户当场纠正。

为什么头像文件落在 ``data/`` 而不是 ``assets/``
-----------------------------------------------
``assets/avatars/`` 是**随包分发的素材**（装完就有、只读）；她自己换的头像是
**运行时产物**，必须落在可写的数据目录，否则打包版一升级就被覆盖。两者通过
``current_avatar_path()`` 合并读取：先看她自己的，没有才回退到 assets。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..utils.atomic_json import load_json_or, save_json_atomic
from ..utils.path_utils import data_root

logger = logging.getLogger(__name__)

__all__ = [
    "SCHEMA_VERSION",
    "AVATAR_MIN_INTERVAL_DAYS",
    "MIN_AVATAR_PX",
    "MIN_REASON_LEN",
    "PERSONA_IDENTITY",
    "PersonaSelf",
    "get_identity",
    "get_avatar_override",
]

SCHEMA_VERSION = 1

#: 两次换头像的最短间隔。真人换头像是因为"有事发生"，不是因为定时器响了。
AVATAR_MIN_INTERVAL_DAYS = 7
#: 头像最短边像素。低于这个尺寸裁不成圆，也说明多半是个表情包/缩略图。
MIN_AVATAR_PX = 200
#: 换头像的理由至少这么长。这不是格式校验，是语义校验：没有理由的换头像
#: 就是随机数，而随机数会让"她"变成一台抽卡机。
MIN_REASON_LEN = 4
#: 候选池与历史的上限，防止文件无限膨胀
MAX_CANDIDATES = 12
MAX_HISTORY = 20

#: 硬约束表。只有经过核对的角色才写进来；没写进来的角色 ``locked=False``，
#: 闸门会跳过"是不是她"这一步（但尺寸、频率、理由三道仍然生效）。
PERSONA_IDENTITY: Dict[str, Dict[str, Any]] = {
    "银狼": {
        "name": "银狼",
        "hair": "银色长发，两侧鬓角与马尾带蓝色挑染",
        "eyes": "银灰色瞳孔",
        "outline": "宽幅镜面护目镜；机能风外套；青少年身形",
        "locked": True,
        "source": "Mar-7th/StarRailRes index_new/cn/characters.json（id=1006 / id=1506）",
    },
}

_DEFAULT_AESTHETIC: Dict[str, List[str]] = {
    "tags": [],
    "avoid": [],
}


def get_identity(persona: str) -> Dict[str, Any]:
    """取某人设的 identity；没登记过就返回一个 ``locked=False`` 的空壳。

    空壳的 ``name`` 仍然填人设名 —— 视觉提问里要用到它。
    """
    base = dict(PERSONA_IDENTITY.get(persona) or {})
    return {
        "name": base.get("name") or persona,
        "hair": base.get("hair", ""),
        "eyes": base.get("eyes", ""),
        "outline": base.get("outline", ""),
        "locked": bool(base.get("locked", False)),
        "source": base.get("source", ""),
    }


def _now_iso(now: Optional[datetime] = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _parse_iso(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


class PersonaSelf:
    """一个人设的"自我"状态：样子、风格、头像、签名、在线状态。

    落盘 ``data/memories/{persona}_self.json``（schema 1）。文件不存在时全部
    走默认值，**不写盘** —— 只有真的改了东西才落文件，避免给四个角色凭空
    造出四份空档案。
    """

    def __init__(self, persona: str, path: Optional[Path] = None):
        self.persona = persona
        self._path = Path(path) if path else (
            data_root() / "memories" / f"{persona}_self.json")
        self._stamp: Optional[tuple] = None
        self._data: Dict[str, Any] = self._load()
        self._stamp = self._file_stamp()

    # ── 持久化 ────────────────────────────────────────────────

    def _default_data(self) -> Dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "persona": self.persona,
            "identity": get_identity(self.persona),
            "aesthetic": dict(_DEFAULT_AESTHETIC),
            "avatar": {
                "current": "",
                "source": "",
                "since": "",
                "reason": "",
            },
            "avatar_history": [],
            "longnick": "",
            "longnick_history": [],
            "status": {"kind": "", "since": ""},
            "avatar_candidates": [],
        }

    def _load(self) -> Dict[str, Any]:
        data = load_json_or(self._path, None)
        if not isinstance(data, dict):
            return self._default_data()
        merged = self._default_data()
        for key, value in data.items():
            if key in ("identity", "aesthetic", "avatar", "status") and isinstance(value, dict):
                merged[key].update(value)
            elif key in merged:
                merged[key] = value
        # identity 永远以代码里的校准值为准，文件里那份只做展示
        merged["identity"] = get_identity(self.persona)
        return merged

    def _file_stamp(self) -> tuple:
        """(mtime_ns, size)，文件不在返回 (None, None)。

        只认 mtime 不够：同长度的两次写若落在同一时间戳刻度内，mtime 可能
        相同；带上 size 才能把"又写了一次"和"没动过"分开。
        """
        try:
            st = self._path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return (None, None)

    def _ensure_fresh(self) -> None:
        """别的实例/进程写了文件 → 重载，别拿旧 ``_data`` 覆盖它。

        core 的 ``QqProfileSync`` 与工具各持一个 ``PersonaSelf``；工具写盘
        后，core 的缓存实例必须在这里看见变化，否则"她换了头像，QQ 不变"。
        """
        stamp = self._file_stamp()
        if stamp == self._stamp:
            return
        self._data = self._load()
        self._stamp = self._file_stamp()

    def _save(self) -> None:
        self._data["schema"] = SCHEMA_VERSION
        save_json_atomic(self._path, self._data)
        self._stamp = self._file_stamp()

    # ── 读 ────────────────────────────────────────────────────

    @property
    def path(self) -> Path:
        """状态文件路径（调用方拼头像目录时要用它的父目录）"""
        return self._path

    @property
    def identity(self) -> Dict[str, Any]:
        self._ensure_fresh()
        return dict(self._data.get("identity") or {})

    @property
    def aesthetic(self) -> Dict[str, List[str]]:
        self._ensure_fresh()
        return {
            "tags": list((self._data.get("aesthetic") or {}).get("tags") or []),
            "avoid": list((self._data.get("aesthetic") or {}).get("avoid") or []),
        }

    @property
    def avatar(self) -> Dict[str, Any]:
        self._ensure_fresh()
        return dict(self._data.get("avatar") or {})

    @property
    def current_avatar(self) -> str:
        """她自己选的头像路径（没换过就是空串）"""
        self._ensure_fresh()
        return str((self._data.get("avatar") or {}).get("current") or "")

    @property
    def longnick(self) -> str:
        self._ensure_fresh()
        return str(self._data.get("longnick") or "")

    @property
    def status(self) -> Dict[str, Any]:
        self._ensure_fresh()
        return dict(self._data.get("status") or {})

    @property
    def candidates(self) -> List[Dict[str, Any]]:
        self._ensure_fresh()
        return list(self._data.get("avatar_candidates") or [])

    def current_avatar_path(self, fallback_dir: Optional[Path] = None) -> Optional[Path]:
        """当前头像的完整路径：先看她自己换的，没有再回退到随包素材。

        回退时按 ``{persona}.png`` 在 ``fallback_dir`` 里找；找不到返回 None，
        由调用方（GUI 的 ``AvatarLabel``）自己决定怎么画。
        """
        self._ensure_fresh()
        own = self.current_avatar
        if own:
            candidate = Path(own)
            if candidate.is_file():
                return candidate
            logger.warning("头像文件不存在，回退到默认素材: %s", own)
        if fallback_dir:
            for ext in (".png", ".jpg", ".jpeg", ".webp"):
                p = Path(fallback_dir) / f"{self.persona}{ext}"
                if p.is_file():
                    return p
        return None

    def can_change_avatar(self, now: Optional[datetime] = None,
                          min_days: int = AVATAR_MIN_INTERVAL_DAYS
                          ) -> Dict[str, Any]:
        """距上次换头像够不够久。返回 ``{"ok": bool, "days_left": float}``

        ``min_days`` 只为测试留的入口 —— 生产永远用模块常量，避免"某个调用点
        悄悄把间隔调成 0"变成后门。
        """
        self._ensure_fresh()
        since = _parse_iso(self.avatar.get("since"))
        if not since:
            return {"ok": True, "days_left": 0.0}
        elapsed = (now or datetime.now()) - since
        need = timedelta(days=min_days)
        if elapsed >= need:
            return {"ok": True, "days_left": 0.0}
        left = (need - elapsed).total_seconds() / 86400.0
        return {"ok": False, "days_left": round(left, 2)}

    # ── 写 ────────────────────────────────────────────────────

    def set_aesthetic(self, tags: Optional[List[str]] = None,
                      avoid: Optional[List[str]] = None) -> None:
        """改风格标签。空列表表示"清空"，None 表示"不动"。"""
        current = self.aesthetic
        if tags is not None:
            current["tags"] = [str(t).strip() for t in tags if str(t).strip()]
        if avoid is not None:
            current["avoid"] = [str(t).strip() for t in avoid if str(t).strip()]
        self._data["aesthetic"] = current
        self._save()

    def add_candidate(self, path: str, source: str = "local",
                      reason: str = "") -> Dict[str, Any]:
        """往候选池放一张图。同一个路径不会重复入池，超出上限丢掉最旧的。"""
        path = str(path or "").strip()
        if not path:
            raise ValueError("候选图路径不能为空")
        entry = {"path": path, "source": source, "reason": reason,
                 "added_at": _now_iso()}
        pool = [c for c in self.candidates if c.get("path") != path]
        pool.append(entry)
        self._data["avatar_candidates"] = pool[-MAX_CANDIDATES:]
        self._save()
        return entry

    def drop_candidate(self, path: str) -> bool:
        pool = [c for c in self.candidates if c.get("path") != path]
        changed = len(pool) != len(self.candidates)
        if changed:
            self._data["avatar_candidates"] = pool
            self._save()
        return changed

    def set_avatar(self, path: str, reason: str, source: str = "local",
                   now: Optional[datetime] = None) -> Dict[str, Any]:
        """记录一次换头像。**频率与像不像她由 ``AvatarGate`` 管**，这里只记账。

        理由必须非空且够长 —— 没有理由的换头像会在历史里留下一串"无因变动"，
        那正是"随机数"的味道。
        """
        reason = (reason or "").strip()
        if len(reason) < MIN_REASON_LEN:
            raise ValueError(f"换头像必须给理由（至少 {MIN_REASON_LEN} 个字）")
        path = str(path or "").strip()
        if not path:
            raise ValueError("头像路径不能为空")

        stamp = _now_iso(now)
        old = self.avatar
        if old.get("current"):
            history = list(self._data.get("avatar_history") or [])
            history.append({
                "path": old.get("current", ""),
                "source": old.get("source", ""),
                "since": old.get("since", ""),
                "reason": old.get("reason", ""),
                "replaced_at": stamp,
            })
            self._data["avatar_history"] = history[-MAX_HISTORY:]

        self._data["avatar"] = {
            "current": path,
            "source": source,
            "since": stamp,
            "reason": reason,
        }
        self._data["avatar_candidates"] = [
            c for c in self.candidates if c.get("path") != path]
        self._save()
        return dict(self._data["avatar"])

    def set_longnick(self, text: str, reason: str = "",
                     now: Optional[datetime] = None) -> Dict[str, Any]:
        """改个性签名。同样留史，理由可选（签名本来就可以随手改）。"""
        text = (text or "").strip()
        if not text:
            raise ValueError("签名不能为空")
        stamp = _now_iso(now)
        old = self.longnick
        if old and old != text:
            history = list(self._data.get("longnick_history") or [])
            history.append({"text": old, "replaced_at": stamp,
                            "reason": (reason or "").strip()})
            self._data["longnick_history"] = history[-MAX_HISTORY:]
        self._data["longnick"] = text
        self._save()
        return {"text": text, "since": stamp, "reason": (reason or "").strip()}

    def set_status(self, kind: str, now: Optional[datetime] = None) -> Dict[str, Any]:
        """在线状态。``kind`` 用 NapCat 的语义（online/away/busy/dnd/invisible）。"""
        self._ensure_fresh()
        kind = (kind or "").strip()
        self._data["status"] = {"kind": kind, "since": _now_iso(now)}
        self._save()
        return dict(self._data["status"])

    # ── 给 prompt / 视觉闸门用 ────────────────────────────────

    def identity_clause(self) -> str:
        """把 identity 摊成一句话，直接塞进视觉模型的提问里"""
        ident = self.identity
        parts = [p for p in (ident.get("hair"), ident.get("eyes"),
                             ident.get("outline")) if p]
        return "；".join(parts)

    def describe_for_prompt(self) -> str:
        """给模型看的"你现在的样子"。空壳角色返回空串（=不插这段）。"""
        ident = self.identity
        if not ident.get("locked"):
            return ""
        lines = ["## 你现在的样子"]
        if ident.get("hair"):
            lines.append(f"发色：{ident['hair']}")
        if ident.get("eyes"):
            lines.append(f"瞳色：{ident['eyes']}")
        if ident.get("outline"):
            lines.append(f"外形：{ident['outline']}")
        aesthetic = self.aesthetic
        if aesthetic["tags"]:
            lines.append("风格：" + "、".join(aesthetic["tags"]))
        return "\n".join(lines)


# ── GUI 用的薄出口 ───────────────────────────────────────────

#: GUI 每渲染一条消息都会问一次"现在用哪张头像"。文件很小，但一秒几十次反复
#: 读盘没必要 —— 按 (文件, mtime_ns) 缓存；换头像走 ``save_json_atomic``，
#: ``os.replace`` 换了 inode，mtime 必然变，缓存自然失效。
#: 键是 self.json 的路径而不是人设名，测试各用各的 tmp_path 就不会互相串。
_AVATAR_CACHE: Dict[str, tuple] = {}


def get_avatar_override(persona: str,
                        self_path: Optional[Path] = None) -> Optional[str]:
    """她自选头像的可用路径；没换过 / 文件已不在 → ``None``。

    故意做成薄函数：GUI 不该知道 ``self.json`` 长什么样，也不该自己拼路径。
    返回 ``None`` 时由调用方（``AvatarLabel``）回退到随包素材。

    注意这里**不**回退 ``assets/``：随包素材的映射表属于 GUI（pinyin 文件名），
    放进服务层会让"银狼 → silver_wolf.png"这种展示细节漏进数据层。
    """
    path = (Path(self_path) if self_path
            else data_root() / "memories" / f"{persona}_self.json")
    key = str(path)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        _AVATAR_CACHE[key] = (None, None)
        return None

    cached = _AVATAR_CACHE.get(key)
    if cached and cached[0] == mtime:
        return cached[1]

    own = ""
    try:
        data = load_json_or(path, {})
        own = str(((data or {}).get("avatar") or {}).get("current") or "")
    except Exception:                       # noqa: BLE001 —— 读坏了按"没换过"处理
        logger.warning("读头像记录失败，按没换过处理: %s", path, exc_info=True)

    resolved = str(Path(own)) if own and Path(own).is_file() else None
    _AVATAR_CACHE[key] = (mtime, resolved)
    return resolved
