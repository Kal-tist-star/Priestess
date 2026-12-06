import dataclasses
import json

import pytest

from src.models.config import AppConfig, ConfigManager


@pytest.mark.fast
def test_config_roundtrip():
    c = AppConfig()
    c.default_provider = "deepseek"
    c.deepseek_api_key = "sk-test-123"
    c.game_mode_enabled = True
    d = c.to_dict()
    c2 = AppConfig.from_dict(d)
    assert c2.default_provider == "deepseek"
    assert c2.deepseek_api_key == "sk-test-123"
    assert c2.game_mode_enabled is True


def test_deepseek_model_default_unified():
    # 修复前 from_dict 默认 "deepseek-chat"，与 dataclass 默认不一致
    assert AppConfig().deepseek_model == AppConfig.from_dict({}).deepseek_model


# ── 换装: 配置三处登记 ───────────────────────────────────────────────────
# config.py 的 to_dict()/from_dict() 是**逐个键手写枚举**的(不是 asdict)。漏掉任何
# 一处都不报错 —— 那个字段照样能被读一次, 但在**下一次 set() 任何别的键**时被静默
# 抹掉(ConfigManager.set 走 to_dict→改→from_dict 往返), 而且用户看不见。

def _probe(f):
    """给一个字段造"与默认值不同"的探针值 —— **按类型现造**, 不写死字面量

    写死的话, 下一个加字段的人只要忘了给这条门禁补一行, 那个字段就悄悄漏检了。
    """
    d = (f.default if f.default is not dataclasses.MISSING
         else f.default_factory() if f.default_factory is not dataclasses.MISSING
         else None)
    if isinstance(d, bool):          # bool 要在 int 之前判 —— bool 是 int 的子类
        return not d
    if isinstance(d, int):
        return d + 7
    if isinstance(d, float):
        return d + 0.25
    if isinstance(d, dict):
        return {"__probe__": "1"}
    if isinstance(d, str):
        return (d + "-PROBE") if d else "PROBE"
    return "PROBE"


@pytest.mark.fast
def test_config_roundtrip_covers_every_field():
    """**类级**门禁: 每个 dataclass 字段都得活着走完 to_dict → from_dict

    为什么按字段枚举而不是只断几个熟的: 只盯某几个字段的门禁**挡不住下一个新字段**,
    而"漏登记一处"正是这个仓反复付学费的形态(补一档只能盖住那一档)。
    这条关的是"往返完整性"这个**类**, 加字段时不用改它。

    变异: 删掉 to_dict 或 from_dict 里任意一行(不只是 pet_outfits) ⇒ 红。
    """
    c = AppConfig()
    for f in dataclasses.fields(AppConfig):
        setattr(c, f.name, _probe(f))
    c2 = AppConfig.from_dict(c.to_dict())
    lost = [f.name for f in dataclasses.fields(AppConfig)
            if getattr(c2, f.name) != getattr(c, f.name)]
    assert not lost, "这些字段没能活着走完往返, 去 to_dict/from_dict 里补登记: %s" % lost


@pytest.mark.fast
def test_pet_outfits_survives_an_unrelated_set(tmp_path):
    """换装偏好必须扛得住"改了别的设置"

    ⚠️ 这条是**唯一**能抓到"漏了 to_dict 那一行"的断言: 只做 from_dict(to_dict(x))
    的话字段还在(它确实被 to_dict 写出来了), 只有再 set() 一个**别的**键, 往返才会
    把它洗掉 —— 而那正是用户改主题/字号时发生的事。
    """
    cm = ConfigManager(config_path=str(tmp_path / "settings.json"))
    cm.set("ui.pet_outfits.凯尔希", "kalts2")
    cm.set("ui.font_size", 20)                      # ← 改一个**别的**键
    assert cm.get("ui.pet_outfits") == {"凯尔希": "kalts2"}, "换装偏好被别的 set 洗掉了"

    # 而且要真的落盘: 重开一个 manager 读同一个文件
    again = ConfigManager(config_path=str(tmp_path / "settings.json"))
    assert again.get("ui.pet_outfits") == {"凯尔希": "kalts2"}, "只活在内存里, 没落盘"
    raw = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert raw["ui"]["pet_outfits"] == {"凯尔希": "kalts2"}


def test_pet_outfits_default_is_not_shared():
    """可变默认值不许共享, to_dict 也不许把内部字典裸着递出去

    两半都会**静默串味**: `= {}` 当 dataclass 默认值在类创建时就抛, 但
    `field(default_factory=lambda: _SHARED)` 那种写法不抛、直接让所有实例共用一个;
    而 to_dict 返回裸引用的话, ConfigManager.set 会改到**活着的 config 对象**上,
    绕过 save_config —— "改了没存"。
    """
    a, b = AppConfig(), AppConfig()
    assert a.pet_outfits is not b.pet_outfits
    a.pet_outfits["凯尔希"] = "sale14"
    assert b.pet_outfits == {}, "两个实例共用了同一个字典"

    c = AppConfig()
    c.pet_outfits["凯尔希"] = "sale14"
    d = c.to_dict()
    d["ui"]["pet_outfits"]["凯尔希"] = "被外人改了"
    assert c.pet_outfits["凯尔希"] == "sale14", "to_dict 递出去的是裸引用"


def test_malformed_pet_outfits_does_not_wipe_the_rest():
    """手改坏的 json 只坏一格, 不许把整份配置炸回默认值

    ⚠️ 这条不是洁癖: `_load_config` 的 except 会把**整份**配置换成 `AppConfig()`,
    里面包含用户 DPAPI 加密的密钥密文; 紧接着任何一次 set() 都会把 settings.json
    覆盖成默认值 —— 密钥就真没了。所以 from_dict 遇到奇怪的形状**不许抛**。
    """
    for bad in ["oops", None, ["a"], 42, {"凯尔希": {"嵌套": "字典"}}]:
        d = AppConfig().to_dict()
        d["ui"]["theme"] = "light"
        d["ui"]["pet_outfits"] = bad
        c = AppConfig.from_dict(d)                  # 抛异常就是这条门禁要抓的
        assert isinstance(c.pet_outfits, dict), "坏形状 %r 没被收敛成 dict" % (bad,)
        assert all(isinstance(k, str) and isinstance(v, str)
                   for k, v in c.pet_outfits.items()), "放进来了非字符串的键值"
        assert c.theme == "light", "坏了一格却把别的格也丢了"


def test_pet_enabled_defaults_to_true():
    """老 settings.json 里没有 `ui.pet_enabled` ⇒ 显示。

    读成 False 等于替使用者做了他没做过的选择（他一升级桌宠就消失了）。
    """
    assert AppConfig().pet_enabled is True
    assert AppConfig.from_dict({"ui": {}}).pet_enabled is True


def test_pet_enabled_survives_roundtrip():
    """只在 to_dict 里加了、from_dict 漏掉 ⇒ 「存了但启动照样显示」，本用例红。"""
    c = AppConfig()
    c.pet_enabled = False
    assert c.to_dict()["ui"]["pet_enabled"] is False
    assert AppConfig.from_dict(c.to_dict()).pet_enabled is False


def test_two_open_settings_instances_merge_different_edits(tmp_path):
    from src.models.config import ConfigManager
    path = str(tmp_path / "settings.json")
    first, second = ConfigManager(path), ConfigManager(path)
    first.set("ui.theme", "light")
    second.config.deepseek_model = "synthetic-model"
    second.save_config()
    loaded = ConfigManager(path)
    assert loaded.config.theme == "light"
    assert loaded.config.deepseek_model == "synthetic-model"
