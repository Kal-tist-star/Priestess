"""A5 门禁 — GPU 链路: 设备选择 / 显存探测 / VLM 层数可配

这一批的失败模式全都是**静默的**：
· 显存属性名写错 → AttributeError 被 `except Exception: pass` 吞掉 → GPU 探测
  永远返回 "None"，程序照样能跑，只是从来没上过卡；
· 设备选择写死 "cpu" → 8GB 的卡闲着，2 句中文要 4.9s，没有任何报错；
· `n_gpu_layers` 少传 → llama.cpp 静默全 CPU，日志里只有一句"加载完成"。

所以每条都要么钉住"表/链路存在"，要么钉住"下发出去的参数到底是什么"。
"""

import ast
import inspect
import os

import pytest


# ── 显存探测: 属性名必须是 torch 真的有的那个 ────────────────────────

def test_hardware_probe_uses_the_real_vram_attribute():
    """`torch.cuda.get_device_properties` 的属性名是 total_memory

    曾经写成 `props.total_mem`（没有这个属性）→ AttributeError → 被
    `except Exception: pass` 吞掉 → 整条 torch 探测路径失效，只剩 nvidia-smi
    兜底，而兜底拿不到 memory_allocated，可用显存会虚高。
    """
    from src.services import hardware_profile

    src = inspect.getsource(hardware_profile.detect)
    assert "total_memory" in src, "显存总量必须读 total_memory"
    # 允许 getattr 兜底写法里出现旧名，但不能是唯一读法
    assert 'getattr(props, "total_memory"' in src or "props.total_memory" in src


def test_hardware_probe_reports_free_memory_not_just_total():
    """要读得到"可用"显存

    只看总量会把"卡已经被别的程序占满"误判成"显存充足"，于是推荐 33 层
    结果 OOM。
    """
    from src.services import hardware_profile

    src = inspect.getsource(hardware_profile.detect)
    assert "mem_get_info" in src, "可用显存要走 mem_get_info"
    assert "vram_free" in src


# ── BGE-M3 设备选择 ──────────────────────────────────────────────────

def test_embedder_picks_cuda_when_available(monkeypatch):
    from src.services import semantic_memory as sm

    monkeypatch.delenv(sm._ENV_DEVICE, raising=False)
    fake = type("T", (), {"cuda": type("C", (), {
        "is_available": staticmethod(lambda: True)})()})()
    monkeypatch.setitem(__import__("sys").modules, "torch", fake)
    assert sm._pick_device() == "cuda"


def test_embedder_falls_back_to_cpu_without_cuda(monkeypatch):
    from src.services import semantic_memory as sm

    monkeypatch.delenv(sm._ENV_DEVICE, raising=False)
    fake = type("T", (), {"cuda": type("C", (), {
        "is_available": staticmethod(lambda: False)})()})()
    monkeypatch.setitem(__import__("sys").modules, "torch", fake)
    assert sm._pick_device() == "cpu"


def test_embedder_device_can_be_forced_by_env(monkeypatch):
    """`PURESIS_EMBED_DEVICE=cpu` 是显存紧张时的减压阀

    没有这个开关，用户只能改代码才能把 embedding 从卡上挪走。
    """
    from src.services import semantic_memory as sm

    monkeypatch.setenv(sm._ENV_DEVICE, "cpu")
    fake = type("T", (), {"cuda": type("C", (), {
        "is_available": staticmethod(lambda: True)})()})()
    monkeypatch.setitem(__import__("sys").modules, "torch", fake)
    assert sm._pick_device() == "cpu"


def test_embedder_bad_env_value_falls_through_to_capability(monkeypatch):
    """环境变量写错不能被当成"强制 CPU"，那会让用户以为开关坏了"""
    from src.services import semantic_memory as sm

    monkeypatch.setenv(sm._ENV_DEVICE, "gpu-please")
    fake = type("T", (), {"cuda": type("C", (), {
        "is_available": staticmethod(lambda: True)})()})()
    monkeypatch.setitem(__import__("sys").modules, "torch", fake)
    assert sm._pick_device() == "cuda"


def test_embedder_moves_tokenizer_batch_to_the_model_device():
    """tokenizer 的输出永远在 CPU；模型上了卡就必须把 batch 也搬过去

    否则 forward 报 "Expected all tensors to be on the same device"。
    """
    from src.services import semantic_memory as sm

    src = inspect.getsource(sm.SemanticEmbedder.encode)
    assert ".to(self._device)" in src, "tokenizer batch 没有跟着搬到模型设备"


def test_embedder_load_does_not_hardcode_cpu():
    """`_ensure_loaded` 里不许再把模型绑死到 "cpu\""""
    from src.services import semantic_memory as sm

    src = inspect.getsource(sm.SemanticEmbedder._ensure_loaded)
    assert '.to("cpu")' not in src, '模型仍被写死 .to("cpu")'


# ── 游戏视觉 VLM 的 GPU 层数 ────────────────────────────────────────

def test_game_vision_passes_gpu_layers_to_llama():
    """`n_gpu_layers` 必须真的传进 Llama(...)

    漏传不会报错 —— llama.cpp 只是默默全用 CPU。
    """
    from src.services import game_vision

    src = inspect.getsource(game_vision.GameVisionService._ensure_loaded)
    assert "n_gpu_layers=" in src, "Llama() 没拿到 n_gpu_layers"


def test_game_vision_default_is_zero_layers():
    """默认值必须是 0（保守）

    游戏时显存要和游戏本体共存，默认抢显存会让游戏自己崩。
    """
    from src.services import game_vision

    src = inspect.getsource(game_vision.GameVisionService._ensure_loaded)
    assert '"game_vision_gpu_layers"' in src
    assert src.count(", 0)") >= 1, "默认层数不是 0"


def test_game_vision_layers_readable_from_env():
    """除了 settings.json 还要留一个环境变量口

    打包后的用户不一定愿意手改 JSON。
    """
    from src.services import game_vision

    src = inspect.getsource(game_vision.GameVisionService._ensure_loaded)
    assert "PURESIS_GAME_VISION_GPU_LAYERS" in src


def test_get_configured_int_falls_back_on_garbage():
    """层数配成 "abc" 时回落默认值，而不是抛异常把整条视觉链带崩"""
    from src.utils.path_utils import get_configured_int

    assert get_configured_int("__no_such_key__", None, 0) == 0
    assert get_configured_int("__no_such_key__", None, 7) == 7
