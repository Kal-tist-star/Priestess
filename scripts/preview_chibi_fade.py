"""输入行桌宠(ChibiPet)淡入淡出预览 —— D1 的**肉眼**验收口

用法:
    python scripts/preview_chibi_fade.py            # 两个场景, 出图 + 终端读数
    python scripts/preview_chibi_fade.py out.png    # 指定输出图

D1 = "淡出之后**同一种情绪**再也叫不回来" + "头像档没有出路", 已在 `7d52c17` 修掉。
修法有门禁(`tests/test_toast_pet_surfaces.py::test_pet_comes_back_after_fading_out`
等), 但**没有人肉眼看过** —— 门禁断的是墨迹读数, 而"看着像没反应"这种观感只有
看图才知道。本脚本补的就是这一眼。

两个场景(都是**真代码路径**, 不是摆状态):
  A 贴纸档(银狼): 说一句带(开心)的话 → 等自动淡出 → **再说一句同一种情绪**的话
                  ⇒ 该重新浮现(D1 的正面)。中间那格是"已经淡没了"。
  B 跨角色切头像档(凯尔希): 银狼的话起了 5 秒倒计时 → 立刻切凯尔希
                  ⇒ 到点时**不许**淡出(旧缺陷: 倒计时活过切换 ⇒ opacity 恒 0,
                  而头像档的 react_to_text/set_emotion 全在首行早退、同名 set_persona
                  又早退 ⇒ 再没有任何一条路能把它弄亮)。

────────────────────────────────────────────────────────────────────────
出图/读数的三个口径(改动前先读):

1. **墨迹量法用"父控件渲染图里桌宠矩形内与背景的最大 RGB 差"**, 不是 alpha。
   `grab()` 出来的图在控件矩形内 **alpha 恒 255**(实测, 见
   memory「QColor 不认 rgba() 串 / grab() 不压平半透明」)—— 按 alpha 量会得到
   "淡出前后一样", 一个看着很合理的假数。

2. **必须抓父控件**: 桌宠是**子控件**, 不透明度载体是 `QGraphicsOpacityEffect`,
   只在父控件那次渲染里合成。

3. **`isVisible()` 恒为 True** —— 淡出收尾是"停在 0 不透明度、不 hide()"(理由见
   `chibi_pet._hide_timer` 那段: hide() 会让输入行的输入框窜 56px)。所以"看不见"
   这件事只能从**像素**判, 不能问可见性; 本脚本把两个读数**都**印出来就是为了让
   这件事在图上一目了然。

4. **两个场景的桌宠不许同时在场上**。它们是各自的子控件且**同坐标**, 而口径 3 说
   淡出收尾不 hide() ⇒ 场景 A 那只不退场时, B 行读到的墨迹是 A 的残留。实测过一次
   假绿(质量审查 D5): B1/B2 墨迹 223, 而那一刻 pet_b 的 `opacity()` 是 **0.0** ——
   "看着有图"这件事根本没验到 B 那只。所以 main() 在场景之间显式让 A 退役, 并且
   B1/B2 除了墨迹还要断**不透明度**(墨迹单独一条不足以证明"是它在画")。
   B 行另有一条**指纹**判据 `B1≠B2`: B1 是贴纸档银狼(assets/chibi/)、B2 起是头像档
   凯尔希(assets/avatars/), 两个目录两张图, 必须变 —— 它抓的是"切档这一步有没有
   落地"。⚠️ 落格顺序也是判据的一部分: B1 得在 `set_persona` **之前**拍。第一版这里
   把 `set_persona` 写在了 B1 之前 ⇒ 三格全是凯尔希、B3 照样绿, 是这条指纹判据
   (逐字节相同)把它抓出来的, 不是肉眼。

平台用 windows(不是 offscreen): **图注要有字**, 而本机离屏平台 `families()` 为 0
(口径同 scripts/preview_input_row.py)。桌宠本身没有文字, 所以这条只关系到拼图的
标题行 —— 但没标题的拼图没人看得懂, 还是得开真平台。

⚠️ 本脚本**直接驱动** `ChibiPet` 的公开入口(`set_persona` / `react_to_text`),
所以它验的是**淡入淡出这套机制**。输入行那只在真机上**目前没有任何调用者**
(`ChatView.set_chibi_emotion` 全仓零调用, `react_to_text` 也无调用者) —— 端到端
接线是另一件事, 别拿这张图当"接上了"的证据。
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")
if os.environ.get("QT_QPA_PLATFORM") != "windows":
    # setdefault 不覆盖已设值 ⇒ 环境里若是 offscreen, 会**静默**出一张没有字的光板。
    # ⚠️ 模块级打印(早于 main() 里那句 stdout 重配) ⇒ 只用 ASCII 前缀。
    print("[!] 环境里已设 QT_QPA_PLATFORM=%r —— 本次拼图**不带图注**(离屏零字体); "
          "要带字请先 unset 它。" % os.environ["QT_QPA_PLATFORM"])

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QEventLoop, QRect, Qt, QTimer          # noqa: E402
from PyQt6.QtGui import QColor, QImage, QPainter                # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget               # noqa: E402

from src.gui import chibi_pet as cp                             # noqa: E402
from src.gui.chibi_pet import ChibiPet                          # noqa: E402

PET, GUT, HDR, PAD = 100, 130, 18, 8
BG = "#20242c"


def pump(app, ms):
    """真的跑一段事件循环 —— 属性动画靠它推进(processEvents 不够, 口径同
    scripts/preview_pet.py)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def ink(host, pet):
    """桌宠矩形内的墨迹 = 与背景的最大 RGB 差(口径 1/2)"""
    img = host.grab().toImage()
    bg = img.pixelColor(host.width() - 4, host.height() - 4)
    best = 0
    for y in range(2, pet.height(), 3):
        for x in range(2, pet.width(), 3):
            c = img.pixelColor(pet.x() + x, pet.y() + y)
            best = max(best, max(abs(c.red() - bg.red()),
                                 abs(c.green() - bg.green()),
                                 abs(c.blue() - bg.blue())))
    return best


def opacity(pet):
    """当前不透明度 —— **没有效果器就是 1.0**(不是"未知")

    淡入**收尾会摘掉**效果器、淡出收尾不摘(停在 0) ⇒ `graphicsEffect()` 为 None
    恰好等于"上一次是淡入、且已经结束" = 全不透明。印成 "None" 会被读成"没量到",
    判据也会跟着把"全亮"误判成"没浮现" —— 所以这里归一成 1.0, 读数与判据同一个口径。
    """
    eff = pet.graphicsEffect()
    return eff.opacity() if eff else 1.0


def crop(host, pet):
    return host.grab().toImage().copy(QRect(pet.x(), pet.y(), pet.width(), pet.height()))


def sig(img):
    """一格的指纹 —— 用来判"图到底换没换"

    ⚠️ 不能拿墨迹(那个 max)来判: 它是**饱和**的, 两张完全不同的图都可能给同一个数
    (实测: 银狼"默认"与"开心"在 _SILVERWOLF_MAP 里指向**同一个文件**, 而拿墨迹
    判只会说"没换" —— 碰巧蒙对; 换成两张不同的图它照样可能说"没换")。
    """
    im = img.convertToFormat(QImage.Format.Format_ARGB32)
    return hash(bytes(im.constBits().asstring(im.byteCount())))


def new_pet(host, x, persona):
    pet = ChibiPet(size=PET)
    pet.setParent(host)
    pet.move(x, HDR)
    pet.show()
    pet.set_persona(persona)
    return pet


def scene_a(app, host):
    """场景 A: 贴纸档 —— 淡没之后**同一种情绪**还能不能把它叫回来"""
    pet = new_pet(host, 10, "银狼")
    rows = []

    def step(label, act, wait):
        if act:
            act()
        pump(app, wait)
        img = crop(host, pet)
        rows.append((label, img, ink(host, pet), opacity(pet), pet.isVisible(),
                     sig(img)))

    step("A1 就位(默认)", None, cp.FADE_IN_MS + 150)
    # 用**思考**而不是开心: 银狼的"开心"与"默认"在 _SILVERWOLF_MAP 里是**同一个
    # 文件**, 拿它做 A1→A2 的对照等于什么都没验(那条素材缺口已登记在
    # desktop_overlay 的「角色 × 可见情绪」表里, 同一批素材的同一个洞)。
    step("A2 说句带(思考)的话", lambda: pet.react_to_text("让我想想呢（思考）"),
         cp.FADE_IN_MS + 150)
    hide_ms = pet._hide_timer.interval()          # **读**实际值, 不在这里另抄一个
    active = pet._hide_timer.isActive()
    step("A3 到点自动淡出", None, hide_ms + cp.FADE_OUT_MS + 250)
    step("A4 **同一情绪**再来一句", lambda: pet.react_to_text("再想想好了（思考）"),
         cp.FADE_IN_MS + 150)
    return pet, rows, hide_ms, active


def scene_b(app, host):
    """场景 B: 倒计时不许活过换角色 —— 头像档(凯尔希)没有别的情绪入口

    ⚠️ 落格顺序是**判据的一部分**: B1 必须在 `set_persona` **之前**拍, 否则
    "切到凯尔希"这一步从没被拍到过, B1/B2/B3 三格全是凯尔希 —— B3 照样是绿的
    (同一只从头撑到尾), 而"倒计时没活过换角色"这个结论**根本没验到**。这不是假设:
    2026-09-16 本脚本就是这么写的, 是 `B1≠B2` 那条指纹判据把它抓出来的(第一版
    B1/B2 指纹逐字节相同)。
    """
    pet = new_pet(host, 10, "银狼")
    rows = []

    def step(label, act, wait):
        if act:
            act()
        pump(app, wait)
        img = crop(host, pet)
        rows.append((label, img, ink(host, pet), opacity(pet), pet.isVisible(),
                     sig(img)))

    pet.react_to_text("让我想想呢（思考）")
    hide_ms = pet._hide_timer.interval()           # **读**实际值, 不另抄一个
    pump(app, 60)                                  # 让倒计时真的起来
    step("B1 银狼说完(倒计时在跑)", None, cp.FADE_IN_MS + 150)
    armed = pet._hide_timer.isActive()             # 切之前它得真的在跑, 否则 B 白跑
    step("B2 切到凯尔希(头像档)", lambda: pet.set_persona("凯尔希"),
         cp.FADE_IN_MS + 150)
    still_armed = pet._hide_timer.isActive()
    step("B3 等到倒计时该响的时刻", None, hide_ms + cp.FADE_OUT_MS + 250)
    return pet, rows, still_armed, armed


def build_sheet(rows_a, rows_b, out):
    cols = max(len(rows_a), len(rows_b))
    w = GUT + cols * (PET + PAD) + PAD
    h = HDR + 2 * (PET + PAD + HDR) + PAD
    sheet = QImage(w, h, QImage.Format.Format_ARGB32)
    sheet.fill(QColor(BG))
    pt = QPainter(sheet)
    pt.setPen(QColor("#e6edf3"))
    for i, (label, *_rest) in enumerate(rows_a):
        pt.drawText(GUT + i * (PET + PAD) + 2, HDR - 5, label.split(" ")[0])
    for r, (rows, name) in enumerate(((rows_a, "A 贴纸档 银狼"), (rows_b, "B 切头像档"))):
        y0 = HDR + r * (PET + PAD + HDR)
        pt.drawText(6, y0 + PET // 2, name)
        for i, (label, img, ink_v, *_rest) in enumerate(rows):
            x0 = GUT + i * (PET + PAD)
            pt.drawImage(x0, y0, img.scaled(PET, PET, Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            # 淡出档那格**本来就该是空的** —— 不写一句, 看图的人只会以为"图没出来"
            # (2026-09-16: 这一格就是这么被读错的)。只在**确实是空**时才写: 真没淡下去
            # (墨迹 > 2)时**不画**, 免得替一个失败画面背书 —— 那种情况看终端读数的判词。
            # 色用令牌层的 text_hint(同 scripts/probe_bar_surface.py 的图注口径)。
            if "淡出" in label and ink_v <= 2:
                pt.setPen(QColor("#8b949e"))
                pt.drawText(QRect(x0, y0 + PET // 2 - 15, PET, 14),
                            Qt.AlignmentFlag.AlignHCenter, "已淡出")
                pt.drawText(QRect(x0, y0 + PET // 2 + 1, PET, 14),
                            Qt.AlignmentFlag.AlignHCenter, "空 = 通过")
                pt.setPen(QColor("#e6edf3"))
    pt.end()
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(out))
    return out


def report(rows_a, rows_b):
    """逐格读数 + 判据。判据用 ASCII 判词(本机控制台是 GBK, 见 preview_pet 那段)"""
    bad = []
    print("场景 A(贴纸档 银狼):")
    print("  %-22s %6s %8s %10s %s" % ("步骤", "墨迹", "不透明度", "isVisible", "判据"))
    for label, _img, ink_v, op, vis, _s in rows_a:
        verdict = ""
        if label.startswith("A2") and ink_v < 12:
            verdict = "BAD 说了话却没浮现"
            bad.append("A2 墨迹 %d < 12" % ink_v)
        elif label.startswith("A3"):
            if ink_v > 2:
                verdict = "BAD 没淡下去"
                bad.append("A3 墨迹 %d > 2" % ink_v)
            if not vis:
                verdict = "BAD 被 hide() 了"
                bad.append("A3 hide() 了 —— 输入行的输入框会窜 56px")
        elif label.startswith("A4") and ink_v < 12:
            verdict = "BAD **同情绪叫不回来**(D1 复发)"
            bad.append("A4 墨迹 %d < 12 —— 淡没之后同一种情绪没能把它弄亮" % ink_v)
        print("  %-22s %6d %8.2f %10s %s" % (label, ink_v, op, vis, verdict))
    s1, s2, _s3, s4 = (r[5] for r in rows_a)
    print("  图: A1≠A2 %s(真的换了表情) | A2==A4 %s(同一种情绪回到同一张)"
          % (s1 != s2, s2 == s4))
    if s1 == s2:
        bad.append("A1 与 A2 的图一模一样 —— 这个情绪与默认档共用同一张素材, "
                   "「真的换了表情」那一半没验到(换一个情绪再跑)")

    print("场景 B(银狼 → 凯尔希, 头像档):")
    for label, _img, ink_v, op, vis, _s in rows_b:
        verdict = ""
        if label.startswith("B3") and ink_v <= 2:
            verdict = "BAD 头像档淡没了就再也回不来(D1 复发)"
            bad.append("B3 墨迹 %d ≤ 2 —— 倒计时活过了换角色" % ink_v)
        elif label.startswith(("B1", "B2")) and op < 0.5:
            # 墨迹**不能单独当"这只浮现了"的判据**: 万一还有别的桌宠同坐标残留,
            # 它会把"这只根本没淡入"读成"有图"。所以这里同时断不透明度。
            verdict = "BAD 这只没浮现(墨迹不是它的)"
            bad.append("%s 不透明度=%.2f —— 场景 B 的桌宠没淡入, 那一刻的墨迹是残留"
                       % (label, op))
        print("  %-22s %6d %8.2f %10s %s" % (label, ink_v, op, vis, verdict))
    # B1 是**贴纸档**银狼(assets/chibi/…)、B2 起是**头像档**凯尔希(assets/avatars/…),
    # 两个目录、两张图 —— 指纹必须变。不断这一条的话, "切到凯尔希"这一步若整个没生效
    # (比如 set_persona 早退、或角色名不在 PERSONA_MAPS 里走了 hide() 那条路),
    # 后面的 B3 照样可能是绿的(那只还是银狼, 它当然没淡出) —— 于是"头像档也有出路"
    # 这个结论根本没验到。
    b1, b2 = rows_b[0][5], rows_b[1][5]
    print("  图: B1≠B2 %s(切档真的换了图, 不是同一只撑到最后)" % (b1 != b2))
    if b1 == b2:
        bad.append("B1 与 B2 的图一模一样 —— 切到凯尔希这一步没落地(下面那条 B3 绿了"
                   "也不算数: 那还是银狼的图)")
    return bad


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        ROOT / ".superpowers" / "preview" / "chibi_fade.png")
    app = QApplication([])
    host = QWidget()
    host.resize(GUT + 4 * (PET + PAD) + PAD, HDR + 2 * (PET + PAD + HDR) + PAD)
    host.setStyleSheet("background:%s;" % BG)
    host.show()
    pump(app, 200)

    bad = []
    pet_a, rows_a, hide_ms, armed = scene_a(app, host)
    if not pet_a._pixmaps:
        print("[BAD] 银狼素材没加载 —— assets/ 不在? 本用例的前提没了")
        return 1
    if not armed:
        bad.append("A2 之后 _hide_timer 没起来 —— react_to_text 的门槛变了?")
    # ⚠️ 场景 A 那只**必须在这里退场**(质量审查 D5 实测出来的假绿): 两个场景的
    # 桌宠同坐标, 而淡出收尾是"停在 0 不 hide()"(见文件头口径 3) ⇒ 留着它, B 行
    # 读到的墨迹可能整个来自 A。实测过那一刻 pet_b 的 opacity 是 0.0, 而 B1/B2
    # 照样读到墨迹 223 —— 也就是"看着有图"这一条根本没验到 B 那只。
    pet_a._hide_timer.stop()
    pet_a.hide()
    pump(app, 50)
    pet_b, rows_b, still_armed, armed_b = scene_b(app, host)
    if still_armed:
        bad.append("B2 切角色之后 _hide_timer 还在跑 —— set_persona 没 stop 它")
    if not armed_b:
        bad.append("B1 那一刻 _hide_timer 根本没在跑 —— 场景 B 的前提没了"
                   "(倒计时都没起来, 后面 B3 绿了也说明不了什么)")

    bad += report(rows_a, rows_b)
    path = build_sheet(rows_a, rows_b, out)
    print("倒计时 : %dms(读自 _hide_timer.interval(), A2 后 armed=%s, B1 时 armed=%s)"
          % (hide_ms, armed, armed_b))
    print("拼图   : %s（A 行 4 格, B 行 3 格; 图注只标格号, 对应关系见上面的表）" % path)
    print("判据   : " + ("全部通过 [OK]" if not bad else "[BAD] " + "; ".join(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
