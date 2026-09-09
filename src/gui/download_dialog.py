"""模型下载窗口 — 暗色背景 + 霓虹边框 + 像素进度条 + 代码字体"""

from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QProgressBar
)
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QFont, QColor, QPainter, QPen, QFontDatabase

from .splash_screen import _try_mono_font


class PixelBlockProgressBar(QProgressBar):
    """像素方块进度条 — 使用 QProgressBar 框架"""

    def __init__(self, parent=None, blocks: int = 20):
        super().__init__(parent)
        self.setTextVisible(False)
        self.setFixedHeight(14)
        self._blocks = blocks
        self._bar_color = QColor("#00e5ff")
        self._bg_color = QColor("#1a1a3e")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        w = self.width()
        h = self.height()
        gap = 2
        block_w = max(6, (w - (self._blocks - 1) * gap) / self._blocks)
        filled = int(self.value() / max(self.maximum(), 1) * self._blocks) if self.maximum() > 0 else 0

        for i in range(self._blocks):
            x = int(i * (block_w + gap))
            color = self._bar_color if i < filled else self._bg_color
            painter.fillRect(x, 1, int(block_w), h - 2, color)
        painter.end()


class DownloadDialog(QDialog):
    """模型下载对话框"""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("模型下载")
        self.setFixedSize(480, 320)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: #161230; border: 2px solid #00e5ff; border-radius: 8px;")
        
        self._cancelled = False
        self._finished = False
        
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        
        # 标题
        self._title = QLabel("> DOWNLOAD MODEL")
        self._title.setFont(_try_mono_font(16))
        self._title.setStyleSheet("color: #00e5ff; border: none; background: transparent;")
        self._title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._title)
        
        # 模型名
        self._model_name = QLabel("Qwen2.5 7B Instruct Q4_K_M")
        self._model_name.setFont(_try_mono_font(11))
        self._model_name.setStyleSheet("color: #8888aa; border: none; background: transparent;")
        self._model_name.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._model_name)
        
        layout.addSpacing(8)
        
        # 进度条
        self._progress = PixelBlockProgressBar(self)
        layout.addWidget(self._progress)
        
        # 速度/大小
        self._info = QLabel("0 MB / 4.7 GB  |  0 MB/s")
        self._info.setFont(_try_mono_font(10))
        self._info.setStyleSheet("color: #6666aa; border: none; background: transparent;")
        self._info.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._info)
        
        # 状态
        self._status = QLabel("连接 ModelScope...")
        self._status.setFont(_try_mono_font(10))
        self._status.setStyleSheet("color: #ff00ff; border: none; background: transparent;")
        self._status.setAlignment(Qt.AlignCenter)
        layout.addWidget(self._status)
        
        layout.addStretch()
        
        # 按钮
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(12)
        
        self._pause_btn = QPushButton("暂停")
        self._pause_btn.setFont(_try_mono_font(10))
        self._pause_btn.setStyleSheet("""
            QPushButton {
                background: #1e1845; color: #00e5ff; border: 1px solid #00e5ff;
                padding: 6px 16px; border-radius: 0;
            }
            QPushButton:hover { background: #281e55; }
        """)
        self._pause_btn.clicked.connect(self._toggle_pause)
        btn_layout.addWidget(self._pause_btn)
        
        self._cancel_btn = QPushButton("取消")
        self._cancel_btn.setFont(_try_mono_font(10))
        self._cancel_btn.setStyleSheet("""
            QPushButton {
                background: #1e1845; color: #ff00ff; border: 1px solid #ff00ff;
                padding: 6px 16px; border-radius: 0;
            }
            QPushButton:hover { background: #281e55; }
        """)
        self._cancel_btn.clicked.connect(self._cancel)
        btn_layout.addWidget(self._cancel_btn)
        
        layout.addLayout(btn_layout)
        
        self._paused = False
    
    def update_progress(self, downloaded: int, total: int, speed_mbps: float, status: str):
        if self._finished:
            return
        self._progress.setMaximum(total)
        self._progress.setValue(downloaded)
        total_str = self._format_size(total)
        dl_str = self._format_size(downloaded)
        self._info.setText(f"{dl_str} / {total_str}  |  {speed_mbps:.1f} MB/s")
        self._status.setText(status)
    
    def _toggle_pause(self):
        self._paused = not self._paused
        if self._paused:
            self._pause_btn.setText("继续")
            self._status.setText("已暂停")
            self._progress.setStyleSheet("QProgressBar::chunk { background: #ff00ff; }")
        else:
            self._pause_btn.setText("暂停")
            self._status.setText("恢复下载...")
            self._progress.setStyleSheet("")
    
    @property
    def is_paused(self):
        return self._paused
    
    def _cancel(self):
        self._cancelled = True
        self._status.setText("已取消")
        self.reject()
    
    @property
    def cancelled(self):
        return self._cancelled
    
    def set_finished(self):
        self._finished = True
        self._title.setText("> DOWNLOAD COMPLETE")
        self._status.setText("下载完成！")
        self._pause_btn.setText("完成")
        self._pause_btn.setEnabled(False)
        self._cancel_btn.setText("关闭")
        self._cancel_btn.clicked.disconnect()
        self._cancel_btn.clicked.connect(self.accept)
    
    def set_error(self, msg: str):
        self._title.setText("> DOWNLOAD ERROR")
        self._title.setStyleSheet("color: #ff0044; border: none; background: transparent;")
        self._status.setText(msg)
        self._status.setStyleSheet("color: #ff0044; border: none; background: transparent;")
        self._pause_btn.setEnabled(False)
        self._cancel_btn.setText("关闭")
    
    @staticmethod
    def _format_size(size_bytes: int) -> str:
        if size_bytes >= 1024**3:
            return f"{size_bytes / 1024**3:.1f} GB"
        return f"{size_bytes / 1024**2:.1f} MB"
