"""G-17 · 她换了头像，桌面端必须跟着换

为什么单独一个文件：这条门禁要真的建 QLabel、真的离屏渲染、逐像素比对——
和 ``test_self_image.py`` 里那些纯服务层用例不是一类东西（那个文件不 import Qt）。

口径（设计文档 §7.4 / §11 G-17）：
- 换头像**只换图源**。``setFixedSize(size + 6)``、``scale_pixmap`` 的 dpr 口径、
  圆环半径一个都不许动 —— 所以除了圆形内容区，画面必须逐像素相同。
- 图源优先级：``data/memories/{persona}_self.json`` 的 ``avatar.current`` >
  ``assets/avatars/{pinyin}.png``。
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def _stop_shared_timer():
    """类级共享定时器不挂在任何窗口上，必须显式停掉。

    照 ``tests/test_chat_glass.py`` 的实测口径：**停表才是承重项** —— 遗留的
    100ms 定时器会扰乱后续测试文件（曾实测 segfault）。
    """
    yield
    from src.gui.chat_widgets import AvatarLabel
    AvatarLabel._instances.clear()
    if AvatarLabel._shared_timer is not None:
        AvatarLabel._shared_timer.stop()
        AvatarLabel._shared_timer = None


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """把 persona_self 的数据目录钉到 tmp，绝不碰真实 data/"""
    from src.services import persona_self
    monkeypatch.setattr(persona_self, "data_root", lambda: tmp_path)
    persona_self._AVATAR_CACHE.clear()
    return tmp_path


def _make_png(path, color="#c02040"):
    from PyQt6.QtGui import QColor, QImage
    img = QImage(256, 256, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    assert img.save(str(path)), f"造图失败: {path}"
    return str(path)


def test_g17_gui_avatar_follows_self_json(qapp, isolated):
    """默认走随包素材；她换过之后，同一个人设立刻指向新图，且几何零变化。"""
    from PyQt6.QtGui import QColor
    from src.gui.chat_widgets import AvatarLabel
    from src.services.persona_self import PersonaSelf
    from src.utils.path_utils import project_root

    default_path = AvatarLabel.get_avatar_path("银狼")
    assert default_path == str(
        project_root() / "assets" / "avatars" / "silver_wolf.png")

    new_png = _make_png(isolated / "new_avatar.png")
    PersonaSelf("银狼").set_avatar(
        new_png, "排位赢了，换个头像", source="web")

    assert AvatarLabel.get_avatar_path("银狼") == new_png

    old = AvatarLabel("银", QColor("#00e5ff"), 34, default_path)
    new = AvatarLabel("银", QColor("#00e5ff"), 34, new_png)

    # ── 几何量必须完全一致（G-17 的"只换内容区"）────────────────
    assert old.size() == new.size(), "换头像改了控件尺寸"
    assert old.minimumSize() == new.minimumSize()
    assert old.size().width() == 34 + 6, "setFixedSize(size + 6) 被动了"

    a = old.grab().toImage()
    b = new.grab().toImage()
    assert a.size() == b.size()

    w, h = a.width(), a.height()
    diff = 0
    for y in range(h):
        for x in range(w):
            if a.pixel(x, y) != b.pixel(x, y):
                diff += 1
    # 内容圆区 = π*17² ≈ 908 px，换一张纯色图不可能只差几十个像素
    assert diff > 300, f"换了头像但画面几乎没变（diff={diff}），图源没接上"

    # 四角在圆形裁剪与光晕之外：必须逐像素相同
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        assert a.pixel(x, y) == b.pixel(x, y), f"角点 ({x},{y}) 变了，几何被动了"


def test_g17b_second_switch_is_visible_immediately(qapp, isolated):
    """再换一次要立刻生效 —— 读盘缓存不能把新头像挡住。"""
    from src.gui.chat_widgets import AvatarLabel
    from src.services.persona_self import PersonaSelf

    first = _make_png(isolated / "a.png", "#c02040")
    second = _make_png(isolated / "b.png", "#2040c0")

    PersonaSelf("银狼").set_avatar(first, "第一次换头像")
    assert AvatarLabel.get_avatar_path("银狼") == first

    PersonaSelf("银狼").set_avatar(second, "第二次换头像")
    assert AvatarLabel.get_avatar_path("银狼") == second, "缓存没失效，头像换不动"


def test_g17c_missing_file_falls_back_to_assets(qapp, isolated):
    """记录还在但文件被删了 → 回退随包素材，绝不能返回一个不存在的路径。

    返回不存在的路径不会崩，只会让头像静默变成空白圆环 —— 那种"她忽然没有脸了"
    的故障最难查。
    """
    from src.gui.chat_widgets import AvatarLabel
    from src.services.persona_self import PersonaSelf
    from src.utils.path_utils import project_root

    ghost = str(isolated / "deleted.png")
    PersonaSelf("银狼").set_avatar(ghost, "换了一张随后被删掉的图")
    assert not os.path.exists(ghost)

    assert AvatarLabel.get_avatar_path("银狼") == str(
        project_root() / "assets" / "avatars" / "silver_wolf.png")


def test_g17d_unknown_persona_has_no_avatar(qapp, isolated):
    """映射表里没有、也没换过头像的人设 → None（画内联字形，不是空白）"""
    from src.gui.chat_widgets import AvatarLabel
    assert AvatarLabel.get_avatar_path("不存在的角色") is None


def test_g17e_avatar_pixmap_is_cached_but_not_stale(qapp, isolated):
    """同张图只解码一次；文件一变（她换头像）必须重新解码。

    她换的头像可能是一张 1800×1800 的立绘，而气泡头像是"每条消息建一个"。
    没有缓存时滚一屏就能解码上百遍；缓存失效口径错了则会显示旧脸 —— 两个方向
    都要钉住。
    """
    from PyQt6.QtGui import QColor
    from src.gui import chat_widgets

    path = _make_png(isolated / "cache.png", "#c02040")
    a = chat_widgets.AvatarLabel("银", QColor("#00e5ff"), 34, path)
    b = chat_widgets.AvatarLabel("银", QColor("#00e5ff"), 34, path)
    assert a._pixmap is not None
    assert a._pixmap is b._pixmap, "同一张头像被重复解码"

    # 覆盖成另一张图，并强制一个不同的 mtime —— 缓存必须失效
    _make_png(isolated / "cache.png", "#2040c0")
    os.utime(path, ns=(1, 1))
    c = chat_widgets.AvatarLabel("银", QColor("#00e5ff"), 34, path)
    assert c._pixmap is not None
    assert c._pixmap is not a._pixmap, "文件变了但仍在用缓存里的旧脸"
