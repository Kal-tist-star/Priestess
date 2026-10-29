"""图片识别服务 — Claude Vision + OCR 双策略"""

import base64
import logging
from pathlib import Path

log = logging.getLogger("VisionService")

# 视觉调用的输出预算。**不能按"描述只要几十字"来定**——`deepseek-flash`
# 这类带推理的模型会先烧 reasoning token 再出正文，300 的预算实测被思考
# 全吃掉、`content` 回来是空串（finish_reason=length），调用方只看到"看不清"。
# 2026-10-29 头像闸门踩过一次（446 reasoning，那条调到 900 才通），
# 2026-10-30 QQ 收图又踩一次（用户发猫脸，她回"又糊了"）。四条分支统一到 1200。
_VISION_MAX_TOKENS = 1200


def describe_image(image_path: str, claude_api_key: str = "", openai_api_key: str = "") -> str:
    """识别图片内容

    策略: Claude Vision → OpenAI Vision → OCR文字提取
    """
    path = Path(image_path)
    if not path.exists():
        return ""

    # 策略1: Claude Vision
    if claude_api_key:
        result = _claude_vision(path, claude_api_key)
        if result:
            return result

    # 策略2: OpenAI Vision
    if openai_api_key:
        result = _openai_vision(path, openai_api_key)
        if result:
            return result

    # 策略3: OCR 文字提取
    result = _ocr_text(path)
    if result:
        return f"[图中文字] {result}"
    return ""


def _image_to_base64(path: Path) -> str:
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode()


def _get_mime(path: Path) -> str:
    ext = path.suffix.lower()
    mime_map = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp"}
    return mime_map.get(ext, "image/png")


def _claude_vision(path: Path, api_key: str, model: str = "") -> str:
    try:
        import anthropic
        from ..models.config import ConfigManager
        if not model:
            model = ConfigManager().config.claude_model
        client = anthropic.Anthropic(api_key=api_key)
        b64 = _image_to_base64(path)
        mime = _get_mime(path)
        msg = client.messages.create(
            model=model,
            max_tokens=_VISION_MAX_TOKENS,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}},
                    {"type": "text", "text": "简要描述这张图片的内容。如果是截图，提取关键文字。如果是表情包，描述画面和可能的含义。30字以内。"}
                ]
            }]
        )
        text = msg.content[0].text if msg.content else ""
        if text:
            log.info(f"Claude Vision: {text[:80]}")
        return text
    except Exception as e:
        log.debug(f"Claude Vision 失败: {e}")
        return ""


def _openai_vision(path: Path, api_key: str, model: str = "") -> str:
    try:
        from openai import OpenAI
        from ..models.config import ConfigManager
        cfg = ConfigManager()
        if not model:
            model = cfg.config.openai_model
        kw = {"api_key": api_key}
        if cfg.config.openai_base_url:
            kw["base_url"] = cfg.config.openai_base_url
        client = OpenAI(**kw)
        b64 = _image_to_base64(path)
        mime = _get_mime(path)
        resp = client.chat.completions.create(
            model=model,
            max_tokens=_VISION_MAX_TOKENS,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    {"type": "text", "text": "简要描述图片内容。30字以内。"}
                ]
            }]
        )
        text = resp.choices[0].message.content if resp.choices else ""
        if text:
            log.info(f"OpenAI Vision: {text[:80]}")
        return text
    except Exception as e:
        log.debug(f"OpenAI Vision 失败: {e}")
        return ""


def _ocr_text(path: Path) -> str:
    """Tesseract OCR 提取图片文字"""
    try:
        from PIL import Image
        import pytesseract
        img = Image.open(path)
        text = pytesseract.image_to_string(img, lang="chi_sim+eng")
        text = text.strip()
        if text:
            log.info(f"OCR: {text[:80]}")
        return text
    except Exception as e:
        log.debug(f"OCR 失败: {e}")
        return ""


def describe_image_base64(image_base64: str, model: str = "",
                          prompt: str = "") -> str:
    """从 base64 编码的图片中识别内容（支持 DeepSeek / OpenAI 视觉）

    Args:
        image_base64: base64 编码的图片数据
        model: 使用的模型（可选）。**只有支持图像理解的模型才能用**——传
               `deepseek-v4-pro` 不会报错，只会返回空 content。
        prompt: 自定义提问（可选）。不传时走"描述这张图"的默认提问；换头像
               闸门要用"这是不是某个角色、是不是真人照片"这类二选一提问，
               所以要能覆盖。**默认值必须保持原样** —— 聊天里发图的解析
               依赖这句话的输出格式。

    Returns:
        图片内容描述
    """
    if not image_base64:
        return ""

    ask = prompt or "请用简短的中文描述这张图片的内容。如果图片中有文字，请提取文字。不要加任何前缀，直接描述。"

    # 检测图片类型
    mime = "image/jpeg"
    if image_base64.startswith("/9j"):
        mime = "image/jpeg"
    elif image_base64.startswith("iVBOR"):
        mime = "image/png"
    elif image_base64.startswith("R0lG"):
        mime = "image/gif"
    elif image_base64.startswith("UklG"):
        mime = "image/webp"

    try:
        import openai
        from ..models.config import ConfigManager
        cfg = ConfigManager()

        # 尝试用 DeepSeek 视觉模型
        # ⚠️ 这里必须用**视觉专用**模型名。DeepSeek 现行只有 deepseek-flash 支持
        #    图像理解；deepseek-v4-pro 传图不报错但返回空 content。
        #    历史上这里写的是 "deepseek-chat"（清单外别名，官方已下线），
        #    所以模型名做成可配置，且在调用方不传时才回落到配置值。
        api_key = cfg.get_api_key("deepseek")
        if api_key:
            try:
                kw = {"api_key": api_key, "base_url": "https://api.deepseek.com"}
                if cfg.config.deepseek_base_url:
                    kw["base_url"] = cfg.config.deepseek_base_url
                client = openai.OpenAI(**kw)
                vision_model = model or getattr(cfg.config, "deepseek_vision_model", "deepseek-flash")
                resp = client.chat.completions.create(
                    model=vision_model,
                    # 预算见 `_VISION_MAX_TOKENS`：deepseek-flash 是推理型，思考链
                    # 先烧 token 再出正文。实测「判断这张图是不是银狼」用掉 446 个
                    # reasoning token，300 时正文被挤成空串（finish_reason=length）。
                    # 2026-10-29 头像闸门、2026-10-30 QQ 收图都栽在这同一个坑。
                    max_tokens=_VISION_MAX_TOKENS,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_base64}"}},
                            {"type": "text", "text": ask},
                        ],
                    }],
                )
                text = (resp.choices[0].message.content or "").strip()
                if text:
                    log.info(f"DeepSeek Vision({vision_model}): {text[:80]}")
                    return text
                log.warning(
                    "DeepSeek Vision(%s) 返回空正文（finish_reason=%s, reasoning=%d tok）"
                    " —— 预算不够或模型不支持图像理解",
                    vision_model,
                    getattr(resp.choices[0], "finish_reason", "?"),
                    len(getattr(resp.choices[0].message, "reasoning_content", "") or ""),
                )
            except Exception as e:
                log.debug(f"DeepSeek Vision 失败: {e}")

        # 回退到 OpenAI
        api_key = cfg.get_api_key("openai")
        if api_key:
            try:
                kw = {"api_key": api_key}
                if cfg.config.openai_base_url:
                    kw["base_url"] = cfg.config.openai_base_url
                client = openai.OpenAI(**kw)
                resp = client.chat.completions.create(
                    model=cfg.config.openai_model,
                    max_tokens=_VISION_MAX_TOKENS,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_base64}"}},
                            {"type": "text", "text": ask},
                        ],
                    }],
                )
                text = (resp.choices[0].message.content or "").strip()
                if text:
                    log.info(f"OpenAI Vision: {text[:80]}")
                    return text
            except Exception as e:
                log.debug(f"OpenAI Vision 失败: {e}")

    except ImportError:
        pass
    except Exception as e:
        log.debug(f"Base64图片识别失败: {e}")

    return ""
