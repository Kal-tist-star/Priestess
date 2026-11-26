"""桌宠动画帧播放器 —— 把离线渲染好的 PNG 帧序列按固定 fps 轮播

素材从哪来
----------
`assets/pet/<模型>/<动画>/frame_NNN.png`，由 `ark_models_out/spine/render.js`
从明日方舟 Spine 3.8 基建小人**离线**渲染出来，例如:

    node render.js assets/ark_models/003_kalts assets/pet/003_kalts \\
         --groups "Relax,Interact,Move;Sit,Sleep" 24 256 8

**换装**之后缩放还得**跨外观**统一（否则切一套时装，同一个角色突然变大变小）。
`--scan` 只报数不出帧，用它量出各套的自然缩放，取**最小**的那个当全局 N：

    node render.js <模型> <出目录> --groups "..." 24 256 8 --scan      # 先看数
    node render.js <模型> <出目录> --groups "..." 24 256 8 --scale N   # 各套都用 N

⚠️ `--scan` 报出来的全局缩放 **< 0.35 就别渲**：那说明某个动作的包围盒失控
（凯尔希的 `Special` 是 2191.8×982.7，算进去会把全体压到 0.1095 —— 小四倍）。
本轮的 N = 0.5437621715334593（003_kalts 的自然最小值，也是三套里的最小值）。

同目录另有 `manifest.json`（时长/帧数/取景缩放/该批的居中偏移），供人查，本模块不读它。

⚠️ 三条来自实测的约定，改这个文件前先读:

1. **`assets/` 在 .gitignore 里** —— 全新 clone 上**没有**这些帧。所以本模块一律
   "找不到就当没有"：`set_model()` 返回 False、`play()` 返回 False，调用方据此回落
   到静态图。**任何一条路径都不许留白屏**。
2. **取景要"缩放全域统一、居中按姿势分批"**。两半都是从实测来的:
   · 每个动画**各自**取景 —— 待机切点击反应的那一瞬间角色会跳大小、跳位置
     （实测 Relax 独立取景缩放到 0.5697、Interact 到 0.5650，各自对齐必然对不齐）。
   · 全部**共用一个框**（并集）—— 框会被最宽的姿势撑开。凯尔希站着 330.5×437.9、
     躺下 441.4×190.2，一并集缩放就从 0.5482 掉到 0.4516，**站着的小 20%**，
     只为了迁就一个躺下的姿势。
   所以 `render.js` 用 `--groups "A,B;C,D"` 分批：**缩放取各批里最小的那个**（角色
   大小恒定），**居中各批各算**（站立和躺下本来就该落在画框的不同位置）。实测两批
   0.5482 / 0.5438 → 统一 0.5438，只比"只渲站姿"小 3.8%。
   `--scale N` 是这条规矩再上一层：把"各批取最小"从**一个模型之内**扩到**所有外观
   共用一个数**。居中仍是各批各算 —— 换装不改变"按姿势分批"这一半。
3. **只混播同一批渲出来的帧**。manifest 里 `scale` **全域**相等、同一个 `batch` 的
   `offsetX/offsetY` 相等 —— 两条都由 `tests/test_pet_animation.py` 的门禁钉住，
   另有像素级复核（帧里真的画了多大 ↔ manifest 声称多大）钉"落盘的数不是编的"。

为什么缓存是模块级的
------------------
一整套帧是 160 张 256×256，逐张平滑缩放一次约几十毫秒，**每秒重缩一遍会掉帧**。
故按 (帧目录, 边长, dpr) 缓存缩放结果。键的基数很小（动画数 × 尺寸档数 × 屏幕缩放档，
实际 ≤ 5×2×2），不会无界增长。
"""
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap
from .dpi import current_dpr, scale_pixmap


def find_animations(model_dir):
    """扫出模型目录下的动画: {动画名: 帧目录}，按名排序

    只认"目录里真有 frame_*.png"的子目录 —— 空目录/半截下载不算数。
    """
    d = Path(model_dir)
    if not d.is_dir():
        return {}
    out = {}
    for sub in sorted(d.iterdir()):
        if sub.is_dir() and next(sub.glob("frame_*.png"), None) is not None:
            out[sub.name] = sub
    return out


# (帧目录, 边长, dpr) → [QPixmap]；见模块 docstring「为什么缓存是模块级的」
#
# 上限是**按帧数**算的，不是按套数：dafeiyu 那套现在每个动作 241 帧
# （webm 全量抽帧，24fps 播 = 原速 10 秒；旧版只抽 32 帧却仍按 24fps 播，
# 等于 7.5 倍速 —— 见 scripts/extract_pet_frames.py 的 docstring）。
# 120px 的帧每张 ~57KB，1500 帧 ≈ 86MB，够装两三个大动作又不至于把内存吃满。
_SCALED = {}
_SCALED_ORDER = []
_SCALED_FRAME_BUDGET = 1500


def _evict_scaled():
    """按 LRU 把缓存压回预算内；被逐出的套下次 load_scaled 会重新从盘上取

    队尾是刚用过的，**永远不逐**：哪怕预算被调得比单套还小，也得让当前这套留下，
    否则 load_scaled 每次都把自己刚装好的帧扔出去，播放立刻变空白。
    """
    total = sum(len(v) for v in _SCALED.values())
    while total > _SCALED_FRAME_BUDGET and len(_SCALED_ORDER) > 1:
        key = _SCALED_ORDER.pop(0)
        frames = _SCALED.pop(key, None)
        if frames is not None:
            total -= len(frames)


def load_scaled(frames_dir, size):
    """取某一套帧按 size 缩放后的列表（缓存）；一张都取不到就返回 []

    缓存键含 dpr: 帧是按像素密度烤好的, 窗口挪到缩放不同的屏幕上要按新密度重取
    （Qt6 起高 DPI 默认开, 125% 下 size=100 的帧需要 125 个物理像素）。
    """
    dpr = current_dpr()
    key = (str(frames_dir), int(size), dpr)
    hit = _SCALED.get(key)
    if hit is not None:
        # 命中就挪到队尾 —— 正在播的那一套不许被下一个动作挤掉
        try:
            _SCALED_ORDER.remove(key)
        except ValueError:
            pass
        _SCALED_ORDER.append(key)
        return hit
    out = []
    for f in sorted(Path(frames_dir).glob("frame_*.png")):
        pm = QPixmap(str(f))
        if pm.isNull():
            continue            # 单帧坏了不该让整只消失，跳过它继续
        out.append(scale_pixmap(pm, int(size), int(size), dpr=dpr))
    _SCALED[key] = out
    _SCALED_ORDER.append(key)
    _evict_scaled()
    return out


class FramePlayer(QObject):
    """按 fps 轮播一组帧，往一个 QLabel 上贴

    非循环动画播完发 `finished(动画名)`，调用方接这个信号回到待机。
    """

    finished = pyqtSignal(str)

    def __init__(self, label, parent=None, fps=24):
        super().__init__(parent)
        self._label = label
        self._fps = int(fps)
        self._anims = {}          # 动画名 -> 帧目录
        self._frames = []         # 当前动画缩放后的帧
        self._dir = None
        self._name = None         # 当前动画名（None = 没在播）
        self._loop = True
        self._i = 0
        self._size = 0
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)   # 默认 Coarse 会把 24fps 抖成 15~40
        self._timer.timeout.connect(self._tick)

    # ── 状态 ──
    @property
    def name(self):
        """当前动画名；没在播就是 None"""
        return self._name

    def animations(self):
        return tuple(self._anims)

    def is_playing(self):
        return self._timer.isActive()

    # ── 装载 ──
    def set_model(self, model_dir, size):
        """换模型（角色）：重扫动画并按当前尺寸备帧。有动画返回 True

        `model_dir` 允许是 None（= 这个角色没有动画源），此时照样**清空并停表** ——
        调用方无论有没有素材都该调它，见 DesktopOverlay._load_animation 的说明。
        """
        self.stop()
        self._anims = find_animations(model_dir) if model_dir is not None else {}
        self._size = int(size)
        self._frames = []
        self._dir = None
        self._name = None
        return bool(self._anims)

    def play(self, name, loop=True):
        """开始播某个动画。该名字不存在 / 一帧都读不出来 → False（调用方据此回落）"""
        dir_ = self._anims.get(name)
        if dir_ is None:
            return False
        # 已经在播同一个动画 → 只更新循环标志，**不重头播**
        # （否则鼠标每次划进划出都把待机动作打断重来，看着像卡了一下）
        if name == self._name and self._timer.isActive():
            self._loop = loop
            return True
        frames = load_scaled(dir_, self._size)
        if not frames:
            return False
        self._dir, self._name, self._loop = dir_, name, loop
        self._frames = frames
        self._i = 0
        self._label.setPixmap(frames[0])
        self._timer.start(max(1, int(1000 / self._fps)))
        return True

    def stop(self):
        """停表并忘掉当前动画（标签上最后一帧留着，不清空）"""
        self._timer.stop()
        self._name = None

    def retarget(self, size):
        """尺寸档变了：按新边长重新取帧。**保持当前动画与进度**，不重头播"""
        size = int(size)
        if size == self._size:
            return
        self._size = size
        if self._dir is None:
            return
        frames = load_scaled(self._dir, size)
        if not frames:
            return
        self._frames = frames
        self._i = min(self._i, len(frames) - 1)   # 帧数理论上不变，防越界
        self._label.setPixmap(frames[self._i])

    # ── 驱动 ──
    def _tick(self):
        if not self._frames:
            self._timer.stop()
            return
        nxt = self._i + 1
        if nxt >= len(self._frames):
            if not self._loop:
                self._timer.stop()
                self.finished.emit(self._name)
                return
            nxt = 0
        self._i = nxt
        self._label.setPixmap(self._frames[nxt])
