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
from datetime import datetime
from pathlib import Path
from PyQt6.QtWidgets import (
    QWidget, QLabel, QMenu, QVBoxLayout, QGraphicsDropShadowEffect,
)
from PyQt6.QtCore import Qt, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap, QColor, QFontMetrics

from ..utils.path_utils import project_root
from .chibi_pet import _AVATAR_FILES          # 头像文件名只存一份, 别在这里再抄一遍
from .dpi import scale_pixmap
from .design_tokens import FONT_SIZES
from .pet_animation import FramePlayer
from .pet_bubble import PetBubble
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

    # ── 素材根 ──────────────────────────────────────────────────────────
    # 默认就是仓库里的 assets/（图源按角色走 PERSONA_ART 的**子目录名**）。
    # 允许用环境变量 PURESIS_ASSET_ROOT 整体换根，原因很实在：这台机器的工作目录
    # 对**低完整性子进程**只读（DSH 沙箱给命令行的是 Low IL 令牌，而 D:\普瑞塞斯
    # 没挂 Low 强制标签），脚本化抽帧只能先落到别处，再整体指过来。
    # 换根只改"去哪儿找"，表里的相对路径（pet/dafeiyu）一个字都不用动。
    ASSETS_DIR = Path(os.environ.get("PURESIS_ASSET_ROOT") or (project_root() / "assets"))

    # ── 角色 → 图源 (子目录, {情绪: 文件名}) ─────────────────────────────
    # 银狼/流萤有整套贴纸; 凯尔希/普瑞赛斯目前**只有一张头像**(assets/avatars),
    # 所以那两张表只有一个 "idle" 档 —— 所有情绪都落到同一张。这是素材缺口的**如实**
    # 写法, 不是漏配: 拿到 Q 版贴纸后往表里加档即可, 取图路径不用动。
    # 文件名取自 chibi_pet._AVATAR_FILES(同一个事实不存两份: 两处各写一遍, 哪天只改
    # 一处就是"名字对上了图对不上", 正是这次报障的形态)。
    KELSER_ART = {"idle": _AVATAR_FILES["凯尔希"]}
    PRIESTESS_ART = {"idle": _AVATAR_FILES["普瑞赛斯"]}
    # 大肥鱼没有贴纸也没有头像, 只有 dsh-pet 那套 webm 抽出来的帧
    # (assets/pet/dafeiyu, 256×256 RGBA)。静态回落取 Relax 的首帧:
    # 动画那条路走得通时根本用不到它 —— 用不到不等于可以不写, assets/ 不进版本库,
    # 全新 clone 上帧是空的, 这条回落就是"宁可回落也不白屏"的兜底。
    DAFEIYU_ART = {"idle": "frame_000.png"}
    PERSONA_ART = {
        "银狼":     ("chibi", EMOTIONS),
        "流萤":     ("chibi", FIREFLY_EMOTIONS),
        "凯尔希":   ("avatars", KELSER_ART),
        "普瑞赛斯": ("avatars", PRIESTESS_ART),
        # 子目录可以带层级: _update_image 用 Path 拼接, "pet/dafeiyu/Relax" 直接落到那套帧里
        "大肥鱼":   ("pet/dafeiyu/Relax", DAFEIYU_ART),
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
        # 大肥鱼那套不是方舟 Spine 渲的, 是 dsh-pet 插件 101 个 vp9 webm 里的五个抽出帧
        # (待机呼吸休闲 / 点击回应-开心跃动 / 原地漂浮踏步 / 原地小憩沉眠 / 深度思考碎碎念)。
        # 抽帧脚本与去黑底算法见 docs/ 下 dafeiyu 素材笔记; 目录名故意对齐
        # ANIM_IDLE/SIT/SLEEP/MOVE/INTERACT 五个常量 ⇒ 换装/闲置三档/互动全都不用改代码。
        # 只有一档: 它没有第二套皮肤。
        "大肥鱼": (
            ("default", "默认", "pet/dafeiyu"),
        ),
    }

    # 哪些外观有**完整抽帧**（241 帧/动作）放在仓库外面。名字是登记表里 rel 的末段。
    # 为什么只有它：assets/pet/dafeiyu 那套是早期等间隔抽的 32 帧，播起来快 7.5 倍；
    # 全量抽帧一共产 25423 张、约 1.7GB，塞不进版本库，也写不进这台机器的
    # `D:\普瑞塞斯`（低完整性级别进程只读），所以放在 `D:\AI\pet_frames` 由
    # `PURESIS_FULL_FRAMES` 指过来。
    FULL_FRAME_OUTFITS = ("dafeiyu",)

    # 可播的动画名。方舟那套基建小人**一共就这 6 个动作, 且全是姿势不是表情**    # (模型只有 1 套皮肤, `data.skins.length == 1`, 没有表情差分)。所以不拿它们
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

    # ── 动作库：大肥鱼那套 106 个动作 ──────────────────────────────────
    # 方舟三套是 Spine 渲的，只有 5 个姿势；大肥鱼那套是从 dsh-pet 插件的 **106 个
    # vp9 webm 全量抽帧**来的，所以它才"闲得下来也找得到事做"。下面三张表只管大肥鱼：
    # 别的角色 play() 直接返回 False，静默跳过，原有链路一行不动。
    #
    # 触发口只有三个，全挂在**已有的闲置状态机**上，不新开线程、不新开表：
    #   ① 戳一下   → CLICK_REACTIONS 随机一条，播完靠 finished 回闲置档
    #   ② 节日/饭点 → FESTIVAL_EGGS / MEAL_EGGS 命中就先播那个
    #   ③ 纯闲得慌 → EGG_POOL 随机
    #
    # ⚠️ 只在**待机档空闲时**触发（判据是 `_player.name in ANIM_LOOPING`）：正在演
    #    互动或上一个彩蛋时不打断 —— 与 `_on_idle_tick` 让台的理由是同一条。
    # ⚠️ 表里的名字必须和 `assets/pet/dafeiyu/<名字>/` 目录逐字一致；写错不会报错，
    #    只是 `play()` 返回 False 静默跳过（素材是可选增强，这是既定口径）。
    CLICK_REACTIONS = (
        ANIM_INTERACT, "点击回应-害羞惊讶", "点击回应-傲娇生气",
        "点击回应-挠痒咯咯笑", "点击回应-元气挥手",
    )
    EGG_POOL = (
        "东张西望", "照镜子", "撸猫", "哈欠连天", "超大伸懒腰", "悠闲哼歌",
        "轻快摇摆舞", "轻快记录", "原地敲击桌面互动", "打瞌睡被惊醒",
        "被吓一跳", "原地重力下蹲压缩", "原地专心玩魔方", "螃蟹走路",
        "玩游戏气急败坏", "吹气球", "摇扇纳凉", "小幅度原地360度旋转展示",
        "偷吃零食被抓住", "大口吃零食", "碎碎念-擦桌碎碎念", "碎碎念-对屏碎碎念",
        "碎碎念-发呆碎碎念", "鲸鱼吐泡泡特效", "萌化小幽灵",
        # 「工作状态-*」和「写代码」原来只在右键菜单里躺着，自动池一条都不收 ——
        # 素材摆着不用，看着就像她除了卖萌什么都不干。收进来当普通动作
        # （dsh-pet 里它们也就是权重池里的普通动画，不是事件驱动，README:63/81）。
        "工作状态-垂头叹气冒汗", "工作状态-忙碌点按", "工作状态-清点归档",
        "工作状态-雀跃庆祝", "工作状态-思考冒泡", "工作状态-原地踱步张望",
        "写代码",
    )
    # 「余额-*」不进自动池：那六条是在**报钱包档位**（袋空/满溢/数金皱眉），
    # 随机播出来等于跟用户说了一句假话。它们只走「查看余额」那条真取数的路，
    # 现在留在右键菜单里可以手动点名。

    # 公历节日（农历的按公历近似落点，差几天无所谓 —— 彩蛋是"今天有点不一样"，
    # 不是节气公告；写死精确日期反而每年都要改）。
    FESTIVAL_EGGS = {
        "01-01": ("写福字", "收红包", "放烟花"),
        "01-15": ("吃腊八粥",),
        "02-14": ("凭空生花",),
        "03-08": ("优雅女仆舞",),
        "05-05": ("吃粽子",),
        "06-01": ("可爱宅舞", "吹气球"),
        "07-07": ("穿针乞巧",),
        "08-15": ("中秋赏月吃月饼", "放孔明灯"),
        "09-09": ("吃重阳糕", "插茱萸赏菊"),
        "10-31": ("讨糖南瓜灯", "萌化小幽灵"),
        "12-24": ("装点圣诞树", "拆礼物"),
        "12-25": ("装点圣诞树", "拆礼物"),
    }
    MEAL_EGGS = {
        7: "吃早餐", 8: "晨间刷牙", 11: "是啊，吃什么", 12: "吃午餐",
        15: "大口吃零食", 18: "吃晚餐", 21: "偷吃零食被抓住", 23: "吃汤圆",
    }
    # 内置碎碎念池（没接 provider，或 provider 这次没话可说时用）。
    # 大肥鱼那几条照抄 `DesktopPet._get_idle_message` 的语气 —— 同一个角色在两个
    # 模块里说话不像，用户一耳朵就听出来了。
    IDLE_LINES = {
        "大肥鱼": ("哦。", "喂食呢？", "还活着？", "戳什么戳。", "……", "这破键盘。", "你忙你的。"),
        "银狼": ("无聊……", "打个游戏？", "你人呢", "啧"),
        "普瑞赛斯": ("你在吗？", "……", "有点想你"),
        "凯尔希": ("在忙？", "有空吗", "嗯"),
        "流萤": ("在做什么呀？", "好久没聊了呢", "嘿嘿"),
        "默认": ("在吗",),
    }
    # ── 手动点名（定调 12 的第 4 个触发口：右键「表演个动作」） ──────────
    # 分组规则是**纯机械**的：共享前缀的进同名子菜单，其余按排序切成
    # ACTION_MENU_CHUNK 一块、子菜单标题写"首项 … 末项"。不发明分类学 ——
    # 101 个动作里"写代码"算工作还是玩，谁说了都不算，分错类比不分类更糟。
    ACTION_PREFIX_GROUPS = ("点击回应", "碎碎念", "工作状态", "余额", "吃")
    ACTION_MENU_CHUNK = 25      # 一屏放得下的条数（~24px/条 × 25 ≈ 600px）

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
        self._action_menu = None         # 「表演个动作」子菜单(没动作库时是 None)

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
        # 「表演个动作」子菜单要问播放器"有哪些动作"(_init_menu 那会儿 _player
        # 还没建), 所以在这里同步 —— 时机与 _sync_outfit_menu(在 _init_menu 里)
        # 不同, 理由写在那边的方法注释里
        self._sync_action_menu()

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

        # 动作库彩蛋：单发的自调度表（每次醒了重掷一个 5~12 分钟的间隔）。
        # 只在**大肥鱼**那套 106 个动作上生效，别的角色 play() 直接 False。
        self._egg_timer = QTimer(self)
        self._egg_timer.setSingleShot(True)
        self._egg_timer.timeout.connect(self._fire_egg)
        self._schedule_egg()

        # 活动上报钩子：宿主（主窗）把它接到内稳态上，"她自己玩/自己歇"才回血
        self._activity_hook = None

        # 头顶气泡（独立窗口 —— 本窗口的尺寸就是宠物本体，气泡得长到它外面去）
        self._bubble = PetBubble()
        # 说话内容来源（`set_say_provider` 挂；没挂就走 IDLE_LINES）
        self._say_provider = None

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

        # 「喂一口」和「说句话」= dsh-pet 那套喂食/碎碎念的最小可用版：
        # 点一下她真的会吃起来、并且出一句声。没有亲密度数值，不假装有。
        feed_action = self._menu.addAction("🍚 喂一口")
        feed_action.triggered.connect(self.feed)
        speak_action = self._menu.addAction("🗣 说句话")
        speak_action.triggered.connect(self._speak)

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
        bubble = getattr(self, "_bubble", None)
        if bubble is not None:
            bubble.dismiss()            # 上一句是上一位说的，换人就得咽回去
        self._load_animation()          # 换角色先换动画源, 再照新角色出图
        self._update_image(self._current_emotion)
        self.apply_theme()
        self._sync_outfit_menu()        # 外观表是按角色查的 —— 换了角色就得重建
        self._sync_action_menu()        # 动作库也是 —— 换成没素材的角色, 菜单要摘掉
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
            # 按 dpr 铺物理像素(125% 下 _pet_size 的逻辑尺寸要 1.25 倍的物理像素)
            scaled = scale_pixmap(QPixmap(path), self._pet_size, self._pet_size)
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
        self._sync_action_menu()    # 换装换了动画源, 可演的动作集可能跟着变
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
        """当前外观的动画帧集目录; 这个角色没登记就是 None

        优先用**完整抽帧**目录（每个动作 241 帧 = 原片全长，速度和 dsh-pet 一致），
        找不到才回落到仓库里那套 32 帧。32 帧是早期从 241 帧里等间隔抽的，按 24fps
        播只要 1.33 秒 —— 同一个动作快 7.5 倍，看着像按了快进。
        """
        entry = self._outfit_entry()
        if entry is None:
            return None
        rel = entry[2]
        base = Path(rel).name                      # 例如 "dafeiyu"
        # 只有**仓库里这套还在**时才去找完整版：不然换素材根/空目录的用例
        # （测试、以及用户自定义的外观）会被外面的 241 帧套抢走。
        if base in self.FULL_FRAME_OUTFITS and (self.ASSETS_DIR / rel / self.ANIM_IDLE).is_dir():
            for root in self._full_frame_roots():
                cand = root / base if (root / base).is_dir() else root
                if (cand / self.ANIM_IDLE).is_dir():
                    return cand
        return self.ASSETS_DIR / rel

    def _full_frame_roots(self) -> list:
        """完整抽帧的可选根目录（按顺序试）

        为什么不在 assets 里：这台机器上 `D:\\普瑞塞斯` 对写进程是只读的(低完整性
        级别写不进没有 Low 强制标签的目录), 所以全量抽帧只能落在外面的盘上, 由
        `PURESIS_FULL_FRAMES` 指回来。空了就当没有, 回落旧素材。
        """
        raw = [os.environ.get("PURESIS_FULL_FRAMES"), r"D:\AI\pet_frames"]
        out = []
        for p in raw:
            if not p:
                continue
            try:
                d = Path(p)
                if d.is_dir():
                    out.append(d)
            except OSError:
                continue
        return out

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

    def set_activity_hook(self, hook) -> None:
        """接一个 `hook(kind: str)`：'novelty' = 她自己玩了一会儿，'rest' = 她歇着了"""
        self._activity_hook = hook

    def say(self, text: str, msec: int = 10_000) -> None:
        """头顶冒一句话（碎碎念、主动搭话、点睛都走这一个口）

        `msec` 是**展示时长**不是生成间隔 —— dsh-pet 那个气泡就是 10 秒散
        （README:71），照抄这个数。文字为空时什么都不做。
        """
        bubble = getattr(self, "_bubble", None)
        if bubble is None or not (text or "").strip():
            return
        bubble.say(text, msec, self.frameGeometry())

    def set_say_provider(self, fn) -> None:
        """接一个 `fn() -> str`：想让她说得像本人就挂个生成器（可以走 LLM）

        返回空串/抛异常都当"这次没话说"，回落到内置文案 —— 桌宠说话是
        锦上添花，**不能**因为上游模型超时就让桌宠不吭声或者卡住。
        """
        self._say_provider = fn

    def _speak(self, text: str = "") -> None:
        """没给词就现找一句：provider > 内置池 > 「……」"""
        if not (text or "").strip():
            prov = getattr(self, "_say_provider", None)
            if prov is not None:
                try:
                    text = prov() or ""
                except Exception:
                    text = ""
        if not (text or "").strip():
            pool = self.IDLE_LINES.get(self._persona) or self.IDLE_LINES["默认"]
            text = random.choice(pool)
        self.say(text)

    def feed(self) -> bool:
        """喂一口：随便挑一道"吃"的动作演一遍，演上了顺手说句话

        只挑素材里真有的那几道（本套 106 个动作里"吃-*"占了十几条），一条都
        没有就不装样子 —— 静默返回 False，让菜单点了别误以为喂过了。
        """
        if not self._has_anim:
            return False
        dishes = sorted({n for n in self.MEAL_EGGS.values() if n in self._player.animations()})
        if not dishes:
            return False
        self._player.stop()                 # 连喂两口要看两次咀嚼，不重头等于没反应
        if not self._player.play(random.choice(dishes), loop=False):
            return False
        self._current_emotion = "happy"
        self._poke()
        self._notify_activity("novelty")
        self._speak()
        return True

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
                if name != self.ANIM_IDLE:
                    # 坐下/睡着 = 真的歇下来了，内稳态在这条路上回血
                    self._notify_activity("rest")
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
        # 有动作库的角色走"五条点击回应随机一条"；没有的照旧走 Interact 那一个动作
        if self._has_egg_lib() and self._play_click_reaction():
            return True
        self.set_emotion("happy", restart=True)
        return self._player.name == self.ANIM_INTERACT

    # ── 动作库彩蛋（大肥鱼那套 106 个动作） ─────────────────────────────

    def _has_egg_lib(self) -> bool:
        """当前角色有没有动作库 —— 判据是"表里第一个名字真的能播"

        ⚠️ 不写 `persona() == "大肥鱼"`：那等于把"谁有素材"这件事记死在代码里，
        以后谁再挂一套 webm 抽帧要改两处。素材在不在盘上，问播放器最准。
        """
        return self._has_anim and self.EGG_POOL[0] in self._player.animations()

    def _schedule_egg(self):
        """掷下一次彩蛋的时间（5~12 分钟）。单发表每次醒来自己重掷一次"""
        if getattr(self, "_egg_timer", None) is None:
            return
        self._egg_timer.start(random.randint(5 * 60, 12 * 60) * 1000)

    def _fire_egg(self):
        """到点了：能演就演一个，然后重新掷下一次"""
        try:
            self._play_egg()
        finally:
            self._schedule_egg()

    def _pick_egg(self):
        """挑一个：节日 > 饭点 > 随便一个。挑不到返回 None"""
        now = datetime.now()
        fest = self.FESTIVAL_EGGS.get(now.strftime("%m-%d"))
        if fest and random.random() < 0.7:
            return random.choice(fest)
        meal = self.MEAL_EGGS.get(now.hour)
        if meal and random.random() < 0.5:
            return meal
        return random.choice(self.EGG_POOL)

    def _play_egg(self) -> bool:
        """演一个彩蛋动作（非循环，播完靠 finished 回闲置档）

        ⚠️ 三条不许演：没动作库 / 正在被拖 / **当前不在待机档**。最后一条覆盖了
        "正在演互动"和"上一个彩蛋还没演完"，否则点一下会被彩蛋当场吞掉。
        """
        if not self._has_egg_lib() or self._dragging:
            return False
        if self._player.name not in self.ANIM_LOOPING:
            return False
        name = self._pick_egg()
        played = bool(name) and self._player.play(name, loop=False)
        if played:
            self._notify_activity("novelty")
            # 「碎碎念-*」那三条本来就是"她在嘟囔"的动画 —— 只演动作不出声，
            # 等于默片。顺手冒一句，动作和话才对得上。
            if name.startswith("碎碎念"):
                self._speak()
        return played

    def _notify_activity(self, kind: str) -> None:
        """把"她刚刚自己做了什么"报给宿主（内稳态靠这个回血）

        桌宠只管演，不持有 ChatManager —— 挂个回调让主窗接线。没接就静默，
        因为离屏测试和预览脚本都会构造裸 overlay。
        """
        hook = getattr(self, "_activity_hook", None)
        if hook is None:
            return
        try:
            hook(kind)
        except Exception:
            pass

    def _play_click_reaction(self) -> bool:
        """戳一下的反应：从五条"点击回应-*"里随机一条

        `stop()` 是必须的 —— `FramePlayer.play()` 遇到"同名且正在播"会**不重头**，
        连戳两下就得看到两遍反应（"戳一下没反应"是这类交互最容易被报的缺陷）。
        """
        self._player.stop()
        name = random.choice(self.CLICK_REACTIONS)
        if not self._player.play(name, loop=False):
            return False
        self._current_emotion = "happy"
        return True

    # ── 手动点名（右键「表演个动作」，定调 12 的第 4 个触发口） ──────────

    def _performable_actions(self) -> list:
        """当前角色**可以点名**演的动作全集（排除 5 个系统姿势），排序稳定

        排除 Interact/Move/Relax/Sit/Sleep：它们是闲置状态机的骨架档，不是
        "表演" —— 混进列表里，用户点"Sit"会跟闲置档打架（finished 不发，
        永远回不了闲置节奏）。
        """
        if not self._has_egg_lib():
            return []
        system = {self.ANIM_IDLE, self.ANIM_SIT, self.ANIM_SLEEP,
                  self.ANIM_MOVE, self.ANIM_INTERACT}
        return sorted(n for n in self._player.animations() if n not in system)

    def perform_action(self, name: str) -> bool:
        """手动点名演一个动作。返回是否真的演上了

        与彩蛋那条路的「三条不许演」**刻意不同**：彩蛋是她自己起兴，不许吞掉
        用户正在看的东西（所以要求"当前在待机档"）；点名是用户指名的，正在演
        的让台（stop() 重头）。照旧不破的两条：没动作库不演、被拖在手里不演
        （拎着的时候演不了任何东西，拖完也不补 —— 补演一个用户没再确认的动作
        才是惊吓）。播完靠 finished 回闲置档。
        """
        if not self._has_egg_lib() or self._dragging:
            return False
        self._player.stop()
        if not self._player.play(name, loop=False):
            return False
        self._current_emotion = "happy"
        self._poke()                        # 有人在看，闲置计时归零
        self._notify_activity("novelty")    # 她表演了一场 = 新鲜感有进项
        return True

    def _play_random_action(self) -> bool:
        """「随机来一个」：在可点名的动作里掷一条（含前缀组，不含系统姿势）"""
        avail = self._performable_actions()
        if not avail:
            return False
        return self.perform_action(random.choice(avail))

    def _sync_action_menu(self):
        """按当前角色重建「🎭 表演个动作」子菜单 —— 挂点与换装菜单同拍

        与 _sync_outfit_menu 的两个不同：
        · **整个重建**而不是 clear() 重填 —— 它有二层子菜单，QMenu.clear() 只摘
          action 不销毁子菜单对象，反复同步会漏一批隐藏的顶层窗口；
        · 同步时机在 `_player` 建好之后（构造期要问"有哪些动作"），见 __init__。
        没动作库 ⇒ 连子菜单一起摘掉，菜单与加这个功能之前逐字相同。
        """
        old = self._action_menu
        self._action_menu = None
        if old is not None:
            self._menu.removeAction(old.menuAction())
            old.deleteLater()

        avail = self._performable_actions()
        if not avail:
            return

        menu = QMenu("🎭 表演个动作", self._menu)
        # 与 _menu / _outfit_menu 同名同表：子菜单弹出是独立顶层窗口，
        # objectName 对不上就一条 QSS 都匹配不上（见 _sync_outfit_menu 那段）
        menu.setObjectName("PetMenu")
        menu.setStyleSheet(self._menu_qss())
        rand = menu.addAction("🎲 随机来一个")
        rand.triggered.connect(self._play_random_action)
        menu.addSeparator()

        taken = set()
        for prefix in self.ACTION_PREFIX_GROUPS:
            names = [n for n in avail if n.startswith(prefix)]
            if names:
                taken.update(names)
                self._add_action_chunk(menu, prefix, names)
        rest = [n for n in avail if n not in taken]
        for i in range(0, len(rest), self.ACTION_MENU_CHUNK):
            chunk = rest[i:i + self.ACTION_MENU_CHUNK]
            # 标题写"首项 … 末项"：纯机械切出来的块没有语义名可起，
            # 让范围自己说话，翻起来不用点开每个都看一遍
            self._add_action_chunk(menu, f"{chunk[0]} … {chunk[-1]}", chunk)

        if self._outfit_menu is not None:
            self._menu.insertMenu(self._outfit_menu.menuAction(), menu)
        else:
            self._menu.addMenu(menu)
        self._action_menu = menu

    def _add_action_chunk(self, parent_menu, title: str, names: list):
        """往父菜单挂一个动作块（二层子菜单）。名字走闭包实参，不靠标签反查"""
        sub = QMenu(title, parent_menu)
        sub.setObjectName("PetMenu")
        sub.setStyleSheet(self._menu_qss())
        for name in names:
            act = sub.addAction(name)
            act.triggered.connect(
                lambda _checked=False, n=name: self.perform_action(n))
        parent_menu.addMenu(sub)
        return sub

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
        bubble = getattr(self, "_bubble", None)
        if bubble is not None:
            bubble.follow(self.frameGeometry())   # 气泡跟着宠物走，别留在原地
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
        self._schedule_egg()                 # 藏起来的这段不算数, 现身重新计时
        if self._has_anim:
            self._update_image(self._current_emotion)

    def hideEvent(self, event):
        """藏起来就停表 —— 24fps 的表挂在看不见的窗口上纯属白烧 CPU"""
        super().hideEvent(event)
        self._player.stop()
        self._idle_timer.stop()
        self._egg_timer.stop()
        bubble = getattr(self, "_bubble", None)
        if bubble is not None:
            bubble.dismiss()                 # 宠物都藏了，气泡还飘着就成鬼了

    def show_and_dance(self):
        """显示并切换开心表情"""
        self.show()
        self.set_emotion("happy")
