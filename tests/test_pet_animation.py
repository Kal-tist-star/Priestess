"""桌宠逐帧动画 —— 门禁

对应本轮做的三件事:
  ① 凯尔希的桌宠从**静态单图**变成 24fps 逐帧动画(帧由 render.js 离线渲出)
  ② **跨动画取景必须共享** —— 否则待机切互动的那一瞬间角色跳大小/跳位置
  ③ 帧拿不到时**必须原样回落静态图** —— assets/ 不进版本库, 全新 clone 上就是没有

断口一律落在**画出来了什么**(标签上那个 pixmap 的像素)和**从哪来**(帧目录),
不断"规则写了什么"(那层全绿而渲染全错, 这个仓发生过多次)。

⚠️ 帧是**测试现造的纯色图**, 不依赖 assets/ —— 那目录被 .gitignore 了, 在全新
clone 上根本不存在。拿它当夹具等于把门禁建在沙子上(本地绿、别处红)。
唯一碰真素材的是最后一条, 且**没有就 skip**。
"""
import json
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


@pytest.fixture(autouse=True)
def _clear_scaled_cache():
    """帧缩放缓存是**模块级**的(见 pet_animation docstring)。用例之间清干净,
    免得"上一个用例的帧"被算进这一个的断言。"""
    from src.gui import pet_animation
    pet_animation._SCALED.clear()
    yield
    pet_animation._SCALED.clear()


# ── 造帧 ────────────────────────────────────────────────────────────────

RED, GREEN, BLUE = "#ff0000", "#00ff00", "#0000ff"


def make_frames(root, model, anim, colors):
    """造 <root>/<model>/<anim>/frame_NNN.png, 每帧一个纯色

    纯色是为了让"现在显示的是第几帧"能用**一个像素**读出来 —— 比 cacheKey 那种
    身份断言更贴"画出来了什么"。
    """
    from PyQt5.QtGui import QColor, QPixmap
    d = root / model / anim
    d.mkdir(parents=True, exist_ok=True)
    for i, c in enumerate(colors):
        pm = QPixmap(8, 8)
        pm.fill(QColor(c))
        assert pm.save(str(d / f"frame_{i:03d}.png")), "造帧失败"
    return d


def shown_color(label):
    """标签上当前 pixmap 左上角的颜色(十六进制小写)"""
    pm = label.pixmap()
    if pm is None or pm.isNull():
        return None
    return pm.toImage().pixelColor(0, 0).name()


def make_pet(qapp, assets_root, persona="凯尔希"):
    """造一只桌宠并把它的素材根指到 assets_root(不动真 assets/)"""
    from src.gui.desktop_overlay import DesktopOverlay
    old = DesktopOverlay.ASSETS_DIR
    DesktopOverlay.ASSETS_DIR = assets_root
    try:
        pet = DesktopOverlay(persona=persona)
    finally:
        DesktopOverlay.ASSETS_DIR = old
    return pet


# ══════════════════════════════════════════════════════════════════════
#  ① 播放器本身
# ══════════════════════════════════════════════════════════════════════

def test_player_advances_and_paints_each_frame(qapp, tmp_path):
    """逐帧推进时, 标签上**真的**换成了下一帧的颜色

    防的是"表在跑但没画"这种假活 —— 只看 is_playing() 是看不出来的。
    """
    from PyQt5.QtWidgets import QLabel
    from src.gui.pet_animation import FramePlayer

    d = make_frames(tmp_path, "m", "Relax", [RED, GREEN, BLUE])
    label = QLabel()
    fp = FramePlayer(label)
    assert fp.set_model(tmp_path / "m", 32)
    assert fp.play("Relax")

    assert shown_color(label) == RED          # 起手第 0 帧
    fp._tick()                                # 直接驱动, 不靠真实时间(避免 flaky)
    assert shown_color(label) == GREEN
    fp._tick()
    assert shown_color(label) == BLUE
    fp._tick()                                # 循环回到第 0 帧
    assert shown_color(label) == RED
    assert d.is_dir()


def test_player_emits_finished_for_non_loop(qapp, tmp_path):
    """非循环动画播完发 finished 并停表; 循环动画不发"""
    from PyQt5.QtWidgets import QLabel
    from src.gui.pet_animation import FramePlayer

    make_frames(tmp_path, "m", "Interact", [RED, GREEN])
    label = QLabel()
    fp = FramePlayer(label)
    fp.set_model(tmp_path / "m", 32)

    seen = []
    fp.finished.connect(seen.append)

    assert fp.play("Interact", loop=False)
    fp._tick()                                # 第 1 帧(末帧)
    assert seen == []
    fp._tick()                                # 越界 ⇒ 发 finished + 停表
    assert seen == ["Interact"]
    assert not fp.is_playing()

    assert fp.play("Interact", loop=True)     # 循环的**不**发
    fp._tick()
    fp._tick()
    assert seen == ["Interact"]
    assert fp.is_playing()


def test_player_does_not_restart_same_animation(qapp, tmp_path):
    """重复播同一个动画**不清零** —— 否则鼠标每次划进划出都把待机动作打断重来"""
    from PyQt5.QtWidgets import QLabel
    from src.gui.pet_animation import FramePlayer

    make_frames(tmp_path, "m", "Relax", [RED, GREEN, BLUE])
    label = QLabel()
    fp = FramePlayer(label)
    fp.set_model(tmp_path / "m", 32)
    fp.play("Relax")
    fp._tick()
    fp._tick()
    assert fp._i == 2

    assert fp.play("Relax")                   # 重入
    assert fp._i == 2, "重入同一动画把进度清零了 —— 待机会被打断重播"
    assert shown_color(label) == BLUE


def test_player_missing_animation_returns_false(qapp, tmp_path):
    """动画名不存在 / 一帧都读不出来 ⇒ False(调用方据此回落), 不抛异常"""
    from PyQt5.QtWidgets import QLabel
    from src.gui.pet_animation import FramePlayer, find_animations

    make_frames(tmp_path, "m", "Relax", [RED])
    (tmp_path / "m" / "Empty").mkdir()        # 空目录: 不算一个动画
    label = QLabel()
    fp = FramePlayer(label)
    fp.set_model(tmp_path / "m", 32)

    assert set(fp.animations()) == {"Relax"}  # 空目录没被当成动画
    assert fp.play("NoSuchAnim") is False
    assert fp.play("Empty") is False
    assert not fp.is_playing()
    assert find_animations(tmp_path / "不存在的目录") == {}


def test_player_retarget_keeps_animation_and_progress(qapp, tmp_path):
    """尺寸档变了重新取帧, 但**保持当前动画与进度**(不是重头播)"""
    from PyQt5.QtWidgets import QLabel
    from src.gui.pet_animation import FramePlayer

    make_frames(tmp_path, "m", "Relax", [RED, GREEN, BLUE])
    label = QLabel()
    fp = FramePlayer(label)
    fp.set_model(tmp_path / "m", 32)
    fp.play("Relax")
    fp._tick()
    assert fp._i == 1

    fp.retarget(64)
    assert fp._i == 1, "换尺寸把进度清零了"
    assert fp.name == "Relax"
    assert shown_color(label) == GREEN
    assert label.pixmap().width() == 64


# ══════════════════════════════════════════════════════════════════════
#  ② 接进 DesktopOverlay
# ══════════════════════════════════════════════════════════════════════

def test_overlay_plays_animation_when_frames_exist(qapp, tmp_path):
    """登录过的角色 + 有帧 ⇒ 走动画那条路, 且**画的是帧的颜色**"""
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Interact", [BLUE])

    pet = make_pet(qapp, tmp_path)
    try:
        assert pet._has_anim, "有帧却没进动画那条路"
        assert pet._player.name == pet.ANIM_IDLE
        assert shown_color(pet._image_label) == RED
    finally:
        pet.deleteLater()


def test_overlay_falls_back_to_static_image_without_frames(qapp, tmp_path):
    """**没有帧时必须回落静态图** —— assets/ 被 gitignore, 全新 clone 上就是没有

    这条是本文件里最要紧的一条: 素材缺失是**常态**(不是异常), 回落必须原样
    退回改动前的行为, 不能白屏、不能抛异常。
    """
    from PyQt5.QtGui import QColor, QPixmap
    from src.gui.chibi_pet import _AVATAR_FILES

    # 只造静态头像, **不造**任何帧目录
    av = tmp_path / "avatars"
    av.mkdir(parents=True)
    pm = QPixmap(8, 8)
    pm.fill(QColor(GREEN))
    pm.save(str(av / _AVATAR_FILES["凯尔希"]))

    pet = make_pet(qapp, tmp_path)
    try:
        assert not pet._has_anim, "没有帧却以为有动画"
        assert not pet._player.is_playing()
        assert shown_color(pet._image_label) == GREEN, "回落没画静态图(白屏了)"
    finally:
        pet.deleteLater()


def test_overlay_unregistered_persona_never_animates(qapp, tmp_path):
    """没登记动画的角色(银狼)照旧走静态图 —— 不许把别人的帧播到它头上"""
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED])

    pet = make_pet(qapp, tmp_path, persona="银狼")
    try:
        assert not pet._has_anim
        assert not pet._player.is_playing()
    finally:
        pet.deleteLater()


def test_overlay_interact_returns_to_idle_and_resets_emotion(qapp, tmp_path):
    """互动动作播完 ⇒ 回待机, **并且 _current_emotion 归位到 idle**

    不归位的后果(实测): `_current_emotion` 停在 'happy' 而实际在播待机, 之后
    `minimize_mode()` / `showEvent` 这类"重刷当前状态"的调用会拿那个陈旧值把
    互动动作**重播一遍** —— 缩到 40px 时播的就又是 Interact 了。
    """
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Interact", [BLUE])

    pet = make_pet(qapp, tmp_path)
    try:
        pet.set_emotion("happy")
        assert pet._player.name == "Interact"
        assert pet._current_emotion == "happy"

        for _ in range(3):                    # Interact 只有 1 帧, 走完就发 finished
            pet._player._tick()
        assert pet._player.name == pet.ANIM_IDLE, "互动播完没回待机"
        assert pet._current_emotion == "idle", (
            "_current_emotion 没归位 —— 之后任何重刷都会把互动动作重播一遍")

        # 真正的后果: 换个尺寸(内部会 _update_image(_current_emotion))
        pet.minimize_mode()
        assert pet._player.name == pet.ANIM_IDLE, "缩小尺寸时重播了互动动作"
    finally:
        pet.deleteLater()


def test_overlay_hides_stops_timer_and_show_resumes(qapp, tmp_path):
    """藏起来停表(24fps 挂在看不见的窗口上纯属白烧 CPU), 现身接回去"""
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])

    pet = make_pet(qapp, tmp_path)
    try:
        # ⚠️ 必须先 show(): 对**本来就隐藏着**的窗口调 hide() 不产生 hideEvent
        # (Qt 只在可见性真发生翻转时才发事件), 那样这条门禁永远绿 —— 测了个寂寞。
        pet.show()
        assert pet._player.is_playing(), "现身了没把动画接回去"
        pet.hide()
        assert not pet._player.is_playing(), "藏起来了表还在跑"
        pet.show()
        assert pet._player.is_playing(), "再现身没把动画接回去"
    finally:
        pet.deleteLater()


def test_overlay_set_persona_swaps_animation_source(qapp, tmp_path):
    """切角色要连动画源一起换: 银狼(无帧) → 凯尔希(有帧) 必须真的动起来"""
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED])

    pet = make_pet(qapp, tmp_path, persona="银狼")
    try:
        assert not pet._has_anim
        pet.set_persona("凯尔希")
        assert pet._has_anim, "切到凯尔希没装载动画"
        assert pet._player.is_playing()
        pet.set_persona("银狼")
        assert not pet._has_anim, "切回银狼还留着凯尔希的帧"
        assert not pet._player.is_playing()
    finally:
        pet.deleteLater()


# ══════════════════════════════════════════════════════════════════════
#  ③ 真素材(没有就 skip —— 见文件头)
# ══════════════════════════════════════════════════════════════════════

def _real_anim_root():
    from src.gui.desktop_overlay import DesktopOverlay
    from src.gui.pet_animation import find_animations
    return find_animations(DesktopOverlay.ASSETS_DIR / "pet" / "003_kalts")


def _assert_one_framing(root):
    """{动画名: 帧目录} 里每份 manifest 的 scale 必须完全相等; 返回 {动画: scale}"""
    scales = {}
    for name, d in root.items():
        mf = d / "manifest.json"
        assert mf.is_file(), f"{name} 缺 manifest.json"
        scales[name] = json.loads(mf.read_text(encoding="utf-8"))["scale"]
    assert len(scales) >= 2, f"只有 {len(scales)} 个动画, 比不出'共享'"
    assert len(set(scales.values())) == 1, f"取景没共享, 切动画会跳大小: {scales}"
    return scales


def _write_manifest(d, scale):
    (d / "manifest.json").write_text(json.dumps({"scale": scale}), encoding="utf-8")


def test_framing_gate_has_teeth(qapp, tmp_path):
    """**区分度前置**: 喂两份 scale 不同的 manifest, 上面那条判据必须红

    没有这一条的话, `_assert_one_framing` 里那句 assert 是不是真在比对, 全靠
    人读代码相信 —— 它哪天退化成 `assert True` 也没人知道。
    """
    a = make_frames(tmp_path, "m", "Relax", [RED])
    b = make_frames(tmp_path, "m", "Interact", [BLUE])
    _write_manifest(a, 0.5697)                # 实测 Relax 独立取景的值
    _write_manifest(b, 0.5650)                # 实测 Interact 独立取景的值
    with pytest.raises(AssertionError, match="取景没共享"):
        _assert_one_framing({"Relax": a, "Interact": b})

    _write_manifest(b, 0.5697)                # 改成一致 ⇒ 应当通过
    assert _assert_one_framing({"Relax": a, "Interact": b}) == {
        "Relax": 0.5697, "Interact": 0.5697}


def test_real_frames_share_one_framing_scale():
    """同批渲出来的动画, manifest 里的 scale **必须完全相等**

    这是"取景跨动画共享"的落盘证据。各自取景的话(实测 Relax 0.5697 /
    Interact 0.5650), 待机切互动的那一瞬间角色会跳大小、跳位置。
    """
    anims = _real_anim_root()
    if len(anims) < 2:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    _assert_one_framing(anims)


def test_real_frames_cover_the_registered_animations():
    """桌宠登记要播的动画, 真素材里得**都有** —— 少一个就会静默回落静态图"""
    from src.gui.desktop_overlay import DesktopOverlay as D
    anims = _real_anim_root()
    if not anims:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    need = set(D.ANIM_FOR_EMOTION.values()) | {D.ANIM_IDLE}
    missing = need - set(anims)
    assert not missing, f"登记的动画没渲出来: {sorted(missing)}"
