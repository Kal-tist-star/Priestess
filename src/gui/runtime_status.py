"""当前后端的准备状态；云端状态不取决于本地模型是否已加载。"""


def backend_status(api_client):
    from ..core.api_client import APIProvider
    provider = api_client.config_manager.config.default_provider
    if provider != "local":
        if getattr(api_client, "_clients_pending", False) is True:
            return "loading", f"云端服务：{provider} 正在准备"
        available = api_client.is_available(APIProvider(provider))
        return ("ready", f"云端服务：{provider} 已配置") if available else (
            "error", f"云端服务：{provider} 未配置")
    from ..core.local_llm_queue import LocalLLMQueue
    queue = LocalLLMQueue.get_instance_sync()
    task = getattr(queue, "_model_load_task", None)
    if task is not None:
        if not task.done():
            return "loading", "本地模型：正在准备…"
        if task.cancelled() or task.exception() is not None:
            return "error", "本地模型：准备失败，请检查模型配置"
    if queue is not None and queue.is_loaded():
        return "ready", "本地模型：已就绪"
    return "ready", "本地模型：首次发送时准备"
