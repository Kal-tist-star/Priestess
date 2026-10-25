# -*- coding: utf-8 -*-
"""QQ 收图 → 她看得见 —— 桌面端图片链路的 QQ 侧接线（2026-10-26 批次 C）。

桌面端早就有完整链路（`message_flow._async_handle_image_message`）：
图片 → `describe_image_base64`（DeepSeek 视觉模型，OpenAI 兜底）→
「[系统: 用户发送了一张图片，内容是: …]」进上下文。QQ 侧此前只把
`[图片]` 占位塞给 prompt——她收得到图、看不见内容。

本模块只做**搬运**：QQ 消息里的图片段（url/file）→ base64 → 复用同一
个 `describe_image_base64` → 同一个拼接格式。怎么评论、认不认得出是
自己、想不想要——全部她的判断（设计稿 C 节：涌现，不硬编码）。

降级纪律（G-I2）：下载失败/描述失败/超时 → 返回 None，调用方退回
`[图片]` 占位——看不清不该炸聊天。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 单图下载上限：QQ 聊天图普遍 <2MB，5MB 封顶（防异常大图拖垮生成）
_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_DOWNLOAD_TIMEOUT = (3, 10)   # connect, read

_SESSION = None


def _session():
    global _SESSION
    if _SESSION is None:
        import requests
        _SESSION = requests.Session()
        _SESSION.trust_env = False   # 本机服务纪律：禁系统代理（同 gpt_sovits）
    return _SESSION


def _to_base64(img: dict) -> Optional[str]:
    """一条图片段（file/url）→ base64。失败返回 None。"""
    url = str(img.get("url") or "")
    file = str(img.get("file") or "")

    # 本地文件（NapCat 常给 file:// 或绝对路径）
    if file and not file.startswith("http"):
        try:
            p = Path(file.replace("file:///", "").replace("file://", ""))
            if p.exists() and 0 < p.stat().st_size <= _MAX_IMAGE_BYTES:
                return base64.b64encode(p.read_bytes()).decode()
        except OSError:
            return None

    # http 下载
    if url.startswith("http"):
        try:
            r = _session().get(url, timeout=_DOWNLOAD_TIMEOUT, stream=True)
            if r.status_code != 200:
                return None
            data = r.raw.read(_MAX_IMAGE_BYTES + 1, decode_content=True)
            if not data or len(data) > _MAX_IMAGE_BYTES:
                return None
            return base64.b64encode(data).decode()
        except Exception:
            return None
    return None


def describe_qq_image(img: dict) -> Optional[str]:
    """一条图片段 → 简短描述。任何失败返回 None（调用方退占位符）。"""
    b64 = _to_base64(img)
    if not b64:
        return None
    try:
        from .vision_service import describe_image_base64
        desc = describe_image_base64(b64)
        return desc.strip() or None
    except Exception:
        logger.warning("图片描述失败（降级占位）", exc_info=True)
        return None


def annotate_images(text: str, images: Optional[list]) -> str:
    """把 payload 里的图片段变成「[系统: …]」附言拼到正文后。

    全部失败时保留一个 `[图片]` 占位（她至少知道"发了张图"）；
    有描述就替换成真内容。无图段时正文原样返回。
    """
    text = (text or "").strip()
    if not images:
        return text or "[图片]"
    descs = []
    saw_image = False
    for img in images:
        if not isinstance(img, dict):
            continue
        if str(img.get("sub_type") or "") == "sticker":
            saw_image = True
            continue    # 表情包段：bridge 已给 [表情包] 文案，不重复描述
        saw_image = True
        try:
            desc = describe_qq_image(img)
        except Exception:   # noqa: BLE001 —— 描述器炸了降级占位，G-I2
            logger.warning("图片描述调用异常（降级占位）", exc_info=True)
            desc = None
        if desc:
            descs.append(desc)
    if not saw_image:
        return text
    if not descs:
        # 一张都看不清：至少让她知道图的存在
        return (text + "\n\n[系统: 对方发来了图片，但你没看清内容]" ).strip()
    head = text or ""
    attach = "；".join(descs)
    return (head + f"\n\n[系统: 对方发来了图片，内容是: {attach}]").strip()
