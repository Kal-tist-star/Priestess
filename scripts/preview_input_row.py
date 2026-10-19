"""渲染**底部输入行** → PNG(离线沙箱: 不连网/不建主窗口/不写真实配置)

用法:
    python scripts/preview_input_row.py                     # 深/浅 × 宽/窄 四张 + 网格总览
    python scripts/preview_input_row.py <角色> <dark|light>  # 单角色单模式的两档(角色可给 slug 或中文名)

输出(.superpowers/preview/):
    input_row_<角色>_<档位>_<模式>.png   输入行横条(带 64px 聊天区上下文)
    input_row_overview.png               模式行 × 档位列的 2×2 网格(仅无参全量模式)

本脚本对着的验收点(P3C-3/4):
  · 发送键 = 角色专属色**实心** + emphasis_text 墨(spec §4.1; 换皮前是霓虹青渐变)
  · 行内工具组按断点显隐(spec §4.2 的消费侧): 宽/中档六个键, 窄档只留 麦克风+发送
  · 输入框 / 字数统计 / 图片键 走 #GlassInput / #GlassInputHint / #GlassIconBtn 契约
  · 输入行整条认领 #inputContainer(bg_container 压在**主窗口中央渐变**上)

────────────────────────────────────────────────────────────────────────
出图的四个口径(改动前先读; 前三条照 scripts/preview_chat.py, 那边踩过):

1. **必须是 windows 平台插件**。离屏平台(offscreen)在本机**零字体** ——
   `QFontDatabase().families()` 返回 0 个族, 图上一个字都不上屏, 只剩色块。

2. **`render()` 必须带 `flags=QWidget.DrawChildren`**。默认 flags 会先按**调色板
   Window 色**把整张图铺一遍 ⇒ 预填的底被整块盖掉、预览图变白板(P3C-5 实测:
   深色档 91% 面积是亮底)。带 DrawChildren 时顶层控件自己的底不画, 但**子控件
   的底照画** —— 这正是要的: `#inputContainer` 的玻璃底是**输入行容器自己**的
   规则, 它作为子控件参与渲染; 而 ChatView(玻璃根)自己不画底。

3. **沙箱里没有主窗口 ⇒ 聊天区底要自己铺**。视口认领 #GlassScroll 之后是透明的
   (P3C-5), 聊天区那片像素 = 透出来的**主窗口中央渐变**(main_window 给
   centralWidget 画的竖直 qlineargradient, 两端色仍取自旧 `Theme`)。这里按那条
   渐变的**两端色**铺满整张画布再渲染子控件 —— 输入行贴着聊天区那一支的**下缘**,
   所以它的取样点落在渐变 frac≈1.0 附近(bg_end), 与真机同源; 渐变跨度按默认窗口
   算(见 CONTENT_H)。

4. **窄档要 `setMinimumSize(0, 0)` 才造得出来**: 交付形态下主窗口是
   `setMinimumSize(900, 600)`(spec §4.2 的 `<800` 档在真机上**不可达**), 而
   ChatView 的布局最小宽由输入行的固定件撑着 —— 不放开就压不到 720。

口径补充(与 preview_chat 不同的一处): **档位由"窗口宽"决定, 不是 ChatView 的宽**。
真机的唯一驱动源是 `MainWindow.resizeEvent` → `layout_mode(self.width())` →
`chat_view._relayout_tools(mode)`(chat_view 不监听自己的 resize)。所以这里按
`layout_mode(窗口宽)` 取档, 再把画布压到**内容宽** = 窗口宽 − 图标栏 46 − 主布局
左右各 2px(与真机同形), 免得量出来的输入行比真机宽 50px。

沙箱口径 = `tests/test_chat_glass.py` 的 chat fixture / `scripts/preview_chat.py`
的 `_stub_manager`: `ChatManager.__new__` 造 stub(不连真库) + 临时
StorageService/ConfigManager, **不构造 MainWindow**(也就没有它的四个延迟回调 /
屏幕监控 / 托盘)。
"""
import json
import os
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")   # 口径 1: 要文字就得上真实平台
if os.environ.get("QT_QPA_PLATFORM") != "windows":
    # setdefault 不覆盖已设的值 ⇒ 环境里若是 offscreen, 会**静默**降级成零字体出图
    # (本机离屏平台 families() 为 0, 图上一个字都不上屏)。出声, 别让它悄悄发生。
    # ⚠️ 这条是**模块级**打印(早于 main() 里那句 stdout 重配), 所以只用 ASCII 前缀:
    # 带 ⚠️ 的话在 GBK 控制台上会以 UnicodeEncodeError 收场(实测踩过)。
    print(f"[!] 环境里已设 QT_QPA_PLATFORM={os.environ['QT_QPA_PLATFORM']!r} —— "
          f"本次出图**不带字**(离屏平台在本机零字体); 要带字请先 unset 它。")
ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEvent, QEventLoop, QPoint, QRect, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QWidget

OUT_DIR = ROOT / ".superpowers" / "preview"

DEFAULT_PERSONA = "silver_wolf"
MODES = ("dark", "light")
# (档位名, **窗口**宽)。宽的取主窗口默认尺寸(1200, 恰好是 wide 档的下界 ——
# main_window.init_ui 的 setGeometry(80, 80, 1200, 750)); 窄的取 720(< 800 ⇒ narrow)。
BANDS = (("wide", 1200), ("narrow", 720))

# 内容宽 = 窗口宽 − 图标栏 − 主布局左右各 2px。图标栏宽**不在这里写常量**:
# render_combo 直接 import layout_breakpoints.RAIL_WIDTH(唯一真相源), 免得出现
# "注释说这是冗余核对、代码却没核对"的死常量
WINDOW_H = 750           # 主窗口默认高(main_window.init_ui 的 setGeometry)
CHROME_Y = 123           # 聊天区那一支的顶 = 标题栏 42 + 分隔线 3 + 角色头部 78
                         # (≡ MainWindow._drawer_anchor() 实测的 y, 见 spec §4.1)
CONTENT_H = WINDOW_H - CHROME_Y - 2   # 再减主布局底边距 2px
CONTEXT_H = 64           # 输入行上方带一截聊天区作上下文(见 docstring 口径 3)

# 断点键 → ChatView 属性(与 tests/test_chat_glass.py 的 _TOOL_ATTRS 独立同写:
# 不从实现里的 _tool_buttons 反查 —— 拿被测实现当期望值就是重言式)
_TOOL_ATTRS = {"mic": "voice_btn", "call": "call_btn", "game": "game_mode_button",
               "pet": "pet_btn", "more": "tool_menu_btn", "send": "send_btn"}


# ── 沙箱 ────────────────────────────────────────────────────────────

def _stub_manager(tmp: Path):
    """最小 ChatManager 替身 —— 口径同 tests/test_chat_glass.py 的 chat fixture"""
    from src.core import chat_manager as _cm
    from src.models.config import ConfigManager
    from src.services.storage_service import StorageService

    (tmp / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = ConfigManager(str(tmp / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)     # 不走 __init__(免连库)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = StorageService(str(tmp / "chats.db"))
    manager.current_session = None
    return manager, cfg


# ── 事件循环 / 取样 ─────────────────────────────────────────────────

def _pump(app, ms):
    """真的跑一段事件循环 —— 布局激活、首帧渲染都要它(processEvents 不够)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _stop_timers(widget):
    """停掉视图自带的常驻定时器(思考动画 / 桌宠的隐藏表)

    出静态图不需要它们, 但会在 _pump 里真的触发 —— 一跑, 同一组合两次出图的像素
    就不一样了(口径同 preview_chat)。
    """
    for timer in widget.findChildren(QTimer):
        timer.stop()


def _hist(img, rect: QRect, step: int = 1) -> Counter:
    """区域内像素按 #rrggbb 计数(取"面"色一律用众数, 不用单点 —— 单点可能落在
    字形反锯齿边上, 据此下的对比度结论是假的)"""
    box = Counter()
    for y in range(rect.top(), rect.bottom(), step):
        if not (0 <= y < img.height()):
            continue
        for x in range(rect.left(), rect.right(), step):
            if 0 <= x < img.width():
                box[QColor(img.pixel(x, y)).name()] += 1
    return box


def _dom(box: Counter):
    """众数 → (hex, 占比)"""
    if not box:
        return "#000000", 0.0
    color, n = box.most_common(1)[0]
    return color, n / sum(box.values())


_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)")


def _parse_color(color_str: str):
    """令牌色 → (r, g, b, a)

    ⚠️ 不能交给 QColor: QColor 不认 'rgba(255,255,255,0.06)' 这种 CSS
    写法 —— isValid() 为 False 且 fail-silent 地退化成 (0,0,0,255)。
    """
    m = _RGBA_RE.fullmatch(str(color_str).strip())
    if m:
        r, g, b, a = m.groups()
        return int(r), int(g), int(b), (255 if a is None else round(float(a) * 255))
    c = QColor(color_str)
    return c.red(), c.green(), c.blue(), c.alpha()


def _delta(c1: str, c2: str) -> int:
    a, b = _parse_color(c1), _parse_color(c2)
    return max(abs(a[i] - b[i]) for i in range(3))


def _composite_over(fg: str, bg: str) -> str:
    """半透明前景压在不透明底上的合成值 —— 深色档的令牌多是 rgba 白纱

    (口径同 tests/test_chat_theme_switch.py 的 _composite_over: 直接拿令牌色号与
    像素比是一定会假红的。)
    """
    fr, fg_, fb, fa = _parse_color(fg)
    br, bg_, bb, _ = _parse_color(bg)
    a = fa / 255.0
    return QColor(*[round(f * a + b * (1 - a))
                    for f, b in ((fr, br), (fg_, bg_), (fb, bb))]).name()


def _px(img, pt: QPoint) -> str:
    return QColor(img.pixel(pt.x(), pt.y())).name()


def _crop_rect(view, crop, w, inset: int = 3) -> QRect:
    """控件在**裁剪图**坐标里的矩形(内缩 inset, 避开圆角/边框)

    ⚠️ 取像素一律走这里, 别拿 view 坐标直接查 img: img 是裁过的(见 render_combo),
    越界的 `QImage.pixel()` **不报错、返回 0**(黑), 取样会静默变成"整片 #000000"
    —— 本脚本第一版就是栽在这上面(四条读数全黑, 看起来像渲染全崩)。
    """
    tl = w.mapTo(view, QPoint(0, 0))
    return QRect(tl.x() - crop.left() + inset, tl.y() - crop.top() + inset,
                 max(w.width() - inset * 2, 1), max(w.height() - inset * 2, 1))


def _crop_point(view, crop, w, dx: int, dy: int) -> QPoint:
    """控件内部一点(相对控件左上角) → 裁剪图坐标"""
    tl = w.mapTo(view, QPoint(0, 0))
    return QPoint(tl.x() - crop.left() + dx, tl.y() - crop.top() + dy)


# ── 自检(终端口径) ──────────────────────────────────────────────────

def _report(view, img, crop, band, mode, win_w) -> list:
    """把"该人工看的几件事"先机器量一遍印在终端上(口径同 preview_chat._report)

    P3A-5 交过一张"深色下 82% 面积是白底"的图, 靠规格审查才发现 —— 把同类缺陷变成
    终端输出, 出图时顺带看一眼。

    返回**逐条一行**的列表(不是 preview_chat 那种一行大拼接): 本脚本的读数比它多
    一倍, 挤一行没人看。
    """
    from PyQt6.QtGui import QPalette

    from src.gui import styles
    from src.gui.design_tokens import contrast_ratio
    from src.gui.layout_breakpoints import visible_input_tools

    t = styles.resolved_tokens()
    lines, bad = [], []

    # ① 环境: 画布多大、输入行落在哪、档位的两个读数
    c = view.input_container
    lines.append(f"画布 {img.width()}x{img.height()} 输入行 {c.width()}x{c.height()}"
                 f"@{crop.top()}")
    if c.width() != view.width():
        bad.append(f"输入行宽度 {c.width()} != 视图宽 {view.width()}")

    # ② 工具组显隐(断点消费侧): 以纯函数为准, 再与控件的 isHidden 对照
    shown = {k for k, a in _TOOL_ATTRS.items() if not getattr(view, a).isHidden()}
    want = set(visible_input_tools({"wide": "wide", "narrow": "narrow"}[band]))
    lines.append(f"工具组 显示 {'+'.join(sorted(shown))}"
                 + ("" if shown == want else f" ⚠️ 应有 {sorted(want)}"))
    if shown != want:
        bad.append(f"工具组 {sorted(shown)} != 断点口径 {sorted(want)}")
    # 不受断点治理的两件必须**任何档位都在**(◇ 与字数统计: 口径见 chat_view 里
    # "它不在 visible_input_tools 的六个键里"那条注释)
    for attr in ("image_btn", "char_count"):
        if getattr(view, attr).isHidden():
            bad.append(f"{attr} 在 {band} 档被藏了(它不归断点治理)")

    # ③ 发送键: 面取众数(该是**实心**角色色), 墨取调色板(契约 color → ButtonText)
    sb = view.send_btn
    face, share = _dom(_hist(img, _crop_rect(view, crop, sb, 3), 1))
    ink = sb.palette().color(QPalette.ColorRole.ButtonText).name()
    ratio = contrast_ratio(ink, face)
    lines.append(f"发送键 面 {face}({share:.0%})/令牌 primary {t['primary']} "
                 f"Δ{_delta(face, t['primary'])} 墨 {ink}/{t['emphasis_text']} "
                 f"{ratio:.2f}:1")
    if _delta(face, t["primary"]) > 2:
        bad.append(f"发送键面 {face} 不是实心角色色 {t['primary']}")
    if ink != t["emphasis_text"]:
        bad.append(f"发送键墨 {ink} != emphasis_text {t['emphasis_text']}")
    if ratio < 3.0:
        bad.append(f"发送键 墨/面 {ratio:.2f}:1 < 3.0")

    # ④ 输入框与字数统计: 都是半透明/弱色, 期望值一律**合成后再比**。输入框身后
    #    那一层 = 容器自己的填充(取左内边距 12px 处, 里面没有子控件)。
    fill = _px(img, _crop_point(view, crop, c, 6, view.input_field.mapTo(c, QPoint(0, 0)).y()
                                + view.input_field.height() // 2))
    want_field = _composite_over(t["bg_input"], fill)
    got_field, _ = _dom(_hist(img, _crop_rect(view, crop, view.input_field, 4), 2))
    lines.append(f"输入框 面 {got_field}(期望 {want_field} 压在 {fill} 上)"
                 f" Δ{_delta(got_field, want_field)}")
    if _delta(got_field, want_field) > 3:
        bad.append(f"输入框面 {got_field} != 合成值 {want_field}")
    hint_ink = view.char_count.palette().color(QPalette.ColorRole.WindowText).name()
    lines.append(f"字数统计 墨 {hint_ink}/令牌 text_hint {t['text_hint']}")
    if hint_ink != t["text_hint"]:
        bad.append(f"字数统计墨 {hint_ink} != text_hint {t['text_hint']}")

    # ⑤ 输入行底 = bg_container 压在中央渐变上。身后那一层取**紧邻上缘的聊天区底**
    #    (视口是透明的 ⇒ 那就是渐变的插值; 输入行贴聊天区那一支的下缘, 故实测点是
    #    渐变 frac≈1.0 附近, 与真机同源)。
    row = _crop_rect(view, crop, c, 0)
    above = _px(img, QPoint(row.left() + 6, row.top() - 4))
    want_row = _composite_over(t["bg_container"], above)
    got_row, _ = _dom(_hist(img, QRect(row.left() + 3, row.top() + 3, 6, row.height() - 6), 1))
    lines.append(f"输入行底 {got_row}(期望 {want_row} 压在 {above} 上)"
                 f" Δ{_delta(got_row, want_row)}")
    if _delta(got_row, want_row) > 3:
        bad.append(f"输入行底 {got_row} != 合成值 {want_row}")

    # ⑥ 上下文带: 输入行上方那 64px 聊天区(底=中央渐变插值; 六边形底纹仍在画, 属
    #    P5, 故这里只报众数色, 不做断言)
    ctx = _dom(_hist(img, QRect(row.left() + 3, 0, 12, max(row.top() - 3, 1)), 1))
    lines.append(f"聊天区上下文带 {ctx[0]}({ctx[1]:.0%})")

    # ⑦ 深色白板探测(P3A-5/P3C-5 的缺陷签名): 1/4 降采样后数亮底占比
    if mode == "dark":
        small = img.scaled(max(img.width() // 4, 1), max(img.height() // 4, 1),
                           Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        box = _hist(small, QRect(QPoint(0, 0), small.size()))
        light = sum(n for hex_, n in box.items()
                    if sum(w * v for w, v in zip((299, 587, 114), _parse_color(hex_)[:3])) / 1000 > 204)
        frac = light / max(sum(box.values()), 1)
        lines.append(f"深色亮底占比 {frac:.1%}")
        if frac > 0.30:
            bad.append(f"深色下 {frac:.1%} 面积是亮底(疑似白板 —— 查 render 的 flags)")

    lines.insert(0, f"档位 {band}(窗口 {win_w}px → 内容 {view.width()}px)")
    if bad:
        lines.append("⚠️ " + "; ".join(bad))
    return lines


# ── 渲染一组 ────────────────────────────────────────────────────────

def render_combo(app, persona_key: str, mode: str, band: str, tmp: Path):
    """渲染一种组合(角色 × 深浅 × 档位) → (PNG 路径, 输入行宽)"""
    from src.gui import styles
    from src.gui.chat_view import ChatView
    from src.gui.design_tokens import resolve_accent
    from src.gui.layout_breakpoints import RAIL_WIDTH as RAIL, layout_mode

    accent = resolve_accent(persona_key)
    win_w = dict(BANDS)[band]
    # 口径 3: set_theme() 同时切旧 Theme 与令牌层(它内部桥了 set_theme_mode) ——
    # 聊天区底那条渐变仍取自旧 Theme, 两边必须一起切。
    styles.set_theme("day" if mode == "light" else "night")
    styles.set_persona_accent(accent.key)

    manager, cfg = _stub_manager(tmp)
    view = ChatView(manager, cfg)
    # 口径 4: 放开下界, 否则 720 压不出来(真窗口的最小宽是布局撑着的)
    view.setMinimumSize(0, 0)
    # 口径补充: 内容宽 = 窗口宽 − 图标栏 − 主布局左右各 2px(与真机同形);
    # 档位取**窗口宽**, 与 MainWindow.resizeEvent 的转达口径逐字对应。
    view.resize(win_w - RAIL - 4, CONTENT_H)
    view._relayout_tools(layout_mode(win_w))
    view.refresh_theme()          # 拨过的键按当前令牌重烘(口径同真机的 apply_theme)
    view.chibi_label.set_persona(accent.label)   # 真机在 _update_persona_ui 里做
    view.show()                   # 要有真实平台 + show 才有首帧 polish
    _pump(app, 120)
    _stop_timers(view)
    if view.width() != win_w - RAIL - 4:
        print(f"  ⚠️ 视图宽度 {view.width()} != 期望 {win_w - RAIL - 4}"
              f"(平台/布局把它撑住了?) —— 本图的折行与真机不同")

    from src.gui import styles as _styles
    lg = _styles.theme()
    crop = QRect(0, max(view.input_container.y() - CONTEXT_H, 0),
                 view.width(), view.height() - max(view.input_container.y() - CONTEXT_H, 0))

    # ── 底: 口径 2 + 3。先按中央渐变两端色铺满整张画布(输入行贴下缘 ⇒ 它那一段
    # 落在渐变 frac≈1.0, 与真机同源), 再以 DrawChildren 渲子控件 —— 顶层(ChatView)
    # 自己的底不画, 子控件(含 #inputContainer 那条横条)的底照画。
    canvas = QPixmap(view.size())
    canvas.fill(QColor(lg.bg_gradient_start))
    p = QPainter(canvas)
    lin = QLinearGradient(0, 0, 0, canvas.height())
    lin.setColorAt(0.0, QColor(lg.bg_gradient_start))
    lin.setColorAt(1.0, QColor(lg.bg_gradient_end))
    p.fillRect(canvas.rect(), QBrush(lin))
    # ⚠️ flags 必须是 DrawChildren(默认 flags 会先按调色板 Window 色铺一遍 ⇒ 白板)
    view.render(p, QPoint(0, 0), flags=QWidget.RenderFlag.DrawChildren)
    p.end()
    img = canvas.toImage().copy(crop)          # 裁成"上下文带 + 输入行"

    out = OUT_DIR / f"input_row_{accent.key}_{band}_{mode}.png"
    img.save(str(out))
    print(f"  {out}")
    for line in _report(view, img, crop, band, mode, win_w):
        print(f"    {line}")

    view.hide()
    _stop_timers(view)
    view.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _release_shared_state()
    return out


def _release_shared_state():
    """解掉 AvatarLabel 的类级共享定时器(口径同 preview_chat)

    本脚本不发消息, 但 ChatView 一旦构造过就会留类级状态 —— 清一次代价为零,
    而漏掉它的症状是下一轮 `wrapped C/C++ object has been deleted`。
    """
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


# ── 总览图 ──────────────────────────────────────────────────────────

def build_overview(saved: dict):
    """模式行 × 档位列的 2×2 网格(单张是长条, 这里按格宽等比缩)"""
    cell_w, cell_h, cap_h, gap, margin = 720, 120, 26, 12, 14
    cols, rows = len(BANDS), len(MODES)
    canvas = QPixmap(margin * 2 + cols * cell_w + (cols - 1) * gap,
                     margin * 2 + rows * (cell_h + cap_h) + (rows - 1) * gap)
    canvas.fill(QColor("#101418"))
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    try:
        for r, mode in enumerate(MODES):
            for c, (band, win_w) in enumerate(BANDS):
                path = saved.get((band, mode))
                if path is None:
                    continue
                x = margin + c * (cell_w + gap)
                y = margin + r * (cell_h + cap_h + gap)
                pix = QPixmap(str(path)).scaled(cell_w, cell_h, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap(x, y + (cell_h - pix.height()) // 2, pix)
                p.setPen(QColor("#e6edf3"))
                # ⚠️ 窄档在交付形态下**不可达**(主窗口 setMinimumSize(900, 600)) ——
                # 总览图是最先被看到的那张, 图注里必须说清, 免得被读成活行为。
                band_label = "宽档" if band == "wide" else "窄档(不可达, 纯前瞻)"
                p.drawText(x + 2, y + cell_h + 18,
                           f"{'浅色' if mode == 'light' else '深色'} · "
                           f"{band_label}(窗口 {win_w}px)")
    finally:
        p.end()
    out = OUT_DIR / "input_row_overview.png"
    canvas.save(str(out))
    print(f"  {out}")
    return out


# ── 入口 ────────────────────────────────────────────────────────────

def main():
    from src.gui.design_tokens import resolve_accent

    # 控制台口径: 本机默认代码页是 GBK, 而读数里有 ⚠️(GBK 编不出来)—— 不换 UTF-8
    # 的话"某项检查失败"这件事本身会变成一次 UnicodeEncodeError 崩溃, 恰好在最需要
    # 看读数的时刻。errors="replace" 保证再怪的字符也只掉一个字。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    if len(sys.argv) > 2:
        personas, modes = (resolve_accent(sys.argv[1]),), (sys.argv[2],)
        assert modes[0] in MODES, f"模式只认 {MODES}, 给的是 {modes[0]!r}"
    else:
        personas, modes = (resolve_accent(DEFAULT_PERSONA),), MODES

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="puresis_preview_input_row_"))
    print(f"沙箱: {tmp}")

    saved = {}
    for accent in personas:
        for mode in modes:
            for band, _w in BANDS:
                print(f"[{accent.label} / {mode} / {band}]")
                saved[(band, mode)] = render_combo(app, accent.key, mode, band, tmp)

    if len(personas) == 1 and len(modes) == len(MODES):
        print("[总览]")
        build_overview(saved)


if __name__ == "__main__":
    main()
