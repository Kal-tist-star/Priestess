"""桌面导航和退出的保存边界；不参与外部通道的会话选择。"""
from PyQt6.QtWidgets import QApplication

from .toast import Toast


def allow_history_mutation(host, session_id):
    """目标请求结束前不删记录，防止迟到的输入或回复把历史重新写回。"""
    request = getattr(host, '_reply_request', None)
    task = getattr(request, 'task', None)
    if (request is not None and request.session_id == session_id
            and task is not None and not task.done()):
        Toast.warning(host, '该会话仍在处理，请先停止并等待完成后再删除或清空')
        return False
    return True


def prepare_navigation(host, *, exiting=False):
    request = getattr(host, '_reply_request', None)
    if exiting and request is not None and getattr(request, 'saving', False):
        Toast.warning(host, '输入正在保存，请稍后退出')
        return False
    if not host.chat_view.flush_draft():
        Toast.error(host, '草稿保存失败，请重试后再继续')
        return False
    try:
        host.chat_manager._save_desktop_current()
    except Exception:
        Toast.error(host, '会话保存失败，已保留当前界面')
        return False
    return True


def create_session(host):
    if not prepare_navigation(host):
        return None
    try:
        return host.chat_manager.new_desktop_session()
    except Exception:
        Toast.error(host, '新会话创建或恢复位置保存失败，请重试')
        return None


def switch_persona(host, persona_name):
    # 动画期间输入仍可编辑，所以在真正切换前再收一次草稿。
    if not prepare_navigation(host):
        return None
    try:
        return host.chat_manager.switch_desktop_persona(persona_name)
    except Exception:
        Toast.error(host, '角色切换失败，已保留当前会话')
        return None


def finish_exit(host):
    if not prepare_navigation(host, exiting=True):
        return False
    try:
        if host.chat_manager.current_session:
            host.chat_manager.remember_desktop_session()
    except Exception:
        Toast.error(host, '恢复位置保存失败，暂未退出')
        return False
    try:
        host._flush_homeostasis()
    except Exception:
        pass
    bridge = getattr(host, '_qq_bridge', None)
    if bridge is not None:
        try:
            import asyncio
            asyncio.ensure_future(bridge.stop())
        except Exception:
            pass
        host._qq_bridge = None
    return True


def exit_from_tray(host):
    if finish_exit(host):
        QApplication.quit()
