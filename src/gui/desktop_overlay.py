"""桌面宠物覆盖层 — 参考 N.E.K.O. 的桌面精灵

可拖拽、可交互、会动的桌面小精灵。

功能:
  - 始终在桌面最上层
  - 可拖拽移动（拎起来就在原地走）
  - 双击回到聊天窗口
  - 右键菜单（聊天/最小化/退出）
  - 自动切换表情
  - 点击互动反应
  - **闲置状态机**: 30 秒没人管就坐下、90 秒睡着, 一碰就醒（见 _rest_anim）

用法:
    from .desktop_overlay import DesktopOverlay
    pet = DesktopOverlay(persona="银狼")
    pet.show()
"""

import os
import random
import time
from PyQt6.QtWidgets import (
    QWidget, QLabel, QMenu, QVBoxLayout, QGraphicsDropShadowEffect,
)
from PyQt6.QtCore import Qt, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap, QColor, QFontMetrics

from ..utils.path_utils import project_root
from .chibi_pet import _AVATAR_FILES          # 头像文件名只存一份, 别在这里再抄一遍
from .design_tokens import FONT_SIZES
from .pet_animation import FramePlayer
from .styles import color_alpha, px_mono_font, resolved_tokens


class DesktopOverlay(QWidget):
    """桌面宠物覆盖层"""

    # 信号
    clicked = pyqtSignal()           # 单击
    double_clicked = pyqtSignal()    # 双击回到聊天
    emotion_changed = pyqtSignal(str) # 表情变化
    outfit_changed = pyqtSignal(str)  # 换装成功(带 key) —— main_window 靠它落盘

    # 表情集合（使用现有chibi素材）
    EMOTIONS = {
        "idle":     "Sticker PPG 27 Silver Wolf LV.999 01.png",
        "happy":    "Sticker PPG 27 Silver Wolf LV.999 01.png",
        "smug":     "Sticker PPG 27 Silver Wolf LV.999 02.png",
        "thinking": "Sticker PPG 27 Silver Wolf LV.999 03.png",
        "surprised":"Sticker PPG 27 Silver Wolf LV.999 04.png",
        "angry":    "Sticker PPG 02 Silver Wolf 01.png",
        "sad":      "Sticker PPG 04 Silver Wolf 02.png",
        "shy":      "Sticker PPG 04 Silver Wolf 01.png",
        "love":     "Sticker PPG 19 Silver Wolf 01.png",
    }

    FIREFLY_EMOTIONS = {
        "idle":  "Sticker PPG 15 Firefly 01.png",
        "happy": "Sticker PPG 15 Firefly 01.png",
        "shy":   "Sticker PPG 15 Firefly 02.png",
        "sad":   "Sticker PPG 15 Firefly 03.png",
        "love":  "Sticker PPG 15 Firefly 04.png",
    }

    ASSETS_DIR = project_root() / "assets"   # 图源按角色走 PERSONA_ART 的**子目录名**

    # ── 角色 → 图源 (子目录, {情绪: 文件名}) ─────────────────────────────
    # 银狼/流萤有整套贴纸; 凯尔希/普瑞赛斯目前**只有一张头像**(assets/avatars),
    # 所以那两张表只有一个 "idle" 档 —— 所有情绪都落到同一张。这是素材缺口的**如实**
    # 写法, 不是漏配: 拿到 Q 版贴纸后往表里加档即可, 取图路径不用动。
    # 文件名取自 chibi_pet._AVATAR_FILES(同一个事实不存两份: 两处各写一遍, 哪天只改
    # 一处就是"名字对上了图对不上", 正是这次报障的形态)。
    KELSER_ART = {"idle": _AVATAR_FILES["凯尔希"]}
    PRIESTESS_ART = {"idle": _AVATAR_FILES["普瑞赛斯"]}
    PERSONA_ART = {
        "银狼":     ("chibi", EMOTIONS),
        "流萤":     ("chibi", FIREFLY_EMOTIONS),
        "凯尔希":   ("avatars", KELSER_ART),
        "普瑞赛斯": ("avatars", PRIESTESS_ART),
    }

    # ── 角色 → 可换的外观(有序, 第一个是默认) ────────────────────────────
    # 每项 = (key, 菜单标签, 帧集目录(相对 ASSETS_DIR))。
    #   · key 是**持久化用的稳定标识**, 写进 settings.json 的 ui.pet_outfits;
    #     标签是给人看的 —— 两者分开, 改标签不会让已存的偏好失效。
    #   · 顺序即菜单顺序, **第一项是默认档**。
    # **只有离线渲染过帧的角色登记在这里**; 没登记的照旧走 PERSONA_ART 那张静态图。
    # 凯尔希那几套由 ark_models_out/spine/render.js 从方舟 Spine 3.8 基建小人渲出,
    # 每个外观 5 个动作分**两批**: ·站姿批 Relax,Interact,Move ·躺坐批 Sit,Sleep
    # (时遗的 Sleep 与 Sit 包围盒纵向不相交, 单独成第三批)。各批**共用缩放、各自
    # 居中**(躺下那个姿势一个人就 441.4 宽, 并成一批会把站着的拖小 20%)。
    # ⚠️ 缩放是**全部外观共用一个数**(0.5437621715334593) —— 换装不许让角色跳大小;
    #    命令与取舍写在 pet_animation 模块 docstring 里。
    # ⚠️ assets/ 不进版本库 ⇒ 全新 clone 上这里取不到东西, 会自动回落静态图;
    #    所以本表是**可选增强**, 不是必需依赖(见 pet_animation 模块 docstring)。
    PERSONA_OUTFITS = {
        "凯尔希": (
            ("default", "默认",   "pet/003_kalts"),
            ("sale14",  "时遗",   "pet/003_kalts_sale14"),
            ("kalts2",  "思衡托", "pet/1052_kalts2"),
        ),
    }

    # 可播的动画名。方舟那套基建小人**一共就这 6 个动作, 且全是姿势不是表情**
    # (模型只有 1 套皮肤, `data.skins.length == 1`, 没有表情差分)。所以不拿它们
    # 硬套情绪 —— 表里没有的情绪一律回落 ANIM_IDLE, 这是素材缺口的**如实**写法。
    ANIM_IDLE, ANIM_SIT, ANIM_SLEEP = "Relax", "Sit", "Sleep"
    ANIM_MOVE, ANIM_INTERACT = "Move", "Interact"

    # 情绪 → 动画名。只有 "idle" 特殊: 它不是某个动画, 而是**闲置档**(见 _rest_anim)
    ANIM_FOR_EMOTION = {
        "idle":  ANIM_IDLE,
        "happy": ANIM_INTERACT,   # 鼠标悬停 / AI 的 [情绪:开心] → 播一遍互动动作
    }

    # 持续状态才循环; INTERACT 是"演一次就完", 靠 FramePlayer.finished 回闲置档。
    ANIM_LOOPING = frozenset({ANIM_IDLE, ANIM_SIT, ANIM_SLEEP, ANIM_MOVE})

    # ── 「角色 × 可见情绪」实测表 (2026-09-15) ──────────────────────────
    # 模型能写的 8 个词 = `text_cleaner.PET_EMOTION_WORDS`, 值就是 EMOTIONS 的键。
    # 实测法: 逐个 set_emotion, 比**可观测状态** —— 有动画的读 player.name, 否则读
    # _image_label 上 pixmap 的哈希; "换了情绪而画面逐字节不变"即该档对这个角色
    # **不可见**。(探针 .superpowers/probe_pet_emotion_gap.py, 一次性, 不进货。)
    #
    #   角色      可见    说明
    #   银狼      7/8     EMOTIONS 九档齐, 但 "happy" 与 "idle" 指向**同一个文件**
    #                    (…LV.999 01.png) ⇒ 开心与待机长得一模一样
    #   流萤      3/8     只有 伤心/害羞/爱 三张不同的图; FIREFLY_EMOTIONS 的
    #                    happy 也 = idle 那张
    #   凯尔希    1/8     静态图只有头像一张(全落 idle); 唯一可见的是 **happy**,
    #                    走 ANIM_FOR_EMOTION → Interact(靠 PERSONA_OUTFITS 那套帧)
    #   普瑞赛斯  0/8     只有头像 ⇒ 八种情绪一个都看不见(行为上等于照旧全待机)
    #
    # 这是素材缺口的**如实**登记, 不是漏配 —— 与 PERSONA_ART 上面那段同一个口径:
    # 拿到素材后往 EMOTIONS / FIREFLY_EMOTIONS / PERSONA_OUTFITS 里加档即可,
    # 取图与选动画的代码**一行都不用动**。⚠️ 别为了让表"好看"给谁硬套别的角色的
    # 图: 名字写着 A、图上画着 B 是用户报过的缺陷(见 _art() 那段)。


    # 闲置三档: 依次变"闲"。**次序本身就是判据**(门禁钉了 SIT_AFTER < SLEEP_AFTER) ——
    # 反过来的话"Sit 那一档"永远走不到, 而代码读着毫无异样。
    REST_LADDER = (ANIM_IDLE, ANIM_SIT, ANIM_SLEEP)
    SIT_AFTER, SLEEP_AFTER = 30.0, 90.0

    def __init__(self, persona: str = "银狼", parent=None):
        super().__init__(parent)
        self._persona = persona
        self._current_emotion = "idle"
        self._dragging = False
        self._moved = False              # 这次按住有没有真的挪动过(区分"拖"和"戳")
        self._drag_pos = QPoint()
        self._pet_size = 120
        # 闲置状态机的输入: 上次"有人在"的时刻。构造时算一次 —— _load_animation()
        # 那条路会读它(_rest_anim), 放在后面就是 AttributeError
        self._last_activity = time.time()
        # 有没有动画帧。**必须在 _init_ui() 之前定**: 它里面第一件事就是
        # _update_image(), 那条路要读这个标志(False ⇒ 走静态图, 不碰播放器)
        self._has_anim = False
        # 用户选的外观 key(空串 = 没选过 ⇒ 走当前角色的默认档)。**这是偏好不是缓存**:
        # 切角色时**不重置**(否则 凯尔希(时遗)→银狼→凯尔希 回来就变回默认了), 只在
        # 当前角色的表里查不到时按默认档解析 —— 见 _outfit_entry()。
        self._outfit = ""
        self._outfit_menu = None         # 换装子菜单(可用外观 < 2 时是 None)
        self._outfit_group = None        # 它的 QActionGroup(同一时刻只有一个勾)

        # 窗口属性
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.Tool |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.SubWindow
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._init_ui()           # 里面会 _update_image("idle") —— 此刻还没装动画, 先走静态图
        self._init_menu()

        # 播放器要在 _init_ui() 之后(要拿到 _image_label)、_apply_pet_size() 之前
        # (那个函数会调 retarget, 还没建就 AttributeError)
        self._player = FramePlayer(self._image_label, self, fps=24)
        self._player.finished.connect(self._on_anim_finished)

        self.apply_theme()        # 名字色/发光色/菜单底先按当前令牌烘一遍
        self._apply_pet_size()

        # 尺寸定下来之后再装载动画, 并重刷一遍 —— 装上了就切进动画那条路
        self._load_animation()
        self._update_image(self._current_emotion)

        # 初始位置（右下角）
        screen = self.screen().availableGeometry()
        self.move(
            screen.width() - self._pet_size - 60,
            screen.height() - self._pet_size - 80,
        )

        # 随机表情切换
        self._emotion_timer = QTimer(self)
        self._emotion_timer.timeout.connect(self._random_emotion)
        self._emotion_timer.start(8000)

        # 闲置检查表。**1 秒一拍就够** —— 档位是 30/90 秒级的, 没理由跟着 24fps 跑。
        # 它跟播放器一样随 show/hide 起停(见 showEvent/hideEvent)。
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._on_idle_tick)
        self._idle_timer.start(1000)

        # 注意：此窗口基于 UpdateLayeredWindow 绘制，逐帧移动/缩放会触发
        # UpdateLayeredWindowIndirect 报错并刷屏日志，故不做弹跳/呼吸等物理动画

    def _init_ui(self):
        """初始化UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(4)

        # 角色图片
        self._image_label = QLabel()
        self._image_label.setObjectName("PetImage")   # 内联表一律 #objectName 限定
        self._image_label.setFixedSize(self._pet_size, self._pet_size)
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setStyleSheet("#PetImage { background: transparent; }")
        self._update_image("idle")

        # 阴影效果（发光）—— 颜色随角色色, 在 apply_theme() 里按令牌重发
        self._shadow = QGraphicsDropShadowEffect()
        self._shadow.setBlurRadius(20)
        self._shadow.setOffset(0, 0)
        self._image_label.setGraphicsEffect(self._shadow)

        layout.addWidget(self._image_label)

        # 名字标签
        self._name_label = QLabel(self._persona)
        self._name_label.setObjectName("PetName")     # 内联表一律 #objectName 限定
        self._name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_font = px_mono_font(FONT_SIZES["body"])
        self._name_label.setFont(name_font)
        # ⚠️ 高度**由这个字体自己的行高给**, 别写死数字(原来是 setFixedHeight(18)):
        # 旧写法配的是 pt 口径字号(mono_font(10) → font_size=19 时 14pt / 行高 37px),
        # 18px 的标签只放得下上半截 —— 实测渲染有墨 18/37 行, 缺 51%(用户报的
        # "名字只有上半部分")。高度跟着字体走之后, 任何字号档都不会再切字。
        self._name_label.setFixedHeight(QFontMetrics(name_font).height())
        layout.addWidget(self._name_label)

        layout.addStretch()

    def _init_menu(self):
        """初始化右键菜单"""
        self._menu = QMenu(self)
        self._menu.setObjectName("PetMenu")           # 外观在 apply_theme() 里下发

        chat_action = self._menu.addAction("💬 打开聊天")
        chat_action.triggered.connect(self.double_clicked.emit)

        self._menu.addSeparator()

        minimize_action = self._menu.addAction("➖ 最小化")
        minimize_action.triggered.connect(self.minimize_mode)

        self._menu.addSeparator()

        hide_action = self._menu.addAction("❌ 隐藏")
        hide_action.triggered.connect(self.hide)

        # 换装子菜单最后加。**它自己决定加不加** —— 可用外观 < 2 时一个都不加,
        # 于是全新 clone(assets/ 不在版本库里)上的菜单与加这个功能之前**逐字相同**。
        self._sync_outfit_menu()

    def _sync_outfit_menu(self):
        """按当前角色重建换装子菜单 —— 加/删/勾选都在这里

        **只在两个地方调**: _init_menu() 之后、set_persona() 里。换装本身不重建
        (它只挪勾选, 见 _choose_outfit), 因为 QMenu 是**独立顶层弹窗**, 重建它就得
        重新下发样式表 —— 而 apply_theme() 是把表写在那个对象上的, 换掉对象 = 菜单
        退回 Qt 默认样式(浅灰底深色字贴在深色应用里)。

        可用外观 < 2 ⇒ **连子菜单带它的 action 一起摘掉**。一档的子菜单不是选择,
        零档的是谎话; 而"只剩一条能选的菜单"是用户点了才发现没得选。
        """
        avail = self.available_outfits()
        if len(avail) < 2:
            if self._outfit_menu is not None:
                self._menu.removeAction(self._outfit_menu.menuAction())
                self._outfit_menu.deleteLater()
                self._outfit_menu = None
                self._outfit_group = None
            return

        from PyQt6.QtGui import QActionGroup
        if self._outfit_menu is None:
            self._outfit_menu = QMenu("👗 换装", self._menu)
            # 与 _menu 同名: 样式表是按 **objectName** 下发的, 而子菜单弹出时是独立
            # 顶层窗口 —— 换个名字就一条规则都匹配不上, 底会透出桌面(与 bg_card 那个
            # 坑同源: 顶层弹窗底下没有可叠的层, 必须不透明的 overlay_bg)。
            self._outfit_menu.setObjectName("PetMenu")
            self._menu.addMenu(self._outfit_menu)

        self._outfit_menu.clear()        # 只清条目, **不动 QMenu 对象本身**
        self._outfit_group = QActionGroup(self)
        self._outfit_group.setExclusive(True)
        current = self.outfit()
        for key, label, _rel in avail:
            act = self._outfit_menu.addAction(label)
            act.setCheckable(True)
            # key 走 **action.data()**, 不靠标签反查 —— 改标签(时遗/思衡托都是改过的)
            # 不许影响任何持久化。
            act.setData(key)
            act.setChecked(key == current)
            self._outfit_group.addAction(act)
            act.triggered.connect(lambda _checked=False, k=key: self._choose_outfit(k))

        self._outfit_menu.setStyleSheet(self._menu_qss())

    def _choose_outfit(self, key: str):
        """菜单点了某一档。**换成了才发信号** —— main_window 靠它落盘

        被拒也发的话, 存档里会写上一个屏幕上没画出来的值(菜单/画面/存档三头不一致)。
        """
        if self.set_outfit(key):
            self.outfit_changed.emit(key)

    def set_persona(self, persona: str):
        """切换角色 —— 名字 / 图 / 取色三样都得跟着走

        ⚠️ 原来这里**只有 `self._persona = persona` 一行**, 于是切角色后名字还是上一位
        的、图也不换 —— 实测: 构造 persona=普瑞赛斯, set_persona("凯尔希") 之后
        _name_label.text() 仍是"普瑞赛斯"、pixmap cacheKey 不变。用户报的"桌宠的名字
        和人物对不上"就是这一行。
        名字色/菜单选中色/发光色都取自**角色专属色**(令牌 primary), 所以取色一起重发。
        """
        self._persona = persona
        self._name_label.setText(persona)
        self._load_animation()          # 换角色先换动画源, 再照新角色出图
        self._update_image(self._current_emotion)
        self.apply_theme()
        self._sync_outfit_menu()        # 外观表是按角色查的 —— 换了角色就得重建
        # ⚠️ 这里**不重置 self._outfit**: 它是用户偏好, 换角色只是换个地方解析它
        # (见 _outfit_entry)。重置的话 凯尔希(时遗)→银狼→凯尔希 回来就变回默认了。

    def apply_theme(self):
        """按**当前角色 × 当前模式**的令牌重下发本浮层的外观

        两个调用点, 一个轴一个漏斗(与主窗口那套一致; 只挂一半就会在切主题/切角色时
        留上一档的色):
          · 角色轴 —— set_persona() 与构造期;
          · 模式轴 —— main_window._refresh_theme_surfaces()。
        """
        tok = resolved_tokens()
        accent = tok["primary"]        # 令牌 primary = 当前角色专属色

        self._name_label.setStyleSheet(
            f"#PetName {{ color: {accent}; background: transparent; border: none; }}")

        glow = QColor(accent)
        glow.setAlpha(60)
        self._shadow.setColor(glow)

        # 菜单底取 overlay_bg, **不是** bg_card: QMenu 是独立顶层弹窗, 底下没有可叠的
        # 层, 而令牌层的 bg_card 是 rgba(255,255,255,0.06) 的半透明纱 —— 用它会直接
        # 透出桌面(与微信二维码弹窗同一个坑)。
        self._menu.setStyleSheet(self._menu_qss())
        # 子菜单是**另一个顶层窗口**, 不跟着父菜单走 —— 得自己下发一遍。它俩同名,
        # 所以同一份表对两个对象都成立; 对象不存在时(可用外观 < 2)跳过。
        if self._outfit_menu is not None:
            self._outfit_menu.setStyleSheet(self._menu_qss())

    def _menu_qss(self) -> str:
        """右键菜单的样式表 —— 主菜单与换装子菜单**共用一份**

        抽出来是因为子菜单弹出时是独立顶层窗口, apply_theme() 必须给它单独下发一次;
        两份字面量各写一遍的话, 改令牌时只改一处 = 子菜单还留着上一档的色/底。
        """
        tok = resolved_tokens()
        accent = tok["primary"]
        return f"""
            #PetMenu {{
                background: {tok["overlay_bg"]};
                color: {tok["text_primary"]};
                border: 1px solid {tok["border"]};
                border-radius: 8px;
                padding: 4px;
            }}
            #PetMenu::item {{ padding: 6px 20px; border-radius: 4px; }}
            #PetMenu::item:selected {{
                background: {color_alpha(accent, 15)};
                color: {accent};
            }}
        """

    def persona(self) -> str:
        return getattr(self, '_persona', '银狼')

    def set_emotion(self, emotion: str, restart: bool = False):
        """设置表情

        `restart=True` = "这是用户的明确动作, 就算表情没变也**重头演一遍**"。
        连点桌宠两下而第二下没反应, 就是被两道去重门一起吞掉的: set_emotion 的
        "没变就跳过" + FramePlayer 的"同一动画不重播"。两道门本身都对(鼠标划进
        划出不该把待机打断重来), 所以只能由调用方显式要重来 —— 见 poke()。
        """
        if emotion != "idle":
            # 有人(用户或 AI)在表达 ⇒ 算活动。**"idle" 不算** —— 鼠标移开、
            # _random_emotion 的每 8 秒一拍都会走到那个值, 算进去就永远坐不下。
            self._poke()
        if restart:
            self._player.stop()          # 清掉当前动画名, 让下一句真的重头播
        if emotion != self._current_emotion or restart:
            self._current_emotion = emotion
            self._update_image(emotion)
            self.emotion_changed.emit(emotion)

    def _art(self):
        """当前角色的 (子目录, {情绪: 文件名}); **未登记的角色返回 None**

        ⚠️ 别退回"回落银狼"：那会让名字写着 A、图上画着银狼 —— 正是用户报的
        "桌宠的名字和人物对不上"。旧库里真有一条 `persona_id='默认角色'`（非四角色），
        在回落写法下它就是"银狼的图 + 默认角色的名字"。与 ChibiPet 那边"宁可空白也
        不要错的图"同一条原则: 没登记就是没图, 名字照实显示。
        """
        return self.PERSONA_ART.get(self.persona())

    def _update_image(self, emotion: str):
        """更新表情 —— **当前角色有动画帧就播动画**, 否则走静态图那条路

        两条路是"增强 + 兜底"的关系, 不是二选一: 动画是离线渲出来的本地素材
        (assets/ 不进版本库), 拿不到时必须原样退回原来的静态图行为, 不留白屏。
        """
        if self._has_anim and self._play_emotion(emotion):
            return

        entry = self._art()
        if entry is None:
            self._image_label.clear()     # 未登记角色: 宁可空白也不要错的图
            return
        folder, art = entry
        filename = art.get(emotion, art["idle"])
        path = str(self.ASSETS_DIR / folder / filename)

        if os.path.exists(path):
            pixmap = QPixmap(path)
            scaled = pixmap.scaled(
                self._pet_size, self._pet_size,
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
            )
            self._image_label.setPixmap(scaled)
        else:
            # ⚠️ 缺图必须**清空**: 原来这里没有 else, 于是加载失败时标签上留着上一位
            # 角色的图 —— 名字已经换了、图还是旧的, 正是"名字和人物对不上"的另一种
            # 形态(与 ChibiPet.set_persona 里那个 clear() 同一个坑)。
            self._image_label.clear()

    # ── 动画那条路 ──────────────────────────────────────────────────────

    # ── 换装 ────────────────────────────────────────────────────────────

    def _has_frames(self, rel: str) -> bool:
        """这一套在盘上**真的有帧**吗 —— 判据与播放器**共用同一个函数**

        自己再写一遍 `glob("frame_*.png")` 的话, 菜单认的"可用"和播放器认的"可播"
        就是两套判据, 迟早出现"菜单列了、点了没反应"(或反过来, 有帧却不给选)。
        """
        from .pet_animation import find_animations
        return bool(find_animations(self.ASSETS_DIR / rel))

    def available_outfits(self):
        """当前角色**真有帧**的外观(保序)"""
        return tuple(e for e in self.PERSONA_OUTFITS.get(self.persona(), ())
                     if self._has_frames(e[2]))

    def _outfit_entry(self):
        """当前该用哪一档 —— (key, 标签, 目录), 这个角色没登记就是 None

        解析次序:
          1. 用户选过的 key **且它真有帧** ⇒ 就用它;
          2. 否则该角色**第一个真有帧**的档;
          3. 谁都没帧(全新 clone / 还没渲) ⇒ 表里第一项。

        ⚠️ **第 1 步必须带"真有帧"这个条件**。只查"在不在表里"的话, 用户删掉
        `assets/pet/1052_kalts2/`(或只渲了一半)之后, 存着的 "kalts2" 照样被选中 ⇒
        `_animation_model()` 给一个空目录 ⇒ `_has_anim=False` ⇒ **一只有 448 帧的角色
        整个降级成静态单图**, 而默认档就在旁边。这是"名字和画面对不上"的同一族。

        第 3 步回落是为了让 `_animation_model()` 至少指到一个**表里写着的**目录:
        没帧时 set_model 自然会返回 False 走静态图, 但目录得是名字对得上的那个。
        """
        table = self.PERSONA_OUTFITS.get(self.persona(), ())
        if not table:
            return None
        for entry in table:
            if entry[0] == self._outfit and self._has_frames(entry[2]):
                return entry
        for entry in table:
            if self._has_frames(entry[2]):
                return entry
        return table[0]

    def outfit(self) -> str:
        """当前**实际生效**的那一档 key(不是 self._outfit 的原样回显)

        回显原值的话, 存着一个陈旧 key 时菜单会**一个勾都不打**(没有 action 的
        data 等于它) —— 用户看到"没选任何一档", 而屏幕上明明画着一档。
        """
        entry = self._outfit_entry()
        return "" if entry is None else entry[0]

    def set_outfit(self, key: str) -> bool:
        """换一套外观。key 不适用(不属于当前角色 / 那一档没帧)⇒ 返回 False, **什么都不动**

        `key=""` 是**合法**的, 意思是"清掉偏好、回到默认档" —— 配置里没这一条时
        存的就是空串, 拿它直接去比对会判成"坏 key", 于是"复位到默认"这个动作永远做
        不成, 陈旧值也清不掉。

        **比 set_persona 少做什么**: 不碰 _persona、不碰名字标签、不调 apply_theme()
        —— 换的是衣服不是人, 外观与角色专属色无关。
        **和 set_persona 一样必须做的**: `_load_animation()` **无条件**调(停表发生在
        set_model 里面, 短路会让上一套的帧接着播 —— 这个仓反复踩的"名字和画面对不上"),
        且不调 _poke()(换装不是"有人在", 不许把它从睡里叫醒、也不许推迟 90 秒那一档)。
        """
        if not self._select_outfit(key):
            return False
        self._load_animation()
        self._update_image(self._current_emotion)
        # 只挪勾选, **不重建 QMenu 对象**(它就是 apply_theme 写样式表的那个对象)
        if self._outfit_group is not None:
            want = self.outfit()
            for act in self._outfit_group.actions():
                act.setChecked(act.data() == want)
        return True

    def _select_outfit(self, key: str) -> bool:
        """把 key 落到 self._outfit 上; 不适用就返回 False 且**不写**

        归属由**当前角色的那张表**说了算, 不是"仓库里有没有这个名字" —— 不查归属
        的话, 银狼的档会套到凯尔希身上。
        """
        if key == "":
            self._outfit = ""
            return True
        for entry in self.PERSONA_OUTFITS.get(self.persona(), ()):
            if entry[0] == key and self._has_frames(entry[2]):
                self._outfit = key
                return True
        return False

    # ── 动画那条路 ──────────────────────────────────────────────────────

    def _animation_model(self):
        """当前外观的动画帧集目录; 这个角色没登记就是 None"""
        entry = self._outfit_entry()
        return None if entry is None else self.ASSETS_DIR / entry[2]

    def _load_animation(self):
        """按当前角色重装动画源。没登记 / 没帧 / 帧读不出来 ⇒ _has_anim=False 走静态图

        ⚠️ **无论有没有动画源都要调 set_model**, 因为停表就发生在它里面。
        写成 `model is not None and self._player.set_model(...)` 的话, 切到没动画的
        角色时右边被短路跳过 —— 上一位角色的帧会**继续播下去**(名字已经换了、图上
        还在动), 正是这个仓反复踩的"名字和人物对不上"的同一形态。实测: 凯尔希 →
        银狼 之后 `is_playing()` 仍是 True。
        """
        self._has_anim = self._player.set_model(self._animation_model(), self._pet_size)
        return self._has_anim

    def _play_emotion(self, emotion: str) -> bool:
        """按情绪挑动画播。

        `"idle"` 不是"某一个动画", 而是**闲置档** —— 播待机/坐/睡由 _rest_anim()
        按闲置时长决定。其余情绪查 ANIM_FOR_EMOTION。

        播不成就回落待机动作(比如某个动画没渲), 待机也没有才返回 False 让调用方走
        静态图 —— **这份兜底是给"素材只渲了一半"准备的**, 不是给"没素材"准备的。
        """
        name = (self._rest_anim() if emotion == "idle"
                else self.ANIM_FOR_EMOTION.get(emotion, self.ANIM_IDLE))
        if self._player.play(name, loop=(name in self.ANIM_LOOPING)):
            return True
        return name != self.ANIM_IDLE and self._player.play(self.ANIM_IDLE, loop=True)

    def _on_anim_finished(self, name: str):
        """非循环动画播完(目前只有 Interact) → 回**当前闲置档**

        ⚠️ **必须同时把 `_current_emotion` 归位**: 不归位的话, 播完互动动作后
        `_current_emotion` 还停在 'happy', 而实际在播的是待机 —— 之后任何一处
        "重刷当前状态"的调用(`minimize_mode()`、`showEvent`)都会拿那个陈旧的
        'happy' 去重播一遍互动动作。实测: 互动播完 → 缩到 40px, 播的就又是
        Interact 了。
        这里**不发 emotion_changed**: 那是给外部听众的"用户可见情绪变化", 而这条
        只是内部动画回位; 发出去会凭空多一次信号。
        """
        if self._has_anim:
            self._current_emotion = "idle"
            self._play_emotion("idle")     # 走 _rest_anim: 可能是坐或睡, 不只是待机

    # ── 闲置状态机 ──────────────────────────────────────────────────────
    # 6 个动作全是**姿势**, 没有一个情绪差分 ⇒ 不硬套情绪, 改当"时间在走"的证据:
    # 你不管它, 它就坐下、睡着; 一碰就醒。三个动作因此全都用上了。

    def _poke(self):
        """记一次"有人在" —— 闲置计时归零。**只记时间, 不动画面**"""
        self._last_activity = time.time()

    def _rest_anim(self) -> str:
        """当前该播的**闲置档**; 拖动中一律走

        `_dragging` 那一条不是可有可无: 拖到一半鼠标划出窗口会触发 leaveEvent →
        set_emotion("idle") → 又走回这里, 没有这条的话角色会在被拎着的时候突然
        坐下甚至睡着。
        """
        if self._dragging:
            return self.ANIM_MOVE
        idle = time.time() - self._last_activity
        if idle >= self.SLEEP_AFTER:
            return self.ANIM_SLEEP
        if idle >= self.SIT_AFTER:
            return self.ANIM_SIT
        return self.ANIM_IDLE

    def _on_idle_tick(self):
        """闲置档到点了就换姿势。

        两处**故意不做事**, 都是有代价换来的:
        ① 互动动作正在演时让台 —— 否则"点一下"的反馈会被下一拍直接吞掉;
        ② 目标档没渲出来时逐档回落 —— assets/ 不进版本库, "只渲了一半"是常态,
           停表会留个定格, 比不坐不睡难看得多。

        ⚠️ ① 的判据是**播放器现在在演什么**(`_player.name`), 不是 `_current_emotion`。
        那面记账旗会停在 'happy' 而实际播着待机 —— 只要 Interact 没渲出来,
        `_play_emotion("happy")` 就会回落待机并返回 True, 而循环动画**不发
        finished**, 没人把旗改回来 ⇒ 这只桌宠永远坐不下也睡不着(预览脚本现场
        抓到的)。断"取值来源"不要断"记账值"。
        """
        if not self._has_anim or self._player.name not in self.ANIM_LOOPING:
            return
        want = self._rest_anim()
        if self._player.name == want:
            return
        for name in (want, self.ANIM_IDLE):
            if self._player.play(name, loop=True):
                return

    def poke(self) -> bool:
        """被戳了一下: **重头**演一遍互动动作 + 闲置计时归零

        返回是否真的演上了(没素材时返回 False, 由调用方决定要不要别的手势)。
        """
        self._poke()                             # 归零计时是 poke 自己的契约, 别指望
                                                 # set_emotion 顺手做掉(它确实也做,
                                                 # 见下面那行; 两处都留着, 谁先被改
                                                 # 都不会让"戳一下"变成"不重置")
        if not self._has_anim:
            return False
        self.set_emotion("happy", restart=True)
        return self._player.name == self.ANIM_INTERACT

    def _random_emotion(self):
        """随机切换表情(表按**当前角色**取: 单图角色只有 idle 一档, 等于不切)"""
        entry = self._art()
        emotions = list(entry[1].keys()) if entry else []   # 未登记角色: 没有可切的档
        if len(emotions) > 1 and random.random() < 0.3:
            new_emotion = random.choice(emotions[:4])  # 正面表情
        else:
            new_emotion = "idle"
        self.set_emotion(new_emotion)

    def minimize_mode(self):
        """最小化模式 — 缩小到 40px"""
        if self._pet_size == 40:
            self._pet_size = 120
        else:
            self._pet_size = 40
        self._apply_pet_size()
        self._update_image(self._current_emotion)

    def _apply_pet_size(self):
        """窗口尺寸 = 图 + 名字**量出来的**高度 + 余量(图标签尺寸也跟着走)

        名字行高由**用户的字号设置**决定(实测名字标签高: base 13→15px、19→22、24→28),
        所以照量出来的算, 而不是写死一个与字号无关的余量。**如实说明**: 旧写法
        `_pet_size + 40` 在可达的字号档内仍然够用(`set_base_font_size` 自己把值钳在
        10~24, 余量 base 10→+24 ... base 24→+8), 要名字行高 > 36px 才切字 —— 这条
        改动属**加固**, 不是修用户可见的缺陷(名字只剩上半截的真因是写死 18px 的标签
        高度, 那条另有门禁)。
        图标签的 setFixedSize 也挪到这里: 原来 minimize_mode 只改了窗口和 `_pet_size`,
        没改图标签(它还钉在 120), 缩到 40 时图会被窗口切掉一块 —— 那条是**真缺陷**。
        """
        self._image_label.setFixedSize(self._pet_size, self._pet_size)
        self._player.retarget(self._pet_size)   # 帧按新边长重取(保持当前动画与进度)
        show_name = self._pet_size > 60
        self._name_label.setVisible(show_name)
        name_h = self._name_label.height() if show_name else 0
        self.resize(self._pet_size + 20, self._pet_size + name_h + 24)

    # ── 鼠标事件 ──

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._moved = False
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._poke()                     # 按住也算"有人在"(睡着时不会半路又睡回去)
            self.clicked.emit()
        elif event.button() == Qt.MouseButton.RightButton:
            self._menu.exec(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return
        target = event.globalPosition().toPoint() - self._drag_pos
        if target == self.pos():
            return                           # 按住没挪窝: 这还算"戳", 见 mouseReleaseEvent
        self._moved = True
        self.move(target)
        # 拎着就走 —— 原地走循环, **不做逐帧位移**(桌面浮层那条 UpdateLayeredWindow
        # 约束还在, 见 __init__ 末尾)。没渲 Move 时 play() 返回 False, 安静留着当前画面
        if self._has_anim:
            self._player.play(self.ANIM_MOVE, loop=True)

    def mouseReleaseEvent(self, event):
        if not self._dragging:
            return
        self._dragging = False
        # 拖动结束要**显式重刷**: 松手后画面还停在 Move, 而闲置档这一拍未必轮得到
        self.set_emotion("idle", restart=True)
        if not self._moved:
            self.poke()                      # 只是戳了一下, 没拖动 ⇒ 演一遍互动

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()

    def enterEvent(self, event):
        """鼠标进入时切换开心表情"""
        if self._pet_size < 80:
            return
        self.set_emotion("happy")

    def leaveEvent(self, event):
        """鼠标离开时恢复默认表情"""
        self.set_emotion("idle")

    def showEvent(self, event):
        """重新现身 → 把动画和闲置表都接回去(藏起来时被 hideEvent 停掉了)"""
        super().showEvent(event)
        self._poke()                         # 现身本身就算"有人在", 别一露面就坐着
        self._idle_timer.start(1000)
        if self._has_anim:
            self._update_image(self._current_emotion)

    def hideEvent(self, event):
        """藏起来就停表 —— 24fps 的表挂在看不见的窗口上纯属白烧 CPU"""
        super().hideEvent(event)
        self._player.stop()
        self._idle_timer.stop()

    def show_and_dance(self):
        """显示并切换开心表情"""
        self.show()
        self.set_emotion("happy")
