# -*- coding: utf-8 -*-
"""TTS device 场景联动 门禁（游戏模式 ↔ GPU/CPU 自动切换）"""
import types

from src.services import gpt_sovits_service as gs


class _FakeProc:
    def terminate(self):
        pass

    def wait(self, timeout=None):
        pass

    def kill(self):
        pass


def _mk_svc_env(monkeypatch, pid, launched):
    """统一夹具: mock api_v2 进程查找 + Popen 捕获 + 开关开"""
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "1")
    monkeypatch.setattr(gs, "find_api_v2_pid", lambda: pid)
    monkeypatch.setattr("psutil.Process", lambda pid_: _FakeProc())
    monkeypatch.setattr("subprocess.Popen",
                        lambda argv, **kw: launched.append(argv)
                        or types.SimpleNamespace())


def test_g1_no_service_no_action(monkeypatch):
    """服务没跑 → False 不动作"""
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "1")
    monkeypatch.setattr(gs, "find_api_v2_pid", lambda: None)
    assert gs.switch_tts_device(use_gpu=True) is False


def test_g2_switch_disabled(monkeypatch):
    """开关关 → 即使服务在跑也不动作"""
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "0")
    monkeypatch.setattr(gs, "find_api_v2_pid", lambda: 12345)
    assert gs.switch_tts_device(use_gpu=False) is False


def test_g3_gpu_yaml_when_chat_mode(monkeypatch):
    """游戏关 → GPU 配置重启"""
    launched = []
    _mk_svc_env(monkeypatch, 12345, launched)
    assert gs.switch_tts_device(use_gpu=True) is True
    assert any("tts_infer_silverwolf_gpu.yaml" in " ".join(a) for a in launched)


def test_g4_cpu_yaml_when_game_mode(monkeypatch):
    """游戏开 → CPU 配置重启(显存让给游戏)"""
    launched = []
    _mk_svc_env(monkeypatch, 12345, launched)
    assert gs.switch_tts_device(use_gpu=False) is True
    assert any(a[-1].endswith("tts_infer_silverwolf.yaml") for a in launched)


def test_g5_runtime_python_used(monkeypatch):
    """必须用 GPT-SoVITS 自带 runtime 解释器(系统 python 无 torch 依赖)"""
    launched = []
    _mk_svc_env(monkeypatch, 12345, launched)
    gs.switch_tts_device(use_gpu=True)
    assert any("runtime" in a and "python.exe" in str(a) for a in launched
               for a in [a[0]]), "argv[0] 应为 runtime\\python.exe"
