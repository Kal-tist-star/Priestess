"""记忆视图 — 展示AI对用户的学习和记忆

取色只走令牌层(styles.resolved_tokens), 形状走玻璃契约: 卡片认领 #GlassCard、
分组标题认领 #GlassSectionTitle、进度条认领 #GlassProgress —— 三条规则都在
glass_decor.glass_qss 里, 由抽屉内容面的 apply_glass() 下发(本视图不自带玻璃样式,
它只负责认领 objectName)。P3A-5 之前本文件用的是旧 COLORS 色板 + 硬编码 #5A5753,
且全仓从未被实例化过 —— 接进图标栏时一并换了皮。

字号**不走内联表**(P7): QSS 里的 `font-size` 会 polish 进 `font().pixelSize()`, 那是个
**死数** —— 字号设置永远到不了它(实测: 内联写 23px ⇒ 该控件 pixelSize == 23)。四条
正文标签一律 `apply_px_font(...)` 登记, 内联表只留色与底, 保持字号**单写入者**。
顺带把家族拉回无衬线栈: 改前这四条继承的是 Qt 平台默认(本机=宋体), 与同一张卡里
已经是 sans 的标题**混族**; 现在同卡同族。家族这一处是**有意的观感变化**。
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QScrollArea, QFrame, QProgressBar,
)
from PyQt6.QtCore import Qt

from ..services.memory_service import MemoryService
from .styles import apply_px_font, resolved_tokens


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

        tokens = resolved_tokens()
        layout = QVBoxLayout()
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        # 标题 —— 认领 #GlassDrawerTitle(抽屉 chrome 标题的统一契约, 色 = 令牌
        # primary), 与角色/数据/历史三只抽屉的标题同口径; P3A-6 之前这里是
        # #GlassSectionTitle(色 = text_primary), 切角色时不跟着走
        title = QLabel(f"「{self.persona_name}」对你的了解")
        title.setObjectName("GlassDrawerTitle")
        apply_px_font(title, 14, "sans", bold=True)
        layout.addWidget(title)

        # 滚动区域 —— 认领 #GlassScroll: 底透明(露出抽屉内容面的玻璃底),
        # 滚动条由契约统一成 8px 细条(旧的 Qt 原生滚动条在深色皮上很扎眼)
        scroll = QScrollArea()
        scroll.setObjectName("GlassScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        container = QWidget()
        container.setObjectName("memContainer")
        container.setStyleSheet("#memContainer { background:transparent; }")
        scroll_layout = QVBoxLayout(container)
        scroll_layout.setSpacing(8)
        scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        data = self.memory_service._load(self.persona_name)

        # 亲密度
        bond = data.get("bond", 0)
        exchanges = data.get("total_exchanges", 0)
        bond_card = self._card("亲密度", f"{bond:.0f}/100 · 对话{exchanges}轮")
        rel = self._relationship(bond)
        rel_label = QLabel(rel)
        apply_px_font(rel_label, 12, "sans")
        rel_label.setObjectName("memRelLabel")
        rel_label.setStyleSheet(
            f"#memRelLabel {{ color: {tokens['primary']};"
            " background: transparent; }")
        bond_card.layout().addWidget(rel_label)
        bar = QProgressBar()
        bar.setObjectName("GlassProgress")
        bar.setRange(0, 100)
        bar.setValue(int(bond))
        bar.setTextVisible(False)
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
        apply_px_font(ms_label, 12, "sans")
        ms_label.setObjectName("memMilestoneLabel")
        ms_label.setStyleSheet(
            f"#memMilestoneLabel {{ color: {tokens['primary']};"
            " background: transparent; padding: 6px 0; }")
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
            apply_px_font(hint, 13, "sans")
            hint.setObjectName("memHintLabel")
            hint.setStyleSheet(
                f"#memHintLabel {{ color: {tokens['text_hint']};"
                " background: transparent; padding: 20px 0; }")
            scroll_layout.addWidget(hint)

        scroll_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)
        self.setLayout(layout)

    def _card(self, title: str, content: str) -> QFrame:
        """创建一张卡片 —— 底/边框/圆角由 #GlassCard 契约给, 这里只管内容排版"""
        card = QFrame()
        card.setObjectName("GlassCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        title_label = QLabel(title)
        title_label.setObjectName("GlassSectionTitle")
        # 契约原来在这写 `font-weight: 600`。挪进登记只能给 bool —— 而 Qt5 把
        # QSS 的 600 读成 **75**(= QFont.Bold), 登记的 bold=True 也是 75 ⇒
        # **零变化**, 不是"半粗→粗"(700 在 Qt5 里才是 87)。
        # 换掉的是"一个 QFont 两个写入者"这个结构问题。
        apply_px_font(title_label, 12, "sans", bold=True)
        layout.addWidget(title_label)

        content_label = QLabel(content)
        content_label.setWordWrap(True)
        apply_px_font(content_label, 13, "sans")
        content_label.setObjectName("memCardContent")
        content_label.setStyleSheet(
            f"#memCardContent {{ color: {resolved_tokens()['text_primary']};"
            " background: transparent; }")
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
