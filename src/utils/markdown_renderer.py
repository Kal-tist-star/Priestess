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
    """获取基础字体大小"""
    try:
        from ..gui.styles import get_base_font_size
        return get_base_font_size()
    except Exception:
        return 13


def get_theme_markdown_colors() -> dict:
    """从当前主题生成 Markdown 渲染色值——深色/浅色自适应"""
    try:
        from ..gui.styles import theme
        t = theme()
        is_dark = t.scanline_enabled  # night theme has scanline_enabled=True
    except Exception:
        is_dark = True

    if is_dark:
        return {
            "code_bg": "#1e1e2e",
            "code_text": "#cdd6f4",
            "code_border": "#313244",
            "link_color": "#89b4fa",
            "quote_border": "#6c7086",
            "quote_bg": "#1e1e2e",
            "heading_color": "#cba6f7",
            "hr_color": "#45475a",
            "list_bullet": "#a6e3a1",
        }
    else:
        return {
            "code_bg": "#f5f0ff",
            "code_text": "#4a4458",
            "code_border": "#d8d0f0",
            "link_color": "#6c5ce7",
            "quote_border": "#b8b0d8",
            "quote_bg": "#f0ecff",
            "heading_color": "#6c5ce7",
            "hr_color": "#d8d0f0",
            "list_bullet": "#6c5ce7",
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
        theme_colors = {
            "code_bg": "#1e1e2e",
            "code_text": "#cdd6f4",
            "code_border": "#313244",
            "link_color": "#89b4fa",
            "quote_border": "#6c7086",
            "quote_bg": "#1e1e2e",
            "heading_color": "#cba6f7",
            "hr_color": "#45475a",
            "list_bullet": "#a6e3a1",
        }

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
            f'color:#f38ba8;padding:1px 6px;border-radius:4px;'
            f'font-family:Consolas,monospace;font-size:{base - 1}px;">'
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
            f'<div style="font-size:{base - 2}px;color:#6c7086;padding:6px 12px 0 12px;'
            f'font-family:Consolas,monospace;">{escape(lang)}</div>'
        )

    return (
        f'<div style="background:{theme_colors["code_bg"]};'
        f'border:1px solid {theme_colors["code_border"]};'
        f'border-radius:8px;margin:6px 0;overflow:hidden;">'
        f'{lang_label}'
        f'<pre style="margin:0;padding:8px 12px;overflow-x:auto;'
        f'font-family:Consolas,monospace;font-size:{base - 1}px;'
        f'color:{theme_colors["code_text"]};'
        f'white-space:pre-wrap;word-wrap:break-word;">'
        f'{code}</pre></div>'
    )
