"""通知服务"""

import os
import json
from ..utils.logger import get_logger
logger = get_logger(__name__)
from datetime import datetime
from typing import Dict, Any, Optional, List
from enum import Enum

from PyQt5.QtCore import QObject, pyqtSignal, QTimer
from PyQt5.QtWidgets import QSystemTrayIcon
from PyQt5.QtGui import QIcon


class NotificationType(Enum):
    """通知类型"""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    SUCCESS = "success"
    MESSAGE = "message"


class Notification(QObject):
    """通知"""

    def __init__(self, title: str, message: str, ntype: NotificationType = NotificationType.INFO,
                 data: Dict[str, Any] = None):
        super().__init__()
        self.id = datetime.now().timestamp()
        self.title = title
        self.message = message
        self.type = ntype
        self.data = data or {}
        self.created_at = datetime.now()
        self.read = False

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "title": self.title,
            "message": self.message,
            "type": self.type.value,
            "data": self.data,
            "created_at": self.created_at.isoformat(),
            "read": self.read
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'Notification':
        """从字典创建"""
        notification = cls(
            title=data["title"],
            message=data["message"],
            ntype=NotificationType(data["type"]),
            data=data.get("data", {})
        )
        notification.id = data["id"]
        notification.created_at = datetime.fromisoformat(data["created_at"])
        notification.read = data.get("read", False)
        return notification


class NotificationService(QObject):
    """通知服务"""

    # 信号
    notification_received = pyqtSignal(Notification)
    notification_read = pyqtSignal(float)  # notification id
    notifications_cleared = pyqtSignal()

    def __init__(self, config_manager):
        super().__init__()
        self.config_manager = config_manager
        self.notifications: List[Notification] = []
        self.tray_icon: Optional[QSystemTrayIcon] = None
        from pathlib import Path
        from ..utils.path_utils import project_root
        self.storage_path = str(project_root() / "data" / "notifications.json")

        self.load_notifications()
        self.setup_cleanup_timer()

    def setup_cleanup_timer(self):
        """设置清理定时器"""
        self.cleanup_timer = QTimer()
        self.cleanup_timer.timeout.connect(self.cleanup_old_notifications)
        self.cleanup_timer.start(3600000)  # 每小时清理一次

    def set_tray_icon(self, tray_icon: QSystemTrayIcon):
        """设置系统托盘图标"""
        self.tray_icon = tray_icon

    def load_notifications(self):
        """加载通知"""
        if os.path.exists(self.storage_path):
            try:
                with open(self.storage_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.notifications = [
                        Notification.from_dict(item) for item in data
                    ]
            except Exception as e:
                logger.warning(f"加载通知失败: {e}")
                self.notifications = []

    def save_notifications(self):
        """保存通知"""
        try:
            data = [note.to_dict() for note in self.notifications]
            os.makedirs(os.path.dirname(self.storage_path), exist_ok=True)
            with open(self.storage_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"保存通知失败: {e}")

    def send_notification(self, title: str, message: str,
                         ntype: NotificationType = NotificationType.INFO,
                         data: Dict[str, Any] = None,
                         show_tray: bool = True):
        """发送通知"""
        notification = Notification(title, message, ntype, data)
        self.notifications.append(notification)

        # 限制通知数量
        if len(self.notifications) > 100:
            self.notifications = self.notifications[-100:]

        # 保存到文件
        self.save_notifications()

        # 发送信号
        self.notification_received.emit(notification)

        # 显示系统托盘通知
        if show_tray and self.tray_icon:
            self.show_tray_notification(notification)

        return notification.id

    def show_tray_notification(self, notification: Notification):
        """显示系统托盘通知"""
        if not self.tray_icon:
            return

        # 根据类型设置图标
        icon_type = QSystemTrayIcon.Information
        if notification.type == NotificationType.WARNING:
            icon_type = QSystemTrayIcon.Warning
        elif notification.type == NotificationType.ERROR:
            icon_type = QSystemTrayIcon.Critical
        elif notification.type == NotificationType.SUCCESS:
            icon_type = QSystemTrayIcon.Information

        # 显示通知
        self.tray_icon.showMessage(
            notification.title,
            notification.message,
            icon_type,
            5000  # 显示5秒
        )

    def mark_as_read(self, notification_id: float):
        """标记为已读"""
        for note in self.notifications:
            if note.id == notification_id:
                note.read = True
                self.notification_read.emit(notification_id)
                self.save_notifications()
                break

    def mark_all_as_read(self):
        """标记所有为已读"""
        for note in self.notifications:
            note.read = True
        self.save_notifications()

    def delete_notification(self, notification_id: float) -> bool:
        """删除通知"""
        for i, note in enumerate(self.notifications):
            if note.id == notification_id:
                self.notifications.pop(i)
                self.save_notifications()
                return True
        return False

    def clear_notifications(self):
        """清空所有通知"""
        self.notifications.clear()
        self.save_notifications()
        self.notifications_cleared.emit()

    def get_notifications(self, unread_only: bool = False) -> List[Notification]:
        """获取通知"""
        if unread_only:
            return [note for note in self.notifications if not note.read]
        return self.notifications.copy()

    def get_unread_count(self) -> int:
        """获取未读通知数量"""
        return len([note for note in self.notifications if not note.read])

    def cleanup_old_notifications(self, days: int = 7):
        """清理旧通知"""
        cutoff_date = datetime.now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        cutoff_date = cutoff_date.replace(day=cutoff_date.day - days)

        original_count = len(self.notifications)
        self.notifications = [
            note for note in self.notifications
            if note.created_at >= cutoff_date
        ]

        if len(self.notifications) != original_count:
            self.save_notifications()

    # 预定义通知类型
    def send_api_error(self, provider: str, error: str):
        """发送API错误通知"""
        return self.send_notification(
            title="API错误",
            message=f"{provider} API调用失败: {error}",
            ntype=NotificationType.ERROR,
            data={"provider": provider, "error": error}
        )

    def send_api_success(self, provider: str):
        """发送API成功通知"""
        return self.send_notification(
            title="API连接成功",
            message=f"{provider} API连接测试成功",
            ntype=NotificationType.SUCCESS,
            data={"provider": provider}
        )

    def send_new_message(self, sender: str, preview: str):
        """发送新消息通知"""
        return self.send_notification(
            title=f"新消息来自 {sender}",
            message=preview[:100] + ("..." if len(preview) > 100 else ""),
            ntype=NotificationType.MESSAGE,
            data={"sender": sender, "preview": preview}
        )

    def send_game_mode_changed(self, enabled: bool):
        """发送游戏模式切换通知"""
        mode = "游戏模式" if enabled else "正常模式"
        return self.send_notification(
            title="模式切换",
            message=f"已切换到{mode}",
            ntype=NotificationType.INFO,
            data={"game_mode": enabled}
        )

    def send_persona_changed(self, persona_name: str):
        """发送人设切换通知"""
        return self.send_notification(
            title="人设切换",
            message=f"已切换到人设: {persona_name}",
            ntype=NotificationType.INFO,
            data={"persona": persona_name}
        )

    def send_settings_saved(self):
        """发送设置保存通知"""
        return self.send_notification(
            title="设置已保存",
            message="应用程序设置已成功保存",
            ntype=NotificationType.SUCCESS
        )

    def send_backup_created(self, backup_path: str):
        """发送备份创建通知"""
        return self.send_notification(
            title="备份已创建",
            message=f"数据备份已保存到: {backup_path}",
            ntype=NotificationType.SUCCESS,
            data={"backup_path": backup_path}
        )

    def send_low_token_warning(self, provider: str, remaining: int):
        """发送token不足警告"""
        return self.send_notification(
            title="Token不足警告",
            message=f"{provider} API剩余Token: {remaining}",
            ntype=NotificationType.WARNING,
            data={"provider": provider, "remaining_tokens": remaining}
        )

    def send_connection_lost(self):
        """发送连接丢失通知"""
        return self.send_notification(
            title="网络连接丢失",
            message="检测到网络连接问题，请检查网络设置",
            ntype=NotificationType.WARNING,
            data={"connection": "lost"}
        )

    def send_connection_restored(self):
        """发送连接恢复通知"""
        return self.send_notification(
            title="网络连接恢复",
            message="网络连接已恢复",
            ntype=NotificationType.SUCCESS,
            data={"connection": "restored"}
        )

    def update_tray_icon_badge(self):
        """更新托盘图标徽章（显示未读数量）"""
        if not self.tray_icon:
            return

        unread_count = self.get_unread_count()
        if unread_count > 0:
            # TODO: 实现托盘图标徽章（可能需要自定义图标）
            pass