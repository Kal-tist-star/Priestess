"""桌宠逐帧动画 —— 门禁

对应这几件事:
  ① 凯尔希的桌宠从**静态单图**变成 24fps 逐帧动画(帧由 render.js 离线渲出)
  ② 取景要**缩放全域统一、居中按姿势分批** —— 否则待机切互动的那一瞬间角色跳
     大小/跳位置; 而全并成一批又会被"躺下"那个姿势把站着的拖小 20%
  ③ 帧拿不到时**必须原样回落静态图** —— assets/ 不进版本库, 全新 clone 上就是没有
  ④ **闲置状态机**: 30 秒坐下、90 秒睡着, 一碰就醒 —— 6 个动作全是姿势而非表情,
     所以不硬套情绪, 改当"时间在走"的证据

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


def test_overlay_hides_stops_both_timers_and_show_resumes(qapp, tmp_path):
    """藏起来**两张表**都停(24fps 播放 + 1Hz 闲置, 挂在看不见的窗口上纯属白烧 CPU),
    现身都接回去

    顺带钉"现身算一次活动": 睡着的桌宠被重新显示时应当**醒着** —— showEvent 里那次
    `_poke()` 就是干这个的。少了它, 你把它藏起来睡、再叫出来, 它还是躺平的。
    """
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Sit", [GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Sleep", [YELLOW])

    pet = make_pet(qapp, tmp_path)
    try:
        # ⚠️ 必须先 show(): 对**本来就隐藏着**的窗口调 hide() 不产生 hideEvent
        # (Qt 只在可见性真发生翻转时才发事件), 那样这条门禁永远绿 —— 测了个寂寞。
        pet.show()
        assert pet._player.is_playing(), "现身了没把动画接回去"
        assert pet._idle_timer.isActive(), "现身了没把闲置表接回去"

        _age(pet, pet.SLEEP_AFTER + 1)          # 让它睡着再藏
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SLEEP

        pet.hide()
        assert not pet._player.is_playing(), "藏起来了播放表还在跑"
        assert not pet._idle_timer.isActive(), "藏起来了闲置表还在跑"

        pet.show()
        assert pet._player.is_playing(), "再现身没把动画接回去"
        assert pet._idle_timer.isActive(), "再现身没把闲置表接回去"
        assert pet._player.name == pet.ANIM_IDLE, "再现身还睡着 —— 现身没算一次活动"
    finally:
        pet.deleteLater()


def test_overlay_poke_resets_the_idle_clock(qapp, tmp_path):
    """戳一下也算"有人在" —— 否则互动演完**立刻睡回去**(计时还停在 90 秒前)

    这条和上面那条是两回事: 那条测的是"碰一下会醒", 这条测的是"醒着不会马上又睡" ——
    少了 `poke()` 里那次 `_poke()`, 单击的反馈就只有 2.7 秒, 然后直接躺平。
    """
    pet = _rest_pet(qapp, tmp_path)
    try:
        _age(pet, pet.SLEEP_AFTER + 1)
        pet.poke()
        assert pet._player.name == pet.ANIM_INTERACT
        for _ in range(4):                      # Interact 只有 2 帧, 走完发 finished
            pet._player._tick()
        assert pet._player.name == pet.ANIM_IDLE, "戳完立刻睡回去了 —— 闲置计时没归零"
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


def _manifests(root):
    """{动画名: manifest 字典}；缺文件直接断言失败"""
    out = {}
    for name, d in root.items():
        mf = d / "manifest.json"
        assert mf.is_file(), f"{name} 缺 manifest.json"
        out[name] = json.loads(mf.read_text(encoding="utf-8"))
    return out


def _assert_one_framing(root):
    """取景一致性 —— 两条都要满足; 返回 {动画: scale}

    ① **缩放全域相等**: 角色大小恒定。渲染时**只有缩放必须跨批共享**, 居中偏移
       不必 —— 站立和躺下本来就该落在画框的不同位置, 硬把偏移也统一("并集取景")
       才会让 Sleep(躺着, w=441.4)把框撑到让全员小 20%。
    ② **同批偏移相等**: 批内切动画(待机↔互动)不跳位置。批 = 一次 `--groups` 出的
       那一组, manifest 里的 `batch` 字段。
    """
    mfs = _manifests(root)
    assert len(mfs) >= 2, f"只有 {len(mfs)} 个动画, 比不出'共享'"
    scales = {n: m["scale"] for n, m in mfs.items()}
    assert len(set(scales.values())) == 1, f"取景没共享, 切动画会跳大小: {scales}"
    by_batch = {}
    for n, m in mfs.items():
        by_batch.setdefault(m["batch"], {})[n] = (m["offsetX"], m["offsetY"])
    for batch, offs in by_batch.items():
        assert len(set(offs.values())) == 1, (
            f"同一批 {batch} 内偏移不一致, 批内切换会跳位置: {offs}")
    return scales


def _write_manifest(d, scale, batch="A", offset=(0.0, 0.0)):
    (d / "manifest.json").write_text(json.dumps({
        "scale": scale, "batch": batch,
        "offsetX": offset[0], "offsetY": offset[1],
    }), encoding="utf-8")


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


def test_framing_gate_catches_offset_drift_within_a_batch(qapp, tmp_path):
    """**第二条判据的区分度前置**: 缩放一致、但同批偏移不同 ⇒ 必须红

    这条盖的是"①过了②没过"那半边 —— 只看 scale 的话, 同批两个动画各自居中
    (缩放凑巧相等)会被放行, 而临床表现正是"切互动时角色横着跳一下"。
    另外钉住: **跨批**偏移不同**不算**错(躺下就该落在别处), 别把判据收得过紧。
    """
    a = make_frames(tmp_path, "m", "Relax", [RED])
    b = make_frames(tmp_path, "m", "Interact", [BLUE])
    c = make_frames(tmp_path, "m", "Sleep", [GREEN])
    _write_manifest(a, 0.5437, batch="站姿", offset=(38.15, 20.0))
    _write_manifest(b, 0.5437, batch="站姿", offset=(8.00, 20.0))    # 同批偏移不同
    _write_manifest(c, 0.5437, batch="躺坐", offset=(8.00, 62.0))    # 跨批: 允许
    with pytest.raises(AssertionError, match="批内切换会跳位置"):
        _assert_one_framing({"Relax": a, "Interact": b, "Sleep": c})

    _write_manifest(b, 0.5437, batch="站姿", offset=(38.15, 20.0))
    assert _assert_one_framing({"Relax": a, "Interact": b, "Sleep": c}) == {
        "Relax": 0.5437, "Interact": 0.5437, "Sleep": 0.5437}


def test_real_frames_share_one_scale_and_batch_offsets():
    """真素材落盘证据: 缩放全域相等 + 同批偏移相等

    各自取景的话(实测 Relax 0.5697 / Interact 0.5650), 待机切互动的那一瞬间
    角色会跳大小、跳位置。
    """
    anims = _real_anim_root()
    if len(anims) < 2:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    _assert_one_framing(anims)


def _ink_union(frames):
    """一组帧里**非透明像素**的并集包围盒 (x0, y0, x1, y1); 一帧都没画就是 None"""
    import numpy as np
    from PyQt5.QtGui import QImage
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    for f in frames:
        im = QImage(str(f)).convertToFormat(QImage.Format_ARGB32)
        h, w = im.height(), im.width()
        # ARGB32 在小端机上的字节序是 B,G,R,A ⇒ 第 4 个通道就是 alpha。
        # 阈值必须是 **> 0**(任何沾到一点的像素都算), 不能抄 render.js 那个 > 8 ——
        # 那个是"这帧是不是空白"的判据, 拿来量边界会把抗锯齿的外圈削掉一两像素,
        # 于是 manifest 明明是对的也报"对不上"(实测 Move 差 2.1px, 换 >0 后 1.1px)。
        px = np.frombuffer(im.constBits().asarray(h * w * 4), dtype=np.uint8)
        mask = px.reshape(h, w, 4)[:, :, 3] > 0
        if not mask.any():
            continue
        ys, xs = np.nonzero(mask)
        x0, y0 = min(x0, int(xs.min())), min(y0, int(ys.min()))
        x1, y1 = max(x1, int(xs.max())), max(y1, int(ys.max()))
    return None if x1 < 0 else (x0, y0, x1, y1)


def test_real_frames_pixels_match_the_claimed_framing():
    """**像素级复核**: 帧里真画了多大 ↔ manifest 声称多大

    上面那条断的是"manifest 里的数彼此相等" —— 而整个结论建立在"manifest 里的数
    描述的是真帧"之上。落盘的数要是编的(scale 写 0.5438、帧其实按 0.5482 渲),
    字符串层一切照绿, 临床表现才是"坐下那一瞬间角色变大了"。
    这条把链子接上: 非透明像素的并集包围盒 ≈ bounds × scale。

    顺带钉"不许出血": manifest 声称的框必须落在画布内 —— 取景算错时最先坏的就是
    这条(角色被画框切掉一块)。
    """
    anims = _real_anim_root()
    if not anims:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    TOL = 2                                   # 抗锯齿边缘像素的余量
    bad = []
    for name, d in sorted(anims.items()):
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        b, s = m["bounds"], m["scale"]
        claim_w = (b["maxX"] - b["minX"]) * s
        claim_h = (b["maxY"] - b["minY"]) * s
        if claim_w > m["size"] or claim_h > m["size"]:
            bad.append(f"{name}: 声称 {claim_w:.1f}×{claim_h:.1f}px, 画布只有 {m['size']}")
            continue
        box = _ink_union(sorted(d.glob("frame_*.png")))
        assert box is not None, f"{name} 一帧都没画出东西"
        got_w, got_h = box[2] - box[0] + 1, box[3] - box[1] + 1
        if abs(got_w - claim_w) > TOL or abs(got_h - claim_h) > TOL:
            bad.append(f"{name}: 帧里 {got_w}×{got_h}px, manifest 声称 "
                       f"{claim_w:.1f}×{claim_h:.1f}px")
    assert not bad, "manifest 的取景数和帧对不上:\n  " + "\n  ".join(bad)


def test_real_frames_cover_the_registered_animations():
    """桌宠登记要播的动画, 真素材里得**都有** —— 少一个就会静默回落静态图

    `rest_animations()` 那三个(待机/坐/睡)也算 —— 状态机会走到它们。
    """
    from src.gui.desktop_overlay import DesktopOverlay as D
    anims = _real_anim_root()
    if not anims:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    # 显式列出**行为会去要的**每一个动画(情绪映射 + 闲置三档 + 拖动), 不用一个
    # 汇总常量代劳 —— 那常量本身要是漏了一档, 这条门禁就跟着瞎。
    need = (set(D.ANIM_FOR_EMOTION.values()) | set(D.REST_LADDER)
            | {D.ANIM_MOVE})
    missing = need - set(anims)
    assert not missing, f"登记的动画没渲出来: {sorted(missing)}"


# ══════════════════════════════════════════════════════════════════════
#  ④ 闲置状态机 —— 你不管它, 它就坐下、睡着
#
#  方舟小人的 6 个动作**全是姿势**, 一个情绪差分都没有(模型只有 1 套皮肤,
#  `data.skins.length == 1`)。硬把 "(生气)" 映射到某一套姿势是驴唇不对马嘴,
#  但拿它们当"时间在走"的证据极合适: Rest → Sit → Sleep, 一碰就醒。
# ══════════════════════════════════════════════════════════════════════

YELLOW, CYAN = "#ffff00", "#00ffff"


def _age(pet, seconds):
    """把这只桌宠的"上次活动"拨到 seconds 秒之前 —— 不真睡, 免得门禁变成慢测试"""
    import time
    pet._last_activity = time.time() - seconds
    return pet


def _mouse(kind, pos=(100, 100)):
    """造一个真的 QMouseEvent —— 走**真事件处理函数**, 不直接调内部方法"""
    from PyQt5.QtCore import QEvent, QPointF
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtCore import Qt as _Qt
    g = QPointF(*pos)
    return QMouseEvent(kind, g, g, _Qt.LeftButton, _Qt.LeftButton, _Qt.NoModifier)


def _rest_pet(qapp, tmp_path):
    """造一只有完整 5 个动作的凯尔希"""
    for anim, colors in (("Relax", [RED, GREEN]), ("Interact", [BLUE, CYAN]),
                         ("Sit", [GREEN]), ("Sleep", [YELLOW]),
                         ("Move", [RED, BLUE])):
        make_frames(tmp_path, "pet/003_kalts", anim, colors)
    pet = make_pet(qapp, tmp_path)
    pet.show()
    return pet


def test_rest_ladder_is_ordered_and_covers_the_declared_animations(qapp):
    """三档闲置的**次序**本身就是判据: 待机 → 坐 → 睡(不能反)"""
    from src.gui.desktop_overlay import DesktopOverlay as D
    assert D.REST_LADDER == (D.ANIM_IDLE, D.ANIM_SIT, D.ANIM_SLEEP)
    assert D.SIT_AFTER < D.SLEEP_AFTER, "坐下比睡着还晚 —— 状态机会永远走不到睡"


def test_overlay_sits_then_sleeps_as_idle_grows(qapp, tmp_path):
    """闲置 30 秒坐下、90 秒睡着 —— 断的是**标签上真的换成了那一套帧的颜色**

    只断 `_player.name` 的话, "名字换了、图上没动"照样绿(这个仓踩过)。
    """
    pet = _rest_pet(qapp, tmp_path)
    try:
        assert pet._player.name == pet.ANIM_IDLE

        _age(pet, pet.SIT_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SIT, "闲置够久了没坐下"
        assert shown_color(pet._image_label) == GREEN, "名字换成 Sit 了, 图上还是待机帧"

        _age(pet, pet.SLEEP_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SLEEP, "闲置更久了没睡着"
        assert shown_color(pet._image_label) == YELLOW, "名字换成 Sleep 了, 图上还是旧帧"

        _age(pet, 0)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_IDLE, "有活动了没醒回待机"
    finally:
        pet.deleteLater()


def test_overlay_idle_tick_never_interrupts_a_playback(qapp, tmp_path):
    """互动动作**正在演**的时候, 闲置表不许抢台

    不然"点一下"的反馈会被下一拍闲置检查直接吞掉(而且是在它刚播了 1/24 秒时)。
    """
    pet = _rest_pet(qapp, tmp_path)
    try:
        _age(pet, pet.SLEEP_AFTER + 1)
        pet.poke()
        assert pet._player.name == pet.ANIM_INTERACT
        pet._on_idle_tick()                    # 闲置时钟明明已经够睡了
        assert pet._player.name == pet.ANIM_INTERACT, "闲置表把互动动作抢掉了"
    finally:
        pet.deleteLater()


def test_overlay_rest_ladder_survives_a_missing_interact(qapp, tmp_path):
    """**Interact 没渲出来时, 闲置档照样要能走到坐/睡**

    这条是预览脚本现场抓出来的: `_play_emotion("happy")` 在 Interact 缺席时会
    回落待机并返回 True —— 于是"互动动作正在演"这件事**在画面上根本没发生**, 而
    记账的 `_current_emotion` 却停在 'happy'(循环动画不发 finished, 没人把它改回来)。
    闲置检查要是只看那个标志, 这只桌宠就**永远坐不下也睡不着**了。
    判据必须落在"播放器现在到底在演什么", 不是"记账说它在演什么"。
    """
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Sit", [GREEN])
    pet = make_pet(qapp, tmp_path)
    try:
        pet.set_emotion("happy")               # Interact 缺席 ⇒ 回落待机
        assert pet._player.name == pet.ANIM_IDLE, "缺 Interact 时没回落待机"

        _age(pet, pet.SIT_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SIT, "Interact 缺席把闲置档永久卡住了"
    finally:
        pet.deleteLater()


def test_overlay_missing_rest_frames_falls_back_to_idle(qapp, tmp_path):
    """**素材只渲了一半**时不许停在半路: 目标档没渲出来就逐档回落

    场景要挑得准 —— 光"从待机出发、想睡而没睡成"是**测不出东西**的: 那一路本来
    就还在待机, 回不回落看着一模一样(变异实测: 把回落那句删掉, 按那个场景写的
    用例照样绿)。所以先让它**真的坐上**(Sit 有帧), 再要 Sleep(Sleep 没帧) ——
    这时"停在哪"才分得开: 回落对 ⇒ 回待机; 没回落 ⇒ 一直坐在那儿。

    assets/ 不进版本库, "只渲了一半"是常态。停表会留个定格, 比不坐不睡难看得多。
    """
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED, GREEN])
    make_frames(tmp_path, "pet/003_kalts", "Sit", [GREEN])
    pet = make_pet(qapp, tmp_path)
    try:
        _age(pet, pet.SIT_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SIT, "该坐没坐上"
        assert shown_color(pet._image_label) == GREEN

        _age(pet, pet.SLEEP_AFTER + 1)          # 要睡了, 可 Sleep 没渲
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_IDLE, "没渲 Sleep 却没回落 —— 卡在坐姿"
        assert pet._player.is_playing(), "回落时把表停了 —— 画面定格"
        assert shown_color(pet._image_label) == RED
    finally:
        pet.deleteLater()


def test_overlay_interaction_wakes_it_and_resets_the_idle_clock(qapp, tmp_path):
    """睡着了也一碰就醒, 且**闲置计时归零** —— 不归零的话下一拍又立刻睡回去"""
    import time
    pet = _rest_pet(qapp, tmp_path)
    try:
        _age(pet, pet.SLEEP_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SLEEP

        pet.enterEvent(None)                   # 鼠标悬停 = 交互
        assert pet._player.name == pet.ANIM_INTERACT, "碰了一下没醒"
        assert time.time() - pet._last_activity < 1.0, "交互没把闲置计时归零"

        for _ in range(3):                     # Interact 只有 1 帧, 走完发 finished
            pet._player._tick()
        assert pet._player.name == pet.ANIM_IDLE, "互动演完没回待机(睡回去了?)"
    finally:
        pet.deleteLater()


def test_overlay_poke_restarts_the_interaction_every_time(qapp, tmp_path):
    """连点两下必须**各演一遍** —— 第二下不能被"已在播同一动画"的去重挡掉

    去重本身是对的(鼠标划进划出不该打断待机), 但点击是**用户的明确动作**,
    看着像没反应就是坏的。
    """
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.poke()
        assert pet._player.name == pet.ANIM_INTERACT
        assert pet._player._i == 0
        pet._player._tick()
        assert pet._player._i == 1, "第一次点击没推进"

        pet.poke()                             # 演到一半再戳一下
        assert pet._player.name == pet.ANIM_INTERACT
        assert pet._player._i == 0, "连点没重头播 —— 第二下看着像没反应"
    finally:
        pet.deleteLater()


def test_overlay_dragging_walks_and_release_settles(qapp, tmp_path):
    """拎起来(真的挪了) → 原地走(Move); 松手 → 落回闲置档

    走的是**真事件处理函数**(mousePressEvent/mouseMoveEvent/mouseReleaseEvent),
    直接调内部方法就测不到"事件有没有接上"。
    """
    from PyQt5.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.MouseMove, (150, 140)))   # 真的挪了
        assert pet._player.name == pet.ANIM_MOVE, "拎着走了却没播 Move"
        assert pet._player.is_playing()

        pet.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease))
        assert pet._player.name == pet.ANIM_IDLE, "松手没落回闲置档"
    finally:
        pet.deleteLater()


def test_overlay_press_without_moving_counts_as_a_poke(qapp, tmp_path):
    """**按住但没挪窝**算"戳"不算"拖" —— 这是上面那条的另一半分支

    没有它的话, "把每一次按下都当拖动"照样绿 —— 而那样单击就只闪一下 Move、
    永远看不到互动动作。
    """
    from PyQt5.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.MouseMove))               # 同一位置: 没挪窝
        assert pet._player.name == pet.ANIM_IDLE, "没挪窝却播了走动"

        pet.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease))
        assert pet._player.name == pet.ANIM_INTERACT, "单击没演互动动作"
    finally:
        pet.deleteLater()


def test_overlay_keeps_walking_when_the_idle_ladder_asks_for_a_rest(qapp, tmp_path):
    """**拖到一半**鼠标划出窗口不许让它坐下/睡着 —— `_rest_anim()` 的 `_dragging` 支

    拖动的过程中鼠标很容易划出这个 120px 的小窗(角色跟着光标走, 手一快就出去了),
    那会触发 leaveEvent → `set_emotion("idle")` → 又走回 `_rest_anim()`。没有
    "拖动中一律走 Move"那一条的话, 角色会在**被拎着的时候**突然坐下甚至躺下 ——
    而这时闲置时钟往往早就够睡了(拖之前它可能已经睡了好一会儿)。

    判据落在这**两条入口**上, 因为 `_dragging` 那一支只有它们走得到:
    鼠标移开(`set_emotion("idle")`)和每秒一拍的闲置表。**拖动本身不走它** ——
    mouseMoveEvent 是直接 `play(ANIM_MOVE)` 的, 所以只测"拎起来在走"抓不到这里
    (变异实测: 删掉那一支, 那条用例照样绿)。颜色也一起断: Move 那套帧是
    RED/BLUE, 而 Sit 是 GREEN、Sleep 是 YELLOW —— 只看名字的话"名字没换、图上
    已经躺下了"照样绿。
    """
    from PyQt5.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.MouseMove, (150, 140)))   # 真的挪了 ⇒ 在走
        assert pet._player.name == pet.ANIM_MOVE

        _age(pet, pet.SLEEP_AFTER + 1)          # 闲置时钟早就够睡了
        pet.leaveEvent(None)                    # 鼠标划出窗口
        assert pet._player.name == pet.ANIM_MOVE, "拎着的时候被鼠标移开按坐下了"
        assert shown_color(pet._image_label) in (RED, BLUE), "名字还是 Move, 图上已经换姿势了"

        pet._on_idle_tick()                     # 每秒那一拍也不许抢
        assert pet._player.name == pet.ANIM_MOVE, "拎着的时候闲置表把它按睡了"
        assert shown_color(pet._image_label) in (RED, BLUE), "闲置表把画面换掉了"
    finally:
        pet.deleteLater()
