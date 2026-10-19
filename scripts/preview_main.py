"""渲染真实主窗口整窗 → PNG(离线沙箱: 不连网/不起微信/不截屏/不写真实数据)

用法:
    python scripts/preview_main.py                      # 四种组合(银狼/流萤 × 深/浅) + 总览
    python scripts/preview_main.py <角色> <dark|light>   # 单组合(角色可给 slug 或中文名)

输出(.superpowers/preview/):
    main_<角色>_<模式>.png          整窗
    main_<角色>_<模式>_drawer.png   整窗 + 历史抽屉打开
    main_overview.png               四组合总览(2×2; 仅全量模式下生成)

────────────────────────────────────────────────────────────────────────
出图的三个已实测坑(改动前先读, P3A-5 质量审查实测过):
1. **必须 show() + 跑一轮事件循环之后再触发导航**。`_drawer_anchor()` 取的是
   布局激活后的真实控件几何; 未 show 就开抽屉, 内容面会落到
   QRect(46, 78, 340, 672)(正确值 (48, 123, 340, 627)), 而且随后 show()
   **不会**自动纠正(只有重开抽屉才变对) —— 图上会看到抽屉压住角色头部、
   下缘超出可视区。
2. **窗口外壳与令牌层是两套状态**。令牌层(styles.set_theme_mode)只管玻璃件,
   标题栏/角色头部/中央渐变走的是旧 `Theme`; 只在构造后切令牌模式会得到
   "深色外壳 + 浅色抽屉"的假浅色图(P3A-5 的 16 张全是这样)。所以这里在
   **构造 MainWindow 之前**就 set_theme()/set_persona_accent(), 构造完再走一次
   完整的 `_on_theme_switch()`(apply_theme + _propagate_theme)刷新路径。
   ✅ 标题栏那一带**已在 P4-3 收口**(本脚本不改生产代码, 但这条遗留已由生产侧修掉):
   条内 7 件认领 objectName、零内联表, 色由 `get_titlebar_style()` 从条下发,
   `_refresh_titlebar()` 挂在切主题与切角色两个漏斗上。**改前实测**: 浅色档启动
   (配置 ui.theme=light, 受支持路径)时 `PURESIS` 的墨色是**深色档烘死**的 `#f0e8ff`、
   对条底 `#ede4ff` 只有 **1.03:1**(字形照画, 等于看不见), `// 角色名` 在**默认
   深色档**是 **1.77:1**。收口后分别为 12.22 / 5.79(浅色 3.01)。
   ⚠️ **旧措辞"这只在运行期切主题时显形"是错的**(P4-3 复核订正): 浅色持久配置的
   **启动路径**同样显形、而且更糟(标题直接看不见); 它只对本脚本"构造前先 set_theme()"
   这条路径成立。所以本脚本的浅色图里那几件是**真浅色档**(实测 PURESIS 13.92:1),
   不是深色档残留(P3A-6 终审订正)。本脚本因此**看不到**上面那个 1.03:1。

   ✅ **P5-A 已收口** —— **P5-B7 复核订正**: 本节原文写的是「仍未收口的是条**正下方**
   那道 3px `NeonDivider`: `sw_decor.NeonDivider.paintEvent` 读 `theme().neon_cyan
   / neon_pink` —— 跟主题、**不跟角色**」。那句话描述的是 **`4ed45b9`(P5-A)之前**的
   状态; 今天它取 `resolved_tokens()["primary"]`(单出口 `accent_color()`, 该键
   `design_tokens.py:278` 已按模式折叠), 两条轴各有一条像素门禁:
   角色轴 = `test_neon_divider_takes_the_persona_accent_at_low_alpha`(拟合 + 刷新钩子 spy),
   模式轴 = `test_neon_divider_follows_the_theme_axis_too`。
   ⚠️ 本脚本出图时若在那条线上仍读到青→品红, 那是**渲染没跟上**(自绘件无定时器),
   不是取色没迁 —— 别照抄这句话当结论。

3. **窗口是 FramelessWindowHint + WA_TranslucentBackground**, 整窗 grab() 带
   alpha、四角透明 —— 存图前先合成到不透明底, 否则角上发透明/发黑。

────────────────────────────────────────────────────────────────────────
P3A-6 逐张目检的发现(下面这些**都**不由 P3A 引入; 其中 c 与 e 的文字色部分已在
P3A-6 收口轮修掉, 其余属 P4/P3B, 本脚本不改生产代码):
  ⚠️ **P5-T9 复核后更新**: 那句「其余属 P4/P3B」**已经落地完了** —— a/c 两轮修掉，
     d 由 P3B/P3C 做完（见下）。**今天真正还活着的只剩 b 一条**（等 B2），
     e 的三角也仍在（登记为 B6，纯装饰）。
  a. ~~**标题栏**整条仍在旧 `Theme` 上: 内部 QLabel(◆ logo / PURESIS / v4 徽记 /
     `// 角色名`)的颜色是 `_create_titlebar` 构造期烘死的, 切主题只重下发背景
     (`get_titlebar_style()`), 文字色不跟着走。~~ —— **P4-3 已全部修掉**: 条内 7 件
     (◆ logo / ⚙ ─ ✕ / PURESIS / `// 角色名` / 微信状态)认领 objectName、零内联表,
     色只从 `get_titlebar_style()` 一个出口下发, `_refresh_titlebar()` 挂在切主题与
     切角色两个漏斗上; v4 徽记单独重发(`NeonBadge.set_color` 烘进自己的表)。
     顺带订正本条旧措辞: 当时烘死它们的是**旧 Theme 的霓虹常量**(neon_cyan/neon_pink)
     与旧 `text_*`, 与角色无关, 连切角色都永远不变 —— 不只是"切主题不重刷"。
  b. **角色头部**同理走旧 `Theme`(`_propagate_theme` 确实会重刷, 但取的是旧
     Theme 的 `text_secondary`/`text_hint`, 不是令牌层 + `_PERSONA_INFO` 里硬编码的
     徽记色), 实测渲染对比度: 深色 tagline **1.77:1**、浅色 tagline 2.27:1、
     浅色描述 4.13:1 —— 深色那行基本读不出来(浅色 13.92:1 的只有角色名)。
     —— ⚠️ **P5-T9 复核**: 本条**仍然准确, 不是「一半过时」**。实测取色点:
     `main_window.py:491 t = theme()`、`:519/:533/:537` 分别取旧 Theme 的
     `text_primary`/`text_secondary`/`text_hint`，切主题的**重发**路径
     `:1672-1680` 同样从旧 Theme 取 ⇒ 深色下那行依旧读不出来。
     它要**等 B2 落地之后**才作废 —— 在那之前别划掉它。
  c. ~~**历史抽屉**内容面还是旧皮肤(`historyList` 的 `background:
     theme().bg_gradient_start` + 霓虹标题条), 故它在浅色下与背后聊天区同色、
     看不出是一块浮层~~ —— **P3A-6 收口已修**: 列表底改 `overlay_bg`、标题走
     #GlassDrawerTitle 契约、按钮/分隔线/选中态取令牌 primary, 浅色下抽屉体
     (#f7f8fc)与聊天区(#ede4ff)已可区分。剩下的历史**条目布局**仍属 P4。
  d. ~~**聊天区与输入行**整体仍是旧主题(发送键在深色下是旧霓虹青、在浅色下是令牌
     紫), 属 P3B。~~ —— **P3B/P3C 已完成**: 聊天区认领 `#GlassUserBubble`/
     `#GlassAiBubble`/`#GlassScroll`, 输入行认领 `#inputContainer`/`#GlassInput`/
     `#GlassInputHint`/`#GlassSendBtn`(`chat_view.py:225/238/254/315`);
     发送键在 P3C 已从霓虹青渐变改成**角色色实心**。`chat_view.py` 里剩下的
     几处 `setStyleSheet` 都在**构建期**、且取的是令牌（`:780` 是 `tok['primary']`），
     不是旧 `Theme` —— 见该文件 `:405-428` 那段 P3C-1 记账。
  e. 图标栏「⋯」按钮右下角多出一个小三角(与 ⋯ 叠在一起): 它是 QPushButton 挂了
     QMenu, 未压掉 `::menu-indicator` 子控件(P3A-6 终审订正: 不是 QToolButton)。
     —— 同一处的**文字色**缺陷已在本轮修掉(#GlassRailItem 补 color, 深色下原为
     1.43:1 的调色板黑), 三角是纯装饰残留。
对比度口径: 取该区域在真实渲染图上的底色与众数墨色, 用
`design_tokens.contrast_ratio` 算 WCAG 比值(阈值 3.0, 与 P2 的浅色门禁同口径)。

沙箱(必须): `MainWindow.__init__` 排了 _check_api_health(2s) /
_auto_start_wechat(3s) / _db_health_check(3s) / _update_realtime_info(5s) 与常驻
_realtime_timer; 真实 config 的 game_mode_enabled 默认 True 会起 ScreenService
对**真实桌面**截图 + OCR, 并写真实的 data/chats.db 与 data/memories。下面
_sandbox() 的口径与 `tests/test_smoke_glass.py` 的 main_window fixture 一致。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")   # 要文字就得上真实平台
ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEvent, QEventLoop, QPoint, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

OUT_DIR = ROOT / ".superpowers" / "preview"

# 四种组合(角色 × 深浅)。银狼=默认角色, 流萤=暖色档, 两条色路都出图。
ALL_COMBOS = (("silver_wolf", "dark"), ("silver_wolf", "light"),
              ("flare", "dark"), ("flare", "light"))


# ── 沙箱 ────────────────────────────────────────────────────────────

def _sandbox(tmp: Path):
    """把真实副作用逐个挡掉(口径同 tests/test_smoke_glass.py 的 main_window fixture)"""
    from src.core import chat_manager
    from src.gui import main_window
    from src.models.config import ConfigManager
    from src.services import memory_service
    from src.services.storage_service import StorageService

    # 配置/聊天库/记忆目录全部指向 tmp —— 预览不得写用户的 settings.json / chats.db / memories。
    # 游戏模式必须显式关掉: 它默认 True, 一开就起 ScreenService 常驻线程对**真实桌面**截图 + OCR。
    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False}, "ui": {"theme": "dark"}}),
        encoding="utf-8")
    main_window.ConfigManager = lambda *a, **k: ConfigManager(str(tmp / "settings.json"))
    chat_manager.StorageService = lambda *a, **k: StorageService(str(tmp / "chats.db"))
    mem = tmp / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    memory_service._memory_dir = lambda: mem
    # 四个延迟回调必须挡: 真跑起来就是打网络 / 起微信桥接 / 拉天气 / 写项目根下的
    # data/cache/db_state.json(沙箱外)。QTimer.singleShot 的静态定时器停不掉, 只能换实现。
    for name in ("_auto_start_wechat", "_check_api_health",
                 "_update_realtime_info", "_db_health_check"):
        setattr(main_window.MainWindow, name, lambda self: None)
    # 托盘的 QSystemTrayIcon 与出图无关: 四个组合会留四个托盘图标, 换空实现
    main_window.MainWindow.init_tray = lambda self: setattr(self, "tray_icon", None)


def _quiesce(win):
    """停掉窗口自带的常驻定时器 + 藏起桌宠

    停定时器不是为了出图(静态骨架与它们无关), 而是因为 _sync_timer(1.5s)/
    _status_timer(3s) 会在 processEvents 里真的触发; 桌宠是独立的顶层窗口, 会
    在出图期间弹到真实桌面上。
    """
    for timer in win.findChildren(QTimer):
        timer.stop()
    pet = getattr(win, "pet_overlay", None)
    if pet is not None:
        for timer in pet.findChildren(QTimer):
            timer.stop()
        pet.hide()


# ── 事件循环 / 取样 ─────────────────────────────────────────────────

def _pump(app, ms):
    """真的跑一段事件循环 —— 布局激活、首帧渲染都要它(processEvents 不够)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _flatten(pix: QPixmap, bg: QColor) -> QPixmap:
    """整窗图合成到不透明底(坑 3): 窗口四角是透明的, 直接存会得到透明/发黑的角"""
    out = QPixmap(pix.size())
    painter = QPainter(out)
    painter.fillRect(out.rect(), bg)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    return out


def _pixel(img, x, y) -> str:
    return QColor(img.pixel(x, y)).name()


def _drawer_viewport_point(win, attr):
    """(图片坐标上的取样点) —— 落在抽屉滚动**视口内部**

    P3A-5 的探针取的是内容面左下角, 那是布局的 16px 边距、正好在视口之外, 于是
    "视口按调色板 Base 画成 #efefef"整个漏掉了(深色抽屉 82% 面积白板)。
    """
    from PyQt6.QtWidgets import QAbstractScrollArea
    content = getattr(win, attr).content
    scroll = (content.findChild(QAbstractScrollArea, "GlassScroll")
              or content.findChild(QAbstractScrollArea))
    if scroll is None:
        return None
    vp = scroll.viewport()
    p = vp.mapTo(win, vp.rect().topLeft())
    return QPoint(p.x() + 4, p.y() + 4)


def _rail_report(img, win, tokens):
    """图标栏**逐控件**自检 —— 每个可见控件取"面"色, 带文字的再取"墨"色

    只取一个固定坐标会漏: P3A-6 终审实测自检取 (23, 400), 永远扫不到 y≈727 的
    ⋯, 于是终端上"图标栏 12.76:1"全绿, 而 ⋯ 的 1.43:1(调色板黑叠深底)就在同一根
    栏里。Rail 上只有 ⋯ 有文字, 所以"有字"那一路必须按调色板查墨色, 不能只看面。
    """
    import collections
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QWidget
    from src.gui.design_tokens import contrast_ratio
    out = []
    for w in win._sidebar.findChildren(QWidget):
        if w.isHidden() or w.width() < 8 or w.height() < 8:
            continue
        r = w.geometry()
        tl = w.mapTo(win, QPoint(0, 0))
        box = collections.Counter()
        for y in range(tl.y() + 3, tl.y() + r.height() - 3):
            for x in range(tl.x() + 3, tl.x() + r.width() - 3):
                box[img.pixel(x, y)] += 1
        if not box:
            continue
        face = QColor(box.most_common(1)[0][0]).name()
        name = w.objectName() or type(w).__name__
        if hasattr(w, "text") and w.text():
            ink = w.palette().color(QPalette.ColorRole.ButtonText).name()
            out.append(f"{name}(有字) 墨 {ink} 面 {face} {contrast_ratio(ink, face):.2f}:1")
        else:
            out.append(f"{name} 面 {face} "
                       f"对正文 {contrast_ratio(tokens['text_primary'], face):.2f}:1")
    return out
def _chan_delta(a, b) -> int:
    """两个颜色的**逐通道最大差** —— 仓里既有的残差口径

    不用欧氏距离: 三通道各差 30 的混色会被读成"接近", 而它就是另一种颜色。
    """
    ca, cb = QColor(a), QColor(b)
    return max(abs(ca.red() - cb.red()),
               abs(ca.green() - cb.green()),
               abs(ca.blue() - cb.blue()))


def _header_text_report(img, tokens, win):
    """角色头部三条文字的**墨色**对令牌层的残差(P5-B2) → (读数, 缺陷)

    头部是文字色, 而文字在离屏平台**画不出来**(本机 offscreen 无字体渲染, 见
    tests/test_smoke_glass.py 的模块 docstring) —— 所以"切主题后头部文字到底什么
    色"这件事, pytest 那条路只能核样式表字符串, 落到像素只能在这条真实平台的
    预览路径上。

    "墨色"取**离底色够远的像素里的众数**, 不是"最远那个": 最远那个会被 ClearType
    的 RGB 镶边带偏(实测同一格字, 最远像素偏红/偏蓝, 众数才是字芯)。

    判据是**残差**, 不是"看着像": 迁移前这里 12~92(墨色恒等于旧 Theme 的
    #f0e8ff/#8878b8/#4a3870, 与令牌层无关), 迁移后 0。
    """
    import collections
    from src.gui.design_tokens import contrast_ratio
    parts, bad = [], []
    for role, key in (("name", "text_primary"), ("desc", "text_secondary"),
                      ("tagline", "text_hint")):
        lab = getattr(win, "_header_" + role, None)
        if lab is None or not lab.isVisible() or not lab.text():
            continue
        tl = lab.mapTo(win, QPoint(0, 0))
        if not (0 <= tl.x() and 0 <= tl.y()
                and tl.x() + lab.width() <= img.width()
                and tl.y() + lab.height() <= img.height()):
            continue
        # 抽屉开着时会把头部压住 —— 那时量到的是抽屉的底, 不是它的
        under = win.childAt(tl.x(), tl.y())
        if under is not lab and not lab.isAncestorOf(under):
            parts.append(f"头部{role} 被盖住(其上是 {under})")
            continue
        box = collections.Counter()
        for y in range(tl.y(), tl.y() + lab.height()):
            for x in range(tl.x(), tl.x() + lab.width()):
                box[img.pixel(x, y)] += 1
        if not box:
            continue
        face = box.most_common(1)[0][0]
        ink = collections.Counter({p: n for p, n in box.items()
                                   if _chan_delta(p, face) > 60})
        if not ink:
            parts.append(f"头部{role} 无字芯像素(抗锯齿吃掉了?)")
            continue
        imode = ink.most_common(1)[0][0]
        res = _chan_delta(imode, tokens[key])
        ratio = contrast_ratio(QColor(imode).name(), QColor(face).name())
        parts.append(f"头部{role} 墨 {QColor(imode).name()} 残差 {res} "
                     f"屏上 {ratio:.2f}:1")
        if res:
            bad.append(f"头部{role} 墨色不是令牌层的 {key}={tokens[key]}"
                       f"(残差 {res})")
        if ratio < 3.0:
            bad.append(f"头部{role} 屏上 {ratio:.2f}:1 < 3.0")
    return parts, bad


def _readability(img, tokens, win, drawer_pt=None) -> str:
    """逐控件/取样点算对比度 + 深色下白板面积占比

    这是"交图前先看一眼"的机器口径: P3A-5 交过一张"深色下 82% 面积是白底、
    正文对比度 1.04:1"的图, 靠规格审查才发现。这里把同一件事印在终端上。
    """
    from src.gui.design_tokens import contrast_ratio
    parts = list(_rail_report(img, win, tokens))
    _hdr_parts, bad = _header_text_report(img, tokens, win)
    parts += _hdr_parts
    probes = [("聊天区", QPoint(600, 400))]
    if drawer_pt is not None:
        probes.append(("抽屉视口", drawer_pt))
    for name, pt in probes:
        if not (0 <= pt.x() < img.width() and 0 <= pt.y() < img.height()):
            continue
        px = _pixel(img, pt.x(), pt.y())
        ratio = contrast_ratio(tokens["text_primary"], px)
        parts.append(f"{name} {px} {ratio:.2f}:1")
        if ratio < 3.0:
            bad.append(f"{name}({px}) {ratio:.2f}:1 < 3.0")

    # 白板探测: 深色档下大片亮底 = 视口/背景没吃到契约底(P3A-5 的缺陷签名)
    if tokens["mode"] == "dark":
        small = img.scaled(img.width() // 4, img.height() // 4,
                           Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        light = total = 0
        for y in range(small.height()):
            for x in range(small.width()):
                c = QColor(small.pixel(x, y))
                total += 1
                if (c.red() * 299 + c.green() * 587 + c.blue() * 114) / 1000 > 204:
                    light += 1
        frac = light / max(total, 1)
        parts.append(f"深色亮底占比 {frac:.1%}")
        if frac > 0.30:
            bad.append(f"深色下 {frac:.1%} 面积是亮底(疑似白板)")
    return " | ".join(parts) + (("   ⚠️ " + "; ".join(bad)) if bad else "")


# ── 渲染一组 ────────────────────────────────────────────────────────

def render_combo(app, persona_key: str, mode: str, tmp: Path) -> dict:
    """渲染一种组合(角色 × 深浅), 返回 {后缀: 文件路径}"""
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.main_window import MainWindow

    accent = resolve_accent(persona_key)
    theme_name = "day" if mode == "light" else "night"

    # 坑 2: 外壳与令牌层都得在构造**之前**定好 —— 构造后再切只能刷到一半
    # (settings.json 里的 ui.theme 也要一致, 否则 apply_theme() 会把模式翻回去)
    (tmp / "settings.json").write_text(json.dumps(
        {"chat": {"game_mode_enabled": False},
         "ui": {"theme": "light" if mode == "light" else "dark"}}), encoding="utf-8")
    styles.set_theme(theme_name)
    styles.set_persona_accent(accent.key)

    win = MainWindow()
    _quiesce(win)
    # 哨: 游戏模式必须真关着 —— 那条线程会对真实桌面截图 + OCR
    assert not getattr(win.chat_manager.screen_service, "is_running", False), \
        "预览里起了屏幕监控线程 —— 它会截图并 OCR 真实桌面"

    win.resize(1200, 750)
    win.show()                       # 坑 1: 先 show + 跑事件循环, 再触发导航
    _pump(app, 120)
    QApplication.setActiveWindow(win)
    win._on_theme_switch(theme_name)          # 完整刷新路径(apply_theme + _propagate_theme)
    win._update_persona_ui(accent.label)      # 真实切角色路径(令牌色 + Rail 重刷)
    _pump(app, 150)

    tokens = styles.resolved_tokens()
    out = {}
    base = OUT_DIR / f"main_{accent.key}_{mode}"
    # 不透明底(P3A-5 图角上的黑块就是这么来的)
    bg = QColor(tokens["bg_start"])
    img = _flatten(win.grab(), bg).toImage()
    img.save(str(base.with_suffix(".png")))
    out[""] = base.with_suffix(".png")
    print(f"  {out['']}   {_readability(img, tokens, win)}")

    # 抽屉态: 走**导航入口**(不是 _show_history 直呼) —— 互斥/勾选态复位都在
    # _on_nav_* 包装器里, 直呼绕过了它们(P3A-6 终审 A6)。
    # 但必须用非动画路径: 没有事件循环推动画, 抽屉会停在起点(x = 图标栏左缘之外),
    # 截出来根本看不见抽屉。
    win._on_nav_history(None)
    d = win._history_drawer
    if d._anim is not None:          # _show_history 起的那段动画要掐掉, 否则位置被它推走
        d._anim.stop()
        d._anim = None
    d.open(animate=False)
    _pump(app, 120)
    drawer_pt = _drawer_viewport_point(win, "_history_drawer")
    img_d = _flatten(win.grab(), bg).toImage()
    img_d.save(str(base) + "_drawer.png")
    out["_drawer"] = Path(str(base) + "_drawer.png")
    print(f"  {out['_drawer']}   {_readability(img_d, tokens, win, drawer_pt)}")

    # 收尾: 不能 close()(closeEvent 会弹模态 QMessageBox, 无人应答就挂住)
    win.hide()
    _quiesce(win)
    win.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _release_shared_state()
    return out


def _release_shared_state():
    """解掉跨窗口的类级共享状态 —— AvatarLabel 的 100ms 定时器握着所有历史
    实例(强引用表), 一个窗口被 deleteLater 后它照样 tick, 下一轮就是
    `RuntimeError: wrapped C/C++ object of type AvatarLabel has been deleted`。
    口径同 tests/test_smoke_glass.py 的 fixture 收尾。"""
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


# ── 总览图 ──────────────────────────────────────────────────────────

def build_overview(app, saved: dict, modes=("dark", "light")):
    """四组合拼成一张 2×2 总览(P3A-5 的 16 张里没有整窗总览)"""
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent

    cell_w, cell_h, cap_h, gap, margin = 600, 375, 26, 12, 14
    cols, rows = len(modes), 2
    canvas = QPixmap(margin * 2 + cols * cell_w + (cols - 1) * gap,
                     margin * 2 + rows * (cell_h + cap_h) + (rows - 1) * gap)
    canvas.fill(QColor("#101418"))
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    personas = ["silver_wolf", "flare"]
    try:
        for r, key in enumerate(personas):
            for c, mode in enumerate(modes):
                path = saved.get((key, mode))
                if path is None:
                    continue
                x = margin + c * (cell_w + gap)
                y = margin + r * (cell_h + cap_h + gap)
                p.drawPixmap(x, y, cell_w, cell_h,
                             QPixmap(str(path)).scaled(cell_w, cell_h, Qt.AspectRatioMode.IgnoreAspectRatio,
                                                       Qt.TransformationMode.SmoothTransformation))
                p.setPen(QColor("#e6edf3"))
                p.drawText(x + 2, y + cell_h + 18,
                           f"{resolve_accent(key).label} · {'浅色' if mode == 'light' else '深色'}")
    finally:
        p.end()
        styles.set_theme("night")
    out = OUT_DIR / "main_overview.png"
    canvas.save(str(out))
    print(f"  {out}")
    return out


# ── 入口 ────────────────────────────────────────────────────────────

def main():
    from src.gui.design_tokens import resolve_accent

    if len(sys.argv) > 2:
        combos = ((sys.argv[1], sys.argv[2]),)
    else:
        combos = ALL_COMBOS

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="puresis_preview_"))
    _sandbox(tmp)
    print(f"沙箱: {tmp}")

    saved = {}
    for key, mode in combos:
        accent = resolve_accent(key)
        print(f"[{accent.label} / {mode}]")
        files = render_combo(app, key, mode, tmp)
        saved[(accent.key, mode)] = files[""]

    if len(combos) > 1:
        print("[总览]")
        build_overview(app, saved)


if __name__ == "__main__":
    main()
