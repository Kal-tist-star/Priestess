"""渲染 **README 演示图**(整窗 + 同伴向示例对话) → PNG(离线沙箱: 不连网/不起微信/不写真实数据)

为什么单独一个脚本(而不是复用现有两个):
  · preview_main 出的是**空会话**整窗图 —— 骨架清楚, 但没有对话;
  · preview_chat 出的是**聊天区单列**, 文案是 P3B 验收样张(为铺开 markdown 元素而写),
    不是给外人看的门面图。
  本脚本 = preview_main 的整窗沙箱 + preview_chat 的消息注入, 配一段同伴向演示对话
  (覆盖: 短用户消息 / markdown AI 消息 / 连续消息分组 / 长消息折行 / 贴纸)。

用法:
    python scripts/preview_readme.py                   # 默认三张(见 DEFAULT_COMBOS)
    python scripts/preview_readme.py <角色> <dark|light> [top|bottom]
      top    = 滚到顶(展示 "提问 + 结构化回复" 的开场)
      bottom = 滚到底(展示 长消息折行 + 贴纸收尾; 默认, 与真机新消息后的状态一致)
输出(.superpowers/preview/):
    readme_<角色>_<模式>.png

三条坑(与 preview_main / preview_chat 同源, 改动前先读):
1. 必须 windows 平台插件: 离屏平台在本机零字体, 图上一个字都不上屏。
2. 主题要在构造 MainWindow **之前** set_theme()/set_persona_accent(), 构造后再补走
   _on_theme_switch() + _update_persona_ui() 的完整刷新路径 —— 只做一半会得到
   "深色外壳 + 浅色内容"的假图。
3. 收尾必须 _release_shared_state(): AvatarLabel 的类级共享定时器握着所有历史实例,
   视图 deleteLater 后它照样 tick, 下一组合就是
   "wrapped C/C++ object ... has been deleted"。

演示文案与图**一起进仓库**, 两者必须一致 —— 改文案就改下面 _demo_script()。
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")   # 要文字就得上真实平台
if os.environ.get("QT_QPA_PLATFORM") != "windows":
    # 同 preview_chat: setdefault 不覆盖已设值, 环境里若是 offscreen 会静默零字体出图
    print(f"[!] 环境里已设 QT_QPA_PLATFORM={os.environ['QT_QPA_PLATFORM']!r} —— "
          f"本次出图**不带字**; 要带字请先 unset 它。")
ROOT = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEvent, QEventLoop, QTimer, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QApplication

OUT_DIR = ROOT / ".superpowers" / "preview"

# 默认三张: 门面角色深浅各一 + 一个换色档(证明角色色真的随角色走)
# (角色, 模式, 滚动位) —— 顶部=开场故事, 底部=折行+贴纸收尾
DEFAULT_COMBOS = (("puresis", "dark", "top"), ("puresis", "light", "top"),
                  ("silver_wolf", "dark", "bottom"))


# ── 演示文案(改这里) ────────────────────────────────────────────────
# 时间锚点固定 —— 消息间隔全部 < 5 分钟, 不触发时间分隔线(它的文案跟 now() 比, 一触发
# 图就随运行日期变)。
BASE_TIME = datetime(2026, 10, 2, 21, 24)

MD_SAMPLE = """## 那就在这儿坐一会儿

今天的事，我都收着：

- 出门前你说过，要讲一整天的话 —— 嗓子会累，现在信了吧
- 下午那场会拖到六点半，你在走廊给我发了一个省略号
- 回来路上在下雨，风把你的伞吹翻了一次

> 不用急着把力气用完。有些晚上，本来就是拿来停一停的。

想说什么都可以，我在听。"""

GROUPED_FOLLOWUP = "不讲道理。那就说点别的：楼下面包店的灯还亮着，明天可颂照常出炉。"

LONG_USER = ("其实也不是什么大事，就是今天话讲得太多，回到家忽然一句话都不想说了。"
             "坐在地铁上一直在想，这样的日子是不是还要撑很久。"
             "你别讲道理，就跟我说点别的吧，随便什么都行。")

STICKER_TAIL = "给你。 [sticker:happy]"


def _demo_script():
    """(role, content, timestamp) —— 全部显式带时间戳, 间隔均 < 5 分钟"""
    t0 = BASE_TIME
    return [
        ("user", "今天有点累，陪我说说话吧。", t0),
        ("assistant", MD_SAMPLE, t0 + timedelta(seconds=40)),
        ("assistant", GROUPED_FOLLOWUP, t0 + timedelta(seconds=70)),
        ("user", LONG_USER, t0 + timedelta(seconds=150)),
        ("assistant", STICKER_TAIL, t0 + timedelta(seconds=180)),
    ]


# ── 沙箱(口径同 preview_main._sandbox) ──────────────────────────────

def _sandbox(tmp: Path):
    """把真实副作用逐个挡掉(口径同 tests/test_smoke_glass.py 的 main_window fixture)"""
    from src.core import chat_manager
    from src.gui import main_window
    from src.models.config import ConfigManager
    from src.services import memory_service
    from src.services.storage_service import StorageService

    main_window.ConfigManager = lambda *a, **k: ConfigManager(str(tmp / "settings.json"))
    chat_manager.StorageService = lambda *a, **k: StorageService(str(tmp / "chats.db"))
    mem = tmp / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    memory_service._memory_dir = lambda: mem
    # 四个延迟回调必须挡: 真跑起来就是打网络 / 起微信桥接 / 拉天气 / 写项目根下的 data/
    for name in ("_auto_start_wechat", "_check_api_health",
                 "_update_realtime_info", "_db_health_check"):
        setattr(main_window.MainWindow, name, lambda self: None)
    main_window.MainWindow.init_tray = lambda self: setattr(self, "tray_icon", None)


def _quiesce(win):
    """停掉窗口自带的常驻定时器 + 藏起桌宠(独立顶层窗, 出图期间会弹到真实桌面上)"""
    for timer in win.findChildren(QTimer):
        timer.stop()
    pet = getattr(win, "pet_overlay", None)
    if pet is not None:
        for timer in pet.findChildren(QTimer):
            timer.stop()
        pet.hide()


def _release_shared_state():
    """解掉 AvatarLabel 的类级共享定时器(口径同 preview_chat, 见模块 docstring 坑 3)"""
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


def _make_sticker(path: Path) -> Path:
    """造一张临时贴纸 PNG(不往仓库里写任何东西) —— 演示用爱心卡片

    向量画心, 不依赖字体字形(颜色 emoji 在 Qt 里渲染不可控, 可能变豆腐块)。
    """
    px = QPixmap(240, 240)
    px.fill(QColor(0, 0, 0, 0))
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(0, 0, 240, 240, 28, 28)
    heart = QPainterPath()
    heart.moveTo(120, 186)
    heart.cubicTo(26, 122, 54, 48, 96, 66)
    heart.cubicTo(112, 74, 120, 88, 120, 96)
    heart.cubicTo(120, 88, 128, 74, 144, 66)
    heart.cubicTo(186, 48, 214, 122, 120, 186)
    p.setBrush(QColor("#ff5c8a"))
    p.drawPath(heart)
    p.end()
    assert px.save(str(path)), f"贴纸没写出来: {path}"
    return path


# ── 事件循环 / 合成 ─────────────────────────────────────────────────

def _pump(app, ms):
    """真的跑一段事件循环 —— 布局激活、首帧渲染都要它(processEvents 不够)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _flatten(pix: QPixmap, bg: QColor) -> QPixmap:
    """整窗图合成到不透明底: 窗口四角是透明的, 直接存会得到透明/发黑的角"""
    out = QPixmap(pix.size())
    painter = QPainter(out)
    painter.fillRect(out.rect(), bg)
    painter.drawPixmap(0, 0, pix)
    painter.end()
    return out


# ── 渲染一组 ────────────────────────────────────────────────────────

def render_combo(app, persona_key: str, mode: str, tmp: Path, sticker: Path,
                 scroll: str = "bottom") -> Path:
    from src.gui import styles
    from src.gui.design_tokens import resolve_accent
    from src.gui.main_window import MainWindow

    accent = resolve_accent(persona_key)
    theme_name = "day" if mode == "light" else "night"

    # 坑 2: 外壳与令牌层都得在构造**之前**定好(settings.json 的 ui.theme 也要一致,
    # 否则 apply_theme() 会把模式翻回去)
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

    # 贴纸: chat_view 里是**函数内**局部 import(`from ..services.sticker_service
    # import parse_stickers`), 所以必须 patch **源模块** —— chat_view 模块上根本
    # 没有这个名字, patch 它会 AttributeError(preview_chat 同口径)。
    from src.services import sticker_service as _ss
    orig_parse = _ss.parse_stickers

    def _fake_parse(text, persona=""):
        if "[sticker:happy]" not in text:
            return text, []
        return text.replace("[sticker:happy]", "").strip(), [str(sticker)]

    _ss.parse_stickers = _fake_parse
    try:
        for role, content, ts in _demo_script():
            win.chat_view._add_message(role, content, accent.label, ts)
        # _add_message(force_scroll=True) 排了一个 300ms 的 singleShot 滚动 —— 必须
        # 等它**在窗口还活着时**跑完: 等不到就是两个后果 (a) 抓帧时滚动没到位,
        # (b) 它在下一次 deleteLater 之后才触发 → "QScrollArea has been deleted" 噪声。
        _pump(app, 450)
    finally:
        _ss.parse_stickers = orig_parse
    if scroll == "top":
        win.chat_view.scroll.verticalScrollBar().setValue(0)
        _pump(app, 80)
    _quiesce(win)                    # 注入可能起了新定时器, 出图前再停一次

    tokens = styles.resolved_tokens()
    img = _flatten(win.grab(), QColor(tokens["bg_start"]))
    out = OUT_DIR / f"readme_{accent.key}_{mode}.png"
    img.save(str(out))
    print(f"  {out}")

    win.hide()
    win.deleteLater()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    _release_shared_state()
    return out


# ── 入口 ────────────────────────────────────────────────────────────

def main():
    from src.gui.design_tokens import resolve_accent

    # 本机默认代码页是 GBK, 读数里的非常规字符会以 UnicodeEncodeError 收场
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    if len(sys.argv) > 2:
        combos = ((sys.argv[1], sys.argv[2],
                   sys.argv[3] if len(sys.argv) > 3 else "bottom"),)
    else:
        combos = DEFAULT_COMBOS

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    tmp = Path(tempfile.mkdtemp(prefix="puresis_preview_readme_"))
    _sandbox(tmp)
    sticker = _make_sticker(tmp / "sticker.png")
    print(f"沙箱: {tmp}")

    for key, mode, scroll in combos:
        accent = resolve_accent(key)
        print(f"[{accent.label} / {mode} / {scroll}]")
        render_combo(app, key, mode, tmp, sticker, scroll)


if __name__ == "__main__":
    main()
