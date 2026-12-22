"""Native Qt v2 candidate. Three columns, independent roles, durable core, no legacy data access."""
from __future__ import annotations
import json, math, re, threading, shutil, uuid
from pathlib import Path
from datetime import datetime
from dataclasses import asdict, replace
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QPoint
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPixmap, QPainter, QPen, QCursor, QIcon
from PyQt6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,
    QFormLayout,QLabel,QPushButton,QListWidget,QListWidgetItem,QLineEdit,QPlainTextEdit,QTextEdit,
    QScrollArea,QSplitter,QDialog,QDialogButtonBox,QSpinBox,QCheckBox,QMessageBox,
    QFileDialog,QInputDialog,QGraphicsView,QGraphicsScene,QGraphicsEllipseItem,QGraphicsSimpleTextItem,
    QFrame,QSystemTrayIcon,QMenu)
from ..core.v2.domain import CharacterCard,Scope
from ..core.v2.runtime import CompanionService
from ..core.v2.provider import ModelConfig,Cancelled,ProviderError
from ..core.v2 import validator
DARK={"bg":"#17161c","panel":"#201e27","sub":"#2b2834","text":"#f1edf6","muted":"#b4aabf","line":"#373241","accent":"#b9a3e2","accentbg":"#413655","chat":"#2b2834","green":"#7bc9aa"}
LIGHT={"bg":"#f4f2f7","panel":"#ffffff","sub":"#efe9f5","text":"#30283d","muted":"#766983","line":"#e2daec","accent":"#7956b0","accentbg":"#e9ddfc","chat":"#ffffff","green":"#448b6f"}
ROLE=Qt.ItemDataRole.UserRole
PLAIN=Qt.TextFormat.PlainText
def label(t="",size=None,bold=False):
    w=QLabel(t);w.setTextFormat(PLAIN);w.setWordWrap(True)
    if size or bold:
        f=w.font()
        if size:f.setPointSize(size)
        f.setBold(bold);w.setFont(f)
        w.setStyleSheet("font-size:"+str(int((size or 11)*1.32))+"px; font-weight:"+("700" if bold else "400")+";")
    return w
def button(t,handler=None):
    b=QPushButton(t)
    if handler:b.clicked.connect(handler)
    return b
def note(parent,title,message):QMessageBox.information(parent,title,message)
def confirm(parent,title,message):return QMessageBox.question(parent,title,message,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes
def dialog_buttons(d,l):
    b=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);b.accepted.connect(d.accept);b.rejected.connect(d.reject);l.addWidget(b)

class Composer(QPlainTextEdit):
    submit=pyqtSignal()
    def keyPressEvent(self,e):
        if e.key() in (Qt.Key.Key_Return,Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submit.emit();e.accept();return
        super().keyPressEvent(e)

class ProviderWorker(QThread):
    preview=pyqtSignal(str);result=pyqtSignal(object);error=pyqtSignal(str);cancelled=pyqtSignal()
    def __init__(self,service,scope,tid,current,config,demo):
        super().__init__();self.service=service;self.scope=scope;self.tid=tid;self.current=current;self.config=config;self.demo=demo
        self.flag=threading.Event();self._parts=[]
    def stop(self):self.flag.set()
    def run(self):
        def delta(t):
            self._parts.append(t)
            raw="".join(self._parts)
            # Provisional display: suppress internal tags even across chunk boundaries.
            text=validator._INTERNAL.sub("",raw)
            text=re.sub(r"\[(?:情绪|emotion|sticker|表情|搜索|工具|tool|pet_emotion)?[^\]]*$","",text)
            self.preview.emit(text)
        try:self.result.emit(self.service.respond(self.scope,self.tid,self.current,config=self.config,cancel=self.flag,on_preview=delta,demo=self.demo))
        except Cancelled:self.cancelled.emit()
        except (ProviderError,ValueError) as e:self.error.emit(str(e))
        except Exception:self.error.emit("本轮未完成，聊天记录未写入模型假回复。请检查本地数据库或模型设置。")

class MemoryGraph(QGraphicsView):
    picked=pyqtSignal(str)
    def __init__(self,colors):
        super().__init__();self.colors=colors;self.setMinimumHeight(180);self.setMaximumHeight(220)
        self.setScene(QGraphicsScene(self));self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setToolTip("实线：已确认 / 虚线环：未核实 / 灰色：被替代。点击节点查看详情。")
    def redraw(self,g,colors):
        self.colors=colors;s=self.scene();s.clear();s.setSceneRect(0,0,280,190);s.setBackgroundBrush(QColor(colors["sub"]))
        nodes=g.get("nodes",[])[1:];visible=nodes[:10];cx,cy=140,90
        for i,n in enumerate(visible):
            a=-math.pi/2+i*2*math.pi/max(len(visible),1);x=cx+105*math.cos(a);y=cy+63*math.sin(a)
            pen=QPen(QColor(colors["accent"]));pen.setWidthF(.8);s.addLine(cx,cy,x,y,pen)
            pen=QPen(QColor(colors["accent"]));pen.setWidthF(1.5)
            if n["status"]=="unverified":pen.setStyle(Qt.PenStyle.DashLine)
            dot=s.addEllipse(x-6,y-6,12,12,pen,QColor(colors["sub"] if n["status"]=="unverified" else colors["muted"] if n["status"]=="superseded" else colors["accent"]))
            dot.setData(0,n["id"].split(":",1)[-1]);dot.setToolTip(n["label"]+" · "+n["status"])
            t=s.addSimpleText(n["label"][:7],QFont("",8));t.setBrush(QColor(colors["text"]));t.setPos(x-t.boundingRect().width()/2,y+7);t.setData(0,dot.data(0))
        s.addEllipse(cx-12,cy-12,24,24,QPen(Qt.PenStyle.NoPen),QColor(colors["accent"]))
        t=s.addSimpleText("角色核心",QFont("",9));t.setBrush(QColor(colors["text"]));t.setPos(cx-t.boundingRect().width()/2,cy+14)
        if len(nodes)>len(visible):
            t=s.addSimpleText("更多记忆请查看列表",QFont("",8));t.setBrush(QColor(colors["muted"]));t.setPos(10,168)
        self.fitInView(s.sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)
    def resizeEvent(self,e):
        super().resizeEvent(e);self.fitInView(self.scene().sceneRect(),Qt.AspectRatioMode.KeepAspectRatio)
    def mousePressEvent(self,e):
        obj=self.itemAt(e.position().toPoint())
        if obj and obj.data(0):self.picked.emit(obj.data(0))
        super().mousePressEvent(e)

class PetWidget(QLabel):
    """User-controlled desktop overlay. Timer only active when visible."""
    ROWS={"idle":(0,6),"right":(1,8),"left":(2,8),"wave":(3,4),"celebrate":(4,5),
          "failed":(5,8),"waiting":(6,6),"working":(7,6),"review":(8,6)}
    def __init__(self,asset_dir):
        super().__init__();self.assets=asset_dir;self.setWindowFlags(Qt.WindowType.Tool|Qt.WindowType.FramelessWindowHint|Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground);self.setFixedSize(144,156)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter);self.rows_cache={};self.state="idle";self.frame=0;self.drag=None;self.low_motion=False
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.setInterval(220);self.tick()
        self.setToolTip("拖动桌宠；双击打招呼；右键隐藏。")
    def set_state(self,state):
        if state not in self.ROWS:state="idle"
        if state!=self.state:self.state=state;self.frame=0;self.tick()
    def tick(self):
        if self.state=="idle" and not self.low_motion and self.isVisible():
            p=QCursor.pos()-self.geometry().center()
            if 25<math.hypot(p.x(),p.y())<550:
                angle=(math.degrees(math.atan2(p.x(),-p.y()))+360)%360
                idx=int((angle+11.25)//22.5)%16;row,col=9+idx//8,idx%8
            else:row,col=0,self.frame%6
        else:
            row,n=self.ROWS[self.state];col=0 if self.low_motion else self.frame%n
        if row not in self.rows_cache:self.rows_cache[row]=QPixmap(str(self.assets/f"pet-row-{row}.png"))
        pix=self.rows_cache[row].copy(col*96,0,96,104)
        self.setPixmap(pix.scaled(self.size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
        self.frame+=1
    def showEvent(self,e):
        self.timer.start();super().showEvent(e)
    def hideEvent(self,e):
        self.timer.stop();super().hideEvent(e)
    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.RightButton:self.hide();return
        self.drag=e.globalPosition().toPoint()-self.frameGeometry().topLeft()
    def mouseMoveEvent(self,e):
        if self.drag is not None:
            dest=e.globalPosition().toPoint()-self.drag
            if abs(dest.x()-self.x())>3:self.set_state("right" if dest.x()>self.x() else "left")
            self.move(dest)
    def mouseReleaseEvent(self,e):self.drag=None;self.set_state("idle")
    def mouseDoubleClickEvent(self,e):
        self.set_state("wave");QTimer.singleShot(1500,lambda:self.set_state("idle"))

class CardDialog(QDialog):
    def __init__(self,parent,card=None):
        super().__init__(parent);self.setWindowTitle("编辑角色" if card else "创建角色");self.resize(460,480)
        self.card=card;l=QVBoxLayout(self);form=QFormLayout();l.addLayout(form)
        self.name=QLineEdit(card.name if card else "");self.name.setMaxLength(80);form.addRow("名字",self.name)
        self.identity=QPlainTextEdit(card.identity if card else "");self.identity.setPlaceholderText("角色背景与设定");self.identity.setMaximumHeight(90);form.addRow("角色设定",self.identity)
        self.tone=QLineEdit(card.tone if card else "");form.addRow("说话风格",self.tone)
        self.traits=QLineEdit("、".join(card.traits) if card else "");form.addRow("性格（顿号分开）",self.traits)
        self.examples=QPlainTextEdit("\n".join(card.examples) if card else "");self.examples.setMaximumHeight(72);form.addRow("对话样例（每行一条）",self.examples)
        self.warm=QSpinBox();self.warm.setRange(0,100);self.warm.setValue(card.warmth if card else 60);form.addRow("温柔",self.warm)
        self.tease=QSpinBox();self.tease.setRange(0,100);self.tease.setValue(card.teasing if card else 20);form.addRow("调侃 / 毒舌",self.tease)
        self.init=QSpinBox();self.init.setRange(0,100);self.init.setValue(card.initiative if card else 20);form.addRow("主动程度",self.init)
        self.avatar=QLineEdit(card.avatar_path if card else "");self.avatar.setReadOnly(True)
        row=QHBoxLayout();row.addWidget(self.avatar);row.addWidget(button("选择图片",self.choose_image));form.addRow("头像",row)
        l.addWidget(label("角色的调侃程度不会覆盖用户的明确低落或表达边界。",10))
        dialog_buttons(self,l)
    def choose_image(self):
        path,_=QFileDialog.getOpenFileName(self,"选择角色头像","","图片 (*.png *.jpg *.jpeg *.webp)")
        if path:
            if QPixmap(path).isNull() or Path(path).stat().st_size>5*1024*1024:note(self,"图片无效","请选择 5 MB 以内的有效图片。");return
            self.avatar.setText(path)
    def data(self,id=None):
        return CharacterCard(id or str(uuid.uuid4()),self.name.text().strip(),self.identity.toPlainText()[:400],
          self.tone.text()[:200],tuple(x for x in self.traits.text().split("、") if x.strip())[:6],
          tuple(x for x in self.examples.toPlainText().splitlines() if x.strip())[:3],
          self.card.boundaries if self.card else (),self.warm.value(),self.tease.value(),self.init.value(),self.avatar.text())

class SettingsDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent);self.w=parent.w;self.setWindowTitle("模型、主动陪伴与隐私");self.resize(460,540)
        l=QVBoxLayout(self);form=QFormLayout();l.addLayout(form)
        self.demo=QCheckBox("使用离线演示（固定回应，不调用模型）");self.demo.setChecked(parent.demo);l.addWidget(self.demo)
        self.url=QLineEdit(str(self.w.option("endpoint","https://api.openai.com/v1")));form.addRow("兼容 API 地址",self.url)
        self.model=QLineEdit(str(self.w.option("model","")));form.addRow("模型名称",self.model)
        self.key=QLineEdit(parent.config.api_key if parent.config else "");self.key.setEchoMode(QLineEdit.EchoMode.Password);form.addRow("API 密钥（仅本次运行）",self.key)
        self.max_tok=QSpinBox();self.max_tok.setRange(32,2048);self.max_tok.setValue(int(self.w.option("max_tokens",600)));form.addRow("单轮输出 token 上限",self.max_tok)
        self.proactive=QCheckBox("允许非约定的主动问候");self.proactive.setChecked(bool(self.w.option("proactive",False)));l.addWidget(self.proactive)
        self.quiet1=QSpinBox();self.quiet1.setRange(0,23);self.quiet1.setValue(int(self.w.option("quiet_start",23)));form.addRow("勿扰开始（小时）",self.quiet1)
        self.quiet2=QSpinBox();self.quiet2.setRange(0,23);self.quiet2.setValue(int(self.w.option("quiet_end",8)));form.addRow("勿扰结束（小时）",self.quiet2)
        self.cap=QSpinBox();self.cap.setRange(0,10);self.cap.setValue(int(self.w.option("daily_limit",2)));form.addRow("每天最多非约定消息",self.cap)
        self.pet=QCheckBox("启用独立桌宠");self.pet.setChecked(bool(self.w.option("pet",False)));l.addWidget(self.pet)
        self.voice=QCheckBox("完成后朗读（系统语音，非克隆）");self.voice.setChecked(bool(self.w.option("voice",False)));l.addWidget(self.voice)
        self.motion=QCheckBox("减少动态效果");self.motion.setChecked(bool(self.w.option("reduced_motion",False)));l.addWidget(self.motion)
        self.tray=QCheckBox("关闭窗口后在系统托盘继续（如支持）");self.tray.setChecked(bool(self.w.option("tray",False)));l.addWidget(self.tray)
        l.addWidget(label("仅在你确认后，将当前消息、必要历史、角色设定及相关已确认记忆发送给所选模型，可能产生费用。密钥不写入本地；数据存储在独立 2.0 SQLite。主动问候使用本地规则，不调用 API。",10))
        dialog_buttons(self,l)

class V2Window(QMainWindow):
    def __init__(self,workspace,assets):
        super().__init__();self.w=workspace;self.assets=assets;self.service=CompanionService(workspace)
        self.demo=True;self.config=None;self.worker=None;self.worker_scope=None;self.preview_text="";self.closing=False;self.force_quit=False;self.tts=None
        self.scope=None;self.colors=DARK;self.pet=PetWidget(assets);self.pet.low_motion=bool(self.w.option("reduced_motion",False))
        self.setWindowTitle("普瑞赛斯 2.0 · 桌面伙伴");self.resize(1360,840);self.setMinimumSize(760,560)
        self._build();self.apply_theme("light" if self.w.option("theme","dark")=="light" else "dark",save=False)
        self.reload_roles()
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick);self.timer.start(15000)
        self.tray=None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray=QSystemTrayIcon(QIcon(str(assets/"pet.png")),self);menu=QMenu()
            menu.addAction("打开普瑞赛斯",self.showNormal);menu.addAction("退出",self.quit_explicit);self.tray.setContextMenu(menu);self.tray.activated.connect(lambda reason:self.showNormal())
            self.tray.show()
        if self.w.option("pet",False):self.pet.show()
        # Startup never auto-enables remote model even if a previous endpoint was saved.
        self.update_status()
    def _build(self):
        root=QWidget();self.setCentralWidget(root);outer=QVBoxLayout(root);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        hdr=QFrame();hdr.setObjectName("panel");h=QHBoxLayout(hdr);h.setContentsMargins(18,12,18,12)
        h.addWidget(label("◆  PRIESTESS 2.0",15,True));self.model_status=label("离线演示",10);h.addWidget(self.model_status);h.addStretch()
        self.room_toggle=button("隐藏陪伴区",self.toggle_room);h.addWidget(self.room_toggle);self.theme_btn=button("浅色",self.toggle_theme);h.addWidget(self.theme_btn);h.addWidget(button("设置",self.settings));outer.addWidget(hdr)
        split=QSplitter(Qt.Orientation.Horizontal);split.setChildrenCollapsible(False);self.split=split;outer.addWidget(split,1)
        self.sidebar=QFrame();self.sidebar.setObjectName("panel");l=QVBoxLayout(self.sidebar);l.setContentsMargins(15,15,15,15)
        l.addWidget(label("我的伙伴",14,True));l.addWidget(label("各角色记忆独立",10))
        self.roles=QListWidget();self.roles.setMaximumHeight(125);self.roles.currentItemChanged.connect(self.role_changed);l.addWidget(self.roles)
        l.addWidget(button("＋ 创建角色",self.new_role))
        role_menu=button("角色管理");rm=QMenu(role_menu)
        rm.addAction("编辑当前角色",self.edit_role);rm.addAction("导入角色卡",self.import_role);rm.addAction("导出角色卡",self.export_role);rm.addSeparator();rm.addAction("归档当前角色",self.archive_role);rm.addAction("恢复归档角色",self.restore_role);rm.addAction("删除角色及其数据",self.delete_role)
        role_menu.setMenu(rm);l.addWidget(role_menu)
        l.addWidget(label("会话",12,True));self.convs=QListWidget();self.convs.currentItemChanged.connect(self.conv_changed);l.addWidget(self.convs,1);l.addWidget(button("＋ 新会话",self.new_conv))
        data_menu=button("数据与隐私");dm=QMenu(data_menu);dm.addAction("加密备份",self.backup);dm.addAction("恢复到新目录",self.restore);dm.addAction("导入旧版数据副本",self.import_legacy)
        data_menu.setMenu(dm);l.addWidget(data_menu)
        split.addWidget(self.sidebar)
        main=QFrame();v=QVBoxLayout(main);v.setContentsMargins(22,15,22,18);v.setSpacing(10)
        self.title=label("普瑞赛斯",18,True);v.addWidget(self.title);self.rel=label("",11);v.addWidget(self.rel)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True);self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_body=QWidget();self.chat_layout=QVBoxLayout(self.chat_body);self.chat_layout.setContentsMargins(10,12,10,12);self.chat_layout.setSpacing(12)
        self.scroll.setWidget(self.chat_body);v.addWidget(self.scroll,1)
        self.status=label("",10);v.addWidget(self.status)
        composer=QHBoxLayout();self.input=Composer();self.input.submit.connect(self.send);self.input.setPlaceholderText("跟她说说今天的事……");self.input.setMaximumHeight(100);composer.addWidget(self.input,1)
        col=QVBoxLayout();self.send_btn=button("发送 ↑",self.send);self.send_btn.setObjectName("accent");col.addWidget(self.send_btn);self.stop_btn=button("停止",self.stop);self.stop_btn.setEnabled(False);col.addWidget(self.stop_btn);composer.addLayout(col);v.addLayout(composer)
        split.addWidget(main)
        self.room=QFrame();self.room.setObjectName("panel");r=QVBoxLayout(self.room);r.setContentsMargins(16,16,16,16)
        r.addWidget(label("她的小屋",14,True));self.avatar=QLabel();self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter);self.avatar.setFixedHeight(168);self.avatar.setStyleSheet("border-radius:17px;");r.addWidget(self.avatar)
        self.mood=label("",12,True);self.mood.setAlignment(Qt.AlignmentFlag.AlignCenter);r.addWidget(self.mood)
        self.life=label("",10);self.life.setAlignment(Qt.AlignmentFlag.AlignCenter);r.addWidget(self.life)
        self.graph_title=label("记忆星图",14,True);gh=QHBoxLayout();gh.addWidget(self.graph_title);gh.addStretch();gh.addWidget(button("展开",self.expand_graph));r.addLayout(gh);self.graph=MemoryGraph(self.colors);self.graph.picked.connect(self.pick_memory);r.addWidget(self.graph)
        r.addWidget(label("● 已确认   ◌ 未核实   ○ 被替代",10))
        self.memories=QListWidget();self.memories.setToolTip("点击记忆可查看来源与状态");self.memories.itemDoubleClicked.connect(self.memory_detail);r.addWidget(self.memories,1)
        mr=QHBoxLayout();mr.addWidget(button("确认",self.confirm_memory));mr.addWidget(button("纠正",self.correct_memory));mr.addWidget(button("忘记",self.forget_memory));r.addLayout(mr)
        r.addWidget(button("＋ 新增记忆",self.add_memory))
        self.proactive_btn=button("主动陪伴：已关闭",self.toggle_proactive);r.addWidget(self.proactive_btn)
        r.addWidget(button("桌宠",self.toggle_pet))
        split.addWidget(self.room);split.setSizes([220,760,320]);split.setStretchFactor(0,0);split.setStretchFactor(1,1);split.setStretchFactor(2,0)
    def apply_theme(self,theme,save=True):
        self.colors=LIGHT if theme=="light" else DARK
        c=self.colors
        self.setStyleSheet(f"""
        QWidget {{background:{c["bg"]};color:{c["text"]};font-family:'Microsoft YaHei','Noto Sans CJK SC';font-size:14px;}}
        QFrame#panel {{background:{c["panel"]};border:1px solid {c["line"]};}}
        QLabel {{background:transparent;}}
        QPushButton {{background:{c["sub"]};border:1px solid {c["line"]};border-radius:9px;padding:8px 10px;}}
        QPushButton:hover,QPushButton:focus {{border:1px solid {c["accent"]};}}
        QPushButton:disabled {{color:{c["muted"]};}}
        QPushButton#accent {{background:{c["accent"]};color:{c["bg"]};font-weight:700;}}
        QListWidget,QLineEdit,QPlainTextEdit,QTextEdit,QSpinBox {{background:{c["panel"]};border:1px solid {c["line"]};border-radius:10px;padding:7px;selection-background-color:{c["accentbg"]};selection-color:{c["text"]};}}
        QListWidget::item {{padding:9px;border-radius:7px;}} QListWidget::item:selected {{background:{c["accentbg"]};color:{c["text"]};}}
        QScrollArea {{background:{c["bg"]};}} QSplitter::handle {{background:{c["line"]};}}
        QToolTip {{background:{c["panel"]};color:{c["text"]};border:1px solid {c["accent"]};}}
        """)
        self.theme_btn.setText("深色" if theme=="light" else "浅色")
        if save:self.w.set_option("theme",theme)
        if self.scope:self.refresh_all()
    def toggle_theme(self):self.apply_theme("dark" if self.colors is LIGHT else "light")
    def toggle_room(self):
        self.room.setVisible(not self.room.isVisible());self.room_toggle.setText("显示陪伴区" if self.room.isHidden() else "隐藏陪伴区")
    def reload_roles(self,select=None):
        target=select or (self.scope.character_id if self.scope else None)
        self.roles.blockSignals(True);self.roles.clear();idx=0
        for i,c in enumerate(self.w.characters()):
            item=QListWidgetItem(c.name);item.setData(ROLE,c.character_id)
            avatar=Path(c.avatar_path) if c.avatar_path else (self.assets/"pet.png" if c.name=="普瑞赛斯" else None)
            if avatar and avatar.is_file():item.setIcon(QIcon(str(avatar)))
            self.roles.addItem(item)
            if c.character_id==target:idx=i
        self.roles.setCurrentRow(idx);self.roles.setMaximumHeight(min(190,max(64,self.roles.count()*44+12)));self.roles.blockSignals(False)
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
        self.scope=self.w.scope(item.data(ROLE));self.w.refresh_simulated_life(self.scope.character_id);self.refresh_all();self.service.daily_candidate(self.scope)
    def new_conv(self):
        if not self.scope:return
        s=self.w.new_conversation(self.scope.character_id);self.load_convs(s.character_id,s.conversation_id)
    def show_role_avatar(self,card):
        path=Path(card.avatar_path) if card.avatar_path else self.assets/"pet.png" if card.name=="普瑞赛斯" else None
        pix=QPixmap(str(path)) if path else QPixmap()
        if not pix.isNull():self.avatar.setPixmap(pix.scaled(145,160,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation));self.avatar.setText("")
        else:self.avatar.setPixmap(QPixmap());self.avatar.setText("✦ "+card.name)
    def refresh_all(self):
        if not self.scope:return
        c=self.w.card(self.scope.character_id);state=self.w.state(self.scope)
        self.title.setText(c.name);self.rel.setText("● 本地陪伴 · "+state["relationship"])
        self.mood.setText("心情："+state["mood"]);self.life.setText("模拟活动："+state["activity"]+" · "+state["relationship"])
        self.show_role_avatar(c);self.avatar.setStyleSheet(f"background:{self.colors['sub']};border:1px solid {self.colors['line']};border-radius:17px;");self.refresh_chat();self.refresh_memory()
        self.proactive_btn.setText("主动陪伴：已开启" if self.w.option("proactive",False) else "主动陪伴：已关闭")
        self.update_status()
    def refresh_chat(self):
        while self.chat_layout.count():
            item=self.chat_layout.takeAt(0);w=item.widget()
            if w:w.hide();w.setParent(None);w.deleteLater()
        msgs=self.w.messages(self.scope,limit=150)
        if not msgs:
            em=label("今天，想从哪件事聊起？\n\n试试跟她说：今天有点累。",14);em.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.chat_layout.addStretch(1);self.chat_layout.addWidget(em);self.chat_layout.addStretch(1)
        for m in msgs:self.add_bubble(m["role"],m["content"])
        self.temporary=None
        if self.worker and self.worker_scope==self.scope:
            self.temporary=self.add_bubble("assistant",self.preview_text or "正在想……",provisional=True)
        self.chat_layout.addStretch(1)
        QTimer.singleShot(0,lambda:self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum()))
    def add_bubble(self,role,text,provisional=False):
        row=QWidget();lay=QHBoxLayout(row);lay.setContentsMargins(0,0,0,0)
        b=label(text,11);b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fill=self.colors["accentbg"] if role=="user" else self.colors["chat"]
        b.setStyleSheet(f"font-size:16px;background:{fill};border:1px solid {self.colors['line']};border-radius:14px;padding:12px 15px;"+("color:"+self.colors["muted"]+";" if provisional else ""))
        fm=QFontMetrics(b.font());natural=max(fm.horizontalAdvance(line) for line in (text.splitlines() or [""]))
        cap=max(220,int(self.scroll.viewport().width()*.74))
        width=min(cap,max(140,int(natural*1.3)+55));b.setFixedWidth(width)
        b.setMinimumHeight(max(46,b.heightForWidth(width)+2))
        if provisional:b.setFixedWidth(cap)
        if role=="user":lay.addStretch();lay.addWidget(b)
        else:lay.addWidget(b);lay.addStretch()
        self.chat_layout.addWidget(row);return b
    def refresh_memory(self):
        g=self.w.graph(self.scope);self.graph_title.setText(f"记忆星图 · R{g['revision']}")
        self.graph.redraw(g,self.colors);self.memories.clear()
        for e in self.w.list_memories(self.scope,include_superseded=True):
            status={"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}.get(e.status,e.status)
            item=QListWidgetItem(f"{status} · {e.text[:30]}");item.setToolTip(e.text);item.setData(ROLE,e.id);self.memories.addItem(item)
    def expand_graph(self):
        # Modal view with original scoped records and current revision. No global shared graph.
        d=QDialog(self);d.setWindowTitle(self.w.card(self.scope.character_id).name+"的记忆星图");d.resize(820,580)
        lay=QVBoxLayout(d);lay.addWidget(label("记忆星图 · 数据源为当前角色/联系人 SQLite 记录",14,True))
        search=QLineEdit();search.setPlaceholderText("搜索当前角色的记忆");lay.addWidget(search)
        split=QSplitter(Qt.Orientation.Horizontal);lay.addWidget(split,1)
        graph=MemoryGraph(self.colors);graph.setMaximumHeight(16777215);split.addWidget(graph)
        right=QWidget();rl=QVBoxLayout(right);items=QListWidget();rl.addWidget(items,2);detail=label("点击节点或列表查看来源");detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse);rl.addWidget(detail,1);split.addWidget(right);split.setSizes([470,300])
        mems=self.w.list_memories(self.scope,include_superseded=True)
        def populate():
            q=search.text().strip().casefold();items.clear()
            for m in mems:
                if q and q not in m.text.casefold():continue
                status={"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}.get(m.status,m.status)
                item=QListWidgetItem(status+" · "+m.text[:50]);item.setData(ROLE,m.id);items.addItem(item)
            g=self.w.graph(self.scope)
            if q:
                ids={i.data(ROLE) for i in [items.item(n) for n in range(items.count())]}
                g["nodes"]=[n for n in g["nodes"] if n["type"]=="character" or n["id"].split(":",1)[-1] in ids]
                visible={n["id"] for n in g["nodes"]};g["edges"]=[e for e in g["edges"] if e["from"] in visible and e["to"] in visible]
            graph.redraw(g,self.colors)
        def choose(item):
            if not item:return
            m=next((m for m in mems if m.id==item.data(ROLE)),None)
            if m:detail.setText(m.text+"\n\n来源："+", ".join(m.source_ids)+"\n时间："+m.timestamp+"\n状态："+({"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}.get(m.status,m.status)))
        def pick(id):
            for n in range(items.count()):
                if items.item(n).data(ROLE)==id:items.setCurrentRow(n);break
        search.textChanged.connect(populate);items.currentItemChanged.connect(lambda i,o:choose(i));graph.picked.connect(pick);populate()
        lay.addWidget(label("列表显示全部当前范围内的记录。图形为最多 10 个节点的概览，可使用搜索定位；关系边来自归属记录。",10))
        dialog_buttons(d,lay);d.exec()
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
                allowed={"name","identity","tone","traits","examples","boundaries","warmth","teasing","initiative"}
                d={k:v for k,v in d.items() if k in allowed}
                for k in ("traits","examples","boundaries"):d[k]=tuple(str(x)[:100] for x in d.get(k,[])[:6])
                c=CharacterCard(str(uuid.uuid4()),**d);self.w.put_character(c);self.reload_roles(c.character_id)
            except Exception as e:note(self,"无法导入",str(e))
    def update_status(self):
        self.model_status.setText("离线演示 · 不联网" if self.demo else "已授权模型 · "+(self.config.model if self.config else "待配置"))
        self.send_btn.setEnabled(self.worker is None)
        self.stop_btn.setEnabled(self.worker is not None)
    def settings(self):
        d=SettingsDialog(self)
        if d.exec()!=QDialog.DialogCode.Accepted:return
        try:
            config=None
            if not d.demo.isChecked():
                config=ModelConfig(d.url.text().strip(),d.model.text().strip(),d.key.text(),False,d.max_tok.value())
                config.endpoint()
                if not confirm(self,"启用模型服务","将当前消息、必要历史、角色设定及相关已确认记忆发送至你填写的 API 地址，可能收费。密钥仅本次运行保留；是否确认？"):return
                config=replace(config,consent=True)
            self.demo=d.demo.isChecked();self.config=config
            for k,v in {"endpoint":d.url.text().strip(),"model":d.model.text().strip(),"max_tokens":d.max_tok.value(),"proactive":d.proactive.isChecked(),"quiet_start":d.quiet1.value(),"quiet_end":d.quiet2.value(),"daily_limit":d.cap.value(),"pet":d.pet.isChecked(),"reduced_motion":d.motion.isChecked(),"tray":d.tray.isChecked(),"voice":d.voice.isChecked()}.items():self.w.set_option(k,v)
            self.pet.low_motion=d.motion.isChecked();self.pet.setVisible(d.pet.isChecked());self.refresh_all()
        except Exception as e:note(self,"配置无效",str(e))
    def toggle_pet(self):
        self.pet.setVisible(not self.pet.isVisible());self.w.set_option("pet",self.pet.isVisible())
    def toggle_proactive(self):
        new=not self.w.option("proactive",False)
        if new and not confirm(self,"主动陪伴","仅在本地窗口中，根据已确认事件或日常问候低频发消息；不调用 API，不发送到 QQ。是否开启？"):return
        self.w.set_option("proactive",new);self.refresh_all()
        if new:self.service.daily_candidate(self.scope)
    def send(self):
        if self.worker or not self.scope:return
        text=self.input.toPlainText().strip()
        if not text:return
        try:
            tid,current=self.w.begin(self.scope,text)
        except Exception as e:note(self,"发送失败",str(e));return
        self.input.clear();self.status.setText("正在生成…");self.worker_scope=self.scope;self.preview_text=""
        self.worker=ProviderWorker(self.service,self.scope,tid,current,self.config,self.demo)
        self.worker.preview.connect(self.on_preview);self.worker.result.connect(self.on_result);self.worker.error.connect(self.on_error);self.worker.cancelled.connect(self.on_cancel);self.worker.finished.connect(self.on_finished)
        self.pet.set_state("working");self.update_status();self.refresh_chat();self.worker.start()
    def stop(self):
        if self.tts is not None:self.tts.stop()
        if self.worker:self.worker.stop();self.status.setText("正在停止，不保存残缺回复…")
    def on_preview(self,text):
        self.preview_text=text
        if self.scope==self.worker_scope and self.temporary:
            self.temporary.setText(text or "正在想……");self.temporary.setMinimumHeight(max(46,self.temporary.heightForWidth(self.temporary.width())+2))
    def on_result(self,r):
        self.pet.set_state({"celebrate":"celebrate","concerned":"waiting"}.get(r.appraisal.pet,"idle"))
        self.status.setText("已存档" if not self.demo else "离线演示 · 非真实模型回复")
        if self.scope==self.worker_scope and self.w.option("voice",False):
            try:
                if self.tts is None:
                    from PyQt6.QtTextToSpeech import QTextToSpeech
                    self.tts=QTextToSpeech(self)
                self.tts.say(r.text)
            except (ImportError,RuntimeError):self.status.setText("文本已保存；系统语音暂不可用。")
    def on_error(self,err):
        self.status.setText(err+" 已保留原话；重新发送可重试。");self.pet.set_state("failed")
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
    def tick(self):
        if not self.scope or self.worker:return
        if self.w.refresh_simulated_life(self.scope.character_id):self.refresh_all()
        self.service.daily_candidate(self.scope)
        # User appointments belong to their original conversation, even if currently viewing another role.
        with self.w.connect() as db:
            rows=db.execute("SELECT DISTINCT e.conversation_id FROM proactive_events e JOIN characters c ON c.id=e.character_id WHERE e.state='pending' AND c.enabled=1").fetchall()
        for row in rows:
            try:
                scope=self.w.scope(row[0])
                text=self.service.proactive_tick(scope,user_typing=bool(self.input.toPlainText().strip()))
                if text:
                    if scope==self.scope:self.refresh_all()
                    else:self.status.setText(self.w.card(scope.character_id).name+" 发来一条本地消息。")
                    self.pet.set_state("wave")
                    if self.tray and not self.isVisible():self.tray.showMessage("普瑞赛斯","你的伙伴发来了一条本地消息",QSystemTrayIcon.MessageIcon.Information,5000)
            except Exception:continue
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
            self.hide();event.ignore();return
        self.timer.stop();self.pet.close()
        if self.tts is not None:self.tts.stop()
        if self.tray:self.tray.hide()
        event.accept()
