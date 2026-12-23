"""Selectable, light chat renderers: native labels for ordinary chat and
document layout only for unbroken words/URLs and streaming replies."""
import math
import re
from PyQt6.QtCore import Qt,QRect
from PyQt6.QtGui import QFontMetrics,QTextOption
from PyQt6.QtWidgets import QLabel,QTextEdit

class CompactBubble(QLabel):
    def __init__(self,text):
        super().__init__(text)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
    def toPlainText(self):return self.text()
    def heightForWidth(self,width):
        fm=QFontMetrics(self.font())
        rect=fm.boundingRect(QRect(0,0,max(1,width-28),100000),int(Qt.TextFlag.TextWordWrap|Qt.TextFlag.TextExpandTabs),self.text())
        return max(42,rect.height()+24)
    def hasHeightForWidth(self):return True

class DocumentBubble(QTextEdit):
    """Used only when wrapping long unbroken tokens or streaming matters."""
    def __init__(self,text):
        super().__init__()
        self.setReadOnly(True);self.setAcceptRichText(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(0)
        self.setPlainText(text)
    def text(self):return self.toPlainText()
    def setText(self,text):self.setPlainText(text)
    def wheelEvent(self,event):event.ignore()
    def heightForWidth(self,width):
        doc=self.document();doc.setDefaultFont(self.font())
        doc.setTextWidth(max(1,width-28))
        return max(42,math.ceil(doc.size().height())+22)
    def hasHeightForWidth(self):return True

_LONG_NON_CJK=re.compile(r"[^\s\u3000-\u30ff\u3400-\u9fff\uac00-\ud7af\uff00-\uffef]{24,}")
def make_chat_bubble(text,provisional=False):
    if provisional or _LONG_NON_CJK.search(text):
        return DocumentBubble(text)
    return CompactBubble(text)
