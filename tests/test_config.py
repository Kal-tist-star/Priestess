from src.models.config import AppConfig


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
