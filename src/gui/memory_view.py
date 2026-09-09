"""记忆视图 — 展示AI对用户的学习和记忆"""

from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QScrollArea, QFrame, QProgressBar, QSizePolicy
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont

from ..services.memory_service import MemoryService
from .styles import (
    COLORS, FONTS, get_theme_colors, theme, mono_font, sans_font,
    get_progress_bar_style,
)


class MemoryView(QWidget):
    """记忆视图 — 展示当前人设对用户的学习成果"""

    def __init__(self, persona_name: str = "", theme: str = "dark"):
        super().__init__()
        self.persona_name = persona_name
        self.theme = theme
        self.memory_service = MemoryService()
        self.init_ui()

    def init_ui(self):
        self._build_ui()

    def _build_ui(self):
        """构建记忆界面"""
        # 清除旧布局
        old = self.layout()
        if old:
            QWidget().setLayout(old)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        # 标题
        title = QLabel(f"「{self.persona_name}」对你的了解")
        title.setObjectName("memoryTitle")
        layout.addWidget(title)

        # 滚动区域
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        container = QWidget()
        scroll_layout = QVBoxLayout(container)
        scroll_layout.setSpacing(8)
        scroll_layout.setAlignment(Qt.AlignTop)

        data = self.memory_service._load(self.persona_name)

        # 亲密度
        bond = data.get("bond", 0)
        exchanges = data.get("total_exchanges", 0)
        bond_card = self._card("亲密度", f"{bond:.0f}/100 · 对话{exchanges}轮")
        rel = self._relationship(bond)
        rel_label = QLabel(rel)
        rel_label.setStyleSheet(f"font-size: 12px; color: {COLORS['violet']}; background: transparent;")
        bond_card.layout().addWidget(rel_label)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(int(bond))
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        bar.setStyleSheet(get_progress_bar_style())
        bond_card.layout().addWidget(bar)
        scroll_layout.addWidget(bond_card)

        # 成长里程碑
        if exchanges >= 100:
            milestone = "🏆 无话不谈——你们已交流超过100轮，AI对你有了深刻的理解"
        elif exchanges >= 50:
            milestone = "🌟 深厚友谊——50轮对话，AI对你的了解越来越深"
        elif exchanges >= 20:
            milestone = "🌱 日益熟悉——已交流20轮，AI开始了解你的习惯"
        elif exchanges >= 10:
            milestone = "💫 初识阶段——10轮对话，AI记住了一些关于你的事"
        elif exchanges >= 5:
            milestone = "✨ 刚刚开始——AI正在认识你"
        else:
            milestone = "——等待第一次对话——"
        ms_label = QLabel(milestone)
        ms_label.setWordWrap(True)
        ms_label.setStyleSheet(f"font-size: 12px; color: {COLORS['violet_glow']}; background: transparent; padding: 6px 0;")
        scroll_layout.addWidget(ms_label)

        # 已知事实
        facts = data.get("facts", [])
        if facts:
            # 兼容新旧格式
            if isinstance(facts[0], dict):
                fact_strs = [f"• {f['text']} (×{f.get('count', 1)})" for f in facts[-10:]]
            else:
                fact_strs = [f"• {f}" for f in facts[-10:]]
            facts_card = self._card("关于你", "\n".join(fact_strs))
            scroll_layout.addWidget(facts_card)

        # 情绪分布
        emotions = data.get("emotions", {})
        if emotions:
            sorted_emo = sorted(emotions.items(), key=lambda x: -x[1])[:6]
            total = sum(e[1] for e in sorted_emo) or 1
            emo_lines = []
            for name, count in sorted_emo:
                pct = count / total * 100
                bar_len = int(pct / 5)
                emo_lines.append(f"{name}: {'█' * bar_len}{'░' * (20 - bar_len)} {count}次")
            emo_card = self._card("情绪分布", "\n".join(emo_lines))
            scroll_layout.addWidget(emo_card)

        # 偏好
        prefs = data.get("preferences", {})
        if prefs:
            if isinstance(prefs, dict):
                pref_items = list(prefs.items())
            else:
                pref_items = [(p.get("key", p.get("text", "")), p.get("value", p.get("count", ""))) for p in prefs]
            pref_lines = [f"• {k}: {v}" for k, v in pref_items[:8]]
            pref_card = self._card("偏好", "\n".join(pref_lines))
            scroll_layout.addWidget(pref_card)

        # 最近对话摘要
        history = data.get("history", [])
        if history:
            hist_lines = []
            for h in history[-5:]:
                time_str = h.get("time", "")[:16].replace("T", " ")
                emoji = {"开心": "😊", "难过": "😢", "生气": "😠", "惊讶": "😲", "期待": "🤩", "疲惫": "😴", "感激": "🙏", "好奇": "🤔", "决心": "💪"}.get(h.get("emotion", ""), "")
                hist_lines.append(f"{emoji} [{time_str}] {h['user'][:50]}")
            hist_card = self._card("最近对话", "\n".join(hist_lines))
            scroll_layout.addWidget(hist_card)

        # 无数据提示
        if exchanges == 0:
            hint = QLabel("开始聊天吧！AI会逐渐了解你，记住你说过的话、你的喜好和习惯。")
            hint.setWordWrap(True)
            hint.setStyleSheet("font-size: 13px; color: #5A5753; background: transparent; padding: 20px 0;")
            scroll_layout.addWidget(hint)

        scroll_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)
        self.setLayout(layout)

    def _card(self, title: str, content: str) -> QFrame:
        """创建一张卡片"""
        c = get_theme_colors(self.theme)
        card = QFrame()
        card.setStyleSheet(f"""
            QFrame {{
                background: {c['bg_card']};
                border: 1px solid {c['border']};
                border-radius: 8px;
                padding: 10px 14px;
            }}
        """)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setStyleSheet(f"""
            font-size: 12px; font-weight: 600; color: {c['text_secondary']};
            background: transparent; padding-bottom: 2px;
        """)
        layout.addWidget(title_label)

        content_label = QLabel(content)
        content_label.setWordWrap(True)
        content_label.setStyleSheet(f"""
            font-size: 13px; color: {c['text_primary']}; background: transparent;
            line-height: 1.6;
        """)
        layout.addWidget(content_label)

        card.setLayout(layout)
        return card

    def _relationship(self, bond: float) -> str:
        if bond >= 80:
            return "💎 灵魂伴侣"
        elif bond >= 60:
            return "💜 亲密挚友"
        elif bond >= 30:
            return "💛 熟悉好友"
        elif bond >= 10:
            return "💚 初识朋友"
        else:
            return "🤍 初次相识"

    def refresh(self, persona_name: str, theme: str = None):
        """刷新记忆展示"""
        self.persona_name = persona_name
        if theme:
            self.theme = theme
        self._build_ui()

    def apply_theme(self, theme: str):
        """应用主题"""
        self.theme = theme
        self._build_ui()
