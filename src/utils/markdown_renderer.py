"""Markdown → HTML 渲染器 — 用于聊天气泡

支持：
- 标题 (# ## ###)
- 加粗 (**text** / __text__)
- 斜体 (*text* / _text_)
- 行内代码 (`code`)
- 代码块 (```language ... ```)
- 链接 ([text](url))
- 无序列表 (- item / * item)
- 有序列表 (1. item)
- 引用 (> text)
- 分隔线 (--- / ***)
- 删除线 (~~text~~)
"""

import re
from html import escape


def _get_base_font_size():
    """**正文档位**字号(px) —— 走聊天区唯一出口 styles.chat_font_px()

    ⚠️ 返回值语义是"正文档(sub)的像素值", 不再等于"用户设置里的基础字号":
    它已经过 DESIGN_BASE_PX 缩放。而下面几处拿它当**基准**做相对偏移 ——
    标题 +5/+3/+1、行内 code -1、另有 -2 的用法 —— 所以本函数一旦换成别的档位
    (比如 hint), 标题与代码块的字号会跟着整体漂移, 且不会有任何断言变红。
    要改档位就同时审这两处偏移。

    P3C-2: 这个值原先直接取 get_base_font_size()(用户字号原值)。数值一样
    (chat_font_px 就是"令牌 sub 值 × 用户缩放"), 但来源必须收敛成一个出口 ——
    否则气泡 QSS 与正文 HTML 各拿各的, 又是一次"三套尺子"。
    """
    try:
        from ..gui.design_tokens import FONT_SIZES as _FS
        from ..gui.styles import chat_font_px
        return chat_font_px(_FS["body"])
    except Exception:
        # 兜底值只能写字面量: 走到这里正是因为 gui 侧 import 不了,
        # 再引用 design_tokens.DESIGN_BASE_PX 是把同一根链子再接回去。
        return 15


_HEX_RE = re.compile(r"#([0-9a-fA-F]{6})")
_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)")


def _to_rgb(color: str) -> tuple:
    """颜色字符串 → (r, g, b, alpha); 支持 #RRGGBB 与 rgb()/rgba()"""
    m = _HEX_RE.fullmatch(color)
    if m:
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = _RGBA_RE.fullmatch(color)
    if m:
        alpha = float(m.group(4)) if m.group(4) else 1.0
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)), alpha)
    raise ValueError(f"无法解析的颜色: {color!r}")


def _opaque(color: str, backdrop) -> str:
    """把半透明色压到底色上, 返回不透明 #RRGGBB

    令牌层深色底座的 bg_input/bg_card 是 rgba(255,255,255,0.06) 这类半透明值
    (为 QSS 插值设计)。这里需要实色有两个理由:
      1. 代码块底是对比度门禁的参照面, contrast_ratio 只接受 #RRGGBB;
      2. 压出来的实色 == Qt 把半透明底逐层混合后的观感, 免得肉眼再猜一次。
    backdrop 传已不透明的令牌(如 bg_start 画布底), 链条到此为止。
    """
    fg = _to_rgb(color)
    if fg[3] >= 1.0:
        return color
    bg = _to_rgb(backdrop)
    return "#%02x%02x%02x" % tuple(
        round(fg[3] * fg[i] + (1 - fg[3]) * bg[i]) for i in range(3)
    )


def get_theme_markdown_colors() -> dict:
    """从令牌层生成 Markdown 渲染色值

    P3B 之前这里是两张写死的表(深色 9 个 Catppuccin 色 / 浅色 9 个固定银狼紫),
    且深浅判断借的是扫描线开关 —— 而两套主题该开关恒为 False(P2 起扫描线全关),
    于是**深色档一直拿浅色配色**。现在改成: 判据用令牌层的模式, 色值全部取自令牌。

    行内 code 的文字色用 code_text(= text_primary) 而非 link_color: 角色主色压在
    bg_input 上, 浅色档流萤/凯尔希只有 3.34, 够不上正文级 4.5(见 test_chat_glass)。
    行内 code 靠背景/边框与正文区分, 不靠文字色。
    """
    from ..gui import styles
    t = styles.resolved_tokens()
    p = t["primary"]
    return {
        # 代码块底 = "凹面"语义。v2 墨空后深色档若沿用 bg_input(白纱)压 bg_start,
        # 会把代码块抬到和角色主色几乎同亮度(银狼 link 对 code_bg 只有 2.44,
        # 3.0 门禁红) —— 深色档改黑纱压 bg_end(比气泡更暗一档, 主色对比 4.5+,
        # 五角色全过); 浅色档维持原配方(纸窗上 bg_input 实心压 bg_start)。
        "code_bg": (_opaque("rgba(0,0,0,0.25)", t["bg_end"]) if t["mode"] == "dark"
                    else _opaque(t["bg_input"], t["bg_start"])),
        "code_text": t["text_primary"],
        "code_border": t["border"],
        "text_secondary": t["text_secondary"],   # 代码块语言标签等弱化前景色
        "link_color": p,
        "quote_border": t["border"],
        "quote_bg": t["bg_hover"],
        "heading_color": p,
        "hr_color": t["border_soft"],
        "list_bullet": p,
    }


def render_markdown(text: str, theme_colors: dict = None) -> str:
    """将 Markdown 文本转换为 HTML

    Args:
        text: Markdown 文本
        theme_colors: 主题色字典（可选，用于代码块高亮）

    Returns:
        HTML 字符串
    """
    if not text:
        return ""

    # 默认主题色
    if theme_colors is None:
        theme_colors = get_theme_markdown_colors()

    lines = text.split('\n')
    html_parts = []
    in_code_block = False
    code_lang = ""
    code_lines = []
    in_list = False
    list_type = None  # 'ul' or 'ol'

    for line in lines:
        # 代码块开始/结束
        if line.strip().startswith('```'):
            if in_code_block:
                # 结束代码块
                code_content = escape('\n'.join(code_lines))
                html_parts.append(_render_code_block(code_content, code_lang, theme_colors))
                code_lines = []
                code_lang = ""
                in_code_block = False
            else:
                # 开始代码块
                if in_list:
                    html_parts.append(f"</{list_type}>")
                    in_list = False
                in_code_block = True
                code_lang = line.strip()[3:].strip()
            continue

        if in_code_block:
            code_lines.append(line)
            continue

        # 空行
        if not line.strip():
            if in_list:
                html_parts.append(f"</{list_type}>")
                in_list = False
            html_parts.append("<br>")
            continue

        # 标题
        heading_match = re.match(r'^(#{1,3})\s+(.+)$', line)
        if heading_match:
            if in_list:
                html_parts.append(f"</{list_type}>")
                in_list = False
            level = len(heading_match.group(1))
            content = _render_inline(heading_match.group(2), theme_colors)
            base = _get_base_font_size()
            font_sizes = {1: f"{base + 5}px", 2: f"{base + 3}px", 3: f"{base + 1}px"}
            html_parts.append(
                f'<div style="font-size:{font_sizes[level]};font-weight:700;'
                f'color:{theme_colors["heading_color"]};margin:8px 0 4px 0;">'
                f'{content}</div>'
            )
            continue

        # 分隔线
        if re.match(r'^[-*_]{3,}\s*$', line):
            if in_list:
                html_parts.append(f"</{list_type}>")
                in_list = False
            html_parts.append(
                f'<hr style="border:none;border-top:1px solid {theme_colors["hr_color"]};margin:8px 0;">'
            )
            continue

        # 引用
        if line.startswith('>'):
            if in_list:
                html_parts.append(f"</{list_type}>")
                in_list = False
            quote_text = _render_inline(line[1:].strip(), theme_colors)
            html_parts.append(
                f'<div style="border-left:3px solid {theme_colors["quote_border"]};'
                f'padding:4px 12px;margin:4px 0;background:{theme_colors["quote_bg"]};'
                f'border-radius:0 6px 6px 0;color:{theme_colors["code_text"]};">'
                f'{quote_text}</div>'
            )
            continue

        # 无序列表
        ul_match = re.match(r'^[\-\*]\s+(.+)$', line)
        if ul_match:
            if not in_list or list_type != 'ul':
                if in_list:
                    html_parts.append(f"</{list_type}>")
                html_parts.append('<ul style="margin:4px 0;padding-left:20px;">')
                in_list = True
                list_type = 'ul'
            content = _render_inline(ul_match.group(1), theme_colors)
            html_parts.append(
                f'<li style="margin:2px 0;">{content}</li>'
            )
            continue

        # 有序列表
        ol_match = re.match(r'^(\d+)\.\s+(.+)$', line)
        if ol_match:
            if not in_list or list_type != 'ol':
                if in_list:
                    html_parts.append(f"</{list_type}>")
                html_parts.append('<ol style="margin:4px 0;padding-left:20px;">')
                in_list = True
                list_type = 'ol'
            content = _render_inline(ol_match.group(2), theme_colors)
            html_parts.append(
                f'<li style="margin:2px 0;">{content}</li>'
            )
            continue

        # 普通段落
        if in_list:
            html_parts.append(f"</{list_type}>")
            in_list = False
        content = _render_inline(line, theme_colors)
        html_parts.append(f'<div style="margin:2px 0;">{content}</div>')

    # 关闭未关闭的列表
    if in_list:
        html_parts.append(f"</{list_type}>")

    # 关闭未关闭的代码块
    if in_code_block and code_lines:
        code_content = escape('\n'.join(code_lines))
        html_parts.append(_render_code_block(code_content, code_lang, theme_colors))

    # 包装整个内容，设置基础字体大小
    base = _get_base_font_size()
    content = '\n'.join(html_parts)
    return f'<div style="font-size:{base}px;line-height:1.5;">{content}</div>'


def _render_inline(text: str, theme_colors: dict) -> str:
    """渲染行内 Markdown 元素"""
    # 转义 HTML（但保留已有的 HTML 标签）
    text = escape(text)

    # 行内代码
    base = _get_base_font_size()
    text = re.sub(
        r'`([^`]+)`',
        lambda m: (
            f'<code style="background:{theme_colors["code_bg"]};'
            f'color:{theme_colors["code_text"]};padding:1px 6px;border-radius:4px;'
            f'font-family:JetBrains Mono,Consolas,monospace;font-size:{base - 1}px;">'
            f'{m.group(1)}</code>'
        ),
        text
    )

    # 加粗
    text = re.sub(
        r'\*\*(.+?)\*\*|__(.+?)__',
        lambda m: f'<b>{m.group(1) or m.group(2)}</b>',
        text
    )

    # 斜体
    text = re.sub(
        r'\*(.+?)\*|_(.+?)_',
        lambda m: f'<i>{m.group(1) or m.group(2)}</i>',
        text
    )

    # 删除线
    text = re.sub(
        r'~~(.+?)~~',
        lambda m: f'<s>{m.group(1)}</s>',
        text
    )

    # 链接
    text = re.sub(
        r'\[([^\]]+)\]\(([^)]+)\)',
        lambda m: (
            f'<a href="{m.group(2)}" style="color:{theme_colors["link_color"]};'
            f'text-decoration:none;">{m.group(1)}</a>'
        ),
        text
    )

    return text


def _render_code_block(code: str, lang: str, theme_colors: dict) -> str:
    """渲染代码块"""
    base = _get_base_font_size()
    lang_label = ""
    if lang:
        lang_label = (
            # P3B-5 订正: 语言标签按计划取 quote_border(即 border 令牌), 目检实测对比
            # 只有深色 1.43 / 浅色 1.12 —— 边框色当文字色用, 浅色档完全看不见(旧值是一
            # 支看得见的静音灰, 属回归)。改用同样弱化但可读的 text_secondary:
            # 深色 9.32 / 浅色 6.82(对 code_bg —— 标签实际的底; 旧稿的"深色 10.6"
            # 是 text_secondary 对 bg_start 的值, "浅色 8.6" 两处都复现不出)。
            # quote_border 仍留给引用块左边框(那里语义正确)。
            f'<div style="font-size:{base - 2}px;color:{theme_colors["text_secondary"]};'
            f'padding:6px 12px 0 12px;'
            f'font-family:JetBrains Mono,Consolas,monospace;">{escape(lang)}</div>'
        )

    return (
        f'<div style="background:{theme_colors["code_bg"]};'
        f'border:1px solid {theme_colors["code_border"]};'
        f'border-radius:8px;margin:6px 0;overflow:hidden;">'
        f'{lang_label}'
        f'<pre style="margin:0;padding:8px 12px;overflow-x:auto;'
        f'font-family:JetBrains Mono,Consolas,monospace;font-size:{base - 1}px;'
        f'color:{theme_colors["code_text"]};'
        f'white-space:pre-wrap;word-wrap:break-word;">'
        f'{code}</pre></div>'
    )
