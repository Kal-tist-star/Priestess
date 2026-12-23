"""Native Qt v2 candidate. Three columns, independent roles, durable core, no legacy data access."""
from __future__ import annotations
import json, math, re, threading, shutil, uuid, time, random
from pathlib import Path
from datetime import datetime
from dataclasses import asdict, replace
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QPoint, QPointF, QRectF, QSize, QEvent
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPixmap, QPainter, QPen, QIcon, QLinearGradient, QRadialGradient, QPainterPath, QBrush
from PyQt6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,
    QFormLayout,QLabel,QPushButton,QListWidget,QListWidgetItem,QLineEdit,QPlainTextEdit,QTextEdit,
    QScrollArea,QSplitter,QDialog,QDialogButtonBox,QSpinBox,QCheckBox,QMessageBox,
    QFileDialog,QInputDialog,QGraphicsView,QGraphicsScene,QGraphicsEllipseItem,QGraphicsSimpleTextItem,
    QFrame,QSystemTrayIcon,QMenu,QSizePolicy,QTabWidget,QComboBox,QSlider)
from ..core.v2.domain import CharacterCard,Scope
from ..core.v2.runtime import CompanionService
from ..core.v2.speech_profiles import GENERAL, INTERNET_TSUNDERE
from ..core.v2.provider import ModelConfig,OpenAICompatible,Cancelled,ProviderError
from ..core.v2 import validator
from .v2_pet import PetWidget
from .v2_bubble import make_chat_bubble
from .v2_vision import AttachmentPanel,is_attachment_mime
from ..core.v2.vision import supports_vision,image_message_text
from .v2_galaxy import GalaxyCanvas,KIND_LABEL,STATUS_LABEL,group_kind,memory_group
from ..core.v2.event_followups import projection as followup_projection, cancel as cancel_memory_followup, reconcile_all as reconcile_followups
DARK={"bg":"#15131f","panel":"#1c1929","sub":"#272238","text":"#f2eef9","muted":"#aaa3bc","line":"#373149","accent":"#c3adfc","accentbg":"#43365f","chat":"#242133","green":"#9bdac5","hero1":"#302747","hero2":"#201c30","soft":"#8270a8"}
LIGHT={"bg":"#f3eff9","panel":"#fdfbff","sub":"#ede7f7","text":"#30263f","muted":"#6d637d","line":"#e1d8ee","accent":"#70529f","accentbg":"#e8def6","chat":"#fffdfd","green":"#367f66","hero1":"#e8dff9","hero2":"#faf5ff","soft":"#ae9bcf"}
ROLE=Qt.ItemDataRole.UserRole
PLAIN=Qt.TextFormat.PlainText
def label(t="",size=None,bold=False):
    w=QLabel(t);w.setTextFormat(PLAIN);w.setWordWrap(True)
    if size or bold:
        f=w.font()
        if size:f.setPointSize(size)
        f.setBold(bold);w.setFont(f)
        w.setStyleSheet("font-size:"+str(int((size or 11)*1.26))+"px; font-weight:"+("700" if bold else "400")+";")
    return w
def button(t,handler=None):
    b=QPushButton(t)
    if handler:b.clicked.connect(handler)
    return b
def note(parent,title,message):QMessageBox.information(parent,title,message)
def confirm(parent,title,message):return QMessageBox.question(parent,title,message,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
def dialog_buttons(d,l):
    b=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);b.button(QDialogButtonBox.StandardButton.Ok).setText("保存");b.button(QDialogButtonBox.StandardButton.Cancel).setText("取消");b.accepted.connect(d.accept);b.rejected.connect(d.reject);l.addWidget(b)

def stepped_control(spin, name):
    """Explicit real buttons, independent of native QSS sub-control hit rectangles."""
    spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    spin.setAccessibleName(name)
    spin.setKeyboardTracking(False)
    box=QWidget();row=QHBoxLayout(box);row.setContentsMargins(0,0,0,0);row.setSpacing(5)
    minus=button("−",spin.stepDown);plus=button("＋",spin.stepUp)
    spin.minus_button=minus;spin.plus_button=plus
    for b,title in ((minus,"减少"),(plus,"增加")):
        b.setAutoDefault(False);b.setMinimumSize(38,34);b.setAccessibleName(title+name)
        b.setAutoRepeat(True);b.setAutoRepeatDelay(400);b.setAutoRepeatInterval(100)
    def sync(*_):
        minus.setEnabled(spin.value()>spin.minimum());plus.setEnabled(spin.value()<spin.maximum())
    spin.valueChanged.connect(sync);sync()
    row.addWidget(spin,1);row.addWidget(minus);row.addWidget(plus)
    return box

def conversational_pause(text, rng=random):
    """Small cancellable pacing before generation; never block Qt or increase API calls."""
    from ..core.v2.appraisal import assess
    from ..core.v2.domain import Message
    a=assess(Message("user",text,"pace"))
    if a.mode in {"support","answer","comfort","space"}:return 0
    if len(text)<=5:return rng.uniform(.65,1.55)
    return rng.uniform(.95,2.3)

class _InputHint:
    """Keep Qt's placeholder out of editable focus and IME preedit entirely.

    Windows IMEs may paint a composing run before committed text exists.
    Hiding at focus entry avoids that race, and the hint remains accessible
    and returns on blur. Read-only displays retain their hints.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self._hint="";self._preedit=False;self._editing=False
    def _refresh_hint(self):
        super().setPlaceholderText("" if not self.isReadOnly() and (self._editing or self._preedit) else self._hint)
    def setPlaceholderText(self,text):
        self._hint=text
        if text:
            self.setAccessibleDescription(text)
            if not self.toolTip():self.setToolTip(text)
        self._refresh_hint()
    def focusInEvent(self,e):
        self._editing=True;self._refresh_hint();super().focusInEvent(e)
    def inputMethodEvent(self,e):
        self._preedit=bool(e.preeditString())
        self._refresh_hint()
        super().inputMethodEvent(e)
    def focusOutEvent(self,e):
        super().focusOutEvent(e)
        if e.reason()!=Qt.FocusReason.PopupFocusReason:
            self._editing=False;self._preedit=False;self._refresh_hint()

class HintLineEdit(_InputHint,QLineEdit):
    pass

class HintPlainTextEdit(_InputHint,QPlainTextEdit):
    pass

class HintTextEdit(_InputHint,QTextEdit):
    pass

class Composer(HintPlainTextEdit):
    submit=pyqtSignal();composing=pyqtSignal();image_mime=pyqtSignal(object)
    def canInsertFromMimeData(self,source):
        return is_attachment_mime(source) or super().canInsertFromMimeData(source)
    def insertFromMimeData(self,source):
        if is_attachment_mime(source):self.image_mime.emit(source)
        else:super().insertFromMimeData(source)
    def dragEnterEvent(self,e):
        if is_attachment_mime(e.mimeData()):e.acceptProposedAction()
        else:super().dragEnterEvent(e)
    def dragMoveEvent(self,e):
        if is_attachment_mime(e.mimeData()):e.acceptProposedAction()
        else:super().dragMoveEvent(e)
    def dropEvent(self,e):
        if is_attachment_mime(e.mimeData()):
            self.image_mime.emit(e.mimeData());e.acceptProposedAction()
        else:super().dropEvent(e)
    def inputMethodEvent(self,e):
        super().inputMethodEvent(e)
        if self._preedit:self.composing.emit()
    def keyPressEvent(self,e):
        if self._preedit:
            super().keyPressEvent(e);return
        if e.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submit.emit();e.accept();return
        super().keyPressEvent(e)

class ProviderWorker(QThread):
    preview=pyqtSignal(str);result=pyqtSignal(object);error=pyqtSignal(str);cancelled=pyqtSignal()
    def __init__(self,service,scope,tid,current,config,demo,pace=True,attachment=None):
        super().__init__();self.service=service;self.scope=scope;self.tid=tid;self.current=current;self.config=config;self.demo=demo
        self.flag=threading.Event();self._parts=[];self.pace=pace;self.attachment=attachment;self.was_image=attachment is not None
    def stop(self):self.flag.set()
    def run(self):
        def delta(t):
            self._parts.append(t)
            raw="".join(self._parts)
            # Provisional display: suppress internal tags even across chunk boundaries.
            text=validator._INTERNAL.sub("",raw)
            text=re.sub(r"\[(?:情绪|emotion|sticker|表情|搜索|工具|tool|pet_emotion)?[^\]]*$","",text)
            self.preview.emit(text)
        if self.pace and not self.demo:self.flag.wait(conversational_pause(self.current.text))
        try:
            extra={"attachment":self.attachment} if self.attachment is not None else {}
            self.result.emit(self.service.respond(self.scope,self.tid,self.current,config=self.config,cancel=self.flag,on_preview=delta,demo=self.demo,**extra))
        except Cancelled:self.cancelled.emit()
        except (ProviderError,ValueError) as e:self.error.emit(str(e))
        except Exception:self.error.emit("本轮未完成，聊天记录未写入模型假回复。请检查本地数据库或模型设置。")
        finally:self.attachment=None

class ProactiveWorker(QThread):
    notice=pyqtSignal(object,str)
    def __init__(self,service,scopes,config,typing):
        super().__init__();self.service=service;self.scopes=scopes;self.config=config;self.typing=typing;self.flag=threading.Event()
    def stop(self):self.flag.set()
    def run(self):
        for scope in self.scopes:
            if self.flag.is_set():return
            try:
                text=self.service.proactive_tick(scope,user_typing=self.typing,config=self.config,cancel=self.flag)
                if text:self.notice.emit(scope,text)
            except Exception:continue

class LifeWorker(QThread):
    result=pyqtSignal(object)
    def __init__(self,life,scope,allow_network,reflection=None,config=None):
        super().__init__();self.life=life;self.scope=scope;self.allow_network=allow_network;self.reflection=reflection;self.config=config;self.flag=threading.Event()
    def stop(self):self.flag.set()
    def run(self):
        try:
            entry=self.life.run_one(self.scope,allow_network=self.allow_network,cancel=self.flag)
            reflection=self.reflection.run_one(self.scope,self.config,cancel=self.flag) if self.reflection and self.config and not self.flag.is_set() else None
            self.result.emit(entry or reflection)
        except Exception:self.result.emit(None)

class LifeDialog(QDialog):
    """Scoped, explicit controls: no network until opt-in, no model cost."""
    def __init__(self,parent,scope):
        super().__init__(parent);self.parent_window=parent;self.scope=scope;self.life=parent.service.life;self.reflection=parent.service.reflection
        self.setWindowTitle("角色探索与日记");self.resize(780,680)
        l=QVBoxLayout(self)
        l.addWidget(label("她的探索日志",18,True))
        l.addWidget(muted_label("记录程序实际选取的本地思考卡或读取的公开标题，不是现实经历。每 3 小时最多 1 次、全应用每天最多 2 次；勿扰期间暂停。",10))
        enabled,online=self.life.settings(scope)
        self.enabled=QCheckBox("允许此角色自主探索");self.enabled.setChecked(enabled);l.addWidget(self.enabled)
        self.online=QCheckBox("允许读取 NASA/JPL 公开内容（RSS 每日 1 次；反思正文最多 2 次）");self.online.setChecked(online);l.addWidget(self.online)
        l.addWidget(muted_label("公开阅读只访问固定站点，不上传聊天/记忆/模型密钥。若另行授权反思，可读取有限正文并交给当前模型。离线演示时不联网。开启主动陪伴才会分享。",10))
        self.online.setEnabled(enabled);self.enabled.toggled.connect(self.online.setEnabled)
        reflected=self.reflection.settings(scope)
        self.reflect=QCheckBox("允许后台 DeepSeek/已配置模型自主思考（额外 API 消耗）");self.reflect.setChecked(reflected["enabled"]);l.addWidget(self.reflect)
        self.reflect.setEnabled(enabled);self.enabled.toggled.connect(self.reflect.setEnabled)
        budgetrow=QHBoxLayout();budgetrow.addWidget(label("全应用反思日预算",10));self.budget=QSpinBox();self.budget.setRange(0,10);self.budget.setValue(reflected["limit"]);budgetrow.addWidget(stepped_control(self.budget,"反思日预算"))
        self.usage=muted_label("",10);budgetrow.addWidget(self.usage,1);l.addLayout(budgetrow)
        l.addWidget(muted_label("默认 3 次，最高 10 次；每次最多 350 输出 token，间隔至少 45 分钟。失败/中断也计入额度。只发送探索资料、角色风格档位和旧模拟观点；不发送私聊。",10))
        bar=QHBoxLayout();self.save_btn=button("保存探索设置",self.save);self.run_btn=button("探索 / 思考一次",self.run_once)
        bar.addWidget(self.save_btn);bar.addWidget(self.run_btn);l.addLayout(bar)
        self.status=muted_label("",10);l.addWidget(self.status)
        self.profile=muted_label("",10);l.addWidget(self.profile)
        self.items=QListWidget();l.addWidget(self.items,1)
        self.detail=HintPlainTextEdit();self.detail.setReadOnly(True);self.detail.setMaximumHeight(190);l.addWidget(self.detail)
        row=QHBoxLayout();row.addWidget(button("多探索此主题",lambda:self.adjust(1)));row.addWidget(button("少探索此主题",lambda:self.adjust(-1)));row.addWidget(button("删除观点",self.hide_reflection));row.addWidget(button("删除此记录",self.hide_entry));row.addWidget(button("关闭",self.accept));l.addLayout(row)
        self.items.currentItemChanged.connect(self.show_detail)
        self._signature=None;self._running=False;self.refresh()
        self.refresh_timer=QTimer(self);self.refresh_timer.setInterval(1000);self.refresh_timer.timeout.connect(self.refresh);self.refresh_timer.start()
        self.finished.connect(lambda _:self.refresh_timer.stop())
    def save(self):
        was_enabled,was_online=self.life.settings(self.scope)
        enabled=self.enabled.isChecked();online=enabled and self.online.isChecked()
        if online and not was_online and not confirm(self,"公开阅读授权","只访问 NASA/JPL 的固定公开 RSS 地址，可能消耗少量网络流量，源站可见网络访问地址。不上传聊天、记忆或 API 密钥。离线演示保持不联网。是否开启？"):
            self.online.setChecked(False);return False
        reflect=enabled and self.reflect.isChecked()
        config=self.parent_window.config if not self.parent_window.demo else None
        if reflect and config is None:
            self.status.setText("请先启用并授权真实模型，再开启后台思考。");return False
        if reflect and not self.reflection.matches(self.scope,config) and not confirm(self,"后台思考授权","后台会向当前已授权模型发送本地探索卡/公开标题或有限正文、角色风格档位和之前模拟观点，可能消耗 API 额度。不发送私聊或用户记忆。是否允许？"):
            self.reflect.setChecked(False);return False
        self.life.configure(self.scope,enabled,online)
        self.reflection.configure(self.scope,reflect,self.budget.value(),config=config)
        self.status.setText("已保存探索与反思设置。")
        if (not enabled or not reflect or self.budget.value()==0 or (was_online and not online)) and self.parent_window.life_worker and self.parent_window.life_worker.scope==self.scope:self.parent_window.life_worker.stop()
        return True
    def run_once(self):
        if not self.save() or not self.enabled.isChecked():self.status.setText("请先允许此角色自主探索。");return
        if self.parent_window.start_life(self.scope,manual=True):
            self.status.setText("正在探索；如果达到频率限制，将不生成新记录。")
        else:self.status.setText("正在进行其他活动，请稍后再试。")
    def refresh(self):
        records=self.life.entries(self.scope)
        budget=self.reflection.settings(self.scope)
        self.usage.setText(f"今日占用 {budget['reserved']}/{budget['limit']} · 请求 {budget['sent']} · 完成 {budget['completed']} · 未完成 {budget['failed']}")
        profile=self.life.profile(self.scope);sig=(tuple((r["id"],r.get("reflection_view")) for r in records),tuple((p["topic"],p["count"],p["weight"]) for p in profile))
        running=self.parent_window.life_worker is not None
        self.run_btn.setEnabled(not running)
        if self._running and not running:
            self.status.setText("探索完成，已更新日志。" if sig!=self._signature else "没有新增记录（可能处于勿扰、频率限制或无新材料）。")
        self._running=running
        if sig==self._signature:return
        self._signature=sig
        current=self.items.currentItem();selected=current.data(ROLE) if current else None
        self.items.clear()
        for r in records:
            kind="公开标题" if r["kind"]=="feed" else "本地思考卡"
            if r.get("reflection_view"):kind+=" · 有日记"
            it=QListWidgetItem(f"{r['created_at'][:16].replace('T',' ')}  ·  {kind}  ·  {r['title']}")
            it.setData(ROLE,r["id"]);self.items.addItem(it)
            if selected==r["id"]:self.items.setCurrentItem(it)
        if self.items.count() and self.items.currentItem() is None:self.items.setCurrentRow(0)
        self.profile.setText("近期探索："+(" / ".join(f"{p['topic']} {p['count']}次({p['weight']:+d})" for p in profile if p["count"] or p["weight"]) or "尚无记录"))
    def selected(self):
        item=self.items.currentItem()
        if not item:return None
        return next((r for r in self.life.entries(self.scope) if r["id"]==item.data(ROLE)),None)
    def show_detail(self,*_):
        r=self.selected()
        from ..core.v2.reflection import reflection_suffix
        self.detail.setPlainText(r["note"]+("\n来源："+r["source_url"] if r["source_url"] else "\n来源：普瑞赛斯随附原创本地思考卡")+reflection_suffix(r)+("\n已读取正文片段（来源资料，非角色观点）：\n"+r["reflection_excerpt"] if r.get("reflection_excerpt") else "") if r else "")
    def adjust(self,delta):
        r=self.selected()
        if r:self.life.adjust(self.scope,r["topic"],delta);self.refresh()
    def hide_reflection(self):
        r=self.selected()
        if r and r.get("reflection_view") and confirm(self,"删除模拟观点","保留原探索材料，删除生成日记与关联伙伴消息，不自动重新生成。是否继续？"):
            self.reflection.hide(self.scope,r["id"]);self.refresh();self.parent_window.refresh_all()
    def hide_entry(self):
        r=self.selected()
        if r and confirm(self,"删除探索记录","将删除此日志的标题、内容与衍生伙伴消息，并阻止重复分享；你自己的消息保持不变。是否删除？"):
            self.life.hide(self.scope,r["id"]);self.refresh();self.parent_window.refresh_all()

class ConnectionTestWorker(QThread):
    result=pyqtSignal(str)
    def __init__(self,config):
        super().__init__();self.config=config;self.flag=threading.Event()
    def stop(self):self.flag.set()
    def run(self):
        started=time.monotonic()
        try:
            # Test actual streaming text transport without invoking the companion, DB or history.
            reply=OpenAICompatible(self.config).complete(
                [{"role":"user","content":"回复 OK。"}],
                "这是独立的连接测试，只需简短回复。",
                cancel=self.flag,timeout=10,max_wait=20)
            validator.validate(reply)
            outcome=f"连接成功 · {time.monotonic()-started:.1f} 秒 · 已收到文本回复"
        except Cancelled:outcome="测试已停止。"
        except (ProviderError,validator.InvalidReply) as e:outcome="连接失败："+str(e)
        except Exception:outcome="连接失败：未能完成测试，请检查模型设置。"
        self.result.emit(outcome)

def muted_label(text="",size=10):
    w=label(text,size);w.setProperty("tone","muted");return w

def card_frame(name="card"):
    frame=QFrame();frame.setObjectName(name);return frame

class PortraitCard(QLabel):
    """A small, inexpensive native portrait scene, using the user's existing pet art."""
    def __init__(self,colors):
        super().__init__();self.colors=colors;self.setFixedHeight(158)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setAccessibleName("角色肖像")
    def set_colors(self,colors):
        self.colors=colors;self.update()
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect=QRectF(self.rect()).adjusted(.6,.6,-.6,-.6);path=QPainterPath();path.addRoundedRect(rect,16,16);p.setClipPath(path)
        c=self.colors;grad=QLinearGradient(rect.topLeft(),rect.bottomRight());grad.setColorAt(0,QColor(c["hero1"]));grad.setColorAt(1,QColor(c["hero2"]));p.fillRect(rect,QBrush(grad))
        cx=rect.center().x();cy=rect.center().y()+4
        aura=QRadialGradient(QPointF(cx,cy),84);glow=QColor(c["accent"]);glow.setAlpha(50);clear=QColor(glow);clear.setAlpha(0)
        aura.setColorAt(0,glow);aura.setColorAt(1,clear);p.fillRect(rect,QBrush(aura))
        line=QColor(c["soft"]);line.setAlpha(92);pen=QPen(line);pen.setWidthF(.8);p.setPen(pen);p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx,cy),67,67);p.drawEllipse(QPointF(cx,cy),74,74)
        for x,y,r in ((.12,.22,2),(.23,.73,1.2),(.83,.28,2),(.76,.85,1.2),(.38,.12,1),(.92,.62,1.4)):
            xx=rect.left()+rect.width()*x;yy=rect.top()+rect.height()*y
            star=QColor(c["accent"]);star.setAlpha(155);p.setPen(QPen(star,1.1));p.drawLine(QPointF(xx-r*2,yy),QPointF(xx+r*2,yy));p.drawLine(QPointF(xx,yy-r*2),QPointF(xx,yy+r*2))
        pix=self.pixmap()
        if pix is not None and not pix.isNull():
            scaled=pix.scaled(int(min(rect.width()-18,162)),int(rect.height()-13),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(QPointF(cx-scaled.width()/2,cy-scaled.height()/2),scaled)
        else:
            p.setPen(QColor(c["text"]));p.setFont(QFont("Noto Sans CJK SC",15,QFont.Weight.DemiBold));p.drawText(rect,Qt.AlignmentFlag.AlignCenter,self.text() or "◆")
        p.setClipping(False);p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QPen(QColor(c["line"]),1));p.drawPath(path)

class MemoryGraph(QGraphicsView):
    picked=pyqtSignal(str)
    def __init__(self,colors):
        super().__init__();self.colors=colors;self.setMinimumHeight(160);self.setMaximumHeight(176)
        self.setObjectName("constellation");self.setFrameShape(QFrame.Shape.NoFrame)
        self.setScene(QGraphicsScene(self));self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setToolTip("实心：已确认 / 虚线环：未核实 / 灰色：被替代。点击节点查看详情。")
    def redraw(self,g,colors):
        self.colors=colors;s=self.scene();s.clear();s.setSceneRect(0,0,320,190)
        cosmic=QLinearGradient(0,0,320,190);cosmic.setColorAt(0,QColor("#0a1530"));cosmic.setColorAt(.55,QColor("#10152a"));cosmic.setColorAt(1,QColor("#231735"));s.setBackgroundBrush(QBrush(cosmic))
        colors={**colors,"text":"#dbe7ff","muted":"#a5b4d2","soft":"#7898d6","hero2":"#10182f","accent":"#c3b5ff","accentbg":"#273c70","green":"#9cebd5"}
        nodes=g.get("nodes",[])[1:];visible=nodes[:10];cx,cy=160,93
        muted=QColor(colors["soft"]);muted.setAlpha(80)
        for i in range(22):
            # Deterministic tiny stars are decorative, never data nodes.
            x=12+(i*79+23)%296;y=10+(i*43+17)%164
            s.addEllipse(x,y,1.8,1.8,QPen(Qt.PenStyle.NoPen),muted)
        orbit=QColor(colors["soft"]);orbit.setAlpha(60)
        s.addEllipse(cx-107,cy-62,214,124,QPen(orbit,.7),QBrush(Qt.BrushStyle.NoBrush))
        for i,n in enumerate(visible):
            a=-math.pi/2+i*2*math.pi/max(len(visible),1);x=cx+104*math.cos(a);y=cy+57*math.sin(a)
            tint=QColor(colors["green"] if n["status"]=="confirmed" else colors["muted"] if n["status"]=="superseded" else colors["accent"])
            line=QColor(tint);line.setAlpha(105);pen=QPen(line);pen.setWidthF(1);s.addLine(cx,cy,x,y,pen)
            pen=QPen(tint,1.7)
            if n["status"]=="unverified":pen.setStyle(Qt.PenStyle.DashLine)
            dot=s.addEllipse(x-6,y-6,12,12,pen,QColor(colors["hero2"]) if n["status"]=="unverified" else tint)
            dot.setData(0,n["id"].split(":",1)[-1]);dot.setToolTip(n["label"]+" · "+{"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}.get(n["status"],n["status"]))
            if len(visible)<=7:
                text=n["label"].replace("我喜欢","").replace("记住：","")
                t=s.addSimpleText(text[:7]+("…" if len(text)>7 else ""),QFont("Noto Sans CJK SC",8));t.setBrush(QColor(colors["text"]))
                t.setPos(max(3,min(317-t.boundingRect().width(),x-t.boundingRect().width()/2)),y+8 if y>=cy else y-t.boundingRect().height()-8);t.setData(0,dot.data(0))
        halo=QColor(colors["accent"]);halo.setAlpha(32)
        s.addEllipse(cx-24,cy-24,48,48,QPen(Qt.PenStyle.NoPen),halo)
        s.addEllipse(cx-16,cy-16,32,32,QPen(QColor(colors["accent"]),1),QColor(colors["accentbg"]))
        t=s.addSimpleText("◆",QFont("Noto Sans CJK SC",15));t.setBrush(QColor(colors["accent"]));t.setPos(cx-t.boundingRect().width()/2,cy-t.boundingRect().height()/2)
        t=s.addSimpleText("角色核心",QFont("Noto Sans CJK SC",8));t.setBrush(QColor(colors["muted"]));t.setPos(cx-t.boundingRect().width()/2,cy+20)
        if not visible:
            t=s.addSimpleText("等待第一颗记忆星星",QFont("Noto Sans CJK SC",8));t.setBrush(QColor(colors["muted"]));t.setPos(160-t.boundingRect().width()/2,160)
        elif len(nodes)>len(visible):
            t=s.addSimpleText("更多记忆见列表",QFont("Noto Sans CJK SC",8));t.setBrush(QColor(colors["muted"]));t.setPos(8,171)
        self.fitInView(s.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)
    def resizeEvent(self,e):
        super().resizeEvent(e);self.fitInView(self.scene().sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)
    def mousePressEvent(self,e):
        obj=self.itemAt(e.position().toPoint())
        if obj and obj.data(0):self.picked.emit(obj.data(0))
        super().mousePressEvent(e)

def scroll_dialog_tab(body):
    """Let a settings/editor panel scroll vertically instead of growing
    the dialog beyond the available high-DPI display height."""
    body.layout().setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
    body.setObjectName("dialogTabBody")
    scroll=QScrollArea();scroll.setObjectName("dialogTabScroll")
    scroll.setFrameShape(QFrame.Shape.NoFrame);scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setMinimumSize(0,120);scroll.setWidget(body)
    return scroll

def fit_dialog_screen(dialog,width,height):
    screen=dialog.screen() or QApplication.primaryScreen()
    if screen:
        bounds=screen.availableGeometry()
        # availableGeometry excludes the taskbar. Keep a further margin for
        # native dialog decoration and desktop positioning tolerance.
        width=min(width,max(420,bounds.width()-28))
        height=min(height,max(350,bounds.height()-56))
    dialog.resize(width,height)

class CardDialog(QDialog):
    def __init__(self,parent,card=None):
        super().__init__(parent);self.setWindowTitle("编辑角色" if card else "创建角色")
        self.card=card;l=QVBoxLayout(self);l.setContentsMargins(20,18,20,16);l.setSpacing(12)
        l.addWidget(label("编辑你的伙伴" if card else "认识一位新伙伴",19,True))
        l.addWidget(muted_label("每个角色都有独立的身份、对话和记忆，不会共享其他角色的记录。",10))
        tabs=QTabWidget();l.addWidget(tabs,1)
        profile=QWidget();pv=QVBoxLayout(profile);pv.setContentsMargins(14,14,14,12);pv.setSpacing(10)
        form=QFormLayout();form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);form.setVerticalSpacing(10);pv.addLayout(form)
        self.name=HintLineEdit(card.name if card else "");self.name.setMaxLength(80);self.name.setPlaceholderText("给她一个名字");form.addRow("名字",self.name)
        self.identity=HintPlainTextEdit(card.identity if card else "");self.identity.setPlaceholderText("角色的背景、身份、经历与世界观");self.identity.setMaximumHeight(90);form.addRow("角色设定",self.identity)
        self.tone=HintLineEdit(card.tone if card else "");self.tone.setPlaceholderText("例如：嘴硬心软，偶尔卖萌");self.tone.setCursorPosition(0);form.addRow("说话风格",self.tone)
        self.traits=HintLineEdit("、".join(card.traits) if card else "");self.traits.setPlaceholderText("好奇、傲娇、可靠");self.traits.setCursorPosition(0);form.addRow("性格（顿号分开）",self.traits)
        self.avatar=HintLineEdit(card.avatar_path if card else "");self.avatar.setReadOnly(True);self.avatar.setPlaceholderText("自定义图像（可选）")
        row=QHBoxLayout();row.addWidget(self.avatar);row.addWidget(button("选择图片",self.choose_image));form.addRow("头像",row);pv.addStretch();tabs.addTab(scroll_dialog_tab(profile),"角色资料")
        voice=QWidget();vv=QVBoxLayout(voice);vv.setContentsMargins(14,14,14,12);vv.setSpacing(10)
        vf=QFormLayout();vf.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);vf.setVerticalSpacing(10);vv.addLayout(vf)
        self.speech_profile=QComboBox();self.speech_profile.addItem("通用 / 自定义",GENERAL);self.speech_profile.addItem("网络吐槽 · 嘴硬心软",INTERNET_TSUNDERE)
        self.speech_profile.setCurrentIndex(max(0,self.speech_profile.findData(card.speech_profile if card else GENERAL)));vf.addRow("语言风格预设",self.speech_profile)
        self.examples=HintPlainTextEdit("\n".join(card.examples) if card else "");self.examples.setPlaceholderText("写下你希望她如何说话的例句");self.examples.setMaximumHeight(90);vf.addRow("对话样例（每行一条）",self.examples)
        self.warm=QSpinBox();self.warm.setRange(0,100);self.warm.setValue(card.warmth if card else 60);vf.addRow("温柔",stepped_control(self.warm,"温柔"))
        self.tease=QSpinBox();self.tease.setRange(0,100);self.tease.setValue(card.teasing if card else 20);vf.addRow("调侃 / 毒舌",stepped_control(self.tease,"调侃 / 毒舌"))
        self.init=QSpinBox();self.init.setRange(0,100);self.init.setValue(card.initiative if card else 20);vf.addRow("主动程度",stepped_control(self.init,"主动程度"))
        self.axis_summary=muted_label("",10);vv.addWidget(self.axis_summary)
        def refresh_axes(*_):
            from ..core.v2.persona_policy import band
            warmth={"low":"克制","mid":"友好","high":"亲切"}[band(self.warm.value())]
            tease={"low":"直白","mid":"温和接梗","high":"犀利互怼"}[band(self.tease.value())]
            initiative={"low":"跟随话题","mid":"补充看法","high":"主动提供话题"}[band(self.init.value())]
            self.axis_summary.setText(f"当前：{warmth} · {tease} · {initiative}。三项独立生效；0–34 低，35–69 中，70–100 高。")
        for spin in (self.warm,self.tease,self.init):spin.valueChanged.connect(refresh_axes)
        refresh_axes();vv.addWidget(muted_label("网络吐槽预设的高强度互怼只用于轻松玩笑；认真低落或明确拒绝时自动收敛。主动陪伴仍受独立授权、每日上限和勿扰控制。",9));vv.addStretch();tabs.addTab(scroll_dialog_tab(voice),"表达风格")
        dialog_buttons(self,l);fit_dialog_screen(self,545,535)
    def choose_image(self):
        path,_=QFileDialog.getOpenFileName(self,"选择角色头像","","图片 (*.png *.jpg *.jpeg *.webp)")
        if path:
            if QPixmap(path).isNull() or Path(path).stat().st_size>5*1024*1024:note(self,"图片无效","请选择 5 MB 以内的有效图片。");return
            self.avatar.setText(path)
    def data(self,id=None):
        return CharacterCard(id or str(uuid.uuid4()),self.name.text().strip(),self.identity.toPlainText()[:400],
          self.tone.text()[:200],tuple(x for x in self.traits.text().split("、") if x.strip())[:6],
          tuple(x for x in self.examples.toPlainText().splitlines() if x.strip())[:3],
          self.card.boundaries if self.card else (),self.warm.value(),self.tease.value(),self.init.value(),self.avatar.text(),self.speech_profile.currentData())

class SettingsDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent);self.w=parent.w;self.setWindowTitle("陪伴设置")
        l=QVBoxLayout(self);l.setContentsMargins(20,18,20,16);l.setSpacing(12)
        l.addWidget(label("陪伴设置",19,True));l.addWidget(muted_label("选择你喜欢的交流方式，掌控模型和本地数据。",10))
        tabs=QTabWidget();l.addWidget(tabs,1)
        model=QWidget();ml=QVBoxLayout(model);ml.setContentsMargins(14,14,14,12);ml.setSpacing(10)
        ml.addWidget(label("模型连接",14,True))
        self.demo=QCheckBox("使用离线演示（固定回应，不调用模型）");self.demo.setChecked(parent.demo);ml.addWidget(self.demo)
        self.mode_hint=muted_label("",10);ml.addWidget(self.mode_hint)
        def refresh_model_mode():
            self.mode_hint.setText("当前为离线演示：即使填写密钥也不联网。想真实聊天请取消勾选。" if self.demo.isChecked() else "当前选择真实模型：保存并确认授权后，下一条消息才会联网。")
        self.demo.toggled.connect(refresh_model_mode);refresh_model_mode()
        form=QFormLayout();form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);form.setHorizontalSpacing(14);form.setVerticalSpacing(10);ml.addLayout(form)
        self.url=HintLineEdit(str(self.w.option("endpoint","https://api.openai.com/v1")));form.addRow("兼容 API 地址",self.url)
        self.model=HintLineEdit(str(self.w.option("model","")));self.model.setPlaceholderText("输入模型名称，如 deepseek-flash");form.addRow("模型名称",self.model)
        def deepseek_preset():
            self.url.setText("https://api.deepseek.com");self.model.setText("deepseek-flash");self.max_tok.setValue(350)
            self.demo.setChecked(False)
        self.deepseek_preset_btn=button("配置官方 DeepSeek",deepseek_preset)
        self.deepseek_preset_btn.setAutoDefault(False);self.deepseek_preset_btn.setToolTip("填入官方 API 地址、Flash 模型和推荐 token 上限，并切换为真实聊天");form.addRow(self.deepseek_preset_btn)
        self.key=HintLineEdit(parent.config.api_key if parent.config else "");self.key.setEchoMode(QLineEdit.EchoMode.Password);form.addRow("API 密钥",self.key)
        self.max_tok=QSpinBox();self.max_tok.setRange(32,2048);self.max_tok.setSingleStep(50)
        self.max_tok.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.max_tok.setAccessibleName("单轮输出 token 上限");self.max_tok.setValue(int(self.w.option("max_tokens",600)))
        self.token_minus=button("−50",self.max_tok.stepDown);self.token_plus=button("+50",self.max_tok.stepUp)
        for control in (self.token_minus,self.token_plus):
            control.setAutoDefault(False);control.setMinimumWidth(54);control.setMinimumHeight(38)
        self.token_minus.setAccessibleName("减少50 token");self.token_plus.setAccessibleName("增加50 token")
        def refresh_token_buttons():
            self.token_minus.setEnabled(self.max_tok.value()>self.max_tok.minimum())
            self.token_plus.setEnabled(self.max_tok.value()<self.max_tok.maximum())
        self.max_tok.valueChanged.connect(refresh_token_buttons);refresh_token_buttons()
        budget=QWidget();budget_layout=QHBoxLayout(budget);budget_layout.setContentsMargins(0,0,0,0);budget_layout.setSpacing(6)
        budget_layout.addWidget(self.max_tok,1);budget_layout.addWidget(self.token_minus);budget_layout.addWidget(self.token_plus)
        form.addRow("单轮输出 token 上限",budget)
        ml.addWidget(muted_label("32–2048 token，可直接输入精确数值。密钥仅保留在本次运行；真实模型需保存并另行确认授权，可能收费。",10))
        self.test_worker=None
        self.test_btn=button("测试连接",self.start_connection_test);self.test_btn.setAutoDefault(False)
        self.test_btn.setAccessibleName("测试模型连接")
        self.test_status=muted_label("仅发送固定测试语句，不读取聊天或记忆。",10)
        self.test_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        test_row=QHBoxLayout();test_row.addWidget(self.test_btn);test_row.addWidget(self.test_status,1);ml.addLayout(test_row)
        self.demo.toggled.connect(self.refresh_connection_test)
        for field in (self.url,self.model,self.key):field.textChanged.connect(self.invalidate_connection_test)
        self.refresh_connection_test();ml.addStretch()
        tabs.addTab(scroll_dialog_tab(model),"模型")
        companion=QWidget();cl=QVBoxLayout(companion);cl.setContentsMargins(14,14,14,12);cl.setSpacing(10)
        cl.addWidget(label("陪伴的分寸",14,True));self.proactive=QCheckBox("允许非约定的主动问候与事件回访");self.proactive.setChecked(bool(self.w.option("proactive",False)));cl.addWidget(self.proactive)
        self.proactive_ai=QCheckBox("AI 主动问候（额外 API 消耗）");self.proactive_ai.setChecked(parent.proactive_ai);cl.addWidget(self.proactive_ai)
        self.proactive_ai.setEnabled(self.proactive.isChecked());self.proactive.toggled.connect(self.proactive_ai.setEnabled)
        cl.addWidget(muted_label("仅本次运行授权。每次最多一次、100 输出 token；遵守下方每日上限和 3 小时间隔。仅发送场景、角色风格和非敏感已确认事件主题，不发送私聊记录。",9))
        cf=QFormLayout();cf.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows);cf.setVerticalSpacing(9);cl.addLayout(cf)
        self.quiet1=QSpinBox();self.quiet1.setRange(0,23);self.quiet1.setValue(int(self.w.option("quiet_start",23)));cf.addRow("勿扰开始（小时）",stepped_control(self.quiet1,"勿扰开始（小时）"))
        self.quiet2=QSpinBox();self.quiet2.setRange(0,23);self.quiet2.setValue(int(self.w.option("quiet_end",8)));cf.addRow("勿扰结束（小时）",stepped_control(self.quiet2,"勿扰结束（小时）"))
        self.cap=QSpinBox();self.cap.setRange(0,10);self.cap.setValue(int(self.w.option("daily_limit",2)));cf.addRow("每天最多非约定消息",stepped_control(self.cap,"每天最多非约定消息"))
        cl.addWidget(muted_label("事件日期仅为用户所述计划；日期次日再尝试关心，不自动承诺提醒。主动陪伴开关可暂停普通回访。",10))
        self.pet=QCheckBox("启用独立桌宠");self.pet.setChecked(bool(self.w.option("pet",False)));cl.addWidget(self.pet)
        self.voice=QCheckBox("完成后朗读（系统语音，非克隆）");self.voice.setChecked(bool(self.w.option("voice",False)));cl.addWidget(self.voice)
        self.pace=QCheckBox("自然回复节奏（轻微停顿）");self.pace.setChecked(bool(self.w.option("natural_pacing",True)));cl.addWidget(self.pace)
        self.motion=QCheckBox("减少动态效果");self.motion.setChecked(bool(self.w.option("reduced_motion",False)));cl.addWidget(self.motion)
        self.tray=QCheckBox("关闭窗口后在系统托盘继续（如支持）");self.tray.setChecked(bool(self.w.option("tray",False)));cl.addWidget(self.tray)
        cl.addStretch();tabs.addTab(scroll_dialog_tab(companion),"陪伴")
        privacy=QWidget();pl=QVBoxLayout(privacy);pl.setContentsMargins(14,14,14,12);pl.setSpacing(14)
        pl.addWidget(label("数据与隐私",14,True))
        for title,body in (
            ("独立存储","每个角色和联系人的记忆独立；2.1 使用独立新目录，不会自动覆盖旧版数据库。"),
            ("最少发送","仅在你确认后发送当前消息、必要历史、角色设定与相关已确认记忆；未核实或敏感记忆不会自动召回。"),
            ("主动陪伴","默认本地规则；单独授权 AI 主动问候才调用当前模型，不发送到外部聊天应用。"),
            ("备份与恢复","可从主界面数据与隐私菜单导出密码加密备份，恢复到新目录。")):
            pl.addWidget(label(title,11,True));pl.addWidget(muted_label(body,10))
        pl.addStretch();tabs.addTab(scroll_dialog_tab(privacy),"隐私")
        dialog_buttons(self,l);fit_dialog_screen(self,640,690)

    def refresh_connection_test(self):
        self.test_btn.setEnabled(self.test_worker is not None or not self.demo.isChecked())
    def invalidate_connection_test(self):
        if self.test_worker is None:self.test_status.setText("配置已变化，可重新测试。")
    def start_connection_test(self):
        if self.test_worker is not None:
            self.test_worker.stop();self.test_status.setText("正在停止测试…");self.test_btn.setEnabled(False);return
        if self.demo.isChecked():return
        try:
            cfg=ModelConfig(self.url.text().strip(),self.model.text().strip(),self.key.text().strip(),False,64)
            cfg.endpoint()
        except ValueError as e:self.test_status.setText(str(e));return
        if not confirm(self,"测试模型连接","将使用你填入的 API 地址和密钥发送一条固定测试语句，可能产生少量费用。不会发送聊天、角色设定或记忆，也不会启用模型或修改数据库。继续？"):return
        self.test_worker=ConnectionTestWorker(replace(cfg,consent=True))
        for field in (self.demo,self.url,self.model,self.key,self.deepseek_preset_btn):field.setEnabled(False)
        self.test_btn.setText("停止测试");self.test_status.setText("正在连接并等待文本回复…")
        self.test_worker.result.connect(self.test_status.setText)
        self.test_worker.finished.connect(self.finish_connection_test)
        self.test_worker.start()
    def finish_connection_test(self):
        self.test_worker.deleteLater();self.test_worker=None
        for field in (self.demo,self.url,self.model,self.key,self.deepseek_preset_btn):field.setEnabled(True)
        self.test_btn.setText("测试连接");self.refresh_connection_test()
    def accept(self):
        if self.test_worker is not None:
            self.test_status.setText("请等待连接测试结束，或点击停止测试。");return
        super().accept()
    def reject(self):
        if self.test_worker is not None:
            self.test_worker.stop();self.test_status.setText("正在停止测试，请稍后关闭。");self.test_btn.setEnabled(False);return
        super().reject()

class V2Window(QMainWindow):
    def __init__(self,workspace,assets):
        super().__init__();self.w=workspace;self.assets=assets;self.service=CompanionService(workspace)
        self.demo=True;self.config=None;self.worker=None;self.worker_scope=None;self.preview_text="";self.closing=False;self.force_quit=False;self.tts=None
        self.life_worker=None;self.proactive_worker=None;self.proactive_ai=False;self._settings_open=False;self.next_life_check=0.0;self.scope=None;self.colors=DARK;self._resize_timer=None;self._layout_window_width=-1;self._sidebar_fraction=None;self._room_fraction=None;self._bubble_items=[];self._follow_chat_tail=True;self.pet=PetWidget(assets);self.pet.low_motion=bool(self.w.option("reduced_motion",False))
        self.setWindowTitle("普瑞赛斯 2.1 RC7 · 桌面伙伴");self.resize(1440,900);self.setMinimumSize(850,470)
        self._build();self.room.setVisible(bool(self.w.option("room_visible",False)));self.room_toggle.setText("收起小屋" if not self.room.isHidden() else "小屋");self.apply_theme("light" if self.w.option("theme","dark")=="light" else "dark",save=False)
        self.reload_roles()
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(15000)
        self.tray=None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray=QSystemTrayIcon(QIcon(str(assets/"pet.png")),self);menu=QMenu()
            menu.addAction("打开普瑞赛斯",self.showNormal);menu.addAction("退出",self.quit_explicit);self.tray.setContextMenu(menu);self.tray.activated.connect(lambda reason:self.showNormal())
            self.tray.show()
        if self.w.option("pet",False):self.pet.show();self.pet_btn.setText("桌宠 · 开启")
        # Startup never auto-enables remote model even if a previous endpoint was saved.
        self.update_status()
    def _build(self):
        root=QWidget();self.setCentralWidget(root);outer=QVBoxLayout(root);outer.setContentsMargins(12,10,12,12);outer.setSpacing(10)
        hdr=card_frame("topbar");h=QHBoxLayout(hdr);h.setContentsMargins(16,9,14,9);h.setSpacing(10)
        brand=label("◆",20,True);brand.setObjectName("brandMark");h.addWidget(brand)
        bv=QVBoxLayout();bv.setSpacing(0);bv.addWidget(label("普瑞赛斯",15,True));bv.addWidget(muted_label("PRIESTESS  /  2.1 RC7",8));h.addLayout(bv)
        h.addSpacing(18);self.model_status=muted_label("离线演示 · 不联网",10);self.model_status.setObjectName("statusPill");h.addWidget(self.model_status);h.addStretch()
        self.room_toggle=button("小屋",self.toggle_room);self.room_toggle.setToolTip("打开伙伴小屋，查看肖像、模拟状态与快捷记忆管理");h.addWidget(self.room_toggle);entry=button("记忆星海",self.expand_graph);entry.setToolTip("打开独立的记忆观测台");h.addWidget(entry)
        self.theme_btn=button("浅色",self.toggle_theme);h.addWidget(self.theme_btn);h.addWidget(button("设置",self.settings));outer.addWidget(hdr)
        split=QSplitter(Qt.Orientation.Horizontal);split.setChildrenCollapsible(False);split.setHandleWidth(10);self.split=split;outer.addWidget(split,1)
        self.sidebar=card_frame("panel");self.sidebar.setMinimumWidth(172);self.sidebar.setMaximumWidth(320)
        sidebar_frame=QVBoxLayout(self.sidebar);sidebar_frame.setContentsMargins(2,2,2,2);sidebar_frame.setSpacing(0)
        self.sidebar_scroll=QScrollArea();self.sidebar_scroll.setObjectName("sidebarScroll");self.sidebar_scroll.setWidgetResizable(True);self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame);self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar_body=QWidget();sidebar_body.setObjectName("sidebarBody");l=QVBoxLayout(sidebar_body);l.setContentsMargins(12,14,12,12);l.setSpacing(8);l.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize)
        self.sidebar_scroll.setWidget(sidebar_body);sidebar_frame.addWidget(self.sidebar_scroll,1)
        l.addWidget(label("伙伴空间",15,True));l.addWidget(muted_label("每个角色，独立的记忆",10))
        self.roles=QListWidget();self.roles.setObjectName("roleList");self.roles.setIconSize(QSize(34,34));self.roles.setMinimumHeight(58);self.roles.setMaximumHeight(190);self.roles.currentItemChanged.connect(self.role_changed);l.addWidget(self.roles)
        l.addWidget(button("＋ 创建角色",self.new_role))
        role_menu=button("角色管理");rm=QMenu(role_menu)
        rm.addAction("编辑当前角色",self.edit_role);rm.addAction("探索日志",self.open_life);rm.addAction("导入角色卡",self.import_role);rm.addAction("导出角色卡",self.export_role);rm.addSeparator();rm.addAction("归档当前角色",self.archive_role);rm.addAction("恢复归档角色",self.restore_role);rm.addAction("删除角色及其数据",self.delete_role)
        role_menu.setMenu(rm);l.addWidget(role_menu);l.addSpacing(10)
        cv=QHBoxLayout();cv.addWidget(label("会话",13,True));cv.addStretch();new_chat=button("＋",self.new_conv);new_chat.setToolTip("新会话");new_chat.setAccessibleName("新会话");new_chat.setFixedWidth(36);cv.addWidget(new_chat);l.addLayout(cv)
        self.convs=QListWidget();self.convs.setObjectName("conversationList");self.convs.setMinimumHeight(48);self.convs.currentItemChanged.connect(self.conv_changed);l.addWidget(self.convs,1)
        l.addWidget(muted_label("本地存储 · 角色隔离",10))
        data_menu=button("数据与隐私");dm=QMenu(data_menu);dm.addAction("加密备份",self.backup);dm.addAction("恢复到新目录",self.restore);dm.addAction("导入旧版数据副本",self.import_legacy)
        data_menu.setMenu(dm);l.addWidget(data_menu);split.addWidget(self.sidebar)
        main=card_frame("chatPanel");self.main=main;main.setMinimumWidth(360);v=QVBoxLayout(main);v.setContentsMargins(0,0,0,0);v.setSpacing(0)
        chat_head=card_frame("chatHeader");ch=QHBoxLayout(chat_head);ch.setContentsMargins(22,15,20,13);ch.setSpacing(11)
        self.chat_avatar=QLabel();self.chat_avatar.setFixedSize(52,52);self.chat_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter);self.chat_avatar.setObjectName("smallAvatar");ch.addWidget(self.chat_avatar)
        titlecol=QVBoxLayout();titlecol.setSpacing(4)
        self.title=label("霜璃",18,True);titlecol.addWidget(self.title)
        self.rel=muted_label("",10);titlecol.addWidget(self.rel);ch.addLayout(titlecol,1)
        private=label("独立记忆",10);private.setObjectName("tag");ch.addWidget(private);v.addWidget(chat_head)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QFrame.Shape.NoFrame);self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_body=QWidget();self.chat_body.setObjectName("chatBody")
        body_row=QHBoxLayout(self.chat_body);body_row.setContentsMargins(0,0,0,0);body_row.setSpacing(0)
        self.chat_content=QWidget();self.chat_content.setMaximumWidth(1800)
        self.chat_layout=QVBoxLayout(self.chat_content);self.chat_layout.setContentsMargins(22,16,22,12);self.chat_layout.setSpacing(15)
        body_row.addStretch(0);body_row.addWidget(self.chat_content,1);body_row.addStretch(0)
        self.scroll.setWidget(self.chat_body);v.addWidget(self.scroll,1)
        footer=card_frame("composerPanel");self.footer=footer
        footer_row=QHBoxLayout(footer);self.footer_row=footer_row;footer_row.setContentsMargins(0,0,0,0);footer_row.setSpacing(0)
        self.composer_lane=QWidget();self.composer_lane.setObjectName("composerLane");self.composer_lane.setMaximumWidth(1800)
        fv=QVBoxLayout(self.composer_lane);self.composer_layout=fv;fv.setContentsMargins(22,11,22,16);fv.setSpacing(8)
        footer_row.addStretch(0);footer_row.addWidget(self.composer_lane,1);footer_row.addStretch(0)
        self.status=muted_label("准备好聊天了",10);fv.addWidget(self.status)
        compose=card_frame("inputCard");self.compose=compose;cc=QVBoxLayout(compose);cc.setContentsMargins(10,7,10,8);cc.setSpacing(5)
        self.attachment_panel=AttachmentPanel(compose);self.attachment_panel.changed.connect(self.stop_proactive_if_typing);cc.addWidget(self.attachment_panel)
        self.input=Composer();self.input.setObjectName("composer");self.input.image_mime.connect(self._paste_image);self.input.submit.connect(self.send);self.input.textChanged.connect(self.stop_proactive_if_typing);self.input.composing.connect(self.stop_proactive_if_typing);self.input.setPlaceholderText("跟她说说今天的事……");self.input.setFixedHeight(64);cc.addWidget(self.input)
        tools=QHBoxLayout();self.input_tools=tools;tools.addWidget(muted_label("Enter 发送  ·  Shift + Enter 换行",9));tools.addStretch()
        self.image_btn=button("图片",self._choose_image);self.image_btn.setObjectName("attachImageButton");self.image_btn.setToolTip("添加本地图片；也可粘贴或拖入一张图片");tools.addWidget(self.image_btn)
        self.stop_btn=button("停止",self.stop);self.stop_btn.setEnabled(False);tools.addWidget(self.stop_btn)
        self.send_btn=button("发送  ↗",self.send);self.send_btn.setObjectName("accent");self.send_btn.setMinimumWidth(94);tools.addWidget(self.send_btn);cc.addLayout(tools);fv.addWidget(compose);v.addWidget(footer)
        split.addWidget(main)
        self.room=card_frame("panel");self.room.setMinimumWidth(245);self.room.setMaximumWidth(450)
        rl=QVBoxLayout(self.room);rl.setSpacing(0);rl.setContentsMargins(2,2,2,2)
        roomscroll=QScrollArea();roomscroll.setObjectName("roomScroll");roomscroll.setWidgetResizable(True);roomscroll.setFrameShape(QFrame.Shape.NoFrame);roomscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        roomcontents=QWidget();roomcontents.setObjectName("roomBody");r=QVBoxLayout(roomcontents);r.setContentsMargins(14,13,14,12);r.setSpacing(6);roomscroll.setWidget(roomcontents);rl.addWidget(roomscroll)
        rh=QHBoxLayout();rh.addWidget(label("她的小屋",15,True));rh.addStretch();rh.addWidget(muted_label("模拟状态",9));r.addLayout(rh)
        self.avatar=PortraitCard(self.colors);r.addWidget(self.avatar)
        statebar=QHBoxLayout();self.mood=label("",11,True);self.mood.setObjectName("moodPill");statebar.addWidget(self.mood);statebar.addStretch();self.life=muted_label("",9);self.life.setAlignment(Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter);statebar.addWidget(self.life);r.addLayout(statebar)
        r.addSpacing(4)
        self.graph_title=label("记忆星图",14,True);gh=QHBoxLayout();gh.addWidget(self.graph_title);gh.addStretch();gh.addWidget(button("星海 ↗",self.expand_graph));r.addLayout(gh)
        self.graph=MemoryGraph(self.colors);self.graph.picked.connect(self.pick_memory);r.addWidget(self.graph)
        legend=QHBoxLayout()
        for text,name in (("● 已确认","confirmed"),("◌ 未核实","pending"),("○ 被替代","muted")):
            le=label(text,9);le.setProperty("tone",name);legend.addWidget(le)
        legend.addStretch();r.addLayout(legend)
        self.memory_count=muted_label("记忆记录",10);r.addWidget(self.memory_count)
        self.memories=QListWidget();self.memories.setObjectName("memoryList");self.memories.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.memories.setTextElideMode(Qt.TextElideMode.ElideRight);self.memories.setMinimumHeight(108);self.memories.setMaximumHeight(120);self.memories.setToolTip("点击记忆可查看来源与状态");self.memories.itemDoubleClicked.connect(self.memory_detail);r.addWidget(self.memories,1)
        mr=QHBoxLayout();mr.setSpacing(5);mr.addWidget(button("确认",self.confirm_memory));mr.addWidget(button("纠正",self.correct_memory));mr.addWidget(button("忘记",self.forget_memory));r.addLayout(mr)
        r.addWidget(button("＋ 新增记忆",self.add_memory));r.addSpacing(3)
        controls=QHBoxLayout();self.proactive_btn=button("主动陪伴：已关闭",self.toggle_proactive);controls.addWidget(self.proactive_btn,1);self.pet_btn=button("桌宠",self.toggle_pet);controls.addWidget(self.pet_btn);r.addLayout(controls)
        self.life_btn=button("探索日志",self.open_life);r.addWidget(self.life_btn)
        r.addStretch(1);split.addWidget(self.room);split.setSizes([216,740,328]);split.setStretchFactor(0,0);split.setStretchFactor(1,1);split.setStretchFactor(2,0);split.splitterMoved.connect(self._remember_splitter)
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda *_:self._queue_reflow())
        self.scroll.verticalScrollBar().actionTriggered.connect(self._chat_scroll_action);self.scroll.viewport().installEventFilter(self);self.chat_content.installEventFilter(self)
    def apply_theme(self,theme,save=True):
        self.colors=LIGHT if theme=="light" else DARK
        c=self.colors
        self.setStyleSheet(f"""
        QWidget {{background:{c["bg"]};color:{c["text"]};font-family:'Noto Sans CJK SC','Microsoft YaHei','Segoe UI';font-size:14px;}}
        QFrame#panel,QFrame#chatPanel,QFrame#topbar,QFrame#metricCard {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:15px;}}
        QFrame#chatHeader {{background:{c["panel"]};border:0;border-bottom:1px solid {c["line"]};border-top-left-radius:15px;border-top-right-radius:15px;}}
        QWidget#composerLane {{background:transparent;}}
        QFrame#composerPanel {{background:{c["panel"]};border:0;border-top:1px solid {c["line"]};border-bottom-left-radius:15px;border-bottom-right-radius:15px;}}
        QFrame#inputCard {{background:{c["sub"]};border:1px solid {c["line"]};border-radius:14px;}}
        QWidget#roomBody,QWidget#sidebarBody,QWidget#dialogTabBody {{background:{c["panel"]};}} QScrollArea#roomScroll,QScrollArea#sidebarScroll,QScrollArea#dialogTabScroll {{background:{c["panel"]};border:0;}}
        QLabel {{background:transparent;}}
        QLabel[tone="muted"] {{color:{c["muted"]};}} QLabel[tone="confirmed"] {{color:{c["green"]};}} QLabel[tone="pending"] {{color:{c["accent"]};}}
        QLabel#brandMark {{color:{c["accent"]};padding:0 6px;}}
        QLabel#statusPill,QLabel#tag,QLabel#moodPill {{padding:6px 10px;border-radius:12px;background:{c["accentbg"]};color:{c["accent"]};}}
        QLabel#smallAvatar {{background:{c["sub"]};border:1px solid {c["line"]};border-radius:19px;}}
        QPushButton {{background:{c["sub"]};border:1px solid {c["line"]};border-radius:9px;padding:7px 10px;}}
        QPushButton:hover,QPushButton:focus {{border:1px solid {c["accent"]};background:{c["accentbg"]};}}
        QPushButton:disabled {{color:{c["muted"]};background:transparent;border:1px solid {c["line"]};}}
        QPushButton#accent {{background:{c["accent"]};color:{c["bg"] if theme=="dark" else "#ffffff"};font-weight:700;border:0;padding:9px 14px;}}
        QPushButton#accent:hover {{background:{c["soft"]};}}
        QListWidget,QLineEdit,QPlainTextEdit,QTextEdit,QSpinBox,QComboBox {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:10px;padding:7px;selection-background-color:{c["accentbg"]};selection-color:{c["text"]};}}
        QListWidget#roleList,QListWidget#conversationList {{background:{c["panel"]};border:0;padding:1px;}}
        QListWidget::item {{padding:7px;border-radius:8px;margin:2px;}}
        QListWidget#roleList::item {{min-height:35px;padding:7px;}} QListWidget#memoryList::item {{min-height:22px;padding:4px 7px;margin:1px;}}
        QListWidget::item:selected {{background:{c["accentbg"]};color:{c["text"]};}}
        QListWidget::item:hover:!selected {{background:{c["sub"]};}}
        QPlainTextEdit#composer {{background:{c["sub"]};border:0;padding:3px;color:{c["text"]};}}
        QScrollArea {{background:{c["panel"]};border:0;}}
        QSplitter::handle {{background:transparent;}}
        QGraphicsView#constellation {{background:{c["hero2"]};border:1px solid {c["line"]};border-radius:12px;}}
        QSlider::groove:horizontal {{height:4px;background:{c["line"]};border-radius:2px;}} QSlider::sub-page:horizontal {{background:{c["accent"]};border-radius:2px;}} QSlider::handle:horizontal {{width:12px;margin:-5px 0;background:{c["accent"]};border:1px solid {c["line"]};border-radius:6px;}}
        QScrollBar:vertical {{background:{c["panel"]};width:9px;margin:0; border:0;border-radius:4px;}}
        QScrollBar:horizontal {{background:{c["panel"]};height:9px;margin:0;border:0;border-radius:4px;}}
        QScrollBar::handle:vertical {{background:{c["line"]};min-height:28px;border:0;border-radius:4px;}}
        QScrollBar::handle:horizontal {{background:{c["line"]};min-width:28px;border:0;border-radius:4px;}}
        QScrollBar::handle:hover {{background:{c["soft"]};}}
        QScrollBar::handle:pressed {{background:{c["accent"]};}}
        QScrollBar::add-page,QScrollBar::sub-page {{background:transparent;border:0;}}
        QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;border:0;background:transparent;}}
        QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal {{width:0;border:0;background:transparent;}}
        QComboBox QAbstractItemView {{background:{c["panel"]};color:{c["text"]};selection-background-color:{c["accentbg"]};border:1px solid {c["line"]};}}
        QTabWidget::pane {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:10px;}}
        QTabBar::tab {{background:{c["sub"]};color:{c["muted"]};padding:10px 22px;margin-right:4px;border-top-left-radius:8px;border-top-right-radius:8px;}}
        QTabBar::tab:selected {{background:{c["accentbg"]};color:{c["text"]};}}
        QMenu {{background:{c["panel"]};border:1px solid {c["line"]};padding:5px;}}
        QMenu::item {{padding:8px 25px;border-radius:5px;}} QMenu::item:selected {{background:{c["accentbg"]};}}
        QToolTip {{background:{c["panel"]};color:{c["text"]};border:1px solid {c["accent"]};}}
        """)
        self.avatar.set_colors(c)
        self.theme_btn.setText("深色" if theme=="light" else "浅色")
        if save:self.w.set_option("theme",theme)
        if self.scope:self.refresh_all()
    def eventFilter(self,obj,event):
        if hasattr(self,"scroll") and obj is self.scroll.viewport() and event.type()==QEvent.Type.Resize:self._queue_reflow()
        if hasattr(self,"chat_content") and obj is self.chat_content and event.type() in (QEvent.Type.Move,QEvent.Type.Resize):
            # Native scrollbar appearance can move/resize the lane after the
            # outer resize handler has run. Align once geometry is committed.
            QTimer.singleShot(0,self._align_composer_lane)
        return super().eventFilter(obj,event)
    def resizeEvent(self,event):
        super().resizeEvent(event)
        if not hasattr(self,"scroll") or self.closing:return
        self._queue_reflow()
    def _queue_reflow(self):
        if self.closing:return
        if self._resize_timer is None:
            self._resize_timer=QTimer(self);self._resize_timer.setSingleShot(True)
            self._resize_timer.timeout.connect(lambda:self._reflow() if not self.closing and self.isVisible() else None)
        # Size updates are cheap and don't rebuild chat or interrupt streaming.
        self._resize_timer.start(65)
    def _chat_scroll_action(self,*_):
        bar=self.scroll.verticalScrollBar()
        self._follow_chat_tail=(bar.maximum()-bar.sliderPosition())<=24
    def _keep_chat_tail(self):
        if self._follow_chat_tail and not self.closing:
            bar=self.scroll.verticalScrollBar();bar.setValue(bar.maximum())
    def _remember_splitter(self,*_):
        sizes=self.split.sizes();total=max(1,sum(sizes))
        self._sidebar_fraction=sizes[0]/total
        if not self.room.isHidden() and sizes[2]>0:self._room_fraction=sizes[2]/total
        self._queue_reflow()
    def _fit_splitter(self):
        available=self.split.width()-self.split.handleWidth()*(1 if self.room.isHidden() else 2)
        if available<=0:return
        sidebar=min(320,max(172,round(available*(self._sidebar_fraction or .17))))
        room=0 if self.room.isHidden() else min(450,max(245,round(available*(self._room_fraction or .23))))
        # All three panels remain accessible even at the minimum window size.
        overflow=max(0,sidebar+room+360-available)
        cut=min(overflow,max(0,sidebar-172));sidebar-=cut;overflow-=cut
        room-=min(overflow,max(0,room-245))
        self.split.setSizes([sidebar,max(360,available-sidebar-room),room])
    @staticmethod
    def _lane_width(viewport_width):
        # Use the full width at laptop sizes and expand smoothly toward a
        # comfortable reading column at widescreen/ultrawide sizes.
        return max(1,min(viewport_width,1800,round(1140+max(0,viewport_width-1140)*.55)))
    def _reflow(self,force=False):
        if not hasattr(self,"scroll") or self.closing:return
        if force or self._layout_window_width!=self.width():
            self._layout_window_width=self.width()
            self._fit_splitter()
        vw=max(1,self.scroll.viewport().width())
        lane=self._lane_width(vw)
        inset=12 if vw<520 else 22 if vw<1050 else 26
        # Chat and composer use the same width and insets. Reserve the
        # vertical scroll bar's width so their respective edges coincide.
        self.chat_content.setMaximumWidth(lane);self.composer_lane.setMaximumWidth(lane)
        self.chat_layout.setContentsMargins(inset,16,inset,12)
        self.composer_layout.setContentsMargins(inset,11,inset,16)
        self.input.setFixedHeight(max(56,min(96,round(self.main.height()*.09))))
        for bubble,column,provisional in self._bubble_items:
            self._size_bubble(bubble,column,provisional,lane,inset)
        # Input height and wrapped messages can make the scrollbar appear
        # or vanish. Resolve alignment *after* those geometry changes.
        self.chat_body.layout().activate()
        self._align_composer_lane()
        QTimer.singleShot(0,self._align_composer_lane)
        if self._follow_chat_tail:QTimer.singleShot(0,self._keep_chat_tail)
    def _align_composer_lane(self):
        if self.closing or not hasattr(self,"footer_row") or not self.isVisible():return
        chat_x=self.chat_content.mapTo(self.main,QPoint(0,0)).x()
        footer_x=self.footer.mapTo(self.main,QPoint(0,0)).x()
        available=self.footer.contentsRect()
        actual=self.chat_content.width()
        left=max(0,chat_x-footer_x-available.x())
        right=max(0,available.width()-left-actual)
        # Use measured width, not an earlier viewport-derived maximum that
        # may differ after Windows adjusts its native scrollbar geometry.
        if self.composer_lane.maximumWidth()!=actual:self.composer_lane.setMaximumWidth(actual)
        margins=self.footer_row.contentsMargins()
        if (margins.left(),margins.right())!=(left,right):
            self.footer_row.setContentsMargins(left,0,right,0)
        self.footer_row.activate()
    def toggle_theme(self):self.apply_theme("dark" if self.colors is LIGHT else "light")
    def toggle_room(self):
        self.room.setVisible(self.room.isHidden());self.room_toggle.setText("小屋" if self.room.isHidden() else "收起小屋")
        self.w.set_option("room_visible",not self.room.isHidden())
        self._layout_window_width=-1
        self._queue_reflow()
    def reload_roles(self,select=None):
        target=select or (self.scope.character_id if self.scope else None)
        self.roles.blockSignals(True);self.roles.clear();idx=0
        for i,c in enumerate(self.w.characters()):
            item=QListWidgetItem(c.name);item.setData(ROLE,c.character_id)
            avatar=Path(c.avatar_path) if c.avatar_path else (self.assets/"pet.png" if c.name in ("普瑞赛斯","霜璃") else None)
            if avatar and avatar.is_file():
                ip=QPixmap(str(avatar));icon=QIcon();icon.addPixmap(ip,QIcon.Mode.Normal);icon.addPixmap(ip,QIcon.Mode.Selected);item.setIcon(icon)
            else:
                ip=QPixmap(36,36);ip.fill(Qt.GlobalColor.transparent);pp=QPainter(ip);pp.setRenderHint(QPainter.RenderHint.Antialiasing);pp.setPen(Qt.PenStyle.NoPen);pp.setBrush(QColor(self.colors["accentbg"]));pp.drawRoundedRect(0,0,36,36,11,11);pp.setPen(QColor(self.colors["accent"]));pp.setFont(QFont("Noto Sans CJK SC",13,QFont.Weight.Bold));pp.drawText(ip.rect(),Qt.AlignmentFlag.AlignCenter,c.name[:1]);pp.end();icon=QIcon();icon.addPixmap(ip,QIcon.Mode.Normal);icon.addPixmap(ip,QIcon.Mode.Selected);item.setIcon(icon)
            self.roles.addItem(item)
            if c.character_id==target:idx=i
        self.roles.setCurrentRow(idx);self.roles.setMaximumHeight(min(190,max(64,self.roles.count()*54+8)));self.roles.blockSignals(False)
        if self.roles.currentItem():self.role_changed(self.roles.currentItem(),None)
    def role_changed(self,item,_old):
        if not item:return
        cid=item.data(ROLE);self.load_convs(cid)
    def load_convs(self,cid,select=None):
        rows=self.w.conversations(cid)
        if not rows:self.w.new_conversation(cid);rows=self.w.conversations(cid)
        self.convs.blockSignals(True);self.convs.clear();idx=0
        for i,r in enumerate(rows):
            it=QListWidgetItem(r["title"]);it.setData(ROLE,r["id"]);self.convs.addItem(it)
            if r["id"]==select:idx=i
        self.convs.setCurrentRow(idx);self.convs.blockSignals(False)
        self.conv_changed(self.convs.currentItem(),None)
    def conv_changed(self,item,_old):
        if not item:return
        new_scope=self.w.scope(item.data(ROLE))
        if new_scope!=self.scope:self.attachment_panel.clear()
        self.scope=new_scope;self.w.refresh_simulated_life(self.scope.character_id);self.refresh_all();self.service.daily_candidate(self.scope)
    def new_conv(self):
        if not self.scope:return
        s=self.w.new_conversation(self.scope.character_id);self.load_convs(s.character_id,s.conversation_id)
    def show_role_avatar(self,card):
        path=Path(card.avatar_path) if card.avatar_path else self.assets/"pet.png" if card.name in ("普瑞赛斯","霜璃") else None
        pix=QPixmap(str(path)) if path else QPixmap();self._chat_pix=pix;self._chat_name=card.name
        if not pix.isNull():
            self.avatar.setPixmap(pix)
            self.chat_avatar.setPixmap(pix.scaled(47,47,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        else:
            self.avatar.setPixmap(QPixmap());self.avatar.setText("◆ "+card.name)
            self.chat_avatar.setPixmap(QPixmap());self.chat_avatar.setText(card.name[:1])
        self.avatar.update()
    def refresh_all(self):
        if not self.scope:return
        c=self.w.card(self.scope.character_id);state=self.w.state(self.scope)
        self.title.setText(c.name);self.rel.setText("虚拟桌面伙伴  ·  "+state["relationship"])
        self.mood.setText("心情 · "+state["mood"]);self.life.setText("模拟 · "+state["activity"].removeprefix("模拟："))
        self.show_role_avatar(c);self.refresh_chat();self.refresh_memory()
        self.proactive_btn.setText(("主动陪伴 · AI" if self.proactive_ai and not self.demo and self.config else "主动陪伴 · 本地") if self.w.option("proactive",False) else "主动陪伴 · 关闭")
        self.pet_btn.setText("桌宠 · 开启" if self.pet.isVisible() else "桌宠")
        self.update_status()
    def _fill_prompt(self,text):
        self.input.setPlainText(text);self.input.setFocus()
    def refresh_chat(self):
        self._bubble_items=[];self._follow_chat_tail=True
        while self.chat_layout.count():
            item=self.chat_layout.takeAt(0);w=item.widget()
            if w:w.hide();w.setParent(None);w.deleteLater()
        msgs=self.w.messages(self.scope,limit=150)
        if not msgs:
            empty=QWidget();el=QVBoxLayout(empty);el.setSpacing(12);el.setContentsMargins(16,16,16,16)
            icon=label("◆",30,True);icon.setAlignment(Qt.AlignmentFlag.AlignCenter);icon.setStyleSheet("color:"+self.colors["accent"]+";font-size:38px;");el.addWidget(icon)
            role=self.w.card(self.scope.character_id)
            styled=role.speech_profile==INTERNET_TSUNDERE
            welcome=label("我是"+role.name+"，有话直说" if styled else "今天，想从哪里聊起？",20,True);welcome.setAlignment(Qt.AlignmentFlag.AlignCenter);el.addWidget(welcome)
            desc=muted_label("别端着，随便聊两句就行。" if styled else "随便聊聊，或记下一件想留住的小事。",12);desc.setAlignment(Qt.AlignmentFlag.AlignCenter);el.addWidget(desc)
            suggestions=QHBoxLayout();suggestions.addStretch()
            samples=(("打个招呼","你好"),("和她斗嘴","你又偷懒"),("说说心情","今天有点累")) if styled else (("打个招呼","你好"),("说说心情","今天有点累"),("记下喜好","记住：我喜欢"))
            for t,actual in samples:
                suggestions.addWidget(button(t,lambda _=False,a=actual:self._fill_prompt(a)))
            suggestions.addStretch();el.addLayout(suggestions)
            self.chat_layout.addStretch(1);self.chat_layout.addWidget(empty);self.chat_layout.addStretch(1)
        from src.core.v2.voice_examples import short_bubbles
        styled_messages=self.w.card(self.scope.character_id).speech_profile==INTERNET_TSUNDERE
        for m in msgs:
            parts=short_bubbles(m["content"]) if m["role"]=="assistant" and styled_messages else (m["content"],)
            for part in parts:self.add_bubble(m["role"],part,timestamp=m.get("created_at",""))
        self.temporary=None
        if self.worker and self.worker_scope==self.scope:
            self.temporary=self.add_bubble("assistant",self.preview_text or "正在想……",provisional=True)
        self.chat_layout.addStretch(1)
        self._queue_reflow()
        QTimer.singleShot(0,self._keep_chat_tail)
    @staticmethod
    def _clock(value):
        try:return datetime.fromisoformat(value).astimezone().strftime("%H:%M")
        except (ValueError,TypeError):return ""
    def add_bubble(self,role,text,provisional=False,timestamp=""):
        row=QWidget();row.setObjectName("chatRow");lay=QHBoxLayout(row);lay.setContentsMargins(0,0,0,0);lay.setSpacing(9)
        user=(role=="user");colors=self.colors
        av=QLabel("我" if user else self._chat_name[:1] if hasattr(self,"_chat_name") else "◆")
        av.setFixedSize(34,34);av.setAlignment(Qt.AlignmentFlag.AlignCenter)
        av.setStyleSheet(f"background:{colors['accentbg'] if user else colors['sub']};color:{colors['accent']};border-radius:12px;font-size:13px;")
        pix=getattr(self,"_chat_pix",QPixmap())
        if not user and not pix.isNull():av.setPixmap(pix.scaled(31,31,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        column=QWidget();cl=QVBoxLayout(column);cl.setContentsMargins(0,0,0,0);cl.setSpacing(5)
        stamp=self._clock(timestamp);name="我" if user else getattr(self,"_chat_name","伙伴")
        meta=muted_label(name+(" · "+stamp if stamp else "")+(" · 正在回复" if provisional else ""),9)
        meta.setAlignment(Qt.AlignmentFlag.AlignRight if user else Qt.AlignmentFlag.AlignLeft);cl.addWidget(meta)
        b=make_chat_bubble(text,provisional=provisional);b.setObjectName("chatBubble");b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse|Qt.TextInteractionFlag.TextSelectableByKeyboard)
        fill=colors["accentbg"] if user else colors["chat"]
        corner=("border-top-right-radius:5px;" if user else "border-top-left-radius:5px;")
        b.setStyleSheet(f"font-size:15px;font-weight:400;background:{fill};border:1px solid {colors['line']};border-radius:14px;{corner}padding:10px 13px;"+("color:"+colors["muted"]+";" if provisional else ""))
        cl.addWidget(b,0,Qt.AlignmentFlag.AlignRight if user else Qt.AlignmentFlag.AlignLeft)
        lane=self._lane_width(max(1,self.scroll.viewport().width()))
        self._size_bubble(b,column,provisional,lane,self.chat_layout.contentsMargins().left())
        self._bubble_items.append((b,column,provisional))
        if user:
            lay.addStretch();lay.addWidget(column,0,Qt.AlignmentFlag.AlignTop);lay.addWidget(av,0,Qt.AlignmentFlag.AlignTop)
        else:
            lay.addWidget(av,0,Qt.AlignmentFlag.AlignTop);lay.addWidget(column,0,Qt.AlignmentFlag.AlignTop);lay.addStretch()
        self.chat_layout.addWidget(row);return b
    def _size_bubble(self,b,column,provisional,lane,inset):
        # Keep compact messages compact, long lines readable, and retain
        # enough room for the avatar and opposing side in narrow windows.
        usable=max(100,lane-2*inset-43)
        cap=max(100,min(880,round(usable*(.86 if lane<580 else .74))))
        b.ensurePolished()
        fm=QFontMetrics(b.font());natural=max(fm.horizontalAdvance(line) for line in (b.text().splitlines() or [""]))
        width=cap if provisional else min(cap,max(115,natural+35))
        if getattr(b,"_measure_key",None)==(width,b.text(),b.font().toString()):return
        b._measure_key=(width,b.text(),b.font().toString())
        if b.width()!=width:b.setFixedWidth(width)
        column.setMaximumWidth(cap)
        b.setFixedHeight(b.heightForWidth(width))
    def refresh_memory(self):
        g=self.w.graph(self.scope);self.graph_title.setText("记忆星图");self.graph_title.setToolTip(f"当前角色记忆版本 R{g['revision']}")
        self.graph.redraw(g,self.colors);selected=self.memories.currentItem();focused=selected.data(ROLE) if selected else None;self.memories.clear()
        records=self.w.list_memories(self.scope,include_superseded=True,limit=100);total,confirmed=self.w.memory_counts(self.scope)
        self.memory_count.setText(f"记忆记录  {total} 条  ·  已确认 {confirmed} 条"+(" · 星海查看全部" if total>100 else ""))
        for e in records:
            status={"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}.get(e.status,e.status)
            symbol={"confirmed":"●","unverified":"◌","superseded":"○"}.get(e.status,"·")
            item=QListWidgetItem(f"{symbol} {status} · {e.text[:23]}");item.setToolTip(status+" · "+e.text);item.setData(ROLE,e.id)
            item.setForeground(QColor(self.colors["green"] if e.status=="confirmed" else self.colors["accent"] if e.status=="unverified" else self.colors["muted"]))
            self.memories.addItem(item)
            if e.id==focused:self.memories.setCurrentItem(item)
    def expand_graph(self):
        # Modal local observatory. Selection, filtering and replay cannot change model context.
        if not self.scope:return
        scope=self.scope;card=self.w.card(scope.character_id);d=QDialog(self)
        d.setWindowTitle(card.name+" · 记忆星海");d.resize(1320,820);d.setMinimumSize(900,700)
        lay=QVBoxLayout(d);lay.setContentsMargins(16,14,16,13);lay.setSpacing(9)
        header=QHBoxLayout();hv=QVBoxLayout();hv.setSpacing(3);hv.addWidget(label("普瑞赛斯 · 记忆星海",22,True))
        subtitle=muted_label("PRIESTESS / MEMORY ATLAS  ·  "+card.name+" 的独立空间",10);subtitle.setWordWrap(False);hv.addWidget(subtitle);header.addLayout(hv);header.addStretch()
        live=label("● 离线演示 · 本地记录" if self.demo else "● 本地记录",10);live.setProperty("tone","confirmed");header.addWidget(live);lay.addLayout(header)
        totals=QHBoxLayout();totals.setSpacing(9);indicators=[]
        for name,tint in (("原始记录（近1200）",self.colors["text"]),("重要记忆",self.colors["green"]),("核心记忆","#f7d999" if self.colors is DARK else "#8a651e"),("最近提供上下文",self.colors["accent"])):
            frame=card_frame("metricCard");fl=QVBoxLayout(frame);fl.setContentsMargins(12,7,12,8);fl.setSpacing(2)
            fl.addWidget(muted_label(name,10));n=label("0",19,True);n.setStyleSheet("font-size:24px;font-weight:700;color:"+tint+";");fl.addWidget(n);indicators.append(n);totals.addWidget(frame,1)
        lay.addLayout(totals)
        controls=QHBoxLayout();controls.setSpacing(8)
        search=HintLineEdit();search.setPlaceholderText("搜索记忆或原始聊天记录…");search.setObjectName("galaxySearch");controls.addWidget(search,1)
        kinds=QComboBox();kinds.setObjectName("galaxyKind");kinds.addItem("全部类型","all")
        for k,name in (*KIND_LABEL.items(),("other","其他"),("archive","原始记录")):kinds.addItem(name,k)
        controls.addWidget(kinds)
        states=QComboBox();states.setObjectName("galaxyStatus");states.addItem("全部状态","all")
        for k,name in STATUS_LABEL.items():states.addItem(name,k)
        for k,name in (("ordinary","普通记忆"),("important","重要记忆"),("core","核心记忆"),("archive","普通原始记录"),("recalled","最近提供上下文"),("followup_pending","待处理回访"),("followup_closed","已结束回访")):states.addItem(name,k)
        controls.addWidget(states);lay.addLayout(controls)
        split=QSplitter(Qt.Orientation.Horizontal);split.setChildrenCollapsible(False);split.setHandleWidth(10);lay.addWidget(split,1)
        graph=GalaxyCanvas(getattr(self,"_chat_pix",QPixmap()),card.name);graph.setObjectName("memoryGalaxy");split.addWidget(graph)
        right=card_frame("panel");right.setMinimumWidth(300);rl=QVBoxLayout(right);rl.setSizeConstraint(QVBoxLayout.SizeConstraint.SetMinimumSize);rl.setContentsMargins(13,10,13,10);rl.setSpacing(7)
        rec_count=muted_label("当前记录",11);rl.addWidget(rec_count)
        items=QListWidget();items.setObjectName("galaxyRecords");items.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);items.setTextElideMode(Qt.TextElideMode.ElideRight);items.setToolTip("筛选、搜索或点星球定位；敏感记忆不会绘入星海。");items.setMinimumHeight(82);items.setMaximumHeight(135);rl.addWidget(items,1)
        rl.addWidget(label("记忆详情",13,True));status=label("选择一颗星",10);status.setObjectName("statusPill");status.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Preferred);rl.addWidget(status)
        detail=HintTextEdit();detail.setObjectName("galaxyDetail");detail.setReadOnly(True);detail.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth);detail.setMinimumHeight(104);detail.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Ignored);detail.setPlaceholderText("点击星球或列表查看记录和来源");rl.addWidget(detail,2)
        footer=card_frame("panel");footer_layout=QVBoxLayout(footer);footer_layout.setContentsMargins(9,7,9,7);footer_layout.setSpacing(6)
        tier_hint=muted_label("选择已确认记忆后可以调整层级。",9);tier_hint.setObjectName("galaxyTierHint");footer_layout.addWidget(tier_hint)
        tiers=QComboBox();tiers.setObjectName("galaxyTier");tiers.addItem("普通记忆","ordinary");tiers.addItem("重要记忆","important");tiers.addItem("核心记忆","core")
        tiers.setPlaceholderText("尚未选择可标记记忆");tiers.setCurrentIndex(-1)
        edit_tier=QHBoxLayout();edit_tier.addWidget(tiers,1);apply_mark=button("应用标记");apply_mark.setObjectName("galaxyApplyTier");edit_tier.addWidget(apply_mark);footer_layout.addLayout(edit_tier)
        source_btn=button("查看原始来源");source_btn.setObjectName("galaxySource");source_btn.setEnabled(False);footer_layout.addWidget(source_btn)
        cancel_followup=button("不再回访这件事");cancel_followup.setObjectName("galaxyCancelFollowup");cancel_followup.setEnabled(False);footer_layout.addWidget(cancel_followup)
        details_scroll=QScrollArea();details_scroll.setObjectName("galaxyDetailsScroll");details_scroll.setWidgetResizable(True);details_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);details_scroll.setMinimumWidth(330);details_scroll.setWidget(right)
        side=QWidget();side.setMinimumWidth(345);side_layout=QVBoxLayout(side);side_layout.setContentsMargins(0,0,0,0);side_layout.setSpacing(6);side_layout.addWidget(details_scroll,1);side_layout.addWidget(footer)
        split.addWidget(side);split.setSizes([920,375]);split.setStretchFactor(0,1);split.setStretchFactor(1,0)
        timeline=QHBoxLayout();tl=muted_label("时间回放",10);timeline.addWidget(tl);slider=QSlider(Qt.Orientation.Horizontal);slider.setObjectName("galaxyTimeline");timeline.addWidget(slider,1)
        playback=button("时间回放");timeline.addWidget(playback);lay.addLayout(timeline)
        bottom=QHBoxLayout()
        for text,color in (("● 原始记录","#daeaf8"),("● 重要","#9cf3df"),("● 核心","#f7d999"),("◉ 近期上下文","#c5aefb"),("◌ 未核实","#b6c6e0"),("◌ 待回访","#8fbaff")):
            q=muted_label(text,9);q.setStyleSheet("color:"+ (color if self.colors is DARK else self.colors["muted"])+";font-size:12px;");bottom.addWidget(q)
        bottom.addStretch();rotate_btn=button("开始旋转");rotate_btn.setObjectName("galaxyRotate");bottom.addWidget(rotate_btn);bottom.addWidget(button("−",lambda:graph.zoom_by(1/1.14)));bottom.addWidget(button("重置视角",graph.reset_view));bottom.addWidget(button("＋",lambda:graph.zoom_by(1.14)));bottom.addWidget(button("关闭",d.accept));lay.addLayout(bottom)
        state={"mems":[],"archive":[],"tiers":{},"recalled":set(),"revision":None,"signature":None,"last_row":None,"selected":None,"filtered":{},"raw_filtered":{},"timeline":[],"followups":{},"followup_enabled":False}
        def replay_index(value=None):
            value=slider.value() if value is None else value
            return min(len(state["timeline"]),round(value*len(state["timeline"])/max(1,slider.maximum())))
        def paint_details(mid):
            state["selected"]=mid;cancel_followup.setEnabled(False)
            if mid in state["raw_filtered"]:
                raw=state["raw_filtered"][mid];graph.select_archive(mid)
                status.setText("原始聊天 · "+("用户" if raw["role"]=="user" else "伙伴"))
                detail.setPlainText(raw["text"]+"\n\n会话："+raw["conversation"]+"\n时间："+raw["timestamp"]+"\n原始记录仅供回看。只有已确认记忆才能标记层级；原始记录没有事件回访。")
                source_btn.setEnabled(True);tiers.setCurrentIndex(-1);tiers.setEnabled(False);apply_mark.setEnabled(False);tier_hint.setText("原始聊天只能回看，不能直接标记为记忆。");apply_mark.setToolTip("原始聊天不是已确认记忆，不能直接提升层级。");cancel_followup.setToolTip("原始聊天没有事件回访。");return
            m=state["filtered"].get(mid)
            if not m:
                state["selected"]=None;detail.clear();status.setText("选择一颗星")
                source_btn.setEnabled(False);tiers.setCurrentIndex(-1);tiers.setEnabled(False);apply_mark.setEnabled(False);tier_hint.setText("暂无符合筛选的记忆，切换「全部类型」或新增记忆。");graph.select(None);return
            graph.select(mid);when=m.timestamp
            try:when=datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")
            except (ValueError,TypeError):pass
            tag=state["tiers"].get(mid,"ordinary")
            info=STATUS_LABEL.get(m.status,m.status)+"  ·  "+{"ordinary":"普通","important":"重要","core":"核心"}[tag]+"  ·  "+KIND_LABEL.get(memory_group(m),"其他")
            if m.sensitive:info+="  ·  敏感 / 不绘制"
            status.setText(info);context="最近一轮提供给对话上下文（并非模型一定使用）" if mid in state["recalled"] else "最近一轮未提供此记录"
            events={"open":"用户曾计划，结果未核实","resolved":"用户报告结果","cancelled":"用户表示取消","expired":"已过期"}
            meta=("\n事件状态："+events.get(m.event_state,"未核实")+"\n事件日期："+(m.event_date or "未核实")) if m.event_state else ""
            if m.valid_until:
                meta+="\n有效至："+m.valid_until+"（到期不自动删除）"
                if m.valid_until<datetime.now().astimezone().date().isoformat() and m.event_state=="open":meta+="\n已过期，结果仍未核实"
            meta+="\n上下文引用次数："+str(m.recall_count)+"（不是实际使用次数）"
            f=state["followups"].get(mid);fstate=f["state"] if f else ""
            if m.event_state=="open" or f:
                names={"pending":"待回访","queued":"待处理","delivered":"已回访","cancelled":"已撤销","expired":"已过期","unknown":"上次投递未核实（不会重发）"}
                shown=names.get(fstate,"尚未安排")
                if fstate in ("pending","queued") and not state["followup_enabled"]:shown="已暂停（关闭普通主动陪伴）"
                status.setText(info+" · "+shown)
                meta+="\n普通回访："+shown
                if f and fstate in ("pending","queued"):
                    try:meta+="\n最早尝试："+datetime.fromisoformat(f["due_at"]).astimezone().strftime("%Y-%m-%d %H:%M")+"（受勿扰与频控影响）"
                    except (ValueError,TypeError):pass
                cancel_followup.setEnabled(m.status=="confirmed" and not m.sensitive and m.event_state=="open" and (not f or fstate in ("pending","queued")))
            detail.setPlainText(m.text+"\n\n记录时间："+when+"\n来源记录："+str(len(m.source_ids))+" 条\n"+context+meta)
            apply_mark.setToolTip("只能标记已确认的非敏感记忆。");cancel_followup.setToolTip("仅可撤销仍有效的事件回访。");source_btn.setEnabled(bool(m.source_ids));editable=m.status=="confirmed" and not m.sensitive
            tiers.setEnabled(editable);apply_mark.setEnabled(editable);tiers.setCurrentIndex(tiers.findData(tag) if editable else -1)
            tier_hint.setText("选择层级后点击应用标记。" if editable else "未核实记忆需要先在小屋确认。" if m.status=="unverified" and not m.sensitive else "仅可标记已确认的非敏感记忆。")
        def selected(item):paint_details(item.data(ROLE) if item else None)
        def show_sources():
            mid=state["selected"]
            if not mid:return
            if mid in state["raw_filtered"]:
                raw=state["raw_filtered"][mid]
                srcs=QDialog(d);srcs.setWindowTitle("原始聊天记录");srcs.resize(580,410);sl=QVBoxLayout(srcs)
                sl.addWidget(label(raw["conversation"],14,True));body=HintTextEdit();body.setReadOnly(True);body.setPlainText(raw["timestamp"]+"\n\n"+raw["text"]);sl.addWidget(body);sl.addWidget(button("关闭",srcs.accept));srcs.exec();return
            try:rows=self.w.memory_source_messages(scope,mid)
            except KeyError:note(d,"记录已变化","请重新打开星海确认当前状态。");return
            if not rows:note(d,"来源说明","该记录可能来自手动添加或旧版导入，当前没有可解析的原始用户消息。");return
            srcs=QDialog(d);srcs.setWindowTitle("原始来源");srcs.resize(580,410);sl=QVBoxLayout(srcs)
            sl.addWidget(label("原始用户消息",14,True));body=HintTextEdit();body.setReadOnly(True);body.setPlainText("\n\n".join(x["created_at"]+"\n"+x["content"] for x in rows));sl.addWidget(body);sl.addWidget(button("关闭",srcs.accept));srcs.exec()
        source_btn.clicked.connect(show_sources)
        def cancel_selected():
            mid=state["selected"]
            if not mid or mid not in state["filtered"]:return
            if cancel_memory_followup(self.w,scope,mid):
                refresh(True);self.refresh_memory()
            else:note(d,"没有待撤销回访","这条记录当前没有可撤销的有效事件回访。")
        cancel_followup.clicked.connect(cancel_selected)
        def mark():
            mid=state["selected"]
            if mid not in state["filtered"]:return
            try:self.w.set_memory_tier(scope,mid,tiers.currentData());refresh(True);self.refresh_memory()
            except (KeyError,ValueError) as e:note(d,"无法标记",str(e))
        apply_mark.clicked.connect(mark)
        def populate(*_,preview=False):
            q=search.text().strip().casefold();kind=kinds.currentData();mode=states.currentData();old=state["selected"];recent=state["recalled"]
            allowed=set(state["timeline"] if preview else state["timeline"][:replay_index()])
            def mem_match(m):
                tag=state["tiers"].get(m.id,"ordinary")
                f=state["followups"].get(m.id,{}).get("state","")
                return m.id in allowed and (not q or q in m.text.casefold()) and (kind=="all" or kind=="episode" and m.kind=="episode" or memory_group(m)==kind) and (mode=="all" or (mode=="recalled" and m.id in recent) or m.status==mode or mode==tag and (mode!="ordinary" or m.status=="confirmed") or mode=="followup_pending" and f in ("pending","queued") or mode=="followup_closed" and f in ("delivered","cancelled","expired","unknown"))
            matches=[m for m in state["mems"] if mem_match(m)]
            raw=[m for m in state["archive"] if m["id"] in allowed and kind in ("all","archive") and mode in ("all","archive") and (not q or q in (m["text"]+" "+m["conversation"]).casefold())]
            if preview:
                graph.set_records(matches,recent,state["tiers"],[mid for mid,f in state["followups"].items() if f["state"] in ("pending","queued") and state["followup_enabled"]]);graph.set_archive(raw)
                graph.set_replay_ids(set(state["timeline"][:replay_index()]));return
            state["filtered"]={m.id:m for m in matches};state["raw_filtered"]={m["id"]:m for m in raw}
            items.blockSignals(True);items.clear();idx=None
            # Search/filter all records, but cap list widgets on low-spec PCs.
            visible=matches[:500]
            if len(matches)>500 and old in state["filtered"] and all(x.id!=old for x in visible):visible=visible[:499]+[state["filtered"][old]]
            for m in visible:
                prefix=STATUS_LABEL.get(m.status,m.status);tag=state["tiers"].get(m.id,"ordinary")
                f=state["followups"].get(m.id,{}).get("state")
                if f in ("pending","queued"):prefix+=" · "+("待回访" if state["followup_enabled"] else "回访暂停")
                item=QListWidgetItem({"core":"◆ ","important":"● ","ordinary":"◌ "}[tag]+prefix+" · "+m.text[:37]);item.setData(ROLE,m.id)
                item.setForeground(QColor(self.colors["accent"] if tag=="core" else self.colors["green"] if tag=="important" else self.colors["muted"]));items.addItem(item)
                if m.id==old:idx=items.count()-1
            if q or kind=="archive" or mode=="archive" or not matches:
                room=max(0,500-items.count());shown=raw[:room]
                if room and old in state["raw_filtered"] and all(x["id"]!=old for x in shown):shown=shown[:room-1]+[state["raw_filtered"][old]]
                for m in shown:
                    item=QListWidgetItem("原始 · "+m["text"][:45].replace("\n"," "));item.setData(ROLE,m["id"]);items.addItem(item)
                    if m["id"]==old:idx=items.count()-1
            graph.set_records(matches,recent,state["tiers"],[mid for mid,f in state["followups"].items() if f["state"] in ("pending","queued") and state["followup_enabled"]]);graph.set_archive(raw)
            rec_count.setText(f"记忆 {len(matches)} 条  ·  原始星点 {len(raw)}"+(" · 列表最多500条，搜索完整范围" if len(matches)>500 or len(raw)>500 else ""))
            tl.setText(f"时间回放 {replay_index()}/{len(state['timeline'])}")
            if idx is None and items.count() and old not in state["raw_filtered"]:
                idx=next((i for i in range(items.count()) if items.item(i).data(ROLE) in recent),0)
            items.setCurrentRow(idx if idx is not None else -1);items.blockSignals(False)
            if old in state["raw_filtered"]:paint_details(old)
            else:selected(items.currentItem())
        def datekey(value):
            try:return datetime.fromisoformat(value).timestamp()
            except (ValueError,TypeError,OverflowError):return 0
        def refresh(force=False):
            try:
                rev=self.w.memory_revision(scope);context=tuple(self.w.latest_context_evidence(scope));last=self.w.observatory_last_row(scope)
                followups=followup_projection(self.w,scope);enabled=bool(self.w.option("proactive",False))
                if (slider.isSliderDown() or playback_timer.isActive()) and not force:return
                if not force and rev==state["revision"] and context==state["signature"] and last==state["last_row"] and followups==state["followups"] and enabled==state["followup_enabled"]:return
                was_latest=slider.value()==slider.maximum();old_index=replay_index()
                state.update(mems=self.w.list_memories(scope,include_superseded=True),archive=self.w.observatory_archive(scope),tiers=self.w.memory_tiers(scope),revision=rev,signature=context,last_row=last,followups=followups,followup_enabled=enabled)
                visible_ids={m.id for m in state["mems"] if not m.sensitive and m.status=="confirmed"};state["recalled"]=set(context)&visible_ids
                timeline=sorted([(datekey(m.timestamp),m.id) for m in state["mems"]]+[(datekey(m["timestamp"]),m["id"]) for m in state["archive"]],key=lambda x:(x[0],x[1]))
                state["timeline"]=[i for _,i in timeline]
                slider.blockSignals(True)
                resolution=max(1000,len(timeline)*8) if timeline else 0
                slider.setRange(0,resolution);slider.setSingleStep(max(1,round(resolution/max(1,len(timeline)))))
                slider.setPageStep(max(1,resolution//10))
                slider.setValue(resolution if was_latest or force else round(min(old_index,len(timeline))*resolution/max(1,len(timeline))))
                slider.blockSignals(False)
                counts=(len(state["archive"]),sum(v=="important" for v in state["tiers"].values()),sum(v=="core" for v in state["tiers"].values()),len(state["recalled"]))
                for w,n in zip(indicators,counts):w.setText(str(n))
                populate()
            except (KeyError,ValueError):return
        def pick(mid):
            for n in range(items.count()):
                if items.item(n).data(ROLE)==mid:items.setCurrentRow(n);return
            paint_details(mid)
        search.textChanged.connect(populate);kinds.currentIndexChanged.connect(populate);states.currentIndexChanged.connect(populate)
        # Keep drag position and count live; expensive list repopulation is deferred until release.
        def preview_replay(value):
            tl.setText(f"时间回放 {replay_index(value)}/{len(state['timeline'])}")
            if slider.isSliderDown() or playback_timer.isActive():graph.set_replay_ids(set(state["timeline"][:replay_index(value)]))
            else:graph.set_replay_ids(None);populate()
        slider.sliderPressed.connect(lambda:populate(preview=True))
        slider.valueChanged.connect(preview_replay)
        slider.sliderReleased.connect(lambda:(graph.set_replay_ids(None),populate()))
        items.currentItemChanged.connect(lambda i,o:selected(i));graph.picked.connect(pick);graph.archive_picked.connect(pick)
        playback_timer=QTimer(d);playback_timer.setTimerType(Qt.TimerType.PreciseTimer);playback_timer.setInterval(55)
        def step():
            if slider.value()>=slider.maximum():playback_timer.stop();graph.set_replay_ids(None);populate();playback.setText("时间回放");return
            slider.setValue(min(slider.maximum(),slider.value()+max(1,slider.maximum()//100)))
        playback_timer.timeout.connect(step)
        def play():
            if playback_timer.isActive():playback_timer.stop();graph.set_replay_ids(None);populate();playback.setText("继续回放");return
            if slider.value()>=slider.maximum():slider.setValue(0)
            populate(preview=True);playback_timer.start();playback.setText("暂停回放")
        playback.clicked.connect(play)
        def interrupt_play():
            if playback_timer.isActive():playback_timer.stop();playback.setText("继续回放")
        slider.sliderPressed.connect(interrupt_play)
        orbit=QTimer(d);orbit.setTimerType(Qt.TimerType.PreciseTimer);orbit.setInterval(16);last_spin=[0.0]
        def spin():
            if graph._press is None:
                now=time.monotonic();graph.yaw+=min(.05,now-last_spin[0])*.18;last_spin[0]=now;graph.update()
            else:last_spin[0]=time.monotonic()
        orbit.timeout.connect(spin)
        def toggle_orbit():
            if orbit.isActive():orbit.stop();rotate_btn.setText("开始旋转")
            else:last_spin[0]=time.monotonic();orbit.start();rotate_btn.setText("暂停旋转")
        rotate_btn.clicked.connect(toggle_orbit)
        timer=QTimer(d);timer.timeout.connect(refresh);timer.start(1600);refresh(True)
        if not self.w.option("reduced_motion",False):toggle_orbit()
        QTimer.singleShot(0,graph.setFocus)
        d.exec();timer.stop();playback_timer.stop();orbit.stop()
    def pick_memory(self,id):
        for i in range(self.memories.count()):
            if self.memories.item(i).data(ROLE)==id:self.memories.setCurrentRow(i);break
    def selected_memory(self):
        item=self.memories.currentItem()
        if not item:return None
        id=item.data(ROLE)
        return next((m for m in self.w.list_memories(self.scope,include_superseded=True) if m.id==id),None)
    def memory_detail(self,_item=None):
        m=self.selected_memory()
        if m:
            note(self,"记忆详情",f"{m.text}\n\n状态：{ {'confirmed':'已确认','unverified':'未核实','superseded':'被替代'}.get(m.status,m.status)}\n类型：{m.kind}\n来源：{', '.join(m.source_ids)}\n时间：{m.timestamp}\n敏感：{'是' if m.sensitive else '否'}")
    def add_memory(self):
        t,ok=QInputDialog.getMultiLineText(self,"新增记忆","记录你要她记住的内容；默认未核实。")
        if ok and t.strip():
            try:self.w.propose(self.scope,t,("manual:"+str(uuid.uuid4()),),kind="fact");self.refresh_memory()
            except Exception as e:note(self,"无法保存",str(e))
    def confirm_memory(self):
        m=self.selected_memory()
        if not m:return
        if m.sensitive and not confirm(self,"敏感记忆","确认后仍不会自动发送给模型。确定？"):return
        try:self.w.confirm(self.scope,m.id);self.refresh_memory()
        except Exception as e:note(self,"无法确认",str(e))
    def correct_memory(self):
        m=self.selected_memory()
        if not m:return
        t,ok=QInputDialog.getMultiLineText(self,"纠正记忆","以这条新信息替换旧记忆，旧内容不会再用于模型：",m.text)
        if ok and t.strip():
            try:
                mid=self.w.propose(self.scope,t,("manual:"+str(uuid.uuid4()),),kind=m.kind,sensitive=m.sensitive)
                self.w.correct(self.scope,m.id,mid);self.refresh_memory()
            except Exception as e:note(self,"无法纠正",str(e))
    def forget_memory(self):
        m=self.selected_memory()
        if not m:return
        if confirm(self,"忘记记忆","从未来召回和星图删除这条记忆，并排除来源消息；原始聊天仍可查看。确定？"):
            self.w.forget(self.scope,m.id);self.refresh_memory()
    def _store_card(self,c):
        if c.avatar_path:
            p=Path(c.avatar_path);dest=self.w.path.parent/"avatars"/(c.character_id+".png")
            pix=QPixmap(str(p))
            if pix.isNull():raise ValueError("头像无效")
            dest.parent.mkdir(parents=True,exist_ok=True)
            if not pix.scaled(256,256,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation).save(str(dest),"PNG"):raise ValueError("头像保存失败")
            c=replace(c,avatar_path=str(dest))
        self.w.put_character(c)
        return c
    def new_role(self):
        d=CardDialog(self)
        if d.exec()==QDialog.DialogCode.Accepted:
            try:c=self._store_card(d.data());self.reload_roles(c.character_id)
            except Exception as e:note(self,"无法创建",str(e))
    def edit_role(self):
        c=self.w.card(self.scope.character_id);d=CardDialog(self,c)
        if d.exec()==QDialog.DialogCode.Accepted:
            try:self._store_card(d.data(c.character_id));self.reload_roles(c.character_id)
            except Exception as e:note(self,"无法保存",str(e))
    def archive_role(self):
        if self.worker:note(self,"生成中","请先停止当前生成。");return
        if confirm(self,"归档角色","角色将不再显示，聊天和记忆仍保留，待回访会取消。"):
            try:self.w.archive_character(self.scope.character_id);self.scope=None;self.reload_roles()
            except Exception as e:note(self,"无法归档",str(e))
    def restore_role(self):
        rows=self.w.archived()
        if not rows:note(self,"没有归档角色","目前没有需要恢复的角色。");return
        choices=[name+" · "+id[:8] for id,name in rows]
        selected,ok=QInputDialog.getItem(self,"恢复角色","选择",choices,0,False)
        if ok:
            id=rows[choices.index(selected)][0];self.w.restore_character(id);self.reload_roles(id)
    def delete_role(self):
        if self.worker:note(self,"生成中","请先停止当前生成。");return
        name=self.w.card(self.scope.character_id).name
        if not confirm(self,"永久删除角色及数据",f"删除 {name} 的当前应用本地聊天、记忆、角色状态和待回访。这不可撤销，旧版数据库与以前导出的备份不受影响。是否继续？"):return
        try:self.w.delete_character(self.scope.character_id);self.scope=None;self.reload_roles()
        except Exception as e:note(self,"无法删除",str(e))
    def export_role(self):
        p,_=QFileDialog.getSaveFileName(self,"导出角色卡（不含记忆/密钥）","","JSON (*.json)")
        if p:
            d=asdict(self.w.card(self.scope.character_id));d.pop("character_id",None);d.pop("avatar_path",None)
            try:
                with open(p,"x",encoding="utf-8") as f:json.dump(d,f,ensure_ascii=False,indent=2)
            except Exception as e:note(self,"无法导出",str(e))
    def import_role(self):
        p,_=QFileDialog.getOpenFileName(self,"导入角色卡","","JSON (*.json)")
        if p:
            try:
                if Path(p).stat().st_size>65536:raise ValueError("角色卡过大")
                d=json.loads(Path(p).read_text(encoding="utf-8"))
                allowed={"name","identity","tone","traits","examples","boundaries","warmth","teasing","initiative","speech_profile"}
                d={k:v for k,v in d.items() if k in allowed}
                for k in ("traits","examples","boundaries"):d[k]=tuple(str(x)[:100] for x in d.get(k,[])[:6])
                c=CharacterCard(str(uuid.uuid4()),**d);self.w.put_character(c);self.reload_roles(c.character_id)
            except Exception as e:note(self,"无法导入",str(e))
    def update_status(self):
        self.model_status.setText("离线演示 · 不联网" if self.demo else "已授权模型 · "+(self.config.model if self.config else "待配置"))
        self.send_btn.setEnabled(self.worker is None);self.image_btn.setEnabled(self.worker is None)
        self.stop_btn.setEnabled(self.worker is not None)
    def settings(self):
        if self._settings_open:return
        self._settings_open=True
        try:self._settings_dialog()
        finally:self._settings_open=False
    def _settings_dialog(self):
        if self.proactive_worker:self.proactive_worker.stop()
        if self.life_worker:note(self,"探索或反思中","请等待当前后台任务结束后再修改模型设置。");return
        if self.worker:note(self,"正在回复","请等待当前回复结束或先停止回复。");return
        d=SettingsDialog(self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:
            config=None
            if not d.demo.isChecked():
                config=ModelConfig(d.url.text().strip(),d.model.text().strip(),d.key.text().strip(),False,d.max_tok.value())
                config.endpoint()
                if not confirm(self,"启用模型服务","将当前消息、必要历史、角色设定及相关已确认记忆发送至你填写的 API 地址，可能收费。密钥仅本次运行保留；是否确认？"):return
                config=replace(config,consent=True)
            ai=bool(d.proactive.isChecked() and d.proactive_ai.isChecked() and config is not None)
            if ai and not confirm(self,"AI 主动陪伴授权","每次非约定问候最多调用当前模型一次，100 输出 token，失败也占每日次数；发送场景、角色语言风格与非敏感已确认事件主题，不发送聊天记录或其他记忆，密钥仅用于 API 认证，不进入消息正文。遵守勿扰和频控。本次运行有效。是否开启？"):ai=False
            self.proactive_ai=ai
            self.demo=d.demo.isChecked();self.config=config
            for k,v in {"endpoint":d.url.text().strip(),"model":d.model.text().strip(),"max_tokens":d.max_tok.value(),"proactive":d.proactive.isChecked(),"quiet_start":d.quiet1.value(),"quiet_end":d.quiet2.value(),"daily_limit":d.cap.value(),"pet":d.pet.isChecked(),"natural_pacing":d.pace.isChecked(),"reduced_motion":d.motion.isChecked(),"tray":d.tray.isChecked(),"voice":d.voice.isChecked()}.items():self.w.set_option(k,v)
            self.pet.low_motion=d.motion.isChecked();self.pet.setVisible(d.pet.isChecked());self.refresh_all()
        except Exception as e:note(self,"配置无效",str(e))
    def toggle_pet(self):
        self.pet.setVisible(not self.pet.isVisible());self.w.set_option("pet",self.pet.isVisible());self.pet_btn.setText("桌宠 · 开启" if self.pet.isVisible() else "桌宠")
    def toggle_proactive(self):
        new=not self.w.option("proactive",False)
        if new and not confirm(self,"主动陪伴","仅在本地窗口中，根据已确认事件或日常问候低频发消息；默认本地生成，可在陪伴设置单独授权 AI 生成（可能收费）。不发送到 QQ。是否开启？"):return
        if not new:
            self.proactive_ai=False
            if self.proactive_worker:self.proactive_worker.stop()
        self.w.set_option("proactive",new);self.refresh_all()
        if new:self.service.daily_candidate(self.scope)
    def _choose_image(self):
        if self.worker:return
        self.attachment_panel.choose()
    def _paste_image(self,mime):
        if self.worker:return
        self.attachment_panel.accept_mime(mime)
    def send(self):
        if self.proactive_worker:self.proactive_worker.stop()
        if self.worker or not self.scope:return
        text=self.input.toPlainText().strip()
        image=self.attachment_panel.payload
        if not text and image is None:return
        if image is not None:
            if self.demo or not supports_vision(self.config):
                note(self,"图片尚未发送","当前模型未获图片能力授权。请在设置启用官方 DeepSeek Flash 后重试，图片仍留在预览中。");return
            if not confirm(self,"发送图片至 DeepSeek","将这张规范化图片、当前文字和必要聊天文字上下文发送至官方 DeepSeek（当前已授权 Flash 模型），可能产生 API 费用。原图不在本地聊天数据库存档；模型回复会正常存成文字聊天记录。请先裁剪敏感信息。只发送这一次图片，是否确认？"):return
        try:
            tid,current=self.w.begin(self.scope,image_message_text(text) if image is not None else text)
        except Exception as e:note(self,"发送失败",str(e));return
        self.attachment_panel.clear()
        self.input.clear();self.status.setText("正在生成…");self.worker_scope=self.scope;self.preview_text=""
        self.worker=ProviderWorker(self.service,self.scope,tid,current,self.config,self.demo,bool(self.w.option("natural_pacing",True)),attachment=image)
        self.worker.preview.connect(self.on_preview);self.worker.result.connect(self.on_result);self.worker.error.connect(self.on_error);self.worker.cancelled.connect(self.on_cancel);self.worker.finished.connect(self.on_finished)
        self.pet.set_state("working");self.update_status();self.refresh_chat();self.worker.start()
    def stop(self):
        if self.tts is not None:self.tts.stop()
        if self.worker:self.worker.stop();self.status.setText("正在停止，不保存残缺回复…")
    def on_preview(self,text):
        self.preview_text=text
        if self.scope==self.worker_scope and self.temporary:
            self.temporary.setText(text or "正在想……")
            self.temporary.setFixedHeight(self.temporary.heightForWidth(self.temporary.width()))
            if self._follow_chat_tail:QTimer.singleShot(0,self._keep_chat_tail)
    def on_result(self,r):
        self.pet.set_state({"celebrate":"celebrate","concerned":"waiting"}.get(r.appraisal.pet,"idle"))
        receipts=getattr(r,"memory_receipts",())
        confirmed=sum(x[1]=="confirmed" for x in receipts);pending=sum(x[1]=="unverified" for x in receipts)
        base="聊天已存档" if not self.demo else "离线演示 · 非真实模型回复"
        if confirmed or pending:
            base+=" · 记忆："+("已确认 "+str(confirmed) if confirmed else "")+(" / " if confirmed and pending else "")+("待核实 "+str(pending) if pending else "")
        elif not self.demo:base+=" · 本轮无新增记忆"
        self.status.setText(base)
        if self.scope==self.worker_scope and self.w.option("voice",False):
            try:
                if self.tts is None:
                    from PyQt6.QtTextToSpeech import QTextToSpeech
                    self.tts=QTextToSpeech(self)
                self.tts.say(r.text)
            except (ImportError,RuntimeError):self.status.setText("文本已保存；系统语音暂不可用。")
    def on_error(self,err):
        tail=" 原图未保存；重试需要重新添加图片。" if self.worker and self.worker.was_image else " 原话已保留；请检查设置中的「测试连接」，再重试。"
        self.status.setText("发送失败："+err+tail);self.pet.set_state("failed")
    def on_cancel(self):self.status.setText("已停止。未保存残缺回复。");self.pet.set_state("idle")
    def on_finished(self):
        if self.worker:
            self.worker.deleteLater();self.worker=None;self.worker_scope=None
        self.preview_text="";self.refresh_all()
        if self.scope:
            for row in self.w.conversations(self.scope.character_id):
                for i in range(self.convs.count()):
                    if self.convs.item(i).data(ROLE)==row["id"]:self.convs.item(i).setText(row["title"])
        if self.closing:self.close()
    def open_life(self):
        if not self.scope:return
        dlg=LifeDialog(self,self.scope);dlg.exec();self.refresh_all()
    def start_life(self,scope,manual=False):
        if self.closing or self.life_worker or self.worker or self.proactive_worker:return False
        if not self.service.life.settings(scope)[0]:return False
        self.next_life_check=time.monotonic()+120
        self.life_worker=LifeWorker(self.service.life,scope,allow_network=not self.demo,reflection=self.service.reflection,config=self.config if not self.demo else None)
        self.life_worker.result.connect(self.life_result)
        self.life_worker.finished.connect(self.life_finished)
        self.life_worker.start();return True
    def life_result(self,result):
        if result and self.life_worker and not self.closing and self.scope==self.life_worker.scope:self.status.setText("角色探索日志已更新。")
    def life_finished(self):
        if self.life_worker:self.life_worker.deleteLater();self.life_worker=None
        if self.closing:self.close()
    def tick(self):
        if not self.scope or self.worker or self.closing or self._settings_open:return
        if time.monotonic()>=self.next_life_check and not self.input.toPlainText().strip() and self.attachment_panel.payload is None:
            self.next_life_check=time.monotonic()+120
            self.start_life(self.scope)
        if self.w.refresh_simulated_life(self.scope.character_id):self.refresh_all()
        self.service.daily_candidate(self.scope)
        reconcile_followups(self.w,datetime.now().astimezone())
        # User appointments belong to their original conversation, even if currently viewing another role.
        with self.w.connect() as db:
            rows=db.execute("SELECT DISTINCT e.conversation_id FROM proactive_events e JOIN characters c ON c.id=e.character_id WHERE e.state='pending' AND c.enabled=1").fetchall()
        scopes=[]
        for row in rows:
            try:scopes.append(self.w.scope(row[0]))
            except (KeyError,ValueError):continue
        if not scopes or self.proactive_worker:return
        typing=bool(self.input.toPlainText().strip() or self.input._preedit or self.attachment_panel.payload is not None)
        cfg=self.config if self.proactive_ai and not self.demo and not self.life_worker else None
        if cfg is not None:
            self.proactive_worker=ProactiveWorker(self.service,scopes,cfg,typing)
            self.proactive_worker.notice.connect(self.proactive_notice);self.proactive_worker.finished.connect(self.proactive_finished);self.proactive_worker.start()
        else:
            for scope in scopes:
                try:
                    text=self.service.proactive_tick(scope,user_typing=typing)
                    if text:self.proactive_notice(scope,text)
                except Exception:continue
    def stop_proactive_if_typing(self):
        if self.proactive_worker and (self.input.toPlainText().strip() or self.input._preedit or self.attachment_panel.payload is not None):self.proactive_worker.stop()
    def proactive_notice(self,scope,text):
        if self.closing:return
        if scope==self.scope:self.refresh_all()
        else:self.status.setText(self.w.card(scope.character_id).name+" 发来一条本地消息。")
        self.pet.set_state("wave")
        if self.tray and not self.isVisible():self.tray.showMessage("普瑞赛斯","你的伙伴发来了一条本地消息",QSystemTrayIcon.MessageIcon.Information,5000)
    def proactive_finished(self):
        if self.proactive_worker:self.proactive_worker.deleteLater();self.proactive_worker=None
        if self.closing:self.close()
    def import_legacy(self):
        if self.worker:note(self,"生成中","请先停止当前生成。");return
        path,_=QFileDialog.getOpenFileName(self,"选择已备份的旧版 SQLite 副本","","SQLite (*.db *.sqlite *.sqlite3)")
        if not path:return
        if not confirm(self,"只读导入旧版","只导入归属明确的私人会话，跳过有遗忘记录的角色、外部联系人、未核实来源与敏感记忆。不覆盖旧数据库。导入记忆标为未核实。是否继续？"):return
        try:
            from ..core.v2.migration import import_legacy
            result=import_legacy(self.w,path);self.reload_roles()
            note(self,"导入完成",f"新增角色 {result['characters']}、会话 {result['conversations']}、消息 {result['messages']}、未核实记忆 {result['unverified_memories']}。因归属/遗忘/内容不明确跳过 {result['skipped_sessions']} 个会话。原文件不变。")
        except Exception as e:note(self,"导入未完成",str(e))
    def backup(self):
        p,_=QFileDialog.getSaveFileName(self,"导出加密备份","","Priestess backup (*.p2backup)")
        if not p:return
        a,ok=QInputDialog.getText(self,"设置备份密码","至少 8 位；请妥善保管",QLineEdit.EchoMode.Password)
        if not ok:return
        b,ok=QInputDialog.getText(self,"再次输入","确认密码",QLineEdit.EchoMode.Password)
        if not ok or a!=b:note(self,"未导出","密码不一致或取消");return
        try:
            from ..core.v2.backup import export
            export(self.w,p,a);note(self,"备份完成","已导出加密 SQLite 备份。不包括 API 密钥或独立头像文件。")
        except Exception as e:note(self,"备份失败",str(e))
    def restore(self):
        p,_=QFileDialog.getOpenFileName(self,"选择加密备份","","Priestess backup (*.p2backup)")
        if not p:return
        folder=QFileDialog.getExistingDirectory(self,"选择全新的恢复目录（不会覆盖当前）")
        if not folder:return
        password,ok=QInputDialog.getText(self,"备份密码","输入密码",QLineEdit.EchoMode.Password)
        if not ok:return
        try:
            from ..core.v2.backup import restore
            out=restore(p,Path(folder)/"companion.sqlite3",password)
            note(self,"恢复成功",f"已恢复到 {out}；原库不变。用 python run_v2.py --data-dir \"{folder}\" 启动恢复库。")
        except Exception as e:note(self,"恢复失败",str(e))
    def quit_explicit(self):self.force_quit=True;self.close()
    def closeEvent(self,event):
        if self.worker:
            self.closing=True;self.worker.stop();event.ignore();self.status.setText("正在安全结束本轮生成…");return
        if self.tray and self.w.option("tray",False) and not self.force_quit:
            self.closing=False
            if self._resize_timer:self._resize_timer.stop()
            self.hide();event.ignore();return
        if self.proactive_worker:
            self.closing=True;self.proactive_worker.stop();event.ignore();self.status.setText("正在安全结束主动陪伴…");return
        if self.life_worker:
            self.closing=True;self.life_worker.stop();event.ignore();self.status.setText("正在安全结束探索…");return
        self.closing=True
        if self._resize_timer:self._resize_timer.stop()
        self.timer.stop();self.pet.close()
        if self.tts is not None:self.tts.stop()
        if self.tray:self.tray.hide()
        event.accept()
