"""聊天区渲染门禁(P3B)

与 test_smoke_glass.py 的分工: 那个测玻璃组件的通用契约, 这个专测聊天区
(气泡/时间戳/分隔线/加载更多)的**渲染结果**。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt5.QtWidgets import QApplication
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

    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    view = ChatView(manager, cfg)          # 签名是 (chat_manager, config_manager)
    view.resize(900, 600)
    yield view
    view.close()
    view.deleteLater()
    from PyQt5.QtCore import QEvent
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)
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
    from PyQt5.QtGui import QColor, QPixmap
    from PyQt5.QtWidgets import QLabel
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
    from PyQt5.QtWidgets import QWidget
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
    RuntimeError(实测), 且被 logger excepthook 兜住——换掉 hook 就会 abort。
    """
    import weakref
    from PyQt5 import sip
    from PyQt5.QtCore import QEvent
    from src.gui.chat_widgets import AvatarLabel

    chat._add_message("user", "一条消息", "银狼")     # 建出头像
    chat.grab()
    assert AvatarLabel._instances, "没建出头像, 本测试失去意义"

    chat.clear_messages()
    qapp.sendPostedEvents(None, QEvent.DeferredDelete)   # 真的删掉 C++ 对象

    # 直接调 _tick_all —— 定时器回调里抛异常在生产会 abort, 这里必须不抛
    AvatarLabel._tick_all()

    # 表里不该继续留着已经死掉的对象(否则每拍都白跑一遍、且永不释放)
    # 表里存的可能是控件本身, 也可能是 weakref.ref —— 两种形态都算死对象
    def _alive(entry):
        av = entry() if isinstance(entry, weakref.ref) else entry
        return av is not None and not sip.isdeleted(av)

    dead = [e for e in AvatarLabel._instances if not _alive(e)]
    assert not dead, f"_instances 里仍有 {len(dead)} 个已销毁对象"
