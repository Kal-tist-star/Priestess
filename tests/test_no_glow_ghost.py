# -*- coding: utf-8 -*-
"""霓虹呼吸定时器的复活拦截(2026-09-21 移除 _tick_glow 空转组)

历史: 边框 paintEvent 已于 P5-T5 摘除(从未绘制), 遗下的 50ms 定时器每秒 20 次
`self.update()` = 主窗无意义重绘(笔记本电池/发热), 相关变量只写不读。
2026-09-21 冻结裁决整组移除(渲染路径不读它们 ⇒ 逐像素等价)。
本门禁钉「不复活」: 四个影子名不得以**任何标识符形态**重现于 main_window.py
(AST 判据 —— 墓碑注释里提到它们不算, 属性/名字算)。
"""
import ast
import os

from src.utils.path_utils import project_root

_GHOSTS = ("_glow_timer", "_tick_glow", "_glow_phase", "_glow_intensity")


def _ghost_hits():
    path = os.path.join(str(project_root()), "src", "gui", "main_window.py")
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    hits = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in _GHOSTS:
            hits.append((node.lineno, node.id))
        elif isinstance(node, ast.Attribute) and node.attr in _GHOSTS:
            hits.append((node.lineno, node.attr))
    return hits


def test_main_window_has_no_glow_ghost():
    hits = _ghost_hits()
    assert not hits, (
        f"霓虹呼吸残魂复活: {hits} —— 该组已于 2026-09-21 移除(渲染不读它们, "
        f"50ms update 是主窗 20Hz 无意义重绘)。真要复活请先推翻本门禁 docstring "
        f"里的历史结论, 别悄悄加回来。")
