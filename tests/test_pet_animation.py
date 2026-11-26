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
import contextlib
import json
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
def _clear_scaled_cache():
    """帧缩放缓存是**模块级**的(见 pet_animation docstring)。用例之间清干净,
    免得"上一个用例的帧"被算进这一个的断言。"""
    from src.gui import pet_animation
    pet_animation._SCALED.clear()
    yield
    pet_animation._SCALED.clear()


@pytest.fixture(autouse=True)
def _restore_persona_accent():
    """建桌宠会 `apply_theme()` 把**全局**人设色改成这只的角色。

    那是生产行为（切角色就该上对面的色），但在这里会漏给同进程的其它测试：
    `test_design_tokens.py::test_styles_api_persona_and_mode` 头一句断言
    "此刻还没人选过色"，只要本文件先跑过就得红 —— 而它本身一行没错。
    谁污染谁收拾：进来记一笔，出去还回去。
    """
    from src.gui import styles
    persona = styles.get_persona_accent()
    mode = styles.get_theme_mode()
    yield
    styles.set_persona_accent(persona)
    styles.set_theme_mode(mode)


# ── 造帧 ────────────────────────────────────────────────────────────────

RED, GREEN, BLUE = "#ff0000", "#00ff00", "#0000ff"


def make_frames(root, model, anim, colors):
    """造 <root>/<model>/<anim>/frame_NNN.png, 每帧一个纯色

    纯色是为了让"现在显示的是第几帧"能用**一个像素**读出来 —— 比 cacheKey 那种
    身份断言更贴"画出来了什么"。
    """
    from PyQt6.QtGui import QColor, QPixmap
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
    from PyQt6.QtWidgets import QLabel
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
    from PyQt6.QtWidgets import QLabel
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
    from PyQt6.QtWidgets import QLabel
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
    from PyQt6.QtWidgets import QLabel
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
    from PyQt6.QtWidgets import QLabel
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
    from PyQt6.QtGui import QColor, QPixmap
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

def _framed_outfit_roots():
    """盘上**真有帧的每一套**: {(角色, key): {动画名: 帧目录}}

    ⚠️ 从**注册表**遍历, 不硬写某一套的目录名。原来这里写死 `pet/003_kalts`, 于是
    加一套外观时, "取景一致 / 像素对得上 / 动作齐全"这三条**一条都盖不到新那套**
    —— 门禁全绿而新时装可能整整大了 20%。这与本仓那条"门禁要关**类**不关**档**"
    是同一笔账: 判据按数据驱动, 加一套自动被盖住。
    """
    from src.gui.desktop_overlay import DesktopOverlay
    from src.gui.pet_animation import find_animations
    out = {}
    for persona, table in DesktopOverlay.PERSONA_OUTFITS.items():
        for key, _label, rel in table:
            anims = find_animations(DesktopOverlay.ASSETS_DIR / rel)
            if anims:
                out[(persona, key)] = anims
    return out


def _real_outfit_roots():
    """`_framed_outfit_roots()` 里**已经写下取景声明**的那些: 帧在 ≠ 可校验

    manifest.json 是**渲染期**写下的声明(scale / batch / offset / bounds)。没有它,
    "多套共用一个缩放""同批偏移一致""manifest 声称多大 ↔ 帧里真画多大"这三条**无从
    谈起** —— 旧写法 `_manifests()` 会直接 `assert mf.is_file()`, 于是把"这套还没
    渲染声明"误报成"这套取景坏了"。

    所以: 只拿有声明的外观去验取景; **有帧无声明**的那套不许悄悄溜走 —— 它必须
    登记在 `FRAMING_UNVERIFIED` 里, 由 `test_framing_unverified_registry_is_still_live`
    看着(补上 manifest 后那条会红, 逼人删条目)。
    """
    return {pair: anims for pair, anims in _framed_outfit_roots().items()
            if any((d / "manifest.json").is_file() for d in anims.values())}


# 有帧、但**一个 manifest 都没有**的外观: (角色, key) → 为什么暂时验不了取景。
# 口径同 OUTFIT_EXEMPT: 具名、带理由、且**能失效** —— 补上 manifest 后
# test_framing_unverified_registry_is_still_live 会红, 逼人把条目删掉。
FRAMING_UNVERIFIED = {
    ("大肥鱼", "default"): (
        "111 个动作各 241 帧, 全部由 scripts/extract_pet_frames.py 抽出 —— 那个脚本"
        "**每个动作独立算 scale**(`scale = CANVAS / max(h, w)`), 且根本不写 manifest。"
        "与凯尔希那套 render.js 产物的契约(跨套共用一个 scale + batch/offset 声明)"
        "不同源: 照现状补 manifest 会得到 111 个互不相等的 scale, 当场撞"
        "'取景没共享, 切动画会跳大小'。要让它进这三条门禁, 前提是拿原始素材按统一"
        "取景重抽这一整套(26751 帧), 属于资产生成管线的活, 不在本批。"),
}


# 明确豁免: (角色, key) → {缺的动作: 为什么}
# 豁免必须是**具名、带理由、且能失效**的 —— 见 test_outfit_exemptions_are_still_live。
OUTFIT_EXEMPT = {
    ("凯尔希", "kalts2"): {
        "Interact": ("思衡托那套的 Interact 是**召唤 Mon3tr**: 包围盒 828×627, 而它自己"
                     "的 Relax 只有 237×417 —— 没有任何一个缩放能同时满足'它不溢出 256px"
                     "画布'和'三套外观共用一个缩放'。取 0.5438 会溢出画布 450px(旧的"
                     "'不许出血'判据结构性拒绝), 取它自成一档的 0.2899 则三套一起小 47%。"
                     "取舍: 略过这一个动作。代价 = 点它一次回落待机(_play_emotion 里"
                     "已有的兜底), 不是空白也不是崩。"),
    },
}


# 老 manifest 没有 family 字段 ⇒ 归这一族(render.js 出的方舟 Spine 坐标系)
DEFAULT_OUTFIT_FAMILY = "ark-spine"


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


def _write_manifest(d, scale, batch="A", offset=(0.0, 0.0), bounds=None, size=8):
    (d / "manifest.json").write_text(json.dumps({
        "scale": scale, "batch": batch, "size": size,
        "offsetX": offset[0], "offsetY": offset[1],
        "bounds": bounds or {"minX": 0.0, "minY": 0.0, "maxX": 1.0, "maxY": 1.0},
    }), encoding="utf-8")


def _make_ink_frames(root, model, anim, box, size=8, color=RED):
    """在**透明底**的 size×size 画布上, 把色块画进 box=(x0,y0,x1,y1)

    与 make_frames 的区别是"墨只占一块" —— 造"墨不在正中"的帧要它。
    """
    from PyQt6.QtGui import QColor, QPainter, QPixmap
    from PyQt6.QtCore import Qt as _Qt
    d = root / model / anim
    d.mkdir(parents=True, exist_ok=True)
    pm = QPixmap(size, size)
    pm.fill(_Qt.GlobalColor.transparent)
    p = QPainter(pm)
    x0, y0, x1, y1 = box
    p.fillRect(x0, y0, x1 - x0 + 1, y1 - y0 + 1, QColor(color))
    p.end()
    assert pm.save(str(d / "frame_000.png")), "造帧失败"
    return d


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
    """每一套真素材内部: 缩放全域相等 + 同批偏移相等

    各自取景的话(实测 Relax 0.5697 / Interact 0.5650), 待机切互动的那一瞬间
    角色会跳大小、跳位置。
    """
    roots = _real_outfit_roots()
    if not any(len(a) >= 2 for a in roots.values()):
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    for (persona, key), anims in sorted(roots.items()):
        if len(anims) < 2:
            continue
        _assert_one_framing(anims)


def test_every_rendered_outfit_shares_one_scale():
    """**换装不跳大小**: 同一渲染家族内所有外观的 scale 必须是**同一个数**

    这一条是"缩放全域统一"往上抬了一层。上面那条管的是**一套之内**各批一致; 各套
    是**分开跑的 render.js**, 每次自己算一遍 common 的最小值 ⇒ 不传 `--scale` 的话
    换了时装角色会突然变大变小 —— 与"待机切互动跳大小"是同一类缺陷, 只是换装这一下
    比切动作显眼得多(用户主动点的)。

    比的是**浮点原值**, 不是四舍五入后的: manifest 存的是全精度, 拿 0.5438 去比会
    在第 4 位小数上判不等 —— 而那就是"少渲一点"与"多渲一点"的差别, 肉眼看得出。

    ⚠️ **按 `manifest.family` 分组比, 不是全局一个数**(2026-10-30)。判据的本意是
    "同一个角色的两套衣服不许一大一小" —— 跨**角色**根本不成立: scale 是"素材源
    坐标 → 帧像素"的比, 方舟 Spine 的源坐标和大肥鱼那套 webm 抽帧的源坐标是两个
    坐标系, 强行拉平只会把一个角色撑出画布。所以家族内必须全等、家族间各管各的。
    老 manifest 没有 `family` 字段 ⇒ 缺省归 `ark-spine`(它们本来就都是 render.js
    出的同一坐标系), 判据对那三套的强度**一点没降**。
    """
    roots = _real_outfit_roots()
    if len(roots) < 2:
        pytest.skip("本机渲染好的外观不足两套, 比不出'跨套共享'")
    fam_scales = {}
    for pair, anims in sorted(roots.items()):
        for name, m in _manifests(anims).items():
            fam = m.get("family", DEFAULT_OUTFIT_FAMILY)
            fam_scales.setdefault(fam, {})[f"{pair[1]}/{name}"] = m["scale"]
    bad = {fam: s for fam, s in fam_scales.items() if len(set(s.values())) != 1}
    assert not bad, (
        "同一渲染家族内各套外观的缩放不一致, 换装会跳大小:\n  %s"
        % json.dumps(bad, ensure_ascii=False, indent=2))


def _ink_union(frames):
    """一组帧里**非透明像素**的并集包围盒 (x0, y0, x1, y1); 一帧都没画就是 None"""
    import numpy as np
    from PyQt6.QtGui import QImage
    x0 = y0 = 1 << 30
    x1 = y1 = -1
    for f in frames:
        im = QImage(str(f)).convertToFormat(QImage.Format.Format_ARGB32)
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
    roots = _real_outfit_roots()
    if not roots:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    bad = _framing_complaints(roots)
    assert not bad, "manifest 的取景数和帧对不上:\n  " + "\n  ".join(bad)


# 抗锯齿边缘像素的余量(两个方向都用它兜底)
FRAMING_TOL = 2
# "框比墨大"一侧的**相对**余量。为什么不能也用 2px 封顶 —— 见 test_ink_slack_has_teeth:
# 实测真素材里最大的那条是 kalts2/Sleep 的 0.97%(宽)/1.23%(高), 来自附件四边形的
# 边缘落在图集的透明边距上(几何范围 > 看得见的像素)。2% 是**实测包络 + 一点余量**,
# 不是拍的: 真正要抓的那类"框是虚的"实测是 **42%**(见下)。
INK_SLACK = 0.02


def _framing_complaints(roots):
    """逐套逐动画比对 "manifest 声称多大" ↔ "帧里真画了多大"; 返回问题清单

    抽成函数是为了让下面的**区分度前置**能拿合成帧去喂它 —— 判据不跑一遍反例,
    它哪天退化成 `return []` 也没人知道。
    """
    bad = []
    for (persona, key), anims in sorted(roots.items()):
        for name, d in sorted(anims.items()):
            # manifest 是**渲染期**写的, 帧坏了它不知道; 这里读的是第二次,
            # 与 _manifests() 那条路各读各的(那边只取 scale/batch)。
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            b, s = m["bounds"], m["scale"]
            claim_w = (b["maxX"] - b["minX"]) * s
            claim_h = (b["maxY"] - b["minY"]) * s
            where = f"{key}/{name}"
            if claim_w > m["size"] or claim_h > m["size"]:
                bad.append(f"{where}: 声称 {claim_w:.1f}×{claim_h:.1f}px, "
                           f"画布只有 {m['size']}")
                continue
            box = _ink_union(sorted(d.glob("frame_*.png")))
            assert box is not None, f"{where} 一帧都没画出东西"
            got_w, got_h = box[2] - box[0] + 1, box[3] - box[1] + 1

            # 方向①**出血**: 画到了框外面。这是硬错 —— 取景算错时最先坏的就是它
            # (角色被画框切掉一块), 而且只该差在抗锯齿那一两个像素上。
            if got_w - claim_w > FRAMING_TOL or got_h - claim_h > FRAMING_TOL:
                bad.append(f"{where}: 出血 —— 帧里 {got_w}×{got_h}px 超出了 manifest "
                           f"声称的 {claim_w:.1f}×{claim_h:.1f}px")
            # 方向②**虚框**: 框比墨大出一大截。框虚了不报错、也不出血, 只是"居中"
            # 会拿一个看不见的框去对 → 角色静默偏在一边(实测时遗 Sit 偏右 28px)。
            # 所以这一侧要按**比例**判: 图集的透明边距能合法地支起 ~1%, 而虚框
            # 一撑就是几十个百分点, 两个量级分得开。
            if (claim_w - got_w > max(FRAMING_TOL, INK_SLACK * claim_w)
                    or claim_h - got_h > max(FRAMING_TOL, INK_SLACK * claim_h)):
                bad.append(f"{where}: 框是虚的 —— manifest 声称 {claim_w:.1f}×{claim_h:.1f}px, "
                           f"帧里只画了 {got_w}×{got_h}px"
                           f"(虚了 {100 * (claim_w - got_w) / max(claim_w, 1):.0f}%)")
    return bad


def test_ink_slack_has_teeth(qapp, tmp_path):
    """**区分度前置**: 虚框要红, 出血要红, 真素材那条 1% 的不能误伤

    没有这一条, `_framing_complaints` 里那两条判据是不是真在比对全靠人读代码相信。
    三个场景各对应一个真实来历:
      · 出血     —— 框算小了
      · 虚框 40% —— **时遗 Sit 实测的那一档**: `F_M3_II` 全程 a=0 却停在 x=-213.7,
                    框从 249.7 被撑到 353.5(虚 42%), 角色坐姿偏右 28px
      · 虚框 1%  —— kalts2/Sleep 实测的 0.97%, 图集透明边距, **不许**红
    """
    # 画布 128×128, 墨固定占 0..49(50px)—— 留出"框虚得下、又不出画布"的窗口:
    # 画布太小的话, 虚框会先撞上"声称超过画布"那条判据, 这条用例就测不到虚框了。
    SIZE, INK = 128, (0, 0, 49, 49)

    def mk(name, claim_w, claim_h):
        d = _make_ink_frames(tmp_path, "m", name, INK, size=SIZE)
        _write_manifest(d, 1.0, batch=name, size=SIZE,
                        bounds={"minX": 0.0, "minY": 0.0,
                                "maxX": claim_w, "maxY": claim_h})
        return d

    clean = mk("Clean", 50.0, 50.0)
    assert _framing_complaints({("凯尔希", "default"): {"Clean": clean}}) == []

    # 框只给 40 ⇒ 帧里 50px 画到框外了
    out = mk("Bleed", 40.0, 50.0)
    bad = _framing_complaints({("凯尔希", "default"): {"Bleed": out}})
    assert len(bad) == 1 and "出血" in bad[0], bad

    # 框给 70 ⇒ 虚 40%(时遗 Sit 那一档实测 42%)
    fat = mk("Fat", 70.0, 50.0)
    bad = _framing_complaints({("凯尔希", "default"): {"Fat": fat}})
    assert len(bad) == 1 and "框是虚的" in bad[0], bad

    # 框大 1.2% ⇒ 图集透明边距那一档, **不许**红
    thin = mk("Thin", 50.6, 50.6)
    assert _framing_complaints({("凯尔希", "default"): {"Thin": thin}}) == [], \
        "把图集透明边距那 1% 也判成了虚框 —— 门禁会常年假红"


def test_single_animation_batches_put_the_ink_in_the_middle():
    """**独处一批的动画, 墨必须落在画布正中**(±2px)

    这条比"框和墨一样大"更贴用户看到的东西, 而且它**不依赖 manifest 诚实** ——
    框虚了、框小了, 只要"居中"是照那个框算的, 墨就会被推偏, 这一条独立地红。
    时遗 Sit 那 28px 就是这么被抓出来的。

    只查**独处一批**的(manifest.batch 里就一个名字): 一批多个动画时它们**共用**
    一个居中, 本来就是"谁都不一定在正中" —— 硬要求各自居中, 等于把"缩放全域统一、
    居中按姿势分批"这个设计判死。

    ⚠️ 按 `manifest.batch` 的**字面**判"独处", 不是按盘上还剩几个动画: 一批三个
    渲完之后谁删掉一个, 那个 survivor 的偏移仍是照三个的并集算的, 拿它当"独处"
    会假红。
    """
    roots = _real_outfit_roots()
    if not any(_is_solo_batch(d) for anims in roots.values() for d in anims.values()):
        pytest.skip("本机没有'独处一批'的外观动画可查")
    bad = _centering_complaints(roots)
    assert not bad, "独处一批的角色没画在正中:\n  " + "\n  ".join(bad)


def _is_solo_batch(d):
    """这一批是不是**只有它一个动画** —— 按 manifest.batch 的**字面**判

    不是按盘上还剩几个: 一批三个渲完之后谁删掉一个, 那个 survivor 的偏移仍是照
    三个的并集算的, 拿它当"独处"会假红。
    """
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    return len(m["batch"].split(",")) == 1


def _centering_complaints(roots):
    """独处一批的动画, 墨盒中心离画布中心多远; 返回问题清单

    抽出来是为了让下面那条**区分度前置**能拿合成帧喂它 —— 这条判据的关键是那个
    `_is_solo_batch` 前置, 不拿"同批多动画"的反例跑一遍, 就不知道前置还在不在。
    """
    bad = []
    for (persona, key), anims in sorted(roots.items()):
        for name, d in sorted(anims.items()):
            if not _is_solo_batch(d):
                continue
            m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            box = _ink_union(sorted(d.glob("frame_*.png")))
            assert box is not None, f"{key}/{name} 一帧都没画出东西"
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            mid = (m["size"] - 1) / 2
            if abs(cx - mid) > FRAMING_TOL or abs(cy - mid) > FRAMING_TOL:
                bad.append(f"{key}/{name}: 墨盒中心 ({cx:.1f},{cy:.1f}), 画布中心 "
                           f"({mid:.1f},{mid:.1f}) —— 偏了 {cx - mid:+.1f}x {cy - mid:+.1f}y")
    return bad


def test_ink_centering_gate_has_teeth(qapp, tmp_path):
    """**区分度前置**: 独处一批的偏了要红, 同批多动画的偏了**不许**红

    两半缺一不可:
      · 前半 —— 判据真的在比对(它哪天退化成 `return []` 就没声了);
      · 后半 —— 判据没**误伤设计**: 一批多动画共用居中, "其中一个不在正中"本来
        就是对的(站着的和躺下的不该各自居中 —— 那正是"缩放全域统一、居中按姿势
        分批"要的效果)。把 `_is_solo_batch` 前置去掉 ⇒ 后半红, 那是**把对的
        设计判死**。
    """
    solo = _make_ink_frames(tmp_path, "m", "Solo", (0, 0, 1, 1))     # 墨偏在左上角
    _write_manifest(solo, 1.0, batch="Solo")
    bad = _centering_complaints({("凯尔希", "default"): {"Solo": solo}})
    assert len(bad) == 1 and "偏了" in bad[0], bad

    a = _make_ink_frames(tmp_path, "m", "One", (0, 0, 1, 1))
    b = _make_ink_frames(tmp_path, "m", "Two", (0, 0, 1, 1))
    _write_manifest(a, 1.0, batch="One,Two")
    _write_manifest(b, 1.0, batch="One,Two")
    assert _centering_complaints(
        {("凯尔希", "default"): {"One": a, "Two": b}}) == [], \
        "同批多动画被判成'独处' ⇒ 居中判据把设计判死了"


def test_real_frames_cover_the_registered_animations():
    """**每一套**外观里, 行为会去要的动画都得有 —— 少一个就静默回落静态图

    显式列出**行为会去要的**每一个动画(情绪映射 + 闲置三档 + 拖动), 不用一个汇总
    常量代劳 —— 那常量本身要是漏了一档, 这条门禁就跟着瞎。

    ⚠️ 遍历注册表(不是硬写一套)。"只渲了一半"是常态而非异常, 所以**豁免必须写进
    OUTFIT_EXEMPT 并给出理由**, 不许靠"这条门禁只测默认那套"糊过去 —— 那样下次加
    一套时装, 缺动作会自动静默通过。豁免表本身的保鲜由下一条门禁负责。
    """
    from src.gui.desktop_overlay import DesktopOverlay as D
    roots = _real_outfit_roots()
    if not roots:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    need = (set(D.ANIM_FOR_EMOTION.values()) | set(D.REST_LADDER)
            | {D.ANIM_MOVE})
    bad = []
    for pair, anims in sorted(roots.items()):
        exempt = set(OUTFIT_EXEMPT.get(pair, {}))
        missing = need - set(anims) - exempt
        if missing:
            bad.append(f"{pair[1]}({pair[0]}): 缺 {sorted(missing)}")
    assert not bad, "登记的动画没渲出来:\n  " + "\n  ".join(bad)


def test_outfit_exemptions_are_still_live():
    """豁免表不许**腐烂**: 每一条豁免都得对应"真渲了、且真缺那个动作"

    三条都断: ① 豁免的动作**真的**缺(补渲之后这条豁免就成了摆设, 而摆设会掩盖
    下一个真的缺口); ② 豁免的名字必须是注册表里**真有帧**的那一套(拼错一个 key
    就成了一条永远不生效的豁免 —— 看着有、其实没管); ③ 每条豁免**都写了理由**
    (空字典 = 把门禁关掉却不留字据)。
    """
    roots = _real_outfit_roots()
    if not roots:
        pytest.skip("本机没有渲染好的凯尔希帧(assets/ 不进版本库)")
    for pair, exempt in OUTFIT_EXEMPT.items():
        assert pair in roots, f"豁免指向一套盘上没有帧的外观: {pair}"
        assert exempt, f"{pair} 的豁免是空的, 那就别登记它"
        for anim, why in exempt.items():
            assert anim not in roots[pair], (
                f"{pair} 的 {anim} 其实已经渲出来了 —— 把这条豁免删掉, "
                f"否则它盖住的不只是这一档")
            assert len(why) > 20, f"{pair}/{anim} 的豁免没写清理由"


def test_framing_unverified_registry_is_still_live():
    """`FRAMING_UNVERIFIED` 不许**腐烂**, 也不许**漏登**

    取景三件套(共用缩放 / 同批偏移 / 像素对得上)只对**写下 manifest 声明**的外观
    成立。所以 `_real_outfit_roots()` 把"有帧无声明"的那套让出去了 —— 但让出去
    必须留字据: ① 盘上每个"有帧、一个 manifest 都没有"的外观都得在这张表里
    (漏登 = 一套外观静默脱离门禁); ② 表里每一条都必须**仍然**是那个状态
    (补上 manifest 之后它就该进真门禁, 这条条目必须删掉, 否则它成了永久的挡箭牌);
    ③ 每条都写了理由。
    """
    framed = _framed_outfit_roots()
    verified = _real_outfit_roots()
    if not framed:
        pytest.skip("本机没有渲染好的帧(assets/ 不进版本库)")
    actually_unverified = {pair for pair in framed if pair not in verified}
    assert actually_unverified == set(FRAMING_UNVERIFIED), (
        "有帧无 manifest 的外观与登记表对不上:\n"
        f"  漏登(脱离取景门禁却没人知道): {sorted(actually_unverified - set(FRAMING_UNVERIFIED))}\n"
        f"  过期(已经能验了, 把条目删掉): {sorted(set(FRAMING_UNVERIFIED) - actually_unverified)}")
    for pair, why in FRAMING_UNVERIFIED.items():
        assert len(why) > 40, f"{pair} 的登记没写清理由"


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
    from PyQt6.QtCore import QEvent, QPointF
    from PyQt6.QtGui import QMouseEvent
    from PyQt6.QtCore import Qt as _Qt
    g = QPointF(*pos)
    return QMouseEvent(kind, g, g, _Qt.MouseButton.LeftButton, _Qt.MouseButton.LeftButton, _Qt.KeyboardModifier.NoModifier)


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
    from PyQt6.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, (150, 140)))   # 真的挪了
        assert pet._player.name == pet.ANIM_MOVE, "拎着走了却没播 Move"
        assert pet._player.is_playing()

        pet.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease))
        assert pet._player.name == pet.ANIM_IDLE, "松手没落回闲置档"
    finally:
        pet.deleteLater()


def test_overlay_press_without_moving_counts_as_a_poke(qapp, tmp_path):
    """**按住但没挪窝**算"戳"不算"拖" —— 这是上面那条的另一半分支

    没有它的话, "把每一次按下都当拖动"照样绿 —— 而那样单击就只闪一下 Move、
    永远看不到互动动作。
    """
    from PyQt6.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.Type.MouseMove))               # 同一位置: 没挪窝
        assert pet._player.name == pet.ANIM_IDLE, "没挪窝却播了走动"

        pet.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease))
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
    from PyQt6.QtCore import QEvent
    pet = _rest_pet(qapp, tmp_path)
    try:
        pet.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress))
        pet.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, (150, 140)))   # 真的挪了 ⇒ 在走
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


# ══════════════════════════════════════════════════════════════════════
#  ⑤ 换装 —— 右键菜单切换外观, 选择跨重启保留
#
#  帧是**现造的两套纯色图**, 登记表也是现造的 —— 抄生产表的话, 哪天注册表改了名
#  这条门禁就跟着瞎。它断的是**机制**: 换装把帧源换成哪一套、被拒时动不动、菜单
#  勾选认的是 key 还是标签、切角色会不会把选择丢了。
# ══════════════════════════════════════════════════════════════════════

TWO_OUTFITS = {"凯尔希": (("default", "默认", "pet/A"),
                          ("alt", "换装", "pet/B"))}


@contextlib.contextmanager
def outfit_env(root, table=TWO_OUTFITS):
    """整段用例期间: ASSETS_DIR 指到 root, 且角色→外观表换成 table

    ⚠️ 两样都得**撑满整条用例**, 不能用现有的 make_pet(它只在构造那一瞬间打补丁)。
    `available_outfits()` 是**重建菜单 / 切角色时**才读盘的, 那已经在构造之后 ——
    补丁还原了的话它扫的是真 assets/, 于是"只渲了一套就不该有子菜单"这类断言
    在本机(有真素材)和全新 clone(没有)上给出**不同答案**, 门禁就建在沙子上了。
    """
    from src.gui.desktop_overlay import DesktopOverlay
    old_dir, old_tbl = DesktopOverlay.ASSETS_DIR, DesktopOverlay.PERSONA_OUTFITS
    DesktopOverlay.ASSETS_DIR, DesktopOverlay.PERSONA_OUTFITS = root, table
    try:
        yield
    finally:
        DesktopOverlay.ASSETS_DIR, DesktopOverlay.PERSONA_OUTFITS = old_dir, old_tbl


def test_outfit_switch_repaints_from_the_new_directory(qapp, tmp_path):
    """换装后标签上**真的**换成了那一套的帧 —— 断像素, 不断"规则写了什么"

    只断 `_player.name` 的话, "名字换了、图上还是上一套"照样绿。
    另外钉住: 接得上的动作要**接着演**, 不闪回待机(Relax 两套都有)。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        assert shown_color(pet._image_label) == RED, "起手不是默认那套的帧"
        assert pet.outfit() == "default"

        assert pet.set_outfit("alt") is True
        assert shown_color(pet._image_label) == BLUE, "换了登记值, 图上没换"
        assert pet._player.name == pet.ANIM_IDLE, "换了衣服却闪回待机"


def test_outfit_switch_keeps_the_current_posture(qapp, tmp_path):
    """坐着换装**还是坐着**, 且换成新那套的坐姿帧

    状态机已经把这只宠物带到 Sit 了, 换装是"换衣服"不是"叫醒它" —— 被重置回
    Relax 的话, 用户看到的是"点一下换装它就站起来了"。
    """
    for root, relax, sit in (("pet/A", RED, GREEN), ("pet/B", BLUE, CYAN)):
        make_frames(tmp_path, root, "Relax", [relax])
        make_frames(tmp_path, root, "Sit", [sit])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        _age(pet, pet.SIT_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SIT, "该坐没坐上"

        assert pet.set_outfit("alt") is True
        assert pet._player.name == pet.ANIM_SIT, "换装把角色从坐姿拽起来了"
        assert shown_color(pet._image_label) == CYAN, "坐姿没换成新那套的帧"


def test_outfit_switch_falls_back_when_the_new_outfit_lacks_the_pose(qapp, tmp_path):
    """新那套没有当前姿势 ⇒ 回落待机, 且**不留上一套的残帧**

    只渲了一半是常态(assets/ 不进版本库)。留残帧的话: 登记值已经是 B、图上还是
    A 的坐姿 —— 正是本仓反复踩的"名字和画面对不上"。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/A", "Sit", [GREEN])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])          # B 没有 Sit
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        _age(pet, pet.SIT_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SIT

        assert pet.set_outfit("alt") is True
        assert pet._player.name == pet.ANIM_IDLE, "新那套没有 Sit 却没回落"
        assert shown_color(pet._image_label) == BLUE, "留着上一套的坐姿残帧"


def test_outfit_switch_refuses_a_key_without_frames_and_changes_nothing(qapp, tmp_path):
    """登记的 key 但盘上没有帧 ⇒ 拒绝, 且**一个字段都不许动**

    动了就是"屏幕上画着 A、存档写着 B、菜单勾着 B"三头不一致。
    特别钉住: 播放器**还在放**(不是停了表留个定格), 登记值也没变。
    """
    import shutil
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        assert pet.set_outfit("alt") is True
        assert shown_color(pet._image_label) == BLUE

        shutil.rmtree(tmp_path / "pet/B")        # 模拟"帧被删了 / 就没渲完"
        assert pet.set_outfit("default") is True
        assert shown_color(pet._image_label) == RED
        assert pet.set_outfit("alt") is False, "没有帧也当成功了"
        assert pet.outfit() == "default", "被拒了却改了登记值"
        assert shown_color(pet._image_label) == RED, "被拒了却动了画面"
        assert pet._player.is_playing(), "被拒了却把播放器停了(留个定格)"


def test_outfit_switch_rejects_unknown_and_foreign_keys(qapp, tmp_path):
    """不认识的 key / 别的角色的 key / 空串 ⇒ 拒绝, 画面与登记值都不动

    第二半是**取值来源**那一条: 归属由"当前角色的那张表"说了算, 不是"仓库里有没有
    这个名字"。不查归属的话, 银狼的档会套到凯尔希身上。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    table = {"凯尔希": (("default", "默认", "pet/A"), ("alt", "换装", "pet/B")),
             "银狼":   (("wolf", "默认", "pet/A"),)}
    with outfit_env(tmp_path, table):
        pet = make_pet(qapp, tmp_path)
        for bad in ("nope", "wolf", "ALT"):
            assert pet.set_outfit(bad) is False, "接受了 %r" % (bad,)
        assert pet.outfit() == "default"
        assert shown_color(pet._image_label) == RED


def test_empty_outfit_key_means_the_default_entry(qapp, tmp_path):
    """空串 = "没存过 / 已清空" ⇒ 归到该角色的默认档, **不是**拒绝

    配置里没这一条时 `_saved_outfit` 返回空串; 拿它直接去比对 key 的话会判成
    "不认识的 key", 于是启动时推不进去 —— 表面上没事(反正已经是默认档了), 但
    "复位到默认档"这个动作就永远做不成, 陈旧值也清不掉。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        assert pet.set_outfit("alt") is True
        assert pet.set_outfit("") is True, "空串被当成坏 key 拒了"
        assert pet.outfit() == "default"
        assert shown_color(pet._image_label) == RED


def test_stale_outfit_key_falls_back_to_the_default_entry(qapp, tmp_path):
    """存着的 key 解析不出来 ⇒ 落**该角色的第一项**, 不是没素材

    ⚠️ 两种"解析不出来"**都要覆盖**, 而且**第二种才是真正常见的那种**:
      · 表里根本没这个名字(注册表改过 key) —— 只查表就能兜住;
      · **表里有、帧没了**(用户删了 `assets/pet/1052_kalts2/`, 或只渲了一半,
        assets/ 本来就不进版本库) —— 这一种**只有"顺手校验帧在不在"才兜得住**。
    只写第一种的话, `_outfit_entry` 里那个 `_has_frames` 条件有没有都一样(变异
    存活, 实测过), 而它的缺失正是"一只有 448 帧的角色整个降级成静态单图"。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])       # 只有默认那档有帧
    with outfit_env(tmp_path):
        for stale in ("早就下架了", "alt"):              # 表里没有的 / 表里有但没帧的
            pet = make_pet(qapp, tmp_path)
            pet._outfit = stale
            pet._load_animation()
            assert pet._has_anim is True, (
                "陈旧的 key %r 把有帧的角色降级成了静态图" % (stale,))
            assert pet.outfit() == "default", "陈旧 key %r 没落到默认档" % (stale,)
            assert pet._animation_model() == tmp_path / "pet/A"


def test_outfit_switch_leaves_the_name_the_size_and_the_theme_alone(qapp, tmp_path):
    """换装**不是换角色**: 名字、角色、尺寸、取色都不许跟着动

    从 set_persona 抄一行过来就是"名字和人物对不上"的又一扇门(名字标签被写成
    "换装"这种字眼), 而调 apply_theme 则暗示"外观决定角色色"。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        before = (pet._name_label.text(), pet.persona(), pet._pet_size,
                  pet._name_label.styleSheet(), pet.width(), pet.height())
        pet.set_outfit("alt")
        after = (pet._name_label.text(), pet.persona(), pet._pet_size,
                 pet._name_label.styleSheet(), pet.width(), pet.height())
        assert before == after, "换装动了名字/角色/尺寸/取色"


def test_outfit_switch_does_not_wake_a_sleeping_pet(qapp, tmp_path):
    """睡着的角色换装**还睡着**, 闲置计时也不许归零

    换装不是"有人在"。顺手 _poke() 一下的话, 90 秒的档会被无限推迟 —— 而且用户
    点一下菜单就看见它醒了, 像是被吵到。
    """
    for root in ("pet/A", "pet/B"):
        make_frames(tmp_path, root, "Relax", [RED])
        make_frames(tmp_path, root, "Sleep", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        _age(pet, pet.SLEEP_AFTER + 1)
        pet._on_idle_tick()
        assert pet._player.name == pet.ANIM_SLEEP, "该睡没睡"
        clock = pet._last_activity

        assert pet.set_outfit("alt") is True
        assert pet._last_activity == clock, "换装把闲置计时归零了(等于把它叫醒)"
        assert pet._player.name == pet.ANIM_SLEEP, "换装把睡着的角色弄醒了"


def test_choosing_an_outfit_emits_outfit_changed(qapp, tmp_path):
    """菜单点一下 → 发 outfit_changed(key); 被拒的那次**不发**

    main_window 靠这个信号落盘。被拒也发的话, 存档会写上一个屏幕上没画出来的值。
    """
    import shutil
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        seen = []
        pet.outfit_changed.connect(seen.append)

        acts = {a.data(): a for a in pet._outfit_group.actions()}
        acts["alt"].trigger()
        assert seen == ["alt"], "点了菜单却没发信号(或发错了值): %r" % (seen,)

        del seen[:]
        shutil.rmtree(tmp_path / "pet/B")
        acts["alt"].trigger()
        assert seen == [], "被拒的那次也发了信号 ⇒ 存档会写上一个没画出来的值"


def test_outfit_menu_lists_only_available_outfits_and_ticks_by_key(qapp, tmp_path):
    """子菜单只列**盘上真有帧**的档, 按登记次序, 且勾的是**当前那一档**

    勾选必须按 key 认(不是"列表第 0 项") —— 当前那档不是第一项时, 按位置勾会勾错行。
    """
    from PyQt6.QtGui import QActionGroup
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])          # 只有两档有帧
    table = {"凯尔希": (("default", "默认", "pet/A"),
                        ("gone", "没渲", "pet/不存在"),
                        ("alt", "换装", "pet/B"))}
    with outfit_env(tmp_path, table):
        pet = make_pet(qapp, tmp_path)
        assert pet._outfit_menu is not None, "两档可用却没有子菜单"
        acts = pet._outfit_group.actions()
        assert [a.data() for a in acts] == ["default", "alt"], "列了没帧的那一档"
        assert [a.text() for a in acts] == ["默认", "换装"], "标签不是表里写的"
        assert [a.isChecked() for a in acts] == [True, False], "没勾在当前那档上"

        assert pet.set_outfit("alt") is True
        assert [a.isChecked() for a in acts] == [False, True], "换装后勾选没跟着走"
        assert isinstance(pet._outfit_group, QActionGroup)
        assert pet._outfit_group.isExclusive()


def test_outfit_submenu_is_absent_when_there_is_nothing_to_choose(qapp, tmp_path):
    """可用外观 < 2 ⇒ **连子菜单带分隔线一起不加**

    这是全新 clone 的契约: assets/ 不进版本库 ⇒ 凯尔希一档都没有 ⇒ 右键菜单里
    **不该多出换装子菜单**。一档的子菜单不是选择, 零档的是谎话。
    (2026-11-04: 「喂一口」「说句话」两项在无素材时也在 —— 它们不是子菜单,
    不依赖外观表; 喂食自己会因没动作直接返回 False, 说句话走内置文案池。)
    """
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)                      # 一帧都没有
        assert pet._outfit_menu is None, "一档都没有却摆了子菜单"
        shape = [(a.text(), a.isSeparator()) for a in pet._menu.actions()]
        assert shape == [("💬 打开聊天", False), ("🍚 喂一口", False),
                         ("🗣 说句话", False), ("", True), ("➖ 最小化", False),
                         ("", True), ("❌ 隐藏", False)], "菜单形状变了: %r" % (shape,)

    make_frames(tmp_path, "pet/A", "Relax", [RED])           # 只有一档有帧
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        assert pet._outfit_menu is None, "只有一档可选却摆了子菜单"


def test_outfit_action_carries_the_key_not_the_label(qapp, tmp_path):
    """action 里带的是 **key**(data), 不是靠标签反查

    断的是**取值来源**: 把标签从"换装"改成"时遗"不许影响任何持久化 —— 靠 text
    反查的话, 改一个字就把存进去的值改了。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    with outfit_env(tmp_path):
        pet = make_pet(qapp, tmp_path)
        act = [a for a in pet._outfit_group.actions() if a.text() == "换装"][0]
        assert act.data() == "alt", "action 里带的不是 key: %r" % (act.data(),)
        act.trigger()
        assert pet.outfit() == "alt"


def test_outfit_menu_rebuilds_on_persona_switch(qapp, tmp_path):
    """切角色要**重建**子菜单 —— 外观表是按角色查的

    凯尔希有两档、银狼只有一档 ⇒ 切过去子菜单必须消失; 切回来还得在。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    table = {"凯尔希": (("default", "默认", "pet/A"), ("alt", "换装", "pet/B")),
             "银狼":   (("default", "默认", "pet/B"),)}
    with outfit_env(tmp_path, table):
        pet = make_pet(qapp, tmp_path, persona="银狼")
        assert pet._outfit_menu is None, "银狼只有一档, 不该有子菜单"
        pet.set_persona("凯尔希")
        assert pet._outfit_menu is not None, "切到凯尔希没重建出子菜单"
        assert [a.data() for a in pet._outfit_group.actions()] == ["default", "alt"]
        pet.set_persona("银狼")
        assert pet._outfit_menu is None, "切回银狼子菜单还在"


def test_persona_switch_reresolves_the_outfit_without_losing_it(qapp, tmp_path):
    """切角色: 当前 key 在新角色的表里**查不到就落它的默认档**, 但**别把 key 抹了**

    两半各自钉一件事:
      · 前半 —— 归属按**当前角色的表**判。不重解析的话, 凯尔希的 "alt" 会跟着银狼
        走: 银狼的表里没有这个 key, 于是它要么画一张不属于自己的帧(两个角色的 alt
        指向同一目录时看不出来), 要么 `_animation_model()` 拿到 None —— 一只有帧的
        角色整个降级成静态单图。
      · 后半 —— `_outfit` 是**用户偏好**, 不是"当前角色那一档"的缓存。切角色时把它
        复位成默认的话, 凯尔希(时遗) → 银狼 → 凯尔希 回来就变回默认了 —— 用户没改
        过任何设置, 偏好却没了。这与"切角色要重建菜单"是两件事, 别顺手一起做。

    ⚠️ 两边的 key **故意不同**: 给银狼也配一个 "alt" 的话, "没重解析"这个变异体
    会让银狼停在 alt 上(它的默认是 pet/C) —— 看着也红, 但红的是"没落默认"那一句,
    而**后半**(切回来还记着)在"复位成默认"和"正确保留"两种实现下都是绿的, 测不到。
    分离的 key 让两半各自有区分度。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])       # 凯尔希默认
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])      # 凯尔希的 alt
    make_frames(tmp_path, "pet/C", "Relax", [GREEN])     # 银狼默认(就这一档)
    table = {"凯尔希": (("default", "默认", "pet/A"), ("alt", "换装", "pet/B")),
             "银狼":   (("default", "默认", "pet/C"),)}
    with outfit_env(tmp_path, table):
        pet = make_pet(qapp, tmp_path, persona="凯尔希")
        assert pet.set_outfit("alt") is True
        assert shown_color(pet._image_label) == BLUE

        pet.set_persona("银狼")
        assert pet.outfit() == "default", "凯尔希的 key 没在新角色的表里重新解析"
        assert shown_color(pet._image_label) == GREEN, "银狼画的是凯尔希那套的帧"

        pet.set_persona("凯尔希")
        assert pet.outfit() == "alt", "切回来把用户的换装偏好弄丢了"
        assert shown_color(pet._image_label) == BLUE, "名字回到凯尔希了, 图没跟上"


def test_outfit_switch_never_recreates_the_menu_object(qapp, tmp_path):
    """换装/切角色都不许**重建 self._menu 本身**

    apply_theme() 把样式表写在那个对象上; 换掉它 = 菜单退回 Qt 默认样式(浅灰底深色
    字贴在深色应用里), 而 test_chat_theme_switch 那两条正是读 ov._menu.styleSheet()
    与 windowFlags() —— 会当场变红。
    """
    make_frames(tmp_path, "pet/A", "Relax", [RED])
    make_frames(tmp_path, "pet/B", "Relax", [BLUE])
    table = {"凯尔希": (("default", "默认", "pet/A"), ("alt", "换装", "pet/B")),
             "银狼":   (("default", "默认", "pet/A"),)}
    with outfit_env(tmp_path, table):
        pet = make_pet(qapp, tmp_path)
        menu = pet._menu
        sheet = pet._menu.styleSheet()
        pet.set_outfit("alt")
        pet.set_persona("银狼")
        pet.set_persona("凯尔希")
        assert pet._menu is menu, "菜单对象被重建了(样式表会跟着没)"
        assert pet._menu.styleSheet() == sheet, "菜单样式表变了"


# ══════════════════════════════════════════════════════════════════════
#  ⑥ main_window 的接线 —— 菜单点了要落盘, 重启要推回去
#
#  MainWindow 造不起(要真 QApplication + 一串服务), 但**方法体本身是纯的** ——
#  它只碰 config_manager 和 pet_overlay 两个属性。所以拿一个替身对象当 self 去跑
#  **真代码**, 断的是落盘形状与推送的值。抓不到的是"__init__ 里忘了 connect",
#  那条只能靠真跑一次(见计划的验收)。这里抓的是另一种: 键路径写法。
# ══════════════════════════════════════════════════════════════════════

class _FakeOverlay:
    """只实现 main_window 用到的几个方法, 并**记下**推过来的值"""

    def __init__(self, persona="凯尔希"):
        self._persona = persona
        self._outfit = ""
        self.pushed = []

    def persona(self):
        return self._persona

    def set_persona(self, name):
        self._persona = name

    def outfit(self):
        return self._outfit

    def set_outfit(self, key):
        self.pushed.append(key)
        self._outfit = key
        return True


class _Auto:
    """取什么有什么、调什么返回它自己、迭代为空 —— "这行别管它, 让它过去\""""

    def __getattr__(self, name):
        return self

    def __call__(self, *a, **k):
        return self

    def __iter__(self):
        return iter(())


# 这几个走**真实现**: 它们就是被测的接线本身。替身若把它们也蒸发掉, 测的就是
# "替身什么都没做" —— 第一版正是这样, 于是真漏斗调 `self._restore_pet_outfit()`
# 落在 `_Auto()` 上空转, 用例报"那一格没被读回来", 而缺陷其实已经被修好了。
_FUNNEL_REAL = ("_restore_pet_outfit", "_on_outfit_changed", "_on_config_changed")


class _FunnelStub:
    """够**真**的 `_update_persona_ui` 跑完的自身替身

    `__getattr__` 只兜底**取不到**的属性 —— 显式给的(config_manager / pet_overlay)
    照常命中, 上面那三个方法取**真实现**, 其余(标签/图标栏/标题栏/抽屉表…)蒸发。
    用途见 `test_switching_persona_in_the_real_funnel_...`: 切角色这条路上"要不要把
    偏好读回来"是**接线**问题, 拿假漏斗测等于没测。
    """

    def __init__(self, cm, overlay):
        self.config_manager = cm
        self.pet_overlay = overlay

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        if name in _FUNNEL_REAL:
            return getattr(_mw(), name).__get__(self)
        return _Auto()


def _mw_stub(tmp_path, persona="凯尔希", outfits=None, funnel=False):
    """一个够用的 MainWindow 替身: 真的 ConfigManager(落在 tmp_path) + 假浮层"""
    import types
    from src.models.config import ConfigManager
    cm = ConfigManager(config_path=str(tmp_path / "settings.json"))
    if outfits is not None:
        cm.set("ui.pet_outfits", outfits)
    ov = _FakeOverlay(persona)
    ns = _FunnelStub(cm, ov) if funnel else types.SimpleNamespace(
        config_manager=cm, pet_overlay=ov)
    return ns, cm


def _mw():
    from src.gui.main_window import MainWindow
    return MainWindow


def test_choosing_an_outfit_in_the_menu_lands_in_the_config(tmp_path):
    """菜单选的那一档要按**角色名**落进 ui.pet_outfits, 且是**扁平**的一层

    ⚠️ 键路径写错(比如 `ui.pet_outfits.凯尔希`)不会报错 —— ConfigManager.set 会把
    点号当层级, 写出 `{"ui": {"pet_outfits": {"凯": {"尔希": ...}}}}`, 读回来是
    `{"凯": {"尔希": ...}}` —— 一个"看着有值、其实取不到"的形状。门禁因此断**落盘的
    原始 JSON**, 不断 `cm.get()`(它对这个坏形状照样返回一个像样的 dict)。
    """
    ns, cm = _mw_stub(tmp_path)
    _mw()._on_outfit_changed(ns, "sale14")

    assert cm.get("ui.pet_outfits") == {"凯尔希": "sale14"}, "没落盘 / 落错了形状"
    raw = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert raw["ui"]["pet_outfits"] == {"凯尔希": "sale14"}, "键路径被点号切成了层级"

    # 换角色再把偏好写一次 ⇒ 两个角色各留各的, 互不覆盖(摊平成一个标量就会)
    ns.pet_overlay._persona = "银狼"
    _mw()._on_outfit_changed(ns, "default")
    assert cm.get("ui.pet_outfits") == {"凯尔希": "sale14", "银狼": "default"}


def test_startup_pushes_the_saved_outfit_back_into_the_overlay(tmp_path):
    """存着的偏好要在构造之后立刻推回去 —— 不推的话"记住了"就只是记住了"""
    ns, _cm = _mw_stub(tmp_path, outfits={"凯尔希": "sale14"})
    _mw()._restore_pet_outfit(ns)
    assert ns.pet_overlay.pushed == ["sale14"], "没把存着的那一档推回去"

    ns2, _cm2 = _mw_stub(tmp_path / "b", persona="银狼", outfits={"凯尔希": "sale14"})
    _mw()._restore_pet_outfit(ns2)
    assert ns2.pet_overlay.pushed == [], "别的角色的偏好串到这个角色头上了"


def test_a_persona_without_a_stored_preference_is_left_alone(tmp_path):
    """**没存过**的角色不许推空串 —— 推了就把用户刚选的那档冲掉

    浮层的 `_outfit` 是**跨角色的单值**。"凯尔希(时遗) → 银狼 → 凯尔希"能回到时遗,
    靠的就是换到银狼时那个 key 不被清; 换过去推个空串, 回来就是默认档了。
    "没存过"的正确处理是**什么都不做** —— 浮层自己会落在该角色的第一档, 与推空串
    的结果一样, 但不会累及那个 key。
    """
    ns, _cm = _mw_stub(tmp_path, outfits={"凯尔希": "sale14"})
    ns.pet_overlay._persona = "银狼"                 # 换到没存过的角色
    _mw()._restore_pet_outfit(ns)
    assert ns.pet_overlay.pushed == [], "没存过的角色也推了 —— 上一档被冲掉"


def test_switching_persona_in_the_real_funnel_recalls_the_stored_outfit(tmp_path):
    """切进**有偏好**的角色 ⇒ 要把那一格读回来 —— 走真漏斗, 不是走那条启动行

    ⚠️ 这条盖的是**接线**: `_restore_pet_outfit` 只在构造之后调一次的话, "上次退出
    时停的角色不是凯尔希"这一格就永远用不上 —— 切到凯尔希画面回默认档、菜单勾默认,
    而配置里明写着 sale14; 下次启动恰好又停凯尔希, 它又变回时遗。用户看见的是
    "忽记忽忘"(同一次运行里切走再切回来反而是对的, 因为 `_outfit` 没被清)。
    """
    ns, _cm = _mw_stub(tmp_path, persona="银狼",
                       outfits={"凯尔希": "sale14", "银狼": "default"}, funnel=True)
    assert ns.pet_overlay.pushed == []               # 构造期那一发还没跑
    _mw()._update_persona_ui(ns, "凯尔希")            # ← 真漏斗: 抽屉/快捷键/历史都走它
    assert ns.pet_overlay.pushed == ["sale14"], "切到有偏好的角色, 那一格没被读回来"


def test_config_changed_pushes_the_outfit_into_the_overlay(tmp_path):
    """设置面板改了 ui.pet_outfits ⇒ 浮层要跟着换(与字号那条同一个漏斗)"""
    ns, _cm = _mw_stub(tmp_path)
    _mw()._on_config_changed(ns, "ui.pet_outfits", {"凯尔希": "kalts2"})
    assert ns.pet_overlay.pushed == ["kalts2"]

    _mw()._on_config_changed(ns, "ui.pet_outfits", "手改坏的值")
    assert ns.pet_overlay.pushed == ["kalts2"], "坏形状也往下推了(该当没存过)"

    # 形状对但**不含本角色**也是"没有偏好", 不是"偏好是默认档" —— 与上面同一条口径。
    # 拿它去复位, 用户会看见画面自己换了, 而设置里没人改过这一格。
    _mw()._on_config_changed(ns, "ui.pet_outfits", {"银狼": "default"})
    assert ns.pet_overlay.pushed == ["kalts2"], "缺本角色那一格也当成了'回默认档'"


# ══════════════════════════════════════════════════════════════════════
#  ⑥ 手动点名（右键「表演个动作」，定调 12 的第 4 口 —— 2026-10-31 D-4）
# ══════════════════════════════════════════════════════════════════════

def _make_action_lib(root):
    """造一套带动作库的素材：系统姿势 + 前缀组样本 + 散动作

    "东张西望" 是 _has_egg_lib 的判据动画（EGG_POOL[0]），缺它整库视为没有。
    """
    make_frames(root, "pet/003_kalts", "Relax", [RED])
    make_frames(root, "pet/003_kalts", "Interact", [BLUE])
    make_frames(root, "pet/003_kalts", "东张西望", [GREEN, RED])
    make_frames(root, "pet/003_kalts", "点击回应-傲娇生气", [GREEN])
    make_frames(root, "pet/003_kalts", "点击回应-元气挥手", [BLUE])
    make_frames(root, "pet/003_kalts", "碎碎念-发呆碎碎念", [RED])
    make_frames(root, "pet/003_kalts", "写代码", [GREEN, BLUE])
    make_frames(root, "pet/003_kalts", "撸猫", [RED, GREEN])


def test_perform_action_plays_the_named_action(qapp, tmp_path):
    """点名 → 播的就是那个动作（非循环单发）"""
    _make_action_lib(tmp_path)
    pet = make_pet(qapp, tmp_path)
    try:
        assert pet._has_egg_lib()
        assert pet.perform_action("写代码") is True
        assert pet._player.name == "写代码"
        assert pet._player.name not in pet.ANIM_LOOPING, "单发动作不能进循环档"
    finally:
        pet.deleteLater()


def test_perform_action_preempts_then_returns_to_idle(qapp, tmp_path):
    """点名是**用户指名**：正在演的让台；播完 finished 回闲置档

    与彩蛋的"不在待机档就不演"刻意相反 —— 彩蛋是她起兴不许抢戏，点名是
    用户点名的。这条钉住的就是这个差异。
    """
    _make_action_lib(tmp_path)
    pet = make_pet(qapp, tmp_path)
    try:
        assert pet.perform_action("撸猫") is True
        # 正在演"撸猫"时再点名"写代码"：必须让台，不能被"不在待机档"挡回去
        assert pet.perform_action("写代码") is True
        assert pet._player.name == "写代码"
        # 把帧走完 → finished → 回闲置档
        for _ in range(4):
            pet._player._tick()
        assert pet._player.name == pet.ANIM_IDLE
        assert pet._current_emotion == "idle"
    finally:
        pet.deleteLater()


def test_perform_action_refuses_without_lib_or_while_dragged(qapp, tmp_path):
    """两条照旧的硬闸：没动作库不演、被拖在手里不演"""
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED])
    pet = make_pet(qapp, tmp_path)
    try:
        assert not pet._has_egg_lib()
        assert pet.perform_action("撸猫") is False
    finally:
        pet.deleteLater()

    _make_action_lib(tmp_path)
    pet2 = make_pet(qapp, tmp_path)
    try:
        pet2._dragging = True
        assert pet2.perform_action("撸猫") is False
        assert pet2._player.name == pet2.ANIM_IDLE, "被拖时不许换动作"
    finally:
        pet2.deleteLater()


def test_perform_action_reports_novelty(qapp, tmp_path):
    """她表演了一场 = 新鲜感有进项（activity hook 收到 'novelty'）"""
    _make_action_lib(tmp_path)
    pet = make_pet(qapp, tmp_path)
    try:
        got = []
        pet.set_activity_hook(got.append)
        assert pet.perform_action("写代码") is True
        assert "novelty" in got
    finally:
        pet.deleteLater()


def test_action_menu_groups_prefixes_and_chunks_the_rest(qapp, tmp_path):
    """菜单结构：前缀组按表序、其余按排序切块（标题=首项…末项）、无系统姿势"""
    _make_action_lib(tmp_path)
    pet = make_pet(qapp, tmp_path)
    try:
        menu = pet._action_menu
        assert menu is not None, "有动作库就该有「表演个动作」子菜单"
        assert menu.title() == "🎭 表演个动作"
        texts = [a.text() for a in menu.actions()]
        assert "🎲 随机来一个" in texts
        subs = [a.menu() for a in menu.actions() if a.menu() is not None]
        titles = [m.title() for m in subs]
        # "东张西望"既非前缀组也非系统姿势 ⇒ 落进切块, 且排序在"写代码"前
        assert titles == ["点击回应", "碎碎念", "东张西望 … 撸猫"], (
            f"分组/切块与定稿不符: {titles}")
        # 系统姿势不许出现在任何一层 —— 它们是闲置状态机的骨架档
        all_names = [a.text() for m in subs for a in m.actions()]
        assert not ({"Relax", "Sit", "Sleep", "Move", "Interact"} & set(all_names))
        # 点菜单里的一条 = 真的演那条
        subs[0].actions()[0].trigger()
        assert pet._player.name == "点击回应-傲娇生气"
    finally:
        pet.deleteLater()


def test_action_menu_follows_persona_and_lib(qapp, tmp_path, monkeypatch):
    """没动作库 ⇒ 子菜单整个摘掉；换回有库的角色 ⇒ 再挂回来

    "没有"必须是**连菜单都不出现**，而不是点开是空的 —— 后者是谎话。
    ⚠️ 素材根要**整个用例**都钉在 tmp_path 上：set_persona 的重装发生在
    构造之后, make_pet 只在构造期重定向 —— 不钉的话重装读到的是真 assets。
    """
    make_frames(tmp_path, "pet/003_kalts", "Relax", [RED])
    monkeypatch.setattr("src.gui.desktop_overlay.DesktopOverlay.ASSETS_DIR",
                        tmp_path)
    pet = make_pet(qapp, tmp_path, persona="凯尔希")
    try:
        assert pet._action_menu is None
        _make_action_lib(tmp_path)            # 素材"到货"后换角色重装
        pet.set_persona("凯尔希")
        assert pet._action_menu is not None
        pet.set_persona("银狼")               # 银狼没登记动画源
        assert pet._action_menu is None
        assert "🎭 表演个动作" not in [a.text() for a in pet._menu.actions()]
    finally:
        pet.deleteLater()


def test_real_dafeiyu_library_offers_every_action(qapp):
    """真素材（没有就 skip）：大肥鱼那套 - 5 个系统姿势 = 全能点名

    菜单分组/切块的**并集**必须盖满全集 —— "106 个动作全搬, 不是挑几个"
    (定调 12), 哪怕漏一个都算没搬完。

    基准取**她实际在用的模型目录**（`_animation_model()`），不是仓库里那份
    `assets/pet/dafeiyu`：2026-11-04 起，完整抽帧（241 帧/动作，在
    `PURESIS_FULL_FRAMES` 或 `D:\\AI\\pet_frames`）会被优先采用，仓库那 32 帧
    只是回落档。写死 ASSETS_DIR 的话，装了完整版反而会判"没盖满"。
    """
    from src.gui.desktop_overlay import DesktopOverlay
    from src.gui.pet_animation import find_animations

    if not find_animations(DesktopOverlay.ASSETS_DIR / "pet/dafeiyu"):
        pytest.skip("assets/ 不在盘上（全新 clone）")
    pet = make_pet(qapp, DesktopOverlay.ASSETS_DIR, persona="大肥鱼")
    try:
        anims = find_animations(pet._animation_model())
        assert anims, "登记了大肥鱼却没有可播动作"
        avail = pet._performable_actions()
        assert len(avail) == len(anims) - 5, (
            f"可点名 {len(avail)} != 目录 {len(anims)} - 5 系统姿势")
        menu = pet._action_menu
        assert menu is not None
        listed = []
        for act in menu.actions():
            if act.menu() is not None:
                listed += [a.text() for a in act.menu().actions()]
        assert sorted(listed) == sorted(avail), "菜单并集没盖满全集"
    finally:
        pet.deleteLater()
