"""本地模型首次使用时准备；并发请求共用加载任务，GUI 线程不执行加载。"""
import asyncio


async def ensure_local_model(config_manager):
    from ..core.local_llm_queue import LocalLLMQueue
    queue = LocalLLMQueue.get_instance_sync()
    if queue is None:
        queue = await LocalLLMQueue.get_instance()
    task = getattr(queue, "_model_load_task", None)
    if task is not None and not task.done():
        await asyncio.shield(task)
        return queue
    failed = task is not None and (task.cancelled() or task.exception() is not None)
    if queue.is_loaded() and not failed:
        return queue
    if not queue.is_loaded() or failed:
        config = config_manager.config
        settings = {name: getattr(config, "local_" + name, None)
                    for name in ("n_gpu_layers", "n_ctx", "n_threads")}

        def load():
            from ..utils.local_runtime import prepare_local_dlls
            from .model_downloader import ModelDownloader
            model_path = ModelDownloader().get_latest_model_path()
            if not model_path:
                raise RuntimeError("未找到本地模型，请先下载或配置模型")
            prepare_local_dlls()
            from .hardware_profile import detect
            hardware = detect()
            queue.load_model(model_path=model_path, **{
                name: value if value is not None else getattr(hardware, name)
                for name, value in settings.items()})
            queue.warmup()

        task = asyncio.create_task(asyncio.to_thread(load))
        queue._model_load_task = task
        # 所有等待者都被取消后，仍取回后台准备结果，避免未取回异常。
        task.add_done_callback(lambda finished: None if finished.cancelled() else finished.exception())
    await asyncio.shield(task)
    return queue
