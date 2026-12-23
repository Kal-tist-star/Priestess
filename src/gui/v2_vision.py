"""Qt-only attachment preparation and preview. No network or disk persistence."""
from pathlib import Path
import math
from PyQt6.QtCore import QByteArray, QBuffer, QIODevice, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QImage, QImageReader, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton, QFileDialog, QMessageBox
from ..core.v2.vision import (ImagePayload, MAX_SOURCE_BYTES, MAX_IMAGE_BYTES,
                             MAX_SOURCE_SIDE, MAX_SOURCE_PIXELS, MAX_SIDE, MAX_PIXELS)

def _dimensions(w,h):
    if not (1 <= w <= MAX_SOURCE_SIDE and 1 <= h <= MAX_SOURCE_SIDE and w*h <= MAX_SOURCE_PIXELS):
        raise ValueError("图片尺寸过大，最长边 8192 像素、最多 2400 万像素")
    ratio = min(1, MAX_SIDE/max(w,h), math.sqrt(MAX_PIXELS/(w*h)))
    return max(1,int(w*ratio)), max(1,int(h*ratio))

def _encode(image, fmt, quality=-1):
    arr = QByteArray()
    buf = QBuffer(arr)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buf, fmt, quality):
        raise ValueError("无法处理这张图片")
    buf.close()
    return bytes(arr)

def prepare_image(image):
    if not isinstance(image,QImage) or image.isNull():
        raise ValueError("图片无效")
    wid,hei = _dimensions(image.width(), image.height())
    if (wid,hei)!=(image.width(),image.height()):
        image=image.scaled(wid,hei,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
    # Draw onto a completely fresh image, removing EXIF, comments, original
    # location/path, color metadata text, etc. Alpha is kept for PNG.
    clean = QImage(image.width(),image.height(),QImage.Format.Format_ARGB32)
    clean.fill(Qt.GlobalColor.transparent)
    painter=QPainter(clean)
    painter.drawImage(0,0,image)
    painter.end()
    data=_encode(clean,"PNG")
    mime="image/png"
    if len(data)>MAX_IMAGE_BYTES:
        rgb=QImage(clean.width(),clean.height(),QImage.Format.Format_RGB32)
        rgb.fill(Qt.GlobalColor.white)
        painter=QPainter(rgb);painter.drawImage(0,0,clean);painter.end()
        data=_encode(rgb,"JPEG",90)
        mime="image/jpeg"
    return ImagePayload(data,mime,clean.width(),clean.height())

def load_image(path):
    p=Path(path)
    if not p.is_file() or p.stat().st_size>MAX_SOURCE_BYTES:
        raise ValueError("只能选择不超过 12 MB 的本地图片")
    reader=QImageReader(str(p))
    reader.setAutoTransform(True)
    # Detect data content, not file suffix. Restrict to static raster formats.
    reader.setDecideFormatFromContent(True)
    if bytes(reader.format()).lower() not in (b"png",b"jpeg",b"jpg",b"webp"):
        raise ValueError("支持静态 PNG、JPEG、WebP 图片")
    size=reader.size()
    wid,hei=_dimensions(size.width(),size.height())
    if reader.supportsAnimation() and reader.imageCount()!=1:
        raise ValueError("暂不支持动态图，请截取一张静态图片")
    reader.setScaledSize(QSize(wid,hei))
    image=reader.read()
    if image.isNull():
        raise ValueError("图片无法读取或解码")
    return prepare_image(image)

def is_attachment_mime(mime):
    return bool(mime and (mime.hasImage() or (mime.hasUrls() and any(u.isLocalFile() for u in mime.urls()))))

def load_mime_image(mime):
    if mime is None:
        raise ValueError("没有图片")
    if mime.hasImage():
        image=mime.imageData()
        if isinstance(image,QPixmap):
            image=image.toImage()
        return prepare_image(image)
    if mime.hasUrls():
        urls=mime.urls()
        if len(urls)!=1 or not urls[0].isLocalFile():
            raise ValueError("一次仅支持一张本地图片，不读取网络链接")
        return load_image(urls[0].toLocalFile())
    raise ValueError("此内容不是图片")

class AttachmentPanel(QWidget):
    """Visible pending thumbnail and clear button; state is memory-only."""
    changed=pyqtSignal()
    def __init__(self,parent=None):
        super().__init__(parent)
        self.payload=None
        self.setObjectName("visionAttachment")
        row=QHBoxLayout(self);row.setContentsMargins(3,3,3,3);row.setSpacing(7)
        self.thumb=QLabel();self.thumb.setFixedSize(55,40)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.desc=QLabel();self.desc.setWordWrap(True)
        self.clear_btn=QPushButton("移除");self.clear_btn.setAutoDefault(False)
        self.clear_btn.clicked.connect(self.clear)
        row.addWidget(self.thumb);row.addWidget(self.desc,1);row.addWidget(self.clear_btn)
        self.hide()
    def set_payload(self,payload):
        if not isinstance(payload,ImagePayload):
            raise ValueError("图片无效")
        self.payload=payload
        pix=QPixmap();pix.loadFromData(payload.data)
        self.thumb.setPixmap(pix.scaled(55,40,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.desc.setText(f"待发送图片 · {payload.width}×{payload.height} · {len(payload.data)//1024+1} KB")
        self.show()
        self.changed.emit()
    def choose(self):
        path,_=QFileDialog.getOpenFileName(self,"选择一张图片","","图片 (*.png *.jpg *.jpeg *.webp)")
        if path:
            try:self.set_payload(load_image(path))
            except (OSError,ValueError) as e:QMessageBox.information(self,"无法添加图片",str(e))
    def accept_mime(self,mime):
        try:self.set_payload(load_mime_image(mime))
        except (OSError,ValueError) as e:QMessageBox.information(self,"无法添加图片",str(e))
    def clear(self):
        if self.payload is not None:
            self.payload=None;self.thumb.clear();self.desc.clear();self.hide();self.changed.emit()
    def take(self):
        payload=self.payload
        self.clear()
        return payload
