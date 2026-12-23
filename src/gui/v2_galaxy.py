"""Lightweight, on-demand memory galaxy: native Qt 2.5D projection.
The points are actual scoped records; type clusters are visual grouping only.
No WebGL, background simulation, model call, or memory mutation.
"""
from __future__ import annotations
import math, random, hashlib
from collections import defaultdict
from datetime import datetime
from PyQt6.QtCore import Qt, QPointF, QRectF, pyqtSignal
from PyQt6.QtGui import QColor,QFont,QFontMetricsF,QPainter,QPen,QBrush,QRadialGradient,QLinearGradient,QPixmap,QPolygonF
from PyQt6.QtWidgets import QWidget

KIND_LABEL={"preference":"偏好","fact":"事实","episode":"经历","plan":"计划"}
KIND_COLORS={"preference":"#8edecb","fact":"#c5adff","episode":"#f6c28a","plan":"#95b7fa","other":"#9abcfb"}
STATUS_LABEL={"confirmed":"已确认","unverified":"未核实","superseded":"被替代"}
MAX_STARS=80
MAX_ARCHIVE_STARS=1200
def group_kind(kind):
    return kind if kind in KIND_LABEL else "other"

def memory_group(m):
    return "plan" if m.kind=="episode" and m.event_state=="open" and m.status!="superseded" and (not m.valid_until or m.valid_until>=datetime.now().astimezone().date().isoformat()) else group_kind(m.kind)

def _safe_date(value):
    try:return datetime.fromisoformat(value).astimezone().strftime("%m.%d")
    except (ValueError,TypeError):return ""

class GalaxyCanvas(QWidget):
    picked=pyqtSignal(str)
    archive_picked=pyqtSignal(str)
    def __init__(self,portrait=None,role_name="伙伴",parent=None):
        super().__init__(parent)
        self.setMinimumSize(440,340);self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus);self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName("记忆星海，拖动旋转或滚轮缩放，点选真实记忆节点")
        self.portrait=portrait if portrait is not None else QPixmap();self.role_name=role_name
        self.records=[];self.displayed=[];self.recalled=set();self.selected_id=None;self.tiers={};self.followups=set();self.archive=[];self.raw_points={};self.archive_selected=None;self._archive_hit=[];self._archive_layout=[]
        self.yaw=-.13;self.pitch=.14;self.zoom=1.;self.points={};self._hit=[];self._label_hits=[];self._press=None;self._last=None;self._dragged=False
        rng=random.Random(4208)
        self.stars=[(rng.random(),rng.random(),rng.uniform(.35,1.4),rng.randint(32,160)) for _ in range(290)]
        self._background=None;self._background_key=None;self._portrait_cache=None;self._portrait_key=None
        self._raw_cache={};self._replay_ids=None;self._layout_key=None;self._layout_cache=None
    def set_records(self,records,recalled=(),tiers=None,followups=()):
        # Caller supplies only current scope; defense in depth excludes sensitive and forgotten records.
        self._layout_key=None;self.records=[m for m in records if not m.sensitive and m.status in STATUS_LABEL]
        self.recalled=set(recalled)&{m.id for m in self.records};self.tiers=dict(tiers or {});self.followups=set(followups)&{m.id for m in self.records if m.status=="confirmed"}
        self.displayed=sorted(self.records,key=lambda m: (m.id not in self.recalled,m.id not in self.followups,self.tier(m)!="core", self.tier(m)!="important"))[:MAX_STARS]
        if self.selected_id and self.selected_id not in {m.id for m in self.records}:self.selected_id=None
        self.update()
    def tier(self,m):
        return self.tiers.get(m.id,"important") if m.status=="confirmed" and not m.sensitive else "ordinary"
    def set_archive(self,records):
        self.archive=list(records[:MAX_ARCHIVE_STARS]);self._archive_layout=[]
        ids={row["id"] for row in self.archive}
        self._raw_cache={mid:entry for mid,entry in self._raw_cache.items() if mid in ids}
        for row in self.archive:
            mid=row["id"]
            if mid not in self._raw_cache:
                rng=random.Random(int.from_bytes(hashlib.sha256(mid.encode()).digest()[:8],"big"))
                while True:
                    x,y,z=[rng.uniform(-1,1) for _ in range(3)]
                    if .013<x*x+y*y+z*z<1:break
                self._raw_cache[mid]=(mid,(x*438,y*285,z*145),rng.uniform(.7,1.55))
            self._archive_layout.append(self._raw_cache[mid])
        if self.archive_selected not in {r["id"] for r in self.archive}:self.archive_selected=None
        self.update()
    def set_replay_ids(self,ids):
        self._replay_ids=ids;self.update()
    def select_archive(self,mid):
        self.archive_selected=mid if mid in {r["id"] for r in self.archive} else None
        self.selected_id=None;self.update()
    def select(self,mid):
        self.archive_selected=None
        self.selected_id=mid if mid in {m.id for m in self.records} else None
        if self.selected_id and self.selected_id not in {m.id for m in self.displayed}:
            x=next(m for m in self.records if m.id==self.selected_id)
            self.displayed=self.displayed[:MAX_STARS-1]+[x]
        self.update()
    def reset_view(self):
        self.yaw=-.13;self.pitch=.14;self.zoom=1.;self.update()
    def zoom_by(self,factor):
        self.zoom=max(.65,min(2.8,self.zoom*factor));self.update()
    def _project(self,xyz):
        x,y,z=xyz;ca,sa,cp,sp,scale,cx,cy=self._projection
        xx=x*ca+z*sa;zz=-x*sa+z*ca
        yy=y*cp-zz*sp;z2=y*sp+zz*cp
        perspective=max(.56,min(1.7,1+z2/550))
        return QPointF(cx+xx*scale*perspective,cy+yy*scale*perspective),perspective,z2
    def _layout(self):
        shown=self.displayed if self._replay_ids is None else [m for m in self.records if m.id in self._replay_ids][:MAX_STARS]
        key=tuple((m.id,m.kind,m.status,m.event_state,m.valid_until,self.tier(m)) for m in shown)
        if key==self._layout_key:return self._layout_cache
        groups=defaultdict(list)
        for m in shown:groups[memory_group(m)].append(m)
        base={"preference":(-235,-70,30),"fact":(218,-83,-30),"episode":(8,155,30),"plan":(28,-155,45),"other":(-40,-160,-70)}
        anchors={k:base[k] for k in groups}
        nodes=[]
        for k,items in groups.items():
            bx,by,bz=anchors[k]
            for i,m in enumerate(items):
                # Deterministic ring ordering, different depths from visual layout only.
                theta=i*2.399963+(.23 if k=="episode" else .7)
                radius=82+min(65,math.sqrt(i)*24)
                if self.tier(m)=="core":
                    ta=(i+len(nodes))*.92;xyz=(145*math.cos(ta),115*math.sin(ta),bz+math.sin(ta)*40)
                else:xyz=(bx*.74+math.cos(theta)*radius,by*.72+math.sin(theta)*radius*.82,bz+math.sin(theta*1.7)*82)
                nodes.append((m,k,xyz))
        self._layout_key=key;self._layout_cache=(anchors,nodes)
        return anchors,nodes
    @staticmethod
    def _color(hexcode,alpha=255):
        c=QColor(hexcode);c.setAlpha(alpha);return c
    def _glow(self,p,point,radius,color,alpha=45):
        grad=QRadialGradient(point,max(1,radius));grad.setColorAt(0,self._color(color,alpha));grad.setColorAt(1,self._color(color,0))
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QBrush(grad));p.drawEllipse(point,radius,radius)
    def _text(self,p,text,x,y,color="#d9d9f4",size=10,bold=False):
        p.setFont(QFont("Noto Sans CJK SC",size,QFont.Weight.DemiBold if bold else QFont.Weight.Normal))
        p.setPen(QColor(color));p.drawText(QPointF(x,y),text)
    def paintEvent(self,event):
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing);rect=QRectF(self.rect());w,h=self.width(),self.height()
        self._projection=(math.cos(self.yaw),math.sin(self.yaw),math.cos(self.pitch),math.sin(self.pitch),min(w/820,h/590)*self.zoom,w/2,h/2)
        key=(w,h,self.devicePixelRatioF())
        if self._background_key!=key:
            dpr=key[2];bg=QPixmap(max(1,int(w*dpr)),max(1,int(h*dpr)));bg.setDevicePixelRatio(dpr)
            bp=QPainter(bg);bp.setRenderHint(QPainter.RenderHint.Antialiasing)
            # Cached deep-space field: nearly black void, sparse warm/cool
            # stars and irregular cloud wisps rather than a flat violet wash.
            bp.fillRect(rect,QColor("#020409"))
            rng=random.Random(1914)
            span=min(w,h)
            for i in range(62):
                x=rng.uniform(-.08,1.08)
                y=.81-.65*x+rng.gauss(0,.095)
                radius=span*rng.uniform(.08,.25)
                color=rng.choice(("#214351","#26324e","#512c42","#5a3b2c","#263b5a"))
                self._glow(bp,QPointF(w*x,h*y),radius,color,rng.randint(10,34))
            for sx,sy,r,alpha in self.stars:
                pos=QPointF(sx*w,sy*h);bp.setBrush(self._color(rng.choice(("#c7d9ff","#f7e4c1","#e9f4ff","#b9bcd1")),min(180,alpha)));bp.setPen(Qt.PenStyle.NoPen)
                bp.drawEllipse(pos,r*.65,r*.65)
            # Milky-Way-like faint star dust; these are decorative, not selectable.
            for i in range(920):
                x=rng.uniform(0,1);y=.81-.65*x+rng.gauss(0,.115)
                if 0<=y<=1:
                    bp.setPen(QPen(self._color("#e1dbd3",rng.randint(18,82)),rng.uniform(.4,.9)));bp.drawPoint(QPointF(x*w,y*h))
            for x,y,tint in ((.13,.25,"#e8eaff"),(.82,.23,"#e7cba4"),(.66,.76,"#c0d9ff"),(.31,.66,"#fff0d1"),(.9,.61,"#d7e1ff")):
                pt=QPointF(w*x,h*y);self._glow(bp,pt,span*.021,tint,68);bp.setPen(QPen(self._color(tint,180),1))
                bp.drawLine(pt-QPointF(4,0),pt+QPointF(4,0));bp.drawLine(pt-QPointF(0,4),pt+QPointF(0,4));bp.setBrush(QColor(tint));bp.drawEllipse(pt,1.5,1.5)
            bp.end();self._background=bg;self._background_key=key
        p.drawPixmap(0,0,self._background)
        replay=self._replay_ids
        # Each bright white point corresponds to one actual archived message.
        # Batch ordinary stars into a few depth buckets, not 1200 expensive glow gradients.
        batches=[QPolygonF() for _ in range(4)];self.raw_points={};self._archive_hit=[]
        for mid,xyz,radius in self._archive_layout:
            if replay is not None and mid not in replay:continue
            pt,depth,z=self._project(xyz);self.raw_points[mid]=(pt.x(),pt.y())
            bucket=max(0,min(3,int((depth-.55)*4)))
            batches[bucket].append(pt)
            self._archive_hit.append((mid,pt,5))
        for i,batch in enumerate(batches):
            pen=QPen(self._color("#dceeff",90+i*45),1.1+i*.45);pen.setCapStyle(Qt.PenCapStyle.RoundCap);p.setPen(pen);p.drawPoints(batch)
        if self.archive_selected in self.raw_points:
            x,y=self.raw_points[self.archive_selected];pt=QPointF(x,y);self._glow(p,pt,17,"#c6b2ff",115);p.setPen(QPen(QColor("#d7c7ff"),1.2));p.setBrush(Qt.BrushStyle.NoBrush);p.drawEllipse(pt,8,8)
        center,_,_=self._project((0,0,0))
        orbit_color=self._color("#a8bbd3",46);p.setPen(QPen(orbit_color,1));p.setBrush(Qt.BrushStyle.NoBrush)
        size=min(w/820,h/590)*self.zoom
        # Slow ring precession and faint orbiting dust are visible even
        # before a role has any data. They never enter hit tests or counts.
        p.save();p.translate(center);p.rotate(13*math.sin(self.yaw*.8))
        for j,rr in enumerate((88,160,260)):
            aspect=.42+.12*math.sin(self.yaw*.9+j*.65)
            p.setPen(QPen(orbit_color,1));p.setBrush(Qt.BrushStyle.NoBrush);p.drawEllipse(QPointF(0,0),rr*size,rr*aspect*size)
            for i in range(4):
                angle=self.yaw*(1.2-j*.15)+i*math.pi/2+j*.8
                dot=QPointF(math.cos(angle)*rr*size,math.sin(angle)*rr*aspect*size)
                p.setPen(Qt.PenStyle.NoPen);p.setBrush(self._color("#a6b7cf",62));p.drawEllipse(dot,1.2,1.2)
        p.restore()
        anchors,nodes=self._layout();anchorpoints={k:self._project(x)[0] for k,x in anchors.items()}
        projected=[]
        self.points={}
        for m,k,xyz in nodes:
            pt,depth,z=self._project(xyz);projected.append((z,m,k,pt,depth));self.points[m.id]=(pt.x(),pt.y())
        # Actual membership edges only: role -> kind cluster -> record.
        for k,pt in anchorpoints.items():
            c=KIND_COLORS[k];pen=QPen(self._color(c,80),1.25,Qt.PenStyle.DashLine);p.setPen(pen);p.drawLine(center,pt)
            self._glow(p,pt,50*size,c,22)
        for _,m,k,pt,depth in projected:
            c="#f7d999" if self.tier(m)=="core" else "#9cefdc" if self.tier(m)=="important" else "#acbad3"
            opacity=120 if m.id in self.recalled or m.id==self.selected_id else 34 if m.status!="superseded" else 15
            p.setPen(QPen(self._color(c,opacity),1.2 if opacity>100 else .8))
            p.drawLine(center if m.id in self.recalled or self.tier(m)=="core" else anchorpoints[k],pt)
        # Core, with the existing original portrait rather than a borrowed fish asset.
        core_r=max(29,57*size);self._glow(p,center,core_r*2.1,"#7c9baa",48)
        sphere=QRadialGradient(center-QPointF(core_r*.25,core_r*.3),core_r*1.5);sphere.setColorAt(0,QColor("#32434f"));sphere.setColorAt(.5,QColor("#182731"));sphere.setColorAt(1,QColor("#090e17"));p.setBrush(QBrush(sphere));p.setPen(QPen(self._color("#bdceda",170),1.5));p.drawEllipse(center,core_r,core_r)
        p.setBrush(Qt.BrushStyle.NoBrush);p.setPen(QPen(self._color("#c4b2ff",100),1));p.drawEllipse(center,core_r+7,core_r+7)
        if not self.portrait.isNull():
            pkey=(int(core_r*1.48),int(core_r*1.66),self.portrait.cacheKey());
            if self._portrait_key!=pkey:self._portrait_cache=self.portrait.scaled(pkey[0],pkey[1],Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation);self._portrait_key=pkey
            q=self._portrait_cache;p.drawPixmap(QPointF(center.x()-q.width()/2,center.y()-q.height()/2),q)
        else:self._text(p,"✦",center.x()-9,center.y()+7,"#ddceff",16,True)
        corefont=QFont("Noto Sans CJK SC",10,QFont.Weight.DemiBold);p.setFont(corefont);fm=QFontMetricsF(corefont);title=self.role_name[:14]
        self._text(p,title,center.x()-fm.horizontalAdvance(title)/2,center.y()+core_r+21,"#e8ddff",10,True)
        occupied=[QRectF(center.x()-core_r-8,center.y()-core_r-8,2*core_r+16,2*core_r+37)]
        for k,pt in anchorpoints.items():
            cnt=sum(kind==k for _,kind,_ in nodes)
            tint=KIND_COLORS[k];p.setPen(QPen(self._color(tint,150),1.2));p.setBrush(self._color(tint,70));p.drawEllipse(pt,5,5)
            text=KIND_LABEL.get(k,"其他")+"星群  "+str(cnt)
            f=QFont("Noto Sans CJK SC",9,QFont.Weight.DemiBold);fm=QFontMetricsF(f)
            box=QRectF(pt.x()-fm.horizontalAdvance(text)/2-5,pt.y()-28,fm.horizontalAdvance(text)+10,19)
            p.setPen(Qt.PenStyle.NoPen);p.setBrush(self._color("#11172c",210));p.drawRoundedRect(box,5,5)
            self._text(p,text,box.x()+5,box.y()+13,tint,9,True);occupied.append(box)
        # Far nodes first, nearer nodes on top. Label placement avoids most collisions.
        self._hit=[];self._label_hits=[]
        for z,m,k,pt,depth in sorted(projected,key=lambda x:x[0]):
            chosen=m.id==self.selected_id;recall=m.id in self.recalled
            tier=self.tier(m)
            color="#81849b" if m.status=="superseded" else "#f7d999" if tier=="core" else "#9cf3df" if tier=="important" else "#b6c6e0"
            rad=max(3.2,min(9,5.6*depth*(1.3 if chosen or recall else 1.12 if tier=="core" else 1)))
            self._glow(p,pt,rad*(4.8 if tier!="ordinary" else 2.4),color,175 if chosen or recall else 107 if tier!="ordinary" else 24)
            if m.status=="unverified":
                p.setPen(QPen(QColor(color),1.8,Qt.PenStyle.DashLine));p.setBrush(QColor("#111329"));p.drawEllipse(pt,rad,rad)
            else:
                sphere=QRadialGradient(QPointF(pt.x()-rad*.3,pt.y()-rad*.3),rad*1.5)
                sphere.setColorAt(0,QColor("#f8f6ff"));sphere.setColorAt(.43,QColor(color));sphere.setColorAt(1,self._color(color,45))
                p.setPen(QPen(self._color(color,210),.8));p.setBrush(QBrush(sphere));p.drawEllipse(pt,rad,rad)
            if m.status=="superseded":
                p.setPen(QPen(QColor("#9d9fb4"),1.4));p.drawLine(QPointF(pt.x()-rad,pt.y()+rad),QPointF(pt.x()+rad,pt.y()-rad))
            if m.id in self.followups:
                p.setPen(QPen(QColor("#8fbaff"),1.3,Qt.PenStyle.DashLine));p.setBrush(Qt.BrushStyle.NoBrush);p.drawEllipse(pt,rad+6,rad+6)
            if chosen or recall:
                p.setPen(QPen(QColor("#e4d6ff" if chosen else "#c5aefb"),1.5));p.setBrush(Qt.BrushStyle.NoBrush);p.drawEllipse(pt,rad+4,rad+4)
            self._hit.append((m.id,pt,max(13,rad+5)))
        # Selected and recently supplied memory labels get priority. Large maps remain readable.
        for z,m,k,pt,depth in sorted(projected,key=lambda x:(x[1].id!=self.selected_id,x[1].id not in self.recalled,-x[0])):
            chosen=m.id==self.selected_id;recall=m.id in self.recalled
            if (len(projected)>14 or self.archive) and not (chosen or recall or m.id in self.followups or self.tier(m)=="core" and len(projected)<15):continue
            title=m.text.strip().replace("我喜欢","").replace("\n"," ");title=title[:11]+("…" if len(title)>11 else "")
            date=("计划 "+m.event_date[5:].replace("-",".") if memory_group(m)=="plan" and m.event_date else _safe_date(m.timestamp));f=QFont("Noto Sans CJK SC",9,QFont.Weight.DemiBold if chosen else QFont.Weight.Normal);fm=QFontMetricsF(f)
            label_text=title+(" · "+date if date and (chosen or recall or memory_group(m)=="plan") else "")
            width=fm.horizontalAdvance(label_text)+12;hh=21
            choices=[QRectF(pt.x()-width/2,pt.y()+14,width,hh),QRectF(pt.x()-width/2,pt.y()-36,width,hh),QRectF(pt.x()+13,pt.y()-10,width,hh),QRectF(pt.x()-width-13,pt.y()-10,width,hh)]
            box=next((r for r in choices if 8<r.left() and r.right()<w-8 and 47<r.top() and r.bottom()<h-36 and not any(r.intersects(o) for o in occupied)),None)
            if box is None:
                if not chosen:continue
                box=QRectF(max(8,min(w-width-8,pt.x()-width/2)),max(48,min(h-40,pt.y()+14)),width,hh)
            occupied.append(box);self._label_hits.append((m.id,box));p.setPen(QPen(self._color(KIND_COLORS[k],115),.8) if chosen else Qt.PenStyle.NoPen);p.setBrush(self._color("#0d1225",225));p.drawRoundedRect(box,6,6)
            self._text(p,label_text,box.x()+6,box.y()+14,"#f0e9ff" if chosen else "#d5d7e9",9,chosen)
        self._text(p,"MEMORY OBSERVATORY",19,26,"#a9b4d4",10,True)
        self._text(p,"原始记录 "+str(len(self.raw_points))+"  ·  记忆 "+str(len(nodes)),19,43,"#dcd4fa",9)
        self._text(p,"拖动旋转   ·   滚轮缩放   ·   点击记忆",18,h-17,"#a8b0c8",9)
        self._text(p,"连线表示类型归属与最近上下文",18,h-35,"#91a5bd",8)
        if not nodes and not self.raw_points:self._text(p,"还没有符合筛选的非敏感记忆",max(18,w/2-103),h/2+core_r+48,"#b4bad0",10)
        elif len(self.records)>MAX_STARS:self._text(p,f"绘制 {MAX_STARS} 条重点记忆，搜索可定位其余记录",18,h-35,"#a8b0c8",9)
    def mousePressEvent(self,event):
        if event.button()==Qt.MouseButton.LeftButton:
            self._press=event.position();self._last=event.position();self._dragged=False;self.setCursor(Qt.CursorShape.ClosedHandCursor);event.accept()
        else:super().mousePressEvent(event)
    def mouseMoveEvent(self,event):
        if self._press is None:
            pt=event.position();mid=next((i for i,q,r in reversed(self._hit) if math.hypot(pt.x()-q.x(),pt.y()-q.y())<=r),None)
            if mid is None:mid=next((i for i,b in self._label_hits if b.contains(pt)),None)
            record=next((m for m in self.displayed if m.id==mid),None)
            self.setToolTip((STATUS_LABEL.get(record.status,record.status)+" · "+record.text) if record else "拖动旋转；滚轮或 +/- 缩放；0 重置；选择星球查看来源")
            return
        d=event.position()-self._last
        if (event.position()-self._press).manhattanLength()>4:self._dragged=True
        if self._dragged:self.yaw+=d.x()*.007;self.pitch=max(-1.1,min(1.1,self.pitch+d.y()*.006));self.update()
        self._last=event.position();event.accept()
    def mouseReleaseEvent(self,event):
        if event.button()!=Qt.MouseButton.LeftButton or self._press is None:return
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if not self._dragged:
            pos=event.position()
            mid=next((i for i,pt,rad in reversed(self._hit) if math.hypot(pos.x()-pt.x(),pos.y()-pt.y())<=rad),None)
            if mid is None:mid=next((i for i,box in self._label_hits if box.contains(pos)),None)
            if mid:self.select(mid);self.picked.emit(mid)
            else:
                nearest=min(self._archive_hit,key=lambda tup:math.hypot(pos.x()-tup[1].x(),pos.y()-tup[1].y()),default=None)
                if nearest and math.hypot(pos.x()-nearest[1].x(),pos.y()-nearest[1].y())<=7:
                    self.select_archive(nearest[0]);self.archive_picked.emit(nearest[0])
        self._press=None;self._last=None;event.accept()
    def wheelEvent(self,event):
        self.zoom_by(1.14**(event.angleDelta().y()/120));event.accept()
    def keyPressEvent(self,event):
        if event.key() in (Qt.Key.Key_Plus,Qt.Key.Key_Equal):self.zoom_by(1.14)
        elif event.key()==Qt.Key.Key_Minus:self.zoom_by(1/1.14)
        elif event.key()==Qt.Key.Key_0:self.reset_view()
        elif event.key() in (Qt.Key.Key_Left,Qt.Key.Key_Right):self.yaw+=-.15 if event.key()==Qt.Key.Key_Left else .15;self.update()
        elif event.key() in (Qt.Key.Key_Up,Qt.Key.Key_Down):self.pitch=max(-1.1,min(1.1,self.pitch+(-.12 if event.key()==Qt.Key.Key_Up else .12)));self.update()
        else:super().keyPressEvent(event);return
        event.accept()
