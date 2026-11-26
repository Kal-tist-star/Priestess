"""The server's weights and parameters must stay correct across all entry points."""
import threading
from pathlib import Path

import pytest

from src.services import gpt_sovits_service as client


class Response:
    content = b"RIFF....WAVE" + b"x" * 100

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": "success"}


@pytest.fixture
def voice_assets(monkeypatch, tmp_path):
    for config in client._PERSONA_REFS.values():
        ref = tmp_path / config["dir"]
        ref.mkdir()
        for name in (config["primary"], *config["aux"], config["prompt_txt"]):
            (ref / name).write_text("测试", encoding="utf-8")
    monkeypatch.setattr(client, "_REFERENCE_DIR", tmp_path)
    monkeypatch.setattr(client, "cache_root", lambda: tmp_path)
    monkeypatch.setattr(client, "_weights_for", lambda p: (p + ".ckpt", p + ".pth"))
    client.mark_runtime_changed()


def test_custom_catbar_params_and_restart_revalidation(voice_assets, monkeypatch):
    class Server:
        loads = []
        requests = []

        def get(self, url, params, timeout):
            self.loads.append((url.rsplit("/", 1)[-1], params["weights_path"]))
            return Response()

        def post(self, url, json, timeout):
            self.requests.append(json)
            return Response()

    server = Server()
    monkeypatch.setattr(client, "_SESSION", server)
    desktop = client.GptSovitsService()
    assert desktop.synthesize("测试。", "大肥鱼")
    assert client.synthesize_text("测试。", "银狼")
    assert client.synthesize_text("测试。", "大肥鱼")
    client.mark_runtime_changed()  # Server no longer holds the previous voice.
    assert desktop.synthesize("测试。", "大肥鱼")
    assert [path for _, path in server.loads] == [
        "大肥鱼.pth", "大肥鱼.ckpt", "银狼.pth", "银狼.ckpt",
        "大肥鱼.pth", "大肥鱼.ckpt", "大肥鱼.pth", "大肥鱼.ckpt",
    ]
    assert server.requests[0] == server.requests[2] == server.requests[3]
    assert server.requests[0]["text_split_method"] == "cut2"
    assert server.requests[0]["top_k"] == 40
    assert server.requests[0]["prompt_lang"] == "zh"
    assert Path(server.requests[0]["ref_audio_path"]).parts[-2:] == ("catbar", "voice.wav")


def test_concurrent_call_cannot_switch_during_inference(voice_assets, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    silver_loaded = threading.Event()

    class Server:
        def get(self, url, params, timeout):
            if params["weights_path"].startswith("银狼"):
                silver_loaded.set()
            return Response()

        def post(self, url, json, timeout):
            if json["text"] == "大肥鱼":
                started.set()
                assert release.wait(5)
            return Response()

    monkeypatch.setattr(client, "_SESSION", Server())
    desktop = client.GptSovitsService()
    outcomes = []
    dafeiyu = threading.Thread(target=lambda: outcomes.append(desktop.synthesize("大肥鱼", "大肥鱼")))
    silver = threading.Thread(target=lambda: outcomes.append(client.synthesize_text("银狼", "银狼")))
    dafeiyu.start()
    assert started.wait(2)
    silver.start()
    try:
        assert not silver_loaded.wait(0.15)
    finally:
        release.set()
        dafeiyu.join(5)
        silver.join(5)
    assert silver_loaded.is_set() and len(outcomes) == 2 and all(outcomes)


def test_missing_catbar_weights_are_not_silently_replaced(monkeypatch, tmp_path):
    monkeypatch.setattr(client, "_FT_GPT_CATBAR", str(tmp_path / "missing.ckpt"))
    monkeypatch.setattr(client, "_FT_SOVITS_CATBAR", str(tmp_path / "missing.pth"))
    monkeypatch.setattr(client, "_SOVITS_DIR", str(tmp_path))
    assert client._weights_for("大肥鱼") is None
    for relative in client._CATBAR_REL:
        path = tmp_path / relative
        path.parent.mkdir(exist_ok=True)
        path.touch()
    assert client._weights_for("大肥鱼") == client._CATBAR_REL

def test_old_warmup_never_calls_new_server(voice_assets, monkeypatch):
    epoch = client.mark_runtime_changed()
    client.mark_runtime_changed()
    class Server:
        requests = []

        def get(self, url, **kwargs):
            self.requests.append(url)
            return Response()

        def post(self, url, **kwargs):
            self.requests.append(url)
            return Response()

    server = Server()
    monkeypatch.setattr(client, "_SESSION", server)
    assert client.warmup("大肥鱼", epoch) is None
    assert not server.requests
