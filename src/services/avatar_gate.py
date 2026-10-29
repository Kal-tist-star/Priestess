"""换头像的三道闸门 —— 频率 / 尺寸 / 像不像她

为什么需要闸门，而不是让她随便换
--------------------------------
她可以自己上网找图（用户已授权），但"找图"和"决定这就是我的脸"是两件事：

1. **频率**：真人换头像是因为有事发生。一天换八次不是"活泼"，是抽卡机。
2. **尺寸**：160px 的 wiki 图标裁成圆之后全是糊的；低于 ``MIN_AVATAR_PX``
   直接不收，省得她在"看起来还行"和"这什么鬼"之间反复横跳。
3. **像不像她**：这一道替代了"版权审查"（用户明确说完全自用、不担心版权），
   但仍然必须问 —— 因为**她分不清"像我"和"好看"**。一张紫色长发的图很好看，
   但换成它，"她"就换了个人的样子。

闸门顺序刻意是 **频率 → 尺寸 → 身份**：前两道是本地判断，零成本；第三道要
调视觉模型（花钱、慢、可能失败），放在最后。反过来会让一次"不到七天"的
尝试也去烧一次 API。

视觉确认的失败语义
------------------
视觉模型返回空（没配 key / 网络失败 / 模型不支持图）时，**不放行**，但记
一条明确日志。理由：这里放行等于"没审核也算通过"，而头像是她对外唯一可见的
形象，宁可这次不换。
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .persona_self import (
    AVATAR_MIN_INTERVAL_DAYS,
    MIN_AVATAR_PX,
    MIN_REASON_LEN,
    PersonaSelf,
)

logger = logging.getLogger(__name__)

__all__ = ["AvatarGate", "refresh_avatar_from_web"]

_VISION_PROMPT = (
    "这张图片要作为「{name}」的头像。她的固定特征是：{identity}。"
    "请只回答两件事，用两行：\n"
    "1. 第一行只写「是」或「否」—— 图里的人是否具备上述特征，且不是真人照片。\n"
    "2. 第二行用一句话说明理由。"
)

_AFFIRMATIVE = ("是", "是的", "yes", "Yes", "对")
_NEGATIVE = ("否", "不是", "no", "No")

# 视觉模型的装饰字符（`**是**` / `「是」` / `"- 是"`）与序号（`1. 是`）。
_DECOR = re.compile(r"[*_`#>~\"'「」『』]")
_ORDINAL = re.compile(r"^[\s\d]+[.、)）]\s*")


def _decode_first_line(text: str) -> Optional[bool]:
    """从视觉模型的两行回答里读出 yes/no。

    返回 ``None`` 表示"读不出结论"（此时调用方按不通过处理）——
    比默认 True 安全：没有明确确认就不换。

    宽容两件事（都是实测踩出来的）：
    * 模型爱加装饰：``**是**``、``- 是``、``1. 是``，要剥掉再判；
    * 首行可能是"是\n理由"或"**是**\n理由"—— 只看首行，不看全文，
      因为理由里常出现"不是真人照片"，全文匹配会把否读成是。
    """
    if not text:
        return None
    cleaned = _DECOR.sub("", text).strip()
    head = cleaned.splitlines()[0].strip() if cleaned else ""
    if not head:
        return None
    # 剥掉 "1." "2、" "(1)" 这类序号
    head = _ORDINAL.sub("", head).strip()
    if not head:
        return None
    # 先判否定，"不是真人"这种句子里含"是"，顺序反了会读成通过
    for token in _NEGATIVE:
        if head.startswith(token):
            return False
    for token in _AFFIRMATIVE:
        if head.startswith(token):
            return True
    if "不符合" in head or "不是" in head:
        return False
    if "符合" in head:
        return True
    return None


def _default_describer(image_path: str, prompt: str) -> str:
    """默认用 ``vision_service.describe_image_base64``，带自定义提问。"""
    from .vision_service import describe_image_base64

    data = Path(image_path).read_bytes()
    encoded = base64.b64encode(data).decode("ascii")
    return describe_image_base64(encoded, prompt=prompt)


class AvatarGate:
    """把"她想换头像"这件事拆成可验证的三步。

    Args:
        store: 她的 ``PersonaSelf``
        describer: ``(image_path, prompt) -> str``；测试注入假件，生产用视觉模型
        min_interval_days: 覆盖最短间隔（仅测试用）
    """

    def __init__(self, store: PersonaSelf,
                 describer: Optional[Callable[[str, str], str]] = None,
                 min_interval_days: int = AVATAR_MIN_INTERVAL_DAYS):
        self._store = store
        self._describer = describer or _default_describer
        self._min_interval_days = int(min_interval_days)

    # ── 三道闸门 ──────────────────────────────────────────────

    def check_frequency(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        info = self._store.can_change_avatar(now=now,
                                            min_days=self._min_interval_days)
        if not info["ok"]:
            return {"ok": False, "stage": "frequency",
                    "days_left": info["days_left"]}
        return {"ok": True, "stage": "frequency"}

    def check_size(self, image_path: str) -> Dict[str, Any]:
        try:
            from PIL import Image
        except ImportError:  # pragma: no cover - Pillow 是既有依赖
            return {"ok": True, "stage": "size", "note": "无 Pillow，跳过尺寸检查"}
        path = Path(str(image_path or ""))
        if not path.is_file():
            return {"ok": False, "stage": "size", "reason": "文件不存在"}
        try:
            with Image.open(path) as im:
                width, height = im.size
        except Exception as exc:  # noqa: BLE001 - 坏图就是坏图，不细分
            return {"ok": False, "stage": "size", "reason": f"打不开：{exc}"}
        shortest = min(width, height)
        if shortest < MIN_AVATAR_PX:
            return {"ok": False, "stage": "size",
                    "reason": f"太小（{width}×{height}，最短边需 ≥{MIN_AVATAR_PX}）"}
        return {"ok": True, "stage": "size", "width": width, "height": height}

    def check_identity(self, image_path: str) -> Dict[str, Any]:
        ident = self._store.identity
        if not ident.get("locked"):
            # 没登记过硬约束的角色：跳过这道闸门，但留下痕迹
            return {"ok": True, "stage": "identity",
                    "note": "该人设没有登记 identity 硬约束，跳过视觉确认"}
        clause = self._store.identity_clause()
        if not clause:
            return {"ok": False, "stage": "identity",
                    "reason": "identity 已锁定但内容为空，无法核验"}
        prompt = _VISION_PROMPT.format(name=ident.get("name", ""),
                                       identity=clause)
        try:
            answer = self._describer(str(image_path), prompt) or ""
        except Exception as exc:  # noqa: BLE001 - 视觉服务任何失败都不该放行
            logger.warning("视觉确认调用失败: %s", exc)
            return {"ok": False, "stage": "identity",
                    "reason": f"视觉确认调用失败：{exc}"}
        verdict = _decode_first_line(answer)
        if verdict is None:
            return {"ok": False, "stage": "identity",
                    "reason": "视觉模型没给出明确结论",
                    "answer": answer[:200]}
        if not verdict:
            return {"ok": False, "stage": "identity",
                    "reason": "视觉模型判定不像她",
                    "answer": answer[:200]}
        return {"ok": True, "stage": "identity", "answer": answer[:200]}

    # ── 对外入口 ──────────────────────────────────────────────

    def evaluate(self, image_path: str,
                 now: Optional[datetime] = None) -> Dict[str, Any]:
        """只评估，不改状态。任一闸门不过就返回 ``ok=False`` 与卡在哪一步。"""
        for check in (self.check_frequency(now=now),
                      self.check_size(image_path),
                      self.check_identity(image_path)):
            if not check.get("ok"):
                check.setdefault("reason", "未通过")
                logger.info("头像闸门未通过（%s）: %s",
                            check.get("stage"), check.get("reason"))
                return check
        return {"ok": True, "stage": "all"}

    def approve(self, image_path: str, reason: str,
                source: str = "local",
                now: Optional[datetime] = None) -> Dict[str, Any]:
        """三道全过才真的换。理由太短直接拒（在闸门之前拒，省一次视觉调用）。"""
        reason = (reason or "").strip()
        if len(reason) < MIN_REASON_LEN:
            return {"ok": False, "stage": "reason",
                    "reason": f"理由太短（至少 {MIN_REASON_LEN} 个字）"}
        verdict = self.evaluate(image_path, now=now)
        if not verdict.get("ok"):
            return verdict
        try:
            avatar = self._store.set_avatar(str(image_path), reason,
                                            source=source, now=now)
        except ValueError as exc:
            return {"ok": False, "stage": "store", "reason": str(exc)}
        logger.info("换头像成功: %s（理由：%s）", avatar.get("current"), reason)
        return {"ok": True, "stage": "all", "avatar": avatar}


def refresh_avatar_from_web(store: PersonaSelf, character: str, reason: str,
                            *, limit: int = 6, workdir: Optional[Path] = None,
                            searcher: Optional[Callable[..., list]] = None,
                            downloader: Optional[Callable[..., Optional[Path]]] = None,
                            gate: Optional[AvatarGate] = None,
                            now: Optional[datetime] = None) -> Dict[str, Any]:
    """「她自己上网找图换头像」的完整链路。

    顺序刻意是 **先下第一张 → 过闸门 → 不过再下第二张**，而不是把 6 张全下完
    再挑：视觉确认要花钱，尺寸/频率是本地判断，一张一张试能在最常见的情况
    （第一张就合格）下只花一次调用。

    ``searcher`` / ``downloader`` 可注入，测试里用假件跑通全链路，不碰网络。
    """
    if len((reason or "").strip()) < MIN_REASON_LEN:
        return {"ok": False, "stage": "reason",
                "reason": f"理由太短（至少 {MIN_REASON_LEN} 个字）"}

    from . import image_source as _image_source

    search = searcher or _image_source.search_candidates
    download = downloader or _image_source.download_image
    gate = gate or AvatarGate(store)

    # 频率是本地判断，先过一遍：不到七天连图都不用下
    freq = gate.check_frequency(now=now)
    if not freq.get("ok"):
        return freq

    try:
        candidates = search(character, limit=limit) or []
    except Exception as exc:  # noqa: BLE001
        logger.info("找图失败(%s): %s", character, exc)
        candidates = []
    if not candidates:
        return {"ok": False, "stage": "search", "reason": "没搜到候选图"}

    base = Path(workdir) if workdir else (
        Path(store.path).parent / "avatars" / store.persona)
    tried = 0
    last: Dict[str, Any] = {"ok": False, "stage": "search"}
    for index, item in enumerate(candidates):
        url = item.get("url") if isinstance(item, dict) else str(item)
        if not url:
            continue
        suffix = Path(url.split("?", 1)[0]).suffix or ".png"
        dest = base / f"candidate_{index}{suffix}"
        local = download(url, dest)
        tried += 1
        if not local:
            continue
        store.add_candidate(str(local), source=item.get("source", "web") if isinstance(item, dict) else "web",
                            reason=reason)
        last = gate.approve(str(local), reason, source="web", now=now)
        if last.get("ok"):
            last["tried"] = tried
            return last
    last["tried"] = tried
    if not last.get("reason"):
        last["reason"] = "候选图都没通过闸门"
    return last
