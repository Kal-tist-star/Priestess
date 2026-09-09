"""桌宠组件 — 聊天区情绪反应，支持多角色切换"""
import os
import re
from PyQt5.QtWidgets import QLabel
from PyQt5.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve
from PyQt5.QtGui import QPixmap
from ..utils.path_utils import project_root as _project_root


# ============================================================
#  各角色情绪 → 图片映射
# ============================================================

_EMOTION_KEYS = [
    "开心", "高兴",
    "生气", "愤怒",
    "伤心", "悲伤", "难过",
    "惊讶", "震惊",
    "害羞",
    "思考", "困惑", "认真",
    "得意", "兴奋",
    "害怕", "恐惧", "无语",
    "爱", "喜欢",
]

_SILVERWOLF_MAP = {
    "开心": "Sticker PPG 27 Silver Wolf LV.999 01.png",
    "高兴": "Sticker PPG 27 Silver Wolf LV.999 01.png",
    "得意": "Sticker PPG 27 Silver Wolf LV.999 02.png",
    "兴奋": "Sticker PPG 27 Silver Wolf LV.999 02.png",
    "爱": "Sticker PPG 19 Silver Wolf 01.png",
    "喜欢": "Sticker PPG 19 Silver Wolf 01.png",
    "害羞": "Sticker PPG 19 Silver Wolf 01.png",
    "生气": "Sticker PPG 02 Silver Wolf 01.png",
    "愤怒": "Sticker PPG 02 Silver Wolf 01.png",
    "伤心": "Sticker PPG 04 Silver Wolf 02.png",
    "悲伤": "Sticker PPG 04 Silver Wolf 02.png",
    "难过": "Sticker PPG 04 Silver Wolf 02.png",
    "害怕": "Sticker PPG 27 Silver Wolf LV.999 04.png",
    "恐惧": "Sticker PPG 27 Silver Wolf LV.999 04.png",
    "无语": "Sticker PPG 27 Silver Wolf LV.999 04.png",
    "惊讶": "Sticker PPG 04 Silver Wolf 01.png",
    "震惊": "Sticker PPG 04 Silver Wolf 01.png",
    "思考": "Sticker PPG 27 Silver Wolf LV.999 03.png",
    "困惑": "Sticker PPG 27 Silver Wolf LV.999 03.png",
    "认真": "Sticker PPG 27 Silver Wolf LV.999 03.png",
    "默认": "Sticker PPG 27 Silver Wolf LV.999 01.png",
}

# 流萤 — 4 张 Pom-Pom Gallery Set 15
_FIREFLY_MAP = {
    "开心": "Sticker PPG 15 Firefly 01.png",
    "高兴": "Sticker PPG 15 Firefly 01.png",
    "得意": "Sticker PPG 15 Firefly 02.png",
    "兴奋": "Sticker PPG 15 Firefly 02.png",
    "惊讶": "Sticker PPG 15 Firefly 03.png",
    "震惊": "Sticker PPG 15 Firefly 03.png",
    "害羞": "Sticker PPG 15 Firefly 01.png",
    "爱": "Sticker PPG 15 Firefly 02.png",
    "喜欢": "Sticker PPG 15 Firefly 02.png",
    "生气": "Sticker PPG 15 Firefly 04.png",
    "愤怒": "Sticker PPG 15 Firefly 04.png",
    "伤心": "Sticker PPG 15 Firefly 04.png",
    "悲伤": "Sticker PPG 15 Firefly 04.png",
    "难过": "Sticker PPG 15 Firefly 04.png",
    "害怕": "Sticker PPG 15 Firefly 04.png",
    "恐惧": "Sticker PPG 15 Firefly 04.png",
    "无语": "Sticker PPG 15 Firefly 04.png",
    "思考": "Sticker PPG 15 Firefly 03.png",
    "困惑": "Sticker PPG 15 Firefly 03.png",
    "认真": "Sticker PPG 15 Firefly 03.png",
    "默认": "Sticker PPG 15 Firefly 01.png",
}

PERSONA_MAPS = {
    "银狼": (_SILVERWOLF_MAP, "chibi"),
    "流萤": (_FIREFLY_MAP, "chibi"),
    "凯尔希": ({"默认": "__avatar__"}, "avatars"),
    "普瑞赛斯": ({"默认": "__avatar__"}, "avatars"),
}

_EMOTION_PATTERN = re.compile(r'[（(]([^）)]+)[）)]')
_AVATAR_FILES = {
    "银狼": "silver_wolf.png",
    "流萤": "flare.png",
    "凯尔希": "kelsier.png",
    "普瑞赛斯": "puresis.png",
}


class ChibiPet(QLabel):
    """桌宠 — 根据角色和情绪切换图片"""

    def __init__(self, parent=None, size=100):
        super().__init__(parent)
        self._size = size
        self._pixmaps = {}
        self._current_emotion = None
        self._persona = None
        self._is_avatar_mode = False

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)

        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignCenter)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_persona(self, persona_name: str):
        """切换角色"""
        if persona_name == self._persona:
            return
        self._persona = persona_name
        self._pixmaps.clear()
        self._is_avatar_mode = False

        info = PERSONA_MAPS.get(persona_name)
        if info is None:
            self.hide()
            return

        emap, folder = info
        base = str(_project_root() / "assets" / folder)

        if "__avatar__" in emap.values():
            # 头像模式：只加载一张头像图
            self._is_avatar_mode = True
            avatar_file = _AVATAR_FILES.get(persona_name, "")
            path = os.path.join(base, avatar_file)
            if os.path.exists(path):
                px = QPixmap(path).scaled(
                    self._size, self._size,
                    Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                self._pixmaps["__avatar__"] = px
                self.setPixmap(px)
                self.show()
                self._fade_in()
            return

        # 贴纸模式：加载多张情绪图
        for name in set(emap.values()):
            path = os.path.join(base, name)
            if os.path.exists(path):
                px = QPixmap(path).scaled(
                    self._size, self._size,
                    Qt.KeepAspectRatio, Qt.SmoothTransformation
                )
                self._pixmaps[name] = px

        if self._pixmaps:
            self.set_emotion("默认")
            self.show()

    def set_emotion(self, emotion: str):
        if self._is_avatar_mode:
            return
        info = PERSONA_MAPS.get(self._persona or "")
        if info is None:
            return
        emap = info[0]
        filename = emap.get(emotion, emap.get("默认", ""))
        if filename and filename in self._pixmaps and emotion != self._current_emotion:
            self._current_emotion = emotion
            self.setPixmap(self._pixmaps[filename])
            self._fade_in()

    def react_to_text(self, text: str):
        """解析文本中的情绪词并切换表情"""
        if self._is_avatar_mode:
            return
        matches = _EMOTION_PATTERN.findall(text)
        if matches:
            emotion = matches[-1]
            info = PERSONA_MAPS.get(self._persona or "")
            if info and emotion in info[0]:
                self.set_emotion(emotion)
                self._hide_timer.start(5000)

    def _fade_in(self):
        self.show()
        anim = QPropertyAnimation(self, b"windowOpacity")
        anim.setDuration(250)
        anim.setStartValue(0.3)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.start()

    def _fade_out(self):
        anim = QPropertyAnimation(self, b"windowOpacity")
        anim.setDuration(400)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setEasingCurve(QEasingCurve.InCubic)
        anim.finished.connect(self.hide)
        anim.start()
