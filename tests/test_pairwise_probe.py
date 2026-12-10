# -*- coding: utf-8 -*-
"""同进程配对探针 · 产品化(待裁决 #1 → 12(c) 后半, 2026-09-21)

把「收口验收判据」从一次性手工夹具(temp 脚本)升格为仓内可复跑的**回归钉**:
每个语境 = (冻结旧表, 活提取新表, 构造器) —— 渲染 4-shot 交错(old,new,new,old),
断言 同码自查=0 且 配对差异=0 且 双侧墨迹≥阈值。

· 旧表冻结自 `fb9b8c0`(收官笔·叶子批次的父提交)的同机器展开值, 逐字烘焙在下;
· 新表每次运行**从工作区现提**(同一台 expand_all 机器, f-string 本进程 eval) ——
  谁改了已收口站点的声明(颜色/字号/圆角/填充), 这里先红; 这是本文件的存在意义。
· 覆盖边界(如实): 本文件只收**自足型**语境(构造器不依赖真实挂载/玻璃祖先);
  容器宿主等需真实挂载的语境仍走手工探针。新收口批次在此**追加语境**。

⚠️ 必须跑在 windows 平台: offscreen 零字体 ⇒ 两侧同样空白 ⇒ 0 差异假绿(F3 教训)。
非 windows 平台本文件整批 skip —— 全量读数会少这几条(skipped), 不是丢了。

默认 skip: `pytest --probe` 才跑(conftest 钩子); 平时全量不付这份渲染时间。
冻结点的令牌值是当时深色档 —— 拨令牌/换主题属设计面, 会在这里红(有意为之,
与读数钉同哲学: 观感变动必须有人过目)。
"""
import ast
import os

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QPushButton,
                             QWidget)

from src.gui.design_tokens import FONT_SIZES
from src.gui.styles import (color_alpha, get_persona_accent, get_theme_mode,
                            px_mono_font, resolved_tokens, set_persona_accent,
                            set_theme_mode)

pytestmark = pytest.mark.probe

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _expand_all(src_text, func_name, env):
    """取 func_name 里全部 setStyleSheet 字面量实参(Constant/JoinedStr), eval 展开。

    IfExp(三元式)实参自动跳过 —— 与门禁的盲区口径一致。⚠️ ast.walk 是 BFS,
    嵌套块里的调用会被排到直层语句之后 —— 必须按 lineno 排序恢复源码顺序
    (收官笔 personacard 假差 6689 的教训)。
    """
    hits = []
    tree = ast.parse(src_text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == func_name:
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Attribute)
                        and sub.func.attr == "setStyleSheet" and sub.args):
                    js = sub.args[0]
                    parts, ok = [], True
                    if isinstance(js, ast.Constant) and isinstance(js.value, str):
                        parts.append(js.value)
                    elif isinstance(js, ast.JoinedStr):
                        for v in js.values:
                            if isinstance(v, ast.FormattedValue):
                                seg = ast.get_source_segment(src_text, v.value)
                                try:
                                    parts.append(str(eval(seg, dict(env))))
                                except Exception:
                                    ok = False
                                    break
                            else:
                                parts.append(v.value)
                    else:
                        continue
                    if ok:
                        hits.append((sub.lineno, "".join(parts)))
    hits.sort(key=lambda x: x[0])
    return [s for _, s in hits]


def _img_bytes(img):
    ba = img.constBits()
    n = (img.sizeInBytes() if hasattr(img, "sizeInBytes")
         else img.bytesPerLine() * img.height())
    try:
        return bytes(ba.asarray(n))
    except AttributeError:
        return bytes(bytearray(ba[i] for i in range(n)))


def _ink(img):
    bg = img.pixelColor(10, 10)
    n = 0
    for y in range(0, img.height(), 2):
        for x in range(0, img.width(), 2):
            c = img.pixelColor(x, y)
            if (abs(c.red() - bg.red()) + abs(c.green() - bg.green())
                    + abs(c.blue() - bg.blue()) > 48):
                n += 1
    return n


def _run_pair(key, build, old_sheets, new_sheets, min_ink):
    """4-shot 交错(old,new,new,old), 不 show(): adjustSize+grab(仓内像素测试先例)"""
    shots = {}
    for kind, rep in [("old", 0), ("new", 0), ("new", 1), ("old", 1)]:
        w = build(old_sheets if kind == "old" else new_sheets, kind == "new")
        w.adjustSize()
        shots[(kind, rep)] = w.grab().toImage()

    def diff(a, b):
        if a.size() != b.size():
            return -1
        ba, bb = _img_bytes(a), _img_bytes(b)
        return (sum(1 for x, y in zip(ba, bb) if x != y)
                if len(ba) == len(bb) else -2)

    same_old = diff(shots[("old", 0)], shots[("old", 1)])
    same_new = diff(shots[("new", 0)], shots[("new", 1)])
    cross = diff(shots[("old", 0)], shots[("new", 0)])
    assert same_old == 0 and same_new == 0 and cross == 0, (
        f"[{key}] 同码 old-old={same_old} new-new={same_new} / "
        f"配对 old-new={cross} —— 非 0 即渲染漂移(-1 尺寸变, -2 字节长不同)")
    io_, in_ = _ink(shots[("old", 0)]), _ink(shots[("new", 0)])
    assert io_ >= min_ink and in_ >= min_ink, (
        f"[{key}] 墨迹自检失败: ink(old)={io_} ink(new)={in_} < {min_ink} —— "
        f"两侧都没画出东西(空表/绑定失败/假平台), 0 差异无意义")


def _build_loadmore(sheets, named):
    host = QWidget()
    host.setObjectName("loadMoreHost")
    host.setStyleSheet(sheets[0])
    lay = QHBoxLayout(host)
    lay.setContentsMargins(0, 8, 0, 8)
    btn = QPushButton("↑ 加载更早的 12 条消息")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFont(px_mono_font(FONT_SIZES["sub"]))
    if named:
        btn.setObjectName("loadMoreBtn")
    btn.setStyleSheet(sheets[1])
    lay.addWidget(btn)
    return host


def _build_milestone(sheets, named):
    row = QWidget()
    row.setObjectName("milestoneRow")
    row.setStyleSheet(sheets[0])
    lay = QHBoxLayout(row)
    lay.setContentsMargins(20, 8, 20, 8)
    card = QWidget()
    card.setObjectName("milestoneCard")
    card.setStyleSheet(sheets[1])
    cl = QHBoxLayout(card)
    cl.setContentsMargins(12, 6, 12, 6)
    cl.setSpacing(8)
    icon = QLabel("🏆")
    icon.setFont(px_mono_font(FONT_SIZES["body"]))
    if named:
        icon.setObjectName("milestoneIcon")
    icon.setStyleSheet(sheets[2])
    cl.addWidget(icon)
    text = QLabel("里程碑 — 初次对话完成")
    text.setFont(px_mono_font(FONT_SIZES["hint"]))
    if named:
        text.setObjectName("milestoneText")
    text.setStyleSheet(sheets[3])
    cl.addWidget(text)
    lay.addStretch()
    lay.addWidget(card)
    lay.addStretch()
    return row


def _build_sticker(sheets, named):
    host = QWidget()
    lay = QHBoxLayout(host)
    lay.setContentsMargins(4, 3, 4, 0)
    lab = QLabel()
    if named:
        lab.setObjectName("chatStickerLabel")
    lab.setStyleSheet(sheets[0])
    px = QPixmap(100, 100)
    px.fill(QColor(resolved_tokens()["primary"]))
    lab.setPixmap(px)
    lab.setFixedSize(px.size())
    lay.addWidget(lab)
    return host


CONTEXTS = [
    {"key": "loadmore", "rel": "src/gui/chat_view.py",
     "func": "_add_load_more_button", "n": 2,
     "shared_style": ("src/gui/chat_message_theme.py", "style_load_more_button"),
     "old": ['#loadMoreHost { background: transparent; }', """
        QPushButton {
            background: rgba(180,155,255,8);
            color: #7B8088;
            border: 1px solid #2A2D33;
            border-radius: 14px;
            padding: 6px 20px;
        }
        QPushButton:hover {
            color: #B49BFF;
            border-color: rgba(180,155,255,30);
            background: rgba(180,155,255,15);
        }
     """],
     "build": _build_loadmore, "min_ink": 200},
    {"key": "milestone", "rel": "src/gui/chat_view.py",
     "func": "_add_milestone_notification", "n": 4,
     "old": ['#milestoneRow { background: transparent; }', """
        #milestoneCard {
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                stop:0 rgba(180,155,255,15),
                stop:0.5 rgba(180,155,255,15),
                stop:1 rgba(180,155,255,15));
            border: 1px solid rgba(180,155,255,30);
            border-radius: 16px;
            padding: 6px 16px;
        }
     """, 'background: transparent; border: none;',
         'color: #B49BFF; background: transparent; border: none; font-weight: bold;'],
     "build": _build_milestone, "min_ink": 200},
    {"key": "sticker", "rel": "src/gui/chat_view.py",
     "func": "_render_message", "pick": "chatStickerLabel",
     "old": ['background: transparent; border: none;'],
     "build": _build_sticker, "min_ink": 50},
]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(scope="module")
def probe_env():
    mode, persona = get_theme_mode(), get_persona_accent()
    set_theme_mode("dark")
    set_persona_accent("普瑞赛斯")
    try:
        yield {"tok": resolved_tokens(), "color_alpha": color_alpha}
    finally:
        set_theme_mode(mode)
        set_persona_accent(persona)


@pytest.mark.parametrize("ctx", CONTEXTS, ids=lambda c: c["key"])
def test_pairwise_render_regression(ctx, qapp, probe_env):
    """冻结旧表 vs 活提取新表 —— 已收口站点的渲染不许漂(详见模块 docstring)"""
    if qapp.platformName() != "windows":
        pytest.skip("offscreen 零字体=假绿(F3): 探针只在 windows 平台跑")
    work = open(os.path.join(_ROOT, ctx["rel"]), encoding="utf-8").read()
    all_new = _expand_all(work, ctx["func"], probe_env)
    if "shared_style" in ctx:
        path, function = ctx["shared_style"]
        section = next(node for node in ast.walk(ast.parse(work))
                       if isinstance(node, ast.FunctionDef) and node.name == ctx["func"])
        assert any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                   and node.func.id == function for node in ast.walk(section))
        with open(os.path.join(_ROOT, path), encoding="utf-8") as shared:
            all_new.extend(_expand_all(shared.read(), function, probe_env))
    if "pick" in ctx:
        new_sheets = [x for x in all_new if ctx["pick"] in x]
        assert len(new_sheets) == 1, (
            f"[{ctx['key']}] 按锚名挑新表得 "
            f"{len(new_sheets)} 张(须 1) —— 站点被改名/删除?")
    else:
        assert len(all_new) == ctx["n"], (
            f"[{ctx['key']}] {ctx['func']} 现提 {len(all_new)} 张表, 冻结时 "
            f"{ctx['n']} 张 —— 函数被改过, 语境要人工复核更新")
        new_sheets = all_new
    _run_pair(ctx["key"], ctx["build"], ctx["old"], new_sheets, ctx["min_ink"])
