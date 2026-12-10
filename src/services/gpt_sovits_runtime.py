"""Desktop lifecycle for an optional, loopback-only GPT-SoVITS worker."""
import json
import os
import socket
import threading
from pathlib import Path
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Qt, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest

from . import gpt_sovits_service as client
from ..utils.logger import get_logger
from ..utils.path_utils import cache_root

logger = get_logger(__name__)


def _local_port(url):
    try:
        endpoint = urlsplit(url)
        if (endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
                and endpoint.path in ("", "/") and not endpoint.query
                and not endpoint.fragment and not endpoint.username):
            return endpoint.port
    except ValueError:
        pass
    return None


def _port_is_free(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False


class GptSovitsRuntime(QObject):
    """Manage only the child we launch; reuse manually started services as-is."""

    device_requested = pyqtSignal(bool)
    _warmup_finished = pyqtSignal(object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._enabled = False
        self._prefer_gpu = True
        self._persona = None
        self._process = None
        self._plan = None
        self._loaded_persona = None
        self._use_gpu = False
        self._ready = False
        self._stopping = False
        self._pending_probe = None
        self._network = QNetworkAccessManager(self)
        self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._poll = QTimer(self, interval=400)
        self._poll.timeout.connect(self._probe)
        self._deadline = QTimer(self, singleShot=True, interval=90000)
        self._deadline.timeout.connect(self._timeout)
        self.device_requested.connect(self._change_device, Qt.ConnectionType.QueuedConnection)
        self._warmup_finished.connect(self._finish_warmup)

    @property
    def owns_process(self):
        return self._process is not None

    @property
    def starting(self):
        return self._process is not None and not self._ready

    def configure(self, enabled, *, use_gpu, persona):
        self._persona = persona
        self._prefer_gpu = use_gpu
        if enabled:
            self._enabled = True
            client._managed_runtime = self
            self.ensure_started()
        else:
            self.close()

    def ensure_started(self, persona=None):
        if persona in client._PERSONA_REFS:
            self._persona = persona
        if self._enabled and self._process is None:
            self._start(self._prefer_gpu)

    def _start(self, use_gpu):
        port = _local_port(client._API_BASE)
        install = Path(client._SOVITS_DIR)
        python = install / "runtime" / "python.exe"
        if not port or not python.is_file() or not (install / "api_v2.py").is_file():
            return
        if not _port_is_free(port):
            return
        persona = self._persona
        if persona not in client._PERSONA_REFS:
            persona = "银狼"
        weights = client._weights_for(persona)
        if not weights:
            persona = "银狼"
            weights = client._weights_for(persona)
        # Only opt into cuda on machines with the NVIDIA driver tool available.
        import shutil
        use_gpu = use_gpu and bool(shutil.which("nvidia-smi"))
        try:
            directory = cache_root() / "gpt_sovits_runtime"
            directory.mkdir(parents=True, exist_ok=True)
            config = directory / f"managed-{os.getpid()}.yaml"
            gpt, sovits = weights
            version = "v2ProPlus" if persona == "大肥鱼" else "v2"
            config.write_text(json.dumps({"custom": {
                "device": "cuda" if use_gpu else "cpu", "is_half": use_gpu,
                "version": version, "t2s_weights_path": gpt, "vits_weights_path": sovits,
                "bert_base_path": "GPT_SoVITS/pretrained_models/chinese-roberta-wwm-ext-large",
                "cnhuhbert_base_path": "GPT_SoVITS/pretrained_models/chinese-hubert-base",
            }}), encoding="utf-8")
        except OSError:
            logger.exception("无法建立 GPT-SoVITS 启动配置")
            return

        proc = QProcess(self)
        proc.setWorkingDirectory(str(install))
        env = QProcessEnvironment.systemEnvironment()
        for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"):
            env.insert(key, "1")
        env.insert("PATH", str(python.parent) + os.pathsep + env.value("PATH"))
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.setStandardOutputFile(str(directory / "managed.log"))
        proc.errorOccurred.connect(lambda _error: self._process_error(proc))
        proc.finished.connect(lambda *_: self._exited(proc))
        self._process, self._plan, self._use_gpu = proc, weights, use_gpu
        self._loaded_persona = persona
        self._ready = False
        client.mark_runtime_changed()
        logger.info("GPT-SoVITS 后台加载：角色=%s 设备=%s", persona, "GPU" if use_gpu else "CPU")
        self._poll.start()
        self._deadline.start()
        proc.start(str(python), ["-B", "-X", "utf8", "api_v2.py", "-a", "127.0.0.1",
                                 "-p", str(port), "-c", str(config)])

    def _probe(self):
        proc = self._process
        if self._pending_probe is not None or proc is None:
            return
        req = QNetworkRequest(QUrl(f"{client._API_BASE.rstrip('/')}/docs"))
        req.setTransferTimeout(750)
        reply = self._network.get(req)
        self._pending_probe = reply

        def complete():
            if self._pending_probe is reply:
                self._pending_probe = None
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            reply.deleteLater()
            if proc is self._process and status == 200 and not self._ready and not self._stopping:
                epoch = client.mark_runtime_changed(self._plan)
                self._poll.stop()
                threading.Thread(target=self._warmup, args=(proc, self._loaded_persona, epoch),
                                 daemon=True).start()

        reply.finished.connect(complete)

    def _warmup(self, proc, persona, epoch):
        path = client.warmup(persona, epoch)
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                logger.warning("GPT-SoVITS 未能清理预热文件")
        try:
            self._warmup_finished.emit(proc, bool(path))
        except RuntimeError:
            pass  # Qt application has already exited.

    def _finish_warmup(self, proc, success):
        if proc is not self._process or self._stopping:
            return
        self._ready = True
        self._deadline.stop()
        if success:
            logger.info("GPT-SoVITS 后台已就绪，已完成首次推理")
        else:
            logger.warning("GPT-SoVITS 服务已启动，首次推理预热失败；可用试听重试")

    def _timeout(self):
        if self._process is not None and not self._ready:
            logger.warning("GPT-SoVITS 启动超时")
            self._process.kill()

    def _process_error(self, proc):
        if proc.state() == QProcess.ProcessState.NotRunning:
            self._exited(proc)

    def _exited(self, proc):
        if proc is not self._process:
            return
        retry_cpu = self._use_gpu and not self._ready and not self._stopping
        restart_for_device = self._stopping
        self._process = None
        self._ready = self._stopping = False
        self._poll.stop()
        self._deadline.stop()
        client.mark_runtime_changed()
        proc.deleteLater()
        if self._enabled and (retry_cpu or restart_for_device):
            self._start(self._prefer_gpu and not retry_cpu)
        elif self._enabled:
            logger.warning("GPT-SoVITS 后台已退出，语音保留回退；试听可重试")

    def _change_device(self, use_gpu):
        self._prefer_gpu = use_gpu
        if self._process is not None and not self._stopping and self._use_gpu != use_gpu:
            self._stopping = True
            self._ready = False
            self._poll.stop()
            self._deadline.stop()
            client.mark_runtime_changed()
            self._process.kill()

    def close(self):
        self._enabled = False
        if client._managed_runtime is self:
            client._managed_runtime = None
        if self._process is not None:
            self._ready = False
            self._stopping = True
            self._poll.stop()
            self._deadline.stop()
            client.mark_runtime_changed()
            self._process.kill()

    def shutdown(self):
        proc = self._process
        self.close()
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            proc.waitForFinished(1000)
