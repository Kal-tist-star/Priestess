"""
门禁：cleanup_old_notifications 月初/跨年不抛 ValueError。

修复前：cutoff_date.replace(day=day-7) 在月份前 7 天内触发 ValueError。
"""
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

import pytest

from src.services.notification_service import NotificationService, Notification


def _make_service() -> NotificationService:
    """构造一个不依赖 Qt 的 NotificationService 实例。"""
    svc = NotificationService.__new__(NotificationService)
    svc.notifications = []
    svc.save_notifications = MagicMock()
    return svc


def _fake_now(dt: datetime):
    """patch datetime.now() 返回指定时间。"""
    return patch("src.services.notification_service.datetime",
                 wraps=datetime,
                 now=MagicMock(return_value=dt))


@pytest.mark.parametrize("now_dt", [
    datetime(2026, 1, 1),    # 元旦 — 减7天跨年
    datetime(2026, 3, 3),    # 月份前3天
    datetime(2026, 11, 6),   # 月份前6天
    datetime(2026, 12, 31),  # 年底
])
def test_cleanup_does_not_raise_on_month_boundary(now_dt):
    """月初/跨年时调用 cleanup_old_notifications 不抛 ValueError。"""
    svc = _make_service()
    with _fake_now(now_dt):
        svc.cleanup_old_notifications(days=7)  # 不应抛异常


def test_cleanup_removes_old_and_keeps_recent():
    """旧通知被删，新通知保留。"""
    now = datetime(2026, 6, 15, 12, 0, 0)
    svc = _make_service()

    old = MagicMock(spec=Notification)
    old.created_at = now - timedelta(days=10)
    recent = MagicMock(spec=Notification)
    recent.created_at = now - timedelta(days=2)

    svc.notifications = [old, recent]

    with _fake_now(now):
        svc.cleanup_old_notifications(days=7)

    assert svc.notifications == [recent]
    svc.save_notifications.assert_called_once()


def test_cleanup_no_save_when_nothing_removed():
    """没有通知被删除时不触发 save_notifications。"""
    now = datetime(2026, 6, 15, 12, 0, 0)
    svc = _make_service()

    recent = MagicMock(spec=Notification)
    recent.created_at = now - timedelta(days=1)
    svc.notifications = [recent]

    with _fake_now(now):
        svc.cleanup_old_notifications(days=7)

    svc.save_notifications.assert_not_called()
