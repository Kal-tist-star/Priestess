"""桌宠持久开关（2026-10-29 实机反馈）。

原来的「桌宠」只有输入行那只键，点一下 `setVisible(False)` —— 纯运行时状态，
关掉重启它又出现在桌面上。使用者要的是「记住我不想要它」，于是：
配置加 `ui.pet_enabled`，启动按它 show/hide，键与设置页都写这一格。

这几条守的是三件事：
① 默认值仍然是「显示」（老 settings.json 没这一格时不能读成关）；
② to_dict/from_dict 往返不丢；
③ 键按下去真的落盘（原来只调 setVisible，一行 set 都没有）。
"""

import types

from src.models.config import AppConfig
from src.gui.message_flow import MessageFlowMixin


def test_pet_enabled_defaults_to_true():
    assert AppConfig().pet_enabled is True


def test_pet_enabled_round_trips_through_dict():
    cfg = AppConfig()
    cfg.pet_enabled = False
    assert cfg.to_dict()["ui"]["pet_enabled"] is False
    # 再读回来还得是关着 —— 只在 to_dict 里加、from_dict 里漏掉，就会是
    # 「存了但启动照样显示」，与本用例同一扇门。
    assert AppConfig.from_dict(cfg.to_dict()).pet_enabled is False


def test_missing_key_falls_back_to_true():
    """老配置没有这一格 ⇒ 显示。读成 False 等于替使用者做了他没做过的选择。"""
    assert AppConfig.from_dict({"ui": {}}).pet_enabled is True


def test_pet_toggle_writes_config():
    """输入行的宠物键 → 落盘。变异方式：删掉那段 `config_manager.set` ⇒ 本用例红。"""
    writes = []
    fake = types.SimpleNamespace(
        pet_overlay=types.SimpleNamespace(setVisible=lambda v: None),
        config_manager=types.SimpleNamespace(
            set=lambda k, v: writes.append((k, v))),
    )
    MessageFlowMixin._handle_pet_toggle(fake, False)
    assert writes == [("ui.pet_enabled", False)]


def test_pet_toggle_without_overlay_does_nothing():
    """浮层还没建好时拨键（init_ui 与 __init__ 末之间那条缝）不许炸、也不许写配置。"""
    writes = []
    fake = types.SimpleNamespace(
        config_manager=types.SimpleNamespace(
            set=lambda k, v: writes.append((k, v))),
    )
    MessageFlowMixin._handle_pet_toggle(fake, True)
    assert writes == []
