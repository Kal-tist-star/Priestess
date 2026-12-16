"""真实启动入口及可选模型首次使用，全部替身运行，不载真实权重。"""
import asyncio
import importlib.util
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("module", ["main", "src.core.local_llm_queue"])
def test_entry_import_does_not_import_model_runtimes(module):
    code = """
import builtins, sys
real_import = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.split('.')[0] in ('torch', 'llama_cpp', 'qasync', 'PyQt6') or name == 'local_llm':
        raise AssertionError('unexpected heavy import: ' + name)
    return real_import(name, *args, **kwargs)
builtins.__import__ = guarded
__import__(sys.argv[1])
print('LIGHT_IMPORT_OK')
"""
    result = subprocess.run([sys.executable, "-c", code, module], cwd=ROOT,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "LIGHT_IMPORT_OK" in result.stdout


def entry(monkeypatch, tmp_path, events, *, acquired=True):
    spec = importlib.util.spec_from_file_location("_puresis_startup_test", ROOT / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_app_root", lambda: tmp_path)
    def acquire(root):
        events.append("lock")
        return NS(acquired=str(tmp_path / "lock") if acquired else None, degraded=False, release=lambda: None)
    monkeypatch.setattr("src.utils.single_instance.acquire_single_instance", acquire)
    monkeypatch.setattr("atexit.register", lambda *a: None)
    return module


def test_duplicate_launch_exits_before_gui_import(monkeypatch, tmp_path):
    import builtins
    events = []
    module = entry(monkeypatch, tmp_path, events, acquired=False)
    real_import = builtins.__import__
    def guarded(name, *args, **kwargs):
        assert name not in ("qasync", "src.gui.main_window", "PyQt6.QtWidgets")
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", guarded)
    with pytest.raises(SystemExit) as raised:
        asyncio.run(module.main_async())
    assert raised.value.code == 0
    assert events == ["lock"]


@pytest.mark.smoke
def test_window_is_shown_without_hardware_detection_or_local_load(monkeypatch, tmp_path):
    import PyQt6.QtWidgets as widgets
    events = []
    module = entry(monkeypatch, tmp_path, events)
    class Application:
        def __init__(self, *a):
            events.append("application")
        def __getattr__(self, name):
            return lambda *a: None
    class Window:
        def __init__(self):
            events.append("window")
        def show(self):
            events.append("show")
    class Loop:
        def __init__(self, *a):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def run_forever(self):
            events.append("event_loop")
    monkeypatch.setattr(widgets, "QApplication", Application)
    monkeypatch.setitem(sys.modules, "qasync", NS(QEventLoop=Loop))
    monkeypatch.setitem(sys.modules, "src.gui.main_window", NS(MainWindow=Window))
    monkeypatch.setattr(module.asyncio, "set_event_loop", lambda *a: None)
    monkeypatch.setattr("src.gui.fonts.register_bundled_fonts", lambda: None)
    monkeypatch.setattr("src.services.semantic_memory.warmup_model", lambda: events.append("semantic"))
    monkeypatch.setattr("src.utils.crash_digest.startup_crash_brief", lambda *a: None)
    monkeypatch.setattr(threading.Thread, "start", lambda *a: None)
    def forbidden(*a, **k):
        raise AssertionError("startup must not detect/load local models")
    monkeypatch.setattr("src.services.hardware_profile.detect", forbidden)
    monkeypatch.setattr("src.services.model_downloader.ModelDownloader.get_latest_model_path", forbidden)
    monkeypatch.setattr("src.core.local_llm_queue.LocalLLMQueue.load_model", forbidden)
    asyncio.run(module.main_async())
    assert events == ["lock", "application", "window", "show", "semantic", "event_loop"]


@pytest.mark.parametrize("streaming", [False, True])
def test_cloud_requests_do_not_prepare_local_model(monkeypatch, streaming):
    from test_request_context import make_api
    from src.models.persona import Persona
    api, calls, _ = make_api(monkeypatch)
    api.config_manager.config.default_provider = "openai"
    prepare = AsyncMock(side_effect=AssertionError("cloud loaded local model"))
    monkeypatch.setattr("src.services.local_model_runtime.ensure_local_model", prepare)
    monkeypatch.setattr("src.services.model_downloader.ModelDownloader.get_latest_model_path",
                        lambda *a: (_ for _ in ()).throw(AssertionError("cloud scanned models")))
    persona = Persona(name="测试", description="测试", system_prompt="人设")
    async def run():
        if streaming:
            return "".join([part async for part in api.chat_stream([], persona, scene="extract")])
        return await api.chat([], persona, scene="extract")
    assert asyncio.run(run()) == "收到。"
    assert len(calls) == 1
    prepare.assert_not_called()


def test_explicit_local_provider_waits_for_local_instead_of_using_cloud(monkeypatch):
    from test_request_context import make_api
    from src.models.persona import Persona
    from src.core.api_client import APIProvider
    api, cloud_calls, _ = make_api(monkeypatch)
    api.config_manager.config.default_provider = "local"
    monkeypatch.setattr(api, "is_available", lambda provider: provider == APIProvider.OPENAI)
    queue = NS(chat=AsyncMock(return_value="本地回复"))
    prepare = AsyncMock(return_value=queue)
    monkeypatch.setattr("src.services.local_model_runtime.ensure_local_model", prepare)
    result = asyncio.run(api.chat([], Persona(name="测试", description="测试", system_prompt="人设")))
    assert result == "本地回复"
    prepare.assert_awaited_once()
    assert not cloud_calls


def test_concurrent_local_preparation_is_shared_off_loop_and_survives_one_cancel(monkeypatch):
    from src.core.local_llm_queue import LocalLLMQueue
    from src.services.local_model_runtime import ensure_local_model
    entered, release = threading.Event(), threading.Event()
    worker_ids, settings = [], []
    class Queue:
        loaded = False
        def is_loaded(self):
            return self.loaded
        def load_model(self, **kwargs):
            worker_ids.append(threading.get_ident())
            settings.append(kwargs)
            entered.set()
            assert release.wait(3)
            self.loaded = True
        def warmup(self):
            worker_ids.append(threading.get_ident())
    queue = Queue()
    monkeypatch.setattr(LocalLLMQueue, "_instance", queue)
    monkeypatch.setattr("src.utils.local_runtime.prepare_local_dlls", lambda: None)
    monkeypatch.setattr("src.services.model_downloader.ModelDownloader", lambda: NS(
        get_latest_model_path=lambda: "fake.gguf"))
    monkeypatch.setattr("src.services.hardware_profile.detect", lambda: NS(n_gpu_layers=33, n_ctx=32768, n_threads=6))
    cfg = NS(config=NS(local_n_gpu_layers=0, local_n_ctx=2048, local_n_threads=2))
    main_thread = threading.get_ident()
    async def run():
        first = asyncio.create_task(ensure_local_model(cfg))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            second = asyncio.create_task(ensure_local_model(cfg))
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert not queue._model_load_task.cancelled()
            release.set()
            assert await second is queue
        finally:
            release.set()
            if not first.done():
                first.cancel()
    asyncio.run(run())
    assert worker_ids and all(identifier != main_thread for identifier in worker_ids)
    assert settings == [{"model_path": "fake.gguf", "n_gpu_layers": 0, "n_ctx": 2048, "n_threads": 2}]


@pytest.mark.parametrize("flag,exists", [("0", True), ("false", True), ("", True), ("1", False)])
def test_semantic_warmup_skips_disabled_or_missing_models(monkeypatch, tmp_path, flag, exists):
    import src.services.semantic_memory as semantic
    monkeypatch.setenv("PURESIS_SEMANTIC", flag)
    monkeypatch.setenv("PURESIS_EMBED_MODEL", str(tmp_path if exists else tmp_path / "missing"))
    def forbidden():
        raise AssertionError("unneeded semantic warmup")
    monkeypatch.setattr(semantic, "_get_bg_executor", forbidden)
    semantic.warmup_model()


def test_local_preparation_can_retry_failed_warmup_and_reload_after_unload(monkeypatch):
    from src.core.local_llm_queue import LocalLLMQueue
    from src.services.local_model_runtime import ensure_local_model
    class Queue:
        loaded = False
        calls = 0
        def is_loaded(self):
            return self.loaded
        def load_model(self, **kwargs):
            self.calls += 1
            self.loaded = True
        def warmup(self):
            if self.calls == 1:
                raise RuntimeError("预热失败")
    queue = Queue()
    monkeypatch.setattr(LocalLLMQueue, "_instance", queue)
    monkeypatch.setattr("src.utils.local_runtime.prepare_local_dlls", lambda: None)
    monkeypatch.setattr("src.services.model_downloader.ModelDownloader", lambda: NS(get_latest_model_path=lambda: "fake.gguf"))
    monkeypatch.setattr("src.services.hardware_profile.detect", lambda: NS(n_gpu_layers=0, n_ctx=2048, n_threads=2))
    async def run():
        cfg = NS(config=NS())
        with pytest.raises(RuntimeError, match="预热失败"):
            await ensure_local_model(cfg)
        assert await ensure_local_model(cfg) is queue
        assert queue.calls == 2
        assert await ensure_local_model(cfg) is queue
        assert queue.calls == 2
        queue.loaded = False
        assert await ensure_local_model(cfg) is queue
        assert queue.calls == 3
    asyncio.run(run())


def test_missing_local_model_reports_failure_before_hardware_detection(monkeypatch):
    from src.core.local_llm_queue import LocalLLMQueue
    from src.services.local_model_runtime import ensure_local_model
    monkeypatch.setattr(LocalLLMQueue, "_instance", NS(is_loaded=lambda: False))
    monkeypatch.setattr("src.services.model_downloader.ModelDownloader", lambda: NS(get_latest_model_path=lambda: None))
    def forbidden():
        raise AssertionError("missing model triggered hardware detection")
    monkeypatch.setattr("src.utils.local_runtime.prepare_local_dlls", forbidden)
    monkeypatch.setattr("src.services.hardware_profile.detect", forbidden)
    with pytest.raises(RuntimeError, match="未找到本地模型"):
        asyncio.run(ensure_local_model(NS(config=NS())))


def test_enabled_existing_semantic_model_can_still_warm_up(monkeypatch, tmp_path):
    import src.services.semantic_memory as semantic
    loaded = []
    monkeypatch.setenv("PURESIS_SEMANTIC", "1")
    monkeypatch.setenv("PURESIS_EMBED_MODEL", str(tmp_path))
    monkeypatch.setattr(semantic.SemanticEmbedder, "instance", lambda: NS(_ensure_loaded=lambda: loaded.append(True)))
    monkeypatch.setattr(semantic, "_get_bg_executor", lambda: NS(submit=lambda job: job()))
    semantic.warmup_model()
    assert loaded == [True]


def test_optional_dlls_are_prepared_only_once_on_demand(monkeypatch, tmp_path):
    import ctypes
    import src.utils.local_runtime as runtime
    directory = tmp_path / "torch" / "lib"
    directory.mkdir(parents=True)
    for name in ("c10.dll", "torch_cpu.dll", "torch.dll"):
        (directory / name).touch()
    entered, loaded = [], []
    handle = object()
    monkeypatch.setattr(runtime, "sys", NS(path=[str(tmp_path)], frozen=False))
    monkeypatch.setattr(runtime, "os", NS(name="nt", add_dll_directory=lambda path: entered.append(path) or handle))
    monkeypatch.setattr(runtime, "_prepared", False)
    monkeypatch.setattr(runtime, "_directories", [])
    monkeypatch.setattr(ctypes, "CDLL", lambda path: loaded.append(Path(path).name))
    runtime.prepare_local_dlls()
    runtime.prepare_local_dlls()
    assert entered == [str(directory)]
    assert loaded == ["c10.dll", "torch_cpu.dll", "torch.dll"]
    assert runtime._directories == [handle]


def test_local_queue_prepares_dlls_before_importing_engine(monkeypatch):
    from src.core.local_llm_queue import LocalLLMQueue
    calls = []
    monkeypatch.setattr("src.utils.local_runtime.prepare_local_dlls", lambda: calls.append("dlls"))
    def engine(**kwargs):
        assert calls == ["dlls"]
        calls.append("engine")
        return object()
    monkeypatch.setitem(sys.modules, "src.core.local_llm", NS(LocalLLM=engine))
    LocalLLMQueue().load_model("fake.gguf")
    assert calls == ["dlls", "engine"]


def test_cloud_status_does_not_depend_on_local_model(monkeypatch):
    from src.gui.runtime_status import backend_status
    api = NS(config_manager=NS(config=NS(default_provider="openai")), is_available=lambda _: True)
    def forbidden():
        raise AssertionError("cloud status queried local model")
    monkeypatch.setattr("src.core.local_llm_queue.LocalLLMQueue.get_instance_sync", forbidden)
    state, tip = backend_status(api)
    assert state == "ready" and "openai 已配置" in tip


def test_local_status_distinguishes_preparation_and_failure(monkeypatch):
    from src.gui.runtime_status import backend_status
    from src.core.local_llm_queue import LocalLLMQueue
    api = NS(config_manager=NS(config=NS(default_provider="local")))
    queue = NS(is_loaded=lambda: False)
    monkeypatch.setattr(LocalLLMQueue, "_instance", queue)
    assert "首次发送" in backend_status(api)[1]
    queue._model_load_task = NS(done=lambda: False)
    assert backend_status(api)[0] == "loading"
    queue._model_load_task = NS(done=lambda: True, cancelled=lambda: False, exception=lambda: RuntimeError("失败"))
    assert backend_status(api)[0] == "error"


def test_mainwindow_status_uses_selected_backend(monkeypatch):
    from src.gui.main_window import MainWindow
    api = NS(config_manager=NS(config=NS(default_provider="openai")), is_available=lambda _: True)
    window = NS(api_client=api, status_dot=MagicMock(), _graph_on_status_tick=MagicMock())
    def forbidden():
        raise AssertionError("cloud status queried local model")
    monkeypatch.setattr("src.core.local_llm_queue.LocalLLMQueue.get_instance_sync", forbidden)
    MainWindow._update_status(window)
    window.status_dot.set_status.assert_called_once_with("ready")
    assert "openai 已配置" in window.status_dot.setToolTip.call_args.args[0]
    window._graph_on_status_tick.assert_called_once()


@pytest.mark.parametrize("mode", ["chat", "stream", "tools"])
def test_first_desktop_request_prepares_cloud_off_loop(monkeypatch, mode):
    from test_request_context import make_api
    from src.core.api_client import APIClient
    from src.models.persona import Persona
    from src.gui.runtime_status import backend_status

    fake, calls, _ = make_api(monkeypatch)
    fake.config_manager.config.default_provider = "openai"
    threads = []

    def factory(**kwargs):
        threads.append(threading.get_ident())
        return fake.openai_client

    fake.config_manager.get_api_key = lambda name: "synthetic" if name == "openai" else ""
    fake.config_manager.config.openai_base_url = ""
    monkeypatch.setitem(sys.modules, "openai", NS(AsyncOpenAI=factory))
    api = APIClient(fake.config_manager, defer_clients=True)
    assert backend_status(api)[0] == "loading"
    assert threads == []
    persona = Persona(name="测试", description="测试", system_prompt="测试")

    async def run():
        if mode == "stream":
            return "".join([t async for t in api.chat_stream([], persona, scene="extract")])
        if mode == "tools":
            return (await api.chat_tools([], persona, [])).text
        return await api.chat([], persona, scene="extract")

    assert asyncio.run(run()) == "收到。"
    assert len(calls) == len(threads) == 1 and threads[0] != threading.get_ident()
    assert backend_status(api)[0] == "ready"


def test_desktop_initialization_survives_cancel_and_configuration_refresh(monkeypatch):
    from src.core.api_client import APIClient, APIProvider

    started, release = threading.Event(), threading.Event()
    builds = []

    def factory(**kwargs):
        builds.append(kwargs["api_key"])
        started.set()
        assert release.wait(4)
        return object()

    monkeypatch.setitem(sys.modules, "openai", NS(AsyncOpenAI=factory))
    cfg = NS(config=NS(default_provider="deepseek", deepseek_base_url="",
                       request_timeout=2, max_retries=1),
             get_api_key=lambda name: "synthetic" if name == "deepseek" else "")
    api = APIClient(cfg, defer_clients=True)

    async def run():
        await api.initialize_async(APIProvider.LOCAL)
        assert not builds
        first = asyncio.create_task(api.initialize_async())
        try:
            assert await asyncio.to_thread(started.wait, 3)
            second = asyncio.create_task(api.initialize_async())
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        finally:
            release.set()
        await second

    asyncio.run(run())
    assert len(builds) == 1 and api.is_available(APIProvider.DEEPSEEK)
    cfg.get_api_key = lambda _: ""
    api._initialize_clients()
    assert len(builds) == 1 and not api.is_available(APIProvider.DEEPSEEK)


def test_semantic_warmup_does_not_block_first_retrieval(monkeypatch, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from src.services import semantic_memory as sm
    from src.services.memory_retriever import HybridMemoryRetriever
    from src.services.storage_service import StorageService

    store = StorageService(tmp_path / "synthetic.db")
    mid, inserted = store.save_memory("银狼", "周末去雪松展览", "一起去",
                                      ["雪松", "展览"], owner_id="owner:银狼")
    assert inserted
    retriever = HybridMemoryRetriever(use_semantic=True)

    def query():
        return retriever.retrieve_with_trace("雪松展览", "银狼", store, owner_id="owner:银狼")

    monkeypatch.setenv("PURESIS_EMBED_MODEL", str(tmp_path))
    monkeypatch.setattr(sm.SemanticEmbedder, "_instance", None)
    monkeypatch.setattr(sm, "_pick_device", lambda: "cpu")
    entered, release = threading.Event(), threading.Event()
    model = MagicMock()

    def wait_for_device(device):
        entered.set()
        assert release.wait(10)

    model.to.side_effect = wait_for_device
    factories = MagicMock()
    factories.AutoModel.from_pretrained.return_value = model
    monkeypatch.setitem(sys.modules, "transformers", factories)
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    with ThreadPoolExecutor(max_workers=2) as pool:
        embedder = sm.SemanticEmbedder.instance()
        loading = pool.submit(embedder._ensure_loaded)
        try:
            assert entered.wait(3)
            result = pool.submit(query).result(timeout=3)
            rows, trace = result["rows"], result["trace"]
            assert not trace["semantic"] and trace["paths"]["lexical"] > 0
            assert mid in [row["id"] for row in rows]
            assert not sm.is_model_loaded(embedder)
        finally:
            release.set()
        loading.result(timeout=3)
    assert sm.is_model_loaded(embedder)
    assert sm.SemanticEmbedder.instance() is embedder
    model.eval.assert_called_once()


def test_cold_instance_does_not_probe_hardware(monkeypatch):
    from src.services import semantic_memory as sm
    monkeypatch.setattr(sm.SemanticEmbedder, "_instance", None)
    detect = MagicMock(return_value="cpu")
    monkeypatch.setattr(sm, "_pick_device", detect)
    assert not sm.is_model_loaded()
    detect.assert_not_called()


def test_failed_device_setup_does_not_publish_partial_model(monkeypatch, tmp_path):
    from src.services import semantic_memory as sm
    monkeypatch.setattr(sm, "_pick_device", lambda: "cpu")
    factories = MagicMock()
    first, second = MagicMock(), MagicMock()
    first.to.side_effect = RuntimeError("device")
    factories.AutoModel.from_pretrained.side_effect = [first, second]
    monkeypatch.setitem(sys.modules, "transformers", factories)
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    embedder = sm.SemanticEmbedder(tmp_path)
    with pytest.raises(RuntimeError, match="device"):
        embedder._ensure_loaded()
    assert not sm.is_model_loaded(embedder)
    embedder._ensure_loaded()
    assert sm.is_model_loaded(embedder) and embedder._model is second
    second.eval.assert_called_once()
