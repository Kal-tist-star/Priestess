"""玻璃组件样式合成器 — 从令牌层生成 QSS(选择器契约见下)

Qt 无真毛玻璃: 半透明面 + 细边框 + 圆角 + 渐变即为"玻璃"实现口径。
所有色值来自 styles.resolved_tokens(), 本模块不得硬编码色值。
控件认领样式: setObjectName("GlassCard") 等。

选择器契约(OBJECT_NAMES, P3 复用):
  GlassSurface      页面容器表面(承载卡片的那一层, 比 GlassCard 低一档)
  GlassCard         卡片/分组容器
  GlassSectionTitle 分组标题
  GlassSettingHint  设置面板表单行的提示文字 —— text_secondary 色 + 透明底
                    (旧写法: 名字叫 `settingHint`、由 settings_panel.apply_theme()
                    逐只挂内联表 —— 裸声明在子树内 = `*{…}`, 且每页十来条各挂一张)
  GlassPrimaryBtn   主按钮(角色色)
  GlassSecondaryBtn 次按钮
  GlassInput        输入框(placeholder 色由 P2-3 经 QPalette 设置, QSS 无法表达)
  GlassSwitch       勾选框/开关
  GlassTab          QTabWidget(QTabWidget.setObjectName + QSS 里 #GlassTab::pane / QTabBar)
  GlassScroll       滚动容器(QScrollArea 等) —— 规则里的 background 是**硬要求**:
                    视口缺它就会吃调色板 Window 底变白板(默认 #efefef, 与模式无关;
                    P3A-5 实测深色下正文对比度 1.04:1)
  GlassSlider       滑块(QSlider)
  GlassProgress     进度条(QProgressBar) —— 轨道 + ::chunk 同款配方
  GlassNav          导航列表(QListWidget/QListView) —— 列表项必须自带 ::item
                    规则, 否则选中态会退回 Qt 原生 Highlight 蓝(#308cc6),
                    与角色专属色无关(P2-3c 实测踩过)
  GlassDrawerSurface 左栏抽屉承载的页面 —— 与右侧设置面板同为不透明 overlay_bg,
                    并给朝图标栏的那一侧加圆角(GlassDrawer 用)
  GlassRail         图标栏(Rail)容器 —— 46px, 右缘 1px 分隔线
  GlassRailItem     图标栏内的项(QPushButton/头像位) —— 选中态是 :checked,
                    不是 GlassNav 的 ::item:selected(Rail 是按钮列不是列表)
  GlassDrawerTitle  抽屉 chrome 标题(◆ 历史 / ◆ 切换角色 / ◆ 数据仪表盘 / 记忆页标题)
                    —— 色 = 令牌 primary, 切角色跟着走(P3A-6)
  GlassUserBubble   用户消息气泡 —— 底 = 角色专属色双色渐变, 角度取令牌
                    BUBBLE_ME_ANGLE(130°, 四角色统一), 由 gradient_line()
                    换算成 QSS 的 qlineargradient 坐标; 尖角在右下(spec §5)
  GlassAiBubble     AI 消息气泡 —— 底 = 卡片底 bg_card + 角色色 22% 描边
                    (AI_BUBBLE_BORDER_ALPHA); 尖角在左下(spec §5)
  GlassBubbleTime   气泡旁的时间戳(取 text_hint, 不抢正文)
  GlassIconBtn      输入行工具键(⋯ / ◇, 以及 Task 4 的麦克风/通话/游戏/宠物)
                    —— 圆形/圆角小键, hover 与选中态取角色色
  GlassSendBtn      发送键 —— **点缀色实心** + emphasis_text 墨色(spec §4.1);
                    hover 翻到主按钮配方(光斑底 + 角色色墨)
  GlassInputHint    输入行提示(字数统计) —— text_hint 色 + hint 档字号;
                    超限态走动态属性选择器 [over="true"] → error 色
  GlassCallStatus   通话态状态文字(聆听中/正在回复/朗读中) —— 角色色墨(P3C-7;
                    旧代码是 PixelLabel 的构造参数 #00e5ff = neon_cyan)
  GlassThinkingLabel 思考中的那行文字 —— 同上(旧代码是 #ff2d78 = neon_pink)
  GlassStopBtn      ■ STOP 键 —— 透明底 + 角色色描边/墨(P3C-7; 旧同上)

容器契约(CONTAINER_NAMES, 非 Glass* 前缀, 按真实 objectName 认领):
  QWidget#settingsPanel  覆盖式抽屉根节点 —— 必须有不透明底, 否则盖不住下层内容
  #panelHeader           抽屉标题条
  #inputContainer        底部输入行横条(P3C-3) —— 选择器写**裸 #id**, 与
                         #panelHeader 同形。两种写法在本机都画得出来(探针:
                         QFrame 不设 WA_StyledBackground 时 `QWidget#x` 与 `#x`
                         都正常着色), 所以这里**不**依赖类型前缀做任何保证。

非契约的同名限制(⚠️ 别往上面两张表里加):
  标题栏那七个名字是 `styles.get_titlebar_style()` **局部**认领的(P4-3), 不在
  OBJECT_NAMES / CONTAINER_NAMES 里, 也不由 glass_qss() 下发 —— 它们的色只从
  get_titlebar_style() 一个出口走:
    `#titleBarLogo`(◆) / `#titleBarSettings`(`⚙`) / `#titleBarMin`(`─`) /
    `#titleBarClose`(`✕`) / `#titleBarTitle`(`PURESIS`) /
    `#titleBarPersona`(`// 角色名`) / `#titleBarWechat`(微信状态)
  之所以不进契约: 契约件的样式表由祖先统一下发, 而这七件的取色键**各不同源** ——
  ◆ 与 `⚙`/`✕` 的 hover 取**角色色**(primary/error)、`─` 的 hover 取底座色
  (text_secondary)、三只键的**基色**与两件 hint 文字取 text_hint、标题取
  text_primary(底座色, 与角色无关), 与 Glass* 那套配方不同源。
  它们之间唯一的硬约束是 **不得给单只挂内联表** —— 就近级联覆盖, 会压过条上下发的
  同名属性。(⚠️ 但"零内联表"不等于"跟条走": v4 徽记、StatusDot 都不跟条走 ——
  见 main_window._refresh_titlebar。微信状态原是第三件, **P4 微信批次已收口**: 它的色
  现在由本函数下方那组 `[wxState="..."]` **属性规则**下发, WeChatController 只改属性
  + unpolish/polish, 不再挂内联表 —— 于是它归到"跟条走"那半边了。)
"""
# 模块级 import 仅此一条: design_tokens 是纯 stdlib(无 Qt)的数据层, 故不破坏本模块
# "零 Qt 依赖"的刻意约定 —— glass_qss 依旧可无 QApplication 直接测试。
from .design_tokens import (AI_BUBBLE_BORDER_ALPHA, BUBBLE_ME_ANGLE, DESIGN_BASE_PX,
                            gradient_line, scaled_px)

OBJECT_NAMES = ("GlassCard", "GlassSectionTitle", "GlassSettingHint",
                "GlassPrimaryBtn",
                "GlassSecondaryBtn", "GlassInput", "GlassSwitch",
                "GlassTab", "GlassScroll", "GlassSlider", "GlassProgress",
                "GlassNav", "GlassSurface", "GlassDrawerSurface",
                "GlassRail", "GlassRailItem", "GlassDrawerTitle",
                "GlassUserBubble", "GlassAiBubble",
                "GlassBubbleTime",
                "GlassIconBtn", "GlassSendBtn", "GlassInputHint",
                "GlassCallStatus", "GlassThinkingLabel", "GlassStopBtn")

# 抽屉/浮层容器: 这些是既有 objectName, 不套用 Glass* 命名(改名会牵动 main_window)
CONTAINER_NAMES = ("settingsPanel", "panelHeader", "inputContainer")


def _rgba_from_hex(hex_color: str, alpha: float) -> str:
    """#RRGGBB → rgba(r,g,b,alpha); 供浅色光斑/半透明描边派生使用"""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def glass_qss(t: dict, scale: float = 1.0) -> str:
    """按令牌合成整页玻璃样式表。t = styles.resolved_tokens()

    scale: 用户字号相对 DESIGN_BASE_PX 的倍数。**glass_qss 本身不依赖 styles/Qt**
    (可无 QApplication 直接测试) —— 倍数由 apply_glass() 在自己函数内 import
    styles 之后算好传进来, 别把那个 import 提到模块级: 那会把本模块的零 Qt
    可测性弄坏(全仓门禁依赖它)。
    默认必须是 1.0: base=DESIGN_BASE_PX(默认档)下产出与换皮前逐字相同, 既有
    门禁(test_glass_decor 断言 font-size: 13px 字面量)才不会漂移。
    """
    p = t["primary"]                    # 角色主色(已按模式折叠)
    r = t["radius"]
    base_px = round(DESIGN_BASE_PX * scale)
    # 气泡字号: 两条契约走**同一个**数, 且与 styles.chat_font_px() 同源
    # (P3C-2 之前用户气泡恒 13px、AI 气泡的文字却是 markdown HTML 的另一个值)
    bubble_px = scaled_px(t['font_sizes']['sub'], base_px)
    # 输入行(P3C-3): 三件套的 setFont 已删, 字号由契约给。档位按语义选(与聊天区
    # 同一条裁定): 字形键(⋯/◇/↑)是**可点击控件** → sub 档(同"加载更多");
    # 字数统计是"不抢正文"的说明文字 → hint 档(同时间戳)。
    input_px = scaled_px(t['font_sizes']['sub'], base_px)
    hint_px = scaled_px(t['font_sizes']['hint'], base_px)
    # 浅色模式的光斑从"已折叠的 primary(即 light_primary)"派生(P1 指派);
    # 深色模式保持令牌原值, 零回归。
    # 浅色光斑上限实测(b725562 后, 对 bg_card): flare 0.17 / kelsier 0.19,
    # 取 0.10 留余量并保持可见
    glow = t["primary_glow"] if t["mode"] == "dark" else _rgba_from_hex(p, 0.10)
    # 用户气泡渐变: 角度令牌 → QSS 单位坐标; 两端停靠点 = 角色专属色(已按模式折叠)
    gx1, gy1, gx2, gy2 = gradient_line(BUBBLE_ME_ANGLE)
    me0, me1 = t['bubble_me_stops']
    return f"""
/* ── 抽屉/浮层容器 ──
   P2-3c: 必须用不透明 overlay_bg。抽屉是覆盖在主窗口聊天区之上的,
   留透明会让下层聊天气泡直接透上来与设置文字重叠(已实测复现)。 */
QWidget#settingsPanel {{
    background: {t['overlay_bg']};
    border-left: 1px solid {t['border']};
}}
#panelHeader {{
    background: {t['bg_hover']};
    border-bottom: 1px solid {t['border']};
}}
/* 抽屉内容面(左栏抽屉承载的页面) —— 与右侧设置面板同为不透明 overlay_bg:
   它同样覆盖在聊天区之上, 半透明会让下层聊天气泡透上来与文字重叠。
   圆角只加朝图标栏的那一侧, 贴图标栏右缘展开时才不会有方角戳出去。 */
#GlassDrawerSurface {{
    background: {t['overlay_bg']};
    border-right: 1px solid {t['border']};
    border-top-right-radius: {r['drawer']}px;
    border-bottom-right-radius: {r['drawer']}px;
}}
/* ── 页面容器表面 ── 比卡片低一档。深色与 bg_card 同值(逐层叠加提亮, 零回归);
   浅色必须比卡片暗, 否则容器与卡片同为 #ffffff, 卡片只剩 1px 边框可辨。
   v2(2026-11-01) Liquid Glass 双缘: 上缘高光/下缘暗缘(计划书 §1.5) —— QSS 无
   box-shadow, 双缘用**分边描边**表达; 左右仍走常规 border。 */
#GlassSurface {{
    background: {t['bg_container']};
    border-top: 1px solid {t['glass_edge_top']};
    border-left: 1px solid {t['border']};
    border-right: 1px solid {t['border']};
    border-bottom: 1px solid {t['glass_edge_bottom']};
    border-radius: {r['card']}px;
}}
/* ── 卡片/分组 ── 双缘同上(高光在上、暗缘在下 = 光从上方来) */
#GlassCard {{
    background: {t['bg_card']};
    border-top: 1px solid {t['glass_edge_top']};
    border-left: 1px solid {t['border']};
    border-right: 1px solid {t['border']};
    border-bottom: 1px solid {t['glass_edge_bottom']};
    border-radius: {r['card']}px;
}}
#GlassSectionTitle {{
    color: {t['text_primary']};
    background: transparent;
    padding: 2px 0;
}}
#GlassSettingHint {{
    color: {t['text_secondary']};
    background: transparent;
}}
/* ── 聊天气泡 ── 用户气泡=角色专属色渐变(spec §5: 四角色统一 130°);
   AI 气泡=卡片底 + 角色色 22% 描边; 尖角分别朝右下/左下(spec §5) */
#GlassUserBubble {{
    background: qlineargradient(x1:{gx1}, y1:{gy1}, x2:{gx2}, y2:{gy2},
                                stop:0 {me0}, stop:1 {me1});
    color: {t['bubble_me_text']};
    border: none;
    border-radius: {r['bubble']}px {r['bubble']}px {r['bubble_tail']}px {r['bubble']}px;
    padding: 10px 12px;
    font-size: {bubble_px}px;
}}
#GlassAiBubble {{
    background: {t['bg_card']};
    color: {t['text_primary']};
    border: 1px solid {_rgba_from_hex(p, AI_BUBBLE_BORDER_ALPHA)};
    border-top: 1px solid {t['glass_edge_top']};
    border-radius: {r['bubble']}px {r['bubble']}px {r['bubble']}px {r['bubble_tail']}px;
    padding: 10px 12px;
    font-size: {bubble_px}px;
}}
#GlassBubbleTime {{ color: {t['text_hint']}; background: transparent; border: none; }}
/* ── 按钮 ── */
#GlassPrimaryBtn {{
    background: {glow};
    color: {p};
    border: 1px solid {p};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassPrimaryBtn:hover {{ background: {p}; color: {t['emphasis_text']}; }}
#GlassSecondaryBtn {{
    background: {t['bg_hover']};
    color: {t['text_secondary']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    padding: 7px 16px;
}}
#GlassSecondaryBtn:hover {{ color: {t['text_primary']}; }}
/* ── 输入 ── */
#GlassInput {{
    background: {t['bg_input']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    border-radius: {r['input']}px;
    padding: 7px 10px;
    selection-background-color: {p};
}}
#GlassInput:focus {{ border: 1px solid {p}; }}
/* ── 输入行(P3C-3) ── 一条贴底的横条: 底取容器面令牌(bg_container), 只有顶缘
   分隔线(下缘由主窗口圆角收口), 底角两只圆角朝窗口下缘。深色档是 6% 白纱、
   浅色档是不透明的 #f7f8fc —— 半透明是刻意的玻璃口径(逐层叠加提亮)。 */
#inputContainer {{
    background: {t['bg_container']};
    border-top: 1px solid {t['border']};
    border-bottom-left-radius: {r['input']}px;
    border-bottom-right-radius: {r['input']}px;
}}
/* 输入行工具键 —— 换皮前这两只各写各的内联样式(⋯ 取 neon_cyan、◇ 取 neon_purple),
   两个与角色无关的旧主题色。契约统一: hover/选中都取角色色。 */
#GlassIconBtn {{
    background: {t['bg_card']};
    color: {t['text_hint']};
    border: 1px solid {t['border']};
    border-radius: {r['button']}px;
    font-size: {input_px}px;
    font-weight: bold;
}}
#GlassIconBtn:hover {{
    background: {t['bg_hover']};
    color: {p};
    border: 1px solid {p};
}}
/* 选中态 = 光斑底 + 角色色墨(与 #GlassRailItem:checked 同款配方, spec §5
   「激活=角色色」) —— 麦克风/通话/游戏/宠物都是 :checkable 的开关(Task 4) */
#GlassIconBtn:checked {{
    background: {glow};
    color: {p};
    border: 1px solid {p};
}}
/* 发送键: 点缀色**实心** + 墨色(spec §4.1)。换皮前走 get_neon_button_style("primary")
   = 霓虹青 #00d0e7 渐变 —— 整屏唯一与角色无关的高饱和色, 切角色它纹丝不动。
   hover 翻到主按钮配方(光斑底 + 角色色墨), 与 #GlassPrimaryBtn 互为逆态。 */
#GlassSendBtn {{
    background: {p};
    color: {t['emphasis_text']};
    border: none;
    border-radius: {r['button']}px;
    font-size: {input_px}px;
    font-weight: bold;
}}
/* hover 的墨色对比 **不按 3:1 判** —— 2026-09-15 裁决的口径是「3:1 只管**常态**」。
   常态那半条关在两条门禁里(test_chat_glass 的渲染级 + test_glass_decor 的算术级),
   **两档 × 四角色**全跑。
   hover 这半条沿用的是 #GlassPrimaryBtn 就有的配方(25% 同色光斑 + 角色色墨, 先于
   本轮换皮), 实测确实有低于 3.0 的档 —— 且**同一配方在两张底上给出不同的数**:
   真主窗口(深色玻璃底)银狼 2.98 / 普瑞赛斯 3.52 / 流萤 5.63 / 凯尔希 4.95,
   裸 ChatView(调色板浅底)银狼 2.40 / 普瑞赛斯 1.98 / 流萤 1.25 / 凯尔希 1.44。
   **两张表不能互相推** —— 换 fixture 就得重量。
   门禁怎么钉: 低对比的档登记在 test_chat_glass 的 _SEND_HOVER_BELOW_3 里**双向**比对
   (新出现的低对比 ⇒ 红; 登记了的涨回 3.0 以上 ⇒ 也红, 免得那张表变成垃圾桶);
   配方本身则由 test_send_button_hover_uses_the_primary_recipe 逐像素钉住。
   要动这个配色得连主按钮一起动, 属**设计口径变更**而非换皮。 */
#GlassSendBtn:hover {{ background: {glow}; color: {p}; }}
/* 输入行提示(字数统计): 提示档文字, 不抢正文。超限态(>80%)经**动态属性**切到
   error 色 —— 旧代码是往控件上写内联样式表且硬编码 #ff2d78, 与 refresh_theme 的
   常规色成为两个写入者(P4 登记 10); 而内联落在更近的一层, 写上就压过契约。 */
#GlassInputHint {{
    color: {t['text_hint']};
    background: transparent;
    border: none;
    font-size: {hint_px}px;
}}
#GlassInputHint[over="true"] {{ color: {t['error']}; }}
/* ── 思考行 / 通话态(P3C-7) ──
   这三条是旧霓虹串的落点: call_status_label 的 #00e5ff(neon_cyan) 与
   thinking_label / stop_btn 的 #ff2d78(neon_pink)。它们原先走
   PixelLabel/PixelButton 的**构造参数** —— 色烘在控件自己的内联样式表里,
   切角色纹丝不动。现在与输入行同一形状: 控件零内联, 色从玻璃根(ChatView)下发。
   字号与字重**都不在这里**: 10/11 都不在令牌三档的**档位**上(11 恰好等于 hint 档的
   值、10 在档外; 硬套档位会顺手改观感 —— 同径向菜单 16 档的裁定) ⇒ 由控件的
   apply_px_font(..., bold=) 登记下发(P6 的 px 出口, 2026-09-15 补的 bold),
   这里只管色/形。
   ⚠️ `font-weight: 600` 原先写在本块里, 而宿主登记时没带 bold ⇒ 同一个 QFont
   两个写入者。**实测**(2026-09-15, offscreen 真控件 + 真样式表): 这条 QSS 是
   **赢家** —— refresh_px_fonts 重发登记字体之后读回仍是 75, 连显式 setFont 都
   压不过它声明的那个属性。所以旧形态**不是**"拨一次字号就把 600 抹掉"(那个后果
   没复现), 坏处是结构性的: 一个属性两个写入者、登记值形同虚设。已挪进登记、
   契约这行删除 ⇒ 单写入者。观感 **零变化**: Qt5 把 QSS 的 `600` 读成 75
   (= QFont.Bold), 登记的 bold=True 也是 75 —— 别写成"600→700 微变", 700 在
   Qt5 里是 87。 */
#GlassCallStatus, #GlassThinkingLabel {{
    color: {p};
    background: transparent;
    border: none;
}}
/* STOP 键: 换皮前的形状与色来自 PixelButton 的**构造参数内联样式**(那个分支已随
   P3C-7d 删掉, 因为它的唯一调用者改认领契约了), 这里与它**逐条对照**, 把"换色"
   与"有意采纳配方"分开写清楚 —— 别读成"只有圆角差 3px":
     · 底/描边/墨: #ff2d78(neon_pink) → 令牌 primary   ← 本轮的目的(去霓虹)
     · border-radius: 旧 6px → 按钮令牌 {r['button']}px(设计系统归位)
     · padding: 与旧同(5px 14px); font-weight **已挪出本块**(2026-09-15)。
       理由是"一个 QFont 只能有一个写入者"(实测这条 QSS 本来是赢家、登记值形同
       虚设); 观感**零变化** —— QSS 的 600 与登记的 bold 在 Qt5 里都是 75
     · letter-spacing: 旧声明有 1px, 这里补回 —— Qt 的 QSS **不支持**这个属性,
       两处都是空转; 写它是为了"声明面不静默缩水", 不是为了观感
     · :hover 底: 旧是 color_alpha(c,15) = **15/255 ≈ 5.9%** 纱(不是 15%), 这里用
       主按钮配方的 {glow}(深色 25% / 浅色 10%)⇒ **比旧 STOP 更亮**, 属有意采纳配方
     · :pressed 底: 旧是 color_alpha(c,30) ≈ 12% 纱, 这里用主按钮配方的 {p} 实心 +
       emphasis_text 墨 ⇒ 按下时底从"淡纱"变"实心角色色", **观感差异最明显的一处**,
       同样是有意采纳配方(实测基线按下时底 = 实心 primary) */
#GlassStopBtn {{
    background: transparent;
    color: {p};
    border: 1px solid {p};
    border-radius: {r['button']}px;
    padding: 5px 14px;
    letter-spacing: 1px;
}}
/* hover/pressed 采纳主按钮配方(光斑底 + 角色色墨), 见上面逐条对照 */
#GlassStopBtn:hover {{ background: {glow}; }}
#GlassStopBtn:pressed {{ background: {p}; color: {t['emphasis_text']}; }}
/* combo 下拉弹窗不是 combo 本身, 得靠后代选择器(QAbstractItemView);
   不写这条时弹窗用 palette 默认值 —— 深色面板里会弹出一块亮白浮层 */
#GlassInput QAbstractItemView {{
    background: {t['overlay_bg']};
    color: {t['text_primary']};
    border: 1px solid {t['border']};
    selection-background-color: {p};
    selection-color: {t['emphasis_text']};
    outline: 0;
}}
/* ── 开关(勾选框即轻量开关) ── */
#GlassSwitch {{ color: {t['text_primary']}; spacing: 8px; }}
#GlassSwitch::indicator {{
    width: 16px; height: 16px;
    border-radius: 5px;
    border: 1px solid {t['border']};
    background: {t['bg_input']};
}}
#GlassSwitch::indicator:checked {{ background: {p}; border: 1px solid {p}; }}
/* ── 页签 ── */
#GlassTab::pane {{ border: 1px solid {t['border_soft']}; border-radius: {r['card']}px; }}
#GlassTab QTabBar::tab {{
    color: {t['text_secondary']};
    background: transparent;
    padding: 6px 14px;
    border-bottom: 2px solid transparent;
}}
#GlassTab QTabBar::tab:selected {{ color: {p}; border-bottom: 2px solid {p}; }}
/* ── 导航列表 ── */
#GlassNav {{
    background: transparent;
    border: none;
    outline: 0;
}}
#GlassNav::item {{
    color: {t['text_secondary']};
    padding: 10px 12px;
    border-left: 3px solid transparent;
}}
#GlassNav::item:hover {{ color: {t['text_primary']}; background: {t['bg_hover']}; }}
/* 选中态沿用主按钮配方(光斑底 + 角色色文字), 已过浅色对比度门禁 */
#GlassNav::item:selected {{
    color: {p};
    background: {glow};
    border-left: 3px solid {p};
}}
/* ── 图标栏(Rail) ── */
#GlassRail {{
    background: {t['bg_container']};
    border: none;
    border-right: 1px solid {t['border']};
}}
#GlassRailItem {{
    background: transparent;
    color: {t['text_secondary']};
    border: none;
    border-left: 2px solid transparent;
    border-radius: {r['button']}px;
}}
#GlassRailItem:hover {{ background: {t['bg_hover']}; color: {t['text_primary']}; }}
/* 选中态 = 角色色左缘条 + 光斑底(spec §5「图标栏项」: 激活=角色色 18% 底 + 左缘 2px 条) */
#GlassRailItem:checked {{
    background: {glow};
    color: {t['text_primary']};
    border-left: 2px solid {p};
}}
/* B6: `⋯`(Rail 溢出键 —— main_window 里全仓唯一一处 setMenu)右下角那个**平台默认**
   的菜单三角。它画在按钮下沿、还越出按钮矩形一格, spec §5 的图标栏只有「悬停/
   选中」两态, 没有这件。契约层没有它的设计, 整条抹掉。
   ⚠️ Qt6 起 `image: none` **不够了**: PyQt5/Qt5 下抹掉后一个像素不剩, 但 Qt6 仍会
   留一圈平台三角(实测真窗口 _rail_more: setMenu 前后差分 507 像素, 落在 x5..40
   y10..601), 必须同时补 `width: 0` 才能归零(image: none + width: 0 → 差分 0)。
   这是 Qt5→Qt6 的行为反转, 旧注释里"补 width: 0 是空操作"的结论已作废。
   setMenu() 本身不改变按钮几何(fixed 36x36 的 size/sizeHint 前后一致) —— 三角是
   **画上去的**, 所以只能从样式层抹, 不能靠布局挤。 */
#GlassRailItem::menu-indicator {{ image: none; width: 0; }}
/* ── 抽屉 chrome 标题(◆ 历史 / ◆ 切换角色 / ◆ 数据仪表盘 / 记忆页标题) ──
   P3A-6: 四只抽屉的标题原先各写各的旧主题色(t.neon_cyan, 与角色无关), 切角色后
   Rail 换了色而抽屉标题恒为旧霓虹青 —— 同一屏两套色。契约统一取令牌 primary,
   与 Rail 的激活态同一口径(spec §5「激活=角色色」)。 */
#GlassDrawerTitle {{
    color: {p};
    background: transparent;
}}
/* ── 滑块 ── */
#GlassSlider::groove:horizontal {{
    height: 4px; background: {t['border']}; border-radius: 2px;
}}
#GlassSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -5px 0;
    background: {p}; border-radius: 7px;
}}
#GlassSlider::sub-page:horizontal {{ background: {p}; border-radius: 2px; }}
/* ── 进度条 ── 与滑块同款配方: 轨道取输入框底, 已填充段取角色色 */
#GlassProgress {{
    background: {t['bg_input']};
    border: 1px solid {t['border']};
    border-radius: 4px;
    height: 8px;
}}
#GlassProgress::chunk {{ background: {p}; border-radius: 4px; }}
/* ── 滚动容器 ──
   这条 background 不是装饰, 是**可读性**的硬要求: QAbstractScrollArea 的 viewport
   默认按**调色板 Window 色**绘制(本机默认 #efefef, 与深浅档无关 —— 不是 Base),
   缺了它深色抽屉 82% 面积是白板, 正文 #e6edf3 对比度 1.04:1(P3A-5 规格审查实测:
   面板完全不可读; 浅色 13.1:1 反而看不出来)。
   规则写在滚动区**自己**身上, QStyleSheetStyle 会把它传导给视口。
   P3A-6 在真实记忆抽屉上复核实测(删掉本规则 → 视口 #efefef):
     ① 把背景改写成**指向视口的后代选择器**(选择器本体见下, 这里不复写以免被本模块
        自己的"契约外选择器"门禁扫到)写进样式表 → 视口仍是 #efefef; 额外 polish
        视口/滚动区、或让规则先于 polish 存在, 都不改变结果;
     ② 只有直接往视口 setStyleSheet 能改到它(先设视口再下发祖先样式表也**不会**
        被冲回), 但那绕过了"样式在下发点统一生成"的口径。
   P3A-5 的两位审查员就"视口选择器有没有效"结论相反; 上面这组是 P3A-6 的实测口径,
   日后再有人测出不同结论, 请把复现步骤一并写在这里而不是直接改掉本段。
   (视口选择器的写法: 滚动区选择器 + 子代组合符 + QWidget 与 qt_scrollarea_viewport
    这两个标识符。)
   ⚠️ **机制口径 P3C-7d 改准**: 上面这组**观测**(指向视口的后代选择器无效、直接往
   视口 setStyleSheet 有效、祖先之后重下发也不会冲回后者)都不变, 但解释不再用"祖先
   样式表被本层截断/替换"那个说法 —— 它**不准**。Qt 5.15.2 的实际行为是**合并祖先链
   上所有样式表 + 按远近赋 depth**: 越近的层优先级越高, 且**先于选择器特异度**;
   于是"视口自己的那份声明压过祖先的"正是 depth 的直接结果(而不是"截断")。
   判别表(八个场景, 含"近处的**类型**选择器压过远处的 **ID** 选择器"、以及"只压它
   声明了的属性")见 tests/test_smoke_glass.py::test_midlayer_stylesheet_is_near_
   cascade_not_truncation。
   用 transparent 而不是 overlay_bg: 露出的正是抽屉内容面的契约底, 滚动区放在别的
   面上时也不会糊成一块。 */
#GlassScroll {{
    background: transparent;
    border: none;
    outline: 0;
}}
/* ── 滚动条 ── */
#GlassScroll QScrollBar:vertical {{
    background: {t['scrollbar_bg']}; width: 8px; border-radius: 4px;
}}
#GlassScroll QScrollBar::handle:vertical {{
    background: {t['scrollbar_thumb']}; border-radius: 4px; min-height: 24px;
}}
/* B4: 悬停反馈。这三条 `#GlassScroll` 规则此前**一条 :hover 都没有** —— 旧 Theme 层
   那条 `QScrollBar::handle:vertical:hover {{ background: primary }}` 一直活着
   (在旧的全量样式表 `get_global_stylesheet()` 里 —— 该函数与同批 13 个零调用的旧
   皮肤构建器已在 P7 一并删除), 只是按"就近级联覆盖"被上面这条**更近**的契约
   规则压住了 ⇒ 玻璃滚动条拖起来没有任何反馈。这里把同一口径搬进契约层, 值不变
   (角色色 = 交互色, 与 `#GlassRailItem:checked`、`#GlassNav::item:selected` 同源)。
   ⚠️ 这条**进不了像素门禁**, 实测记录在案: `grab()` 自建一个 `State_None` 的
   QStyleOption(hover 规则改成品红也逐字节不变); 换 `drawComplexControl(...,
   opt|State_MouseOver)` 只证明**基态**规则生效(改基态色会变), 子控件上的 :hover
   照样不认 —— 那条走 QStyleSheetStyle 自己的事件跟踪, 灌不进去。 */
#GlassScroll QScrollBar::handle:vertical:hover {{
    background: {t['primary']};
}}
#GlassScroll QScrollBar::add-line, #GlassScroll QScrollBar::sub-line {{ height: 0; }}
"""


def apply_glass(widget):
    """给控件(或其子树)施加玻璃样式; 每次调用按当前角色×模式令牌刷新。
    placeholder 色经 QPalette 逐输入控件下发(本 Qt 版本 palette 不跨层继承)。

    注意: 首次 show() 的 polish 会把下发值冲回 "Text 50% alpha" 派生默认, 且
    ensurePolished() 挡不住(A/B 实测两组结果一致)。真正的解法是 show() 之后再
    调一次本函数 —— 设置面板的 slide_in() 已如此。
    函数内 import 是刻意的: 让 glass_qss 保持零 Qt 依赖, 可无 QApplication 测试。
    """
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QPalette
    from PyQt6.QtWidgets import QLineEdit, QTextEdit, QWidget
    from . import styles as _styles
    t = _styles.resolved_tokens()
    # 自定义 QWidget 子类不设这个属性时, 样式表里的 background 根本不会绘制
    # (品红探针实测: 抽屉根节点全透, 下层聊天气泡直接透上来)。旧代码的
    # QWidget#settingsPanel 规则就是这么一条死规则 —— 当时靠不透明卡片挡住才没穿帮。
    # 容器契约里命名的子控件也一并补上: 今天 panelHeader 恰好是裸 QWidget 实例
    # (Qt 自己会画 QSS 背景, 不设也正常), 但 P3 若换成自定义 QWidget 子类做容器,
    # 不设就会重踩上面这个全透的坑。属预防性设置, 由 test_smoke_glass 钉住不变量。
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    for name in CONTAINER_NAMES:
        for w in widget.findChildren(QWidget, name):
            w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    # 字号缩放由**下发点**算(不向调用方要口径): 与 styles.chat_font_px() 同源,
    # 否则契约侧字号与控件/markdown 侧各说各话(P3C-2 的"三套尺子")。
    widget.setStyleSheet(glass_qss(t, _styles.get_base_font_size() / DESIGN_BASE_PX))
    # 首次 polish 之前改样式表, 改动对根节点背景不生效(实测: 构造→切浅色→首帧
    # 仍渲染深色 #0d1117; 先渲染一帧再切就正常)。unpolish/polish 强制重解析,
    # 让"调用 apply_glass 后样式即当前"成为确定性契约(P3 会大量新建玻璃件)。
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
    for cls in (QLineEdit, QTextEdit):
        for w in widget.findChildren(cls):
            pal = w.palette()
            pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["text_hint"]))
            w.setPalette(pal)
