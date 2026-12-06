"""Toast / 桌宠浮层 / 输入行 chibi —— 三条缺陷的对症门禁(P5-A 补)

对应用户报的三处:
  ① 输入框左边的人物和当前角色不符 —— ChibiPet 的**旧图残留**
  ② Toast 又旧又截断 —— 取色走旧 Theme、宽度用**错字体**量、还硬砍到 400px
  ③ 桌宠名字/人物对不上 + 名字只剩上半截 —— 18px 写死标签配 pt 字号

断口一律落在**画出来了什么 / 取值从哪来**: 实测像素取色、pixmap 身份、字体口径、
内联表选择器的作用域。不断"规则写了什么"(那层全绿而渲染全错, 这个仓发生过多次)。

离屏平台的前提(实测): **有字体度量**(default 12pt 行高 17、px15 行高 15、
"已切换到 凯尔希 (Kelsier)" 宽 306/270), 所以宽度类断言能真跑; 但**没有字形**,
所以断言不用"墨迹行数", 用几何/取色/身份。
"""
import os
import re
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
def _pin_tokens():
    """令牌层是**进程级单例**: 每个用例从已知起点出发, 收尾归位给后面的文件

    字号基准也要归位(`set_base_font_size`): 它是**第三个**全局单例, 而 px 出口
    (`px_mono_font`) 要按它缩放 —— 前面某个文件把它留在非默认档(实测 base=12 时
    `px_mono_font(15)` 给 14px), 于是"标签字号 == 令牌 body"这种断言会假红。
    门禁因此改断**出口的值**(px_mono_font(...)), 不写死数字。
    """
    from src.gui import styles
    base = styles.get_base_font_size()
    styles.set_base_font_size(13)          # 默认档, 与本仓其它用例的归位值一致
    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    yield
    _cleanup_toasts()
    styles.set_persona_accent("silver_wolf")
    styles.set_theme_mode("dark")
    styles.set_base_font_size(base)


def _cleanup_toasts():
    """Toast 的活跃表是**类级**共享状态(与 test_chat_glass 的收尾同一笔账)"""
    from src.gui.toast import ToastWidget
    ToastWidget._active_toasts.clear()


def _dispose(w, qapp):
    """顶层窗口收尾: 停子定时器 + deleteLater + 真的派发 DeferredDelete"""
    from PyQt6.QtCore import QEvent, QTimer
    try:
        w.hide()
        for t in w.findChildren(QTimer):
            t.stop()
        w.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except Exception:
        pass


# ══════════════════════════════════════════════════════════
#  小工具
# ══════════════════════════════════════════════════════════
def _rgba(spec):
    """'#rrggbb' / '#rrggbbaa' / 'rgba(r,g,b,a)' → (r, g, b, a)"""
    s = str(spec).strip()
    if s.startswith("#"):
        h = s[1:]
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)
        if len(h) == 8:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16))
    m = re.match(r"rgba?\(([^)]*)\)", s)
    if m:
        v = [p.strip() for p in m.group(1).split(",")]
        a = float(v[3]) if len(v) > 3 else 1.0
        # 令牌层两种写法都用: 0~255 整数, 或 0~1 浮点
        ch = [int(round(float(p) * 255)) if "." in p else int(float(p)) for p in v[:3]]
        return (ch[0], ch[1], ch[2], int(round(a * 255)))
    raise AssertionError(f"看不懂的颜色写法: {spec!r}")


_BARE = "<裸声明"


def _selectors(sheet):
    """QSS 里每条规则的**选择器组**(逗号拆开) + 花括号**之外**的裸声明

    ⚠️ 一张**没有花括号**的表("background: transparent;")也必须算进来: 它整张就是
    声明体, 作用域是"本控件 + 全部子孙"(等价 `*{...}`)。第一版只扫 `xxx {` 那种形态,
    于是这条漏网 —— 变异 M13 把 `#PetImage { ... }` 改回裸声明, 门禁照样全绿。
    门禁要关**类**, 不能只关它当时见过的那个**档**。

    ⚠️ 补的是同一个洞的**另一半**: `"#A{...} background: green;"` —— 花括号**之后**
    还挂着的裸声明, `([^{}]+){` 一个字符都抓不到。裸声明的作用域是整棵子树, 落在
    花括号前还是后**没有区别**, 判据就不该只认前一种写法。
    注释先剥掉再判 —— `/* ... */` 不是声明(与 test_glass_decor / test_chat_theme_switch
    同一条口径), 否则"表尾跟一句注释"会被误报成裸声明。
    """
    body = re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)
    if not body.strip():
        return []
    out = []
    for chunk in re.findall(r"([^{}]+)\{", body):
        out.extend([s.strip() for s in chunk.split(",") if s.strip()])
    tail = body.rsplit("}", 1)[-1].strip()
    if tail or "{" not in body:
        out.append(f"{_BARE}: 不在任何规则里 {tail[:40]!r}")
    return out


def _is_scoped(sel):
    """选择器是否**每一段**都被 `#objectName` 锚住(禁裸类型 / 禁裸声明)

    `#Toast` / `QLabel#ToastMsg` / `#Dlg QLabel#x` 算合规 —— 末一种的**后一段**也
    带 `#`, 匹配面被钉死在那个名字上。

    ⚠️ 只看"含不含 `#`"不够: `#Toast QLabel` 含 `#`, 但后一段是裸类型 ——
    它匹配的是 `#Toast` 子树里的**全部** QLabel, 正是裸声明那种"连子孙一起匹配"
    的作用域, 所以判据是**逐段**看, 不是整串看。
    (原判据写的是 `sel.startswith("#")`, 那是**过严**: 合规的
    `QLabel#ToastMsg` 被算成不合规 —— 过严的门禁会教人绕开它。)
    """
    if sel.startswith(_BARE):
        return False
    parts = [p for p in re.split(r"[\s>+~]+", sel.strip()) if p]
    return bool(parts) and all("#" in p for p in parts)


def _assert_sheets_are_scoped(root, ctx, qapp):
    """子树里每张内联表的选择器都必须 #objectName 限定(禁裸类型/裸声明)

    为什么是**整个子树**: 裸声明在本控件子树内等价于 `*{...}` —— 匹配的是子孙,
    而不只是自己。所以"这件是叶子、裸着没事"不能当通则用; 自建弹窗(嵌真实子控件)
    更不行。契约件(glass_decor 认领 objectName 的那批)连表都不该自带。

    判据在 `_is_scoped()` —— **逐段**要求 `#objectName`, 不是"整串以 # 开头"。
    后者过严(把合规的 `QLabel#ToastMsg` 判成违规), 两个方向的自检见
    `test_scoped_selector_criterion_itself`。
    """
    from PyQt6.QtWidgets import QWidget
    bad = []
    for w in [root] + root.findChildren(QWidget):
        sheet = w.styleSheet()
        if not sheet:
            continue
        for sel in _selectors(sheet):
            if not _is_scoped(sel):
                bad.append((w.__class__.__name__, w.objectName() or "<无名>", sel))
    assert not bad, (
        f"{ctx}: 有 {len(bad)} 条不带 # 限定的内联选择器 —— 裸选择器在子树里相当于 "
        f"*{{...}}, 会连子孙一起匹配、并在更近一层压过玻璃契约: {bad}")


def test_scoped_selector_criterion_itself(is_not_the_real_gate=None):
    r"""判据自己的判据 —— **过松**和**过严**两个方向都要能被打红

    这条例外不是"漏判"而是"误判": 原判据写 `sel.startswith("#")`, 于是**合规**的
    `QLabel#ToastMsg`(类型 + objectName —— 比裸 `#ToastMsg` 还窄, 因为它把类型也钉死了)
    被算成不合规。过严的门禁会教人绕开它, 比漏判更坏。

    另一半是漏判: 裸声明挂在花括号**之后**(`"#A{...} background: green;"`)时
    `([^{}]+)\{` 一个字符都抓不到 —— 而裸声明的作用域是本控件**子树**(等价 `*{...}`),
    落在花括号前还是后没有区别, 判据就不该只认前一种写法。

    (参数是个占位: 本用例不建控件、不碰 qapp, 故意让它在没有 Qt 的宿主里也能跑。)
    """
    # 该判违规的 —— 三种形态: 裸类型 / 裸声明 / **只锚住了前一段**
    for sheet in (
        "QLabel { color: red; }",                    # 裸类型
        "QPushButton:hover { color: red; }",         # 裸类型 + 伪态
        "* { color: red; }",                         # 通配
        "background: transparent;",                  # 整张表没有选择器
        "#Toast { color: red; } background: green;",  # 裸声明**挂在花括号之后**
        "#Toast QLabel { color: red; }",             # 含 `#` 但后一段仍是裸类型
        "QWidget#settingsPanel QLabel { color: red; }",
    ):
        assert [s for s in _selectors(sheet) if not _is_scoped(s)], \
            f"这条该判违规却放过了: {sheet!r}"

    # 该判合规的 —— 每一段都被 #objectName 锚住
    for sheet in (
        "#Toast { color: red; }",
        "QLabel#ToastMsg { color: red; }",
        "QPushButton#wxQrCopy:hover { color: red; }",
        "#Dlg QLabel#x { color: red; }",
        "#Toast { color: red; }\n/* 注释结尾 —— 注释不是声明 */",
    ):
        assert not [s for s in _selectors(sheet) if not _is_scoped(s)], \
            f"这条是合规的却被判违规: {sheet!r}"


def _shown_file(label, table):
    """标签上那张 pixmap 是 table 里的哪一款(不在表里 ⇒ None = 旧图残留)"""
    px = label.pixmap()
    if px is None or px.isNull():
        return None
    key = px.cacheKey()
    for fn, p in table.items():
        if p is not None and not p.isNull() and p.cacheKey() == key:
            return fn
    return None


def _pet_need_height(ov):
    """浮层布局**至少要**多高才不切件: 图 + 间距 + 名字行(名字收起时不算)"""
    lay = ov.layout()
    m = lay.contentsMargins()
    need = m.top() + m.bottom() + ov._image_label.height()
    if not ov._name_label.isHidden():
        need += lay.spacing() + ov._name_label.height()
    return need


# ══════════════════════════════════════════════════════════
#  ② Toast
# ══════════════════════════════════════════════════════════
def test_toast_sits_on_an_opaque_overlay_base(qapp):
    """Toast 的底 = 令牌 `overlay_bg` 且**不透明** —— 顶层窗口底下没有可透的层

    为什么是 overlay 不是 bg_card: 它是 FramelessWindowHint|Tool 的顶层窗口,
    底下没有可叠的层; 而 bg_card 在深色档是 rgba(255,255,255,0.06) 的**纱**,
    用在这里会直接透出桌面(与微信二维码弹窗同一个坑)。

    断三层: ①前提 —— bg_card 确实是纱、overlay_bg 确实不透明(否则本用例无区分度)
    ②内部**众数像素** == overlay_bg ③alpha 满(顶层窗口的底要能盖住后面的一切)。
    用众数而不是单点: 单点可能落在字形/边框上。

    ⚠️ 两条断言各管一条路, **别删任何一条**(下面都是实测的机制, 别照猜):
      · alpha 子句管"真的刷了那层纱" —— grab() **不会**把半透明压到黑上, 刷
        bg_card 时众数像素就是 (255,255,255,15), 这条会红;
      · RGB 子句管"色值取自令牌", 也管另一条更阴的路: QColor 解析不了
        "rgba(r,g,b,a)" 串, 会退化成**不透明黑** (0,0,0,255) —— 此时 alpha 子句
        反而过得去, 只有 RGB 子句能红。
    """
    from collections import Counter

    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QWidget

    from src.gui import styles
    from src.gui.toast import ToastWidget

    tok = styles.resolved_tokens()
    # v3「台面」: 卡片面从"白纱"翻成实色 —— 前提断言跟着翻。
    # 留这条不是为了好看: 它同时挡住"有人把 bg_card 改回 rgba 半透明"的倒退,
    # 那种改法会让 Toast 底下透出桌面(顶层窗口下面没有可透的层)。
    assert _rgba(tok["bg_card"])[3] == 255, \
        f"v3 的卡片面必须是实色({tok['bg_card']!r}) —— 纱面已随 v2 退场"
    assert _rgba(tok["overlay_bg"])[3] == 255, \
        f"overlay_bg 不是不透明色: {tok['overlay_bg']!r} —— 顶层弹窗要的就是不透明底"

    t = ToastWidget(None, "设置已保存", "success")
    try:
        t.ensurePolished()
        img = t.grab().toImage()          # grab() = 真的走一遍 paintEvent
        hist = Counter()
        for y in range(12, img.height() - 12):
            for x in range(12, img.width() - 12):
                c = img.pixelColor(x, y)
                hist[(c.red(), c.green(), c.blue(), c.alpha())] += 1
        assert hist, f"控件太小, 内区没有任何像素({img.width()}x{img.height()})"
        top, hits = hist.most_common(1)[0]
        share = hits / sum(hist.values())
        assert share > 0.5, (
            f"内区像素太杂(主色只占 {share:.0%}) —— 采样区或渲染有问题, "
            f"前几名: {hist.most_common(3)}")

        want = QColor(tok["overlay_bg"])
        assert top[3] == 255, (
            f"Toast 的底是**半透明**的(alpha={top[3]}, 众数像素 {top}) —— "
            f"顶层窗口用 bg_card 那层纱就是这个下场(底下没有可透的层, 直接透桌面)")
        delta = max(abs(a - b) for a, b in
                    zip(top[:3], (want.red(), want.green(), want.blue())))
        assert delta <= 2, (
            f"Toast 的底 {top[:3]} != 令牌 overlay_bg {tok['overlay_bg']}"
            f"(模式 {tok['mode']}, 差 {delta})")
    finally:
        _dispose(t, qapp)


def test_toast_corner_radius_comes_from_the_radius_catalog(qapp, monkeypatch):
    """Toast 的圆角取 radius 目录的 card 档, 且**读的是目录**不是字面量

    来处: spec §3.4 的圆角阶梯(卡片 12 / 气泡 14 / 按钮 9 / 输入 9 / 抽屉 16)与
    §2.3 表里 Toast 那一行 —— 它是浮在内容上的一张卡(不是抽屉: 不滑出、不做导航
    容器) ⇒ 卡片档。改前 paintEvent 里两处都写死 10: 与阶梯上任何一档都不等,
    却因为"没有规则"谁也管不着(P7 复核时把它划在判据外, 2026-09-17 收口)。

    判据两层(缺一不可):
      ① **角像素**: 半径越大, 角上那个像素越空。实测(离屏, 同一个填充/同一条边框)
         radius.card=4 时 (3,3)=255 实心、=12 时 132、=24 时 0;
      ② **取值来源**(拨动常量看消费方跟不跟): 把令牌的 radius.card 拨到 4 与 24,
         同一个控件重画, (3,3) 必须跟着变 255 / 变 0。只比对"当下这个值"分辨不出
         "读目录"与"恰好写了个 12"(本仓老坑: 竖直 180° 的换算结果与硬写的四个数
         逐字节相同)。
    """
    from src.gui import styles
    from src.gui.toast import ToastWidget
    import src.gui.toast as toast_mod

    tok = styles.resolved_tokens()
    card = tok["radius"]["card"]
    assert card == 10, f"前提: 视觉语言 v3(2026-11-02)的卡片档是 10, 目录里是 {card}"

    def corner_alpha(radius_card, x=2, y=2):
        fake = dict(tok, radius=dict(tok["radius"], card=radius_card))
        monkeypatch.setattr(toast_mod, "resolved_tokens", lambda: fake)
        # 无父 ⇒ 不定位; grab() 只走 paintEvent, 与定位无关
        t = ToastWidget(None, "设置已保存", "success")
        try:
            assert t._radius == radius_card, (
                f"控件读到的圆角 {t._radius} != 令牌里的 {radius_card} —— "
                f"圆角没从目录走")
            img = t.grab().toImage()
            assert img.width() > 8 and img.height() > 8, \
                f"grab() 没给出可采样的图: {img.width()}x{img.height()}"
            return img.pixelColor(x, y).alpha()
        finally:
            _dispose(t, qapp)

    a4, a12, a24 = corner_alpha(4), corner_alpha(card), corner_alpha(24)
    # 采样点 (2,2) 的实测阶梯（2026-11-02 v3 复核，卡面 300×66）：
    #   radius 4 → 255（实心）、6 → 90、10 → 0、16 → 0、24 → 0
    # 采样点必须**避开**"r 与采样半径巧合相切"的位置：(3,3) 在 r=10 时恰好压
    # 在圆角弧线内侧（实测 alpha=1，v2 的 16 档则远在弧外），那种巧合会让门禁
    # 随档位漂。改用 (2,2) 后，阶梯是单调的，阈值也就稳了。
    assert a4 >= 200, (
        f"radius.card=4 时角上该是**实心**（实测 255），现在 {a4} —— "
        f"小半径都圆不起来，说明圆角压根没在画")
    assert a12 <= 60, (
        f"角上 (2,2) 的 alpha={a12} —— 卡片档 {card}px 实测该是 0（几乎完全空掉）；"
        f"拿 255 说明圆角没跟上令牌")
    assert a24 <= 40, (
        f"radius.card=24 时角上该**空掉**（实测 0），现在 {a24} —— "
        f"拨大半径不跟 ⇒ 圆角不是从令牌目录来的")


def test_toast_centers_and_stops_at_the_parent_bottom_inset(qapp):
    """居中于父窗中轴 + 底边贴父窗给的锚线 —— spec §2.3「底部居中」的落地

    2026-09-17 用户裁决(实测真窗 1200x750): **贴窗底会 100% 压在输入框里**
    (Toast 落 (500,686)-(700,730), 输入框占 (116,632)-(843,742)) ⇒ 抬到输入行
    之上: 父窗给一条 `toast_bottom_inset()`(像素 = 底边离父窗底多远), Toast 按它
    落位。本判据断四件:
      ① 水平居中(中轴 ±1px —— 宽为奇数时整除会差 1);
      ② 底边 == 父窗底 - 锚线(±1px): 既不许压下去, 也不许飘上去;
      ③ 堆叠时**往上**让位, 且间距正好是 STACK_GAP(不许叠在一起);
      ④ 父窗没有这接口(历史抽屉那类) ⇒ 退回常量 BOTTOM_INSET。

    ⚠️ 父窗**不在屏幕原点**、且嵌在宿主里(偏移两层): 老实现把父窗宽高直接当屏幕
    坐标用(`x = 父宽 - 宽 - 20`、`y = 50` 就 move) —— 那种写法在原点上的窗口照样
    绿, 只有挪开原点才现形。所以本判据的父窗摆在宿主 (300,200) 里。
    """
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QWidget

    from src.gui.toast import ToastWidget

    class _ParentWithInset(QWidget):
        """给得出"底边安全线"的父窗 —— MainWindow.toast_bottom_inset 的最小替身"""

        INSET = 33

        def toast_bottom_inset(self):
            return self.INSET

    host = QWidget()
    host.move(300, 200)
    host.resize(600, 400)
    body = _ParentWithInset(host)
    body.setGeometry(10, 20, 400, 300)
    try:
        origin = body.mapToGlobal(QPoint(0, 0))
        assert origin.x() != 0 or origin.y() != 0, \
            "前提失效: 父窗得**不在屏幕原点**, 否则老写法照样绿"
        t1 = ToastWidget(body, "设置已保存", "success")
        try:
            got_c = t1.x() + t1.width() // 2
            want_c = origin.x() + body.width() // 2
            assert abs(got_c - want_c) <= 1, (
                f"没居中: Toast 中轴 {got_c}, 父窗中轴 {want_c}"
                f"(父窗全局原点 {origin.x()})")
            want_b = origin.y() + body.height() - body.INSET
            assert abs((t1.y() + t1.height()) - want_b) <= 1, (
                f"底边没贴锚线: Toast 底 {t1.y() + t1.height()}, 期望 {want_b}"
                f"(父窗底 {origin.y() + body.height()} - 锚线 {body.INSET})")

            # 不走 show_toast(): 那会起 200ms 滑入动画 + 3s 淡出定时器, 而本判据
            # 只关心堆叠几何
            ToastWidget._active_toasts.append((body, t1))
            t2 = ToastWidget(body, "第二条", "info")
            try:
                gap = t1.y() - (t2.y() + t2.height())
                assert abs(gap - ToastWidget.STACK_GAP) <= 1, (
                    f"第二条没往上让位: 两条间距 {gap}, 期望 {ToastWidget.STACK_GAP}"
                    f"(它底边 {t2.y() + t2.height()} vs 第一条顶边 {t1.y()}) —— "
                    f"间距为负就是叠在一起")
            finally:
                _dispose(t2, qapp)
        finally:
            _cleanup_toasts()
            _dispose(t1, qapp)

        # ④ 无钩子的父窗: 退回常量
        plain = QWidget(host)
        plain.setGeometry(10, 20, 400, 300)
        try:
            t3 = ToastWidget(plain, "设置已保存", "success")
            try:
                porigin = plain.mapToGlobal(QPoint(0, 0))
                want = porigin.y() + plain.height() - ToastWidget.BOTTOM_INSET
                assert abs((t3.y() + t3.height()) - want) <= 1, (
                    f"无钩子的父窗该退回 BOTTOM_INSET={ToastWidget.BOTTOM_INSET}: "
                    f"Toast 底 {t3.y() + t3.height()}, 期望 {want}")
            finally:
                _dispose(t3, qapp)
        finally:
            _dispose(plain, qapp)
    finally:
        _dispose(body, qapp)
        _dispose(host, qapp)


def test_toast_measures_with_the_font_that_draws_the_text(qapp, monkeypatch):
    """量宽度用的字体**必须就是画这段文字的那个字体** —— 断"取值从哪来"

    用户报的"已切换到 凯…": 旧代码用 `self.fontMetrics()` —— 那是控件**默认字体**
    (12pt), 而消息由 msg_label 以 `mono_font(11)` 画(pt 在本机 120 DPI 下 ×1.667,
    行高 37~43): 量出来的比需要的窄 38%~48%, 再叠一层 400px 硬顶 ⇒ 截断。
    离屏下两个字体恰好都不宽, **像素断不出**这条(所以旧缺陷在离屏也"看着正常"),
    于是这里断**来源**: 拿替身记下每个 QFontMetrics 是**用什么字体**建的、
    又**量了哪段文字**, 再要求它们与 msg_label 身上的字体逐项相同。
    """
    from PyQt6.QtGui import QFontMetrics
    from PyQt6.QtWidgets import QLabel

    from src.gui import toast as _toast
    from src.gui.design_tokens import FONT_SIZES
    from src.gui.styles import px_mono_font

    seen = []

    class _SpyFM:
        """记账用的 QFontMetrics: 先记字体, 再把调用转发给真身"""
        def __init__(self, font):
            self.font = font
            self.args = []
            self._real = QFontMetrics(font)
            seen.append(self)

        def horizontalAdvance(self, s):
            self.args.append(s)
            return self._real.horizontalAdvance(s)

        def __getattr__(self, name):
            return getattr(self._real, name)

    monkeypatch.setattr(_toast, "QFontMetrics", _SpyFM)
    msg = "已切换到 凯尔希 (Kelsier)"
    t = _toast.ToastWidget(None, msg, "info")
    try:
        lbl = t.findChild(QLabel, "ToastMsg")
        assert lbl is not None and lbl.text() == msg

        measured = [fm for fm in seen if msg in fm.args]
        assert measured, (
            "没有任何一次宽度测量量的是这条消息 —— 量宽度的 QFontMetrics 不是从本模块"
            "建的(旧写法 self.fontMetrics() 就是这条路: 它量的是控件默认字体)")
        fm = measured[0]
        drawn = lbl.font()
        # 期望值取**出口**(px_mono_font)而不是写死数字: 字号基准是全局的, 会随用户的
        # 字号设置整体缩放(写死数字的门禁在非默认档上假红)。
        want = px_mono_font(FONT_SIZES["sub"]).pixelSize()
        assert fm.font.pixelSize() == drawn.pixelSize() == want, (
            f"量的字体 px 号 {fm.font.pixelSize()} != 画的字体 px 号 "
            f"{drawn.pixelSize()}(px 出口给 {want}) —— 两把尺子量同一段字")
        assert fm.font.family() == drawn.family(), \
            f"量的字族 {fm.font.family()!r} != 画的字族 {drawn.family()!r}"
    finally:
        _dispose(t, qapp)


@pytest.mark.parametrize("base", [13, 24])
def test_toast_wraps_instead_of_truncating(qapp, base):
    """装不下就**换行**, 且窗口要**高到装下所有行** —— 不许硬截断

    旧写法 `setFixedWidth(min(max(text_width + 60, 200), 400))` + `setWordWrap(False)`:
    超长消息一律被 400px 砍掉, 用户在屏上看到的是"已切换到 凯…"。

    ⚠️ 只断 `height() > BASE_H` 是不够的 —— 那是"变高了", 不是"够高": 高度算错时
    (拿 `msg_fm.height()` 当整段文字的高、或 avail 少减了图标/间距)窗口照样比
    BASE_H 高, 而底下几行被切掉。本仓"气泡吞字"就是这个入口。
    判据取**内区高 ≥ 标签在真实可用宽上需要的行高**, 并跨字号基准断同一个不等式
    (行高随字号缩放, 单档只能盖住那一档)。
    """
    from PyQt6.QtGui import QFontMetrics
    from PyQt6.QtWidgets import QLabel

    from src.gui import styles
    from src.gui.toast import ToastWidget

    styles.set_base_font_size(base)        # 收尾由 _pin_tokens 归位
    cases = {
        "长CJK(可折行)": "已切换到 凯尔希 (Kelsier) —— 这条消息很长, 长到一行放不下" * 3,
        "含\\n的多行": "第一行\n第二行\n第三行",
    }
    for why, msg in cases.items():
        t = ToastWidget(None, msg, "info")
        try:
            lbl = t.findChild(QLabel, "ToastMsg")
            assert lbl.text() == msg, f"{why}: 消息被改写了(截断/加省略号) —— 要原样呈现"

            fm = QFontMetrics(lbl.font())
            natural = (fm.horizontalAdvance(msg)
                       + t.ICON_W + t.GAP + t.PAD_X * 2)
            if "\n" not in msg:
                assert natural > t._max_width(), (
                    f"{why}: 前提失效 —— 自然宽 {natural} 没超过上限 {t._max_width()}, "
                    f"本用例测不到换行")
            assert t.width() <= t._max_width(), \
                f"{why}: 宽度 {t.width()} 顶出了上限 {t._max_width()}(旧写法砍成 400)"
            assert lbl.wordWrap() is True, f"{why}: 放不下必须换行, 不许硬截断"

            avail = t.width() - t.ICON_W - t.GAP - t.PAD_X * 2
            need_h = lbl.heightForWidth(avail)
            inner = t.height() - t.PAD_Y * 2
            assert need_h > fm.height(), (
                f"{why}: 前提失效 —— 标签在 {avail}px 宽上只需一行高({need_h}px), "
                f"本用例测不到'多行需要更高的窗口'")
            assert inner >= need_h, (
                f"{why}(base={base}): 内区只有 {inner}px, 而标签在 {avail}px 宽上要 "
                f"{need_h}px —— 底下 {need_h - inner}px 的行会被窗口切掉")
        finally:
            _dispose(t, qapp)


def test_toast_width_is_clamped_to_its_parent(qapp):
    """宽度上限以**父窗口**为界 —— 对任何父窗宽都不许横向溢出

    旧写法只认 400 这个常数, 窄窗上会横着顶出去; 而"下限 MIN_W 包在钳位外面"是
    另一个坑: 父窗 200 时它返回 200 = 父宽, `_position_self` 的 x 算成 -20
    (右缘溢出 20px, 真机上被 WM 夹回 20 —— 看着像"贴左缘", 实际是算错了)。
    所以判据是**对任意父窗宽都成立的不等式**, 不是某一个宽度下的取值 ——
    只测 300px 那一档, 永远碰不到地板值。
    """
    from PyQt6.QtWidgets import QWidget

    from src.gui.toast import ToastWidget

    for pw in (900, 300, 200, 120):      # 宽 / 窄 / 比 MIN_W 还窄 / 极窄
        parent = QWidget()
        parent.resize(pw, 200)
        try:
            t = ToastWidget(parent, "消息" * 40, "info")   # 足够长 ⇒ 一定撞上限
            try:
                room = max(1, pw - 40)
                assert t.width() <= room, (
                    f"父窗 {pw}px: Toast 宽 {t.width()} 顶出了可用区 {room}px —— "
                    f"下限 MIN_W={ToastWidget.MIN_W} 不能压过父窗给的约束")
                assert t.width() <= ToastWidget.MAX_W, (
                    f"父窗 {pw}px: Toast 宽 {t.width()} 超过了硬顶 {ToastWidget.MAX_W}")
            finally:
                _dispose(t, qapp)
        finally:
            _dispose(parent, qapp)


def test_toast_inline_sheets_are_objectname_scoped(qapp):
    """Toast 子树里的内联表必须逐条 #objectName 限定(含"整件不许自带表"这条)

    旧代码给**控件自己**下发了一张 `ToastWidget {{ background/border }}` —— 裸类型
    选择器。它落得比契约更近, 于是压掉祖先下发的规则(就近级联覆盖); 而它嵌的两个
    QLabel 也在这张表的匹配范围里。现在两张表各归 `#ToastIcon` / `#ToastMsg`,
    控件自己不带表(底与边框改由 paintEvent 自己画)。
    """
    from src.gui.toast import ToastWidget

    t = ToastWidget(None, "设置已保存", "info")
    try:
        assert not t.styleSheet(), (
            "Toast 控件自己又带上了内联表 —— 底/边框归 paintEvent 画, 别退回 QSS, "
            "更别用裸类型选择器")
        _assert_sheets_are_scoped(t, "Toast", qapp)
    finally:
        _dispose(t, qapp)


def test_toast_accent_comes_from_the_persona_token(qapp):
    """图标 / 左缘条 / 边框的色 = 令牌里**当前角色**的那一档, 不是写死的霓虹青

    这是缺陷②"取色走旧 Theme"的另一半 —— 只断"底不是 bg_card"盖不住它: 把
    `_accent` 钉回 `#00e5ff`, 底那条照样绿, 而用户看到的图标/彩条又不跟角色色了。
    断"取值从哪来": 四种类型各取哪一格由**语义**定(信息=角色色, 其余各归其语义键),
    期望值从令牌层现取, 不写死色号。
    """
    from PyQt6.QtWidgets import QLabel

    from src.gui import styles
    from src.gui.toast import ToastWidget

    tok = styles.resolved_tokens()
    want = {"info": tok["primary"], "success": tok["success"],
            "warning": tok["warning"], "error": tok["error"]}
    assert len(set(want.values())) == 4, \
        f"前提失效: 四档语义色有重合 {want} —— 分不出是哪一格取错了"

    for ttype, color in want.items():
        t = ToastWidget(None, "消息", ttype)
        try:
            assert t._accent == color, (
                f"{ttype} 档取的是 {t._accent!r}, 令牌里该档是 {color!r}"
                f"(写死霓虹青就是这个下场)")
            icon = t.findChild(QLabel, "ToastIcon")
            assert icon is not None and color in icon.styleSheet(), (
                f"{ttype} 档图标色不是 {color}: "
                f"{icon.styleSheet() if icon is not None else None!r}")
        finally:
            _dispose(t, qapp)

    # 换角色 ⇒ 信息档的色跟着换(取的是**当下**的角色色, 不是构造时烘死的常数)
    styles.set_persona_accent("凯尔希")
    other = styles.resolved_tokens()["primary"]
    assert other != tok["primary"], "前提失效: 换个角色后角色色没变"
    t = ToastWidget(None, "消息", "info")
    try:
        assert t._accent == other, f"换角色后信息档还是 {t._accent!r}, 应为 {other!r}"
        assert other in t.findChild(QLabel, "ToastIcon").styleSheet()
    finally:
        _dispose(t, qapp)


def test_toast_signals_when_a_line_cannot_be_broken(qapp):
    """不可断的长串**必须留下"被截了"的痕迹** —— 不许无声地少一截

    Qt 只在空格 / CJK 字间 / 连字符等处折行: 一长串无空格的 ASCII(路径 / hash /
    长文件名)**整段不折**, `heightForWidth` 只回一行高, 于是标签把超出部分静默裁掉
    —— 实测 "A"*200 在 424px 宽上有 84% 不可见, 连省略号都没有。这种情形退到省略号:
    至少让人**看见**它被截了(旧代码那种"一律砍成 400px"的观感, 只该在这种情况下出现)。
    """
    from PyQt6.QtGui import QFontMetrics
    from PyQt6.QtWidgets import QLabel

    from src.gui.toast import ToastWidget

    msg = "A" * 200
    t = ToastWidget(None, msg, "info")
    try:
        lbl = t.findChild(QLabel, "ToastMsg")
        avail = t.width() - t.ICON_W - t.GAP - t.PAD_X * 2
        fm = QFontMetrics(lbl.font())
        assert fm.horizontalAdvance(msg) > avail, "前提失效: 这条消息在可用宽里放得下"
        probe = QLabel(msg)               # 用**原串**量: 标签上那张已经换成省略号版了
        try:
            probe.setFont(lbl.font())
            probe.setWordWrap(True)
            assert probe.heightForWidth(avail) <= fm.height(), \
                "前提失效: Qt 居然给这条串折行了 —— 本用例要测的是'折不动的串'"
        finally:
            probe.deleteLater()

        assert lbl.text() != msg and lbl.text().endswith("…"), (
            f"不可断的长串被静默裁掉了, 屏上没有任何'被截'的痕迹: "
            f"{lbl.text()[:40]!r}(共 {len(lbl.text())} 字)")
        assert lbl.text().startswith("A" * 10), "省略号该留在**尾部**, 开头要原样"
    finally:
        _dispose(t, qapp)


# ══════════════════════════════════════════════════════════
#  ① 输入行 chibi
# ══════════════════════════════════════════════════════════
@pytest.mark.fast
def test_chibi_persona_switch_swaps_the_image(qapp):
    """切角色后标签上那张图**必须属于当前角色** —— 旧图残留就是用户报的那条

    两个入口(缺一个都会看到上一位的图):
      · `_current_emotion` 没跟着清 ⇒ 贴纸档的 `set_emotion("默认")` 在守卫处早退
        (它比的是"情绪变没变"), 于是从不 setPixmap —— 症状是"有时对有时不对",
        取决于上一位是不是贴纸档(头像档那条分支自己 setPixmap, 永远正常);
      · 分支没落地(角色不在表里/头像文件缺失)时没 `clear()` 兜底 ⇒ 留着上一位的图。

    判据用**身份**而不是"跟上一张不同": 标签上那张必须在**当前角色**的 _pixmaps
    里查得到 —— 换角色时 _pixmaps 已清空重灌, 上一位那张自然查不到。
    变异(去掉 `_current_emotion = None` / 去掉 `clear()`)必须变红。
    """
    from src.gui.chibi_pet import ChibiPet, PERSONA_MAPS

    pet = ChibiPet(size=100)
    try:
        pet.set_persona("银狼")
        assert pet._pixmaps, "银狼贴纸素材没加载 —— 本用例的前提没了"
        first = _shown_file(pet, pet._pixmaps)
        assert first in PERSONA_MAPS["银狼"][0].values(), \
            f"银狼档下标签上不是银狼的表里的图: {first!r}"

        pet.set_persona("流萤")          # ← 这一步在修复前**图不变**
        assert pet._pixmaps, "流萤贴纸素材没加载"
        got = _shown_file(pet, pet._pixmaps)
        assert got is not None, (
            "切到流萤后标签上留着一张**不属于流萤**的图 —— 旧图残留"
            "(贴纸档的图只由 set_emotion('默认') 落地, 而它会被 _current_emotion 的"
            "守卫早退掉)")
        assert got in PERSONA_MAPS["流萤"][0].values(), f"流萤档下是别的图: {got!r}"

        pet.set_persona("银狼")          # 反向那一步也得对(用户实测: 两个方向都卡)
        back = _shown_file(pet, pet._pixmaps)
        assert back in PERSONA_MAPS["银狼"][0].values(), f"切回银狼后是别的图: {back!r}"

        pet.set_persona("凯尔希")        # 头像档
        assert pet._is_avatar_mode is True
        assert _shown_file(pet, pet._pixmaps) == "__avatar__"

        pet.set_persona("查无此人")      # 分支没落地 ⇒ 宁可空白也不要错的图
        px = pet.pixmap()
        assert px is None or px.isNull(), \
            "角色不在表里时标签上还留着上一位的图(缺 clear() 兜底)"
    finally:
        _dispose(pet, qapp)


def test_pet_fade_actually_renders_and_holds_invisible(qapp):
    """淡入淡出**必须真渲染**, 且淡出后**保持**不可见 —— 两条都是像素判据

    旧写法两处静默失效: 属性全对, 屏幕全错。
      · `QPropertyAnimation(self, b"windowOpacity")` —— 桌宠是输入行里的**子控件**,
        Qt 对非顶层直接忽略 setWindowOpacity: 写完 `windowOpacity()` 读回仍是 1.0,
        抓父控件渲染的像素**逐字节不变**;
      · 动画存的是**局部变量** —— `QPropertyAnimation(target, prop)` 第一参是
        **target 不是 parent**, 出函数即被 GC, `finished` 永不触发(旧代码在那儿
        连 `hide()` 都没跑过)。
    所以判据不能读 `windowOpacity()`(它本来就读得出来), 必须量**画出来了什么**:
    桌宠矩形内的墨迹(与背景的最大 RGB 差)要和效果器 opacity **成比例**。

    淡出收尾还有第三条: 效果器**不能摘** —— 摘掉等于把不透明度重置回 1, 桌宠当场
    弹回全亮; 而它又不 `hide()`(理由见 `chibi_pet._hide_timer` 那段: hide() 会让
    输入行的 input_field 由 x=68/w=477 跳到 x=12/w=533)。

    变异(逐条必须变红): 换回 windowOpacity / 动画不挂 self / 淡出也
    `setGraphicsEffect(None)` / 淡出收尾改回 `hide()`。
    """
    from PyQt6.QtWidgets import QWidget, QGraphicsOpacityEffect
    from PyQt6.QtCore import QEventLoop, QTimer
    from src.gui import chibi_pet as cp
    from src.gui.chibi_pet import ChibiPet

    host = QWidget()
    host.resize(300, 300)
    host.show()
    pet = ChibiPet(size=100)
    pet.setParent(host)
    pet.move(20, 20)
    pet.show()
    pet.set_persona("凯尔希")           # 头像档: 图大、好量
    assert pet._pixmaps, "凯尔希素材没加载 —— 本用例的前提没了"

    def pump(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def ink():
        """父控件渲染图上, 桌宠矩形内的最大墨迹 —— 合成是**线性**的

        **不能量 alpha**: grab() 出来的图在控件矩形内 alpha 恒 255(实测)。
        """
        img = host.grab().toImage()
        bg = img.pixelColor(280, 280)
        best = 0
        for y in range(2, pet.height(), 3):
            for x in range(2, pet.width(), 3):
                c = img.pixelColor(pet.x() + x, pet.y() + y)
                best = max(best, max(abs(c.red() - bg.red()),
                                     abs(c.green() - bg.green()),
                                     abs(c.blue() - bg.blue())))
        return best

    def opacity():
        eff = pet.graphicsEffect()
        return eff.opacity() if isinstance(eff, QGraphicsOpacityEffect) else None

    try:
        # ── 淡入: 起步半透明, 收尾全亮且不再挂效果器 ──
        pet._fade_in()
        assert opacity() == cp.FADE_IN_FROM, \
            f"淡入没从 FADE_IN_FROM 起(读到 {opacity()}) —— 是全亮起步?"
        start_ink = ink()
        pump(cp.FADE_IN_MS + 150)
        full_ink = ink()
        assert opacity() is None, "淡入收尾没摘掉效果器 —— 白白多一趟离屏合成"
        assert start_ink < full_ink * 0.6, (
            f"起步那帧的墨迹 {start_ink} 没比全亮 {full_ink} 暗 —— 不透明度没进渲染"
            "(载体换成了不渲染的那种, 如 windowOpacity)")

        # ── 淡出: 半程在中间, 收尾**保持**不可见 ──
        pet._fade_out()
        pump(cp.FADE_OUT_MS // 2)
        assert 0.0 < opacity() < 1.0, "淡出半程不透明度没在中间 —— 动画没在跑?"
        mid_ink = ink()
        assert 0 < mid_ink < full_ink, (
            f"淡出半程墨迹 {mid_ink} 不在 (0, {full_ink}) —— 不透明度没进渲染")
        pump(cp.FADE_OUT_MS // 2 + 200)
        assert ink() <= 2, \
            "淡出收尾还看得见 —— 摘了效果器就是把不透明度重置回 1, 桌宠当场弹回来"
        assert opacity() is not None, "淡出收尾不该摘效果器"
        assert pet.isVisible(), (
            "淡出把桌宠 hide() 了 —— 那会让输入行的 input_field 窜 56px"
            "(见 chibi_pet._hide_timer 那段实测)")

        # ── 淡入回来 ──
        pet._fade_in()
        pump(cp.FADE_IN_MS + 150)
        assert ink() >= full_ink - 2, "淡出之后就淡不回来了"
    finally:
        _dispose(pet, qapp)
        _dispose(host, qapp)


def _pet_on_a_host(qapp):
    """起一只真·进布局的桌宠(父控件已 show) —— 两个淡出用例共用的架子"""
    from PyQt6.QtWidgets import QWidget
    from src.gui.chibi_pet import ChibiPet
    host = QWidget()
    host.resize(300, 300)
    host.show()
    pet = ChibiPet(size=100)
    pet.setParent(host)
    pet.move(20, 20)
    pet.show()
    return host, pet


def _pump(ms):
    from PyQt6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_pet_comes_back_after_fading_out(qapp):
    """淡出之后**必须能回来** —— 判据走 `react_to_text`, 不走 `_fade_in` 本体

    上面那条证的是"载体换对了、动画真进渲染"; 它证明不了"**什么时候**会去调
    `_fade_in`"。那是另一个面, 而本仓在这里真漏过:

      `set_emotion` 的守卫是 `emotion != self._current_emotion`, 而淡出的收尾是
      "停在 0 不透明度、**不** hide()"(理由见 `chibi_pet._hide_timer` 那段) ⇒
      `isVisible()` 恒为 True。两者一叠: 淡出之后**再说同一种情绪**会走早退,
      桌宠就一路隐形下去 —— 而且从界面状态上看不出来(控件还在、槽位还占着)。

    复现(实测, 离屏, 2026-09-15): 银狼 说过一句带"(开心)"的话 → 5s 后淡没 →
    再连说三句"(开心)" → 始终 `opacity == 0.0`。

    变异(逐条必须变红): 删掉 `_is_dimmed()` 那一支 / 把那一支改成无条件
    `_fade_in()`(后者由本用例最后一段守: 每来一条同情绪消息就闪一下)。
    """
    from PyQt6.QtWidgets import QGraphicsOpacityEffect
    from src.gui import chibi_pet as cp

    _host, pet = _pet_on_a_host(qapp)
    pet.set_persona("银狼")                 # 贴纸档: 才有"按情绪换图"这条路
    assert pet._pixmaps and not pet._is_avatar_mode, \
        "银狼素材没加载 —— 本用例的前提没了"

    def opacity():
        eff = pet.graphicsEffect()
        return eff.opacity() if isinstance(eff, QGraphicsOpacityEffect) else None

    try:
        # ① 一句带情绪的话 ⇒ 起倒计时, 且是亮着的
        pet.react_to_text("今天好开心(开心)")
        assert pet._hide_timer.isActive(), "带情绪的话没起倒计时 —— 前提没了"
        _pump(cp.FADE_IN_MS + 150)
        assert opacity() is None, f"情绪反应之后桌宠没回到全亮(读到 {opacity()})"

        # ② 倒计时到点 ⇒ 淡没(停在 0, 但**不** hide) —— 用真信号, 不用 5 秒真等
        pet._hide_timer.timeout.emit()
        _pump(cp.FADE_OUT_MS + 200)
        assert pet._is_dimmed(), "倒计时到点没把桌宠淡没"
        assert pet.isVisible(), "淡出把桌宠 hide() 了 —— 那会让输入框窜 56px"

        # ③ **同一种情绪**再说一句 ⇒ 必须回来(旧实现在这里早退, 一路隐形到底)
        pet.react_to_text("还是好开心(开心)")
        _pump(cp.FADE_IN_MS + 150)
        assert not pet._is_dimmed(), (
            "同一种情绪的后续消息没能让桌宠回来 —— 它会一直隐形到用户换一句别的"
            "话为止, 而 isVisible() 还是 True, 从界面状态上看不出来")

        # ④ 已经亮着时再来同情绪消息: 不该重新淡一次(那会看见它闪一下)
        assert pet.graphicsEffect() is None, "前提没成立: 上一支淡入没收干净"
        pet.react_to_text("又一次(开心)")
        assert pet.graphicsEffect() is None, (
            "亮着的时候又被重新淡了一次 —— 每来一条同情绪的消息桌宠就闪一下")
    finally:
        _dispose(pet, qapp)
        _dispose(_host, qapp)


def test_pet_switch_persona_cancels_the_pending_fade_out(qapp):
    """切角色要**取消**上一角色排的那次淡出 —— 头像档挨一下就无出路

    倒计时是 `react_to_text` 起的("这次情绪反应之后再留 5 秒"), 但它**跨角色**活着:
    银狼 面板上的一句话起表 → 用户切到凯尔希 → 表到点仍会打在新角色身上。

    头像档(凯尔希/普瑞赛斯)挨这一下就**再没有一条路能把它弄亮** ——
    `react_to_text` 与 `set_emotion` 都在首行因 `_is_avatar_mode` 早退,
    `set_persona` 同名又早退(所以"再点一次凯尔希"也没用); 实测 opacity 恒 0.0。

    断 `isActive()` 不是"实现细节"式断言: 那是**唯一**会调 `_fade_out` 的信号源还会
    不会响。这里不真等 5 秒 —— 全量测试里每多 5 秒都是税, 而"停表"这件事本身就是
    那个信号源被拆掉的可观测后果。
    """
    from PyQt6.QtWidgets import QGraphicsOpacityEffect
    from src.gui import chibi_pet as cp

    _host, pet = _pet_on_a_host(qapp)
    pet.set_persona("银狼")
    assert pet._pixmaps and not pet._is_avatar_mode, \
        "银狼素材没加载 —— 本用例的前提没了"

    def opacity():
        eff = pet.graphicsEffect()
        return eff.opacity() if isinstance(eff, QGraphicsOpacityEffect) else None

    try:
        pet.react_to_text("今天好开心(开心)")
        assert pet._hide_timer.isActive(), "带情绪的话没起倒计时 —— 前提没了"

        pet.set_persona("凯尔希")           # 头像档
        assert pet._is_avatar_mode and pet._pixmaps, \
            "凯尔希素材没加载 —— 本用例的前提没了"
        assert not pet._hide_timer.isActive(), (
            "切角色没停掉上一角色排的倒计时 ⇒ 到点会把**新角色**淡没, 而头像档 "
            "react_to_text / set_emotion / set_persona(同名) 三条路全早退, "
            "淡没之后就再没有一条路能把它弄亮")

        _pump(cp.FADE_IN_MS + 200)
        assert not pet._is_dimmed(), f"切到头像档之后还是暗的(读到 {opacity()})"
        assert pet.isVisible(), "头像档没显示出来"
    finally:
        _dispose(pet, qapp)
        _dispose(_host, qapp)


def test_fading_does_not_leak_animations_on_the_pet(qapp):
    """每淡一次不能**积**一支 QPropertyAnimation 在桌宠名下

    `_start_fade` 把动画写成 `QPropertyAnimation(eff, b"opacity", self)` —— 第三参
    `parent=self` 是为了**保活**(第一参是 **target** 不是 parent, 写成局部变量则出
    函数即被 GC、`finished` 永不触发, 见那个函数的 docstring)。保活的反面是: 不显式
    回收就**一直挂在 self 名下**。桌宠是常驻件、一天下来淡的次数不封顶, 而每支
    `QPropertyAnimation` 都连着一个 C++ 对象和一条属性轨道。

    两处回收各管一条路, 少一条就漏:
      · `_start_fade` 开头 `prev.deleteLater()` —— 被下一支**顶掉**的那支
        (高频触发: 淡入途中又来一条消息 ⇒ 立刻转淡出);
      · `_done` 里 `anim.deleteLater()` —— **自然收尾**的那支(届时已没人引用它)。

    实测(离屏, 2026-09-15, 未修前): 淡 4 轮 ⇒ 名下读到 4 支。

    为什么用 `findChildren` 而不是读 `self._fade_anim`: 那个属性只指"当前这一支",
    漏掉的正是不再被它指着、却还挂在 Qt 父子树上的那些 —— 而 Qt 的父子树才是
    "活着的对象"的定义。

    变异(必须变红): 删掉任一处 `deleteLater()`。
    """
    from PyQt6.QtCore import QPropertyAnimation
    from src.gui import chibi_pet as cp

    _host, pet = _pet_on_a_host(qapp)
    pet.set_persona("银狼")
    assert pet._pixmaps and not pet._is_avatar_mode, \
        "银狼素材没加载 —— 本用例的前提没了"

    try:
        # `set_persona` 自己就会起一次淡入(贴纸档的"默认"表情浮现) —— 先让它自然收尾
        # 再从头数。这一行顺带就是**自然收尾**那条路的第一次检查。
        _pump(cp.FADE_IN_MS + 200)
        assert not pet.findChildren(QPropertyAnimation), \
            "第一次淡入自然收尾没把动画回收 —— 前提没了"

        for i in range(4):
            pet.react_to_text(f"第{i}次好开心(开心)")   # 淡入
            # 不等它淡完就打倒计时 ⇒ 顶掉上一支(回收路径 ①)
            pet._hide_timer.timeout.emit()
            _pump(cp.FADE_OUT_MS + 200)                 # 淡出自然收尾(回收路径 ②)
            pet.react_to_text("还是好开心(开心)")        # 淡出之后从 0 再淡回来
            _pump(cp.FADE_IN_MS + 150)

        _pump(50)       # deleteLater 要过一趟事件循环才真删, 数之前先让它落地
        left = pet.findChildren(QPropertyAnimation)
        assert not left, (
            f"淡了 4 轮之后桌宠名下还挂着 {len(left)} 支 QPropertyAnimation —— "
            "每淡一次积一个, 直到进程结束。两处 deleteLater() 各管一条路"
            "(_start_fade 顶掉的那支 / _done 自然收尾的那支), 少一条就漏")
    finally:
        _dispose(pet, qapp)
        _dispose(_host, qapp)


# ══════════════════════════════════════════════════════════
#  ③ 桌宠浮层
# ══════════════════════════════════════════════════════════
def test_pet_overlay_name_follows_the_persona_and_fits_its_font(qapp):
    """名字 = 当前角色 + px 口径 + 标签高度**跟着字体行高**(别再写死 18)

    用户报的两半: "名字和人物对不上"(`set_persona` 原来只有一行赋值)与"名字只有
    上半部分"(18px 写死高度配 pt 字号 —— 本机 font_size=19 时那是 14pt/行高 37px,
    只放得下上半截)。

    变异: px_mono_font → mono_font(pt) / setFixedHeight 写回常数 / set_persona 里
    去掉名字与图那两行 —— 三条各自都得变红。
    """
    from PyQt6.QtGui import QColor, QFontMetrics

    from src.gui import styles
    from src.gui.design_tokens import FONT_SIZES
    from src.gui.desktop_overlay import DesktopOverlay
    from src.gui.styles import px_mono_font

    ov = DesktopOverlay(persona="银狼")
    try:
        lbl = ov._name_label
        assert lbl.text() == "银狼"
        want_px = px_mono_font(FONT_SIZES["body"]).pixelSize()   # 期望值取出口, 不写死
        assert lbl.font().pixelSize() == want_px, (
            f"名字字号不是 px 口径(pxSize={lbl.font().pixelSize()}, "
            f"ptSize={lbl.font().pointSize()}; px 出口给 {want_px}) —— "
            f"pt 在本机 ×1.667, 同一个界面两种字号")
        line_h = QFontMetrics(lbl.font()).height()
        assert lbl.height() == line_h, (
            f"名字标签高 {lbl.height()} != 字体行高 {line_h} —— 高度必须**由这个字体"
            f"自己的行高给**; 写死常数就会在某个字号档上只剩上半截(旧写法 "
            f"setFixedHeight(18) 配 pt 字号: 本机 font_size=19 时行高 37, 墨迹只有 18 行)")
        img = ov._image_label.pixmap()
        assert img is not None and not img.isNull(), "银狼档下图没落地"

        styles.set_persona_accent("凯尔希")     # 真机由 _update_persona_ui 先拨令牌
        ov.set_persona("凯尔希")
        assert lbl.text() == "凯尔希", "切角色后名字还是上一位的"
        assert ov._art()[0] == "avatars", f"图源目录没跟着换: {ov._art()[0]}"
        want = styles.resolved_tokens()["primary"]
        assert want in lbl.styleSheet(), \
            f"名字色不是当前角色色 {want}: {lbl.styleSheet()!r}"
        assert ov._image_label.pixmap() is not None \
            and not ov._image_label.pixmap().isNull(), "切角色后图没了(凯尔希头像没加载)"

        # 光晕色也得跟着角色色走: 本轮特意把它从构造里挪进 apply_theme(), 只断名字色
        # 的话, 把 setColor 从 apply_theme 里删掉照样全绿(切角色后光晕留上一档)。
        glow = ov._shadow.color()
        want_rgb = QColor(want)
        assert (glow.red(), glow.green(), glow.blue()) == \
            (want_rgb.red(), want_rgb.green(), want_rgb.blue()), (
            f"光晕色没跟着角色色 {want}: 实际 {glow.name()}")
        assert 0 < glow.alpha() < 255, f"光晕得是半透明的, 实测 alpha={glow.alpha()}"

        ov.set_persona("查无此人")      # 未登记角色: 宁可空白也不要错的图
        assert ov._art() is None, f"未登记角色不该给出图源表: {ov._art()!r}"
        px = ov._image_label.pixmap()
        assert px is None or px.isNull(), (
            "未登记角色下标签上还留着上一位的图 —— 名字写着'查无此人'、图上画着凯尔希, "
            "正是用户报的'名字和人物对不上'(旧库里确有 persona_id='默认角色' 这种记录)")
    finally:
        _dispose(ov, qapp)


def test_pet_overlay_minimize_hides_the_name_and_shrinks_the_image(qapp):
    """缩到 40px 时名字收起、窗口变矮, 且**图标签**跟着缩(否则图被窗口切掉)

    旧 minimize_mode 只改窗口与 `_pet_size`, 图标签还钉在 120 —— 缩到 40 时图被裁;
    名字那一行在 40px 窗口里也没地方放。
    """
    from src.gui.desktop_overlay import DesktopOverlay

    ov = DesktopOverlay(persona="银狼")
    try:
        assert ov._pet_size == 120
        assert not ov._name_label.isHidden(), "120px 档名字应当可见"
        big_h = ov.height()
        assert ov._image_label.width() == 120

        ov.minimize_mode()
        assert ov._pet_size == 40
        assert ov._image_label.width() == 40, (
            f"图标签还是 {ov._image_label.width()}px —— 缩到 40 时图会被窗口切掉")
        assert ov.width() == 40 + 20
        assert ov._name_label.isHidden(), "40px 档名字应当收起(放不下)"
        assert ov.height() < big_h, f"缩了但窗口没变矮({ov.height()} vs {big_h})"
        need = _pet_need_height(ov)
        assert ov.height() >= need, (
            f"40px 档窗口高 {ov.height()} < 布局需要 {need}px —— 图会被切掉一块")

        ov.minimize_mode()
        assert ov._pet_size == 120 and not ov._name_label.isHidden()
        assert ov._image_label.width() == 120
    finally:
        _dispose(ov, qapp)


@pytest.mark.parametrize("base", [10, 12, 19, 24])
def test_pet_overlay_window_is_tall_enough_for_its_layout(qapp, base):
    """窗口高 ≥ 布局需要的行高(图 + 间距 + 名字) —— 名字和图都得完整放得下

    断"够不够", 不断"比刚才矮": 只断变矮的话, 窗口高写回一个与字号无关的常数也能
    全绿, 而名字行高是随用户字号设置缩放的(实测标签高 base 10→12px、12→14、
    19→22、24→28)。所以跨档断同一个不等式 —— 四档就是可达范围的**两个端点 + 默认档
    + 用户当前档**(`set_base_font_size` 自己就把值钳在 10~24, 设 36 也只落到 24)。

    ⚠️ 如实说明本用例的**边界**: 旧写法 `_pet_size + 40` 在可达范围内并不切字
    (余量 +8~+21), 所以这里打的**不是**它 —— 打的是"窗口高必须 ≥ 布局需要"这条
    不变式: 谁把名字那一项漏掉(或把余量改小), 到 base 24 就会红。别把这条读成
    "旧公式有 bug"。
    """
    from src.gui import styles
    from src.gui.desktop_overlay import DesktopOverlay

    styles.set_base_font_size(base)          # 收尾由 _pin_tokens 归位
    ov = DesktopOverlay(persona="银狼")
    try:
        need = _pet_need_height(ov)
        assert ov.height() >= need, (
            f"base={base}: 窗口高 {ov.height()} < 布局需要 {need}px(图 "
            f"{ov._image_label.height()} + 间距 {ov.layout().spacing()} + 名字 "
            f"{ov._name_label.height()}) —— 名字会被切掉下半截")

        ov.minimize_mode()
        need40 = _pet_need_height(ov)
        assert ov.height() >= need40, (
            f"base={base}: 缩到 40px 后窗口高 {ov.height()} < 布局需要 {need40}px —— "
            f"图会被窗口切掉一块")
    finally:
        _dispose(ov, qapp)


def test_pet_overlay_inline_sheets_are_objectname_scoped(qapp):
    """浮层子树里的内联表也必须逐条 #objectName 限定(名字/菜单/图三张表)"""
    from PyQt6.QtWidgets import QWidget

    from src.gui.desktop_overlay import DesktopOverlay

    ov = DesktopOverlay(persona="流萤")
    try:
        sheets = {w.objectName(): w.styleSheet()
                  for w in [ov] + ov.findChildren(QWidget) if w.styleSheet()}
        assert "PetName" in sheets and "PetImage" in sheets and "PetMenu" in sheets, \
            f"名字/图/菜单三张表没齐: {sorted(sheets)}"
        _assert_sheets_are_scoped(ov, "桌宠浮层", qapp)
    finally:
        _dispose(ov, qapp)
