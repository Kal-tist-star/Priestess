# -*- coding: utf-8 -*-
"""健康自检的宿主接线（2026-10-24）。

## 为什么单独开一个文件

`src/gui/main_window.py` 有**拆分棘轮**（`tests/test_main_window_split.py::_LOC_PIN`：
只许下降，涨一行就红）。健康自检不是主窗口本身的职责，硬塞进去只能要么破坏
棘轮、要么逼人把刻度往上调 —— 后者会让那道门禁彻底失去意义（涨一次调一次，
最后没人看刻度，只剩闸门）。

所以这里跟批 1~4 一个口径：整块搬进独立 mixin。顺手把 ⋯ 菜单的**成员定义**
也一并收进来 —— 那几个 `addAction` 本来就没有留在主窗口里的理由，它们只是
「菜单里有哪些项」的登记表，而登记表散在 2000 行文件的中段最容易漏改。

## 这段在守什么

这个仓里最贵的一类 bug 是**静默失效**：自动备份连挂五个月、QQ 桥整条链的日志
一条都不落盘、中文 2 字词永远搜不到 —— 而门禁全绿。崩溃会喊，静默不会。
所以 ⋯ 里要有「怀疑不对劲时点一下」的入口。
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class HealthPanelMixin:
    """给 MainWindow 挂上 ⋯ 菜单成员和健康自检入口。"""

    def _fill_more_menu(self, more_menu):
        """往 ⋯ 菜单里放条目。菜单本身由调用方建（样式也在那边下发）。

        必须包一层 lambda: `QMenu.addAction(text, callable)` 对 bound method
        传**0 个实参**，直接给 `self._on_nav_data` 会 TypeError（它要 btn）。
        装 app 自带 logger hook 时表现为"面板永不打开"，默认 hook 下直接 abort
        整个进程。且删掉 Rail 的数据按钮后，这里是数据仪表盘唯一入口。
        """
        more_menu.addAction("数据仪表盘", lambda: self._on_nav_data(None))
        more_menu.addAction("情绪状态", self._open_emotion_panel)
        more_menu.addAction("新建会话", self._new_session_from_sidebar)
        # 放 ⋯ 而不是 Rail: Rail 只摆高频四个，"怀疑不对劲时"才点的东西不该占位。
        more_menu.addAction("健康自检", self._open_health_panel)

    def _open_emotion_panel(self):
        """打开情绪与身体状态面板（非模态、懒建、复用同一只）。

        与 `_open_health_panel` 同一个理由：状态是活的，每次点开都要重新取一遍，
        而不是拿上次打开时的快照。关掉不销毁，再点开直接 `refresh()`。
        """
        from .emotion_panel import EmotionPanel

        panel = getattr(self, "_emotion_panel", None)
        if panel is None:
            panel = EmotionPanel(self)
            self._emotion_panel = panel
        else:
            panel.refresh()
        panel.show()
        panel.raise_()
        panel.activateWindow()
        return panel

    def _open_health_panel(self):
        """打开健康自检（非模态、懒建、复用同一只）。

        复用而非每次新建: 自检里那条「处理选中的问题」会回调 `parent()` 的
        `_on_nav_settings`，换一只新窗口等于 parent 也换了；而且这页只该有
        一份。关掉不销毁 —— 再点开直接 `refresh()`，省掉建表时间。
        """
        from ..services.outbox import Outbox
        from .health_panel import HealthPanel

        storage = getattr(getattr(self, "chat_manager", None), "storage", None)
        outbox = Outbox(storage) if storage is not None else None

        panel = getattr(self, "_health_panel", None)
        if panel is None:
            panel = HealthPanel(self, storage=storage, outbox=outbox)
            self._health_panel = panel
        panel.refresh()
        panel.show()
        panel.raise_()
        panel.activateWindow()
