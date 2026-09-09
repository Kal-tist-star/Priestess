import asyncio

from src.services.realtime_info import RealtimeInfoService


def test_update_all_no_type_error(monkeypatch):
    svc = RealtimeInfoService()

    async def _noop_async(self):
        return None

    monkeypatch.setattr(RealtimeInfoService, "_update_weather", _noop_async)
    monkeypatch.setattr(RealtimeInfoService, "_update_memes", _noop_async)
    monkeypatch.setattr(RealtimeInfoService, "_save_cache", lambda self: None)

    # 修复前：_update_holidays 是同步方法被塞进 gather，抛 TypeError
    asyncio.run(svc.update_all())
