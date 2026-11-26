"""The desktop may change devices only for a worker it launched."""
from types import SimpleNamespace

from src.services import gpt_sovits_service as gs
from src.services import gpt_sovits_runtime as runtime


def test_external_service_is_never_switched(monkeypatch):
    monkeypatch.setattr(gs, "_managed_runtime", None)
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "1")
    assert gs.switch_tts_device(use_gpu=True) is False


def test_only_owned_runtime_receives_device_requests(monkeypatch):
    devices = []
    monkeypatch.setattr(gs, "_managed_runtime",
                        SimpleNamespace(device_requested=SimpleNamespace(emit=devices.append)))
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "1")
    assert gs.switch_tts_device(use_gpu=False)
    assert gs.switch_tts_device(use_gpu=True)
    monkeypatch.setenv("PURESIS_TTS_AUTO_SWITCH", "0")
    assert not gs.switch_tts_device(use_gpu=False)
    assert devices == [False, True]


def test_occupied_port_is_left_alone(monkeypatch, tmp_path):
    from PyQt6.QtCore import QCoreApplication

    app = QCoreApplication.instance() or QCoreApplication([])
    root = tmp_path / "runtime"
    root.mkdir()
    (root / "python.exe").touch()
    (tmp_path / "api_v2.py").touch()
    monkeypatch.setattr(gs, "_SOVITS_DIR", str(tmp_path))
    monkeypatch.setattr(gs, "_API_BASE", "http://127.0.0.1:9881")
    monkeypatch.setattr(gs, "_managed_runtime", None)
    monkeypatch.setattr(runtime, "_port_is_free", lambda port: False)
    monkeypatch.setattr(runtime, "cache_root", lambda: tmp_path)
    svc = runtime.GptSovitsRuntime()

    def no_process(*_):
        raise AssertionError("an occupied port must prevent process creation")

    monkeypatch.setattr(runtime, "QProcess", no_process)
    try:
        svc.configure(True, use_gpu=True, persona="大肥鱼")
        assert not svc.owns_process
        assert not svc.starting
    finally:
        svc.shutdown()
    assert app is not None


def test_remote_api_is_never_auto_started():
    assert runtime._local_port("http://127.0.0.1:19881") == 19881
    assert runtime._local_port("https://127.0.0.1:9881") is None
    assert runtime._local_port("http://example.test:9881") is None
    assert runtime._local_port("http://127.0.0.1:9881/path") is None
