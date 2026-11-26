"""桌宠组件 — 聊天区情绪反应，支持多角色切换"""
import os
import re
from PyQt6.QtWidgets import QLabel, QGraphicsOpacityEffect
from PyQt6.QtCore import Qt, QTimer, QPropertyAnimation, QEasingCurve
from PyQt6.QtGui import QPixmap
from .dpi import scale_pixmap
from ..utils.path_utils import project_root as _project_root


# ── 淡入淡出 ──────────────────────────────────────────────────
# 渐变走 **QGraphicsOpacityEffect**, 不是 windowOpacity: 桌宠是输入行里的**子控件**
# (不是顶层窗口), Qt 对非顶层直接忽略 setWindowOpacity —— 旧写法是静默空转
# (实测: 写完 `windowOpacity()` 读回仍是 1.0, 抓父控件渲染的像素**逐字节不变**);
# 换成效果器, 同一条实测是 255 -> 75 —— 真渲染。
FADE_IN_MS = 250
FADE_OUT_MS = 400
FADE_IN_FROM = 0.3     # 淡入起点 —— 从全透明起像"闪一下", 从 0.3 起才像"浮现"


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
    # 大肥鱼只有一套帧(assets/pet/dafeiyu/Relax)没有情绪差分 ⇒ 走贴纸那条路但表里
    # 只有一个"默认"键: 所有情绪都落到同一张, 这是素材缺口的**如实**写法, 与凯尔希/
    # 普瑞赛斯的头像模式同一个口径。拿到表情差分后往这张表里加键即可。
    "大肥鱼": ({"默认": "frame_000.png"}, "pet/dafeiyu/Relax"),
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
        # 超时走 _fade_out: 淡到全透明, **但不 hide()** —— 桌宠的槽位留在输入行里。
        # hide() 会让 QHBoxLayout 把它那 48px(+8 间距)让给 input_field, 实测输入框
        # 由 x=68/w=477 跳到 x=12/w=533: 用户正打字时文本框会**当场窜一下**。
        # 淡出保留效果器(见 _start_fade)让它保持不可见, 槽位不动 ⇒ 淡入回来也不窜。
        self._hide_timer.timeout.connect(self._fade_out)

        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_persona(self, persona_name: str):
        """切换角色"""
        if persona_name == self._persona:
            return
        self._persona = persona_name
        # 上一角色排的那次淡出**不能落到新角色头上**。倒计时是"上一次情绪反应"的
        # 尾巴, 而头像档(凯尔希/普瑞赛斯)**没有任何情绪入口** —— react_to_text 与
        # set_emotion 都在首行因 _is_avatar_mode 早退, set_persona 同名又早退 ——
        # 于是定时器一旦跨角色活下来, 头像淡没之后就再没有一条路能把它弄亮。
        # 实测(离屏): 银狼 说一句带"(开心)"的话 → 5s 内切到凯尔希 → 到点淡出 ⇒
        # opacity 恒 0.0, 连"再点一次凯尔希"都没用(同名早退)。
        self._hide_timer.stop()
        self._pixmaps.clear()
        self._is_avatar_mode = False
        # 下面两行是"旧图残留"的两个入口, 缺一个都会看到上一位角色的图(用户报的
        # "输入框左边的人物和当前的角色不符"):
        #  1) _current_emotion 必须一起清 —— 贴纸档的图**只**由 set_emotion("默认")
        #     落地, 而那个函数的守卫是 emotion != self._current_emotion; 上一轮已经
        #     把它设成 "默认" 了, 于是切角色时那行直接早退、从不 setPixmap。实测逐次
        #     切换: 只有 银狼->流萤 和 流萤->银狼 两步的图不变; 头像档(凯尔希/
        #     普瑞赛斯)永远正常, 因为那条分支自己 setPixmap —— 所以症状是"有时对有
        #     时不对", 取决于上一位是不是贴纸档。
        #  2) clear() 兜底: 下面任一分支没落地成功(角色名不在表里、头像文件缺失)时,
        #     标签上不能留着上一位的图。宁可空白也不要错的图。
        self._current_emotion = None
        self.clear()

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
                # 按 dpr 铺物理像素: 控件几何由 setFixedSize(size, size) 定死, 位图
                # 只提供像素 —— 125% 下交 size 大小的位图会被 Qt 插值放大(发虚)。
                px = scale_pixmap(QPixmap(path), self._size, self._size)
                self._pixmaps["__avatar__"] = px
                self.setPixmap(px)
                self.show()
                self._fade_in()
            return

        # 贴纸模式：加载多张情绪图
        for name in set(emap.values()):
            path = os.path.join(base, name)
            if os.path.exists(path):
                px = scale_pixmap(QPixmap(path), self._size, self._size)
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
        if not (filename and filename in self._pixmaps):
            return
        if emotion != self._current_emotion:
            self._current_emotion = emotion
            self.setPixmap(self._pixmaps[filename])
            self._fade_in()             # 换了表情 ⇒ 浮现一次(全亮时从 FADE_IN_FROM 起)
        elif self._is_dimmed():
            # ⚠️ 这一支不能并进上面。"换不换图"与"要不要现身"是两件事: 淡出的收尾是
            # "停在 0 不透明度、**不** hide()"(见 _hide_timer 那段), 于是
            # isVisible() 恒为 True —— 光看可见性分不出"亮着"和"已经淡没了"; 而只按
            # `emotion != _current_emotion` 判断的话, **同一种情绪的连续几条消息**
            # 会全被挡在门外。实测(离屏): 银狼 说过一句带"(开心)"的话、淡出之后再连说
            # 三句"(开心)", 桌宠一直停在 opacity=0.0 —— 就这么一直隐形下去。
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
        eff = self.graphicsEffect()
        # 没有效果器 = 当下是全亮 ⇒ 首次出现要从 FADE_IN_FROM 起(从 1.0 淡到 1.0
        # 等于没动画, 而"图刚加载出来"那一次正是最该浮现的一次)
        start = eff.opacity() if isinstance(eff, QGraphicsOpacityEffect) else FADE_IN_FROM
        self._start_fade(start, 1.0, FADE_IN_MS)

    def _fade_out(self):
        eff = self.graphicsEffect()
        start = eff.opacity() if isinstance(eff, QGraphicsOpacityEffect) else 1.0
        self._start_fade(start, 0.0, FADE_OUT_MS)

    def _is_dimmed(self):
        """当下是不是"已经淡没了" —— 读**载体的真实不透明度**, 不另记一个状态位

        载体有三种形态, 语义各不相同:
          · 没有效果器 = 全亮(淡入收尾会把它摘掉, 见 _start_fade);
          · 有效果器且不透明度 <1 = 正在淡入/淡出中, 或淡出收尾后停在那儿;
          · 有效果器且不透明度 ==1 = 淡入刚起步那一瞬(还没落到动画上)。
        只有第一种算"亮着", 后两种都按"需要现身"处理 —— 淡入途中再补一脚只是接着
        淡到 1.0(不会闪), 而漏掉这一脚就是 set_emotion 里那种**静默隐形**。
        """
        eff = self.graphicsEffect()
        return isinstance(eff, QGraphicsOpacityEffect) and eff.opacity() < 1.0

    def _start_fade(self, start, end, ms):
        """淡入/淡出的**唯一**入口 —— 三件事缺一条都是静默失效

        1. **动画必须挂在 self 上**: `QPropertyAnimation(target, prop)` 的第一参是
           **target 不是 parent**, 写成局部变量则出函数即被 GC、C++ 对象一起没 ——
           `finished` 永不触发。这个坑 `glass_drawer.py:178-181` 早有白纸黑字。
        2. **必须用 QGraphicsOpacityEffect**: 见文件头常量区那条实测。
        3. **淡入收尾要摘掉效果器**: 留着它每次重绘都多走一趟离屏合成, 而桌宠是
           24fps 逐帧画的。淡出收尾**不能摘** —— 摘掉等于把不透明度重置回 1,
           桌宠会当场弹回来。
        """
        prev = getattr(self, "_fade_anim", None)
        if prev is not None:
            prev.stop()                     # 高频触发时别让两支动画抢同一个属性
            prev.deleteLater()              # ⚠️ 动画挂在 self 名下(第 239 行 parent=self
                                            # 是为了保活) ⇒ 不显式回收就**每淡一次积一个**

        eff = QGraphicsOpacityEffect(self)
        eff.setOpacity(start)
        self.setGraphicsEffect(eff)         # 顶掉上一支的效果器(Qt 负责销毁旧的)

        anim = QPropertyAnimation(eff, b"opacity", self)    # parent=self ⇒ 保活
        self._fade_anim = anim
        anim.setDuration(ms)
        anim.setStartValue(start)
        anim.setEndValue(end)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic if end > start
                            else QEasingCurve.Type.InCubic)

        def _done():
            # 先摘引用再拆效果器: 留着 `self._fade_anim` 指着已拆的 C++ 对象,
            # 下一支动画的 prev.stop() 就会落到它身上
            self._fade_anim = None
            if end >= 1.0:
                self.setGraphicsEffect(None)
            anim.deleteLater()  # 淡出一收尾这支动画就没人再引用了(上一行已摘), 而它是
                                # self 的子对象 ⇒ 不回收就一直挂在 self 名下(实测: 淡 4
                                # 次积 4 个 QPropertyAnimation, 直到进程结束)

        anim.finished.connect(_done)
        anim.start()
