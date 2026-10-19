"""渲染**带消息的聊天区** → PNG(离线沙箱: 不连真库/不建主窗口/不写真实数据)

用法:
    python scripts/preview_chat.py                      # 四角色 × 深浅 + 网格总览
    python scripts/preview_chat.py <角色> <dark|light>   # 单组合(角色可给 slug 或中文名)

输出(.superpowers/preview/):
    chat_<角色>_<模式>.png   聊天区消息列(整列全高, 宽 = 视口宽)
    chat_overview.png        角色行 × 模式列网格总览(仅无参全量模式)

────────────────────────────────────────────────────────────────────────
出图的三个口径(改动前先读):

1. **必须是 windows 平台插件**。离屏平台(offscreen)在本机**零字体** ——
   `QFontDatabase().families()` 返回 0 个族, 图上一个字都不上屏, 整片色块看不出
   字号/折行/对齐。脚本顶部 setdefault 了 QT_QPA_PLATFORM=windows。

2. **视图压到 768×420**(P3B-3 实测口径; 宽度 P3C-5 收口修正)。窗口给宽松时,
   msg_layout 末尾那条 stretch 之外的消息行仍会被布局拉伸、内容在其中垂直居中 ——
   同一条消息在不同富余量下高度不同, 跨场景(角色/模式)就没法逐像素比。压到内容
   溢出后消息行拿到的是自然高度, 四角色 × 深浅八张图的坐标才逐一对应。

   但溢出后**视口只装得下前几百像素**, 贴纸/长消息会被截掉。所以抓的是
   `msg_container`(消息列)本身, 高度是整列的自然高。

   ⚠️ **宽度必须是 768, 不是 760**(P3C-5 收口实测): 列的折行宽由
   `CHAT_MAX_WIDTH=760` 封顶, 而视口 = 视图宽 − **8px 竖向滚动条** ⇒ 旧值
   VIEW_W=760 时视口只有 752、列被压到 752 —— 与真机(视口 ≥892 → 列恰好 760)
   **永久差 8px 折行**。VIEW_W=768 ⇒ 视口恰好 760 ⇒ 与真机逐字相同的折行宽度
   (跨场景比像素本来就自洽, 这一改是把"自洽"对上"真机")。

   底色(P3C-5 改口径): 滚动区认领 #GlassScroll 之后, 聊天区那片像素是**透出来的
   主窗口中央渐变**(main_window 给 centralWidget 画的竖直 qlineargradient), 不再是
   视口自己画的平底。预览沙箱里没有主窗口(也不该建), 所以按那条渐变的**两端色**
   自己铺 —— 只保证两端色与方向一致, 比例与真机不同(这里跨整列自然高, 真机跨
   窗口高)。另外 `render()` **必须带 `flags=QWidget.DrawChildren`**: 默认 flags 会
   先按**调色板 Window 色**把整张图铺一遍, 预填的底会被整块盖掉(P3C-5 出图实测:
   深色档 91% 面积是亮底)。脚本仍会拿真实 `view.grab()` 的条带采样交叉核对, 但比
   的是"视口**有没有**在画底"(透明时抓帧兜底就是调色板 Window 色)。

3. **外壳与令牌层是两套状态**(与 preview_main 同一条坑)。令牌层(气泡/输入行
   契约)只管玻璃件; 聊天区底是**透出来的主窗口中央渐变**, 而那条渐变的定义仍在旧
   `Theme` 里(main_window 那条 QSS 还没迁令牌)。这里用 `styles.set_theme()` ——
   它内部桥接了 set_theme_mode, 两边一起切。

────────────────────────────────────────────────────────────────────────
消息内容按本阶段(P3B)的交付挑的, 每条都对着一个验收点:
  · 短用户消息        —— 用户气泡 = 角色专属色 130° 渐变(P3B-4)
  · markdown AI 消息  —— 标题/列表/行内 code/代码块/链接/引用, 一屏内验完 P3B-5
                         的深浅配色与对比度
  · 连续 AI 消息      —— 2 分钟内同角色 → 隐藏头像、不重复时间戳(分组)
  · 长用户消息        —— 折行/气泡定宽 520 的换行路径
  · 带贴纸的 AI 消息  —— 临时 PNG + monkeypatch `sticker_service.parse_stickers`
                         (P3B-1 修的正是"解析了却从不渲染")
时间戳**显式传入**, 不用 now() —— 否则每条消息的漂移会改变"是否连续"的分组判定,
每次出图都不一样。

⚠️ 刻意**不触发时间分隔线**: `_add_time_separator` 的文案要跟 `datetime.now()`
比(`今天/昨天/N天前`), 一旦触发, 图就随运行日期变。故消息间隔全部 < 5 分钟。

沙箱口径 = `tests/test_chat_glass.py` 的 chat fixture: `ChatManager.__new__` 造
stub(不连真库) + 临时 StorageService/ConfigManager, **不构造整个 MainWindow**
(也就没有它那四个延迟回调 / 屏幕监控 / 托盘)。
"""
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")   # 要文字就得上真实平台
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
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from src.gui import styles            # 模块级: _make_sticker(≈L172) 的 px_font 靠它。
# ⚠️ 这句以前只"出现"在模块 docstring 的围栏代码块里(≈L112), 运行时没导入 ⇒ 一渲染
# 就 `NameError: name 'styles' is not defined`(本文件另有 5 处 styles. 同病)。要文字
# 的像素复核才走这条脚本, 所以它坏掉时门禁/runtime 都不出声 —— 全靠人工跑到。

OUT_DIR = ROOT / ".superpowers" / "preview"

ALL_PERSONAS = ("silver_wolf", "flare", "kelsier", "puresis")
MODES = ("dark", "light")
VIEW_W, VIEW_H = 768, 420      # 口径 2: 压到内容溢出(768 = 760 列宽 + 8px 滚动条)

# 时间锚点固定 —— 见 docstring「时间戳显式传入」
BASE_TIME = datetime(2026, 9, 11, 14, 30)

# markdown 样张: 六种元素各一, 同时把 P3B-5 的配色面全铺开
MD_SAMPLE = """## 本轮要点

已落地的**三件事**:

- 气泡走契约: 用户 `#GlassUserBubble`、AI `#GlassAiBubble`
- 两条渲染路径收敛为 `_render_message`
- 深色档的 markdown 配色不再走浅色(原来 `scanline_enabled` 恒为 False)

> 引用块: 左边框取 `border` 令牌, 底色取 `bg_hover`。

代码块:

```python
from src.gui import styles
styles.set_persona_accent("silver_wolf")
```

细节见 [设计文档 §5](https://example.com/spec)。"""

LONG_USER = (
    "这条是长消息换行验证: 用户气泡超过 520px 就该折行, 而不是把窗口撑宽; "
    "气泡里的文字要跟 AI 气泡同号, 不能出现一边大一圈的情况。"
)

STICKER_TAIL = "最后给你看个表情包, 这条同时验证贴纸渲染。 [sticker:happy]"


def _script(persona_label: str):
    """(role, content, timestamp) —— 全部显式带时间戳, 间隔均 < 5 分钟"""
    t0 = BASE_TIME
    return [
        ("user", "帮我看下这次 UI 改动的要点。", t0),
        ("assistant", MD_SAMPLE, t0 + timedelta(seconds=40)),
        ("assistant", "补充一句: 这条与上一条同角色、间隔 30 秒, 属连续消息, "
                      "按分组规则应隐藏头像且不重复时间戳。", t0 + timedelta(seconds=70)),
        ("user", LONG_USER, t0 + timedelta(seconds=150)),
        ("assistant", STICKER_TAIL, t0 + timedelta(seconds=180)),
    ]


# ── 沙箱 ────────────────────────────────────────────────────────────

def _stub_manager(tmp: Path):
    """最小 ChatManager 替身 —— 口径同 tests/test_chat_glass.py 的 chat fixture

    气泡渲染只用到 current_session.persona_id 与 storage, 不需要真数据库;
    更不需要 MainWindow(它那四个延迟回调才是沙箱要挡的东西)。
    """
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


def _make_sticker(path: Path) -> Path:
    """造一张临时贴纸 PNG(不往仓库里写任何东西)"""
    px = QPixmap(160, 160)
    px.fill(QColor(0, 0, 0, 0))
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#ff2d78"))
    p.setPen(QColor("#ffffff"))
    p.drawRoundedRect(4, 4, 152, 152, 24, 24)
    f = styles.px_font(20)      # px 口径(P6 收口); 家族由候选表选, 本机仍是雅黑
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor("#ffffff"))
    p.drawText(px.rect(), Qt.AlignmentFlag.AlignCenter, "贴纸")
    p.end()
    assert px.save(str(path)), f"贴纸没写出来: {path}"
    return path


# ── 事件循环 / 取样 ─────────────────────────────────────────────────

def _pump(app, ms):
    """真的跑一段事件循环 —— 布局激活、首帧渲染都要它(processEvents 不够)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _stop_timers(widget):
    """停掉视图自带的常驻定时器(背景栅格漂移 / 霓虹环 / chibi 隐藏)

    出静态图不需要它们, 但会在 _pump 里真的触发 —— 漂移一动, 同一组合两次出图
    的像素就不一样了。
    """
    for timer in widget.findChildren(QTimer):
        timer.stop()


def _hist(img, rect: QRect, step: int = 1) -> Counter:
    """区域内像素按 #rrggbb 计数

    取"面"色一律用众数而不是单点: 单点正好落在字形反锯齿边上就会读出个中间色,
    据此下的"对比度"结论是假的(与 preview_main 的 _rail_report 同口径)。
    """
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
    m = _RGBA_RE.fullmatch(color_str.strip())
    if m:
        r, g, b, a = m.groups()
        return int(r), int(g), int(b), (255 if a is None else round(float(a) * 255))
    c = QColor(color_str)
    return c.red(), c.green(), c.blue(), c.alpha()


def _near(box: Counter, color_str: str, tol: int = 6) -> int:
    """直方图里与给定色近似(tol/255)的像素数 —— 确认"这个令牌色真的画上去了"

    只当**存在性**证据用: 半透明令牌(QSS 里逐层叠加)的最终像素与令牌值有偏移,
    所以容差放宽, 且不拿它做精确断言。
    """
    want = _parse_color(color_str)[:3]
    return sum(n for hex_, n in box.items()
               if max(abs(_parse_color(hex_)[i] - want[i]) for i in range(3)) <= tol)


def _delta(c1: str, c2: str) -> int:
    a, b = _parse_color(c1), _parse_color(c2)
    return max(abs(a[i] - b[i]) for i in range(3))


def _bubble(view, name: str):
    """消息列里第一个认领了该契约的气泡/QTextBrowser"""
    found = view.findChildren(QWidget, name)
    return found[0] if found else None


def _inner_point(bubble, fx: float, fy: float) -> QPoint:
    """气泡内部的取样点(按比例给) —— 不用 (4,4): 圆角 14px 的角点落在弧外,
    取到的是它背后的聊天区底, 会得出"渐变成立/不成立"的假结论。"""
    return QPoint(int(bubble.width() * fx), int(bubble.height() * fy))


# ── 自检(终端口径) ──────────────────────────────────────────────────

def _report(view, img, bg_label, mode) -> tuple:
    """把"该人工看的几件事"先机器量一遍印在终端上; 返回 (报告文本, 用户气泡渐变两端色)

    P3A-5 交过一张"深色下 82% 面积是白底"的图, 靠规格审查才发现 —— 这里就是把
    同类缺陷变成终端输出, 出图时顺带看一眼。
    """
    from src.gui.design_tokens import contrast_ratio
    from src.utils.markdown_renderer import get_theme_markdown_colors

    content = view.msg_container
    lines, bad = [], []
    user_grad = None

    # ① 用户气泡: 130° 是向右下 → 左上/右下两点应不同色(P3B-4 渐变门禁同口径)
    ub = _bubble(view, "GlassUserBubble")
    if ub is None:
        bad.append("没有 GlassUserBubble")
    else:
        tl = ub.mapTo(content, QPoint(0, 0))
        p1, p2 = _inner_point(ub, 0.15, 0.35), _inner_point(ub, 0.85, 0.65)
        c1 = QColor(img.pixel(tl.x() + p1.x(), tl.y() + p1.y())).name()
        c2 = QColor(img.pixel(tl.x() + p2.x(), tl.y() + p2.y())).name()
        user_grad = (c1, c2)
        lines.append(f"用户气泡 {c1}→{c2} " + ("渐变 ✓" if c1 != c2 else "⚠️ 非渐变"))
        if c1 == c2:
            bad.append("用户气泡不是渐变")

    # ② AI 气泡: 面取众数(= bg_card 压在实际聊天区底上的合成值), 描边取左缘
    ab = _bubble(view, "GlassAiBubble")
    ai_hist = None
    if ab is None:
        bad.append("没有 GlassAiBubble")
    else:
        tl = ab.mapTo(content, QPoint(0, 0))
        ai_hist = _hist(img, QRect(tl.x() + 4, tl.y() + 4, ab.width() - 8, ab.height() - 8), 2)
        face, share = _dom(ai_hist)
        edge = QColor(img.pixel(tl.x(), tl.y() + ab.height() // 2)).name()
        lines.append(f"AI 气泡 面 {face}({share:.0%}) 左缘 {edge}")
        if face == "#efefef":
            bad.append("AI 气泡露出调色板 Window 底(#efefef 白板)")
        if mode == "dark" and _parse_color(face)[0] > 200:
            bad.append(f"深色档 AI 气泡面是亮色 {face}(疑似白板)")

    # ③ 时间戳: 面取众数, 墨取令牌 text_hint, 算 WCAG(阈值 3.0, 与 P2 同口径)
    # P3C-5 登记: 时间戳直接坐在**聊天区底**上, 而那片底现在是主窗口的中央渐变
    # ⇒ 读数随取样点位置变(浅色档 text_hint #7a8698 对渐变: 最亮端 3.01 → 最暗端
    # 2.70, 本机实算)。也就是说浅色档这一条会**一直**在阈值附近/之下 —— 它是
    # 真实读数, **别**靠调阈值或改这里的选择器让它闭嘴: 要动就动令牌的 text_hint
    # 或 spec §5 的对比度口径(属设计决策)。
    stamps = view.findChildren(QLabel, "GlassBubbleTime")
    if not stamps:
        bad.append("没有 GlassBubbleTime")
    else:
        s = stamps[0]
        tl = s.mapTo(content, QPoint(0, 0))
        face, _ = _dom(_hist(img, QRect(tl, s.size()), 1))
        hint = _tok()["text_hint"]
        ratio = contrast_ratio(hint, face)
        lines.append(f"时间戳 墨 {hint}/面 {face} {ratio:.2f}:1 ({len(stamps)} 处)")
        if ratio < 3.0:
            bad.append(f"时间戳 {ratio:.2f}:1 < 3.0")

    # ④ markdown 配色: 令牌级算对比度 + 在 AI 气泡的直方图里查该色是否真出现
    c = get_theme_markdown_colors()
    r_code = contrast_ratio(c["code_text"], c["code_bg"])
    r_link = contrast_ratio(c["link_color"], c["code_bg"])
    lines.append(f"代码块底 {c['code_bg']} 文字对底 {r_code:.2f}:1"
                 + (f" (图上 {_near(ai_hist, c['code_bg'])} 采样点)" if ai_hist else ""))
    lines.append(f"链接色 {c['link_color']} 对代码块底 {r_link:.2f}:1"
                 + (f" (图上 {_near(ai_hist, c['link_color'])} 采样点)" if ai_hist else ""))
    if r_code < 4.5:
        bad.append(f"代码文字对代码块底 {r_code:.2f} < 4.5")
    if r_link < 3.0:
        bad.append(f"链接色对代码块底 {r_link:.2f} < 3.0")
    if ai_hist and _near(ai_hist, c["code_bg"]) == 0:
        bad.append("AI 气泡里找不到代码块底色 —— 代码块没渲染出来?")

    # ⑤ 贴纸(P3B-1: 解析了却从不渲染)
    stickers = [w for w in content.findChildren(QLabel)
                if type(w) is QLabel and w.pixmap() is not None and not w.pixmap().isNull()]
    if not stickers:
        bad.append("没有渲染出贴纸")
    else:
        lines.append(f"贴纸 {len(stickers)} 张 {stickers[0].pixmap().width()}x"
                     f"{stickers[0].pixmap().height()}")

    # ⑥ 同号(P3B-4 补的 font-size: 用户气泡文字曾比 AI 大一圈)
    sizes = {n: (b.fontInfo().pixelSize() if (b := _bubble(view, n)) else None)
             for n in ("GlassUserBubble", "GlassAiBubble")}
    if all(v for v in sizes.values()):
        same = sizes["GlassUserBubble"] == sizes["GlassAiBubble"]
        lines.append(f"字号 用户/AI {sizes['GlassUserBubble']}/{sizes['GlassAiBubble']}px "
                     + ("同号 ✓" if same else "⚠️ 不同号"))
        if not same:
            bad.append(f"用户与 AI 气泡字号不同: {sizes}")

    # ⑦ 深色白板探测(P3A-5 的缺陷签名): 1/4 降采样后数亮底占比
    if mode == "dark":
        small = img.scaled(max(img.width() // 4, 1), max(img.height() // 4, 1),
                           Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        box = _hist(small, QRect(QPoint(0, 0), small.size()))
        light = sum(n for hex_, n in box.items()
                    if sum(w * v for w, v in zip((299, 587, 114), _parse_color(hex_)[:3])) / 1000 > 204)
        frac = light / max(sum(box.values()), 1)
        lines.append(f"深色亮底占比 {frac:.1%}")
        if frac > 0.30:
            bad.append(f"深色下 {frac:.1%} 面积是亮底(疑似白板)")

    lines.insert(0, f"底 {bg_label} {img.width()}x{img.height()}")
    return " | ".join(lines) + (("   ⚠️ " + "; ".join(bad)) if bad else ""), user_grad


def _tok():
    from src.gui import styles
    return styles.resolved_tokens()


# ── 渲染一组 ────────────────────────────────────────────────────────

def render_combo(app, persona_key: str, mode: str, tmp: Path, sticker: Path):
    """渲染一种组合(角色 × 深浅) → (PNG 路径, 用户气泡渐变两端色)"""
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.chat_view import ChatView

    accent = resolve_accent(persona_key)
    # 口径 3: set_theme() 同时切旧 Theme 与令牌层(它内部桥了 set_theme_mode)
    styles.set_theme("day" if mode == "light" else "night")
    styles.set_persona_accent(accent.key)

    manager, cfg = _stub_manager(tmp)
    view = ChatView(manager, cfg)
    view.resize(VIEW_W, VIEW_H)
    view.show()                     # 要有真实平台 + show 才有首帧 polish
    _pump(app, 120)
    _stop_timers(view)

    # 贴纸: chat_view 里是**函数内**局部 import(`from ..services.sticker_service
    # import parse_stickers`), 所以必须 patch 源模块 —— chat_view 模块上根本没有
    # 这个名字, patch 它会 AttributeError。
    from src.services import sticker_service as _ss
    orig_parse = _ss.parse_stickers

    def _fake_parse(text, persona=""):
        """照真 parse_stickers 的语义: 有标签才有图, 没标签返回空列表"""
        if "[sticker:happy]" not in text:
            return text, []
        return text.replace("[sticker:happy]", "").strip(), [str(sticker)]

    _ss.parse_stickers = _fake_parse
    try:
        for role, content, ts in _script(accent.label):
            view._add_message(role, content, accent.label, ts)
        _pump(app, 60)
    finally:
        _ss.parse_stickers = orig_parse
    _stop_timers(view)

    content = view.msg_container
    # 口径 2: 必须真的溢出 —— 否则消息行拿到的是被拉伸后的高度, 跨场景没得比
    assert content.height() > VIEW_H, (
        f"内容没溢出视图({content.height()} <= {VIEW_H}) —— 消息行会被拉伸、内容垂直居中, "
        f"本图的像素与其他场景不可比")

    # ── 底: P3C-5 之后视口是透明的, 聊天区那片像素 = 透出来的主窗口中央渐变 ──
    # 沙箱里没有主窗口(也不该建), 所以按 main_window.apply_theme 给 centralWidget
    # 画的那条竖直 qlineargradient 的**两端色**自己铺; 比例与真机不同(见 docstring
    # 口径 2), 两端色与方向一致。
    lg = styles.theme()
    bg_label = f"{lg.bg_gradient_start}→{lg.bg_gradient_end}(中央渐变, 按列高铺)"

    # 交叉核对(P3C-5 改口径): 比的不再是"预填色 == 视口画的色"(视口透明后恒假、
    # 每次告警), 而是"视口**有没有**在画底" —— 透明时抓帧兜底就是**调色板
    # Window 色**, 所以条带等于它才说明视图自己什么都没画。视口哪天又自己画底,
    # 条带就是那个色, 这里会响: 预填的中央渐变与真实渲染不再一致。
    #
    # 口径(P3C-7d 改准): 视口自己挂样式表**不是**"把祖先契约截断"——Qt 会合并
    # 祖先链上所有样式表并按远近赋 depth(就近级联覆盖), 它**声明了的**属性才压过
    # 契约(判别表见 tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_
    # cascade_not_truncation); 而视口只要声明了 background 就够让这里响。
    default_bg = QApplication.palette().window().color().name()
    real, _ = _dom(_hist(view.grab().toImage(),
                         QRect(view.width() - 12, 0, 6, view.height()), 3))
    if _delta(real, default_bg) > 2:
        print(f"  ⚠️ 视图底色采样 {real} != 调色板兜底色 {default_bg} —— "
              f"聊天区视口在自己画底, 预填的中央渐变可能与真实渲染不符")

    canvas = QPixmap(content.size())
    canvas.fill(QColor(lg.bg_gradient_start))   # 先定义底色(下面整块被渐变覆盖)
    p = QPainter(canvas)
    # ⚠️ flags 必须是 DrawChildren: 默认 flags 会先按**调色板 Window 色**把整张图
    # 铺一遍(实测: 深色档出图 91% 是亮底), 预填的渐变被整块盖掉。
    # (P3C-5 之前这条没暴露, 是因为消息列那时是滚动区的 widget, 继承到的 Window
    #  画刷 alpha=0 —— 铺了也看不见。)
    lin = QLinearGradient(0, 0, 0, canvas.height())
    lin.setColorAt(0.0, QColor(lg.bg_gradient_start))
    lin.setColorAt(1.0, QColor(lg.bg_gradient_end))
    p.fillRect(canvas.rect(), QBrush(lin))
    content.render(p, QPoint(0, 0), flags=QWidget.RenderFlag.DrawChildren)
    p.end()
    img = canvas.toImage()

    out = OUT_DIR / f"chat_{accent.key}_{mode}.png"
    canvas.save(str(out))
    text, grad = _report(view, img, bg_label, mode)
    print(f"  {out}   {text}")

    view.hide()
    _stop_timers(view)
    view.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _release_shared_state()
    return out, grad


def _release_shared_state():
    """解掉 AvatarLabel 的类级共享定时器 —— 它握着所有历史头像实例(强引用表),
    视图被 deleteLater 后它照样 tick, 下一轮就是
    `RuntimeError: wrapped C/C++ object of type AvatarLabel has been deleted`。
    口径同 tests/test_chat_glass.py 的 fixture 收尾。
    """
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


# ── 总览图 ──────────────────────────────────────────────────────────

def build_overview(saved: dict):
    """角色行 × 模式列的网格总览

    任务书写的是"2×2", 那是 preview_main 的两角色口径; 本脚本出四角色, 网格随
    (角色数, 模式数) 自适应 = 4×2。
    """
    from src.gui.design_tokens import resolve_accent

    cell_w, cell_h, cap_h, gap, margin = 360, 470, 26, 12, 14
    cols, rows = len(MODES), len(ALL_PERSONAS)
    canvas = QPixmap(margin * 2 + cols * cell_w + (cols - 1) * gap,
                     margin * 2 + rows * (cell_h + cap_h) + (rows - 1) * gap)
    canvas.fill(QColor("#101418"))
    p = QPainter(canvas)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    try:
        for r, key in enumerate(ALL_PERSONAS):
            for c, mode in enumerate(MODES):
                path = saved.get((key, mode))
                if path is None:
                    continue
                x = margin + c * (cell_w + gap)
                y = margin + r * (cell_h + cap_h + gap)
                p.drawPixmap(x, y, cell_w, cell_h,
                             QPixmap(str(path)).scaled(cell_w, cell_h, Qt.AspectRatioMode.KeepAspectRatio,
                                                       Qt.TransformationMode.SmoothTransformation))
                p.setPen(QColor("#e6edf3"))
                p.drawText(x + 2, y + cell_h + 18,
                           f"{resolve_accent(key).label} · {'浅色' if mode == 'light' else '深色'}")
    finally:
        p.end()
    out = OUT_DIR / "chat_overview.png"
    canvas.save(str(out))
    print(f"  {out}")
    return out


# ── 入口 ────────────────────────────────────────────────────────────

def main():
    from src.gui.design_tokens import resolve_accent

    # 控制台口径(收口补): 本机默认代码页是 GBK, 而读数里有 ✓/⚠️ —— 不换 UTF-8 的话
    # 第一张图的读数就会以 UnicodeEncodeError 收场(实测: 图上"✓ 渐变"那个字符),
    # 恰好在最需要看读数的时候。errors="replace" 保证再怪的字符也只掉一个字。
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    if len(sys.argv) > 2:
        combos = ((sys.argv[1], sys.argv[2]),)
    else:
        combos = tuple((k, m) for k in ALL_PERSONAS for m in MODES)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="puresis_preview_chat_"))
    sticker = _make_sticker(tmp / "sticker.png")
    print(f"沙箱: {tmp}")

    saved, grads = {}, {}
    for key, mode in combos:
        accent = resolve_accent(key)
        print(f"[{accent.label} / {mode}]")
        saved[(accent.key, mode)], grads[(accent.key, mode)] = \
            render_combo(app, key, mode, tmp, sticker)

    if len(combos) > 1:
        print("[总览]")
        build_overview(saved)
        # 跨场景: 用户气泡底色必须**四角色两两不同**(P3B-4 的"随角色变化")。
        # 按角色归并(同角色的深/浅两档本就是两个色, 不能算两次区分度)。
        per_persona = {}
        for (key, mode), pair in grads.items():
            if pair:
                per_persona.setdefault(key, {})[mode] = pair
        uniq = len({tuple(sorted(d.items())) for d in per_persona.values()})
        ok = "✓" if uniq == len(per_persona) else "⚠️ 有角色撞色"
        print(f"用户气泡角色色区分度: {uniq}/{len(per_persona)} 个角色互不相同 {ok}")
        print("  " + " | ".join(f"{k} {v.get('dark')}" for k, v in per_persona.items()))


if __name__ == "__main__":
    main()
