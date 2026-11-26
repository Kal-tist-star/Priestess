"""一次性改写 design_tokens.py 的色板/尺度段（v3 台面）。跑完即可删。"""
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "src" / "gui" / "design_tokens.py"
lines = PATH.read_text(encoding="utf-8").split("\n")

DARK_LIGHT = '''# ── 深色底座「台面」（视觉语言 v3, 2026-11-02）──
#    纯中性灰阶：窗口底 #0E0F11 → 容器 #121316 → 卡片 #1A1C20。
#    三级明度差都很小(约 4%), 分界只靠 1px 边框 —— 这是"密"的来源:
#    表面之间不靠阴影、不靠模糊, 靠一条线。
#    glass_* 三键保留(消费方还在), 值改为"无装饰": 不画上缘高光、不画流动光泽。
DARK_BASE = BasePalette(
    bg_start="#0E0F11", bg_end="#0E0F11",
    bg_card="#1A1C20", bg_hover="#22252A",
    bg_input="#17191C",
    overlay_bg="#0E0F11", overlay_shadow="rgba(0,0,0,0.55)",
    bg_container="#121316",
    text_primary="#EDEEF0", text_secondary="#A2A7AE", text_hint="#7B8088",
    border="#282B31", border_soft="#1E2126",
    scrollbar_bg="transparent", scrollbar_thumb="rgba(255,255,255,0.14)",
    error="#F0545D", success="#3DBB7A", warning="#D6A03C",
    ambient_tint="rgba(0,0,0,0)", ambient_warm="rgba(0,0,0,0)",
    glass_edge_top="#282B31", glass_edge_bottom="#1E2126",
    glass_sheen="rgba(0,0,0,0)",
)

# ── 浅色底座「纸面」（视觉语言 v3）──
#    纸白 #FAF9F6 容器 + 纯白卡片。文字 1B1C1E(墨), 边 DCD8D0。
#    text_hint #787D85 对容器 4.3:1 —— 提示文字也过正文线, 因为 v3 不再
#    允许"浅灰小字"当装饰。
LIGHT_BASE = BasePalette(
    bg_start="#F4F2EE", bg_end="#F4F2EE",
    bg_card="#FFFFFF", bg_hover="#EDEAE4",
    bg_input="#FFFFFF",
    overlay_bg="#FAF9F6", overlay_shadow="rgba(40,36,30,0.16)",
    bg_container="#FAF9F6",
    text_primary="#1B1C1E", text_secondary="#55595F", text_hint="#787D85",
    border="#DCD8D0", border_soft="#E9E5DD",
    scrollbar_bg="transparent", scrollbar_thumb="#CFC9BF",
    error="#C33A44", success="#1B8A56", warning="#9C6B14",
    ambient_tint="rgba(0,0,0,0)", ambient_warm="rgba(0,0,0,0)",
    glass_edge_top="#DCD8D0", glass_edge_bottom="#E9E5DD",
    glass_sheen="rgba(0,0,0,0)",
)'''

ACCENTS = '''# ── 角色色（v3: 一个角色只有一支色 + 一个实心档）──
#    primary   = 深色模式下的"亮端", 用于图标/文字/选中态(对容器 >= 4.5)
#    stops[0]  = 实心填充(发送键 / 用户气泡), 白字 >= 4.5
#    stops[1]  = 实心填充的 hover
#    不再有第三色、不再有渐变 —— 两支色就是全部。
ACCENTS: Mapping[str, PersonaAccent] = MappingProxyType({
    "silver_wolf": PersonaAccent(
        key="silver_wolf", label="银狼",
        primary="#8B94FF", primary_glow="rgba(139,148,255,0.14)",
        light_primary="#3B45C4",
        secondary="#5AC8FA", tertiary=None,
        bubble_me_stops=("#4C56D8", "#5A64E6"), bubble_me_text="#ffffff",
        emphasis_stops=("#4C56D8", "#4C56D8"),
        bg_override=None,
        light_bubble_me_stops=("#3B45C4", "#4A54D2"),
        light_emphasis_stops=("#3B45C4", "#3B45C4"),
    ),
    "flare": PersonaAccent(
        key="flare", label="流萤",
        primary="#3FD3C4", primary_glow="rgba(63,211,196,0.14)",
        light_primary="#0B6E67",
        secondary="#C9A961", tertiary=None,
        bubble_me_stops=("#0D7A72", "#128C83"), bubble_me_text="#ffffff",
        emphasis_stops=("#0D7A72", "#0D7A72"),
        bg_override=None,
        light_bubble_me_stops=("#0B6E67", "#127C74"),
        light_emphasis_stops=("#0B6E67", "#0B6E67"),
    ),
    "kelsier": PersonaAccent(
        key="kelsier", label="凯尔希",
        primary="#B6C4CC", primary_glow="rgba(182,196,204,0.14)",
        light_primary="#44535C",
        secondary="#7FB39A", tertiary=None,
        bubble_me_stops=("#4A5A63", "#586A73"), bubble_me_text="#ffffff",
        emphasis_stops=("#4A5A63", "#4A5A63"),
        bg_override=None,
        light_bubble_me_stops=("#44535C", "#50626B"),
        light_emphasis_stops=("#44535C", "#44535C"),
    ),
    "puresis": PersonaAccent(
        key="puresis", label="普瑞赛斯",
        primary="#B49BFF", primary_glow="rgba(180,155,255,0.14)",
        light_primary="#5B3FB0",
        secondary="#E9E4FF", tertiary=None,
        bubble_me_stops=("#6A48C8", "#7A57D8"), bubble_me_text="#ffffff",
        emphasis_stops=("#6A48C8", "#6A48C8"),
        bg_override=None,
        light_bubble_me_stops=("#5B3FB0", "#6A4CBE"),
        light_emphasis_stops=("#5B3FB0", "#5B3FB0"),
    ),
    "dafeiyu": PersonaAccent(
        key="dafeiyu", label="大肥鱼",
        primary="#6FB6F2", primary_glow="rgba(111,182,242,0.14)",
        light_primary="#175E9C",
        secondary="#7FD6E8", tertiary=None,
        bubble_me_stops=("#1F6FB5", "#287CC4"), bubble_me_text="#ffffff",
        emphasis_stops=("#1F6FB5", "#1F6FB5"),
        bg_override=None,
        light_bubble_me_stops=("#175E9C", "#1E6DA8"),
        light_emphasis_stops=("#175E9C", "#175E9C"),
    ),
})'''

SHAPE = '''# ── 形状 / 尺度 / 字阶（v3 冻结值：本文件之外不出现表外数值）──
#   间距 8 基数(4/8/12/16/24/32/48)；字阶 1.2(11/13/15/18/24)；
#   圆角只有两档：8(控件) 与 10(卡片/气泡)。抽屉贴边, 不给圆角。
BUBBLE_ME_ANGLE = 180    # v3 用户气泡是纯色, 角度不参与渲染; 常量留给旧调用方
BG_ANGLE = 180
EMPHASIS_TEXT = "#ffffff"  # 实心角色色上的字
RADIUS = MappingProxyType({"card": 10, "bubble": 10, "bubble_tail": 3,
                           "button": 8, "input": 10, "drawer": 0})
SPACING = (4, 8, 12, 16, 24, 32, 48)
FONT_SIZES = MappingProxyType({"body": 15, "sub": 13, "hint": 11,
                               "title": 18, "display": 24})'''

# 行号 → 切片（1-based，含首尾）
def splice(start, end, text):
    lines[start - 1:end] = text.split("\n")

splice(195, 204, SHAPE)
splice(133, 193, ACCENTS)
splice(85, 128, DARK_LIGHT)

PATH.write_text("\n".join(lines), encoding="utf-8")
print("written", PATH, len(lines), "lines")
