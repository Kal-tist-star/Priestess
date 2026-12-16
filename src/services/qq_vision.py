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
# 每条消息最多描述的图片数（物理上限：九图党一消息不该烧九次 VLM）
_MAX_DESC_PER_MESSAGE = 3

_SESSION = None


def _session():
    global _SESSION
    if _SESSION is None:
        import requests
        _SESSION = requests.Session()
        _SESSION.trust_env = False   # 本机服务纪律：禁系统代理（同 gpt_sovits）
    return _SESSION


def _to_base64(img: dict) -> Optional[str]:
    """一条图片段（file/url）→ base64。失败返回 None（并说明为什么）。

    2026-10-30：原来所有失败分支都静默 `return None`，出过一次「她回
    『图糊了没看清』但日志里一条线索都没有」的排查事故。降级行为不变，
    只补可观测性。
    """
    url = str(img.get("url") or "")
    file = str(img.get("file") or "")

    # 本地文件（NapCat 常给 file:// 或绝对路径）
    if file and not file.startswith("http"):
        try:
            p = Path(file.replace("file:///", "").replace("file://", ""))
            if p.exists() and 0 < p.stat().st_size <= _MAX_IMAGE_BYTES:
                return base64.b64encode(p.read_bytes()).decode()
            logger.info(
                "图片本地文件不可用: file=%r exists=%s size=%s",
                file, p.exists(), p.stat().st_size if p.exists() else "-",
            )
        except OSError as e:
            logger.warning("图片本地文件读取失败: file=%r err=%s", file, e)
            return None

    # http 下载
    if url.startswith("http"):
        try:
            r = _session().get(url, timeout=_DOWNLOAD_TIMEOUT, stream=True)
            if r.status_code != 200:
                logger.warning(
                    "图片下载失败: status=%s type=%s file=%r",
                    r.status_code, r.headers.get("Content-Type"), file,
                )
                return None
            data = r.raw.read(_MAX_IMAGE_BYTES + 1, decode_content=True)
            if not data:
                logger.warning("图片下载内容为空: file=%r", file)
                return None
            if len(data) > _MAX_IMAGE_BYTES:
                logger.warning("图片超过 %s 字节上限: file=%r", _MAX_IMAGE_BYTES, file)
                return None
            return base64.b64encode(data).decode()
        except Exception as e:   # noqa: BLE001 —— 降级纪律 G-I2
            logger.warning("图片下载异常: file=%r err=%s", file, e)
            return None
    logger.warning("图片段既无可用本地文件也无 http url: keys=%s", sorted(img))
    return None


def describe_qq_image(img: dict) -> Optional[str]:
    """一条图片段 → 简短描述。任何失败返回 None（调用方退占位符）。"""
    b64 = _to_base64(img)
    if not b64:
        return None
    try:
        from .vision_service import describe_image_base64
        desc = describe_image_base64(b64)
        if not desc or not desc.strip():
            # 2026-10-30：VLM 预算打满时 content 是空串（推理型模型把
            # max_tokens 全烧在 reasoning 上）。这条日志是那次事故的哨兵。
            logger.warning("图片描述为空（VLM 无返回，检查 vision_service 预算）: %d base64 字符", len(b64))
            return None
        return desc.strip()
    except Exception:
        logger.warning("图片描述失败（降级占位）", exc_info=True)
        return None


def annotate_images(text: str, images: Optional[list], *, persona="", metadata=None) -> str:
    """把 payload 里的图片段变成「[系统: …]」附言拼到正文后。

    表情包段（mface，2026-10-26 用户问「发表情包她能不能识别意图」后
    补上）：NapCat 只给 emoji_id 不给表情名，名字这条路不通——表情包
    本质是图，**同样走 VLM 描述**，标签区分「表情包」让意图可读
    （嘲讽/求饶/卖萌）。正文里的 `[表情包]` 标记保留：她先知道"这是
    一个表情"再知道"表情内容是什么"。

    全部失败时保留占位（她至少知道"发了张图/表情"）；
    有描述就替换成真内容。无图段时正文原样返回。
    每条消息最多描述 3 张（物理上限：防一张消息九张图烧 token）。
    """
    text = (text or "").strip()
    if not images:
        return text or "[图片]"
    descs = []
    meanings = []
    saw_image = False
    budget = _MAX_DESC_PER_MESSAGE
    for img in images:
        if not isinstance(img, dict):
            continue
        saw_image = True
        is_sticker = str(img.get("sub_type") or "") == "sticker"
        if budget <= 0:
            continue
        budget -= 1
        try:
            desc = describe_qq_image(img)
        except Exception:   # noqa: BLE001 —— 描述器炸了降级占位，G-I2
            logger.warning("图片描述调用异常（降级占位）", exc_info=True)
            desc = None
        if desc:
            descs.append(("表情包" if is_sticker else "图片",
                          desc))
            from .sticker_service import sticker_meaning
            meanings.append(sticker_meaning(desc, persona))
    if not saw_image:
        return text
    # 正式入站将描述和正文分开落库，由 ChatMessage 统一拼装一次。
    if metadata is not None:
        metadata["user_sent_image"] = True
        if descs:
            metadata["image_description"] = "；".join(f"{label}：{d}" for label, d in descs)
            if len(images) == 1 and meanings[0]:
                metadata["sticker_meaning"] = meanings[0]
        return text or "[图片]"
    if not descs:
        # 一张都看不清：至少让她知道图的存在
        return (text + "\n\n[系统: 对方发来了图片，但你没看清内容]" ).strip()
    head = text or ""
    attach = "；".join(f"{label}：{d}" for label, d in descs)
    return (head + f"\n\n[系统: 对方发来了图片，内容是: {attach}]").strip()
