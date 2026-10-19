"""径向工具菜单 — 参考 N.E.K.O. 的圆形弹出菜单

圆形排列的工具按钮，从中心展开/收起，带旋转动画。

用法:
    from .radial_menu import RadialMenu
    menu = RadialMenu(parent)
    menu.popup(QPoint(x, y))
"""

import math
from PyQt6.QtWidgets import QWidget, QPushButton, QApplication
from PyQt6.QtCore import (
    Qt, QPoint, QSize, QRect, QPropertyAnimation, QEasingCurve,
    QParallelAnimationGroup,
)
from PyQt6.QtGui import QPainter, QColor, QPen, QBrush, QRadialGradient
from .styles import resolved_tokens, apply_px_font, color_alpha


MENU_SIZE = 300       # 圆盘边长(px) —— setFixedSize / 展开中心 / 摆放三处同源
_ANCHOR_GAP = 8       # 翻到锚点另一侧时, 盘边与锚点之间留的空隙(px)

# ── 展开的逐项错落(级联)时长 ───────────────────────────────────
# spec §3.5 的「位置滑入 ≤250ms」管的是**一次**位置滑入; 本菜单按序号逐个弹, 是
# 有意的错落观感, 压平会丢掉它 ⇒ 走**有界例外**(登记在 tests/test_smoke_glass.py
# 的 _CASCADE_SITES)。级联上界必须比"基准 + 步进 × 项数"更硬:
#   · CASCADE_BASE_MS —— 第 0 项那一次**本身就是一次位置滑入**, 故仍取 250;
#   · CASCADE_MAX_MS  —— **真夹住**(下面 setDuration 里的 min), 项数由调用方
#     add_item 决定、本模块不假定个数(见 set_persona 那段说明), 没有这个夹子
#     级联就是**无界**的 —— 调用方多塞几项, 最后一项能飘到秒级。
CASCADE_BASE_MS = 250
CASCADE_STEP_MS = 50
CASCADE_MAX_MS = 400


def available_geometry(anchor: QPoint) -> QRect:
    """锚点所在屏幕的**可用区**(全局坐标) —— 取不到屏幕时退回主屏/虚拟桌面

    为什么是 screenAt(anchor) 而不是 desktop().availableGeometry(): 后者只给主屏,
    而"按钮落在副屏右端"正是越界最典型的现场之一。screenAt 在锚点**不在任何屏幕内**
    时返回 None(窗口被拖出桌面边界、离屏平台上越界的点 —— 实测
    screenAt(QPoint(5000,5000)) is None), 而这恰恰是"越界最严重"的时刻: 就地放弃
    等于不修, 所以退回主屏, 由调用方夹进去。
    """
    app = QApplication.instance()
    screen = None
    if hasattr(app, "screenAt"):        # Qt >= 5.10
        screen = app.screenAt(anchor)
    if screen is None:
        screen = app.primaryScreen()
    if screen is not None:
        return screen.availableGeometry()
    return app.desktop().availableGeometry()      # 老 Qt(无 screenAt)兜底


def _place_axis(center: int, size: int, lo: int, hi: int, gap: int) -> int:
    """单轴摆放 → 该轴的起点坐标; lo/hi 是可用区在该轴上的**闭**端点

    三个候选**都要过"完整落在 [lo,hi] 内"这一关**才采用 —— 尤其②: 锚点被拖到屏幕
    之外时(窗口比屏幕宽、多屏拔掉一块), "翻到另一侧"算出来仍可能在区内落不下,
    那时必须退到③, 否则这条不变量(menu_pos 的整个卖点)会从后门破掉。
    """
    if size >= hi - lo + 1:            # 屏比盘还小: 只能贴上界, 没有更好的选择
        return lo
    centered = center - size // 2
    if lo <= centered and centered + size - 1 <= hi:
        return centered                                   # ① 居中放得下
    before = center - size - gap
    if lo <= before and before + size - 1 <= hi:
        return before                                     # ② 翻到锚点左/上侧
    after = center + gap
    if lo <= after and after + size - 1 <= hi:
        return after                                      # ② 翻到锚点右/下侧
    return max(lo, min(centered, hi - size + 1))          # ③ 内推贴边


def menu_pos(center: QPoint, size: QSize, avail: QRect, gap: int = _ANCHOR_GAP) -> QPoint:
    """圆盘左上角 —— 保证整块落在 avail 内; 越界时先"翻到锚点另一侧"再内推

    **纯函数**(几何全在这里, 不碰任何控件): 门禁可以直接喂矩形, 不必造窗口;
    popup() 只是把 available_geometry(锚点) 与 self.size() 传进来。

    三档, 每个轴**独立**退让:
      ① 居中放得下 → center ∓ size/2 —— **原设计**(圆盘扣在按钮上), 不动;
      ② 越界 → 整块翻到锚点另一侧(留 gap): 按钮在右下角时圆盘落在它的左上;
      ③ 另一侧也放不下(锚点贴边/屏比盘窄) → 把①夹进 avail(贴边)。
    **"翻转先于内推"是刻意的**: 只夹不翻会让圆盘压住按钮自己(右下角的按钮被它的
    菜单盖住, 用户看不到自己点了哪儿), 翻过去既解决越界又保住按钮可见。
    """
    return QPoint(
        _place_axis(center.x(), size.width(), avail.left(), avail.right(), gap),
        _place_axis(center.y(), size.height(), avail.top(), avail.bottom(), gap),
    )


def item_qss(tok: dict) -> str:
    """菜单项样式表 —— 从令牌出, 单出口(P3C-3c)

    取色一律走令牌: 旧代码取旧主题的 neon_cyan(与角色无关的霓虹青, 切角色纹丝
    不动 —— 正是本任务的靶子)与 bg_card(深色档是 rgba 白纱, color_alpha 里的
    QColor 解析不了 rgba(), 会静默画成黑色)。圆盘底用 overlay_bg: 它是令牌层
    指定的"浮层底"(抽屉/浮层同款口径), 且两种模式都是 #RRGGBB —— 半透明圆盘
    叠在聊天区之上, 得盖得住下层文字。

    **必须是函数、不能只写在 __init__ 里**: 菜单对象被 chat_view 缓存(只在首次
    点 ⋯ 时构造), 项的内联样式表一旦烘死就再也不会跟着切角色/切主题走 ——
    实测过"开过一次菜单(银狼)再切流萤, 盘底 paintEvent 已是青色、各个项还是
    银狼紫"。构造与重刷共用本函数, 才有单一真相。

    项数由调用方 add_item 决定, 本模块不假定个数(P3C-4 起 chat_view 的 ⋯ 溢出
    菜单只装 2 项: 搜索消息 / 微信连接 —— 语音/通话/游戏已搬成行内键)。

    **描边 alpha = 120(P3C-4 回归的"一团黑"里那一半可读性)**: 项底的两个 stop
    分别是 primary@20 与 overlay_bg@95, 而**盘底自己就是 overlay_bg@50..80**
    (见 paintEvent) —— 深色档下 overlay_bg=#0d1117, 于是"项的边"与"盘底"是同一个
    颜色, 项的填充与盘底合成后**对比度 ≈ 1.05:1**(实测抓帧: 项内 (12,15,23) /
    项外 (11,14,20), 两色都是叠在 #0d1117 上的结果); 旧值 30 的描边也只有
    ≈ 1.3:1 —— 项的轮廓整个看不出来, 只剩 emoji 字形在飘。120 把描边像素抬到
    (51,57,113)(对盘底 (12,15,23) ≈ 2:1; 抓帧沿半径扫"填充→描边"的边界读到
    3.34 —— 门禁用这个口径, 见 tests/test_chat_glass.py 的
    test_radial_menu_item_outline_is_visible_in_dark), 高于本仓深色档"卡片压在浮层
    上"自己的抬升档(bg_card 白纱 6% ≈ 1.16:1), 而**仍低于 hover 态**(hover 的
    border-color 是 primary 全值)—— 静息/悬停的阶梯没变, 只是静息不再等于隐形。
    **只动这一个数**: 填充/盘底/几何一律没动(那三样不是"看不清"的成因)。
    """
    return f"""
        QPushButton {{
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                fx:0.5, fy:0.5,
                stop:0 {color_alpha(tok["primary"], 20)},
                stop:1 {color_alpha(tok["overlay_bg"], 95)});
            color: {tok["primary"]};
            border: 1.5px solid {color_alpha(tok["primary"], 120)};
            border-radius: 24px;   /* 48px 按钮之半 = 正圆 */
        }}
        QPushButton:hover {{
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
                fx:0.5, fy:0.5,
                stop:0 {color_alpha(tok["primary"], 40)},
                stop:1 {color_alpha(tok["overlay_bg"], 90)});
            border-color: {tok["primary"]};
        }}
    """


class RadialMenuItem(QPushButton):
    """径向菜单项"""

    def __init__(self, icon: str, label: str, parent=None):
        super().__init__(icon, parent)
        self._label = label
        self.setFixedSize(48, 48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(label)
        # 字号走 px 口径(P3C-3): 旧代码是 mono_font(16) —— 它的第二个参数是 **pt**,
        # 本机 120 DPI 下按 120/72 换算, 菜单项字形比正文还大。设计值 16 保持不动
        # (只换单位不换观感, 同 P3C-2b 裁定); 档位表 body/sub/hint 里没有 16 档,
        # 硬套会顺手改掉观感。
        # **P6 补齐登记**: 菜单对象被**缓存**(`_show_tool_menu` 里只建一次),
        # 而 popup() 只重出**内联样式表**、不重发字体 ⇒ 项的字形定格在"第一次
        # 打开菜单那一刻"的 base 上, 之后改字号永远到不了它。
        # 字重走登记(F3 2026-09-16): item_qss 的 `QPushButton { … font-weight: bold }`
        # 是同一个 QFont 的**第二个**写入者(QSS 赢) ⇒ 登记形同虚设; bold 与
        # `font-weight: bold` 同值(75), 实测逐字节零变化。
        apply_px_font(self, 16, "mono", bold=True)
        self.refresh_theme()

    def refresh_theme(self):
        """按**当前**令牌重出样式 —— 由 RadialMenu.popup() 每次打开时调用"""
        self.setStyleSheet(item_qss(resolved_tokens()))


class RadialMenu(QWidget):
    """径向工具菜单 — 圆形弹出菜单"""

    def __init__(self, parent=None):
        super().__init__(parent)
        # **Qt.Popup(P3C-4 回归的"无法取消")**: 旧标志是 FramelessWindowHint|Tool|
        # WindowStaysOnTopHint + WA_ShowWithoutActivating —— 于是它谁也不激活、
        # 拿不到键盘, keyPressEvent/focusOutEvent 那两支**永远收不到事件**: Esc
        # 是死代码, 点外面也没人管(Qt.Popup 才是让 Qt 自己处理"点外部关闭"的那个
        # 标志: 弹出后它是 activePopupWidget, 外部按下会让 Qt 收起它并吞掉那次按下
        # —— 官方 QMenu 同款)。本来就没有第三只手去装全局事件过滤器, 所以选标志
        # 而不是自己过滤: 少一套"谁来摘掉过滤器"的生命周期。
        # Tool 被去掉是**有意的**: 窗口类型是位域, Popup(0x9) 与 Tool(0xb) 混用
        # 语义不明; 两者都不进任务栏, 观感没变。
        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(MENU_SIZE, MENU_SIZE)

        self._items = []
        self._anim_group = None
        self._expanded = False

    def add_item(self, icon: str, label: str, callback):
        """添加菜单项

        **先 hide 再跑回调**(顺序是刻意的, 不是随手): 开了 Qt.Popup 之后菜单在
        显示期间握着鼠标/弹出态, 而回调里可能弹**模态**对话框(搜索消息那项就是
        QInputDialog.getText) —— 先收起自己再进回调, 弹出态在对话框出现前就退干净
        了, 不指望"Qt 看见模态框会替我收 popup"。
        """
        item = RadialMenuItem(icon, label, self)
        item.clicked.connect(self.hide)
        item.clicked.connect(callback)
        item.hide()
        self._items.append(item)

    def popup(self, center: QPoint):
        """在指定位置弹出菜单

        P3C-3c: 每次弹出都按**当前**令牌重出各个项的样式(多少个项由调用方决定,
        见 item_qss 的说明)。菜单对象被 chat_view 缓存(只建一次), 而项的内联样式
        表是按构造那一刻的角色色烘的 —— 不在这里重刷, "开过一次菜单再切角色"就会
        看到盘底(paintEvent 每次重绘取令牌)与各项两套色。选"在 popup 重刷"而不是
        "在 refresh_theme 里重建整个菜单": 菜单不是常驻面(只在弹出时可见), 开时取
        当前令牌最自然, 也不必把工具组的构造逻辑从 _show_tool_menu 搬走(那是
        Task 4 的范围)。

        **边界(已知残余)**: 只在**每次弹出时**取当前令牌 —— 菜单**开着的时候**切
        角色/切主题, 这些项不会即时跟随(盘底会跟, 因为它每帧重绘)。要做到即时
        跟随得订阅"令牌变了"的通知, 那是把第三类东西塞进 refresh_theme() 的准入线
        (那里只放没有别的重建路径的面), 本任务明确不做 —— 用户重新点一次 ⋯ 即可。

        **位置(P3C-4 回归的正题)**: 旧实现是 `move(center - 150)` —— 把 300×300 的
        圆盘**居中扣在按钮上**。P3C-4 把 ⋯ 从输入行左端搬到右端(紧邻发送键, 窗口
        右下角)之后, 这个假设就崩了: 实测离屏 800×600 下锚点 (797,597) 时
        geometry 是 (647,447,300,300), 落在屏内的只有左下角 153×153 —— 两个项全在
        可见区外, 用户看到的是一团黑角。现在交给 menu_pos(): 居中放得下就还是原样,
        越界则**翻到锚点另一侧**(右下角的按钮 ⇒ 圆盘落在它左上), 再不行才内推贴边。
        """
        for item in self._items:
            item.refresh_theme()
        self.move(menu_pos(center, self.size(), available_geometry(center)))

        # 展开动画
        self.show()
        self._expand()

    def _expand(self):
        """展开菜单项"""
        if self._anim_group:
            self._anim_group.stop()

        cx, cy = MENU_SIZE // 2, MENU_SIZE // 2  # 中心点(必须与 setFixedSize 同源)
        radius = 100
        count = len(self._items)
        self._anim_group = QParallelAnimationGroup()

        for i, item in enumerate(self._items):
            # 计算目标位置（圆形排列，从顶部开始顺时针）
            angle = -math.pi / 2 + (2 * math.pi * i / count)
            target_x = int(cx + radius * math.cos(angle) - 24)
            target_y = int(cy + radius * math.sin(angle) - 24)

            item.move(cx - 24, cy - 24)  # 从中心开始
            item.show()

            # 位置动画
            pos_anim = QPropertyAnimation(item, b"pos")
            pos_anim.setDuration(min(CASCADE_BASE_MS + i * CASCADE_STEP_MS,
                                     CASCADE_MAX_MS))
            pos_anim.setStartValue(QPoint(cx - 24, cy - 24))
            pos_anim.setEndValue(QPoint(target_x, target_y))
            pos_anim.setEasingCurve(QEasingCurve.Type.OutBack)

            self._anim_group.addAnimation(pos_anim)

        self._anim_group.start()
        self._expanded = True

    def paintEvent(self, event):
        """绘制背景

        **try/finally 收尾(P3C-3e)**: 帧内任何一个异常都会让 `p.end()` 不被执行,
        而"未收尾的 QPainter + 它的 paint device"会被 traceback 里的帧链**长期
        拴住**(测试侧保留 LogRecord 就是这条链: record.exc_info → traceback → 帧 →
        QPainter), 等控件销毁后 GC 再碰到它 → **访问违例**(实测 exit=139, 连
        summary 都打不出来)。把 end() 放进 finally, 这类异常就只留下"这一帧画到
        一半", 不再变成崩溃源 —— 未来任何在 QPainter(self) 与 end() 之间抛的异常
        都适用, 不只是下面这处历史缺陷。
        """
        if not self._expanded:
            return

        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)

            # 每次重绘都按当前令牌取值 → 切角色/切主题跟着走(与旧代码取 theme() 的
            # 时机相同, 只是换了来源)
            tok = resolved_tokens()

            # 半透明圆形背景 —— 底用 overlay_bg(浮层底令牌), 向边缘淡出到全透明
            gradient = QRadialGradient(150, 150, 140)
            gradient.setColorAt(0, QColor(color_alpha(tok["overlay_bg"], 80)))
            gradient.setColorAt(0.5, QColor(color_alpha(tok["overlay_bg"], 50)))
            gradient.setColorAt(1, QColor(0, 0, 0, 0))
            p.setBrush(QBrush(gradient))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(10, 10, 280, 280)

            # 中心按钮
            center_gradient = QRadialGradient(150, 150, 30)
            center_gradient.setColorAt(0, QColor(color_alpha(tok["primary"], 30)))
            center_gradient.setColorAt(1, QColor(color_alpha(tok["primary"], 10)))
            p.setBrush(QBrush(center_gradient))
            pen = QPen(QColor(color_alpha(tok["primary"], 40)))
            # setWidthF 而不是 setWidth: QPen.setWidth 是 **int** 槽, 传 1.5 会抛
            # TypeError —— 而它抛在 p.setPen(pen) **之前**, 于是 ①中心圆的描边永远
            # 画不出来(笔还是上一行的 Qt.NoPen), ②展开动画期间**每帧**刷一条未捕获
            # 异常; ③在**只有 gui 模块被 import** 的进程里(仍是 PyQt 默认钩子)它
            # 会让进程 qFatal 静默退出(实测 exit=127、无任何输出)。
            # 该行源自更早的提交(7752165), 不是 P3C-3 引入; 由
            # tests/test_chat_glass.py::test_radial_menu_paints_without_raising 钉住。
            pen.setWidthF(1.5)
            p.setPen(pen)
            p.drawEllipse(125, 125, 50, 50)
        finally:
            p.end()

    def keyPressEvent(self, event):
        """Esc 收掉自己 —— **显式**写一遍, 不依赖 Qt 的默认实现

        Qt 的 QWidget::keyPressEvent 对 Qt::Popup 窗口自带 "Esc → close()", 所以
        加上标志之后这一支其实是冗余的(实测: 把这里换成 pass, Esc 照样能关 ——
        真正关掉它的是 Qt)。之所以仍写出来: ①可读性 —— "怎么取消"应该在本文件里
        看得见, 而不是靠读者知道 Qt 的那个隐含分支; ②标志万一被改回去(比如有人
        为了别的原因换掉 Qt.Popup), 取消路径不会跟着一起消失。
        """
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        super().keyPressEvent(event)

    def focusOutEvent(self, event):
        self.hide()
        super().focusOutEvent(event)
