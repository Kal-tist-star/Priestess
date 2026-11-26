"""聊天区渲染门禁(P3B)

与 test_smoke_glass.py 的分工: 那个测玻璃组件的通用契约, 这个专测聊天区
(气泡/时间戳/分隔线/加载更多)的**渲染结果**。
"""
import logging
import os
import re
import sys
from contextlib import contextmanager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def chat(qapp, tmp_path, monkeypatch):
    """真实 ChatView(离屏) —— 只建聊天区, 不建整个主窗口

    ChatView 构造需要 chat_manager(取会话/人设), 这里给一个最小替身:
    气泡渲染只用到 current_session.persona_id 与 storage, 不需要真数据库。
    """
    import json
    from src.gui import styles
    from src.gui.chat_view import ChatView
    from src.core import chat_manager as _cm
    from src.models.config import ConfigManager as _Cfg
    from src.services.storage_service import StorageService as _SS

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    cfg = _Cfg(str(tmp_path / "settings.json"))
    manager = _cm.ChatManager.__new__(_cm.ChatManager)      # 不走 __init__(免连库)
    manager.api_client = None
    manager.persona_manager = None
    manager.config_manager = cfg
    manager.storage = _SS(str(tmp_path / "chats.db"))
    manager.current_session = None
    # 屏幕监控换成 no-op(P3C-4 审查 I1): 拨"游戏模式"键会真的走
    # _on_game_mode_toggled → start_screen_monitoring(), 而本替身没走过 __init__、
    # 没有 screen_service → 每次拨动刷一条未捕获 AttributeError(PyQt 把它打到
    # stderr, 被 logger 记成"未捕获的异常"; 全量多出 2 条 ^Traceback)。
    # **别把这里改成 `manager.screen_service = None`**: init_screen_service() 会趁那个
    # None 构造一个**真** ScreenService 并 start_monitoring()(每 5 秒对用户桌面截图 +
    # OCR)—— 正是 tests/test_smoke_glass.py 那条哨断言要防的事。直接换掉手柄, 让它
    # 彻底不可达(对齐 smoke fixture 的"屏幕监控不得存在于测试里"口径)。
    manager.start_screen_monitoring = lambda: None
    manager.stop_screen_monitoring = lambda: None

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)          # 签名是 (chat_manager, config_manager)
    view.resize(900, 600)
    yield view
    view.close()
    view.deleteLater()
    from PyQt6.QtCore import QEvent
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    # 类级共享状态不挂在窗口上, 必须显式停掉(照 test_smoke_glass 的口径)。
    # P3B 审查四组对照实测: **停表才是承重项** —— 只 clear 表不停表仍会 segfault,
    # 而把 _tick_all 改成完全不碰 Qt 也照样崩, 所以崩因是"遗留定时器持续活动扰乱了
    # 后续测试文件", 不是触碰了陈旧的 Qt 对象。
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


def test_streaming_block_is_gone(chat):
    """流式渲染整块已删除 —— 它是死代码(唯一入口零调用者)

    `display_stream_end` 被 main_window 两处错误路径调用, 但它首行就
    `if not self._stream_bubble: return`, 而 `_stream_bubble` 只在
    `display_stream_start` 里设置(零调用者) → 必然早退。删掉整块后,
    那两处调用也必须一并删掉, 否则 AttributeError。
    """
    from src.gui.chat_view import ChatView
    for name in ("display_stream_start", "display_stream_chunk",
                 "_flush_stream_chunk", "display_stream_end"):
        assert not hasattr(ChatView, name), f"{name} 还在(应为死代码已删)"

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "src", "gui", "main_window.py"),
               encoding="utf-8").read()
    # 只查**调用形态**, 不查裸字符串 —— 否则将来在注释里提一句 display_stream
    # 也会变红(假阳性)
    import re
    assert not re.search(r"\bdisplay_stream\w*\s*\(", src), \
        "main_window 还在调已删除的方法"


def test_at_top_renders_stickers(chat, tmp_path, monkeypatch):
    """顶部插入的历史消息必须渲染贴纸 —— 原来解析了 sticker_paths 却从不使用

    `_add_message_at_top` 调了 parse_stickers 拿到路径, 但下面没有任何渲染
    代码 → 向上滚动加载的历史消息贴纸全部丢失。
    """
    from PyQt6.QtGui import QColor, QPixmap
    from PyQt6.QtWidgets import QLabel
    from src.services import sticker_service

    # 造一张真贴纸, 并让 parse_stickers 返回它
    sticker = tmp_path / "sticker.png"
    px = QPixmap(32, 32)
    px.fill(QColor(255, 0, 255))          # fill() 不收 int, 必须给 QColor
    assert px.save(str(sticker))

    # ⚠️ 必须 patch **源模块**: chat_view 里是函数内 `from ..services.sticker_service
    # import parse_stickers`(局部 import), 模块上根本没有这个名字 ——
    # patch `chat_view.parse_stickers` 会 AttributeError。
    monkeypatch.setattr(sticker_service, "parse_stickers",
                        lambda text, persona: (text, [str(sticker)]))

    chat._add_message_at_top("assistant", "[贴纸]", "银狼")
    chat.grab()

    with_pixmap = [w for w in chat.findChildren(QLabel)
                   if w.pixmap() is not None and not w.pixmap().isNull()]
    assert with_pixmap, "顶部插入的消息没有渲染贴纸(parse_stickers 的返回值被丢弃)"


def _row_signature(row_widget):
    """一条消息行的结构指纹: 控件类名 + objectName, 按树序"""
    from PyQt6.QtWidgets import QWidget
    return [(type(w).__name__, w.objectName())
            for w in [row_widget] + row_widget.findChildren(QWidget)]


def test_both_entry_points_render_the_same_shape(chat):
    """追加与顶部插入必须产出同构的消息行 —— 收敛前它们是两份拷贝

    差异(边距/头像尺寸/圆角 10↔18/宽度公式/阴影/贴纸)全是意外分叉:
    同一条消息从底部追加与从顶部插入, 长得不一样(有阴影 vs 无阴影,
    10px vs 18px 圆角)。收敛后两者只应差"插在哪一端"与"滚不滚"。
    """
    chat._add_message("user", "同一条消息", "银狼")
    chat._add_message_at_top("user", "同一条消息", "银狼")
    chat.grab()

    # msg_layout 末尾有一个 addStretch(构造后 count 已是 1), 它对 .widget() 返回 None
    rows = [chat.msg_layout.itemAt(i).widget() for i in range(chat.msg_layout.count())]
    rows = [r for r in rows if r is not None]
    assert len(rows) >= 2, f"没渲染出两条消息行: {len(rows)}"

    a, b = _row_signature(rows[-1]), _row_signature(rows[0])   # 追加的在末尾, 顶插的在开头
    assert a == b, f"两条路径的消息行结构不同:\n 追加={a}\n 顶部={b}"


def test_dead_avatars_do_not_break_the_shared_timer(chat, qapp):
    """头像被销毁后, 类级共享定时器不得对着死对象调用

    AvatarLabel._instances 是**类级强引用表**(注释误写"弱引用"), 强引用让
    __del__ 永不触发 → 表只增不减; 而共享 100ms 定时器会对表里每个头像调
    isVisible()。切角色/切主题都会 clear_messages() 销毁头像, 于是每秒 10 次
    RuntimeError(实测), 且被 logger excepthook 兜住(口径 P3C-9: **没装钩子**的宿主下
    同一异常是 exit 127 静默死 —— 见 tests/conftest.py 顶部那段更正)。
    """
    import weakref
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent
    from src.gui.chat_widgets import AvatarLabel

    chat._add_message("user", "一条消息", "银狼")     # 建出头像
    chat.grab()
    assert AvatarLabel._instances, "没建出头像, 本测试失去意义"

    chat.clear_messages()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # 真的删掉 C++ 对象

    # 直接调 _tick_all —— 定时器回调里抛异常在生产会 abort, 这里必须不抛
    AvatarLabel._tick_all()

    # 表里不该继续留着已经死掉的对象(否则每拍都白跑一遍、且永不释放)
    # 表里存的可能是控件本身, 也可能是 weakref.ref —— 两种形态都算死对象
    def _alive(entry):
        av = entry() if isinstance(entry, weakref.ref) else entry
        return av is not None and not sip.isdeleted(av)

    dead = [e for e in AvatarLabel._instances if not _alive(e)]
    assert not dead, f"_instances 里仍有 {len(dead)} 个已销毁对象"


# ── P3B-4: 气泡换皮(契约认领 + 取色迁令牌) ──────────────────────────

def _bubble_of(chat, role):
    """取最后一条消息里指定角色的气泡控件"""
    from PyQt6.QtWidgets import QWidget
    want = "GlassUserBubble" if role == "user" else "GlassAiBubble"
    found = chat.findChildren(QWidget, want)
    assert found, f"没有认领 {want} 的气泡"
    return found[-1]


def _px(widget, x, y):
    from PyQt6.QtGui import QColor
    return QColor(widget.grab().toImage().pixel(x, y)).name()


def test_bubbles_claim_the_contracts(chat):
    """气泡必须认领契约 objectName —— 样式由 glass_qss 统一出, 不再内联

    内联 setStyleSheet 会盖掉契约 —— 控件自己那份落在**更近的一层**, 声明的属性
    以更高优先级压过契约(就近级联覆盖, 判别表见 tests/test_smoke_glass.py::
    test_midlayer_stylesheet_is_near_cascade_not_truncation)。所以认领与内联互斥:
    这里同时断言气泡身上没有内联样式表。
    """
    chat._add_message("user", "你好", "银狼")
    chat._add_message("assistant", "你也好", "银狼")
    chat.grab()
    for role in ("user", "assistant"):
        b = _bubble_of(chat, role)
        assert not b.styleSheet(), f"{role} 气泡仍有内联样式表, 会盖掉契约"


def test_user_bubble_is_a_solid_persona_slab(chat):
    """v3「台面」: 用户气泡是**实心**角色色 —— 无渐变、无尖角

    v2 的判据是"两点取色不同(有渐变)"; v3 把判据**反过来**: 整块同色, 且必须等于
    `bubble_me_stops[0]`(角色专属), 同时契约里**不许**再出现 qlineargradient。
    三件事一起锁: 契约生效、真的画成了实心、切角色后跟着变。

    (v2 快照: 旧断言 `tl != br` —— 它锁的是渐变这个已作废的视觉语言, 不是"气泡该有
    角色色"这个意图。意图保住了, 判据换成 v3 的实心。)
    """
    from src.gui import styles

    seen = {}
    for persona in ("silver_wolf", "flare"):
        styles.set_persona_accent(persona)
        chat.clear_messages()
        chat._add_message("user", "同一句话", persona)
        chat.grab()
        b = _bubble_of(chat, "user")
        solid = styles.resolved_tokens()["bubble_me_stops"][0]
        # 三个点全取在**顶部 padding 带**(y=3): v3 的 padding 是 9px 13px,
        # 文字从 y≈9 才开始 ⇒ y=3 一定只有底色, 不会被字形墨迹污染。
        # (第一版把点取在 y=h/2 —— 那正好是文字基线所在的带, "你好" 的白色
        #  字芯与蓝底混成 #c6c9f1, 于是判据误报"不是实心"。断的是底, 就别去
        #  碰墨。) 圆角 radius=10, 在 y=3 处 x≥3 已被填满, 所以横向取 1/4、1/2、3/4。
        pts = ((b.width() // 4, 3), (b.width() // 2, 3), (b.width() * 3 // 4, 3))
        for x, y in pts:
            got = _px(b, x, y)
            assert _max_channel_delta(got, solid) <= 2, (
                f"{persona}: 气泡底不是实心角色色 —— ({x},{y}) 取到 {got}, "
                f"期望 bubble_me_stops[0]={solid}")
        # 跨角色比较也用 padding 上的点(中心点是墨色, 拿它比没意义)
        seen[persona] = _px(b, b.width() // 2, 3)

        rule = re.search(r"#GlassUserBubble\s*\{([^}]*)\}", chat.msg_container.styleSheet())
        assert rule, "契约里没有 #GlassUserBubble 规则"
        assert "qlineargradient" not in rule.group(1), (
            f"{persona}: v3 用户气泡又用回渐变了 —— 台面口径是实心底")

    assert seen["silver_wolf"] != seen["flare"], \
        "切角色后用户气泡颜色没变 —— 说明用的不是角色专属色"


def test_ai_bubble_is_a_card_with_the_border_token(chat):
    """v3: AI 气泡 = bg_card 底 + 契约 border 描边(不再是角色色 22%)

    v2 的快照是"描边随角色变化"。v3 把描边降级为**中性分隔线**(`border` 令牌),
    所以那条判据**反了** —— 现在要断的是"描边 == border 令牌, 且跨角色不变"。
    同时保留 v2 那条真正有价值的坑: AI 气泡是 QTextBrowser(QAbstractScrollArea),
    它的**视口**才是实际绘制者(P3A-5 的白板缺陷就是同一机制: 视口吃调色板 Window
    色, 缺 background 规则时深色下是 #efefef), 所以底必须真的画出来。
    """
    from src.gui import styles

    edges, centers = {}, {}
    for persona in ("silver_wolf", "flare"):
        styles.set_persona_accent(persona)
        chat.clear_messages()
        chat._add_message("assistant", "回复", persona)
        chat.grab()
        b = _bubble_of(chat, "assistant")
        t = styles.resolved_tokens()
        mid_y = b.height() // 2
        edges[persona] = _px(b, 0, mid_y)     # 1px 直边取外缘 = 描边色
        assert _max_channel_delta(edges[persona], t["border"]) <= 2, (
            f"{persona}: AI 气泡描边 {edges[persona]} != 契约 border 令牌 {t['border']}")
        centers[persona] = _px(b, b.width() // 2, max(b.height() // 2, 1))
        # ⚠️ 容差 6 而不是 2: 视口那层还压了一点点白纱(实测 #1e2024 vs 令牌
        # #1A1C20 —— 每通道差 4, 约等于 2% 白)。这不是"没吃到契约背景", 是背景
        # 之上还有一层; 断的仍然是"底取自 bg_card, 而不是调色板白板"。
        # 容器底在这里不能当 backdrop 用: msg_container 本身不铺底(取样得
        # #efefef 的调色板白), 合成出来反而是错的。
        assert _max_channel_delta(centers[persona], t["bg_card"]) <= 6, (
            f"{persona}: AI 气泡底 {centers[persona]} != bg_card {t['bg_card']} —— "
            f"视口没吃到契约背景(露调色板 Window 色就是 P3A-5 的白板)")
        from PyQt6.QtGui import QColor
        assert QColor(centers[persona]).lightness() < 120, (
            f"{persona}: AI 气泡底 {centers[persona]} 是块亮底 —— P3A-5 的调色板"
            f"白板回来了(深色下视口会退成 #efefef)")
        rule = re.search(r"#GlassAiBubble\s*\{([^}]*)\}", chat.msg_container.styleSheet())
        assert rule and re.search(r"border:\s*1px solid", rule.group(1)), (
            "v3 AI 气泡必须是 1px solid 描边(台面口径), 契约里没有")
        assert t["bg_card"].lower() in rule.group(1).lower(), (
            f"v3 AI 气泡底的来源不是 bg_card 令牌: {rule.group(1).strip()!r}")

    assert edges["silver_wolf"] == edges["flare"], (
        "AI 气泡描边又跟着角色色变了 —— v3 起它是一条中性分隔线; "
        "若这是有意的设计变更, 请先改 spec 再来改本门禁")


def test_timestamp_claims_the_contract(chat):
    """时间戳走 #GlassBubbleTime 契约, 不再内联取旧 Theme"""
    from PyQt6.QtWidgets import QLabel
    chat._add_message("assistant", "带时间戳的消息", "银狼")
    chat.grab()
    times = chat.findChildren(QLabel, "GlassBubbleTime")
    assert times, "时间戳没有认领 #GlassBubbleTime"
    assert not times[-1].styleSheet(), "时间戳仍有内联样式表"


def test_no_legacy_theme_colors_in_message_stream():
    """消息流相关方法里不得再有旧 Theme 取色 —— AST 扫, 不靠肉眼

    P3A-6 的教训: 迁移漏一处属性访问, 肉眼与正则都容易漏(那次漏在
    f-string 的函数实参里)。这里扫的是**方法级**: 消息流的几个方法
    必须零 `theme()` 调用。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "src", "gui", "chat_view.py")
    tree = ast.parse(open(path, encoding="utf-8").read())

    watched = {"_render_message", "_add_message", "_add_message_at_top",
               "_add_time_separator", "_add_load_more_button",
               "_add_milestone_notification"}
    bad = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or fn.name not in watched:
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id == "theme":
                bad.append(f"{fn.name}:{node.lineno}")
    assert not bad, f"消息流里仍有旧 theme() 取色: {bad}"


def test_markdown_colors_come_from_tokens(qapp):
    """markdown 配色必须来自令牌层, 且深浅两档不同、随角色变化"""
    from src.gui import styles
    from src.utils.markdown_renderer import get_theme_markdown_colors

    out = {}
    for mode in ("dark", "light"):
        styles.set_theme_mode(mode)
        out[mode] = get_theme_markdown_colors()
    assert out["dark"] != out["light"], \
        "深浅两档的 markdown 配色相同 —— is_dark 死分支还在(scanline_enabled 恒 False)"

    styles.set_persona_accent("silver_wolf")
    a = get_theme_markdown_colors()
    styles.set_persona_accent("flare")
    b = get_theme_markdown_colors()
    assert a != b, "切角色后 markdown 配色没变(说明仍是写死的银狼紫)"
    styles.set_theme_mode("dark")
    styles.set_persona_accent("silver_wolf")


def test_markdown_renderer_has_no_hardcoded_colors():
    """AST 扫: 渲染器里不得出现字面色值

    P3B 之前这里有一张 18 个硬编码色的表 + 两处写死的 code 色(#f38ba8/#6c7086),
    浅色档还全是固定银狼紫, 与角色无关。
    """
    import ast
    import re
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, "src", "utils", "markdown_renderer.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"#[0-9a-fA-F]{6}\b", node.value):
                bad.append(f"{node.lineno}: {node.value[:40]}")
    assert not bad, f"渲染器里仍有字面色值: {bad}"


def test_code_block_text_is_readable(qapp):
    """代码块文字/行内 code 对代码块底 >= 4.5(正文级, 代码是等宽小字);
    链接色按 UI 元素级 >= 3.0

    四角色 × 两模式全跑。实测数据(协调方预先算过):
      角色主色压在 bg_input 上 —— 深色 4.77/10.74/9.32/6.17;
      浅色 5.00/3.34/3.34/5.62 —— 流萤与凯尔希的浅色档只有 3.34。
    所以行内 code 用 code_text(= text_primary, 全组合 13.5+), 只有链接用角色色。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS, contrast_ratio
    from src.utils.markdown_renderer import get_theme_markdown_colors

    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                c = get_theme_markdown_colors()
                r = contrast_ratio(c["code_text"], c["code_bg"])
                assert r >= 4.5, \
                    f"{mode}/{persona}: code_text 对 code_bg {r:.2f} < 4.5"
                rl = contrast_ratio(c["link_color"], c["code_bg"])
                assert rl >= 3.0, \
                    f"{mode}/{persona}: link_color 对 code_bg {rl:.2f} < 3.0"
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")


# ── P3B 复审补门禁: 两条中危缺口(插入位置 / 合成底色) ────────────────

def _row_bubble(row_widget):
    """取消息行里的气泡控件 —— 它身上带着 _msg_content/_msg_role"""
    from PyQt6.QtWidgets import QWidget
    for w in row_widget.findChildren(QWidget):
        if hasattr(w, "_msg_content"):
            return w
    return None


def test_at_top_inserts_at_the_very_top(chat):
    """顶插必须真的落在 msg_layout 的 index 0 —— 否则历史会跑到新消息下面

    变异实测: 把 _render_message 里的 `if at_top:` 改成 `if False:`(顶插恒追加)
    → 原 151 全绿。因为同构断言只比**结构指纹**、不比位置: 两条都追加时,
    rows[-1](后加的那条)与 rows[0] 恰好同构, 于是假绿。而 _load_more_messages
    正是靠这个位置保证历史正序, 退化了就是把历史堆到最新消息之下。
    """
    chat._add_message("user", "新消息", "银狼")
    chat._add_message_at_top("assistant", "更早的消息", "银狼")
    chat.grab()

    # msg_layout 末尾有一个 addStretch, 它对 .widget() 返回 None
    rows = [chat.msg_layout.itemAt(i).widget() for i in range(chat.msg_layout.count())]
    rows = [r for r in rows if r is not None]
    assert len(rows) == 2, f"应有两条消息行(先追加 1 + 后顶插 1), 实际 {len(rows)}"

    first = _row_bubble(rows[0])
    assert first is not None, "msg_layout 的第 0 项不是消息行"
    assert first._msg_content == "更早的消息", (
        f"顶插没落在 index 0: 第 0 项是 {first._msg_content!r} —— "
        f"顶插退化成了追加, _load_more_messages 的历史会堆到新消息下面")

    second = _row_bubble(rows[1])
    assert second is not None and second._msg_content == "新消息", \
        "追加的那条不在顶插那条之后"
    # 位置交叉验证(与索引断言同向, 防"索引对了但视觉反了")
    assert rows[0].y() < rows[1].y(), \
        f"顶插行的 y={rows[0].y()} 不小于追加行的 y={rows[1].y()}"


_RGBA_RE = re.compile(
    r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([0-9.]+)\s*)?\)")


def _parse_color(color_str):
    """令牌色 → (r, g, b, a)

    ⚠️ 不能交给 QColor 解析: QColor 不认 'rgba(255,255,255,0.06)'
    这种 CSS 写法 —— 实测 isValid() 为 False 且 fail-silent 地退化成
    (0,0,0,255), 拿它合成会得到纯黑, 断言假红。
    """
    from PyQt6.QtGui import QColor
    m = _RGBA_RE.fullmatch(color_str.strip())
    if m:
        r, g, b, a = m.groups()
        return int(r), int(g), int(b), (255 if a is None else round(float(a) * 255))
    c = QColor(color_str)
    assert c.isValid(), f"解析不了的颜色: {color_str!r}"
    return c.red(), c.green(), c.blue(), c.alpha()


def _composite_over(top, backdrop):
    """把 `top`(可半透明)按 source-over 压到不透明 `backdrop` 上 → '#rrggbb'"""
    from PyQt6.QtGui import QColor
    r, g, b, a = _parse_color(top)
    dr, dg, db, _ = _parse_color(backdrop)
    return QColor(*[round((v * a + dv * (255 - a)) / 255.0)
                    for v, dv in ((r, dr), (g, dg), (b, db))]).name()


def _max_channel_delta(c1, c2):
    """两个颜色逐通道的最大差值(0-255)"""
    a, b = _parse_color(c1), _parse_color(c2)
    return max(abs(a[i] - b[i]) for i in range(3))


def test_ai_bubble_background_composites_the_card_token(chat):
    """AI 气泡中心 = bg_card 压在实际底上的**合成值** —— 不是"不等于某字面量"

    变异实测: 删掉 #GlassAiBubble 契约里的 `background: {t['bg_card']};` →
    旧断言 (`center != "#efefef"`) 仍绿, 而深色档气泡中心由 #271e41 变成
    #ffffff(QTextBrowser 视口吃 palette Base 白)—— 与 P3A-5 是同一条机制。
    深色档 bg_card 是 rgba(255,255,255,0.06), 必须按 alpha 压到**同一位置的
    聊天区底色**上再比; 浅色档是 #ffffff 实心。容差 ±2/255 吸收舍入。
    (深色档是承重的那半: 浅色档 bg_card 恰好就是 palette Base 白, 变异前后
    中心都是 #ffffff, 所以浅色这半锁的是"别把浅色也写成半透明"。)
    """
    from src.gui import styles
    from src.gui.design_tokens import resolve
    from PyQt6.QtGui import QColor

    try:
        styles.set_persona_accent("silver_wolf")
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            chat.clear_messages()
            chat._add_message("assistant", "回复", "银狼")
            chat.grab()
            b = _bubble_of(chat, "assistant")

            # ⚠️ 必须抓**整个视图**: 单抓气泡时它衬在未初始化的黑底上
            # (深色档会量到 #0f0f0f), 合成对上的就不是"实际底"了。
            img = chat.grab().toImage()
            tl = b.mapTo(chat, b.rect().topLeft())
            cx, cy = b.width() // 2, max(b.height() - 5, 1)   # v2 文楷度量: h//2 踩字形 AA, 底部 padding 是净空
            center = QColor(img.pixel(tl.x() + cx, tl.y() + cy)).name()

            # 气泡同高度、右方空白处的像素 = 气泡中心**下方**的实际聊天区底
            # (同一张图里取样, 底色变了合成基准跟着变, 不会写死成魔数)
            bx = min(tl.x() + b.width() + 80, chat.width() - 1)
            backdrop = QColor(img.pixel(bx, tl.y() + cy)).name()

            card = resolve("silver_wolf", mode)["bg_card"]
            expected = _composite_over(card, backdrop)
            assert _max_channel_delta(center, expected) <= 2, (
                f"{mode}: AI 气泡中心 {center} != bg_card {card} 压在聊天区底 "
                f"{backdrop} 上的合成值 {expected} —— 视口没吃到契约背景")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")


# ══════════════════════════════════════════════════════════
#  P3C-2: 字号收口(一处来源 · px 不 pt)
# ══════════════════════════════════════════════════════════

def _rule_font_px(qss, sel):
    """取某条规则里的 font-size 像素值"""
    m = re.search(re.escape(sel) + r"\s*\{([^}]*)\}", qss)
    assert m, f"规则缺失: {sel}"
    fm = re.search(r"font-size:\s*(\d+)px", m.group(1))
    assert fm, f"{sel} 没有 font-size"
    return int(fm.group(1))


def test_chat_text_fonts_are_px_from_one_source(chat, qapp):
    """聊天区三处承载文字(用户气泡/AI 气泡/时间戳)必须同一把尺子: px, 一个出口

    根因(用户实测): 同屏三套尺子 —— 用户气泡 13px(QSS 常量)、AI 气泡 ≈24px
    (markdown HTML 的 font-size)、时间戳 ≈26px(QFont 的第二个参数是 **pt**,
    本机 120 DPI 下 13pt 实测 ≈21.7px)。"契约用 px + 旧代码用 pt"混用必然错位。
    (P6 起 pt 那条路已**全仓删除** —— 上面这句是当时的历史: 本用例断的是
    三处**同源**, 不是"pt 还在不在", 后者归 test_no_point_sized_fonts_anywhere。)

    本机离屏平台**没有字体**(QFontDatabase 家族数 0): 画不出字也量不到墨迹,
    所以断的是确定性的声明值 —— QSS 里的 font-size 字面量 / markdown HTML 的
    font-size / 控件的 pixelSize(), 不依赖字体库。

    变异实测(两条都必须红):
      ① apply_glass 不把 scale 传给 glass_qss → ① 就红(下发的契约停在 13px,
         期望 22px = body 档在 base 19 下的值); 下面的 ②~⑤ 自然也不再被执行
      ② px_font 改回 setPointSize → ③ 红(pixelSize()=-1 pointSize()=19);
         单独探针复核 ④ 同样红(pixelSize()=-1 pointSize()=16)——
         两处都是 setPointSize 的确定信号, 不依赖字体库
    """
    from PyQt6.QtWidgets import QLabel, QWidget
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES, scaled_px
    from src.gui.glass_decor import apply_glass
    from src.utils.markdown_renderer import get_theme_markdown_colors, render_markdown

    base = 19
    try:
        styles.set_base_font_size(base)
        # 下发点自己算 scale(= base/13), 不向调用方要口径 —— 字号只有一个出口
        apply_glass(chat.msg_container)
        chat.clear_messages()
        chat._add_message("user", "你好", "银狼")
        chat._add_message("assistant", "回复", "银狼")

        want = styles.chat_font_px(FONT_SIZES["body"])
        # v3: 气泡与 markdown 正文同属 **body 档** —— `theme_v3` 的
        # #Glass{User,Ai}Bubble 与 `markdown_renderer._get_base_font_size()` 都取
        # FONT_SIZES["body"](15 → base 19 时 22px)。v2 这里写的是
        # `chat_font_px()` 的**默认档 sub**(→19), 那是"气泡=正文档"的旧口径快照;
        # 判据的本意"三处同源"没变, 换的只是共同的那个档位。
        assert want == scaled_px(FONT_SIZES["body"], base) != base, want

        # ① 契约侧: 两条气泡字号必须相等, 且 == 出口
        qss = chat.msg_container.styleSheet()
        u, a = _rule_font_px(qss, "#GlassUserBubble"), _rule_font_px(qss, "#GlassAiBubble")
        assert u == a == want, \
            f"气泡字号没跟上用户字号: 用户 {u}px / AI {a}px / 出口 {want}px"

        # ② markdown 正文与气泡同一个数(HTML 里的显式 font-size 就是它)
        html = render_markdown("段落", get_theme_markdown_colors())
        assert f"font-size:{want}px" in html, \
            f"markdown 正文没走同一个出口:\n{html[:200]}"

        # ③ 用户气泡的字体 = 量宽度用的那个字体(Step 3)
        #    ⚠️ 必须**在渲染前**读: QSS 的 font-size 会在 polish 时覆写控件字体,
        #    只查 grab() 之后的话,"用 pt 量宽度"这个缺陷会被 QSS 悄悄盖住。
        ub = chat.findChildren(QWidget, "GlassUserBubble")[-1]
        assert ub.font().pixelSize() == want, (
            f"用户气泡字体不是像素字号(气泡宽度就是用它量的): "
            f"pixelSize()={ub.font().pixelSize()} pointSize()={ub.font().pointSize()}")

        # ④ 时间戳: 走 px, 且家族取自**等宽**表(P3C-2b: 只换单位不换观感)
        #    setPointSize 会让 pixelSize() 恒为 -1 —— 变异信号
        ts = chat.findChildren(QLabel, "GlassBubbleTime")[-1]
        assert ts.font().pixelSize() == scaled_px(FONT_SIZES["hint"], base), (
            f"时间戳不是像素字号: pixelSize()={ts.font().pixelSize()} "
            f"pointSize()={ts.font().pointSize()}")
        # 本机离屏平台家族数为 0 → 解析到兜底项 "Courier New", 它就在等宽表里,
        # 所以这条在任何机器上都成立(有字体时解析到表内某个等宽字体)
        assert ts.font().family() in styles.MONO_FAMILIES, (
            f"时间戳家族不是等宽表里的: {ts.font().family()!r}")

        chat.grab()   # 像素/字体断言前先渲染一帧(项目口径)
        assert ub.font().pixelSize() == want, \
            f"渲染后气泡字体与出口不一致: {ub.font().pixelSize()} != {want}"
    finally:
        styles.set_base_font_size(13)


def test_chat_stream_chrome_fonts_are_px(chat, qapp):
    """聊天流里的 chrome 三处(时间分隔线/里程碑/加载更多)也必须是 px 口径

    P3C-2b: 它们与气泡/时间戳是同一个缺陷 —— pt 口径在本机 120 DPI 下被
    ×1.667, 用户截图里"今天 00:30"肉眼可见比正文大一圈。

    档位(按语义选, 三档 = body/sub/hint):
      时间分隔线 = hint  —— 它与气泡下方的时间戳是同一族信息(一天里的时刻),
                            该同档同族; 且必须**不压过**正文(sub)
      里程碑图标 = body  —— 卡片主视觉(三档里没有图标档, 取相邻的正文档)
      里程碑文案 = hint  —— 流里的通知副文本, 不得压过消息正文
      加载更多   = sub   —— 它是**可点击控件**(要可读性与点击目标), 与正文同档;
                            hint 档是"不抢正文"的说明文字专用档, 给按钮偏小
    """
    from datetime import datetime, timedelta
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QLabel, QPushButton
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES, scaled_px

    base = 19
    try:
        styles.set_base_font_size(base)
        chat.clear_messages()
        chat._add_time_separator(datetime.now() - timedelta(days=1))
        chat._add_milestone_notification({"icon": "🏆", "name": "里程碑", "desc": "测试"})
        chat._add_load_more_button(5)
        # 里程碑卡片自带一个 80ms 的滚动定时器; 让它当着活控件跑完, 免得
        # 留在测试之后对着已销毁的视图回调(PyQt 会往 stderr 抛 RuntimeError)
        QTest.qWait(120)

        def _pick(pred, cls=QLabel):
            found = [w for w in chat.findChildren(cls) if pred(w)]
            assert found, "没找到目标控件(选择器随控件改名会让我失去意义)"
            return found[-1]

        sep = _pick(lambda w: w.text().startswith("昨天"))
        icon = _pick(lambda w: w.text() == "🏆")
        caption = _pick(lambda w: w.text().startswith("里程碑 —"))
        more = _pick(lambda w: "加载更早" in w.text(), QPushButton)

        for name, widget, tier in (("分隔线", sep, "hint"),
                                   ("里程碑图标", icon, "body"),
                                   ("里程碑文案", caption, "hint"),
                                   ("加载更多", more, "sub")):
            want = scaled_px(FONT_SIZES[tier], base)
            assert widget.font().pixelSize() == want, (
                f"{name} 不是 px 口径的 {tier} 档: "
                f"pixelSize()={widget.font().pixelSize()} 期望 {want}; "
                f"pointSize()={widget.font().pointSize()}(=pt 口径残留)")
            assert widget.font().family() in styles.MONO_FAMILIES, (
                f"{name} 家族不是等宽表里的: {widget.font().family()!r}")
    finally:
        styles.set_base_font_size(13)


# ══════════════════════════════════════════════════════════
#  时间分隔线: 一条消息最多一条线(P3C-4 用户报的"两条今天 00:30")
# ══════════════════════════════════════════════════════════

def _make_session(pid, plan):
    """按 (role, content, timestamp) 造一个真 ChatSession(只喂渲染, 不落库)"""
    from src.models.chat_message import ChatSession, ChatMessage
    session = ChatSession(id=f"{pid}-sess", title="t", persona_id=pid)
    for role, content, ts in plan:
        session.add_message(ChatMessage(role=role, content=content, timestamp=ts))
    return session


def _separator_texts(view):
    """消息流里所有时间分隔线的文字(按显示顺序)

    只认分隔线那条 QLabel 的形态: "今天/昨天/N天前 HH:MM" 或 "YYYY-MM-DD HH:MM"
    —— 气泡下方的时间戳是裸 "HH:MM"、加载更多按钮是 "↑ 加载更早的…", 都不会命中。
    """
    from PyQt6.QtWidgets import QLabel
    out = []
    for i in range(view.msg_layout.count()):
        item = view.msg_layout.itemAt(i)
        w = item.widget() if item else None
        if w is None:
            continue
        for lab in w.findChildren(QLabel):
            t = lab.text() or ""
            if t.startswith(("今天", "昨天", "天前")):
                out.append(t)
                break
            if len(t) >= 16 and t[:4].isdigit() and t[4] == "-":
                out.append(t)
                break
    return out


def _message_rows(view):
    """消息行(带头像的那些 widget), 按显示顺序 —— 分隔线/里程碑/按钮都不带头像"""
    from src.gui.chat_widgets import AvatarLabel
    rows = []
    for i in range(view.msg_layout.count()):
        item = view.msg_layout.itemAt(i)
        w = item.widget() if item else None
        if w is not None and w.findChildren(AvatarLabel):
            rows.append(w)
    return rows


def test_no_message_gets_two_time_separators(chat, qapp):
    """同一条消息不得画出**两条**分隔线 —— 用户报的"两条一模一样的「今天 00:30」"

    复现序列(**单次 load, 全新视图即可** —— 不用 clear、不用切角色、不用重启):

        消息 1: 昨天 22:30  (user)
        消息 2: 今天 01:30  (assistant)          ← 跨零点

    实测(修前): 画出 **3 条** —— '昨天 22:30' / '今天 01:30' / '今天 01:30'。
    第 2、3 条逐字相同且相邻, 正是用户截图里的形态。（另一条**修前**的复现路径是
    换会话: A 的末条 20 分钟前、B 的首条 1 分钟前 → B 的首条也画出两条, 成因相同。）

    成因: 分隔线有**两个调用方**, 而两个条件可以指着**同一条消息**同时成立 ——
      · load_messages() 按"日期变了"插一条(last_date 从 None 起, 所以新日期的首条
        必插);
      · _render_message() 再按"距上一条时间标记 >5 分钟"插一条(基数是 `_last_sep_time`
        —— 修前它只由 _render_message 写, clear_messages() 从不重置, 于是换会话后
        量的是**上一个会话**的标记)。
    修法: ① `_add_time_separator` 自己回写 `_last_sep_time`(分隔线是"最后一条时间
    标记"的唯一写入者) → 同一条消息第二次调用时量到的间距是 0; ② clear_messages()
    清零三个流游标。

    变异(两条都实测过, 如实记): 删掉 ① 的回写 → 本用例红(读数 3 条, 其中
    '今天 10:47' 出现两次); **只删 ② 时本用例仍绿** —— 换会话那条路径同样被 ①
    覆盖了(实测: 场景"会话A→clear→会话B"下只删 ② 仍只出 1 条)。② 的变异由下面
    test_clear_messages_drops_the_stream_cursors 吃(它红在"连续消息分组"那一半)。
    **>5 分钟的语义必须保住**: 断言里的第 3 条消息(距上一条标记 29 分钟)仍要出新线。
    """
    from datetime import datetime as _dt, timedelta
    chat.clear_messages()
    now = _dt.now().replace(second=0, microsecond=0)
    # 两个时刻**刻意错开分钟**: m1 与 m2 差 24h20m(必然跨日期), 三条线的文字两两
    # 不同 —— 这样"逐字相同"那条断言才不会与"条数"那条一起押在同一个读数上。
    m1 = now - timedelta(days=1, minutes=20)
    m2 = now - timedelta(minutes=30)
    chat.chat_manager.current_session = _make_session(
        "银狼", [("user", "昨晚最后一句", m1), ("assistant", "凌晨第一句", m2)])
    chat._messages_loaded = False
    chat.load_messages()

    seps = _separator_texts(chat)
    assert len(seps) == 2, (
        f"跨零点的两条消息画出了 {len(seps)} 条分隔线(应为 2): {seps}")
    for a, b in zip(seps, seps[1:]):
        assert a != b, f"出现了两条逐字相同的相邻分隔线: {seps}"

    # ── >5 分钟的语义还在: 第三条消息距上一条时间标记 29 分钟 → 必须出新线 ──
    chat._add_message("user", "半个多小时后", now - timedelta(minutes=1))
    seps = _separator_texts(chat)
    assert len(seps) == 3, f"间隔 >5 分钟的消息没有出新分隔线: {seps}"
    for a, b in zip(seps, seps[1:]):
        assert a != b, f"出现了两条逐字相同的相邻分隔线: {seps}"


def test_clear_messages_drops_the_stream_cursors(chat, qapp):
    """clear_messages() 必须清掉三个"上一条"游标 —— 空流没有"上一条"

    它们是 `_last_sep_time` / `_last_msg_time` / `_last_msg_role`, 描述的都是"**已经
    画在屏上的**最后一条消息"; clear_messages() 把屏清空了, 却一直留着它们 → 下一次
    load_messages() 拿**上一个会话**的游标去量新会话的第一条。上面那条用例吃的是
    分隔线那一半, 这里吃的是**连续消息分组**那一半(重复分隔线只是症状之一)。

    序列: 会话 A 的末条是 assistant(30 秒前) → clear_messages()(切主题/切角色/建分支
    都走它) → 会话 B 的**首条**也是 assistant(10 秒前, 与 A 的末条相距 20 秒 < 120 秒)。
    修前: B 的首条被判成"连续消息"—— 头像被吞掉、行距从「独立条」压到「连续条」(它接的
    是**上一个会话**的末条, 因果完全是错的)。修后: 它是新流的第一条, 头像在位、行距是
    独立条那档。

    ⚠️ v3 起行距的**数值**是 `_render_message` 里的 `vm = 2 if is_continuation else 6`
    —— v2 的 5/1 已作废。本用例不再钉死数字, 改断**语义**: 新会话首条的行距必须
    大于同屏连续消息的行距(两个真实值当场比)。这样以后再调间距不会假红, 而"首条被
    误判成连续条"这件事仍然必红 —— 那正是本用例要守的东西。

    变异: 删掉 clear_messages() 里的清零 → 本用例红(首条行距 == 连续条行距 / 头像 hidden)。
    """
    from datetime import datetime as _dt, timedelta
    from src.gui.chat_widgets import AvatarLabel

    now = _dt.now()
    chat.chat_manager.current_session = _make_session(
        "银狼", [("assistant", "上一个会话的末条", now - timedelta(seconds=30))])
    chat._messages_loaded = False
    chat.clear_messages()
    chat.load_messages()

    chat.chat_manager.current_session = _make_session(
        "流萤", [("assistant", "新会话的首条", now - timedelta(seconds=10))])
    chat._messages_loaded = False
    chat.clear_messages()
    chat.load_messages()

    rows = _message_rows(chat)
    assert rows, "没渲染出消息行(选择器随控件改名会让我失去意义)"
    row = rows[0]
    assert row.findChildren(AvatarLabel)[0].isHidden() is False, (
        "新会话的首条被判成了连续消息 —— 头像被吞(它接的是上一个会话的末条)")

    # 参照系: 同屏再补一条 assistant —— 它才是**真的**连续消息, 取它的行距当基准。
    chat._add_message("assistant", "同一会话的第二条", "流萤")
    chat.grab()
    rows = _message_rows(chat)
    assert len(rows) >= 2, f"没渲染出连续消息行(实际 {len(rows)})"
    first_vm = row.layout().contentsMargins().top()
    cont_vm = rows[-1].layout().contentsMargins().top()
    assert first_vm > cont_vm, (
        f"新会话的首条用了连续消息的行距: 首条 {first_vm}px / 连续条 {cont_vm}px "
        f"—— 首条必须比连续条松(v3: vm = 2 if is_continuation else 6)")
    chat.chat_manager.current_session = None


def test_avatar_glyph_uses_px_exit(qapp):
    """头像字形(QPainter 自绘)也必须走 px 出口 —— 且设计值 = 头像尺寸的四分之一

    P3C-2c: 原先 `p.setFont(sans_font(r // 2))` 是 pt 口径(本机 120 DPI 下 8pt
    按 120/72 换算 ≈13.3px, 而设计意图是 8px, 大了 1.67 倍)。它不在控件字体上、
    也不在 QSS 里 —— 只能从 paintEvent 里断言: 挂钩 chat_widgets.px_font 看它被
    怎么调。(字形画不出来 —— 离屏平台没有字体, 所以断的是**调用口径**而非墨迹。)
    """
    from PyQt6.QtGui import QColor
    from src.gui import chat_widgets, styles
    from src.gui.chat_widgets import AvatarLabel
    from src.gui.design_tokens import scaled_px

    seen = []
    real = styles.px_font
    try:
        chat_widgets.px_font = lambda design_px: (seen.append(design_px),
                                                  real(design_px))[1]
        av = AvatarLabel("你", QColor("#6f7bff").name(), 34)   # 与 chat_view 同尺寸
        av.grab()          # 触发 paintEvent
    finally:
        chat_widgets.px_font = real
        # 类级共享定时器/实例表必须显式停掉(照 chat fixture 的口径:
        # 遗留定时器会扰乱后续测试文件, P3B 实测过 segfault)
        AvatarLabel._instances.clear()
        if AvatarLabel._shared_timer is not None:
            AvatarLabel._shared_timer.stop()
            AvatarLabel._shared_timer = None

    assert seen, "头像字形没走 px 出口(改回 sans_font 就会这样)"
    assert seen[-1] == 34 // 2 // 2, (
        f"头像字形的设计值不再是「尺寸的四分之一」: {seen[-1]} —— "
        f"调用点改了口径就该同步更新本断言")

    for base in (12, 19):
        styles.set_base_font_size(base)
        try:
            assert styles.px_font(8).pixelSize() == scaled_px(8, base)
        finally:
            styles.set_base_font_size(13)


# ══════════════════════════════════════════════════════════
#  P6-G1: 全仓只有**一把尺子** —— pt 口径字号在这个仓里不存在
# ══════════════════════════════════════════════════════════
#
# 判据走**关类不关档**。这个病叫"把字号钉成点值", 那三个函数只是它在本仓碰巧
# 长成的**一个长相**。同一个病的别的长相:
#   · `QFont("Consolas", 9)`  ← QFont 的构造签名里第二参就是 pt, 收到 2 个位置参
#                               就是点值口径(scripts/ 里那三处原先是这个形状)
#   · `f.setPointSize(12)`    ← 同一口径的另一个入口
# 只扫那三个名字**不够**: 谁新写一句 `QFont("微软雅黑", 12)` 都能门禁全绿地把病
# 种回去。P6 之前那 36 处也不叫别的名字 —— 它们是**扫描面没划到**(旧门禁
# `_PT_SCAN_FILES` 只列三个文件, 而那三个文件里一处 pt 都没有)。
#
# 所以: 扫描面 = **全树每个 .py**(src + scripts + tests), 判据走 AST 不扫字符串。
# 注释里提一句 `mono_font` 不该变红 —— 本仓的房屋风格就是爱在注记里留旧代码名
# (旧门禁那句 `any(e + "(" in line ...)` 就被这个骗过: `"mono_font(" in
# `"px_mono_font("` 为 True ⇒ 迁移完它还绿着声称一个不存在的缺口)。
#
# 没有豁免表: pt 在这个仓里**没有任何合法用途**。将来谁真需要(比如出打印稿),
# 那时再带着理由和门禁来加 —— 现在留一张空表就是留一个死机制, 而空表还会让
# "下一处 pt 该不该豁免"变成一道每次都要重新答的主观题。

# 三个 pt 出口已在 P6 删除。列在这里是**墓碑**: 它们必须继续不存在。
_DEAD_PT_EXITS = ("mono_font", "sans_font", "_try_mono_font")

# 点值口径的构造/方法形态(判据的**类**)
_PT_CONSTRUCTOR = "QFont"
_PT_METHODS = ("setPointSize", "setPointSizeF")

# px 口径的全部出口。名字进这张表 = "这是下发字号的正规路子"。
_PX_EXITS = ("px_font", "px_mono_font", "chat_font_px", "apply_px_font",
             "px_font_of", "refresh_px_fonts")

_SCAN_ROOTS = ("src", "scripts", "tests")

# 两向检查的"非空"那一向。全树扫描下**不能**再要求"每个被扫文件都含出口调用" ——
# 那会把 ~70 个零字体文件(src/core/api_client.py 之类)全打红。收成具名清单:
# 迁移落地的六个文件 + 三处 QPainter 字体, 每个**至少**含一处 px 出口调用。
# 它挡的是"某次改动把迁移整段悄悄回退"或"选择器坏了、扫不到东西却全绿"。
_FONT_BEARING = (
    "src/gui/main_window.py", "src/gui/settings_panel.py",
    "src/gui/ui_enhancements.py", "src/gui/wechat_controller.py",
    "src/gui/history_panel.py", "src/gui/sw_decor.py",
    "src/gui/radial_menu.py",
    "scripts/preview_chat.py", "scripts/probe_bar_surface.py",
)


def _read_ast(rel):
    """读一个仓内文件的源码与 AST。utf-8-sig: main.py 带 BOM。"""
    import ast      # 本模块只在 P6-G1 这一处用 ast, 不为此改文件头的 import 区
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, rel), encoding="utf-8-sig") as fh:
        src = fh.read()
    return src, ast.parse(src)


def test_no_point_sized_fonts_anywhere():
    """P6-G1(全树): 这个仓里不许再有 pt 口径的字号

    三件事一起断:
      ① 三个 pt 出口的名字**没有被重新定义**(墓碑);
      ② 全树没有 `QFont(...)` 收 2+ 位置参、也没有 `setPointSize*` —— 这是**类**;
      ③ 迁移落地的那些文件**仍然**在调 px 出口 —— 防整段悄悄回退。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    files = []
    for r in _SCAN_ROOTS:
        for dirpath, _dirs, names in os.walk(os.path.join(root, r)):
            for fn in names:
                if fn.endswith(".py"):
                    files.append(
                        os.path.relpath(os.path.join(dirpath, fn), root)
                        .replace("\\", "/"))
    files.sort()
    assert len(files) > 40, (
        f"只扫到 {len(files)} 个文件 —— 扫描面塌了(路径错了/选择器坏了), "
        f"这种状态下的全绿是假绿")

    redefined, pt_sites, px_calls = [], [], {}
    for rel in files:
        src, tree = _read_ast(rel)
        lines = src.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and node.name in _DEAD_PT_EXITS:
                redefined.append(f"{rel}:{node.lineno} def {node.name}")
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            here = lines[node.lineno - 1].strip()[:64]
            if name == _PT_CONSTRUCTOR and len(node.args) >= 2:
                pt_sites.append(
                    f"{rel}:{node.lineno} QFont() 收了 {len(node.args)} 个位置参 "
                    f"(第二参是 pt 口径): {here}")
            elif name in _PT_METHODS:
                pt_sites.append(f"{rel}:{node.lineno} {name}(): {here}")
            elif name in _PX_EXITS:
                px_calls[rel] = px_calls.get(rel, 0) + 1

    assert not redefined, (
        f"这三个 pt 出口已在 P6 删除, 不许重新定义 —— 它们收的是**点值**, 而全仓的"
        f"尺子只有一把(apply_px_font / px_font / px_mono_font): {redefined}")
    assert not pt_sites, (
        f"这些地方还在把字号钉成**点值**(pt)。本机 logicalDotsPerInch=120 ⇒ pt 会被 "
        f"×120/72 换算, 与 QSS 的 px 同屏并排差 67%(见 memory/qt-font-pt-vs-px-dpi); "
        f"请改走 apply_px_font / px_font / px_mono_font: {pt_sites}")
    empty = [f for f in _FONT_BEARING if not px_calls.get(f)]
    assert not empty, (
        f"这些文件里一处 px 字号出口调用都没有了 —— 迁移被整段回退, 或者选择器坏了"
        f"(全绿是假绿): {empty}")


# ══════════════════════════════════════════════════════════
#  P6: 字号收口 —— 设置里那格字号必须到达**全界面**
# ══════════════════════════════════════════════════════════

# v3(2026-11-02): 字号从「控件自己登记」搬进了**契约 QSS** —— 这批控件的字号由
# `theme_v3.build_qss()` 下发, 代码侧那行 `apply_px_font` 只是历史遗留。QSS 是
# **确定性的赢家**(见下面 G4 那条的说明), 所以对它们唯一的正确期望是: **契约值**
# 跟着 base 现算, 且档位就是这里写的那个(v3 的设计决定, 改档位要连本表一起改)。
# 表外的名字一旦被契约写到字号 ⇒ G4 红(新控件被契约单方面钉死而代码侧无感知)。
_CONTRACT_FONT_TIERS = {
    "GlassCallStatus": "sub",      # 通话状态(chip 语汇, 不抢正文)
    "GlassThinkingLabel": "sub",   # 思考中
    "GlassStopBtn": "sub",         # ■ STOP
    "GlassSectionTitle": "sub",    # 设置面板小标题
    "GlassSettingHint": "sub",     # 设置项说明
    "GlassDrawerTitle": "sub",     # 抽屉标题
    "GlassInput": "body",          # 输入框/设置项输入, 与正文同档
    "GlassSwitch": "sub",
    "GlassInputHint": "hint",      # 输入行提示/字数统计
    "GlassIconBtn": "sub",         # 输入行字形键
    "GlassSendBtn": "sub",
    "GlassSecondaryBtn": "sub",   # 新回复提示，复用次级按钮契约
}


def _contract_font_px(sheet, name):
    """从一份契约表里取 **#name** 那条规则的 font-size(选择器可以是逗号列表)

    不能复用 `_rule_font_px`: 它要求 `#name` 后面紧跟 `{`, 而 v3 有
    `#GlassCallStatus,#GlassThinkingLabel {…}` 这种合并选择器。名字按**整词**匹配,
    否则 #GlassInput 会误中 #GlassInputHint。
    """
    pat = re.compile(r"#" + re.escape(name) + r"(?![\w-])")
    for m in re.finditer(r"([^{}]+)\{([^}]*)\}", sheet):
        if not pat.search(m.group(1)):
            continue
        fm = re.search(r"font-size:\s*(\d+)px", m.group(2))
        if fm:
            return int(fm.group(1))
    return None


def _contract_host(widget):
    """找到**下发**这个控件字号的那张契约表的主人(自带表只在本子树内生效)

    返回 None = 上溯找不到 —— 调用方必须当场报错, 否则判据会静默空跑。
    """
    name = widget.objectName()
    if not name:
        return None
    p = widget
    while p is not None:
        sheet = p.styleSheet()
        # 用 _contract_font_px 而不是 `#name {…font-size` 的严格正则: v3 把
        # `#GlassCallStatus` 与 `#GlassThinkingLabel` 写进了**逗号合并选择器**
        # (`#GlassCallStatus,#GlassThinkingLabel { … }`), 严格形态认不出来 ——
        # 那正是本条测试第一版误报"找不到宿主"的原因。
        if sheet and _contract_font_px(sheet, name) is not None:
            return p
        p = p.parentWidget()
    return None


def _assert_follows_base_via_contract(widget, tier: str):
    """字号由契约下发的控件: 拨 base → **宿主重出契约** → 断契约值与档位都对

    为什么不是"拨 base 后直接读控件字体": v3 里那两个数不是一个东西。`set_base_font_size`
    会让登记过的控件当场重发字体(`refresh_px_fonts`), 但 **QSS 只有在宿主重出契约时
    才重算**(生产路径 = `ChatView.refresh_theme()` / `apply_theme()`, 见
    main_window.py:1256-1268)。不重出就读到的是旧 scale 的字符串 —— 那是"契约还没
    重出", 不是"设置没到达"。本助手把生产路径那一步补上, 于是断的是**真行为**。

    ⚠️ 生产路径上"谁负责重出各宿主"这件事 v3 没做全: 设置面板的字号只在
    `SettingsPanel.apply_theme()`(切主题)里重出, 改字号那条链只喊了 chat_view ——
    见 test_font_size_setting_reaches_the_settings_panel(当前 xfail: 真缺陷)。
    """
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES, scaled_px
    from src.gui.glass_decor import apply_glass

    host = _contract_host(widget)
    assert host is not None, (
        f"{widget.objectName()} 上溯找不到下发它字号的契约表 —— 判据会静默空跑"
        f"(契约改名了? 还是它其实没被契约管?)")
    try:
        for base in (19, 10, 24, 13):
            styles.apply_font_size(base)
            apply_glass(host)                  # 宿主重出契约(生产路径那一步)
            want = scaled_px(FONT_SIZES[tier], base)
            got = widget.font().pixelSize()
            assert got == want, (
                f"字号设置 {base} 时{widget.objectName()}(契约 {tier} 档)渲成 {got}px, "
                f"应为 {want}px —— 契约没跟着 base 走, 或档位被改了")
            assert _contract_font_px(host.styleSheet(), widget.objectName()) == want, (
                f"{widget.objectName()} 的契约值不是现算的(写死了?): "
                f"{_contract_font_px(host.styleSheet(), widget.objectName())} != {want}")
    finally:
        styles.apply_font_size(13)


def _assert_follows_base(widget, design_px: int, what: str = "该控件"):
    """拨动 base, 断控件的**实际像素字号**每次都等于 scaled_px(design, base)

    抽成助手是因为 P6 要按同一口径核 36 处 —— 逐处手写迟早漂成两种断法。
    """
    from src.gui import styles
    from src.gui.design_tokens import scaled_px
    try:
        for base in (19, 10, 24, 13):
            styles.apply_font_size(base)
            want = scaled_px(design_px, base)
            got = widget.font().pixelSize()
            assert got == want, (
                f"字号设置 {base} 时{what}渲成 {got}px, 应为 {want}px "
                f"(设计值 {design_px}px) —— 设置没有到达它")
    finally:
        styles.apply_font_size(13)


def test_font_size_setting_reaches_the_titlebar(main_window):
    """**P6 的主判据**: 设置里那格字号必须到达标题栏 —— 迁移前它到不了。

    今天是两条独立的毛病叠在一起:
      · **尺子不同** —— 标题栏走 `mono_font()`(pt), 聊天区走 px 出口; 本机
        logicalDotsPerInch=120 下 1pt 渲成 120/72≈1.667px, 同一个数字差 67%。
      · **烘焙时机** —— `apply_theme()` 排在 `init_ui()` **之后**
        (`main_window.py:124`), 而两条出口的缩放都是**读调用那一刻**的
        `_base_font_size` ⇒ 构造期那批控件全烤死在 scale=1.0 上, 用户设置的 19
        从来没到过它们。

    所以光换尺子不够: `px_font()` **同样是烘焙式**的, 换完只是把"21.7px 纹丝不动"
    变成"13px 纹丝不动" —— 净负。本条断的是**行为**(拨动 base, 实际字体跟不跟),
    不是"有没有用某个出口": 本仓 ⑯ 的教训 —— 断取值来源、不断当前值, 一个恰好
    相等的硬写能骗过任何值比对。
    """
    from PyQt6.QtWidgets import QLabel

    # v3(2026-11-01): #titleBarLogo 从 QLabel("◆") 换成自绘的 BrandMark ——
    # 图形没有字号可言。字号这条改钉在**同一行的词标**上（#titleBarTitle），
    # 判据强度不变：它仍然必须是 px 尺子、仍然必须跟着 base 走。
    logo = main_window.findChild(QLabel, "titleBarLogo")
    assert logo is None, (
        "标题栏 logo 又变回 QLabel 了 —— 请把本门禁改回盯它；"
        "自绘标记不参与字号，继续钉在 #titleBarTitle 上")
    title = main_window.findChild(QLabel, "titleBarTitle")
    assert title is not None, \
        "标题栏里找不到 #titleBarTitle —— 结构变了, 本门禁会静默变空跑, 请同步"
    # 前置: 它必须已经在 **px 尺子**上。pt 口径的 QFont(pointSize=13) 读
    # pixelSize() 得 -1 —— 这正是"两条尺子"在字体对象上的可见形态。
    assert title.font().pixelSize() > 0, (
        f"标题栏词标的字体没有像素字号(pixelSize={title.font().pixelSize()}, "
        f"pointSize={title.font().pointSize()}) —— 它还在 pt 尺子上")
    _assert_follows_base(title, 12, "标题栏词标")


def _registered_px_widgets(root):
    """树里所有带 `_pxFontDesign` 的控件(登记式下发的全部成员)"""
    from PyQt6.QtWidgets import QWidget
    from src.gui.styles import _PX_FONT_DESIGN
    return [w for w in root.findChildren(QWidget) if w.property(_PX_FONT_DESIGN)]


def test_every_registered_px_font_follows_the_setting(main_window):
    """P6-G3(关类不关档): 树里**每一个**登记过的控件都跟着字号设置走

    这条是 G2 的**泛化** —— G2 只钉标题栏 logo(证明机制通了), G3 遍历全树,
    将来新写的控件只要走 apply_px_font 就**自动**被盖住, 不必回来加用例。

    ⚠️ 只有"遍历已登记的"是不够的 —— 那是**自选择**: 只量化已登记的控件, 结构上
    看不见"从没登记过"的控件, 而那正是本阶段要修的缺陷本身(烘焙式: 字号钉在
    构造那一刻)。所以还有 `test_no_font_pinned_widget_outside_the_registry`
    那一向。
    """
    from src.gui.design_tokens import scaled_px
    from src.gui.styles import _PX_FONT_DESIGN, _PX_FONT_KIND

    reg = _registered_px_widgets(main_window)
    assert len(reg) >= 30, (
        f"主窗里只找到 {len(reg)} 个登记过的控件 —— 迁移被回退, 或属性名改了")

    # v3 纪要: 这批控件**同时**被登记(代码侧)与契约(QSS)写字号 ⇒ 登记值被压死。
    # 它们是本仓"一个属性一个写入者"那条规矩的现存违反者(已记入报告), 但在 v3 里
    # 真的说话的是契约 —— 所以这里按契约口径核: 值跟着 base 现算、档位是设计的那个。
    # 覆盖面哨: 若它们忽然都不见了(改名/被删), 上面那句会静默变成"只核了登记件"。
    _must_be_double_written = {"GlassCallStatus", "GlassThinkingLabel",
                               "GlassStopBtn", "GlassSectionTitle"}
    covered = {w.objectName() for w in reg if w.objectName() in _CONTRACT_FONT_TIERS}
    assert _must_be_double_written <= covered, (
        f"这些「登记 + 契约双写」的控件不在树里了: "
        f"{sorted(_must_be_double_written - covered)} —— 覆盖会静默缩小; "
        f"若有意改了驱动方式, 同步 _CONTRACT_FONT_TIERS")

    for w in reg:
        design = w.property(_PX_FONT_DESIGN)
        kind = w.property(_PX_FONT_KIND)
        name = w.objectName()
        if name in _CONTRACT_FONT_TIERS:
            _assert_follows_base_via_contract(w, _CONTRACT_FONT_TIERS[name])
            continue
        assert kind in ("sans", "mono", "mono_legacy", "brand"), (  # v2: brand=Rajdhani 品牌字
            f"{name or type(w).__name__} 的 kind={kind!r} 不在已知表里 —— "
            f"refresh 会静默跳过它(字体定格在构造那一刻)")
        _assert_follows_base(
            w, int(design), f"{name or type(w).__name__} ({kind})")


@pytest.mark.xfail(strict=True, reason=(
    "v3 真缺陷(已记入报告): 字号从控件搬进契约 QSS 后, 只有 ChatView.refresh_theme() "
    "会重出契约; 设置面板的字号只在 SettingsPanel.apply_theme()(切主题)里重出, "
    "而 main_window 的 ui.font_size 那条链(1256-1268)只喊了 chat_view —— "
    "于是设置面板里 #GlassSectionTitle / #GlassSettingHint / #GlassSwitch 的字号"
    "不跟字号设置。修好后本用例会 XPASS ⇒ 删掉这个 xfail 标记。"))
def test_font_size_setting_reaches_the_settings_panel(main_window):
    """**生产路径**下: 改字号设置必须到达设置面板里的契约件(当前是 v3 缺陷)

    与上一条的区别: 上一条用 `apply_glass(host)` 手工重出契约来核"值算得对", 这一条
    走**用户真实走的那条链**(`apply_font_size` + `chat_view.refresh_theme()`, 即
    main_window.py:1256-1268), 专门盯"谁负责重出各宿主"这一环。
    """
    from PyQt6.QtWidgets import QLabel
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES, scaled_px

    title = main_window.findChild(QLabel, "GlassSectionTitle")
    assert title is not None, "设置面板里找不到 #GlassSectionTitle —— 判据会静默空跑"
    try:
        for base in (19, 24, 13):
            styles.apply_font_size(base)
            main_window.chat_view.refresh_theme()      # 生产路径里唯一被喊的那一句
            want = scaled_px(FONT_SIZES["sub"], base)
            got = title.font().pixelSize()
            assert got == want, (
                f"字号设置 {base} 时设置面板小标题渲成 {got}px, 应为 {want}px —— "
                f"改字号那条链没有重出设置面板的契约")
    finally:
        styles.apply_font_size(13)
        main_window.chat_view.refresh_theme()


# 已在 **px 尺子**上、但**故意**不登记字号的控件。每一条都要写明理由 ——
# 这张表是"我知道它没走登记式下发"的**具名**清单, 不是"它不跟随字号设置"的豁免:
# 往这里加一条 = 承认它由别的写入者驱动, 必须能说出是谁、以及为什么那样是对的。
_PX_UNREGISTERED_TYPES_OK = {
    # 按**类型名**豁免(而不是 objectName): 这类控件的 objectName 是空串,
    # 名字这条路走不通。
    # QMenu: 字号由 `theme_v3.MENU_QSS` 的 `%(menu_font_px)d` 独占下发, 值来自
    # `styles.get_menu_style()` 里现算的 `chat_font_px(sub)` —— 跟随用户设置。
    # (2026-11-02 前这里是字面 `13px`, 属真缺陷; 改现算后仍是单写入者, 但写入者
    #  从"钉死的字面量"换成了"模板占位符", 所以豁免保留、理由改写。)
    "QMenu": "MENU_QSS 的 %(menu_font_px)d 现算下发(styles.get_menu_style)",
}


_PX_UNREGISTERED_OK = (
    # 这批由**契约 QSS** 驱动: `theme_v3.build_qss()` 对每个名字各有一条
    # `font-size: {body|sub|hint}_px`, 那三个值是 `scaled_px(令牌, base)` **现算**的,
    # 由宿主重出契约时跟着变(档位表见 _CONTRACT_FONT_TIERS, 逐条门禁见
    # test_every_registered_px_font_follows_the_setting 的契约分支)。
    # 它们**不能**登记: 登记了 refresh 会 setFont, 而 QSS 会在 polish 时按"就近级联
    # 覆盖"再压回去 —— 两个写入者抢同一个属性, QSS 是确定性赢家。单写入者才对。
    ("GlassInputHint", "契约 #GlassInputHint 的 font-size 下发(hint_px 现算)"),
    ("GlassIconBtn", "契约 #GlassIconBtn 的 font-size 下发(sub_px 现算)"),
    ("GlassSendBtn", "契约 #GlassSendBtn 的 font-size 下发(sub_px 现算)"),
    ("GlassSecondaryBtn", "契约 #GlassSecondaryBtn 的 font-size 下发(sub_px 现算)"),
    ("GlassInput", "契约 #GlassInput 的 font-size 下发(body_px 现算)"),
    ("GlassSwitch", "契约 #GlassSwitch 的 font-size 下发(sub_px 现算)"),
    ("GlassSectionTitle", "契约 #GlassSectionTitle 的 font-size 下发(sub_px 现算)"),
    ("GlassSettingHint", "契约 #GlassSettingHint 的 font-size 下发(sub_px 现算)"),
    ("GlassDrawerTitle", "契约 #GlassDrawerTitle 的 font-size 下发(sub_px 现算)"),
)


def test_no_font_pinned_widget_outside_the_registry(main_window):
    """P6-G3 的**覆盖方向**: 没有"字号被钉死"的控件逃在登记之外

    反向查: 树里凡是 `font().pixelSize() > 0` 的控件(= 已经在 px 尺子上, 字号是
    个死数), 要么带 `_pxFontDesign`(⇒ 会被 refresh 重发), 要么在
    `_PX_UNREGISTERED_OK` 里具名登记。

    ⚠️ 为什么必须有这一向: 前一条是**自选择**的 —— 它只遍历已登记的控件, 结构上
    看不见"从没登记过"的那些。而"忘了登记"恰恰是缺陷本身, 不是它的例外。
    同 `test_chat_glass` 里那条两向检查: 检查集静默缩小 = 门禁静默失效。

    ⚠️ 判据是 `pixelSize() > 0` 而不是"有没有调过 setFont": 前者是**可观测状态**
    (QSS polish 覆写出来的也算), 后者是"源码里长什么样" —— 本仓的规矩是断行为。

    ⚠️ v3(2026-11-02): Qt 自己给**契约件的内部子控件**起的名字
    (`qt_scrollarea_*` / `qt_spinbox_lineedit`) 或干脆没有名字(`QComboBox` 内部那个
    QFrame)也在 `pixelSize>0` 名单里。它们的字号是**契约继承**来的, 不存在"被我们
    钉死"这回事 —— 按「宿主是不是契约件」放行, 而不是把 `QFrame` 这种类型名写进
    白名单(那会连将来任何一个无名 QFrame 一起放过)。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.styles import _PX_FONT_DESIGN

    allowed = {name for name, _why in _PX_UNREGISTERED_OK}
    stray = []
    for w in main_window.findChildren(QWidget):
        if w.property(_PX_FONT_DESIGN):
            continue
        if w.font().pixelSize() <= 0:
            continue        # 还在 pt 尺子上/没设过字号 ⇒ 属于 G1 的辖区
        name = w.objectName()
        if name and name in allowed:
            continue
        if type(w).__name__ in _PX_UNREGISTERED_TYPES_OK:
            continue
        # 契约件的 Qt 内部子控件: 字号由宿主契约继承下发(name 为空或 qt_ 前缀)
        if not name or name.startswith("qt_"):
            host = w.parentWidget()
            if host is not None and host.objectName() in allowed:
                continue
        stray.append(f"{type(w).__name__}#{name or type(w).__name__}"
                     f"(pixelSize={w.font().pixelSize()})")
    assert not stray, (
        f"这些控件的字号被钉死在构造那一刻, 改设置到不了它们 —— 请改走 "
        f"apply_px_font(w, 设计值px, kind), 或(若确实不是本机制管的)在 "
        f"_PX_UNREGISTERED_OK 里具名写明**谁在驱动它**、以及为什么那样是对的: "
        f"{sorted(set(stray))}")

    # 僵尸自检(反向): QMenu 那条豁免已经随 MENU_QSS 改成现算而下线。
    # 现在要求"字面 px 全仓归零" —— 谁把字面量加回来, 下面这条立刻红。
    import os as _os
    _gui = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                         "src", "gui")
    assert not _literal_px_font_sites(_gui), (
        "src/gui 里又出现了字面 font-size: Npx —— 字号必须走 apply_px_font 登记式"
        f"或契约 QSS 的现算值: {_literal_px_font_sites(_gui)}")


# 「字号由契约下发」的那批控件名 —— **直接从 _PX_UNREGISTERED_OK 派生**, 不另抄一份:
# 那张表的语义就是"字号归契约 QSS 独占下发的那些控件", 也就正好是"不许再有第二个
# 写入者"的那批。抄两份必然漂移(往豁免表加一条却忘了加到这里 = 新控件逃出本判据)。
_CONTRACT_FONT_SIZED = tuple(name for name, _why in _PX_UNREGISTERED_OK)


def _attr_path(node):
    """把 `a.b.c` / `self.x` / `btn` 还原成点号路径串; 别的形态(下标/调用结果…)返回 None"""
    import ast      # 本文件用 ast 的地方一律就地 import(见 P6-G1), 不为此改文件头
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def _baked_size_sites(src, rel):
    """扫一段源码: 有没有在「字号由契约下发」的控件上, **再** setFont 一个带像素值的
    字体。返回 "文件:行 …" 列表(空 = 没找到)。

    判据为什么落在**源码**上、而不是像 G3 那样读 pixelSize 看行为: 这一处的两个写入者
    里 QSS 那个在 polish 时**必然赢**。2026-09-15 实测 —— 把 chat_view.py 那四处
    `setFont(px_mono_font(档))` 整个降成只给家族的 `px_family_font("mono")`(像素值
    一点不给), 本文件的 family 门禁与 G3 **都仍然全绿** ⇒ 那个像素值是**死写入**,
    **运行时不可观测**。不可观测的缺陷只能从源码判 —— 同
    `test_no_point_sized_fonts_anywhere`(那条也是源码级)与 `test_no_dead_imports`。

    只认「同一个**最外层函数**里先把这个路径认领成契约件、再 setFont 同一路径」这一
    形态: 三处 `self.xxx` 与 `_make_tool_key` 里的局部 `btn`(调用方拿它当四个工具键)
    都是。⚠️ 已知的**盲区**与**假红**逐条列在下面(D4, 规格审查 2026-09-16) —— 都是
    对着这段代码读出来的形态, 不是猜测; 新增 call site 时按这个清单扩:

      · 盲区 **认领与 setFont 分处两个函数**: `claimed` 是**按最外层函数**收的 ⇒
        `__init__` 里 `setObjectName`、另一个方法里 `setFont`, 两边互相看不见, 静默
        放过。(本仓现有四处都在同一函数里, 所以今天没露出来。)
      · 盲区 **setFont 藏在 helper 里**: `self._apply(w)`、或"调用方拿到返回值再
        setFont" —— 真正被 setFont 的那个路径出现在**别的**函数里, 本函数只见到一个
        普通调用。
      · 盲区 **别名**: `w = self.btn` 之后 `w.setFont(...)` —— 认领的是 `self.btn`,
        报出来的路径是 `w`, 对不上(`_attr_path` 只做**语法**路径, 不做数据流 —— 见它
        自己的 docstring: 下标/调用结果一律返回 None)。
      · **假红**: 白名单只认**字面量** `px_family_font(...)`(比的是 `ast.Call` 的
        函数名) ⇒ `setFont(self._mono_family())`、`setFont(_FAMILY_MONO)` 这类
        **包了一层**的写法会被误报(参数不是 Call 时 `argname` 是 None, 一律当"非家族"
        处理)。同"断取值来源不要断字面量形式"那条教训: 明明只给了家族却报红时, 先看
        是不是被包了一层。
    """
    import ast
    tree = ast.parse(src)
    lines = src.splitlines()
    parents = {}
    for node in ast.walk(tree):
        for ch in ast.iter_child_nodes(node):
            parents[ch] = node

    hits = []
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        # 只处理最外层函数: ast.walk 会把嵌套函数也走一遍, 重复扫 = 重复报
        p = parents.get(scope)
        while p is not None and not isinstance(p, ast.FunctionDef):
            p = parents.get(p)
        if isinstance(p, ast.FunctionDef):
            continue

        claimed = set()
        for node in ast.walk(scope):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if not (isinstance(fn, ast.Attribute) and fn.attr == "setObjectName"
                    and node.args and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value in _CONTRACT_FONT_SIZED):
                continue
            path = _attr_path(fn.value)
            if path:
                claimed.add(path)
        if not claimed:
            continue

        for node in ast.walk(scope):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            if not (isinstance(fn, ast.Attribute) and fn.attr == "setFont"):
                continue
            target = _attr_path(fn.value)
            if target not in claimed:
                continue
            arg = node.args[0] if node.args else None
            inner = getattr(arg, "func", None)
            argname = getattr(inner, "id", None) or getattr(inner, "attr", None)
            if argname == "px_family_font":
                continue        # 只给家族 —— 唯一对的那个写入者
            hits.append(f"{rel}:{node.lineno} {target}.setFont({argname or '?'})"
                        f" —— {lines[node.lineno - 1].strip()[:64]}")
    return hits


def test_contract_font_sized_widgets_only_get_a_family():
    """P6-G4: 「字号由契约下发」的控件上, 不许再有**第二个**字号写入者

    `_PX_UNREGISTERED_OK` 那三条(`#GlassIconBtn` / `#GlassSendBtn` /
    `#GlassInputHint`)的字号归契约 QSS **独占**; 代码这侧 setFont 只许给**家族**
    (QSS 管不到家族 —— 详见 chat_view.py 输入区那段)。历史形态是
    `setFont(px_mono_font(档))`: 看着像在给字号, 实际那像素值**从未生效**
    (polish 时被 QSS 压回去) —— 死写入, 而且是同一属性的第二个写入者。

    ⚠️ 为什么这条只能扫源码: 死写入在运行时**不可观测**(实测写在
    `_baked_size_sites` 的 docstring 里)。判据是**类**: `_CONTRACT_FONT_SIZED`
    从豁免表派生 ⇒ 往那张表加一条, 本判据自动扩面到新控件。

    变异: 把四处任一处改回 `px_mono_font(...)` → 必红(见文末区分度自检)。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    files, claims, hits = [], 0, []
    for r in _SCAN_ROOTS:
        for dirpath, _dirs, names in os.walk(os.path.join(root, r)):
            for fn in sorted(n for n in names if n.endswith(".py")):
                rel = os.path.relpath(os.path.join(dirpath, fn), root) \
                    .replace("\\", "/")
                files.append(rel)
                src, tree = _read_ast(rel)
                claims += sum(
                    1 for n in ast.walk(tree)
                    if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "setObjectName" and n.args
                    and isinstance(n.args[0], ast.Constant)
                    and n.args[0].value in _CONTRACT_FONT_SIZED)
                hits += _baked_size_sites(src, rel)

    assert len(files) > 40, (
        f"只扫到 {len(files)} 个文件 —— 扫描面塌了, 这种状态下的全绿是假绿")
    assert claims >= 4, (
        f"全树只认领到 {claims} 个契约件 —— 判据的**输入侧**塌了(名字改过?), "
        f"此时 hits 恒空。期望 ≥4({_CONTRACT_FONT_SIZED} 在 chat_view.py 的四处)")
    assert not hits, (
        f"这些控件认领了「字号由契约下发」, 却又 setFont 了一个**带像素值**的字体 —— "
        f"那个值会被 polish 时的 QSS 压掉(死写入), 且成了第二个写入者。"
        f"请改成 setFont(px_family_font(\"mono\")) 只给家族: {hits}")

    # ── 区分度自检: 判据必须对**人为埋入**的坏例报警, 否则"全绿"可能只是扫空了 ──
    planted = (
        "def f(self):\n"
        "    b = QPushButton('x')\n"
        "    b.setObjectName('GlassIconBtn')\n"
        "    b.setFont(px_mono_font(13))\n"
    )
    assert _baked_size_sites(planted, "<埋入>"), \
        "自检失败: 对埋入的 setFont(px_mono_font) 都没报警 ⇒ 本门禁没有区分度"
    planted_ok = planted.replace("px_mono_font(13)", 'px_family_font("mono")')
    assert not _baked_size_sites(planted_ok, "<埋入>"), \
        "自检失败: 把埋入的坏例修好(只给家族)后仍然报警 ⇒ 本门禁误报"


def _qss_rules(text):
    """把一段 QSS 拆成 (选择器, 声明块) 列表 —— 够本门禁用, 不追求完整 CSS 解析

    先剥注释: 注释**不是样式**, 不该被当成声明扫(本仓付过学费: 几何门禁的正则
    一路吞进注释里一句"…那 20 个像素…" ⇒ 对着注释报假红)。
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    rules = []
    for chunk in text.split("}"):
        sel, sep, decls = chunk.partition("{")
        if sep:
            rules.append((sel.strip(), decls))
    return rules


def _qss_sel_hits(sel, widget):
    """这条**不带 #** 的选择器会不会落到 `widget` 身上(表主人自己, 或它的子孙)

    裸声明(整份表连选择器都没有)对**整棵子树**生效 ⇒ 连主人自己一起匹配, 所以
    sel 为空就是 True。带选择器的只看**主体**: QSS 里 `A B` / `A > B` 都是拿 B 去
    比控件(逗号分开的各算一份), 伪状态(`:hover` / `::handle`)剥掉再比。

    ⚠️ 这是**近似** —— 不解析属性选择器(`[x="y"]`), 也不逐环验后代链, 认的是"主体
    类型名对得上、又落在表主人的作用域里"。偏宽是**故意**的: 抓到的东西性质都一样
    (某个字体属性的第二个写入者), 修法也就那两种。
    """
    if not sel.strip():
        return True
    for part in sel.split(","):
        part = re.sub(r"::?[\w-]+(\([^)]*\))?", "", part)
        toks = [t for t in re.split(r"[\s>+~]+", part.strip())
                if re.match(r"^[A-Za-z][\w]*$", t)]
        if toks and (toks[-1] == "*" or widget.inherits(toks[-1])):
            return True
    return False


def test_qss_never_writes_a_registered_px_font(main_window, monkeypatch):
    """P6-G4(单写入者): 登记过的控件, 字体属性不许再有**第二个**写入者

    契约或内联表里一条 `font-size:` / `font:` / `font-weight:` 只要选中了带
    `_pxFontDesign` 的控件, 就会在 polish 时按"就近级联覆盖"把 refresh 重发的
    字体压回去。⚠️ **"压回去"不是时序问题**(2026-09-15 两处独立实测, 见
    .superpowers/probe_qss_weight.py): QSS 是**确定性**的赢家 —— 它声明过的那个
    属性, 之后 `setFont` 写进去的值会被压回去(连显式 `setFont(px_mono_font(99))`
    都改不动它声明的字重, 而字号 99 生效)。坏处是**结构性的**: 登记值形同虚设,
    且契约哪天撤掉这行就会静默掉到默认。(实测: 输入行那三处
    `setFont(px_mono_font(...))` 在构造后被 QSS 覆盖, 是**死写入**; 它们跟着
    字号走其实是 QSS 的功劳。)

    ⚠️ 为什么 G2/G3 不够: 它们断的是"**当前**这些控件跟不跟"。一条新加的 QSS 规则
    只要算出来的值**恰好等于**登记值, 值比对就分辨不出"是谁写的"(见 P5 ⑯ 的教训:
    竖直 180° 的换算结果与硬写的四个数逐字节相同 ⇒ 值比对断不出"读常量")。
    本条断的是**结构**: 这几个属性在这些控件上根本不许出现。

    ⚠️ `font-weight` 是 2026-09-15 补进面内的(P6 只拦了 `font-size`/`font`)。
    补进面内时它当场抓到两处: `#GlassCallStatus`/`#GlassThinkingLabel`
    (glass_decor.py:291)与 `#GlassStopBtn`(:312)的宿主都登记了字号**却没登记
    字重** —— 同一个 QFont 两个写入者。**实测**(2026-09-15, 见 .superpowers/
    probe_qss_weight.py): 那两条 QSS 本来是**赢家**(refresh 重发登记字体后读回
    仍是 75, 显式 setFont 也压不过它声明的属性) ⇒ "字重被抹掉"那个后果**没有
    复现**, 坏处是结构性的: 登记值形同虚设, 且契约哪天撤掉这行就会静默掉到
    Regular。两处已挪进登记,**观感零变化**(Qt5 把 QSS 的 600 读成 75 = bold;
    700 在 Qt5 里才是 87)。

    ══════════════════════════════════════════════════════════════════════
    ⚠️ **本判据的扫描面到哪儿为止**(F3; 2026-09-16 按**实测**重写 —— 原登记有一半是错的)

    · 原登记写的是"规则匹配只认 id 选择器 ⇒ 另有两种形态落在面外"。**只对了一半**:
      2026-09-16 在真主窗口上跑扩面探针, 把 id 那条放宽之后**命中 0 条** —— 那 4 处
      从来没被这条判据看见过, 漏掉它们的是**另外三条**:
        (a) `owned` 的构造带着 `and w.objectName()` ⇒ 树里 35 个登记控件有 **17 个
            没 objectName**, 整批被排除(那 4 处的宿主一个都没名字);
        (b) 判据扫的是**启动树**, 而 `RadialMenuItem` 是点 ⋯ 才建的 ⇒ 连扫都没扫到;
        (c) `_qss_rules` 对**整段没有花括号**的内联表返回空列表 —— 角色卡那两处正是
            纯裸声明(`color:…;background:transparent;font-weight:700;`)。
    · 三条一起放开(登记控件**按属性**认 / 认自带表里的裸声明与裸类型选择器(连**表
      主人**) / 按需构造的件现造一个再扫), 实测当场报 **8 条**, 是 **5 个**代码站点的
      运行时实例: `NeonBadge` ×2(`QLabel{…600}`)、角色卡 `QLabel` ×4 + 角色头部**角色名**
      (裸声明里的 `font-weight:700`)、`RadialMenuItem` ×1(`QPushButton{…bold}`)。
      ⚠️ 第 5 处是**门禁自己红出来的**(我原先按人工 grep 只数出 4 处): 角色头部那支
      `_header_name` 的字重来自 `styles.PERSONA_HEADER_TEXT` 那张契约表的第三格,
      而宿主登了记却没带 bold —— 人工 grep 只按"文件里出现过 font-weight"找, 这张表
      拼出来的表是**取不到**的。
    · **5 处已修**(2026-09-16): 全挪进登记(`apply_px_font(..., bold=True)`)并删掉
      QSS 那行。观感**逐字节相同** —— 本机实测(superpowers 之外的一次性探针): sans
      解析到 **Noto Sans SC**(SANS_FAMILIES 里唯一盘上真有的; "Microsoft YaHei" 本机
      **没装**)、mono→Cascadia Code、mono_legacy→Consolas, 三者的 styles 都只有
      Regular+Bold ⇒ QSS 的 700(=87)与 `bold`(=75)落到**同一张字面**: 五组对照
      (234/468/352/150/952 像素)差异 0、最大通道差 0; 反控(去掉 bold)差 141~257 像素
      ⇒ 这套测法有区分度。**"87→75 是真变化"这句在值层面成立、在像素层面本机不成立。****
    · ⚠️ 剩下的边界(**门禁仍看不见**, 别读成"现在全仓干净"): (1) 其它**按需构造**的
      组件 —— 得有人记得在本用例里补建(今天补了两件: `RadialMenuItem` 与记忆卡, 后者
      走真实刷新路径)。**这件事不能靠"我列全了"**: 本用例第一次跑变异自检时, 撤回
      `RadialMenuItem` 和记忆卡那两处修法门禁**照样绿** —— 就是因为没补建(见上);
      (2) 选择器是**近似**匹配(只看主体类型名, 不解析属性选择器、不逐环验后代链);
      (3) 契约表挂在**非登记祖先**上、用裸类型选择器选中登记子孙 —— 这条**已被盖住**
      (`who` 是在表主人的子树里找登记控件, 不问主人自己登没登记)。
    · 本段的作用只有一个: 让这类站点不成比例地**静默**结束 —— 登记 ≠ 无罪, 而
      "登记了、另有 QSS 写同一个属性"是**确定性**的形同虚设。
    """
    from PyQt6.QtWidgets import QWidget
    from src.gui.styles import _PX_FONT_DESIGN

    # ── 按需构造的补偿(**必须建在 reg/sheets 之前** —— 变异自检抓出来的两个洞:
    #   不建 ⇒ 对它永远免疫; 建晚了 ⇒ 它自己不算登记控件, 表的作用域里没有受害者)
    #     · `RadialMenuItem` —— 点 ⋯ 才建;
    #     · 记忆卡 `_make_data_card` —— 数据抽屉是**懒建**的(启动树里 0 张卡,
    #       连 `_data_content_layout` 都还不存在) ⇒ 拉**真实**刷新路径把它建出来
    #       (`_build_data_into` + `_refresh_data_panel` 正是抽屉注册的那一对)。
    #   两件都挂在主窗口下 ⇒ 下面一次 findChildren 全收; 都是 hidden, 不进像素。
    from src.gui.radial_menu import RadialMenuItem
    RadialMenuItem("⋮", "记忆", main_window)
    main_window._build_data_into(QWidget(main_window))
    main_window._refresh_data_panel()
    # F3 收尾(2026-09-16): **再两处对话框站点** —— Ctrl+K 的 `ShortcutPanel` 与
    # qr_ready 才建的微信扫码弹窗。两件同样挂在主窗口下 ⇒ 上面那次 findChildren 收
    # 得到, 但**必须建在 reg/sheets 之前**(建晚了它自己不算登记控件, 表的作用域里也
    # 没有受害者 —— F3 第一轮变异自检里 M2/M4 就是这么存活的)。扫码弹窗的 `exec_()`
    # 会挂死离屏会话 ⇒ 沿用本仓既有替身写法(见 test_qr_dialog_uses_tokens_and_
    # qualified_selectors); 两个对话框都不 show ⇒ 不进像素。
    from PyQt6.QtGui import QCloseEvent
    from PyQt6.QtWidgets import QDialog, QMessageBox
    from src.gui.ui_enhancements import ShortcutPanel
    ShortcutPanel(main_window)
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    assert not hasattr(main_window, "_wechat_ctrl")
    # 再把**四个 QMessageBox 确认框**也建出来(删会话 / 新建 / 清空 + 主窗口 `closeEvent` 的退出确认)。
    # 只读复核过: 这四个站点**都不调 apply_px_font**, 字体只由自己的 QSS 下发(`QMessageBox QLabel {
    # font-size: …px }`) ⇒ 今天是**单写入者、无病**。补建的理由是**类** —— F3 的教训是"补建不全 ⇒
    # 判据静默免疫": 将来谁给它们加登记, 这一条必须当场红(见本用例末尾那条自检)。
    # 三个确认框沿用既有用例的手法(exec_ 换空实现); `closeEvent` 得走真方法, 给一个真的
    # QCloseEvent —— 直接调它**关不掉**窗口(关窗走 close()), 替身返回 0 ⇒ clickedButton() 是
    # None ⇒ 走 `else: event.ignore()`。
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    main_window._delete_session("no-such-session", None)
    main_window._confirm_new_session()
    main_window._clear_all_messages()
    main_window.closeEvent(QCloseEvent())

    widgets = [main_window] + main_window.findChildren(QWidget)
    # ⚠️ **补建的自检**(F3 的教训): 上面**任一**件被删掉, 本用例照样绿 —— 变异会
    # **存活**。所以这里断它俩**确实进了扫描树**(顺带把"补建必须在扫描之前"钉死)。
    assert any(w.windowTitle() == "⌨ 快捷键参考" for w in widgets), (
        "快捷键面板不在扫描树里 —— 补建那行被删/被挪到扫描之后了, 本门禁对它静默免疫")
    for _want in ("确认删除", "新建会话", "清空聊天记录", "退出确认"):
        assert any(w.windowTitle() == _want for w in widgets), (
            f"{_want} 确认框不在扫描树里 —— 补建那几行被删/被挪到扫描之后了, "
            "本门禁对它静默免疫")

    # F3(2026-09-16): 登记控件**按属性**认, 不按 objectName —— 旧口径里那个
    # `and w.objectName()` 把树里 17/35 个登记控件整批排除在外(那 4 处的宿主
    # 一个都没名字)。`owned`(名字集合)只留给 id 那条判据用。
    reg = [w for w in widgets if w.property(_PX_FONT_DESIGN)]
    owned = {w.objectName() for w in reg if w.objectName()}
    assert reg, ("树里一个登记控件都没有 —— 本门禁会静默空跑, "
                 "请同步(结构变了? apply_px_font 不再写属性了?)")

    # 表的主人**(F3 起)- 同一份 `font-weight:600` 挂在谁身上后果不同: 自带表的
    # 作用域是"这个控件 + 它的子孙", 不连着主人一起算就判不出"会不会压到登记控件"。
    sheets = [(w, f"{type(w).__name__}#{w.objectName() or '<无名>'}", w.styleSheet())
              for w in widgets if w.styleSheet()]
    assert any("#Glass" in s for _o, _where, s in sheets), (
        "树里一份 #Glass 契约 QSS 都没有 —— 聊天区还没建好, 或契约改名了; "
        "本门禁会静默空跑")
    assert any(not re.search(r"#", sel)
               for _w in widgets if _w.styleSheet()
               for sel, _d in (_qss_rules(_w.styleSheet()) or [("", _w.styleSheet())])), (
        "树里一份**无 id 选择器**的自带样式表都没有 —— F3 那条判据(自带表里的裸声明/"
        "裸类型选择器)会静默空跑")

    # v3(2026-11-02) 口径变迁: 字号从"控件自己登记"搬进了玻璃契约 QSS(`theme_v3.
    # build_qss()` 里 `#GlassSectionTitle { font-size: sub_px }` 这一批)。**契约成为
    # 唯一写入者本身是对的**(这正是本条门禁要的方向); 事故在于那批控件**同时还登记
    # 着**字号 ⇒ 登记值是死写入。所以本条不再"只要 QSS 写字号就红" —— 而是
    # **登记值与契约值不许共存**, 且契约的写法要能被本条认出来、看得住:
    #   ① 玻璃契约表(`#GlassUserBubble` + `#GlassAiBubble` 同表)只写
    #      `_CONTRACT_FONT_TIERS` 里的名字 ⇒ 放行(**且必须至少放行一条**, 否则
    #      说明豁免空转 —— 那意味着有人把契约名改了而这条门禁没跟上);
    #   ② 任何人再给这些控件**登记**字号 ⇒ 由 test_contract_owned_widgets_do_not_
    #      also_register_a_font 当场红(xfail 挂着, 修好后转正)。
    exempt = []

    def _is_glass_contract(text):
        return all(m in text for m in ("#GlassUserBubble", "#GlassAiBubble"))

    def _only_contract_names(sel):
        names = set(re.findall(r"#([A-Za-z_][\w-]*)", sel))
        return bool(names) and names <= set(_CONTRACT_FONT_TIERS)

    def _scan(sheets_, owned_, reg_=(), allow_contract=False):
        """F3 起 `sheets_` 每项是 **(表的主人, 展示名, 正文)** —— 只有正文不够用:
        同一份 `font-weight:600` 挂在 A 身上和挂在 B 身上后果不同(自带表只在本子树
        内生效)。owner=None 表示**植入的假表**: 它没有作用域可言, 只走 id 那条判据。
        `allow_contract=True` 才放行"玻璃契约独占"那一类(见上)。植入自检都用默认值,
        所以豁免**不可能**顺手把判据自身的区分度改坏。
        """
        hits = []
        for owner, where, text in sheets_:
            # `_qss_rules` 对**整段没有花括号**的表返回空列表(角色卡那两处正是纯裸
            # 声明) —— 那种表整份都是裸声明, 直接当成一条来扫。
            for sel, decls in (_qss_rules(text) or [("", text)]):
                m = re.search(r"(?<![-\w])(font|font-size|font-weight|font-family)\s*:",
                              decls)
                if not m:
                    continue
                what = (f"{where} 的 `{sel[:46] or '(裸声明)'}` 下发了 {m.group(1)}: "
                        f"{decls.strip()[:60]}")
                if any("#" + n in sel for n in owned_):
                    if allow_contract and _is_glass_contract(text) and _only_contract_names(sel):
                        exempt.append(f"{where}: {sel.strip()[:60]}")
                        continue
                    hits.append(what)
                    continue
                if owner is None or "#" in sel:
                    continue          # 植入的假表 / id 选择器没选中登记控件
                who = [w for w in reg_
                       if (w is owner or owner.isAncestorOf(w))
                       and _qss_sel_hits(sel, w)]
                if who:
                    hits.append(f"{what} ⇒ 压在 {len(who)} 个登记控件上"
                                f"(如 {type(who[0]).__name__})")
        return hits

    # ── F8(规格审查): 判据自己的**区分度**自检 —— 用 planted 的两条正负控
    # 扩面(font-weight)之后没人验过"它是不是真的在看那个属性名"。上面那两条
    # assert 只保证"树里有东西可扫", 保证不了"扫到了会报"。两条都断才叫有区分度:
    # 正控必须被抓住, 负控(没选中任何登记控件)必须被放行 —— 少了负控, 一个
    # "凡是有 font-weight 就报"的过宽判据照样能过正控。
    _sample = sorted(owned)[0]
    assert _scan([(None, "planted", f"#{_sample} {{ font-weight: 600; }}")], owned), (
        "planted 的 `font-weight` 没被抓住 —— 扫描面又退回 P6 那版(只认 "
        "font-size/font)了, 本用例会**静默空跑**")
    assert not _scan([(None, "planted", "#这个 objectName 树里没有 { font-weight: 600; }")],
                     owned), (
        "planted 的**负控**被抓了 —— 判据过宽(没选中登记控件也报), 会制造假红")

    # F3 新开的那条路(**自带表** + 裸声明/裸类型选择器)也得有区分度: 同一个判据,
    # 四个植入件两正两负 —— 少了负控, 一个"凡是有 font-weight 就报"的过宽判据照样过。
    _host = ([w for w in reg if w.styleSheet()] or reg)[0]
    _base = next(c.__name__ for c in type(_host).__mro__
                 if c.__module__ == "PyQt6.QtWidgets")
    assert _scan([(_host, "planted", "font-weight: 600;")], owned, reg), (
        "planted 的**裸声明**没被抓住 —— F3 那条路(自带表按作用域算)退化了, "
        "角色卡那 5 处会静默漏掉")
    assert _scan([(_host, "planted", f"{_base} {{ font-weight: 600; }}")], owned, reg), (
        "planted 的**裸类型选择器**没被抓住 —— NeonBadge / RadialMenuItem 那 3 处会漏")
    assert not _scan([(None, "planted", "QLabel { font-weight: 600; }")], owned, reg), (
        "planted 的**假表**(没有主人)被抓了 —— 判据过宽: 它该抓的是「这张表会不会压到"
        "登记控件」, 不是「全仓出现过 font-weight」")
    assert not _scan([(QWidget(main_window), "planted", "font-weight: 600;")], owned, reg), (
        "作用域里**没有**登记控件的自带表被抓了 —— 判据过宽(会对着无关控件报假红)")

    # v3 新开的**豁免**那条路也得有区分度 —— 否则一个"凡玻璃契约就放行"的过宽
    # 判据能同时过上面所有自检, 然后把真事故(QSS 压登记控件)一起吞掉。
    _cname = next(n for n in sorted(owned) if n in _CONTRACT_FONT_TIERS)
    _other = next(n for n in sorted(owned) if n not in _CONTRACT_FONT_TIERS)
    _contract_sheet = (f"#GlassUserBubble {{ color: #ffffff; }}\n"
                       f"#GlassAiBubble {{ color: #000000; }}\n"
                       f"#{_cname} {{ font-size: 13px; }}")
    assert not _scan([(None, "planted", _contract_sheet)], owned,
                     allow_contract=True), (
        "玻璃契约独占的**正控**被报了 —— 放行那条路断了, 25 条老命中会全回来")
    assert _scan([(None, "planted", _contract_sheet + f"#{_other} {{ font-size: 13px; }}")],
                 owned, allow_contract=True), (
        f"契约表里给**非契约名**({_other})下发字号被放行了 —— 豁免过宽, 会替真事故挡枪")
    assert _scan([(None, "planted", f"#{_cname} {{ font-size: 13px; }}")],
                 owned, allow_contract=True), (
        "**非玻璃契约**的表给契约名下发了字号被放行了 —— 豁免只该认那一张表")

    bad = _scan(sheets, owned, reg, allow_contract=True)
    # 豁免空转自检: 玻璃契约里确实有一批 `_CONTRACT_FONT_TIERS` 的名字在下发字号。
    # 若一条都放行不到 ⇒ 要么契约改名/被拆成多份表了、要么 `_CONTRACT_FONT_TIERS`
    # 过时了 —— 无论哪种, 这条门禁都已经不在看它以为在看的东西。
    assert exempt, (
        "玻璃契约独占豁免一次都没触发 —— `_CONTRACT_FONT_TIERS` 与 theme_v3 的实际"
        "名字脱节了(或契约 QSS 不再由一张表下发), 本门禁在空转")
    assert not bad, (
        f"这些 QSS 给**已登记**的控件又写了一次字体属性 ⇒ 同一个属性有两个写入者。"
        f"⚠️ **不是「谁赢看时序」**(2026-09-15 两处独立实测推翻了这句): QSS 是"
        f"**确定性**的赢家, 它声明过的属性之后 setFont 写进去的值会被压回去 ⇒ 登记值"
        f"形同虚设, 且契约哪天撤掉这行就静默掉到默认。自带表里的裸声明/裸类型选择器"
        f"同样算(F3): 它在本子树内等价于 `*{{...}}`, 落在控件**自己**身上。二选一: "
        f"让契约当**唯一**写入者"
        f"(把该控件加进 _PX_UNREGISTERED_OK 并写明理由, 玻璃契约则写进 "
        f"_CONTRACT_FONT_TIERS), 或者把该属性挪进登记"
        f"(字重就是 apply_px_font 的 bold=)并删掉这条 QSS 规则(共 {len(bad)} 条): {bad}")


@pytest.mark.xfail(strict=True, reason=(
    "v3 真缺陷(已记入报告): 字号搬进契约 QSS 之后, 这批控件的 apply_px_font 登记"
    "变成了**死写入**(QSS 是确定性赢家, polish 时把登记值压回去)。两条路必须选一条:"
    "要么删掉它们的登记(契约独占), 要么把契约那行 font-size 删掉(登记独占)。"
    "修好后本用例会 XPASS ⇒ 删掉 xfail 标记。"))
def test_contract_owned_widgets_do_not_also_register_a_font(main_window):
    """契约下发了字号的那批控件, **不许**再登记一次(单写入者, 契约版)

    G4 的老口径是"契约不许碰登记控件"; v3 把字号整体搬进契约后, 老口径与设计
    直接冲突。**冲突不代表不用管**: 同一个属性两个写入者, 先写的那个(登记)变成
    死代码 —— 它会在"契约哪天撤掉这行"时静默接管, 也会让 `_assert_follows_base`
    之类的门禁量到一个根本不生效的数。所以改成: 谁写都可以, **只许一个**。
    """
    from src.gui.styles import _PX_FONT_DESIGN
    from PyQt6.QtWidgets import QWidget

    widgets = [main_window] + main_window.findChildren(QWidget)
    doubled = sorted({w.objectName() for w in widgets
                      if w.objectName() in _CONTRACT_FONT_TIERS
                      and w.property(_PX_FONT_DESIGN)})
    assert not doubled, (
        f"这些控件既登记了字号、又由契约 QSS 下发字号 ⇒ 登记的写不进像素(QSS 赢): "
        f"{doubled} —— 二选一, 别留两个写入者")



def test_registered_bold_survives_a_font_refresh(main_window):
    """P6: 登记里除了字号/家族, **字重也得跟着走** —— 否则一拨字号它就没了

    refresh 是拿登记值**重建**一个 QFont 再 setFont, 不是"改一下字号"。所以凡是
    影响字体而没进登记的东西, 都会在第一次拨字号时**静默消失** —— 这正是
    apply_px_font 要有 bold 形参、而不是让调用方拿到 QFont 自己 setBold 的原因。

    ⚠️ 这条门禁存在是因为 **G2/G3 看不见它**: 它俩断的是 pixelSize(), 粗体掉了
    字号分毫不差。本用例只挑设置页那颗 `◆ SETTINGS` 当**样本** —— 它是最早的粗体
    站点、且**没有 QSS 第二写入者**(2026-09-15 后全仓 `bold=True` 已十余处; 有
    QSS 的那种实测 QSS 反而是赢家, 见 test_qss_never_writes_a_registered_px_font)。
    """
    from PyQt6.QtWidgets import QLabel
    from src.gui import styles

    plate = [w for w in main_window.settings_panel.findChildren(QLabel)
             if w.objectName() == "GlassSectionTitle"
             and w.property(styles._PX_FONT_BOLD)]
    assert plate, (
        "设置页里找不到带 _pxFontBold 的 #GlassSectionTitle —— 粗体站点没了/改名了/"
        "bold 没进登记, 本门禁会静默空跑")
    t = plate[0]
    assert t.font().bold(), "前置: `◆ SETTINGS` 现在就不粗 —— 下面断不出东西"
    try:
        for base in (19, 24, 13):
            styles.apply_font_size(base)
            assert t.font().bold(), (
                f"字号拨到 {base} 后 `◆ SETTINGS` 不粗了 —— bold 没进登记, "
                f"refresh 重建字体时把它丢了")
    finally:
        styles.apply_font_size(13)


# ══════════════════════════════════════════════════════════
#  P7-G3: Qt QSS 里的字面量字号 —— 关类不关档
# ══════════════════════════════════════════════════════════
#  P6 管住了 QFont 那条出口(apply_px_font 登记 + refresh_px_fonts 重发), 但
#  `setStyleSheet("font-size: 12px")` **绕过了整条链**: 它不进 QFont、不进登记,
#  refresh 遍历 allApplicationWidgets 时根本看不见它 —— 写死几号就是几号。
_QSS_LITERAL_PX = re.compile(r"font-size\s*:\s*\d+px")


def _literal_px_font_sites(root):
    """AST 扫一棵源树, 找**字符串常量**里写死的 `font-size: Npx`

    返回 [(路径, 行号, 匹配文本)]。三个口径, 每个都有来由:

    - **走 AST 不走正则**: `# 这里 font-size: 12px 是有意的` 这类**注释**天然免疫
      (仓规: 门禁扫正文前先剥注释 —— 几何正则把注释读成声明, 对着注释报过假红)。
    - **剥 docstring**: 口径是"下发给 Qt 的样式", 不是"文件里出现过什么字"。文档里
      引用一句 `font-size: 13px` 作说明不该算数。
    - **f-string 的常量段照算**: `f"font-size: {n}px"` 里没有字面量(值是现算的),
      但 `f"color: {c}; font-size: 12px;"` 里有 —— 两者都是 JoinedStr 的 Constant
      段, 靠正则本身区分, 不靠节点类型。

    行号精确到行: `n.lineno` 是该常量段起点, 加上段内换行数即匹配所在行。
    """
    import ast
    from pathlib import Path

    out = []
    for p in sorted(Path(root).rglob("*.py")):
        src = p.read_text(encoding="utf-8-sig")
        tree = ast.parse(src)
        docs = set()
        for n in ast.walk(tree):
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef,
                              ast.AsyncFunctionDef)):
                body = getattr(n, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    docs.add(id(body[0].value))
        for n in ast.walk(tree):
            if not isinstance(n, ast.Constant) or not isinstance(n.value, str):
                continue
            if id(n) in docs:
                continue
            for m in _QSS_LITERAL_PX.finditer(n.value):
                ln = n.lineno + n.value[:m.start()].count("\n")
                out.append((p.as_posix(), ln, m.group(0)))
    return out


def test_no_literal_px_font_size_in_qt_qss():
    """P7-G3: 界面层不许再把字号**写死成 px**

    这是 P6 修的"烘焙式"的**字符串版**。P6 的教训是: `QFont` 在调用那一刻把像素值
    写死 ⇒ 事后改字号到不了它。`setStyleSheet("font-size: 12px")` 是一样的病, 而且
    更隐蔽 —— 它连 QFont 都不经过, `font().pixelSize()` 读不到, 登记表里也没有它,
    所以 G2/G3/G4(P6 那三条)全都看不见。

    ⚠️ **范围只到 `src/gui/`(界面层), 这是判据的自然边界, 不是豁免表**:
    `src/services/storage_service.py` 的导出 HTML 模板里也有 `font-size: Npx`, 那是
    **浏览器渲染的 CSS**, 跟 Qt 的字号设置本就无关, 不该跟、也不该被这条管。
    (P6 的 `_KNOWN_GAPS` 就是死在豁免表上的 —— 登记一条缺口, 就少一块扫描面。)

    ⚠️ 合法写法是**现算**: `{chat_font_px(12)}` / `{scaled_px(12, base)}`。本判据只认
    字面量数字, 不会误伤它们 —— 见 `test_literal_px_font_size_scan_has_teeth`。

    变异: 把任一处 `{chat_font_px(12)}` 写回字面量 `12` ⇒ 本条红。

    ⚠️ v3(2026-11-02) 的第二处曾在 `theme_v3.py` 的 `MENU_QSS` 里
    (`font-size: 13px;`, 右键菜单字号与用户设置无关) —— 已改成
    `%(menu_font_px)d`, 由 `styles.get_menu_style()` 现算填入。本条回到严格的
    `assert not sites` 形态, 白名单已删。
    """
    import os as _os

    gui = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                        "src", "gui")
    sites = _literal_px_font_sites(gui)
    shown = " · ".join(f"{p}:{ln} `{t}`" for p, ln, t in sites[:12])
    assert not sites, (
        f"QSS 里把字号写死成了像素值 ⇒ 设置里那格字号永远到不了它们。"
        f"合法写法是现算(`{{chat_font_px(12)}}` / `{{scaled_px(12, base)}}`)"
        f"或占位符(`%(menu_font_px)d`)。实得 {len(sites)} 处: {shown}")



def test_literal_px_font_size_scan_has_teeth(tmp_path):
    """P7-G5: G3 的扫描必须对**人为埋入**的字面量报警(区分度自检)

    变异夹具的教训: 判据自己也会空跑 —— 扫描面写错、正则写错、docstring 剥多了,
    都会给出一个"0 处"的、看起来最舒服的假绿。收完这批之后真树就是 0 处了, 那时
    本条是**唯一**还在证明"G3 不是永远绿"的东西。所以两个方向都断:

    - 过松: `a.py` 里有一条字面量 ⇒ 必须逮到
    - 过严: docstring 里的、注释里的、`{现算}` 的 ⇒ 一个都不许算
    """
    (tmp_path / "a.py").write_text(
        'def f(w, px):\n'
        '    w.setStyleSheet("font-size: 12px;")\n',
        encoding="utf-8")
    (tmp_path / "b.py").write_text(
        'def g(w, px):\n'
        '    """文档: 我们以前写 font-size: 13px, 现在不写了。"""\n'
        '    # 注释里的 font-size: 14px 也不算\n'
        '    w.setStyleSheet(f"color: {px}; font-size: {px}px;")\n',
        encoding="utf-8")

    found = [(p.split("/")[-1], ln, t) for p, ln, t in _literal_px_font_sites(tmp_path)]
    assert found == [("a.py", 2, "font-size: 12px")], (
        f"扫描该只逮住 a.py:2 那一条, 实得 {found} —— 要么漏(判据空跑, 最坏情况是"
        f"它声称的'全绿'其实什么都没查), 要么把 docstring/注释/现算的都算进来了"
        f"(过严, 会逼着人写豁免表)")


def test_qss_font_sites_follow_the_base_font_size(main_window, qapp, monkeypatch):
    """P7-G4: ② 那 13 处改现算之后, 字号**来源**跟着 base 走

    断的是**取值来源**, 不是字面量形式 —— 仓里那条老账: 竖直 180° 的换算结果与硬写的
    四个数**逐字节相同**, 于是值比对分辨不出"读常量"与"硬写"。做法是**拨 base 再让
    消费方重新构造**, 看产出的数字跟不跟: 硬写整数的话两个 base 会给出同一批数字。

    三组宿主都是"**构造期读当前 base**"的口径, 所以拨完 base 必须重建才看得见:
      · `QListWidget#historyList` —— 抽屉内容每次打开都重建(`_show_history`)
      · 三个 `QMessageBox`(删除 / 新建 / 清空) —— 每次操作新建实例
      · QR 弹窗的两只按钮 —— 每次扫码新建

    `memory_view` 那 4 处**不在这里**: 它们走的是登记式(`apply_px_font`), 由 P6 的
    `test_every_registered_px_font_follows_the_setting` 管; 本条只管 QSS 那一支。

    ⚠️ 拨完 base **必须归位**(finally, 且重建一遍让活控件也回到 13 档), 否则污染
    同会话里别的运行期门禁。断的是"产出的数字 ∈ 该档算值集合", 不点名每个对话框 ——
    点名就得维护一张"哪个框用哪一档"的表, 加一处字号忘改表就静默漏测。
    """
    import re
    from PyQt6.QtWidgets import QDialog, QListWidget, QMessageBox, QPushButton
    from src.gui import styles
    from src.gui.design_tokens import scaled_px

    def _scan(base):
        """在 base 档下重建三组宿主, 取回所有下发的 px 字号"""
        styles.set_base_font_size(base)

        main_window._show_history()
        # 从 `drawer.content` 找而不是从 `_history_drawer` 找: GlassDrawer 是
        # **QObject 不是 QWidget**, 内容控件挂在 host(主窗口) 下而非抽屉对象下,
        # 从抽屉 findChild 恒为 None。
        lst = main_window._history_drawer.content.findChild(QListWidget, "historyList")
        assert lst is not None, "历史抽屉内容面里没有 historyList —— 前提变了"
        # 收官笔(#8后半叶子)把选择器锚成了 QListWidget#historyList::item ——
        # 正则放宽以继续认得它(锚定前后这条 item 规则都必须带 px 字号)。
        item_rule = re.search(r"QListWidget(?:#historyList)?::item\s*\{[^}]*?font-size:\s*(\d+)px",
                              lst.styleSheet())
        assert item_rule, ("historyList 的 item 规则里没有 px 字号 —— 要么它被挪走了, "
                           f"要么 `_show_history` 没重建: {lst.styleSheet()[:120]!r}")
        nums = [("historyList", int(item_rule.group(1)))]

        sheets = []

        def _spy(self):
            sheets.append(self.styleSheet())
            return QMessageBox.StandardButton.No              # 三个都不真执行

        monkeypatch.setattr(QMessageBox, "exec", _spy)
        main_window._delete_session("no-such-session", None)
        main_window._confirm_new_session()
        main_window._clear_all_messages()
        assert len(sheets) == 3, (
            f"三个确认框只弹了 {len(sheets)} 个 —— 有路径在半路抛异常, 与迁移残留同一"
            f"签名(弹不出来的那个框, 它的字号永远测不到)")
        for i, qss in enumerate(sheets):
            got = re.findall(r"font-size:\s*(\d+)px", qss)
            assert got, f"第 {i+1} 个确认框一条 px 字号都没有: {qss[:120]!r}"
            nums += [(f"msgbox{i+1}", int(v)) for v in got]

        monkeypatch.setattr(QDialog, "exec", lambda self: 0)
        return nums

    try:
        a, b = _scan(13), _scan(19)
    finally:
        styles.set_base_font_size(13)
        main_window._show_history()            # 让活控件也回到 13 档
        main_window._history_drawer.close()

    ok = lambda base, d: scaled_px(d, base)
    bad = [(who, v) for who, v in a
           if v not in (ok(13, 12), ok(13, 13), ok(13, 14))]
    bad += [(who, v) for who, v in b
            if v not in (ok(19, 12), ok(19, 13), ok(19, 14))]
    assert not bad, (
        f"这些站点下发的 px 字号不在该档算值里: {bad} —— 要么某处改回了写死整数"
        f"(硬写的值两个 base 都一样), 要么它读的不是当前 base。13 档实得 {a}, "
        f"19 档实得 {b}")

    # 区分度: 两档算值必须**不同**, 否则上面那两条断言在"两个 base 一批数字"时也会绿
    assert {v for _, v in a} != {v for _, v in b}, (
        f"13 档与 19 档下发的是同一批数字 {a} —— 判据没有区分度, 硬写的值照样能过")


def test_legacy_mono_keeps_its_own_family_table(qapp, monkeypatch):
    """P6: `mono_legacy` 必须与 `mono` **不同表** —— 断行为, 不断常量

    P5-T3 把 `_try_mono_font` 原样搬来时写明了「别顺手并进 mono_font, 两者不等价,
    合了就是视觉变化」: 它的候选表**没有** "Cascadia Code"。P6 删三个 pt 出口时,
    那份差异搬进了 `_PX_KINDS["mono_legacy"]` —— 一条只在装了 Cascadia 的机器上
    才显形的差异, 没人钉住就等于已经丢了。

    ⚠️ 断"常量等于那三个字符串"是**断字面量形式**(P5 ⑯ 的教训: 竖直 180° 的换算
    结果与硬写的四个数逐字节相同 ⇒ 值比对分辨不出"读常量"与"硬写")。这里把可用
    家族表换成"只有 Cascadia" ⇒ mono 该选它、mono_legacy 该落到 Courier New。
    **同一份输入下两个 kind 选出不同家族**, 这才是"那两张表真的不同"的证据。
    """
    from src.gui import styles
    from src.gui.sw_decor import NeonBadge

    monkeypatch.setattr(styles, "_get_families",
                        lambda: {"Cascadia Code", "Songti SC"})
    mono = styles.px_font_of(9, "mono").family()
    legacy = styles.px_font_of(9, "mono_legacy").family()
    assert mono != legacy, (
        f"mono 与 mono_legacy 在同一份可用家族下都选到了 {mono!r} —— 候选表被合并了。"
        f"装了 Cascadia Code 的机器上, NeonBadge 会因此换字体(视觉变化)")
    assert mono == "Cascadia Code", f"mono 该吃 Cascadia, 实得 {mono!r}"
    assert legacy == "Courier New", f"mono_legacy 该落到兜底, 实得 {legacy!r}"

    # 常量与它**唯一**的消费者接上: 断到控件身上, 不然这张表没人用也照样绿
    badge = NeonBadge("x")
    assert badge.property(styles._PX_FONT_KIND) == "mono_legacy", (
        f"NeonBadge 登记的 kind 是 {badge.property(styles._PX_FONT_KIND)!r}, "
        f"不是 mono_legacy —— 那张表成了零消费者的死机制")


# ══════════════════════════════════════════════════════════
#  P3C-3: 输入行换皮(契约认领 + 发送键取角色色)
# ══════════════════════════════════════════════════════════

# 输入行的控件(P3C-3 的六件 + P3C-4 把四个断点工具键也搬进了这一行) —— 认领的
# 契约见下表。尺寸/宽高留在代码里(setFixedSize), 只有样式(色/边框/圆角/内边距/
# hover/focus)搬进契约 —— QSS 分不清单个控件的尺寸。
_INPUT_ROW = ("input_container", "tool_menu_btn", "input_field",
              "char_count", "image_btn", "send_btn",
              # P3C-4: 麦克风/通话/游戏/宠物 —— 它们原先是不挂在任何布局里的顶层
              # 隐藏按钮(工具藏在径向菜单里), 现在与 ⋯/◇/↑ 同列一行 ⇒ 同受这条
              # 门禁管(不得有内联样式表 + 契约必须从容器送到)。
              "voice_btn", "call_btn", "game_mode_button", "pet_btn")
_INPUT_ROW_CONTRACTS = {
    "input_container": "inputContainer",
    "tool_menu_btn": "GlassIconBtn",
    "input_field": "GlassInput",
    "char_count": "GlassInputHint",
    "image_btn": "GlassIconBtn",
    "send_btn": "GlassSendBtn",
    "voice_btn": "GlassIconBtn",
    "call_btn": "GlassIconBtn",
    "game_mode_button": "GlassIconBtn",
    "pet_btn": "GlassIconBtn",
}


def _px_in(view, widget, dx, dy):
    """整视图 grab() 里, widget 内部 (dx, dy) 处的像素

    半透明契约色(深色档 bg_card/bg_input 是 6% 白纱)**必须**在整帧里取样:
    单抓控件时它衬在未初始化的底上(P3B-4 实测量到过 #0f0f0f), 合成基准就错了。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor
    img = view.grab().toImage()
    p = widget.mapTo(view, QPoint(dx, dy))
    return QColor(img.pixel(p.x(), p.y())).name()


@contextmanager
def _pointer_hover(view, widget):
    """把 QSS 的 :hover **真的**翻到 widget 身上 —— Qt6 起合成事件不再驱动它

    Qt5 时代离屏测试发一个 `QEvent(Enter)` 就能翻(`QWidget::event()` 置
    `WA_UnderMouse`, QStyleSheetStyle 就看这个位)。**Qt6.11 实测收紧了**: 同一段
    代码发 `sendEvent(Enter)` 纹丝不动 —— 控件隐藏时不翻; 先 `show()` 再发也不翻;
    加 `setAttribute(WA_UnderMouse)` / `unpolish+polish` / `setActiveWindow` 全都不
    翻(六种组合全试过)。唯一有效的是走**真指针通道** `QTest.mouseMove`: 指针真
    进到控件上, QStyleSheetStyle 才会把 `State_MouseOver` 交给 paint。

    代价: 指针事件要求窗口已映射, 所以这里临时 show() 一次, 退出时先把鼠标移开
    (让 hover 复位), 再恢复原来的可见性 —— 本 fixture 造的是**隐藏**的 ChatView,
    别让 show() 漏给下一条用例。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    was_visible = view.isVisible()
    if not was_visible:
        view.show()
        QApplication.processEvents()
    try:
        QTest.mouseMove(widget, widget.rect().center())
        QApplication.processEvents()
        yield
    finally:
        QTest.mouseMove(view, QPoint(2, 2))
        QApplication.processEvents()
        if not was_visible:
            view.hide()
            QApplication.processEvents()


def test_input_row_claims_the_contracts(chat):
    """输入行的控件(_INPUT_ROW 全集)必须认领契约; 子控件零内联

    认领与内联互斥: Qt 里 setStyleSheet 是**替换**语义, 控件自己挂一份就把祖先
    契约盖死了(两个来源必然再次分叉 —— 正是 P3C-1 花五轮消灭的东西)。
    容器是**下发点**, 它身上那棵树就是契约本身(不是"内联样式"), 由下面
    test_input_row_contract_face_is_the_container 断它确实带着这几条规则。
    件数不写死在 docstring 里: 权威是 _INPUT_ROW / _INPUT_ROW_CONTRACTS 两张表
    (P3C-4 加四个工具键时, 写死的数字就会变成过期事实)。
    """
    for attr, name in _INPUT_ROW_CONTRACTS.items():
        w = getattr(chat, attr)
        assert w.objectName() == name, \
            f"{attr} 认领的是 {w.objectName()!r}, 期望 {name!r}"
    for attr in _INPUT_ROW[1:]:
        w = getattr(chat, attr)
        assert not w.styleSheet(), f"{attr} 仍有内联样式表(它声明的属性会就近压过契约)"


def test_input_row_contract_face_is_the_container(chat):
    """契约从**输入行容器**下发, 且它与各控件之间不得有带样式表的中间层

    Qt **合并**祖先链上所有样式表(沿 parentObject 走, 与本层有没有样式表无关),
    合并时按远近赋 depth、**越近越优先且先于选择器特异度** ⇒ 链上任何一层挂了
    样式表, 它**声明了的**属性就会压过契约同名的那条(P3B-4 在消息行链上实测过
    症状: 气泡底全透)。所以"中间层不许有样式表"这条纪律成立, 但**理由**是就近
    级联覆盖 —— 判别表见 tests/test_smoke_glass.py::test_midlayer_stylesheet_is_
    near_cascade_not_truncation(旧措辞"最近的祖先, 不是合并"是反的, P3C-7e 改准)。
    这条同时钉两件事: 下发点(容器的样式表里有这几条规则) + 链上无中间层。
    """
    sheet = chat.input_container.styleSheet()
    for sel in ("#inputContainer", "#GlassIconBtn", "#GlassInput",
                "#GlassSendBtn", "#GlassInputHint"):
        assert sel in sheet, f"{sel} 没从输入行容器下发"
    for attr in _INPUT_ROW[1:]:
        w = getattr(chat, attr)
        assert chat.input_container.isAncestorOf(w), f"{attr} 不在输入行容器里"
        cur = w
        while cur is not chat.input_container:
            assert not cur.styleSheet(), (
                f"{attr} 与容器之间隔着带样式表的 {type(cur).__name__} —— "
                f"契约到不了它")
            cur = cur.parentWidget()


def test_send_button_is_the_persona_solid(chat):
    """发送键底 = 当前角色的**实心气泡色**(v3「台面」口径) —— 四角色 × 深浅两档全跑

    ⚠️ 判据换过两次, 记下来免得再绕回去:
      · v1: `get_neon_button_style("primary")` 的霓虹青渐变 —— 整屏唯一与角色无关的
        高饱和色, 切角色纹丝不动(所以当年才要断"跟着角色走");
      · v2: 断 == 令牌 `primary`(角色点缀色);
      · v3: 发送键与用户气泡**同一个实体色**(`bubble_me_stops[0]`), `primary` 退成
        描边/墨色那一档。断 primary 会得到 2.2~2.8 的通道差 —— 那不是缺陷, 是
        规格变了(详见 theme_v3.build_qss 的 `#GlassSendBtn`)。
    逐通道容差 ≤2(不用 QColor 近似相等, 那会把"接近"当"相等")。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:      # 遍历令牌表: 将来加角色不会静默漏测
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                chat.grab()
                want = styles.resolved_tokens()["bubble_me_stops"][0]
                b = chat.send_btn
                got = _px(b, 10, b.height() - 10)   # v2: 避开 ↑ 竖笔(见 send 采样注)
                assert _max_channel_delta(got, want) <= 2, \
                    f"{mode}/{persona}: 发送键底 {got} != 角色实心色 {want}"
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


# v3(2026-11-02): 原来这里挂着一张 `_SEND_HOVER_BELOW_3` 登记表, 记的是"哪些档的
# hover 墨色对比 <3.0"(2026-09-15 裁决「3:1 只管常态」)。**那张表已经没有意义了**:
# v3 的 `#GlassSendBtn:hover` 用的是 `bubble_me_stops[1]`, 而各角色这两个 stop
# **同色** ⇒ hover 时底色根本不变, "hover 的对比度"恒等于常态的。表里那些值不是
# 消失了, 是那件事不再发生。
#
# 所以口径换成两条更硬的:
#   · `test_send_button_hover_changes_the_fill` —— hover **必须有视觉反馈**
#     (现为 xfail: 真缺陷, 见该用例的 reason);
#   · `test_send_button_hover_keeps_the_ink_readable` —— 不管 hover 底是什么,
#     墨色对它都得 >= 3.0(关类判据, 两档 × 全角色, 不挂登记表)。
# 留意: 双写入者的老毛病在这里也存在 —— 下面那条常态墨色用例断的是**契约声明值**
# 而不是量到的像素, 因为离屏无字体时墨迹画不出来(见它的 docstring)。


def test_send_button_resting_ink_is_readable_in_both_themes(chat):
    """发送键**常态**墨色取自契约(emphasis_text), 对**渲染出来的底** >= 3.0 —— 两档

    判据是**关类**的: 两档 × 令牌表里每个角色, 不是"浅色档那四只"。
    (旧版只跑浅色档, 于是"深色档常态到底达不达标"从来没被看过 —— 补上那一档
    不是修数字, 是把面补全。)

    离屏没有字体 ⇒ 墨迹画不出来, 所以"墨色"断**契约声明值**、"底色"断**抓帧像素**,
    两件事合起来才是"看得清"的近似。常态底是点缀色**实心**填充 ⇒ 与 fixture 的
    调色板底无关(实测底 == 令牌 primary), 这条因此在任何 fixture 上都成立。

    纯算术的姊妹条: `tests/test_glass_decor.py::test_send_button_resting_ink_readable_in_both_themes_token_arithmetic`。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS, contrast_ratio
    visited = set()
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:  # 遍历令牌表: 将来加角色不会静默漏测
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                chat.grab()
                t = styles.resolved_tokens()
                rule = re.search(r"#GlassSendBtn \{([^}]*)\}",
                                 chat.input_container.styleSheet())
                assert rule, f"{mode}/{persona}: 契约里没有 #GlassSendBtn"
                ink = re.search(r"color:\s*(#[0-9a-fA-F]{6})", rule.group(1))
                assert ink, f"{mode}/{persona}: #GlassSendBtn 没有墨色"
                assert ink.group(1) == t["emphasis_text"], \
                    f"{mode}/{persona}: 墨色 {ink.group(1)} != 令牌 emphasis_text"
                b = chat.send_btn
                bg = _px(b, 10, b.height() - 10)   # v2: 避开 ↑ 竖笔
                ratio = contrast_ratio(ink.group(1), bg)
                assert ratio >= 3.0, \
                    f"{mode}/{persona}: 发送键常态墨色对底 {bg} 只有 {ratio:.2f} < 3.0"
                visited.add((mode, persona))
        # 覆盖面的哨: 把循环收窄(比如收回去只跑浅色档)不会有任何断言变红。
        assert visited == {(m, p) for m in ("dark", "light") for p in ACCENTS}, (
            f"跑过的档位不全: {sorted(visited)} —— 判据是**关类**的, 收窄循环等于偷偷放行")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_send_button_hover_changes_the_fill(chat):
    """发送键 hover **必须有视觉反馈**(底变了才算) —— 判据是像素, 不是"表里有 :hover"

    为什么不看契约里有没有 `:hover { background: … }`: 那条规则在 v3 里**确实存在**
    (结构全对), 但两个取值同色 —— 于是"规则写了"与"用户看得见"分家。这正是本仓
    反复踩的"字符串层全绿而渲染全错"。所以拿**同一个采样点的像素**前后比。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                chat.grab()
                b = chat.send_btn
                rest = _px_in(chat, b, 10, b.height() - 10)   # v2: 避开 ↑ 竖笔
                with _pointer_hover(chat, b):
                    chat.grab()
                    hov = _px_in(chat, b, 10, b.height() - 10)   # v2: 同采样点
                assert _max_channel_delta(rest, hov) > 2, (
                    f"{mode}/{persona}: 指针进到按钮上底色没变({rest}) —— "
                    f"`:hover` 的取值与常态同色, 视觉上等于没有 hover")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_send_button_hover_keeps_the_ink_readable(chat):
    """发送键 hover 由**抓帧像素**取底, 墨色(契约声明值)对它的对比度 >= 3.0 —— 关类

    取代了旧的 `_SEND_HOVER_BELOW_3` 登记表(理由见上面那段注释): 那条表能成立是因为
    hover 底与常态不同; v3 里两者相同 ⇒ "hover 的对比度"是个不太会发生的事, 但只要
    它发生了(将来给 hover 换了色), 这条就该当场说话。

    ⚠️ 墨色读**契约声明值**, 底读**像素** —— 离屏没有字体, 墨迹画不出来, 两件事
    合起来才是"看得清"的近似(同 `..._resting_ink_is_readable_in_both_themes`)。
    """
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS, contrast_ratio
    visited = set()
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                chat.grab()
                sheet = chat.input_container.styleSheet()
                ink = re.search(r"color:\s*(#[0-9a-fA-F]{6})",
                                re.search(r"#GlassSendBtn \{([^}]*)\}", sheet).group(1))
                assert ink, f"{mode}/{persona}: #GlassSendBtn 没有墨色"
                b = chat.send_btn
                with _pointer_hover(chat, b):
                    chat.grab()
                    hov = _px_in(chat, b, 10, b.height() - 10)
                ratio = contrast_ratio(ink.group(1), hov)
                assert ratio >= 3.0, (
                    f"{mode}/{persona}: hover 时墨色 {ink.group(1)} 对底 {hov} "
                    f"只有 {ratio:.2f} < 3.0 —— 指针停上去反而看不清了")
                visited.add((mode, persona))
        assert visited == {(m, p) for m in ("dark", "light") for p in ACCENTS}, (
            f"跑过的档位不全: {sorted(visited)} —— 判据是**关类**的, 收窄循环等于偷偷放行")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_input_row_glyphs_keep_the_mono_family(chat):
    """输入行的**字形键**(⋯/◇/↑ + Task 4 的四个工具键)统一等宽; 字号由契约给

    P3C-3 把三件的 setFont(mono_font(...)) 换成契约的 font-size 时, 家族会**悄悄**
    回落到默认无衬线(与 P3C-2b 的裁定"用户报的是太大, 不是想换字体"冲突, 而本机
    离屏平台没有字体、像素门禁抓不到)。字号**不在这里给**: 契约的 font-size 钉住,
    控件侧 setFont(px_family_font("mono")) **只给家族** —— 2026-09-15 起如此, 从前
    写的是 setFont(px_mono_font(<档>)), 而那个像素值是**死写入**(QSS 在 polish 时
    压回去, 实测不可观测; 见 G4 test_contract_font_sized_widgets_only_get_a_family)。
    所以下面那条 pixelSize 断言断的是**契约下发的结果**, 不是 setFont 写进去的值。

    **P3C-4 定下口径(这条此前是显式登记的"家族不一致"既有事实)**: 输入行的字形键
    一律等宽 —— ⋯ 从"app 默认无衬线"并入等宽。理由: ①七个键是**同一种东西**
    (同一个 #GlassIconBtn 契约下的可点击字形键), 同一契约两套家族就是本仓一直在
    杀的"两套尺子"; ②等宽本来就是这一行的多数派(◇/↑ 与字数统计都是), ⋯ 是唯一的
    例外, 且它只是因为早于令牌层才没跟上; ③不并入的话"⋯ 是什么家族"会再次变成
    隐式事实(它没有 setFont, 家族随 app 默认走)。原断言(… not in MONO_FAMILIES)
    的说明里写着"若是有意改成等宽, 请连同本断言一起更新" —— 本次即那次更新。

    只查**这七个字形键 + 字数统计**: 输入框(正文)与 chibi 头像不属于字形键。
    本机 _available_families() 为空 → 等宽侧落兜底 "Courier New", 恰在
    MONO_FAMILIES 表内, 所以这条在任何机器上都成立(与时间戳那条同一口径)。
    变异: 把任一处 px_mono_font 换成 px_font → 必红(家族落 "sans-serif"/无衬线)。
    """
    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES
    chat.grab()      # QSS 的 font-size 在 polish 时落到控件字体上, 先渲染一帧
    glyphs = ("tool_menu_btn", "image_btn", "send_btn",
              "voice_btn", "call_btn", "game_mode_button", "pet_btn")
    for attr in glyphs:
        f = getattr(chat, attr).font()
        assert f.family() in styles.MONO_FAMILIES, (
            f"{attr} 的家族不是等宽表里的: {f.family()!r} —— "
            f"输入行字形键必须同一家族(见本用例 docstring 的 P3C-4 口径)")
        want = styles.chat_font_px(FONT_SIZES["sub"])
        assert f.pixelSize() == want, (
            f"{attr} 的字号 {f.pixelSize()}px != 出口 {want}px(sub 档)")
    # 字数统计: 同一家族, 但档位是 hint("不抢正文")
    f = chat.char_count.font()
    assert f.family() in styles.MONO_FAMILIES, f"char_count 家族丢了: {f.family()!r}"
    assert f.pixelSize() == styles.chat_font_px(FONT_SIZES["hint"]), \
        f"char_count 字号 {f.pixelSize()}px != 出口 {styles.chat_font_px(FONT_SIZES['hint'])}px"


def test_persona_accent_has_one_funnel():
    """`set_persona_accent` 只允许在 `_update_persona_ui` 里调用(AST 扫 src/)

    Task 6 要加 `Ctrl+1..4` 切角色 —— 那是**第二个入口**。本轮的输入行/契约/门禁
    全都建立在"切角色 = 走 _update_persona_ui(它负责重发所有按角色烘死的面)"这条
    不变式上; 谁绕过它直调令牌层, 就会出现"Rail 换了、输入行没换"这类半截皮, 而
    现有门禁查的是"调了之后对不对", 查不出"根本没调"。这条把漏斗钉住, 给 Task 6
    一个明确的落点(新入口请复用 _update_persona_ui, 别自己 set_persona_accent)。

    只扫 src/(测试里随便调 —— 它们本来就是手动切令牌的); 只扫**调用形态**,
    注释/docstring 里提一句不该变红(P3B 的 display_stream 门禁踩过这类假阳性)。

    已知盲区(与 pt 门禁同源, 启发式而非证明, 收口时再扩):
      · 导入别名 —— `from ..gui.styles import set_persona_accent as spa`, 再调 `spa(...)`;
      · 动态取属性 —— `getattr(styles, "set_persona_accent")(...)`;
      · 属性形态的**间接**中转(如先 `f = set_persona_accent` 再 `f(...)`)。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    allowed = ("src/gui/main_window.py", "_update_persona_ui")
    hits = []
    for dirpath, dirnames, filenames in os.walk(os.path.join(root, "src")):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            tree = ast.parse(open(path, encoding="utf-8").read())
            # 记录每个 Call 所处的函数(顶层为 "")
            owners = {}
            for fn_node in ast.walk(tree):
                if isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for node in ast.walk(fn_node):
                        owners.setdefault(id(node), fn_node.name)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name != "set_persona_accent":
                    continue
                if (rel, owners.get(id(node), "")) != allowed:
                    hits.append(f"{rel}:{node.lineno} (in {owners.get(id(node), '<module>')})")
    assert not hits, (
        f"set_persona_accent 只允许在 {allowed[0]} 的 {allowed[1]}() 里调用"
        f"(唯一漏斗): {hits}")


def _dispose_menu(menu, qapp):
    """菜单是顶层窗口 + 带运行中的动画组, 必须显式收干净(照 chat fixture 的口径)"""
    from PyQt6.QtCore import QEvent
    if menu._anim_group is not None:
        menu._anim_group.stop()
    menu.hide()
    menu.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _nonfatal_excepthook():
    """显式声明"渲染异常不得带走进程", 返回旧钩子

    ⚠️ **立论更正(P3C-3e, 审查实测 + 本机复验)**: 本会话**从收集期起就不是默认
    钩子** —— src/core/api_client.py / chat_manager.py 的模块级 get_logger 已经把
    sys.excepthook 换成了 app 自己的非致命钩子(src/utils/logger.py), 所以本函数在
    "防 abort"这件事上是**空操作**(换上的只是同一个 logger 的同语义钩子)。
    它**也不阻止**写真实日志: app 钩子会把未捕获异常写进 logs/puresis.log(测试沙箱
    目前只管 settings.json / chats.db / 记忆目录, 不管日志 —— 已登记)。
    它真正的价值只有一个: 让"渲染时抛了异常"变成**可断言的 ERROR 记录**, 而不是
    一句只能靠肉眼在 stderr 里找的 traceback。

    另: 上一轮把它归因成"不装钩子就会 exit=139 静默消失"是**错的** —— 139 是
    "保留 LogRecord → traceback 拴住未收尾的 QPainter → 控件销毁后 GC 访问违例",
    装不装这个钩子都会发生(见 _ErrorSpy 与 radial_menu.paintEvent 的 finally)。
    """
    import logging
    import sys
    real = sys.excepthook

    def hook(exc_type, exc_value, exc_tb):
        logging.getLogger("puresis").error(
            "未捕获的异常", exc_info=(exc_type, exc_value, exc_tb))

    sys.excepthook = hook
    return real


class _ErrorSpy(logging.Handler):
    """只留**消息字符串**的 ERROR 计数器 —— 刻意不留 LogRecord

    留 record 就是 139 那条访问违例的成因: record.exc_info → traceback → 帧 →
    未收尾的 QPainter, 它会**活过**控件的销毁, 之后某次 GC 打到已销毁的 paint
    device 上(审查做 A/B: 保留 record → 死; 不保留 → 活)。
    """

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())   # 只取字符串, 不碰 exc_info


def test_radial_menu_items_follow_the_persona(chat, qapp):
    """⋯ 菜单的**项**必须跟着当前角色色 —— 菜单被缓存, 只在弹出时重刷

    P3C-3c 修的真缺陷: _radial_menu 缓存在 chat_view 上(只建一次), 而项的内联
    样式表是构造那一刻的角色色 → 开过一次菜单(银狼)再切流萤, 盘底 paintEvent
    每次重绘取令牌已是青色、各项还是银狼紫(当时菜单有 5 项) —— 正是本轮要杀的
    "同一屏两套色", 且原先零门禁覆盖。修法: 项样式收成 item_qss(tok) 单出口,
    popup() 时逐项重刷。项数由调用方给, 本用例自己只加一项(与 chat_view 的
    ⋯ 溢出菜单装几项无关)。

    门禁取"切角色 → 再开一次 → 项的样式表里是新角色色(且旧色已不在)"。
    期望色**一律从 resolved_tokens() 推导**(不写死角色键/模式 —— 那种写法把"当前
    是深色档"当成了隐式前提)。

    已知残余(不在本用例覆盖): 菜单**开着时**切角色不会即时跟随(见 popup 的边界说明)。
    """
    import sys
    from PyQt6.QtCore import QPoint
    from src.gui import styles
    from src.gui.radial_menu import RadialMenu
    real_hook = None
    menu = None
    try:
        # 钩子与控件都在 try 内建立(构造若抛, finally 仍会还原钩子/处置控件)
        real_hook = _nonfatal_excepthook()
        menu = RadialMenu()
        styles.set_persona_accent("silver_wolf")
        old = styles.resolved_tokens()["primary"]
        menu.add_item("🎤", "语音输入", lambda: None)
        menu.popup(QPoint(400, 300))
        assert old in menu._items[0].styleSheet(), "首次弹出就没取到当前角色色"

        styles.set_persona_accent("flare")
        new = styles.resolved_tokens()["primary"]
        assert new != old, "两个角色色相同, 本用例失去意义"
        menu.popup(QPoint(400, 300))
        sheet = menu._items[0].styleSheet()
        assert new in sheet, "切角色后菜单项没跟着换色(项样式表烘死在首次打开那一刻)"
        assert old not in sheet, f"切角色后菜单项还留着旧角色色 {old}"
    finally:
        if real_hook is not None:
            sys.excepthook = real_hook
        if menu is not None:
            _dispose_menu(menu, qapp)
        styles.set_persona_accent("silver_wolf")


def test_radial_menu_item_qss_derives_every_rgba_from_a_token():
    """item_qss 里每个 rgba 的 RGB 都必须来自某个令牌 —— 不是黑

    bg_card 在深色档是字符串 "rgba(255,255,255,0.06)"; color_alpha() 内部走
    QColor(那个串) → 解析失败时 fail-silent 成 (0,0,0,255) → 菜单项底变**纯黑**;
    而"新色在 / 旧色不在"那条门禁照样绿(角色色墨还在)。item_qss 是纯函数, 直接断
    字符串就能拦住, 不必等像素(纯黑与深底在离屏抓帧里不好区分)。

    口径: **按令牌推导**, 不复述实现里的 alpha 常量(那种"写死 95/90"的断言是
    change-detector, 改个 alpha 就红, 却说不出对错)。这里只要求 item_qss 里出现的
    每个 rgba 三元组的 RGB 能在当前令牌里找到同色 —— 退化成黑的 (0,0,0) 找不到,
    而 alpha 怎么调都不影响本断言。
    近黑令牌将来若真的出现(如某个 #010101), 本断言会误红 —— 届时改成"按令牌算出
    期望的 rgba 集合再比"即可(别直接把 (0,0,0) 加进白名单)。
    """
    import re
    from src.gui import design_tokens as dt
    from src.gui.radial_menu import item_qss
    for mode in ("dark", "light"):
        t = dt.resolve("silver_wolf", mode)
        token_rgb = {tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
                     for c in t.values() if isinstance(c, str) and c.startswith("#")}
        found = {tuple(int(x) for x in m) for m in
                 re.findall(r"rgba\((\d+),(\d+),(\d+),", item_qss(t))}
        assert found, f"{mode}: item_qss 里一个 rgba 都没有, 本用例失去意义"
        assert found <= token_rgb, (
            f"{mode}: 这些 rgba 的 RGB 不是任何令牌的颜色(黑 = QColor 解析失败的"
            f"静默退化): {sorted(found - token_rgb)}")


def test_radial_menu_paints_without_raising(chat, qapp, caplog):
    """菜单**渲染**过程不得抛异常 —— 样式表字符串对不上, 只有"画得出来"管这条

    真缺陷(源自更早的 7752165, **不是** P3C-3 引入): paintEvent 里
    `pen.setWidth(1.5)` —— QPen.setWidth 是 **int** 槽(PyQt5/Qt6 一样), 传 float 抛
    TypeError。三层后果: ①它抛在 p.setPen(pen) 之前 → 中心圆的描边**永远画不出来**
    (笔还停在上一次的 Qt.NoPen); ②展开动画期间**每帧**刷一条未捕获异常;
    ③它会留下一个**未收尾的 QPainter**(详见 radial_menu.paintEvent 的 try/finally)。

    做法: popup + 跑事件循环 + grab 一帧, 断"没有任何 ERROR 记录"。**不用 caplog
    的 record 列表断言**: record.exc_info → traceback → 帧 → 未收尾的 QPainter 会被
    它拴住, 活过控件销毁, 之后某次 GC 打到已销毁的 paint device → **访问违例**
    (审查隔离复现 + 本机变异 L 连跑实测: 保留 record 时 5 次里 2 次 exit=139 且
    无 summary)。所以用只留字符串的 _ErrorSpy, 并在收尾前把 pytest 自己保留的
    record 也 clear 掉 —— 目标是"变异时必红且进程活着"。

    关于钩子: 会话里本就已是 app 的非致命钩子(_nonfatal_excepthook 只是显式化,
    它**不**负责防 abort —— 见其 docstring 的立论更正)。

    变异: setWidthF 改回 setWidth(1.5) → 本用例红; 连跑 5 次应为 5/5
    "1 failed / 186 passed"、exit 1、无 139。
    """
    import logging
    import sys
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QApplication
    from src.gui.radial_menu import RadialMenu

    spy = _ErrorSpy()
    logging.getLogger("puresis").addHandler(spy)
    real_hook = None
    menu = None
    try:
        # 钩子与控件都在 try 内建立: 构造本身若抛异常, finally 仍会还原钩子/
        # 移除 handler(否则会把改动泄漏给会话剩余部分)
        real_hook = _nonfatal_excepthook()
        menu = RadialMenu()
        menu.add_item("🎤", "语音输入", lambda: None)
        menu.popup(QPoint(400, 300))         # show → paintEvent
        QApplication.processEvents()
        menu.grab()                           # 再渲染一帧
        QApplication.processEvents()
        assert not spy.messages, (
            f"菜单渲染抛了 {len(spy.messages)} 条异常: " + " | ".join(spy.messages))
    finally:
        logging.getLogger("puresis").removeHandler(spy)
        spy.messages.clear()          # 只留字符串也不留残余引用
        caplog.clear()                # pytest 自己保留的 record 同样会拴住 traceback
        if real_hook is not None:
            sys.excepthook = real_hook
        if menu is not None:
            _dispose_menu(menu, qapp)


def test_avatar_label_paints_without_raising(qapp, caplog):
    """头像**渲染**过程不得抛异常 —— 它是全仓最后一个裸 `p.end()` 的自绘件

    P3C-9 补: `AvatarLabel.paintEvent` 原先没有 try/finally(同文件的 WaveformWidget
    在 P3C-7d 补了、漏了它; 本阶段的字号改动也动过它内部的 px_font 行)。终审实测
    (副本里往它注入 `raise RuntimeError`): **Windows fatal exception 0xc0000374
    (堆损坏) / exit 127 / 无 summary / 零红灯** —— 整套 219 条结果被带走, 后面任何
    门禁都没机会报红; 补上 try/finally 之后才变成"报红且进程活着"。所以本用例是
    那条**变异可红**的门禁。

    形态照 test_radial_menu_paints_without_raising: 只留字符串的 `_ErrorSpy` +
    收尾 clear 掉 pytest 自己保留的 record(record.exc_info 会拴住未收尾的 QPainter,
    活过控件销毁 → GC 访问违例)。钩子只负责把渲染异常变成**可断言的 ERROR 记录**。

    收尾: AvatarLabel 有**类级**弱引用表 + 100ms 共享定时器 ⇒ 必须停表 + clear
    (口径同 chat fixture: 只 clear 不停表, 定时器会对着已销毁的对象继续 tick)。
    """
    import logging
    import sys
    from PyQt6.QtCore import QEvent
    from PyQt6.QtWidgets import QApplication
    from src.gui.chat_widgets import AvatarLabel

    spy = _ErrorSpy()
    logging.getLogger("puresis").addHandler(spy)
    real_hook = None
    av = None
    try:
        real_hook = _nonfatal_excepthook()
        av = AvatarLabel("测", "#6f7bff", size=48)  # P5-T4: color 已必填; 无图分支 = fillRect + px_font
        av.show()                            # show 才有首帧 polish
        QApplication.processEvents()
        av.grab()                            # 渲染一帧
        QApplication.processEvents()
        assert not spy.messages, (
            f"头像渲染抛了 {len(spy.messages)} 条异常: " + " | ".join(spy.messages))
    finally:
        logging.getLogger("puresis").removeHandler(spy)
        spy.messages.clear()          # 只留字符串也不留残余引用
        caplog.clear()                # pytest 自己保留的 record 同样会拴住 traceback
        if real_hook is not None:
            sys.excepthook = real_hook
        if av is not None:
            av.hide()
            av.deleteLater()
            qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        AvatarLabel._instances.clear()
        if AvatarLabel._shared_timer is not None:
            AvatarLabel._shared_timer.stop()
            AvatarLabel._shared_timer = None


def test_send_button_hover_uses_the_solid_hover_token(chat):
    """发送键 hover 底 = 令牌 `bubble_me_stops[1]`, 且契约里那条 :hover 写的就是它

    ⚠️ v3(2026-11-02) 改了配方, 但**判据没变松**: 旧口径断的是"primary_glow 压在
    容器底上的合成值"(v2 的 hover 是 25% 同色光斑, 得算 alpha 合成), v3 的 hover 是
    **不透明实心** ⇒ 期望值退化成令牌本身, 反而更硬(不用猜背后是什么)。

    像素之外还断**规则**: 契约 `#GlassSendBtn:hover` 里那个 background 必须就是令牌。
    只断像素的话, "配色碰巧相等"会伪装成规则正确; 只断规则的话, v3 现在这种
    `[0]==[1]` 同色缺陷会伪装成"规则写了就对"(那条由
    `test_send_button_hover_changes_the_fill` 盯, 现为 xfail)。

    离屏测试里翻 :hover 要用**真指针**(`_pointer_hover`) —— Qt6 起合成 Enter 事件
    推不动 QSS 的 :hover(实测: 翻后像素与式子的期望**逐通道相等**)。

    ⋯/◇ 两只不在这条里断像素, 理由是**本 fixture 没有深底**(不是"两档差 ≈1/255"
    那种含糊说法): 裸 ChatView 是顶层控件, 抓帧的底是调色板 Window 色 #efefef,
    bg_card(6% 白)→bg_hover(10% 白)压在这层浅底上只差 ≈1/255 —— 断不出确定性
    差异。真主窗口的深底上它们差 9/9/7, 所以那两只的 hover 像素门禁放在
    tests/test_chat_theme_switch.py::test_icon_keys_hover_is_token_derived。
    规则级门禁(底 bg_hover / 墨 primary / 边 primary)在 test_glass_decor 里。
    """
    from src.gui import styles
    b = chat.send_btn
    try:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()
        chat.grab()
        t = styles.resolved_tokens()
        base = _px_in(chat, b, 10, b.height() - 10)   # v2: 避开 ↑ 竖笔
        assert _max_channel_delta(base, t["bubble_me_stops"][0]) <= 2, \
            f"前置: 发送键常态底 {base} 就不是角色实心色 {t['bubble_me_stops'][0]}"

        with _pointer_hover(chat, b):
            chat.grab()
            got = _px_in(chat, b, 10, b.height() - 10)   # v2: 同 base 的净空点, 避开 ↑ 竖笔
        # v3: hover 底由 `theme_v3._solid_hover()` 给 —— 两端同色时朝白提 5%
        # （原先是直接取 bubble_me_stops[1]，与 [0] 逐字节同色 ⇒ 没有反馈）。
        # 这里断的是**契约真正写进 :hover 的那个值**，不再假定它等于某个令牌。
        hu = re.search(r"#GlassSendBtn:hover\s*\{([^}]*)\}",
                       chat.input_container.styleSheet())
        hover_bg = re.search(r"background:\s*(#[0-9a-fA-F]{6})", hu.group(1)).group(1) if hu else None
        assert hover_bg and _max_channel_delta(got, hover_bg) <= 2, (
            f"hover 底 {got} != 契约 :hover 声明的 {hover_bg}")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_input_row_children_composite_their_tokens(chat):
    """输入行的半透明契约色必须**真的画在容器上** —— 契约送达的像素级证据

    深色档 bg_card / bg_input 都是 rgba(255,255,255,0.06) 的白纱: 单看像素值什么
    都说明不了(取决于身后是什么), 所以按 alpha 压到**同一帧里量到的**容器像素上
    再比 —— 自校准, 不猜它身后是调色板还是渐变(容器自身也是半透明的)。
    取样条取容器自己的左内边距(12px, 无子控件), 与子控件中心同一 y。

    ⚠️ v3(2026-11-02) 口径变化: 输入框仍是 `bg_input` 的白纱(要合成), 但**图标键
    (`#GlassIconBtn`) 改成了 `background: transparent`** —— 输入行不再给 ⋯/◇ 铺一块
    bg_card, 它们直接露出容器底。所以那两只的期望从"合成 bg_card"变成"== 容器底",
    并加一条**咬合前提**: 容器底与 bg_card 必须差得开(实测 #121316 vs #1A1C20), 否则
    "透明"与"铺了 bg_card"在像素上分不开, 这条断言就退化成了永远成立的空话。
    """
    from PyQt6.QtCore import QPoint
    from src.gui import styles
    try:
        styles.set_persona_accent("silver_wolf")
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            chat.refresh_theme()
            chat.grab()
            t = styles.resolved_tokens()
            c = chat.input_container
            for attr, token_key in (("input_field", "bg_input"),
                                    ("tool_menu_btn", None),
                                    ("image_btn", None)):
                w = getattr(chat, attr)
                mid = w.mapTo(c, QPoint(w.width() // 2, w.height() // 2)).y()
                backdrop = _px_in(chat, c, 6, mid)
                if token_key is None:
                    # v3: 图标键透明 —— 它上面看到的必须**就是**容器底
                    assert _max_channel_delta(t["bg_card"], backdrop) > 2, (
                        f"{mode}/{attr}: 咬合前提不成立 —— 容器底 {backdrop} 与 "
                        f"bg_card({t['bg_card']}) 差不到 2 个通道, 「透明 ⇒ 露出容器底」"
                        f"与「铺了一块 bg_card」在像素上分不开, 本断言会永远成立")
                    got = _px_in(chat, w, 6, w.height() - 7)   # v2: ⋯ 字形带压中心, 采左下净空
                    assert _max_channel_delta(got, backdrop) <= 2, (
                        f"{mode}/{attr}: {got} != 容器底 {backdrop} —— v3 的图标键是 "
                        f"background: transparent, 不该再有自己的一块底")
                    continue
                want = _composite_over(t[token_key], backdrop)
                # v2 胶囊(radius=input 20): x=6 已在圆角外; 顶部净带(边框下、
                # 占位文字字形带上方)才是它的实填充
                got = _px_in(chat, w, w.width() // 2, 5)
                assert _max_channel_delta(got, want) <= 2, (
                    f"{mode}/{attr}: {got} != {token_key}({t[token_key]}) 压在容器底 "
                    f"{backdrop} 上的合成值 {want}")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_char_count_states_come_from_the_contract(chat):
    """字数统计两态取色都来自 #GlassInputHint(超限 = 动态属性 → error)

    QSS 的 color 会落到控件调色板(QPalette::WindowText) —— 离屏平台没有字体,
    墨迹画不出来, 调色板就是"颜色"唯一可断的确定性信号。
    旧代码是往控件上写内联样式表且硬编码 #ff2d78, 与 refresh_theme() 写的常规色
    互为**两个写入者**(P4 登记 10): 切主题时超限态会被按回常规色。
    """
    from PyQt6.QtGui import QPalette
    from src.gui import styles
    try:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()
        t = styles.resolved_tokens()

        def ink():
            assert not chat.char_count.styleSheet(), \
                "字数统计又写回内联样式表了(两个写入者会再分叉)"
            return chat.char_count.palette().color(QPalette.ColorRole.WindowText).name()

        # ⚠️ 比的是**通道差**, 不是字符串: QSS/palette 回给的是 `QColor.name()`
        # (小写 #7b8088), 令牌表里写的是大写(#7B8088) —— 直接 `==` 会假红, 而且那种
        # 假红最坏: 它教人"这个用例靠不住", 于是真出问题时没人信。
        chat.input_field.setPlainText("x" * 10)
        chat.grab()
        assert _max_channel_delta(ink(), t["text_hint"]) <= 2, \
            f"常规态 {ink()} != text_hint({t['text_hint']})"

        chat.input_field.setPlainText("x" * 1700)     # > 2000*0.8 → 超限态
        chat.grab()
        assert _max_channel_delta(ink(), t["error"]) <= 2, \
            f"超限态没切到 error 令牌: {ink()} vs {t['error']}"

        chat.input_field.setPlainText("")             # 两态必须能来回
        chat.grab()
        assert _max_channel_delta(ink(), t["text_hint"]) <= 2, \
            f"回常规态失败: {ink()} vs {t['text_hint']}"
    finally:
        chat.input_field.clear()
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


# ── 结构门禁(AST): 输入行不得有内联样式 · 全文件不得再取旧霓虹色 ──

def test_input_row_has_no_inline_stylesheets():
    """结构门禁(AST): 输入行控件(_INPUT_ROW 全集)的 setStyleSheet 调用计数 == 0

    扫**整文件**(不限构造区段): 内联样式表出现在哪儿都会盖死契约 —— 旧代码里
    字数统计就有一处在 `_update_char_count()`(方法里, 不在构造期), 只扫构造区段
    会漏掉它。两向检查: 表里每个控件名必须仍出现在文件里, 否则选择器失效(改名/
    搬走)会让本门禁静默空转 —— 扫描面即 _INPUT_ROW 那张表(件数不写死在这儿)。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rel = "src/gui/chat_view.py"
    src = open(os.path.join(root, rel), encoding="utf-8").read()
    tree = ast.parse(src)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == "setStyleSheet"):
            continue
        v = f.value
        if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Name) \
                and v.value.id == "self" and v.attr in _INPUT_ROW:
            hits.append(f"{rel}:{node.lineno} self.{v.attr}.setStyleSheet")
    assert not hits, f"输入行控件仍有内联样式表(它声明的属性会就近压过契约): {hits}"
    missing = [a for a in _INPUT_ROW if f"self.{a}" not in src]
    assert not missing, f"扫描面失效: 这些控件名已不在 {rel} 里: {missing}"


# 旧霓虹调色板的准入标记: 必须写在**命中所在行**上(把某处的色号改了却留着标记,
# 或把标记删了, 两种都会红)。
_LEGACY_COLOR_MARK = "neon-ok:"

# 当前唯一获准保留的一处 —— 按「文件 + 行内目标」钉住, 免得白名单被顺手扩大成
# "哪里都能写 neon-ok"。P3C-7 之前的四条里有三条是"声波/思考/通话换色"的范围
# (call_status_label / thinking_label / stop_btn 三处霓虹串), 它们已随那轮改成
# 认领契约(见 _THINKING_ROW_CONTRACTS) ⇒ 这三条必须删掉, 否则"白名单条目被 0 个
# 命中点匹配"会把本条门禁打红(逐项匹配的另一向)。
# 余下这一条 = **缺陷登记**(不是换皮的范围, 也不是单纯的死代码): 搜索高亮那行。
#  P3B-4 之后气泡身上已无内联样式表, 于是 `child.styleSheet()` 实测为 '',
#  `''.replace(...)` 仍是 '' —— _show_search 自那时起**静默失效**(点下去什么都
#  不发生)。改准它要重造高亮口径(契约/动态属性), 属功能修复而非换皮, 本轮只
#  登记不动手。
_LEGACY_ALLOWED_SITES = (
    "src/gui/chat_view.py:border: 2px solid #00e5ff; border-color: #00e5ff;",
)


def test_chat_view_takes_no_legacy_neon_colors():
    """结构门禁(AST): chat_view.py 不得再出现旧霓虹调色板的取色

    三种取色形态都扫(全文件):
      ① 字面色值 #00e5ff / #ff2d78 —— 旧 THEME_NIGHT 的 neon_cyan / neon_pink,
         整屏唯一与角色无关的高饱和色, 正是本轮换皮要顶掉的那批;
      ② 旧 Theme 的属性取色 t.neon_*(AST Attribute)—— `{t.xxx}` 正则扫不到
         f-string 里的函数实参, 那种漏法 P3A-6 踩过一次, 故按 AST 走;
      ③ 旧样式出口 get_neon_button_style() —— **P5-T2 补删**(persona_view 一删
         它就零调用者了)。下面那条仍然留着当**禁令**: chat_view 不许捡回来。

    口径与 pt 门禁同款(**两向 + 逐项匹配**): 每个命中点必须带同行 `neon-ok:` 标记
    且**恰好**对上一条白名单条目(零对上/对上多条都报错), 同时每条白名单条目必须
    被**恰好一个**命中点匹配 —— 顺手扩大白名单、命中点被搬走(白名单过期)、拿命中点
    **换手**, 三种都会红。

    为什么不是"命中数 == 白名单数"(最初就是这么写的, 审查实测可绕): 抄一份白名单
    目标子串到别处、再摘掉原来那处, 总数照样相等 → 假绿。逐项匹配把这条堵死:
    被抄的那条白名单会**匹配到两个命中点**(而它原来那条变成零匹配)。
    已知盲区(启发式而非证明, 收口时再扩):
      · 字符串形式的属性名 `getattr(t, "neon_cyan")`(AST 里是 Constant, 不是 Attribute);
      · 同一个色的别的写法(`rgba(0,229,255,α)` / 三位缩写 `#0ef`)。
    大小写**不是**盲区: 比对前统一 lower()。出口名悬挂那类硬缺陷另有 conftest 的
    session 级检查兜。

    **白名单随 P3C-7 收窄到 1 条**(原四条里三条是声波/思考/通话的霓虹串, 那轮改成
    认领契约后按"逐项匹配"的另一向必须删掉, 否则零命中会把本条打红); 余下那一条是
    **缺陷登记**、不是换皮范围也不是死代码(搜索高亮自 P3B-4 起静默失效, 修它要重造
    高亮载体 ⇒ 归 P5)。**别再往这张表里加条目**: 它现在是"已知缺陷"名单, 不是豁免
    通道 —— 新写霓虹色一律当场红。

    只扫**字面量/调用形态**, 不扫注释: 注释里提一句不该变红(P3B 的 display_stream
    门禁踩过这个假阳性)。docstring 是字符串常量, 所以本文件里别再写这两个色号。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rel = "src/gui/chat_view.py"
    lines = open(os.path.join(root, rel), encoding="utf-8").read().splitlines()
    tree = ast.parse("\n".join(lines))
    legacy_literals = ("#00e5ff", "#ff2d78")
    legacy_exits = ("get_neon_button_style",)
    nested = (ast.Name, ast.Attribute)

    found, bad = [], []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if any(c in node.value.lower() for c in legacy_literals):
                found.append(node.lineno)
        elif isinstance(node, ast.Attribute) and node.attr.startswith("neon_"):
            found.append(node.lineno)
        elif isinstance(node, ast.Call) and isinstance(node.func, nested):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name in legacy_exits:
                found.append(node.lineno)

    # 白名单是**本文件**的(别处文件各扫各的)
    sites = [s for s in _LEGACY_ALLOWED_SITES if s.startswith(rel + ":")]
    used = {s: [] for s in sites}          # 条目 → 命中它的行号(报错时要能直接定位)
    for lineno in found:
        line = lines[lineno - 1]
        site = f"{rel}:{lineno}"
        matched = [s for s in sites if s.split(":", 1)[1] in line]
        if _LEGACY_COLOR_MARK not in line:
            bad.append(f"{site} 未豁免: {line.strip()[:60]}")
        elif len(matched) != 1:
            bad.append(f"{site} 与白名单不是一对一({len(matched)} 条命中): "
                       f"{line.strip()[:60]}")
        else:
            used[matched[0]].append(lineno)
    for site, hit_lines in used.items():
        if len(hit_lines) != 1:
            bad.append(f"白名单条目 {site!r} 被 {len(hit_lines)} 个命中点匹配"
                       f"(必须恰好 1 个): 行 {hit_lines}")
    assert not bad, \
        f"chat_view 里仍有未豁免的旧霓虹取色(白名单: {_LEGACY_ALLOWED_SITES}): {bad}"


# ══════════════════════════════════════════════════════════
#  键盘: 回车发送(2026-09-12 用户实测报障)
# ══════════════════════════════════════════════════════════

@pytest.mark.parametrize("mods, 应发送, 应留字", [
    (None, True, False),          # 回车 = 发送并清空
    ("ctrl", True, False),        # Ctrl+回车 = 发送(spec §快捷键)
    ("shift", False, True),       # Shift+回车 = 换行
])
def test_enter_sends_message(chat, qapp, mods, 应发送, 应留字):
    """回车必须真能发出去 —— 这里原先有两份同名 eventFilter, 后者把前者覆盖了

    Python 后定义者胜, 所以"回车发送"整段是死代码: 实测回车只插了个换行,
    发件数 0、输入框剩 '\\n测试一'(而 placeholder 一直写着 "Enter 发送")。
    QTextEdit 的换行是**控件自身**对未过滤按键的处理, 所以"没发出去"必然
    伴随文本里多一个 '\\n' —— 断言要把这两件事一起钉住, 只查发件数会漏掉
    "事件被吞了但也没换行"这种形态。
    """
    from PyQt6.QtCore import QEvent, Qt
    from PyQt6.QtGui import QKeyEvent
    from PyQt6.QtWidgets import QApplication
    from src.models.chat_message import ChatMessage, ChatSession

    session = ChatSession('keyboard', '键盘发送', '银狼')
    assert chat.chat_manager.storage.save_session(session)
    chat.chat_manager.current_session = session
    chat.sync_draft_session()

    modifier = {"ctrl": Qt.KeyboardModifier.ControlModifier, "shift": Qt.KeyboardModifier.ShiftModifier}.get(mods, Qt.KeyboardModifier.NoModifier)
    sent = []
    chat.message_sent.connect(lambda t: sent.append(t))

    chat.input_field.setPlainText("测试文本")
    QApplication.sendEvent(chat.input_field,
                           QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, modifier))
    qapp.processEvents()

    left = chat.input_field.toPlainText()
    if 应发送:
        assert sent == ["测试文本"], f"回车没发出去(mods={mods}); 输入框剩 {left!r}"
        assert left == "测试文本", "保存确认前必须保留原文"
        submission = chat._pending_submission
        message, _ = chat.chat_manager.storage.commit_user_message(
            session, ChatMessage('user', sent[0]), submission.id)
        chat.submission_saved(submission, message)
        assert chat.input_field.toPlainText() == "", "保存确认后应清空本次输入"
    else:
        assert sent == [], f"该换行却发出去了(mods={mods})"
        assert left.startswith("\n"), f"该换行却既没发送也没换行: {left!r}"


def test_event_filter_survives_construction_window(chat):
    """构造期(过滤器已装 call_status_label, input_field 还没建)不得抛异常

    实测踩过: 合并两份 eventFilter 后, 第二支直接读 self.input_field, 而
    call_status_label 上的安装早于 input_field 创建(前者在状态区那段、后者在
    输入行那段; 原先这里写的是两个行号, 它们随 P3C 几轮改动早已漂移 ⇒ 改成
    相对位置描述, 不再跟着行号过期)
    —— 构造期到达该标签的 polish/paint 事件会让过滤器抛 AttributeError
    (PyQt 把它打到 stderr; 没装自定义钩子的宿主下会直接带走进程 —— 口径见
    tests/conftest.py 顶部那段 P3C-9 更正)。
    """
    from PyQt6.QtCore import QEvent

    real = chat.input_field
    del chat.input_field                    # 复现"那一刻": 属性还没建立
    try:
        assert chat.eventFilter(chat.call_status_label,
                                QEvent(QEvent.Type.Paint)) is False
    finally:
        chat.input_field = real


def test_call_status_click_still_aborts_speaking(chat, qapp):
    """合并 eventFilter 时最容易顺手删掉的一支: 朗读中点状态标签 = 中止朗读"""
    from PyQt6.QtCore import QEvent, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtWidgets import QApplication
    from src.gui.chat_view import CallState

    def _press():
        # Qt6 里**不能**发裸 ``QEvent(QEvent.Type.MouseButtonPress)``: 过滤器放行后
        # 事件进到 QWidget.event(), 那边按类型静态转成 QMouseEvent -> access violation
        # (实测整进程 -1073741819)。必须造真的 QMouseEvent, 且坐标是 QPointF
        # (Qt6 的 QMouseEvent 构造只收 QPointF, 收 QPoint 会 TypeError)。
        return QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(2, 2), QPointF(2, 2),
                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)

    aborts = []
    chat.speak_stop_requested.connect(lambda: aborts.append(1))

    chat.call_state = CallState.IDLE
    QApplication.sendEvent(chat.call_status_label, _press())
    qapp.processEvents()
    assert aborts == [], "没在朗读却发出了中止信号"

    chat.call_state = CallState.SPEAKING
    QApplication.sendEvent(chat.call_status_label, _press())
    qapp.processEvents()
    assert aborts == [1], "朗读中点击状态标签没能中止朗读(eventFilter 被合并时丢了这支)"


# ══════════════════════════════════════════════════════════
#  P3C-6: 键盘 —— Ctrl+1..4 切角色 / Esc 中止朗读 / Ctrl+P toggle
# ══════════════════════════════════════════════════════════

@pytest.fixture
def main_window(qapp, tmp_path, monkeypatch):
    """真实主窗口(离屏), 已 show + 激活 —— 只给本组键盘用例用

    沙箱逐条照 tests/test_smoke_glass.py 的 main_window fixture(完整理由在那里):
    tmp settings.json / chats.db、记忆目录、四个**延迟回调**换空实现(它们走
    QTimer.singleShot, findChildren(QTimer) 停不掉)、子定时器全停、屏线程哨。
    ⚠️ settings 里必须 game_mode_enabled=False: 开着的话一进 __init__ 就起
    ScreenService 常驻线程(对**真实桌面**截图 + OCR)。本组用例只按键, 不碰
    game_mode_button —— 拨它会走 _on_game_mode_toggled → start_screen_monitoring,
    就是 chat fixture 注释里 Task 4 踩过的那条链。

    三份沙箱(tests/test_smoke_glass.py / test_chat_theme_switch.py / 本文件)的延迟
    回调清单**必须逐字一致** —— 由
    tests/test_smoke_glass.py::test_sandbox_patches_every_delayed_callback 与
    main_window 里真实的 QTimer.singleShot(ms, self.<方法>) 比对, 漏一处就红。
    当前那 6 个: _db_health_check / _check_api_health / _configure_gpt_runtime /
    _auto_start_qq_bridge / _update_realtime_info / _start_life_clock。

    **这份与另外两份的分叉清单(如实写全, 别写"唯一差别")**:
      · show + setActiveWindow —— 必需: 窗口级 QShortcut 只在窗口激活时收键, 本组
        用例全用 QTest.keyClick 走这条真路(与 smoke 的 Ctrl+H 用例同口径);
      · 收尾把令牌层归位 —— 本组用例会**真的切角色**(Ctrl+1..4 → _update_persona_ui
        → set_persona_accent), 令牌层是进程级单例, 不归位就漏给同文件后面的像素
        用例与别的测试文件;
      · 收尾清 Toast 的**类级**活跃表 —— 切角色会弹"已切换到 X";
      · 不用 smoke 那份的 resolved_tokens 探针(那是给 Rail 头像环色断言用的);
      · 记忆目录的沙箱**内联**在这份里(另外两份走各自的 _sandbox_memory_dir 助手);
      · 收尾没有 smoke 那份的 `try/except: pass` —— 故意的: 收尾真出问题时不该被
        静默吞掉(这条是改进, 不是分叉, 但两边行为确实不同, 一并写清)。
    (P4 登记项 7 要把这几份沙箱抽成 tests/_mw_sandbox.py —— 落地时这份并过去。)
    """
    import json
    from PyQt6.QtCore import QEvent, QTimer
    from PyQt6.QtWidgets import QApplication
    from src.core import chat_manager as _chat_manager
    from src.gui import main_window as _mw
    from src.models.config import ConfigManager as _ConfigManager
    from src.services.storage_service import StorageService as _StorageService

    (tmp_path / "settings.json").write_text(
        json.dumps({"chat": {"game_mode_enabled": False}}), encoding="utf-8")
    monkeypatch.setattr(_mw, "ConfigManager",
                        lambda *a, **k: _ConfigManager(str(tmp_path / "settings.json")))
    monkeypatch.setattr(_chat_manager, "StorageService",
                        lambda *a, **k: _StorageService(str(tmp_path / "chats.db")))
    # 记忆目录: 本组用例不开记忆抽屉(收抽屉只走 close, 不重建内容), 这一行是给
    # 后来人查沙箱口径时看的 —— 加"开记忆抽屉"的用例时它必须已经在这儿。
    from src.services import memory_service
    mem = tmp_path / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(memory_service, "_memory_dir", lambda: mem)
    for name in ("_auto_start_qq_bridge", "_check_api_health",
                 "_update_realtime_info", "_db_health_check", "_start_life_clock",
                 "_configure_gpt_runtime"):
        monkeypatch.setattr(_mw.MainWindow, name, lambda self: None)

    win = _mw.MainWindow()
    for timer in win.findChildren(QTimer):
        timer.stop()
    assert not getattr(win.chat_manager.screen_service, "is_running", False), \
        "测试里起了屏幕监控线程 —— 它会截图并 OCR 真实桌面"
    win.show()
    qapp.processEvents()
    QApplication.setActiveWindow(win)
    qapp.processEvents()
    yield win
    try:
        win.hide()
        pet = getattr(win, "pet_overlay", None)
        if pet is not None:
            pet.hide()
            # 桌宠是无父顶层窗口: win.findChildren(QTimer) 管不到它的定时器
            for timer in pet.findChildren(QTimer):
                timer.stop()
        for timer in win.findChildren(QTimer):
            timer.stop()
        screen_service = getattr(win.chat_manager, "screen_service", None)
        if screen_service is not None:
            screen_service.stop_monitoring()
        # 类级共享状态不挂在窗口上, 必须显式清(照 smoke/chat fixture 的口径)
        from src.gui.chat_widgets import AvatarLabel
        AvatarLabel._instances.clear()
        if AvatarLabel._shared_timer is not None:
            AvatarLabel._shared_timer.stop()
            AvatarLabel._shared_timer = None
        # Toast 是**类级**活跃表: 切角色成功会弹"已切换到 X"。表里留着已随窗口
        # 销毁的对象, 后来者再弹一条时 _reposition 会去问它的 height()(死壳 →
        # RuntimeError)。与 AvatarLabel 同一笔"类级状态不挂在窗口上"的账。
        from src.gui.toast import ToastWidget
        ToastWidget._active_toasts.clear()
        win.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    finally:
        from src.gui import styles as _styles
        _styles.set_theme("night")
        _styles.set_persona_accent("silver_wolf")


def _pump(app, ms):
    """真的跑一段事件循环 —— 淡出/淡入与抽屉开合只在事件循环里推进"""
    from PyQt6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def _press(win, key, modifier=None):
    """按一次窗口级快捷键

    前置断言照**实测的门槛**写, 不照想当然 —— 按键到不了窗口级 QShortcut 的唯一可
    复现条件是**窗口没显示**(QShortcutMap 的 correctWidgetContext 要求控件可见)。
    实测(离屏)两发:
      · hide() 之后按 Ctrl+2 → 角色没换(彻底无效), 所以这行断言不是装饰: 后人若拿
        _press 写**纯否定**断言("抽屉不该开"), 少了它会恒绿;
      · 而**激活态不是门槛**: 本组用例中间会弹 Toast, 离屏下
        QApplication.activeWindow() 会变成那只 ToastWidget(真机不会 —— Toast 带
        WA_ShowWithoutActivating), 但按键照样到得了(QTest 把事件直接投给控件);
        实测把 activeWindow 显式设成 None 之后按键**仍然生效**。
    所以断言**不能**写成 `win.isActiveWindow()` —— 它既不是真门槛, 又会在 Toast
    弹出之后假红(第一版就是这么写的, 本组用例当场红给它看)。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    assert win.isVisible(), "窗口没显示 —— 窗口级 QShortcut 收不到这次按键(实测)"
    QTest.keyClick(win, key, Qt.KeyboardModifier.NoModifier if modifier is None else modifier)


def _abort_spy(win):
    """收集 speak_stop_requested 的**第二路**订阅 —— 不动真接的那条
    (_on_esc 里那一发照样会走到 voice_service.stop_speaking, 与点状态标签同一条)"""
    seen = []
    win.chat_view.speak_stop_requested.connect(lambda: seen.append(1))
    return seen


def test_ctrl_1_to_4_switches_persona_in_list_order(main_window, qapp):
    """Ctrl+1..4 = 角色列表(PersonaManager)里的第 1..4 位

    主窗口级: 快捷键真的注册在窗口上(QTest 走窗口级 shortcut), 且真的落到既有切换
    路(存档 → 淡出 → chat_manager.switch_persona → _update_persona_ui 唯一漏斗)。
    角色名与顺序都从 persona_manager **现取** —— 写死 "银狼" 就是重言式, 而计划
    明令"不许硬编码角色名"("列表短于 4 个"这条路由末尾那段越界用例覆盖: 实现是
    **早退空操作**, 不是"按可用数量截断"—— 措辞按事实写)。
    """
    from PyQt6.QtCore import Qt
    from src.gui import design_tokens as _dt
    from src.gui import styles

    personas = main_window.persona_manager.get_all_personas()
    assert len(personas) >= 2, "前置: 至少要有两个角色"
    keys = (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4)
    switched = False

    for i, name in enumerate(p.name for p in personas[:4]):
        before = main_window.chat_manager.current_session.persona_id
        _press(main_window, keys[i], Qt.KeyboardModifier.ControlModifier)
        if before != name:
            assert main_window.chat_manager.current_session.persona_id == before, \
                f"Ctrl+{i + 1} 像是同步切完的 —— 切换该走 _animate_persona_transition(淡出后落库)"
            switched = True
        _pump(qapp, 800)                      # 100ms 淡出 + 180ms 淡入 + 余量
        assert main_window.chat_manager.current_session.persona_id == name, \
            f"Ctrl+{i + 1} 没切到角色列表第 {i + 1} 位({name})"
        assert main_window._persona_label.text() == f"// {name}"
        assert main_window.chat_view._current_persona == name
        # 令牌层也跟着走了 = _update_persona_ui 那条漏斗真跑过(只改 session 不改色的
        # 半截皮会在这里红)。期望值由 tokens 的 name→slug 解析给出, 不写死色值。
        assert styles.get_persona_accent() == _dt.resolve_accent(name).key
    assert switched, "前置: 这一轮没发生过真切换(每次都按到了当前角色上?)"

    # 越界: 列表短于 4 个时按 Ctrl+4 是**早退空操作**(不是"按可用数量截断"那种改表
    # 行为 —— 这里什么都不做, 也不 IndexError)
    here = main_window.chat_manager.current_session.persona_id
    main_window._switch_persona_by_index(len(personas))       # 恰好在界外
    main_window._switch_persona_by_index(len(personas) + 2)   # 再远一点
    _pump(qapp, 300)
    assert main_window.chat_manager.current_session.persona_id == here, \
        "越界的 Ctrl+N 把角色切走了?"
    assert main_window._persona_label.text() == f"// {here}"

    # 抽屉开着时 Ctrl+N: 抽屉**不关**(切换 ≠ 导航 —— Ctrl+1..4 与 Ctrl+P 共存的
    # 规则就在这儿), 头部/头像的激活态也跟着留着
    main_window._on_nav_persona(None)
    _pump(qapp, 400)
    assert main_window._persona_drawer.is_open, "前置: 角色抽屉没开起来"
    other_i = next(i for i, p in enumerate(personas[:4]) if p.name != here)
    main_window._switch_persona_by_index(other_i)     # 真切换(不是切到当前角色上)
    _pump(qapp, 900)
    assert main_window.chat_manager.current_session.persona_id == personas[other_i].name
    assert main_window._persona_drawer.is_open, \
        "切角色把抽屉关掉了 —— Ctrl+1..4 是换人, 不是导航(开合归 Ctrl+P/Esc/遮罩)"
    assert main_window._rail_avatar.active, "抽屉还开着, 头像位的激活态却掉了"


def test_rapid_ctrl_digits_land_on_the_last_one(main_window, qapp):
    """淡出途中连按 Ctrl+N: 以**最后一次**为准, 不留半截状态

    切角色是异步的(淡出 100ms 之后才 switch_persona), 而键盘连按比点卡片快得多。
    第二次按下会重入 _animate_persona_transition: setGraphicsEffect 会把第一只
    动画的目标(effect)整个换掉(Qt 删旧的), 且 self._persona_fade_* 被重绑 ——
    第一对动画就此失去引用, 它的 on_faded_out 不会跑。要钉三件事:
      ① 最终角色 = 最后按的那个(不是第一个, 也不是两个都切一半);
      ② 角色头部不留 opacity effect(留了 = 头部永久停在那次淡出的透明度上);
      ③ session / 标题栏标签 / 令牌层(角色色)三者一致 —— 半截皮就是这三者里
         有谁没跟上。
    """
    from PyQt6.QtCore import Qt
    from src.gui import design_tokens as _dt
    from src.gui import styles

    personas = main_window.persona_manager.get_all_personas()
    keys = (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4)
    cur = main_window.chat_manager.current_session.persona_id
    others = [(i, p.name) for i, p in enumerate(personas) if p.name != cur]
    assert len(others) >= 2, "前置: 至少两个不是当前角色的角色"
    (i1, first), (i2, second) = others[0], others[1]
    assert i2 < 4, "前置: 第二个目标得在 Ctrl+1..4 范围内"

    _press(main_window, keys[i1], Qt.KeyboardModifier.ControlModifier)
    _press(main_window, keys[i2], Qt.KeyboardModifier.ControlModifier)     # 淡出途中, 不 pump
    _pump(qapp, 1000)                                     # 两次动画都得跑完

    assert main_window.chat_manager.current_session.persona_id == second, \
        f"连按后停在 {main_window.chat_manager.current_session.persona_id!r}, 不是最后按的 {second!r}"
    assert main_window._persona_label.text() == f"// {second}"
    assert main_window.chat_view._current_persona == second
    assert styles.get_persona_accent() == _dt.resolve_accent(second).key
    assert main_window._persona_header.graphicsEffect() is None, \
        "连按后角色头部还挂着 opacity effect —— 淡入没跑完, 头部会停在半透明上"


def test_esc_stops_speaking_and_leaves_the_drawer_alone(main_window, qapp):
    """Esc 三态之一: 朗读中 → 中止朗读(且**不**顺手收抽屉)

    判据是 chat_view.call_state(计划 Step 1 的"优先/否则"是**二选一**): 朗读中的
    Esc 只发 speak_stop_requested, 收抽屉留给下一次 Esc/点遮罩。
    """
    from PyQt6.QtCore import Qt
    from src.gui.chat_view import CallState

    aborts = _abort_spy(main_window)
    main_window._on_nav_persona(None)             # 顺手开一只抽屉: 它必须留着
    _pump(qapp, 400)
    assert main_window._persona_drawer.is_open, "前置: 角色抽屉没开起来"

    main_window.chat_view.set_call_state(CallState.SPEAKING)
    _press(main_window, Qt.Key.Key_Escape)
    _pump(qapp, 200)

    assert aborts == [1], "朗读中按 Esc 没中止朗读(仍只走收抽屉那条)"
    assert main_window._persona_drawer.is_open, \
        "朗读中的 Esc 把抽屉也收了 —— '优先中止朗读, 否则收抽屉'被写成了两件事都做"


def test_esc_closes_the_open_drawer_when_not_speaking(main_window, qapp):
    """Esc 三态之二: 不在朗读、抽屉开着 → 收掉抽屉(与点遮罩同一条路)"""
    from PyQt6.QtCore import Qt
    from src.gui.chat_view import CallState

    aborts = _abort_spy(main_window)
    main_window.chat_view.set_call_state(CallState.IDLE)
    main_window._on_nav_persona(None)
    _pump(qapp, 400)
    assert main_window._persona_drawer.is_open, "前置: 角色抽屉没开起来"

    _press(main_window, Qt.Key.Key_Escape)
    _pump(qapp, 400)

    assert not main_window._persona_drawer.is_open, "开着抽屉时按 Esc 没收抽屉"
    assert aborts == [], "没在朗读却发了中止信号"
    # 图标栏的激活态也要跟着清(_on_nav_chat 的语义: 什么都没开)
    assert not main_window._rail_avatar.active, "抽屉收了, 但头像位还留着一个激活态"


def test_esc_with_nothing_open_still_returns_to_chat(main_window, qapp):
    """Esc 三态之三: 不朗读、没抽屉 → 仍走"回聊天"(收掉展开的设置面板)

    这里拿设置面板当可观察量: 它是 _on_nav_chat 里除抽屉外唯一会被收掉的东西。
    """
    from PyQt6.QtCore import Qt
    from src.gui.chat_view import CallState

    aborts = _abort_spy(main_window)
    main_window.chat_view.set_call_state(CallState.IDLE)
    main_window.settings_panel.slide_in(main_window.rect())
    qapp.processEvents()
    assert main_window.settings_panel.is_expanded, "前置: 设置面板没展开"

    _press(main_window, Qt.Key.Key_Escape)
    qapp.processEvents()

    assert not main_window.settings_panel.is_expanded, \
        "什么都没有时按 Esc 没回聊天(设置面板没收)"
    assert aborts == [], "没在朗读却发了中止信号"


def test_ctrl_p_toggles_the_persona_drawer(main_window, qapp):
    """Ctrl+P 是 toggle(计划决策 4): 开着再按要收起来, 与 Ctrl+H/Ctrl+G 同构

    旧行为恒开 —— 连按两次第二次毫无反馈(抽屉一直开着)。
    """
    from PyQt6.QtCore import Qt

    _press(main_window, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
    _pump(qapp, 400)
    d = getattr(main_window, "_persona_drawer", None)
    assert d is not None and d.is_open, "Ctrl+P 没打开角色抽屉"

    _press(main_window, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
    _pump(qapp, 400)
    assert not d.is_open, "开着再按 Ctrl+P 没关掉(还是恒开那条 lambda)"
    assert not main_window._rail_avatar.active, "抽屉收了, 但头像位还留着一个激活态"

    # 第三天按下要能再开(关的那半若把状态写坏, 这里会红)
    _press(main_window, Qt.Key.Key_P, Qt.KeyboardModifier.ControlModifier)
    _pump(qapp, 400)
    again = getattr(main_window, "_persona_drawer", None)
    assert again is not None and again.is_open, "关掉之后 Ctrl+P 再也打不开了"


def test_shortcut_reference_panel_lists_the_new_keys():
    """Ctrl+K 那张快捷键表(用户可见的键位文档)必须列出本轮的键

    面板是应用自己"键位是什么"的说明面 —— 新增了键不写进去, 用户永远不知道有
    Ctrl+1..4(spec §4.3 把这几条写在一起; Ctrl+Enter 另外写在需求文档 FR-407)。
    这里只钉"面板里有这条键", 不钉措辞; "每条键都真有实现"由
    test_shortcut_panel_entries_are_backed_by_an_implementation 管。
    """
    from src.gui.ui_enhancements import SHORTCUTS
    keys = [k for entries in SHORTCUTS.values() for k, _ in entries]
    assert any("Ctrl+1" in k and "4" in k for k in keys), \
        f"快捷键面板没列 Ctrl+1..4: {keys}"
    assert any(k.startswith("Esc") for k in keys), f"快捷键面板没列 Esc: {keys}"
    assert "Ctrl+Enter" in keys, \
        f"快捷键面板没列 Ctrl+Enter(需求文档 FR-407 / Task 0 已实现): {keys}"


# 面板键串 → (文件, 令牌, 作用域)。作用域 = "在**哪棵 AST 子树**里找这个键名":
#   "shortcuts"   —— QShortcut(...) 的**键位实参**子树(窗口级快捷键表; 键位形如
#                    `Qt.CTRL + Qt.Key_G` 是 BinOp, 得整棵实参子树地找)
#   "eventFilter" —— ChatView.eventFilter 的**方法子树**(Enter 家族走事件过滤器,
#                    **不是** QShortcut)
# 令牌可给元组: "Ctrl+1..4" 一条面板目对四条实现 ⇒ 四条都得在(少一条就红)。
# 表里带**文件**, 所以某条键将来实现在别的文件时(比如拆到独立模块), 改这张表即可,
# 不必动门禁逻辑、更不该把它错标成幽灵。
# **独立字面表**(不从面板反查、也不从实现推导): 面板加了新键而没进这张表, 下面
# unknown 那步就红 —— 逼着加键的人先核"它到底有没有实现", 而不是照抄一行文档了事。
_PANEL_KEY_BACKING = {
    "Ctrl+T": ("src/gui/main_window.py", "Key_T", "shortcuts"),
    "Ctrl+H": ("src/gui/main_window.py", "Key_H", "shortcuts"),
    "Ctrl+P": ("src/gui/main_window.py", "Key_P", "shortcuts"),
    "Ctrl+K": ("src/gui/main_window.py", "Key_K", "shortcuts"),
    "Ctrl+N": ("src/gui/main_window.py", "Key_N", "shortcuts"),
    "Ctrl+F": ("src/gui/main_window.py", "Key_F", "shortcuts"),
    "Ctrl+G": ("src/gui/main_window.py", "Key_G", "shortcuts"),
    "Ctrl+Shift+Del": ("src/gui/main_window.py", "Key_Delete", "shortcuts"),
    "Ctrl+1..4": ("src/gui/main_window.py",
                  ("Key_1", "Key_2", "Key_3", "Key_4"), "shortcuts"),
    "Esc": ("src/gui/main_window.py", "Key_Escape", "shortcuts"),
    "Enter": ("src/gui/chat_view.py", "Key_Return", "eventFilter"),
    "Shift+Enter": ("src/gui/chat_view.py", "Key_Return", "eventFilter"),
    "Ctrl+Enter": ("src/gui/chat_view.py", "Key_Return", "eventFilter"),
}

# 已登记无实现(键 → 凭据)。面板里写着("按住说话（需开启）"), 而全仓 grep 只有面板
# 那一行本身: 无 Caps Lock / GetAsyncKeyState / VK_CAPITAL / push-to-talk。
# 旧条目, 本轮不修(P4 登记)。
_PANEL_GHOSTS = {
    "Caps Lock": "全仓无实现(只此一行文字), 旧条目 — P4 登记",
}


def _qt_key_attrs(path, scope):
    """某一作用域里**真实使用**的 Qt 键名集合(AST 取属性 —— 注释/字符串里提一句不算)

    scope="shortcuts": 只收 QShortcut(...) 键位实参子树里的键名(照
    test_ctrl_g_points_at_a_live_inline_game_key 的取法)。
    scope="eventFilter": 只收**类里名为 eventFilter 的那个方法**的子树 —— 不是整个
    文件。上一版按整文件扫, 于是"chat_view.py 里出现过 Key_Return"就算过, 三条 Enter
    条目又共用同一个键名 ⇒ 退化成存在性检查; 收进方法子树后, 至少不会把别处的
    Key_Return(比如某个对话框的)当成 Enter 发送的实现。
    """
    import ast
    tree = ast.parse(open(path, encoding="utf-8").read())
    if scope == "shortcuts":
        roots = [arg for node in ast.walk(tree)
                 if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                     and node.func.id == "QShortcut")
                 for arg in node.args]
    elif scope == "eventFilter":
        roots = [node for node in ast.walk(tree)
                 if isinstance(node, ast.FunctionDef) and node.name == "eventFilter"]
    else:
        raise AssertionError(f"未知作用域 {scope!r}(只认 shortcuts / eventFilter)")
    return {n.attr for root in roots for n in ast.walk(root)
            if isinstance(n, ast.Attribute) and n.attr.startswith("Key_")}


def test_shortcut_panel_entries_are_backed_by_an_implementation():
    """面板里每条键都要有实现方 —— 防"幽灵条目"(反面教材: Caps Lock)

    实测(规格审查发现, 本轮复核: 全仓 grep 只有面板那一行本身): 面板写着
    ("Caps Lock", "按住说话（需开启）"), 而搜不到 Caps Lock / GetAsyncKeyState /
    VK_CAPITAL / push-to-talk 的任何实现 —— 用户照着按, 什么都不会发生。
    旧断言只钉"面板里有某几条键", 钉不住"面板里每条都真存在"。
    这条反向核: 面板每条键 → 实现处的 Qt 键名(独立字面表见上)。

    **本门禁约束实现形状**: 键位必须**内联在 QShortcut 的实参子树里**(或 eventFilter
    方法里), 否则扫不到 —— 这正是上一轮把 Ctrl+1..4 从 for 循环改写成四条显式
    QShortcut 的原因(循环里键名藏在 enumerate 的元组里)。同理, Ctrl+1..4 与三条
    Enter 都是"一条面板目 + 多条实现/共用键名"的形态, 本门禁只核**键名存在**。

    已知边界(不夸大): ① 不核修饰键分支的语义 —— 把 Ctrl+Enter 改成"Ctrl 不发送"
    本门禁**不会**红(那由 Task 0 的行为用例 test_enter_sends_message 三态参数化管);
    ② 同一键名出现在另一个无关的 QShortcut 里也能过; ③ 面板键**必须逐条**进
    _PANEL_KEY_BACKING 或 _PANEL_GHOSTS(没分类直接红)。
    """
    import os
    from src.gui.ui_enhancements import SHORTCUTS

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    panel = [k for entries in SHORTCUTS.values() for k, _ in entries]

    classified = set(_PANEL_KEY_BACKING) | set(_PANEL_GHOSTS)
    unknown = sorted(set(panel) - classified)
    assert not unknown, (
        f"面板里出现了没分类的键 {unknown} —— 先核它有没有实现, 再决定进"
        f"_PANEL_KEY_BACKING(带文件/键名/作用域)还是 _PANEL_GHOSTS(带凭据)")

    # 幽灵是**逃生门**, 加护栏: 凭据必须逐条给, 且条数写死在这里 —— 想再登记一条
    # 幽灵, 必须同时改这个数字(= 走一次显式、可被 review 看见的动作), 不能靠
    # `_PANEL_GHOSTS["新键"] = ""` 一行让门禁闭嘴。
    assert len(_PANEL_GHOSTS) == 1, (
        f"幽灵条目变成 {len(_PANEL_GHOSTS)} 条: {sorted(_PANEL_GHOSTS)} —— "
        f"先确认真没有实现, 并把这里的计数一并改掉(这是故意的摩擦)")
    assert all(reason.strip() for reason in _PANEL_GHOSTS.values()), \
        f"幽灵条目必须带凭据(为什么判定它没有实现): {_PANEL_GHOSTS}"

    cache = {}

    def _tokens(rel, scope):
        key = (rel, scope)
        if key not in cache:
            cache[key] = _qt_key_attrs(os.path.join(root, rel), scope)
        return cache[key]

    missing = []
    for panel_key, (rel, tokens, scope) in _PANEL_KEY_BACKING.items():
        if panel_key not in panel:
            continue
        if isinstance(tokens, str):
            tokens = (tokens,)
        found = _tokens(rel, scope)
        missing += [f"{panel_key} → {t}({rel} 的 {scope})"
                    for t in tokens if t not in found]
    assert not missing, f"面板列了但实现里找不到的键: {missing}"


# ══════════════════════════════════════════════════════════
#  P3C-4: 工具组按断点显示(消费 visible_input_tools)
# ══════════════════════════════════════════════════════════

# 断点键 → ChatView 属性。**独立于实现写一份字面表**(不从 _tool_buttons 反查):
# 拿被测实现当期望值就是重言式 —— 键名与属性被换错时两边会一起错。
_TOOL_ATTRS = {"mic": "voice_btn", "call": "call_btn", "game": "game_mode_button",
               "pet": "pet_btn", "more": "tool_menu_btn", "send": "send_btn"}


def _shown_tools(chat):
    """当前在布局里显示的工具键集合

    用 isHidden() 而不是 isVisible(): 后者把祖先的显示态也算进去, 而 chat fixture
    的视图从未 show() 过 → 六个键一律 isVisible()==False, 断言会变成恒真。实测
    (离屏): fresh 子控件 isHidden()==False / isVisible()==False; setVisible(False)
    后 isHidden()==True; setVisible(True) 又回 False, 与祖先显示与否无关 —— 它反映
    的正是「自己被显式隐藏」, 即 _relayout_tools 写下的那个状态。
    """
    return {k for k, a in _TOOL_ATTRS.items() if not getattr(chat, a).isHidden()}


def _row_order(chat):
    """输入行里六个工具键的**视觉顺序**(左→右) —— 布局顺序即界面顺序

    隐藏的键仍在布局里(只是不占空间), 所以这条与档位无关: 它是 spec §4.1 写死的
    顺序, 断点只负责显隐, 不得顺手改序。
    """
    by_id = {id(getattr(chat, a)): k for k, a in _TOOL_ATTRS.items()}
    ia = chat.input_container.layout()
    order = []
    for i in range(ia.count()):
        w = ia.itemAt(i).widget()
        if w is not None and id(w) in by_id:
            order.append(by_id[id(w)])
    return order


def test_tool_group_visibility_follows_the_breakpoint(chat):
    """三档各断言一次可见工具集合 —— 生产消费者必须与纯函数逐档对齐(spec §4.2)

    P3A-1 就写好了 `visible_input_tools`, 但直到本任务**零生产消费者**(规则有、
    行为无: 把窗口从 3000px 拖到 700px 界面毫无变化)。这里断的是消费侧: 纯函数
    说谁可见, 布局里就必须恰好那些键在显示。

    期望值**双写**(字面 + 纯函数)是刻意的: 字面表让"窄档只留麦克风+发送"这条
    spec 口径在消费侧也留一份读数(纯函数被改成全量时, 这里与
    tests/test_layout_breakpoints.py 各红一次), 纯函数那一侧则保证消费侧不自己
    另立一套规则(改了纯函数而这里没改 → 也红)。

    另断两件事: ①同档重复调用是空转(返回 False)—— resizeEvent 在拖窗口时每个
    像素都会调, 不空转就是每像素重排一次布局; ②重排**只显隐不重建控件** ——
    控件身份不变 + 开关态活着(麦克风/通话/游戏/宠物都是 :checkable, 重建会把
    用户开着的游戏模式清掉)。
    """
    from src.gui import layout_breakpoints as lb

    literals = {
        lb.MODE_WIDE: ("mic", "call", "game", "pet", "more", "send"),
        lb.MODE_MID: ("mic", "call", "game", "pet", "more", "send"),
        lb.MODE_NARROW: ("mic", "send"),
    }
    assert _row_order(chat) == list(literals[lb.MODE_WIDE]), \
        "输入行工具键的摆放顺序不是 spec §4.1 的 麦克风·通话·游戏·宠物·⋯·发送"

    chat.voice_btn.setChecked(True)          # 开关态: 重排后必须还在
    before = {k: id(getattr(chat, a)) for k, a in _TOOL_ATTRS.items()}
    for mode, want in literals.items():
        assert chat._relayout_tools(mode) is True, f"{mode}: 跨档了却没重排"
        assert lb.visible_input_tools(mode) == want, \
            f"{mode}: 纯函数的档位口径变了(本条与 test_layout_breakpoints 的约定)"
        assert _shown_tools(chat) == set(want), \
            f"{mode}: 显示 {sorted(_shown_tools(chat))} != 应有 {sorted(want)}"
        assert [k for k in _row_order(chat) if k in want] == list(want), \
            f"{mode}: 可见键的相对顺序被搅乱了(断点只管显隐)"
        assert chat._relayout_tools(mode) is False, f"{mode}: 同档又重排了一次(空转失效)"
    assert {k: id(getattr(chat, a)) for k, a in _TOOL_ATTRS.items()} == before, \
        "重排重建了控件(必须是 setVisible 显隐)"
    assert chat.voice_btn.isChecked(), "重排把开关态弄丢了(重建控件的症状)"


def test_tool_group_is_one_run_after_the_input_field(chat):
    """工具组必须是**连续的一段**, 整段落在输入框之后、以发送键收尾

    `_row_order` 只钉"成员与组内相对顺序" —— 把 mic 挪到 chibi 左边(或往组里插一个
    别的控件)它照样绿。而 spec §4.1 那张图是 `输入框 | 🎙 ☎ 🎮 🐾 ⋯ ➤`: 工具组是
    输入框**右侧的一整段**。这条把连续性与两侧边界钉住(变异: 把 mic 移到 chibi
    之前 → 红; 在 pet 与 ⋯ 之间插一只别的键 → 红)。
    """
    ia = chat.input_container.layout()
    idx = {id(ia.itemAt(i).widget()): i for i in range(ia.count())
           if ia.itemAt(i).widget() is not None}
    keys = [getattr(chat, _TOOL_ATTRS[k])
            for k in ("mic", "call", "game", "pet", "more", "send")]
    pos = [idx[id(w)] for w in keys]
    assert pos == list(range(pos[0], pos[0] + len(keys))), \
        f"工具组不是连续的一段(布局位置 {pos}) —— 中间混进了别的控件, 或被打散了"
    assert pos[0] > idx[id(chat.input_field)], \
        f"工具组跑到输入框左边/前面去了(位置 {pos[0]} vs 输入框 {idx[id(chat.input_field)]})"
    assert pos[-1] == max(idx.values()), "输入行最右端不是发送键(工具组之后还有控件)"


def test_narrow_keeps_the_ungoverned_input_affordances(chat):
    """窄档隐藏的**只有**工具组六键: ◇(图片) 与字数统计留在原地

    这是本任务显式定的口径(spec §4.2 的"只留 麦克风+发送"以 §4.1 定义的**工具组**
    为范围, 而那个组的成员就是纯函数的六个键): ◇ 是"发图片"这一撰写动作的入口,
    与发送键同类; 字数统计是输入框的读数, 输入框本身在窄档也不会消失。把它们收进
    "断点隐藏"就得**在纯函数之外再立一套显隐规则** —— 正是这个模块刻意避免的
    "两套真相"。本条把该裁定钉住: 谁要把它们也收起来, 得先改这里的口径。
    """
    from src.gui import layout_breakpoints as lb

    chat._relayout_tools(lb.MODE_NARROW)
    for attr in ("image_btn", "char_count", "input_field"):
        assert not getattr(chat, attr).isHidden(), \
            f"窄档把 {attr} 也收起来了 —— 它不在工具组里(见 docstring 的裁定)"
    assert _shown_tools(chat) == {"mic", "send"}      # 对照: 工具组确实收了


def test_theme_refresh_does_not_resurrect_hidden_tools(chat):
    """refresh_theme() 不得碰工具组显隐 —— 显隐的驱动源只有 resizeEvent 一处

    P3C-3 给 refresh_theme() 划的准入线是"只放 apply_glass(玻璃根) 与非样式来源的
    可见状态重算"; 工具组显隐虽然也属于后者, 但它由**窗口宽度**驱动, 与主题/角色
    无关 —— 并进来就是"切主题会把窄档藏起来的键放回来"(两个写入者, 同一屏两种
    真相)。这条钉住它没被顺手塞进去。
    """
    from src.gui import layout_breakpoints as lb

    chat._relayout_tools(lb.MODE_NARROW)
    try:
        chat.refresh_theme()
        chat.grab()
        assert _shown_tools(chat) == {"mic", "send"}, \
            "refresh_theme() 把窄档藏起来的工具键放回来了(显隐被塞进了刷样式那条路)"
    finally:
        chat._relayout_tools(lb.MODE_MID)


def test_tool_keys_claim_the_checked_contract(chat):
    """四个可勾选工具键是 #GlassIconBtn:checked 的**第一个生产者**

    P3C-3 落地该契约时它只是"账面资产"(没有任何控件会进 :checked); 本任务把
    麦克风/通话/游戏/宠物做成行内 :checkable 键, 才让它第一次真的被生产出来。
    断的是**渲染结果**: 期望值从容器样式表里那条 :checked 规则的 background 声明
    现取(浅色档的光斑是 glass_qss 内部派生的 rgba, 不在令牌表里 —— 复述那个 alpha
    就成了 change-detector), 再按 alpha 压到"同一帧里量到的"容器填充上比。
    离屏平台没有字体 → 圆心只可能是底, 不是墨迹; 而字形键中心本来也不该有边框。
    """
    from PyQt6.QtCore import QPoint
    from src.gui import styles

    checkable = ("mic", "call", "game", "pet")
    # 先断"这四个键真的在输入行里"再取像素: 未挂进容器的控件 mapTo 出来的坐标是
    # 无意义的(无父顶层控件), 拿它去 QImage.pixel() 取像素会**越界读 → 访问违例**
    # (实测: 本用例在实现落地前直接把进程带走, 连红都报不出来)。这条同时是运行时
    # 的契约可达性断言: 不在容器子树里, 契约就到不了它。
    for key in checkable:
        btn = getattr(chat, _TOOL_ATTRS[key])
        assert chat.input_container.isAncestorOf(btn), \
            f"{key} 不在输入行容器里 —— #GlassIconBtn 契约到不了它"
    # 下面 setChecked 会**真的**走 chat_view 的 toggled 处理: game 那只进
    # _on_game_mode_toggled → 屏幕监控。chat fixture 已把那两个手柄换成 no-op
    # (见那里: 不这么换就会有未捕获 AttributeError, 且"给 screen_service 塞 None"
    # 的修法会起真 ScreenService) —— 本用例因此可以放心拨键。
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            chat.refresh_theme()
            chat.grab()
            c = chat.input_container
            sheet = c.styleSheet()
            rule = re.search(r"#GlassIconBtn:checked \s*\{([^}]*)\}", sheet)
            assert rule, f"{mode}: 容器契约里没有 #GlassIconBtn:checked 规则"
            decl = re.search(r"background:\s*([^;]+);", rule.group(1))
            assert decl, f"{mode}: :checked 规则没有 background 声明"
            decl = decl.group(1).strip()
            p = styles.resolved_tokens()["primary"]
            rgb = ",".join(str(int(p[i:i + 2], 16)) for i in (1, 3, 5))
            assert rgb in decl, f"{mode}: :checked 的底 {decl} 不含角色色 RGB({rgb})"
            for key in checkable:
                btn = getattr(chat, _TOOL_ATTRS[key])
                btn.setChecked(True)          # 进 :checked 态(契约的第一个生产者)
                mid = btn.mapTo(c, QPoint(btn.width() // 2, btn.height() // 2)).y()
                backdrop = _px_in(chat, c, 6, mid)
                want = _composite_over(decl, backdrop)
                got = _px_in(chat, btn, 6, btn.height() - 7)   # v2: 字形带压中心, 采左下净空
                assert _max_channel_delta(got, want) <= 2, (
                    f"{mode}/{key}: 选中态的底 {got} != 声明 {decl} 压在容器底 "
                    f"{backdrop} 上的合成值 {want}")
    finally:
        for key in checkable:      # 收尾: 别把开关态留给后面的用例
            getattr(chat, _TOOL_ATTRS[key]).setChecked(False)
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_overflow_menu_keeps_only_what_moved_out(chat, qapp):
    """⋯ 从"五个入口"收成两个(微信/搜索), 且**每次弹出按当前令牌重出样式**仍在

    语音/通话/游戏搬成行内键后, 溢出菜单里再留一份就是同一功能的两个入口(其中
    一个还看不见当前开关态)。这条同时钉住 P3C-3c 修的那个真缺陷没在搬运中丢掉:
    菜单对象被 chat_view 缓存(只建一次), 项的样式表必须由 popup() 按**当前**令牌
    重刷 —— 从 chat_view 这个真实入口进(而不是直接调 menu.popup), 才覆盖得到
    "_show_tool_menu 是否还在走 popup"这件事。
    """
    from src.gui import styles

    menu = None
    try:
        chat._show_tool_menu()
        menu = chat._radial_menu
        labels = {it._label for it in menu._items}
        assert labels == {"搜索消息"}, \
            f"溢出菜单的项变了: {sorted(labels)}(语音/通话/游戏已搬成行内键, 不该再留一份)"
        old = styles.resolved_tokens()["primary"]
        assert old in menu._items[0].styleSheet(), "首次弹出就没取到当前角色色"
        styles.set_persona_accent("flare")
        new = styles.resolved_tokens()["primary"]
        assert new != old, "两个角色色相同, 本用例失去意义"
        chat._show_tool_menu()          # 同一个缓存对象, 再弹一次
        sheet = chat._radial_menu._items[0].styleSheet()
        assert new in sheet and old not in sheet, \
            "再次弹出时菜单项没按当前令牌重刷(重刷入口在搬运中丢了)"
    finally:
        styles.set_persona_accent("silver_wolf")
        if menu is not None:
            _dispose_menu(menu, qapp)
        if hasattr(chat, "_radial_menu"):
            del chat._radial_menu       # 别把顶层窗口留给后面的用例


# ══════════════════════════════════════════════════════════
#  ⋯ 菜单: 永远完整可见 + 有条能走的取消路径(P3C-4 回归)
# ══════════════════════════════════════════════════════════

def test_menu_pos_flips_instead_of_leaving_the_screen():
    """menu_pos(纯函数): 居中放得下就居中, 放不下先翻到锚点另一侧, 再不行内推

    P3C-4 回归的几何核心 —— 表格化, 不需要窗口也不需要屏幕: 真实弹出只是把
    available_geometry(锚点) 与 self.size() 传进来, 几何全在这个纯函数里。

    离屏平台的可用区实测 800×600(下面 avail 就是它)。三档退让的**判据**:
      · 居中放得下 → 原设计(圆盘扣在锚点上);
      · 越界 → 整块翻到锚点另一侧: **不是**简单夹回去 —— 夹回去会让圆盘压住按钮
        自己(右下角的 ⋯ 被自己的菜单盖住, 用户看不见自己点的是哪儿);
      · 另一侧也放不下 → 内推贴边。
    末尾两条是**不变量**断言: 锚点扫过屏内屏外一大片, 圆盘必须始终完整落在可用区
    (含贴边) —— 变异(把 ② 的两处"整块放得下"判据删掉)会在这里红。
    """
    from PyQt6.QtCore import QPoint, QRect, QSize
    from src.gui.radial_menu import menu_pos

    size = QSize(300, 300)
    avail = QRect(0, 0, 800, 600)
    cases = [
        (QPoint(400, 300), QPoint(250, 150), "屏幕中央: 居中扣在锚点上(原设计)"),
        (QPoint(797, 597), QPoint(489, 289), "右下角: 翻到锚点左上 —— 用户现场"),
        (QPoint(3, 3), QPoint(11, 11), "左上角: 翻到锚点右下"),
        (QPoint(797, 300), QPoint(489, 150), "只贴右缘: 只翻水平轴"),
        (QPoint(400, 597), QPoint(250, 289), "只贴下缘: 只翻垂直轴"),
    ]
    for anchor, want, why in cases:
        got = menu_pos(anchor, size, avail)
        assert (got.x(), got.y()) == (want.x(), want.y()), f"{why}: {got} != {want}"

    for x in range(-300, 1100, 17):
        for y in range(-300, 900, 19):
            rect = QRect(menu_pos(QPoint(x, y), size, avail), size)
            assert avail.contains(rect), f"锚点 ({x},{y}) 下圆盘出界: {rect}"

    # 屏比盘还小: 只能贴上界(不变量在此退化, 如实写出来免得被当成漏修)
    tiny = QRect(0, 0, 200, 200)
    assert menu_pos(QPoint(100, 100), size, tiny) == QPoint(0, 0)


def test_overflow_menu_stays_on_screen_and_esc_closes_it(main_window, qapp):
    """⋯ 在窗口右下角弹出后: 圆盘必须**完整**落在屏幕可用区内, 且 Esc 能收掉

    用户现场(P3C-4 引入的回归): ⋯ 从输入行左端搬到右端(紧邻发送键 = 窗口右下角)
    之后, 旧的 `move(center - 150)` 把 300×300 的圆盘**居中扣在按钮上** —— 实测离屏
    800×600 下锚点 (797,597) 时 geometry 是 (647,447,300,300): 落在屏内的只有左下角
    153×153, 两个项全在可见区外(用户看到的"一团黑"); 而当时**没有任何取消路径**
    (Esc 是死代码: 旧窗口标志下菜单拿不到键盘, 点外面也没人管)→ 点不到项也走不掉。

    这条门禁就是"没人断位置"的补票。做法: 挪**真主窗口**(按钮是窗口内的子控件,
    挪窗口才能把它送到角上) → 前置断言"锚点真在角上" → **programmatic click 那只键**
    (覆盖 按钮 → _show_tool_menu → popup 整条接线, 而不是直接调 popup) → 断三条:
      ① geometry ⊆ 可用区(贴边也算);
      ② 菜单处在 Qt 的**弹出态**(activePopupWidget)—— "点外部关闭"就是 Qt 靠这个状态
         自己实现的(官方 QMenu 同款); 离屏平台收不到窗口系统级的外部点击, 所以这条
         只能断状态, 行为那半由 Qt 负责(理由见 RadialMenu.__init__ 的标志说明);
      ③ 按 Esc → isVisible() 为假。

    ⚠️ 前置断言不是装饰: 平台若不肯把窗口挪到那儿, 按钮就落不到角上, 后面三条会
    **因为窗口本来就在屏幕中间而全部成立**(假绿) —— 先钉住"锚点真在角上"。

    变异读数(实测):
      · `self.move(menu_pos(...))` 改回 `center.x() - 150, center.y() - 150` → ① 红
        (实测几何 (647,447,300,300) 对可用区 (0,0,800,600));
      · 标志改回 `Qt.Tool`(即"点外部关闭"那条机制没了)→ ② 红(activePopupWidget 为
        None);
      · 只把 keyPressEvent 的 Esc 分支换成 pass → ③ **仍绿**: Qt 的
        QWidget::keyPressEvent 对 Qt::Popup 窗口自带 "Esc → close()"(实测过),
        所以取消路径有 Qt 与本地各一份, 单删一份不断 —— 这条如实记下, 别把 ③ 当
        成"本地那一支"的门禁。
    """
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication

    win = main_window
    avail = QApplication.primaryScreen().availableGeometry()
    btn = win.chat_view.tool_menu_btn
    off = btn.mapTo(win, btn.rect().center())
    win.move(QPoint(avail.right() - 2, avail.bottom() - 2) - off)
    qapp.processEvents()
    anchor = btn.mapToGlobal(btn.rect().center())
    assert avail.contains(anchor), (
        f"前置条件不成立: ⋯ 没被挪到可用区右下角(锚点 {anchor} 不在 {avail}) —— "
        f"那样后面三条会因为窗口居中而假绿")

    menu = None
    try:
        btn.click()
        qapp.processEvents()
        menu = win.chat_view._radial_menu
        assert menu.isVisible(), "点了 ⋯ 菜单没弹出来(接线断了)"
        assert avail.contains(menu.geometry()), (
            f"圆盘出界: geometry={menu.geometry()} 可用区={avail}(锚点 {anchor})")
        assert QApplication.activePopupWidget() is menu, (
            "菜单没进入 Qt 的弹出态 —— 那样点外部不会关(见 RadialMenu.__init__)")
        QTest.keyClick(menu, Qt.Key.Key_Escape)
        qapp.processEvents()
        assert not menu.isVisible(), "Esc 没能关掉菜单(用户点不到项就走不掉)"
    finally:
        if menu is not None:
            _dispose_menu(menu, qapp)
        if hasattr(win.chat_view, "_radial_menu"):
            del win.chat_view._radial_menu


def test_radial_menu_item_outline_is_visible_in_dark(qapp):
    """深色档下菜单项的**轮廓**必须看得见 —— 用户"一团黑"的可读性那一半

    量法(先合成成真实观感再断): 把菜单 render() 到一张**先填成页面底色**的位图上
    —— WA_TranslucentBackground 的控件 render 时只画自己那几层, 于是位图就是"圆盘
    叠在聊天区上"的结果。然后从项的圆心沿半径向外扫一条射线, 取**相邻采样对比度的
    最大值** = 项边界相对盘底的可见度。射线起点刻意离圆心 12px(不是圆心): 离屏没有
    字体所以字形画不出来, 但换台机器有了字形, 字形墨迹会**抬高**读数 → 变成假绿。

    病因(item_qss 的 docstring 里有全量取色): 项的填充 stop:1 是 overlay_bg@95, 而
    盘底自己就是 overlay_bg@50..80 —— **同一个令牌**, 合成后 ≈1.05:1, 填充无论怎么调
    都贴不出轮廓; 描边是项与盘底之间**唯一**的边界, 而它修前只有 primary@30。

    读数(离屏实测, 页面取 overlay_bg = 最深/最亮的那档, 均为最坏情况):
        修前 border alpha=30  → 深 1.30 / 浅 1.28   ("看不清")
        修后           =120  → 深 3.34 / 浅 2.33
    阈值: 深色档取 **3.0**(WCAG 非文本对比度下限 —— 用户只报了深色档, 也是本用例的
    靶子); 浅色档取 2.0(同一份 QSS 共用一个 alpha, 要浅色档也到 3.0 得再抬到 ~180,
    那是改观感, 不做 —— 如实登记, 见报告)。

    变异: item_qss 的描边 alpha 改回 30 → 本用例红(1.30 < 3.0)。
    """
    from PyQt6.QtCore import QEvent, QPoint
    from PyQt6.QtGui import QColor, QPixmap
    from src.gui import styles
    from src.gui.radial_menu import RadialMenu

    def _lum(c):
        f = lambda v: (v / 255) / 12.92 if v / 255 <= 0.03928 \
            else (((v / 255) + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])

    def _contrast(a, b):
        la, lb = _lum(a), _lum(b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    floor = {"dark": 3.0, "light": 2.0}
    menu = None
    try:
        for mode, need in floor.items():
            styles.set_theme_mode(mode)
            styles.set_persona_accent("silver_wolf")
            page = QColor(styles.resolved_tokens()["overlay_bg"])
            menu = RadialMenu()
            menu.add_item("🔍", "搜索消息", lambda: None)
            menu.add_item("💬", "微信连接", lambda: None)
            menu.popup(QPoint(400, 300))
            _pump(qapp, 700)                  # 展开动画走完, 项才在终点上
            pm = QPixmap(menu.size())
            pm.fill(page)
            menu.render(pm)                   # 合成到不透明页面上 = 真实观感
            img = pm.toImage()
            c = menu._items[0].geometry().center()
            seq = [(lambda p: (p.red(), p.green(), p.blue()))(img.pixelColor(c.x(), c.y() - dy))
                   for dy in range(12, 35)]   # 从项内到盘底, 覆盖描边那 1.5px
            best = max(_contrast(seq[i], seq[i - 1]) for i in range(1, len(seq)))
            assert best >= need, (
                f"{mode} 档下菜单项的轮廓看不清: 边界最大对比度 {best:.2f} < {need} —— "
                f"项的填充与盘底是同一个令牌(合成后几乎同色), 轮廓全靠描边")
            menu._anim_group.stop()
            menu.hide()
            menu.deleteLater()
            qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            menu = None
    finally:
        if menu is not None:
            _dispose_menu(menu, qapp)
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")


def test_pet_key_is_the_toggle_the_pet_never_had(chat):
    """宠物键: 行内可勾选 + 发出 pet_toggled —— 浮层的开合由主窗口接(此前只有 show)

    桌宠的右键菜单里本来只有"隐藏", 没有回来的入口; 行内这只键是第一个**双向**
    开关。ChatView 只负责"用户拨了开关", 真的 setVisible 在 main_window(那边没有
    离屏可用的沙箱, 由 tests/test_smoke_glass.py 的窗口级用例覆盖)。
    """
    seen = []
    chat.pet_toggled.connect(seen.append)
    assert chat.pet_btn.isCheckable() and chat.pet_btn.objectName() == "GlassIconBtn"
    chat.pet_btn.setChecked(True)
    assert seen == [True], f"拨开没发信号: {seen}"
    chat.pet_btn.setChecked(False)
    assert seen == [True, False], f"拨关没发信号: {seen}"
    chat.pet_btn.setChecked(False)                       # 幂等: 不许发重复
    assert seen == [True, False], f"关着的键又发了一次: {seen}"


def test_ctrl_g_points_at_a_live_inline_game_key(chat):
    """Ctrl+G 的落点必须是 chat_view 上的**行内游戏模式键** —— 防 AttributeError 静默

    快捷键表在 main_window 里按 `self.chat_view.<attr>.toggle` 取值(不带括号: 连接
    的那一刻就要拿到 bound method) —— 属性改名/搬走会在**启动期**抛 AttributeError;
    而这一行与另外两只键(wechat_btn / game_chat_btn)名字相近, 最容易顺手换成
    `game_chat_btn`(它只是"游戏聊天模式"的内部开关, 不是屏幕监控那个)。
    这里不按功能键(需要真主窗口 + 会导致真的起屏幕监控线程), 改按 AST 钉结构:
    目标形态 = self.chat_view.<attr>.toggle, <attr> 必须存在、可勾选、且就是
    _tool_buttons 里的 "game" 那一个(于是"按钮换了容器/位置"也会在这里红)。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rel = "src/gui/main_window.py"
    src = open(os.path.join(root, rel), encoding="utf-8").read()
    tree = ast.parse(src)
    slots = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "QShortcut"):
            continue
        # 键位在源码里是 `Qt.CTRL + Qt.Key_G`(BinOp) —— 得整棵实参子树地找,
        # 只看顶层实参类型会一个都匹配不到(实测: slots 为空 → 假红)
        if any(isinstance(n, ast.Attribute) and n.attr == "Key_G"
               for a in node.args for n in ast.walk(a)):
            slots.append(node.args[-1])
    assert len(slots) == 1, f"{rel} 里 Ctrl+G 的 QShortcut 不是恰好一条: {slots}"
    target = slots[0]
    assert isinstance(target, ast.Attribute) and target.attr == "toggle", \
        f"Ctrl+G 的落点不是 .toggle(...) 形态: {ast.dump(target)[:80]}"
    obj, base = target.value, None
    assert isinstance(obj, ast.Attribute), f"Ctrl+G 的落点不是属性形态: {ast.dump(target)[:80]}"
    base, attr = obj.value, obj.attr
    assert isinstance(base, ast.Attribute) and base.attr == "chat_view", \
        f"Ctrl+G 的落点不再是 self.chat_view 上的控件: {ast.dump(target)[:80]}"
    # 落点用**独立字面表**核(_TOOL_ATTRS), 不拿 chat._tool_buttons 当 oracle ——
    # 那个表是被测实现的一部分, 两边一起错就测不出来(本文件里同一个毛病另有一处
    # 教训: "拿被测实现当期望值就是重言式")。
    assert attr == _TOOL_ATTRS["game"], \
        f"Ctrl+G 落到了 chat_view.{attr}, 不是行内的游戏模式键(名字相近的 game_chat_btn?)"
    # 存在性按**实例**断: 这些键是 init_ui 里建的实例属性(不是类属性), 而
    # main_window 那一行取的正是实例上的 bound method —— 它不存在就是启动期
    # AttributeError(连接那一刻就要拿到 bound method, 不带括号)
    assert hasattr(chat, attr), \
        f"Ctrl+G 指向了不存在的 chat_view.{attr}(启动即 AttributeError)"
    btn = getattr(chat, attr)
    assert btn.isCheckable(), f"chat_view.{attr} 不可勾选, Ctrl+G 拨不动它"
    # 落点确实在输入行里(= 行内键, 不是别处同名/近名的控件) —— 用布局核, 不用实现表
    assert chat.input_container.isAncestorOf(btn), \
        f"chat_view.{attr} 不在输入行容器里, Ctrl+G 拨的不是行内那只键"


# ══════════════════════════════════════════════════════════
#  P3C-5: 聊天区底改玻璃 + 限宽 760 居中(消费 CHAT_MAX_WIDTH)
# ══════════════════════════════════════════════════════════

def test_scroll_claims_the_glass_contract(chat):
    """滚动区认领 #GlassScroll 且身上零内联样式表 —— 契约必须真的送到它

    原先 self.scroll 自己挂着 get_scrollable_style()(旧主题平底 bg_gradient_start):
    它自己声明的 background 会以**更近的 depth** 压过玻璃契约里同名那条(机制口径
    P3C-7d 改准: 就近级联覆盖, 不是"截断" —— 判别表见
    tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_cascade_not_truncation),
    又让聊天区底永远停在旧主题口径(切浅色时它读的是与令牌层同步的 styles 当前主题,
    所以不露馅)。迁到玻璃底后: 底由 #GlassScroll 契约给(transparent → 透出主窗口
    渐变), 契约从祖先链上那份带 #GlassScroll 的样式表来。

    这条断的是**来源**(结构): 契约在哪份样式表里 + 滚动区身上不许有 —— 不是
    "像素恰好等于某个色"(值可能恰好不变, 见 tests/test_chat_theme_switch 的说明)。
    像素那半由本文件的白板用例 + 那边真主窗口的聊天区底期望色守着。
    """
    assert chat.scroll.objectName() == "GlassScroll", \
        f"滚动区没认领 #GlassScroll(当前 {chat.scroll.objectName()!r})"
    assert not chat.scroll.styleSheet(), \
        "滚动区仍带内联样式表 —— 它声明的属性会就近压过契约里同名的那条"
    cur = chat.scroll.parentWidget()
    while cur is not None and not cur.styleSheet():
        cur = cur.parentWidget()
    assert cur is not None, \
        "滚动区上方没有任何带样式表的祖先 —— #GlassScroll 送不到它(视口会退回调色板底)"
    assert "#GlassScroll" in cur.styleSheet(), (
        f"#GlassScroll 不在最近的带样式祖先({type(cur).__name__} / "
        f"{cur.objectName()!r})的样式表里 —— 契约到不了滚动区")


def test_message_column_is_centred_and_capped(chat):
    """消息列: 居中包装层 + 限宽 1180; 1600 宽恰好 1180 / 窄窗不超过限宽

    ⚠️ 限宽改过两次, 理由不同, 都留在这里:
      · P3D-1: 760 → 900(spec §4.2 原值; 用户实测"聊天框外的空白占比太大");
      · v3.1: 900 → **1180**(`layout_breakpoints.py` 的注释: 默认窗 1200 − Rail 56
        = 1144 可用, 1180 让消息列"满宽同轴", 单行可读性改由 `MAX_BUBBLE` 520 兜
        —— 这是**设计口径变更**, 不是把断言改到跟实现一样)。
    **判据没变**: 宽档恰好等于限宽 + 居中, 窄档不超过限宽。

    包装层是**纯几何层**(QWidget + QHBoxLayout + 两侧 stretch), 不得带任何样式表
    —— 理由见 test_scroll_and_wrapper_never_carry_a_stylesheet。

    字面 **双写**(与 test_layout_breakpoints 同款): 字面把当前口径的读数留在消费侧,
    纯函数那侧钉住"消费的是它"——改纯函数不改这里(或反过来)都会红。
    """
    from PyQt6.QtCore import QPoint
    from src.gui import layout_breakpoints as lb

    assert lb.CHAT_MAX_WIDTH == 1180, "限宽口径又变了(本门禁的期望值要随之更新)"

    wrap = chat.msg_container.parentWidget()
    assert chat.scroll.widget() is wrap, (
        f"滚动区的 widget 不是居中包装层(是 {type(wrap).__name__})—— 包装层没插进去, "
        f"或消息区被直接挂回了滚动区")
    assert wrap is not chat.scroll, "包装层被省掉了(直接拿滚动区当父)"
    assert wrap.isAncestorOf(chat.msg_container), "msg_container 不在包装层里"
    assert not wrap.styleSheet(), "包装层挂了样式表(它会变成 msg_container 的样式来源)"
    assert chat.msg_container.maximumWidth() == lb.CHAT_MAX_WIDTH

    # 宽档: 视口够宽 → 消息列恰好等于限宽(不被拉伸, 也不被压窄)
    chat.resize(1600, 600)
    chat.grab()          # 离屏下 grab() 那一帧才会把布局激活到位(项目口径)
    assert chat.msg_container.width() == lb.CHAT_MAX_WIDTH, \
        f"1600 宽下消息列 {chat.msg_container.width()}px != 限宽 {lb.CHAT_MAX_WIDTH}"

    # 窄档: 两侧留白必须相等(居中), 且不超过限宽
    chat.resize(900, 600)
    chat.grab()
    w = chat.msg_container.width()
    assert w <= lb.CHAT_MAX_WIDTH, f"900 宽下消息列 {w}px 超过了限宽"
    left = chat.msg_container.mapTo(wrap, QPoint(0, 0)).x()
    right = wrap.width() - left - w
    assert abs(left - right) <= 2, \
        f"消息列没居中: 左留白 {left}px / 右留白 {right}px(wrapper {wrap.width()}px)"


def test_scroll_viewport_is_transparent_behind_the_message_column(chat):
    """视口不得自己画底: 视口内(消息列之内**与**之外)都必须透出身后那一层

    做法: 把 ChatView 渲染进一张**预先填了标记色**的 QImage —— 谁画了底谁就把标记
    色盖掉。⚠️ flags 必须**去掉 DrawWindowBackground**: 默认 flags(与 grab() 同)会
    先把顶层控件按**调色板 Window 色**铺满整张图(#efefef), 于是"视口没画底"与
    "视口按调色板画了底"两种情况量到的是同一个 #efefef —— 判据恒真、区分度为零。
    只画子树(DrawChildren)之后, 谁真画了东西谁才盖得住标记色。

    为什么不在裸视图里直接断"不等于 #efefef": 裸 ChatView 是顶层控件, 它身后
    本来就没有别的东西(抓帧/渲染的兜底就是那块 #efefef 调色板 Window 色), 白板与
    正常两种情况的读数一样。有区分度的那半在真主窗口(底是中央渐变, 与 #efefef 可
    辨): 由 tests/test_chat_theme_switch 的聊天区底期望色守着。

    变异: 删掉滚动区的 #GlassScroll 认领(或给滚动区/它的 widget 一条不透明底)→
    标记色被盖掉 → 红。实测过的两个现场: ①不认领 #GlassScroll → 视口按调色板
    Window 色画; ②包装层没关 autoFillBackground → 滚动区的 widget 按调色板 Window
    色画(QScrollArea.setWidget 会给被滚动的 widget 打开 autoFill)。
    ②**只在裸视图(本用例)量得到**: 真主窗口里包装层继承到的 Window 画刷 alpha=0
    (受 content 的 "background: transparent" 影响)⇒ autoFill 是空操作, 那边三条
    门禁对它无反应。这不是判据失效 —— "纯几何层不该赌环境调色板恰好透明"这条理由
    只有裸视图能变成读数(换宿主/换平台时它是实打实的白板)。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QWidget

    marker = QColor("#ff00ff")
    # ⚠️ 视口必须**比限宽宽**, 否则消息列铺满视口、"列外"那个取样点就没了(下面
    # 的 left > 20 是这条前提的哨)。P3D-1 把限宽提到 900 后, 夹具默认的 900 宽
    # 刚好不再满足它 —— 撑到 1400 恢复前提, 与限宽的具体取值解耦。
    chat.resize(1400, 600)
    chat.grab()                       # 先渲染一帧: 布局与 polish 归位
    img = QImage(chat.size(), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(marker)
    chat.render(img, flags=QWidget.RenderFlag.DrawChildren)

    vp = chat.scroll.viewport()
    left = chat.msg_container.mapTo(vp, QPoint(0, 0)).x()
    y = vp.height() // 2
    assert left > 20, (
        f"消息列左留白只有 {left}px(视口 {vp.width()}px)—— 取样点落在列外就失去意义, "
        f"本用例的前提是视口比限宽宽")
    bad = []
    for name, p in (("视口内·消息列之外", QPoint(max(left // 2, 2), y)),
                    ("视口内·消息列之内", QPoint(left + 6, y))):
        got = QColor(img.pixel(p.x(), p.y())).name()
        if _max_channel_delta(got, marker.name()) > 2:
            bad.append(f"{name} ({p.x()},{p.y()}) = {got} != 身后标记色 {marker.name()}")
    assert not bad, "滚动视口没透出身后那一层(视口/包装层自己在画底): " + "; ".join(bad)


def test_scroll_and_wrapper_never_carry_a_stylesheet():
    """结构门禁(AST): chat_view.py 不得给滚动区 / 居中包装层下发样式表

    两种写法都扫(照 test_input_row_has_no_inline_stylesheets 的口径):
      ① `self.<attr>.setStyleSheet(...)` —— 方法调用形态;
      ② `apply_glass(self.<attr>)` / `setStyleSheet(self.<attr>)` —— 实参形态
         (apply_glass 内部就是 setStyleSheet, 同一个坑换个入口)。

    滚动区: 底由祖先那份契约里的 #GlassScroll 给。它自己挂一份就是"更近的一层",
    P3B-4 在消息行链上实测过症状(气泡底全透) —— 机制是**就近级联覆盖**(裸声明 →
    `*`; 判别表见 tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_
    cascade_not_truncation), 不是"截断来源"。
    包装层: 它是**纯几何层**。包装层挂了样式表就落在比 msg_container 更近的一层上,
    声明的属性压过那份契约。今天 msg_container 自己带着契约(apply_glass), 所以气泡
    还活着, 但"包装层零样式表"是让两条路径同时成立的**唯一**形状; 且带可见底时会
    当场盖住身后的渐变(本文件的白板用例会红)。

    两向检查: 这两个属性名必须仍出现在文件里, 否则扫描面失效会让本门禁静默空转。
    """
    import ast
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    rel = "src/gui/chat_view.py"
    src = open(os.path.join(root, rel), encoding="utf-8").read()
    tree = ast.parse(src)
    guarded = ("scroll", "msg_wrap")
    hits = []

    def _is_guarded_attr(node):
        return (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                and node.value.id == "self" and node.attr in guarded)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = getattr(f, "id", None) or getattr(f, "attr", None)
        if name not in ("setStyleSheet", "apply_glass"):
            continue
        # ① self.<目标>.setStyleSheet(...) —— 方法调用形态(接收者在 f.value)
        recv = getattr(f, "value", None)
        if _is_guarded_attr(recv):
            hits.append(f"{rel}:{node.lineno} self.{recv.attr}.{name}(...)")
            continue
        # ② name(self.<目标>) —— 实参形态(apply_glass/直接 setStyleSheet)
        for arg in node.args:
            if _is_guarded_attr(arg):
                hits.append(f"{rel}:{node.lineno} {name}(self.{arg.attr})")
    assert not hits, f"滚动区/包装层仍有样式下发(会就近压过契约/底会被盖住): {hits}"
    missing = [a for a in guarded if f"self.{a}" not in src]
    assert not missing, f"扫描面失效: 这些控件名已不在 {rel} 里: {missing}"


# ══════════════════════════════════════════════════════════
#  P3C-7: 声波 / 思考 / 通话态去霓虹色
# ══════════════════════════════════════════════════════════
# 换皮前三处的色都是**构造参数**(`PixelLabel("", "#00e5ff", 10)` /
# `PixelButton("■ STOP", "#ff2d78")`)—— 它写进控件自己的内联样式表, 切角色
# 纹丝不动, 正是"构造期烘死"那一类。现在三件套认领玻璃契约(色从 ChatView 这份
# 玻璃根下发), 声波/底纹/加载环是 QPainter 自绘(每帧读令牌)。
_THINKING_ROW_CONTRACTS = {
    "call_status_label": "GlassCallStatus",
    "thinking_label": "GlassThinkingLabel",
    "stop_btn": "GlassStopBtn",
}


def _show_thinking_row(chat):
    """显示思考行 —— 刻意**不走** `_show_thinking()`

    它会挂一个 60 秒的 `QTimer.singleShot(_hide_thinking)`, 而那个回调没有任何
    句柄可以撤: 用例早已结束、控件都销毁了, 60 秒后它对着已删除的 C++ 对象调
    方法(RuntimeError 落在 Qt 回调里 = 静默 abort 的温床)。本用例要的是**渲染**,
    show 三件就够了。
    """
    chat.thinking_row.show()
    chat.stop_btn.show()
    chat._loading_ring.show()


def test_thinking_row_claims_the_contracts(chat):
    """思考行三件套必须认领契约; 子控件零内联 —— 与输入行同款口径

    认领与内联互斥: 控件自己挂的那份样式表落在**更近的一层**, 它声明了的属性会以
    更高优先级压过契约(就近级联覆盖, 不是"截断"; 判别表见 tests/test_smoke_glass.py
    ::test_midlayer_stylesheet_is_near_cascade_not_truncation)。所以三件套身上必须
    零样式表, 色由**玻璃根**下发。
    链上同样不得有中间层: thinking_row 那行 `background: transparent` 夹在 ChatView
    与 thinking_label/stop_btn 之间, 裸声明被解析成 `*` ⇒ 匹配这两个认领控件, 且
    depth 比契约近 ⇒ 压掉契约里同名属性(它是 Task 7 的前置, plan 登记 9)。
    """
    for attr, name in _THINKING_ROW_CONTRACTS.items():
        w = getattr(chat, attr)
        assert w.objectName() == name, \
            f"{attr} 认领的是 {w.objectName()!r}, 期望 {name!r}"
        assert not w.styleSheet(), \
            f"{attr} 仍有内联样式表(它声明的属性会就近压过契约)"
    sheet = chat.styleSheet()
    for name in _THINKING_ROW_CONTRACTS.values():
        assert f"#{name}" in sheet, f"{name} 没从玻璃根(ChatView)下发"
    # 中间层: 从玻璃根到每个控件的那条链上不许有自带样式表的一层
    for attr in _THINKING_ROW_CONTRACTS:
        cur = getattr(chat, attr)
        while cur is not chat:
            assert not cur.styleSheet(), (
                f"{attr} 与玻璃根之间隔着带样式表的 {type(cur).__name__} —— "
                f"契约到不了它")
            cur = cur.parentWidget()


def test_thinking_row_fonts_use_the_px_exit(chat):
    """三件套的字号必须是 **px 口径**(Task 2 的出口) —— P3C-2 那三处 pt 盲区

    sw_decor.PixelLabel/PixelButton 原先用 `_try_mono_font(size)`: 那是
    `QFont(name, size)`, 第二个参数是 **pt** —— 本机 logicalDotsPerInch=120 时
    11pt 按 120/72 换算 ≈18.3px, 而设计意图是 11px。现在走 px_mono_font。
    断 pixelSize 而不是 pointSize: px 出口是 setPixelSize(pixelSize>0 且
    pointSize==-1), pt 口径反过来 —— 改回 _try_mono_font 立刻变红。
    设计值保持原来的 10/11(不在令牌三档里, 硬套会顺手改观感 —— 同径向菜单 16 档
    的裁定), 所以这里逐个点设计值, 不是从令牌表推。
    """
    from src.gui import styles
    from src.gui.design_tokens import scaled_px
    base = styles.get_base_font_size()
    for attr, design in (("call_status_label", 10), ("thinking_label", 11),
                         ("stop_btn", 10)):
        f = getattr(chat, attr).font()
        assert f.pixelSize() == scaled_px(design, base), (
            f"{attr} 的字号不是 px 出口口径(设计值 {design} → 期望 "
            f"{scaled_px(design, base)}px, 实到 pixelSize={f.pixelSize()} / "
            f"pointSize={f.pointSize()})")
    assert chat.stop_btn.font().pixelSize() > 0, "STOP 键回到 pt 口径了"


def test_call_and_thinking_ink_follow_the_tokens(chat):
    """通话状态/思考中的**墨色** = 令牌 primary —— 四角色 × 深浅两档全跑

    换皮前是 neon_cyan(#00e5ff) 与 neon_pink(#ff2d78), 与角色无关。
    离屏平台没有字体 → 墨迹画不出来, 所以断的是"QSS 的 color 落到该控件调色板
    上的解析值"(实测: 契约里的 color 会写进控件的 WindowText, 祖先重下发后跟着
    变) —— 它比"样式表字符串里含某个色号"强: 证明的是**送达**。
    """
    from PyQt6.QtGui import QPalette
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            inks = {}
            for persona in ACCENTS:      # 遍历令牌表: 将来加角色不会静默漏测
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                chat.grab()
                want = styles.resolved_tokens()["primary"]
                for attr in ("call_status_label", "thinking_label"):
                    w = getattr(chat, attr)
                    got = w.palette().color(QPalette.ColorRole.WindowText).name()
                    # 通道差而非字符串: palette 给的是 QColor.name()(小写), 令牌是
                    # 大写 —— `got == want` 是**大小写**在红, 不是颜色在红(2026-11-02
                    # 的第一批失败里这条最典型: 三个用例同一个成因)。
                    assert _max_channel_delta(got, want) <= 2, (
                        f"{mode}/{persona}: {attr} 的墨色 {got} != 令牌 primary {want}")
                inks[persona] = want
            assert len(set(inks.values())) == len(inks), (
                f"{mode}: 四角色的墨色读数不是四份(令牌表重复了?): {inks}")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_stop_button_is_the_error_token(chat):
    """■ STOP 的描边与墨色都取自**令牌 error**(v3「台面」: 停止 = 危险动作)

    ⚠️ 口径变迁: v2 里 STOP 是"角色色描边 + 角色色墨"(点缀色实心家族); v3 把它
    归到 error —— 停止/中断是**危险语义**, 不该跟着角色换色。所以判据从
    "== primary" 换成"== error", 并多断一条**结构**: 契约里那条描边是
    `1px solid rgba(error, .45)`(半透明), 不是实心 —— 半透明描边的像素是
    **合成值**, 所以像素侧按合成公式算, 而不是拿纯 error 去比。

    底取法: 描边只占最外 1px, 内缘第 3 行是按钮自己的透明填充(露出容器底) ⇒
    用同一列的两个点分别当"描边"和"底下垫着什么", 自校准, 不猜容器色。
    """
    from PyQt6.QtGui import QColor, QPalette
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                _show_thinking_row(chat)
                chat.grab()                     # 先渲染一帧: polish 与布局归位
                t = styles.resolved_tokens()
                b = chat.stop_btn
                img = b.grab().toImage()
                cx = b.width() // 2
                top = QColor(img.pixel(cx, 0)).name()
                under = QColor(img.pixel(cx, 3)).name()   # 描边内侧的透明填充 = 容器底
                assert _max_channel_delta(top, under) > 2, (
                    f"{mode}/{persona}: 上缘 {top} 与内部 {under} 同色 —— STOP 没有描边")
                # ⚠️ 判据必须是**合成公式**, 不能是"离 error 比离底更近": 描边是
                # 1px solid rgba(error,.45), 往底色方向混了 55% 之后, 离 error 自然
                # 比离底远(实测 #6c2628: 到 error 134 / 到底 108) —— 那条判据对半透明
                # 墨是反的, 会永远红。改成: 从契约里读出 alpha, 把 error 合成到底上再比。
                sheet = chat.msg_container.parentWidget().styleSheet() or chat.styleSheet()
                rule = re.search(r"#GlassStopBtn \{([^}]*)\}", sheet)
                assert rule, "契约里找不到 #GlassStopBtn 规则 —— 本用例会静默空跑"
                decls = rule.group(1)
                assert "border:" in decls and "rgba(" in decls, (
                    f"{mode}/{persona}: #GlassStopBtn 的描边不是半透明 rgba(...) —— "
                    f"「合成值」这个口径就不成立了: {decls.strip()!r}")
                alpha = float(re.search(r"rgba\([^)]*,\s*([\d.]+)\s*\)", decls).group(1))
                want_edge = _composite(t["error"], under, round(alpha * 255))
                assert _max_channel_delta(top, want_edge) <= 3, (
                    f"{mode}/{persona}: STOP 描边 {top} != error({t['error']}) "
                    f"@{alpha:g} 压在内部底色 {under} 上的合成值 {want_edge} —— "
                    f"描边不再是 error 系")
                ink = b.palette().color(QPalette.ColorRole.ButtonText).name()
                assert _max_channel_delta(ink, t["error"]) <= 2, \
                    f"{mode}/{persona}: STOP 墨色 {ink} != 令牌 error {t['error']}"
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()
        chat._hide_thinking()


def test_pixel_button_glow_uses_the_palette_ink(qapp):
    """自绘 hover 光晕的色**取自控件调色板**(=契约送进来的墨色), 不是自己推令牌

    P3C-7e 的改法: `glow_color()` 读 `palette().color(ButtonText)` —— 契约把
    #GlassStopBtn 的 color 写进那里, 于是光晕与描边**同源**、不可能漂移。
    隔离测法(裸件 + 手工设 ButtonText + 透明底): 光晕压在预填底色上的取样点像素
    恰好 = 该色 20/255 的合成值(实测逐通道相等)。这样"光晕色源"被单独钉住 ——
    聊天区里它总叠在契约的 :hover 背景上, 混着断不出色源。
    改回 `resolved_tokens()["primary"]` 立刻红: 手工设的 #123456 与令牌色不同。

    ⚠️ 两处 Qt6 口径修正, 都是"旧前提悄悄失效"而不是光晕本身变了:
      · **取样点从正中挪到 (6,15)**: Qt6 的离屏平台**会**渲字(旧口径"离屏零字体"
        已不成立), "■ STOP" 的字形正好盖住几何中心, 取到的是墨色 #123456。
      · **show() 之后先补一次 Leave**: Qt6 里窗口一 show 就带进 Enter(`_hover`
        已经是 True), 不先复位的话"未 hover 的常态"根本不存在。
    光晕本身走的是 `PixelButton._hover` 自绘, 与 QSS 的 :hover 无关, 所以这条
    **不需要** `_pointer_hover` 那条真指针通道。
    """
    from PyQt6.QtCore import QEvent
    from PyQt6.QtGui import QColor, QPalette
    from PyQt6.QtWidgets import QApplication
    from src.gui.sw_decor import PixelButton
    b = PixelButton("■ STOP")
    b.setStyleSheet("background: transparent; border: none;")   # 消掉原生底, 只剩自绘层
    pal = b.palette()
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#123456"))
    b.setPalette(pal)
    b.resize(120, 30)
    b.show()
    qapp.processEvents()
    QApplication.sendEvent(b, QEvent(QEvent.Type.Leave))
    qapp.processEvents()
    assert not b._hover, "show() 之后没能回到常态, 本用例的前提(未 hover)不成立"
    assert b.glow_color().name() == "#123456", \
        "光晕色源不是控件调色板(又回去推令牌了?)"
    base = _render_on_marker(b, 120, 30)
    assert QColor(base.pixel(6, 15)).name() == _MARKER, \
        "未 hover 时按钮左侧还是透明的 —— 本用例的前提(隔离自绘层)不成立"
    QApplication.sendEvent(b, QEvent(QEvent.Type.Enter))
    QApplication.processEvents()
    img = _render_on_marker(b, 120, 30)
    got = QColor(img.pixel(6, 15)).name()
    want = _composite("#123456", _MARKER, 20)
    QApplication.sendEvent(b, QEvent(QEvent.Type.Leave))
    qapp.processEvents()
    assert _max_channel_delta(got, want) <= 2, (
        f"hover 光晕 {got} != 调色板墨色 20/255 压底色的合成值 {want}")


def _composite(fg_hex, bg_hex, alpha):
    """fg 以 alpha/255 压到 bg 上的合成值(照 QPainter 的 source-over 口径)"""
    from PyQt6.QtGui import QColor
    fg, bgc = QColor(fg_hex), QColor(bg_hex)
    return "#%02x%02x%02x" % tuple(
        round(getattr(fg, chan)() * alpha / 255
              + getattr(bgc, chan)() * (255 - alpha) / 255)
        for chan in ("red", "green", "blue"))


# 自绘件像素门禁的**已知底色**: 裸 grab() 的画布是未初始化的(裸控件没有底),
# α 很低的图层在那里与噪声同量级 —— 渲到预填这个色的画布上才能逐字节断。
_MARKER = "#00ff00"


def _render_on_marker(widget, w, h, marker=_MARKER):
    """把 widget 的**当前尺寸换成 (w, h)** 后渲到预填 marker 色的画布上

    flags=0: 不画窗口底(否则画布先被窗口背景盖一层, 预填色就没了)。返回整幅
    QImage, 由调用方取点(取样点按各控件的几何算, 见各用例)。
    """
    from PyQt6.QtGui import QColor, QImage
    from PyQt6.QtWidgets import QWidget
    widget.resize(w, h)
    widget.grab()                       # 渲染一帧: 布局/polish 归位
    img = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(QColor(marker))
    widget.render(img, flags=QWidget.RenderFlag(0))
    return img


def test_waveform_bars_follow_the_persona(chat):
    """声波条的**非背景像素主色**必须随角色变 —— 四角色 × 深浅两档

    换皮前渐变端点是算式硬编码(r=0→255, g=229→0, b=255, 即青→品红), 与角色
    无关; 现在是令牌 bubble_me_stops 的两端(已按模式折叠), 每帧读令牌。
    取样点: 第 0 根柱的**柱体正中**(柱底 ratio=0 ⇒ 恰好是第一端点), y 取中心
    上方 10px —— 避开"余辉"(prev 高度从中心向两侧铺)与圆角。
    离屏没有字体不影响本用例(波形是纯几何自绘)。

    30fps 重绘是既有行为, 本用例只把 _bars/_level 钉成确定值(否则取样点会随
    random 抖动) —— 断的是颜色, 不是动画。
    """
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    w = chat.waveform_widget
    w.resize(400, 100)
    bars = len(w._bars)
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            seen = {}
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                tok = styles.resolved_tokens()
                w._level = 1.0
                w._bars = [1.0] * bars
                w._bars_prev = [0.0] * bars      # 余辉不盖中心(见上)
                img = w.grab().toImage()
                cy = w.height() // 2
                bg = QColor(img.pixel(200, 0)).name()        # 柱顶之上 = 背景
                # 两端都采: 只采第 0 根柱的话, "逐柱过渡"那半句没有覆盖
                # (把 stop1 写死成 stop0 也全绿) —— 首柱 ratio=0、末柱 ratio=1。
                bar_w = max(4, (w.width() - (bars - 1) * 3) / bars)
                x_last = int((bars - 1) * (bar_w + 3)) + 2
                for tag, x, stop in (("首柱", 4, 0), ("末柱", x_last, 1)):
                    got = QColor(img.pixel(x, cy - 10)).name()   # 柱体内(非圆角区)
                    want = _composite(tok["bubble_me_stops"][stop], bg, 200)
                    assert _max_channel_delta(got, want) <= 2, (
                        f"{mode}/{persona}: {tag}主色 {got} != 令牌渐变端点 "
                        f"{tok['bubble_me_stops'][stop]}(期望合成 {want}, 背景 {bg})")
                    if stop == 0:
                        seen[persona] = got
            assert len(set(seen.values())) == len(seen), \
                f"{mode}: 四角色的波形主色不是四份 —— '四角色同一个色'即失败: {seen}"
    finally:
        w._level = 0.0
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_bg_grid_tint_follows_the_tokens(chat):
    """底纹色调 = 令牌 primary(alpha 不变) —— **取色出口与渲染像素都断**

    ⚠️ v3(2026-11-02) 现状: `BackgroundGrid` 这个**组件还在**(取色/绘制逻辑完好),
    但**已经没有挂进主窗**了 —— 台面设计不用底纹(v3 的"实心面 + 分隔线"取代了
    玻璃/星空那一层)。所以这条门禁的定位从"主窗视觉规格"降级为"**组件契约**":
    它守着"这个自绘件不许再退回霓虹固有色", 在它被重新挂上任何宿主之前都不会
    变成死码; 主窗里"底纹不参与渲染"由
    `test_chat_view_takes_no_legacy_neon_colors` 与 `MECH` 那侧的可见性断言管。

    P3C-5 之后聊天区视口是透明的, 这层底纹**真的看得见了**(旧皮肤的不透明视口
    把它盖住) —— 于是它那条 `QColor(0, 229, 255, 5)` 也成了露在外面的霓虹遗产。
    处置: 走令牌(取角色色、alpha 保持 5 ⇒ 观感权重不变), 理由是它与 UI 其余
    部分同一口径("激活=角色色"), 而换成中性灰会把"角色专属色"这条唯一真相源
    掰成第二套配色。

    **两条断言缺一不可**(P3C-7d 补第二条): 只断取色出口时, "绘制层改回霓虹青、
    `tint_color()` 一字不改"能全绿绕过 —— 出口对 ≠ 真用它画。
    像素侧: α=5 在**裸 grab** 的画布上(裸控件没有底)与噪声同量级, 所以渲到
    **预填已知底色**的画布上(flags=0 不画窗口底) —— MODE_DOT 的点阵圆心接近全覆盖
    ⇒ 该像素 ≈ primary 以 α5 压到底色上的合成值。**容差 ±1**: 圆心落在像素**角**上,
    实测覆盖率 236/255(92.5%), 现在能逐字节相等靠的是 Qt 把 coverage×alpha 四舍五入
    回 5(qt_div_255(5*236)=5); 覆盖率再掉一点就有效 α=4 ⇒ 两通道各差 1 —— 那种假红
    不该由门禁承担(跟踪环那条没有这个问题: 实测全覆盖, 仍逐字节断)。
    """
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.bg_grid import MODE_DOT, TINT_ALPHA
    from src.gui.design_tokens import ACCENTS
    g = chat.bg_grid
    old_mode = g._mode
    try:
        g.set_mode(MODE_DOT)
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                tok = styles.resolved_tokens()
                c = g.tint_color()
                # 通道差而非字符串(QColor.name() 小写 / 令牌大写) —— 见
                # test_call_and_thinking_ink_follow_the_tokens 里的同一条注
                assert _max_channel_delta(c.name(), tok["primary"]) <= 2, (
                    f"{mode}/{persona}: 底纹色 {c.name()} != 令牌 primary "
                    f"{tok['primary']}")
                assert c.alpha() == TINT_ALPHA, (
                    f"{mode}/{persona}: 底纹 alpha 从 {TINT_ALPHA} 变成 "
                    f"{c.alpha()}(权重变了)")
                img = _render_on_marker(g, 120, 80)
                dot = QColor(img.pixel(24, 24)).name()
                want = _composite(tok["primary"], _MARKER, TINT_ALPHA)
                assert _max_channel_delta(dot, want) <= 1, (
                    f"{mode}/{persona}: 点阵圆心像素 {dot} 偏离期望合成值 {want} "
                    f"超过 ±1 —— 取色口对不代表真用它画")
    finally:
        g.resize(4000, 4000)                  # 还原 chat_view 给的几何
        g.set_mode(old_mode)
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


def test_loading_ring_arc_follows_the_tokens(chat):
    """加载环的弧 = 令牌 emphasis_stops(像素级), 且跟踪环不得是纯黑

    换皮前弧取旧 Theme 的 neon_cyan→neon_pink(与角色无关)。取样点用几何定的:
    渐变是水平线性(cx-r → cx+r), 弧从 3 点钟方向起画 120°, 所以 (cx+r, cy)
    那一点恰好落在渐变的**右端点**上(实测八格逐通道相等)。角度钉在 0: 环有
    30ms 的旋转定时器, 但定时器只在事件循环里推进 —— 设完 _angle 立刻 grab 即可。

    第二条断言防的是令牌**格式契约**那个坑: 深色档的 border/border_soft/
    scrollbar_* 是 `rgba(...)` 串, 只给 QSS 用 —— QColor("rgba(...)") 解析失败且
    **不报错**, 喂给 QPen 会静默画成纯黑(跟踪环原先跟的是旧主题的 border; 改成
    令牌 border 时实测整圈变成 #000000)。断的是 track_color() 这个单出口而不是
    抓帧里的黑像素: "环里没有纯黑"会被**合法的**透明底抓帧误伤(控件没有底时
    grab 出来的画布本身就是黑的), 而这条只认"取色对不对"。

    **跟踪环另断像素**(P3C-7d): 只断出口时, "绘制层改用 QColor(tok['border'])、
    track_color() 一字不改"能全绿绕过 —— 而那颗 rgba 串喂给 QPen 正是上面那个坑。
    取样点 9 点钟方向(裸露的环): 弧从 3 点钟起画 120°(视觉上向上的那半边), 所以
    9 点钟那格是纯跟踪环 ⇒ 恰好 = text_hint 以 α50 压到**预填底色**上的合成值。
    """
    from PyQt6.QtGui import QColor
    from src.gui import styles
    from src.gui.design_tokens import ACCENTS
    from src.gui.sw_decor import RING_TRACK_ALPHA
    ring = chat._loading_ring
    _show_thinking_row(chat)
    try:
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                ring._angle = 0                 # 定时器不在事件循环里 → 角度就钉住了
                img = _render_on_marker(ring, 28, 28)
                tok = styles.resolved_tokens()
                cx, cy = img.width() // 2, img.height() // 2
                r = min(cx, cy) - 4
                got = QColor(img.pixel(cx + r, cy)).name()
                want = tok["emphasis_stops"][1]
                assert _max_channel_delta(got, want) <= 2, (
                    f"{mode}/{persona}: 弧的渐变端点 {got} != 令牌 {want}")
                track = ring.track_color()
                assert _max_channel_delta(track.name(), tok["text_hint"]) <= 2 and \
                    track.alpha() == RING_TRACK_ALPHA, (
                    f"{mode}/{persona}: 跟踪环取色 {track.name()}/α{track.alpha()} "
                    f"!= 令牌 text_hint({tok['text_hint']})/α{RING_TRACK_ALPHA}"
                    f"(纯黑 = QColor 解析 rgba 串失败)")
                # 像素侧: 9 点钟方向(弧只占 3 点钟起的 120°)是纯跟踪环
                px = QColor(img.pixel(cx - r, cy)).name()
                want_px = _composite(tok["text_hint"], _MARKER, RING_TRACK_ALPHA)
                assert px == want_px, (
                    f"{mode}/{persona}: 跟踪环像素 {px} != 期望合成值 {want_px} —— "
                    f"取色口对不代表真用它画(改回 QColor(tok['border']) 就会这样)")
    finally:
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()
        chat._hide_thinking()


def test_thinking_and_call_state_paint_without_raising(chat, qapp, caplog):
    """思考行 + 通话态**渲染**不得抛异常 —— 形状照 test_radial_menu_paints_without_raising

    P3C-3 登记 13: 这批自绘件(PixelLabel/PixelButton/NeonRing/WaveformWidget/
    BackgroundGrid)此前没有渲染级覆盖。它们全在"点一下才出现"的面里: 思考行与
    通话态平时是隐藏的, 换色改动若在 paintEvent 里抛(如色值取值写错), 用户要等到
    真发一条消息才看得见 —— 而虚函数里的未捕获异常在**没装钩子**的宿主下会静默
    带走进程(exit 127、无 summary; 口径见 tests/conftest.py 顶部的 P3C-9 更正)。

    ⚠️ **必须用不保留 record 的 _ErrorSpy**(见其 docstring: caplog 保留的
    exc_info → traceback → 帧 会把未收尾的 QPainter 吊过控件销毁 → GC 访问违例)。
    四角色 × 两档全跑: 令牌合成的色若某个角色解析失败, 只测一格会漏。
    """
    import logging
    import sys
    from src.gui import styles
    from src.gui.chat_view import CallState
    from src.gui.design_tokens import ACCENTS

    spy = _ErrorSpy()
    logging.getLogger("puresis").addHandler(spy)
    real_hook = None
    try:
        real_hook = _nonfatal_excepthook()
        for mode in ("dark", "light"):
            styles.set_theme_mode(mode)
            for persona in ACCENTS:
                styles.set_persona_accent(persona)
                chat.refresh_theme()
                _show_thinking_row(chat)                 # 加载环 + 思考中 + STOP
                chat.set_call_state(CallState.SPEAKING)  # 声波 + 通话状态
                chat.grab()                              # 整帧(含底纹那一层)
                qapp.processEvents()
                chat.stop_btn.grab()
                qapp.processEvents()
        assert not spy.messages, (
            f"思考/通话态渲染抛了 {len(spy.messages)} 条异常: "
            + " | ".join(spy.messages))
    finally:
        logging.getLogger("puresis").removeHandler(spy)
        spy.messages.clear()          # 只留字符串也不留残余引用
        caplog.clear()                # pytest 自己保留的 record 同样会拴住 traceback
        if real_hook is not None:
            sys.excepthook = real_hook
        chat.set_call_state(CallState.IDLE)
        chat._hide_thinking()
        styles.set_theme_mode("dark")
        styles.set_persona_accent("silver_wolf")
        chat.refresh_theme()


# ── P3D-1: 气泡吞字(末行落在视口外) ──────────────────────────────────
#
# 用户两次报"气泡吞字"/"最后的字只有半个", 截图里的三句分别显示成
# "（盯着屏幕发" / "？忙去" / "…刷屏"。下面三条**原样取自 data/chats.db**
# (67535/67534/67533), 不当场编 —— 编的句子量不出真实的字宽。
_TAIL_CASES = [
    "（盯着屏幕发呆）",
    "？忙去了？",
    "嗯 你好 你是复读机卡带了吗 半夜搁这儿刷屏呢",
]


def _doc_line_count(bubble):
    """document **实际排出来**的总行数(不是 blockCount: 一个 block 可含多行)"""
    blk = bubble.document().begin()
    n = 0
    while blk.isValid():
        n += blk.layout().lineCount()
        blk = blk.next()
    return n


@pytest.mark.parametrize("text", _TAIL_CASES)
def test_ai_bubble_tail_is_not_clipped(chat, text):
    """AI 气泡的末行必须在视口内 —— 且这几句短文本本该**一行**放下

    根因(实测, 现场脚本 scripts/probe_bubble_clip.py): 构造气泡时手算高度用的是
    `doc.setTextWidth()` 传进去的宽, 而 QTextBrowser 在 resizeEvent 里会把文档宽改成
    **视口宽** = 控件宽 - padding(12×2) - border(1×2), 比手算值窄 2px ⇒ 末字换行,
    而 setFixedHeight 只留了第一行的高度 ⇒ 第二行整行落在视口外, 一个字都看不见。
    CJK 收尾标点不许行首("）""？")会把换行点再往前挪, 一次吞掉两字。

    断的是**结果**(文档高 ≤ 视口高), 不是"有没有调某个函数" —— 换实现也得过。
    """
    chat.clear_messages()
    chat._add_message("assistant", text, "银狼")
    chat.grab()                     # 逼出一次完整布局(离屏平台同样走 resizeEvent)
    b = _bubble_of(chat, "assistant")

    assert _doc_line_count(b) == 1, (
        f"这句本该一行放下, 实际排成 {_doc_line_count(b)} 行: {text!r} "
        f"(控件宽 {b.width()}, 视口宽 {b.viewport().width()})")
    doc_h = b.document().size().height()
    assert b.viewport().height() >= doc_h - 0.5, (
        f"AI 气泡吞字: 文档 {doc_h:.1f}px 高, 视口只有 {b.viewport().height()}px "
        f"⇒ 末行被裁: {text!r}")
    # 反方向也要锁: 高度得**贴着**排版结果。少了这条, 把高度交回 QTextEdit 的默认
    # sizeHint(192) 也照样绿 —— 实测那一档气泡是 138x193(内容只有 36.5px 高)。
    assert b.viewport().height() <= doc_h + 2, (
        f"气泡比内容高出一截: 视口 {b.viewport().height()}px vs 文档 {doc_h:.1f}px "
        f"—— 高度不是按排版结果定的: {text!r}")


def test_ai_bubble_wrapped_lines_are_all_visible(chat):
    """真要换行时, **每一行**都得露出来 —— 末行不许躲在视口外

    这条与上面那条分工: 上面测"不该换行的别换行", 这条测"该换行的别裁行"。
    只修宽度(idealWidth + padding + border)能过上面那条, 但换行档仍会被裁 ——
    必须同时有 AiBubble 的"排完再量"。
    """
    long_text = ("哟 又上线了？这个点还不睡 又熬夜呢？我刚打完一把 你呢 "
                 "别告诉我你又是打了一宿然后现在才想起来找我说话")
    chat.clear_messages()
    chat._add_message("assistant", long_text, "银狼")
    chat.grab()
    b = _bubble_of(chat, "assistant")

    assert _doc_line_count(b) >= 2, "这条本该换行 —— 否则本用例没测到点子上"
    doc_h = b.document().size().height()
    assert b.viewport().height() >= doc_h - 0.5, (
        f"换行档末行仍被裁: 文档 {doc_h:.1f}px / 视口 {b.viewport().height()}px")
    assert b.viewport().height() <= doc_h + 2, (
        f"换行档气泡没贴着内容: 视口 {b.viewport().height()}px / 文档 {doc_h:.1f}px")


def test_user_bubble_text_fits_its_box(chat):
    """用户气泡的可用宽 ≥ 文本宽 —— 末字不许被裁

    用户气泡是 QLabel 且关掉了 wordWrap ⇒ 放不下时是**裁切**(不是省略号),
    所以宽度算错 2px 就是"最后的字只有半个"。可用宽按契约的 padding 12+12 算,
    但字体取**已 polish 的** fontMetrics —— 契约里的 font-size 是控件字体之外
    的第二把尺子, 拿构造时那把量会漏(P3C-2 就是栽在这上面)。
    """
    for text in ("你好", "今晚还打吗 我这边刚上号"):
        chat.clear_messages()
        chat._add_message("user", text, "银狼")
        chat.grab()
        lab = _bubble_of(chat, "user")
        avail = lab.width() - 24            # #GlassUserBubble 的 padding: 10px 12px
        need = lab.fontMetrics().horizontalAdvance(text)
        assert avail >= need, (
            f"用户气泡文本被裁: 可用 {avail}px < 需要 {need}px ({text!r})")


def test_chat_column_fills_most_of_the_window(chat):
    """默认窗口下消息列要占满聊天区 3/4 以上 —— "空白占比太大"的回归门

    P3D-1 之前限宽 760: 1200 的窗口里列只占 66%(两侧各 197px), 用户实测报
    "聊天框外的空白占比太大"。这条按**比例**断, 不盯常量值 —— 改档位只要不把
    空白放回去就仍然绿(常量本身在 tests/test_layout_breakpoints.py 另锁)。
    """
    chat.resize(1200, 750)
    chat.grab()
    area = chat.scroll.viewport().width()
    assert chat.msg_container.width() >= int(area * 0.72), (
        f"消息列 {chat.msg_container.width()}px 只占聊天区 {area}px 的 "
        f"{chat.msg_container.width() / area:.0%} —— 两侧空白又回来了")


def test_user_bubble_height_is_ours_not_the_layouts(chat):
    """用户气泡的高度必须由**我们自己**算(字体高 + 上下内边距), 不能交给布局

    为什么: 布局给的高度来自 polish 时的 sizeHint —— **首次 show 之前(或契约还没
    下发时)拿到的是不含 QSS padding 的那一份**(实测 20px, 而文本要 39px), 文字被
    塞进一个内容区 ≈0 的矩形里, 只剩顶端几个像素 —— 就是用户报的"我的气泡框里最后
    一个字只能显示一半"(现场: 2026-09-12 12:01 截图里那颗正好 20px 高的气泡)。
    这与 AI 气泡那条(P3D-1 的"排完再量")是同一族病: **别让布局/polish 的时序决定
    尺寸**。区别是用户气泡是 QLabel, 高度可以当场算死, 不需要等排版。

    按**值**断而不是按 ≥: 夹具里布局会把这个 label 拉高(实测 143px), 不自己定高
    就必然红 —— 这条守的就是"高度是我们给的"。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QLabel

    chat._add_message("user", "你好", "银狼")
    # ⚠️ 这条必须**真的超过**限宽 640-24=616px(≈48 个全角字)才会走换行档 ——
    # 短了会静默落到单行档, 换行档那半条断言就永远是空转。
    chat._add_message("user", "今晚还打吗 我这边刚上号 你要是也想上就说一声 我们一起排"
                              " 顺便把昨天那局复盘一下 我看你中路那波其实可以早点交技能", "银狼")
    chat.grab()
    labs = [w for w in chat.findChildren(QLabel) if w.objectName() == "GlassUserBubble"]
    assert len(labs) >= 2, f"没找到两条用户气泡(实际 {len(labs)})"
    short, long = labs[-2], labs[-1]
    fm = short.fontMetrics()
    # v3(2026-11-02): padding 从 12/12 变成 `9px 13px` —— 所以**别再钉 20**。
    # 从契约里把纵向 padding 读出来再算: 这样它才是"我们给的 padding 决定的",
    # 而不是"某个版本的数字"。文档里 20 那个数的由来: v2 = 12*2 - 4(INK_SLACK 那套)。
    sheet = chat.msg_container.styleSheet() or chat.styleSheet()
    pad = re.search(r"#GlassUserBubble\s*\{[^}]*padding:\s*(\d+)px", sheet, re.S)
    assert pad, ("契约里找不到 `#GlassUserBubble { … padding: Npx }` —— 高度判据失去"
                 "基准(气泡高度必须由契约的 padding 解释, 而不是一个魔数)")
    vpad = int(pad.group(1))
    assert short.height() == fm.height() + 2 * vpad, (
        f"单行用户气泡高 {short.height()}px != 字体高 {fm.height()} + 2×padding "
        f"{2 * vpad} —— 高度又交给布局了(布局在 polish 前给的是不含 padding 的 sizeHint)")
    assert long.wordWrap(), "这条本该走换行档(否则下面那半条断言是空转)"
    need = fm.boundingRect(0, 0, long.width() - 24, 10000, Qt.TextFlag.TextWordWrap, long._msg_content).height()
    assert long.height() - 2 * vpad >= need, (
        f"换行档用户气泡内容区 {long.height() - 2 * vpad}px < 文本需要 {need}px")


@pytest.mark.parametrize("text", ["你好", "凯尔希你好", "今晚还打吗 我这边刚上号 你要是也想上就说一声"])
def test_user_bubble_leaves_room_for_the_ink(chat, text):
    """用户气泡的宽度必须**为字墨迹留余量**(padding 之外再给 4px)

    机制: QLabel 在**内容区右界**处是直接裁字(不是省略号), 而气泡宽 = advance +
    padding ⇒ 内容区刚好等于 advance; 可墨迹比 advance 宽(字形外溢 + 非整数 DPR 下
    的物理像素取整)。用户报的"右边还是残缺了一点"就是这个 —— 真机实测(125% 缩放 +
    Microsoft YaHei, "你好"): 按 advance 给宽时墨迹只画到第 47 列就断了, 把宽度放到
    advance+4 才画满到第 50 列(自然墨迹宽); 用 QFontMetricsF 的 boundingRect 反而
    会告诉你"25.83 ≤ 26, 够用" —— 所以**不能靠度量自证**, 只能留余量。

    ⚠️ 这条钉在**宽度算式**上, 不是像素上: 离屏测试环境 DPR=1 时根本不裁(裁切只在
    非整数 DPR 出现), 且夹具里 QSS 契约没下发、contentsRect 拿不到 padding。像素级
    的现场在 scripts/probe_user_bubble_ink.py 与 scripts/probe_bubble_render_125.py
    (QT_SCALE_FACTOR=1.25) 里。变异: 去掉 chat_view 的 INK_SLACK → 本条红。
    """
    chat.clear_messages()
    chat._add_message("user", text, "银狼")
    chat.grab()
    lab = _bubble_of(chat, "user")
    fm = lab.fontMetrics()
    want = fm.horizontalAdvance(text) + 24 + 4      # 契约 padding(12+12) + 墨迹余量 4
    assert lab.width() >= want, (
        f"用户气泡宽 {lab.width()}px < advance({fm.horizontalAdvance(text)}) + 24 + 4 "
        f"= {want}px —— 没给墨迹留余量, 末字右侧会被裁: {text!r}")


@pytest.mark.skip(reason=(
    "随 v3「台面」停用(2026-11-02): 桌宠改为**独立浮层**(不进输入行布局), "
    "chat_view 里 `chibi_label` 已 hide() 且不进 QHBoxLayout ⇒ 本用例的前提"
    "(它占着输入行 48px 的槽位、只能靠'淡成透明但不 hide'来不挤动输入框)"
    "整体作废 —— 淡出既不会 hide 也没有槽位可让。桌宠自己的淡入淡出由 "
    "tests/test_pet_animation.py 覆盖。留在这里是为了保留'为什么当初要那样做'的"
    "记录; 若将来桌宠回到布局里, 把这条 skip 摘掉即可复用。"))
def test_pet_fade_out_does_not_reflow_the_input_row(chat, qapp):
    """桌宠淡出**不许**碰输入行的布局 —— 它靠"留在槽位里、只淡成透明"隐身

    `chibi_label` 在输入行的 QHBoxLayout 里, 而 input_field 吃 stretch=1:
    `hide()` 会把那 48px(+8 间距)让给输入框 —— 实测 input_field 由 x=68/w=477
    跳到 x=12/w=533。于是"5 秒无动静就淡出"会变成"用户正打字时文本框当场窜一下"。
    所以 `_fade_out` 收尾**保留效果器**(不透明度停在 0)而**不** hide(): 桌宠看不见,
    槽位不动, 淡回来也不窜。

    这条钉的就是那个取舍 —— 谁把 `hide()` 加回淡出收尾(或把效果器摘了), 这里变红。
    变异: `_fade_out` 收尾接 `self.hide()` → 红。
    """
    from PyQt6.QtCore import QEventLoop, QTimer
    from src.gui import chibi_pet as cp

    pet = chat.chibi_label
    field = chat.input_field
    chat.show()                       # 不 show 则几何**从未被布局算过** —— 比较会空过
    qapp.processEvents()
    assert pet.isVisible(), "前提没成立: 桌宠根本没显示 —— 后面比什么都没意义"
    before = field.geometry()
    assert before.width() > 100, \
        f"前提没成立: 输入框几何还没被布局算过 {before.getRect()}"

    def pump(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    pet._fade_out()
    pump(cp.FADE_OUT_MS + 250)

    assert field.geometry() == before, (
        f"桌宠淡出把输入框挤动了: {before.getRect()} -> {field.geometry().getRect()} "
        f"—— 淡出收尾不该 hide()(它会把这 48px 让给 stretch=1 的输入框)")
    assert pet.isVisible(), \
        "桌宠被 hide() 了 —— 那正是上面那条几何断言的失效点(见 _hide_timer 那段)"
