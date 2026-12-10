"""In-app source reader with a separate, in-memory browsing profile."""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout


def open_source(parent, url):
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle("阅读原文")
    dialog.resize(900, 680)
    layout = QVBoxLayout(dialog)
    status = QLabel(url.host())
    status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(status)
    try:
        from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PyQt6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        status.setText("当前安装缺少 PyQt6-WebEngine。原文地址：" + url.toString())
        status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    else:
        class ReaderPage(QWebEnginePage):
            def acceptNavigationRequest(self, target, kind, main_frame):
                return target.scheme() in ("https", "http", "about")

        view = QWebEngineView(dialog)
        profile = QWebEngineProfile(view)
        page = ReaderPage(profile, view)
        view.setPage(page)
        view.urlChanged.connect(lambda current: status.setText(current.host()))
        view.loadFinished.connect(lambda ok: None if ok else status.setText("原网页加载失败"))
        layout.addWidget(view)
        if hasattr(parent, "persona"):
            save = QPushButton("将当前页正文保存为角色见闻")
            save.setEnabled(False)
            layout.addWidget(save)
            view.loadStarted.connect(lambda: save.setEnabled(False))
            view.loadFinished.connect(save.setEnabled)
            def save_excerpt():
                original, title = view.url().toString(), view.title()
                def received(body):
                    from .glass_drawer import widget_alive
                    if not widget_alive(view) or view.url().toString() != original:
                        return
                    from ..services.content_intake import save_reading
                    if save_reading(parent.persona, original, title, body):
                        status.setText("已保存正文摘录和来源")
                        parent.refresh()
                    else:
                        status.setText("当前页没有可保存的正文，或保存失败")
                page.toPlainText(received)
            save.clicked.connect(save_excerpt)
        view.load(url)
    dialog.show()
