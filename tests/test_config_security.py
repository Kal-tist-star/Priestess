import sys

import pytest

from src.models import config as config_module


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI 仅支持 Windows")
def test_dpapi_roundtrip():
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    enc = m._encrypt("sk-test-secret")
    assert enc and enc != "sk-test-secret"
    assert m._decrypt(enc) == "sk-test-secret"


def test_encrypt_empty_passthrough():
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    assert m._encrypt("") == ""
    assert m._decrypt("") == ""


def test_env_var_priority(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-from-env")
    m = config_module.ConfigManager.__new__(config_module.ConfigManager)
    m.config = config_module.AppConfig(deepseek_api_key="sk-from-config")
    assert m.get_api_key("deepseek") == "sk-from-env"
