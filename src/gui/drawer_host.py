"""抽屉宿主 —— 四只抽屉(角色 / 数据 / 历史 / 记忆)共用的开合机制

**这一片为什么单独成文件**: 抽屉的"放到哪、多宽、怎么收、怎么拆"是几何与生命
周期，与"抽屉里画什么"是两件事。原先四只抽屉各自在 main_window 里手写三行 hide，
加第五只就要改五处 —— P3A-6 把集合收成 `_DRAWER_WIDTHS` 一处真相后，这层机制就
已经是自洽的一片了。

**内容 builder 没跟过来**（`_build_persona_into` / `_build_memory_into` /
`_build_data_into` / `_show_*` …）: 它们写的是内容面的控件与内联皮，与
`tests/test_smoke_glass.py` 的 `_INDIRECT_INLINE_SHEETS`（按「路径 + 类名.方法名」
计处数）咬在一起；机制搬走、内容留原地，两边的判据都不用动。

**两张表在这里而不是在 MainWindow 类体**: `type(win)._DRAWER_WIDTHS` 经 MRO 照样
取得到（`test_drawer_tables_are_keyed_alike` 就是这么读的），所以搬走不改变任何
外部可观测面；放同一片是为了让"加一只抽屉要补两行"的注释紧贴着那两行。

`eventFilter` 也在这片里: 它唯一的判据是「按下的对象是不是某只抽屉的遮罩」，
遮罩集合 `_drawer_backdrops` 由本片的 `_watch_drawer_backdrop` 写入、
`_dispose_drawer` 清除 —— 读写同片，搬开就是两处真相。
"""

from PyQt6.QtWidgets import QWidget


class DrawerHostMixin:
    # ── 角色/数据/历史/记忆 四个面板共用的抽屉开合 ────────────
    # 宽度(生产口径): 角色 330 / 数据 420 / 历史 340 / 记忆 340
    # **抽屉集合的两张表**(P3A-6 起是两张, 职责不同故不合并: 宽度是几何常量、
    # opener 是方法名, 混在一张表里两类信息会互相污染):
    #   _DRAWER_WIDTHS —— _hide_other_drawers / resizeEvent / _propagate_theme
    #   _DRAWER_OPENERS —— 切角色时重开还开着的那只
    # 键集必须一致(加第六只抽屉时两张都要补一行), 由
    # tests/test_smoke_glass.py::test_drawer_tables_are_keyed_alike 钉住 ——
    # 漏补 OPENERS 只会让"切角色跟随"静默失效, 没有任何断言会红。
    _DRAWER_WIDTHS = {"_persona_drawer": 330, "_data_drawer": 420,
                      "_history_drawer": 340, "_memory_drawer": 340,
                      "_qq_drawer": 380, "_status_drawer": 400}

    # 抽屉属性名 → 打开它的方法。切角色后要重开还开着的那只(内容是按角色烘出来的)。
    _DRAWER_OPENERS = {"_persona_drawer": "_show_persona_panel",
                       "_data_drawer": "_show_data_panel",
                       "_history_drawer": "_show_history",
                       "_memory_drawer": "_show_memory_drawer",
                       "_qq_drawer": "_show_qq_panel",
                       "_status_drawer": "_show_status_panel"}

    def _drawer_width(self, attr: str) -> int:
        return self._DRAWER_WIDTHS[attr]

    def _drawer_anchor(self):
        """抽屉该贴住的两条边 —— 取**真实控件位置**而非常量。

        常量(42+78 / RAIL_WIDTH)算不出: ① 标题栏与角色头部之间那道
        NeonDivider 的 3px; ② main_layout 左右各 2px 的边距。实测常量会让
        抽屉压住角色头部最后 3px、盖掉图标栏右缘 2px(规格审查实测)。
        结果与窗口尺寸无关(定高 + 固定边距), 900x600 ~ 3000x1500 都是 (48, 123)。
        前提: 窗口显示过一次(布局激活后子控件才有真几何; 生产上抽屉都是
        用户点出来的, 那时窗口早显示着)。
        """
        rail = self._sidebar
        left = rail.mapTo(self, rail.rect().topRight()).x() + 1
        hdr = self._persona_header
        top = hdr.mapTo(self, hdr.rect().bottomLeft()).y() + 1
        return left, top

    def _drawer(self, attr: str, width: int) -> "GlassDrawer":
        """按属性名取/建抽屉(三个面板共用一份开合逻辑)"""
        from .glass_drawer import GlassDrawer
        d = getattr(self, attr, None)
        if d is None:
            content = QWidget(self)
            content.setObjectName("GlassDrawerSurface")
            left, top = self._drawer_anchor()
            d = GlassDrawer(self, content, width, left=left, top=top)
            self._watch_drawer_backdrop(d)
            setattr(self, attr, d)
        return d

    def _watch_drawer_backdrop(self, drawer):
        """把遮罩点击接进 eventFilter —— 遮罩自己会关抽屉, 但"收掉全部抽屉+清掉
        图标栏勾选态"的语义归 _on_nav_chat(与 Esc 同一条路径), 否则点空白关掉
        抽屉后 Rail 上还留着一个勾着的键。"""
        drawer.backdrop.installEventFilter(self)
        self._drawer_backdrops.add(drawer.backdrop)

    def _hide_other_drawers(self, active_attr):
        """收掉除 active_attr 之外的所有抽屉(active_attr=None = 全收)

        抽屉集合只有 _DRAWER_WIDTHS 一处真相 —— 五个导航方法原先各手写三行
        hide, 加一只抽屉要改五处 + resizeEvent, 漏一处就是"两只抽屉同时开着"。
        """
        for attr in self._DRAWER_WIDTHS:
            if attr == active_attr:
                continue
            d = getattr(self, attr, None)
            if d is not None:
                d.close()

    def _dispose_drawer(self, attr: str):
        """拆掉一只抽屉 —— 必须走 dispose(): 内容与遮罩的父都是 host,
        只 deleteLater 内容会每次遗留一个全窗隐形遮罩(P3A-2 实测)"""
        d = getattr(self, attr, None)
        if d is not None:
            bd = getattr(d, "backdrop", None)
            if bd is not None:
                self._drawer_backdrops.discard(bd)
            d.dispose()
            delattr(self, attr)

    def _rebuild_drawer_content(self, attr: str, builder, refresher):
        """重建抽屉内容(沿用原先"每次重建确保结构一致"的做法)

        必须**整只抽屉一起拆**(`dispose()`): 遮罩的父是 host 而非抽屉,
        只 deleteLater 内容的话, 每点一次导航就留下一个 (46,0,W,H) 的
        全窗隐形遮罩与一个 GlassDrawer, 会话内无限累积
        —— P3A-2 质量审查实测模拟 4 次重建后旧对象 3/3 仍存活。

        内容面统一在这里走 #GlassDrawerSurface 契约(不透明 overlay_bg +
        朝图标栏那侧的圆角): P3A-4 时三个 builder 各自内联了一份同名规则,
        而 glass_decor 里那条契约规则**送不到任何控件**(apply_glass 当时只下发给
        _sidebar 与设置面板) —— 契约有名有规则有断言, 没有一个控件吃它。
        调用顺序**不是**硬要求(P3A-6 复核: 挪到 builder 之前结果相同 —— 旧注释
        写的"必须在 builder 之后"是 P3A-4 的机制描述, 当时成立是因为三个 builder
        自己给内容面写了内联样式表)。真正的前提是: builder **不得**再给内容面写
        内联样式表 —— setStyleSheet 是替换不是合并, 谁后写谁生效, builder 里再写
        一份就会把整份契约盖掉。
        """
        from .glass_decor import apply_glass
        self._dispose_drawer(attr)
        d = self._drawer(attr, self._drawer_width(attr))
        builder(d.content)
        apply_glass(d.content)
        refresher()
        return d

    def eventFilter(self, obj, event):
        """遮罩被点 = 回聊天(Esc 同路径)"""
        from PyQt6.QtCore import QEvent
        if (event.type() == QEvent.Type.MouseButtonPress
                and obj in self._drawer_backdrops):
            self._on_nav_chat(None)
        return super().eventFilter(obj, event)
