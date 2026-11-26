"""Refresh existing message widgets without replacing their reading state."""

from PyQt6.QtGui import QTextCursor
from PyQt6.QtWidgets import QLabel, QPushButton, QWidget

from .chat_widgets import AiBubble, AvatarLabel
from .design_tokens import FONT_SIZES
from .glass_decor import apply_glass
from .styles import color_alpha, px_font, px_mono_font, resolved_tokens


def style_load_more_button(button, tokens=None):
    """Shared appearance for both new and retained history controls."""
    tok = tokens if tokens is not None else resolved_tokens()
    button.setFont(px_mono_font(FONT_SIZES["sub"]))
    button.setStyleSheet(f"""
        QPushButton#loadMoreBtn {{
            background: {color_alpha(tok['primary'], 8)};
            color: {tok['text_hint']};
            border: 1px solid {tok['border']};
            border-radius: 14px;
            padding: 6px 20px;
        }}
        QPushButton#loadMoreBtn:hover {{
            color: {tok['primary']};
            border-color: {color_alpha(tok['primary'], 30)};
            background: {color_alpha(tok['primary'], 15)};
        }}
    """)


def refresh_message_theme(view):
    """Reapply token colors, retaining rows, selections and transient notices.

    The caller owns scroll anchoring. This function neither reloads the session
    nor changes the message range, input text, selection focus or scroll policy.
    """
    from ..utils.markdown_renderer import get_theme_markdown_colors, render_markdown

    tok = resolved_tokens()
    apply_glass(view.msg_container)
    colors = get_theme_markdown_colors()
    for i in range(view.msg_layout.count()):
        row = view.msg_layout.itemAt(i).widget()
        if row is None:
            continue
        bubbles = [w for w in row.findChildren(QWidget)
                   if hasattr(w, "_msg_content")]
        for bubble in bubbles:
            bubble.setFont(px_font(FONT_SIZES["body"]))
            if isinstance(bubble, AiBubble):
                cursor = bubble.textCursor()
                anchor, position = cursor.anchor(), cursor.position()
                content = bubble._display_content
                html = render_markdown(content, colors)
                html = (html.replace('<body>', '<body style="line-height:1.6;">')
                        if '<body>' in html else
                        f'<body style="line-height:1.6;">{html}</body>')
                bubble.setHtml(html)
                # setHtml resets the cursor; preserve selection direction too.
                last = max(0, bubble.document().characterCount() - 1)
                restored = bubble.textCursor()
                restored.setPosition(min(anchor, last))
                restored.setPosition(min(position, last),
                                     QTextCursor.MoveMode.KeepAnchor)
                bubble.setTextCursor(restored)
            elif isinstance(bubble, QLabel):
                bubble.setMinimumHeight(bubble.fontMetrics().height() + 18)
        if bubbles:
            role = bubbles[0]._msg_role
            for avatar in row.findChildren(AvatarLabel):
                avatar._bg_color = (tok['bubble_me_stops'][0]
                                    if role == 'user' else tok['primary'])
                avatar.update()

    for widget in view.msg_container.findChildren(QWidget):
        name = widget.objectName()
        if name == 'GlassBubbleTime':
            widget.setFont(px_mono_font(FONT_SIZES['hint']))
        elif name == 'timeSepLabel':
            widget.setFont(px_mono_font(FONT_SIZES['hint']))
            widget.setStyleSheet(
                f"#timeSepLabel {{ color: {tok['text_hint']}; background: transparent; "
                "border: none; padding: 0 8px; }")
        elif name == 'timeSepLineL':
            widget.setStyleSheet(f"#timeSepLineL {{ background: {tok['border']}; }}")
        elif name == 'timeSepLineR':
            widget.setStyleSheet(f"#timeSepLineR {{ background: {tok['border']}; }}")
        elif name == 'loadMoreBtn' and isinstance(widget, QPushButton):
            style_load_more_button(widget, tok)
        elif name == 'systemNote':
            widget.setFont(px_font(FONT_SIZES['sub']))
            widget.setStyleSheet(
                f"#systemNote {{ color:{tok['text_hint']};background:transparent; }}")
        elif name == 'milestoneCard':
            widget.setStyleSheet(f"""
                #milestoneCard {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                        stop:0 {color_alpha(tok['primary'], 15)},
                        stop:0.5 {color_alpha(tok['primary'], 15)},
                        stop:1 {color_alpha(tok['primary'], 15)});
                    border: 1px solid {color_alpha(tok['primary'], 30)};
                    border-radius: 16px;
                    padding: 6px 16px;
                }}
            """)
        elif name == 'milestoneText':
            widget.setFont(px_mono_font(FONT_SIZES['hint']))
            widget.setStyleSheet(
                f"#milestoneText {{ color: {tok['primary']}; background: transparent; "
                "border: none; font-weight: bold; }")
        elif name == 'milestoneIcon':
            widget.setFont(px_mono_font(FONT_SIZES['body']))
