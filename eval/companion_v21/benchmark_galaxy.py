"""Fictional 100/1000/10000-memory Qt observatory benchmark.
No API or personal data. Counts include one real (synthetic-input) event.
"""
import argparse, hashlib, json, os, sys, tempfile, time
from datetime import datetime,timedelta
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
BASE=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(BASE))
from PyQt6.QtWidgets import QApplication,QListWidget,QLineEdit,QComboBox,QTextEdit
from PyQt6.QtCore import QTimer
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.gui.v2_window import V2Window
from src.gui.v2_galaxy import GalaxyCanvas

def seed(w,s,n):
    at=datetime.now().astimezone();records=[];messages=[]
    for i in range(n-1):
        mid=f"synthetic-memory-{i}";source=f"synthetic-user-{i}";tid=f"synthetic-turn-{i}"
        text=f"虚构性能记录 · 特别编号{i:06d}";stamp=(at-timedelta(seconds=n-i)).isoformat()
        digest=hashlib.sha256(text.encode()).hexdigest()
        records.append((mid,s.character_id,s.contact_id,text,json.dumps([source]),"fact","user","confirmed",0,stamp,stamp,None,digest))
        messages.append((source,s.conversation_id,s.character_id,s.contact_id,tid,"user",text,stamp,"{}"))
        messages.append((f"synthetic-assistant-{i}",s.conversation_id,s.character_id,s.contact_id,tid,"assistant","虚构占位回应",stamp,"{}"))
    with w.connect() as db:
        db.executemany("INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",records)
        db.executemany("INSERT INTO v2_messages VALUES(?,?,?,?,?,?,?,?,?)",messages)
    w.set_option("proactive",True)
    tid,msg=w.begin(s,"明天要去面试");CompanionService(w).respond(s,tid,msg,demo=True)

def measure(app,n,screenshot=None):
    with tempfile.TemporaryDirectory(prefix="priestess-p3-benchmark-") as temp:
        w=Workspace(Path(temp)/"bench.sqlite3");s=w.new_conversation(w.characters()[0].character_id)
        seed(w,s,n)
        gui=V2Window(w,BASE/"assets/v2");gui.show();app.processEvents();gui.reload_roles(s.character_id);gui.load_convs(s.character_id,s.conversation_id)
        result={"dataset_memories":n};errors=[]
        start=time.perf_counter()
        def inspect():
            d=app.activeModalWidget()
            try:
                assert d is not None
                canvas=d.findChild(GalaxyCanvas);items=d.findChild(QListWidget,"galaxyRecords")
                d.grab()
                result["open_and_first_paint_ms"]=round((time.perf_counter()-start)*1000,2)
                result.update(database_records=len(canvas.records),displayed_memories=len(canvas.displayed),displayed_raw=len(canvas.archive),visible_list_items=items.count())
                assert len(canvas.records)==n and len(canvas.displayed)<=80 and len(canvas.archive)<=1200 and items.count()<=500
                search=d.findChild(QLineEdit,"galaxySearch");t=time.perf_counter();search.setText("特别编号000000");app.processEvents();canvas.grab()
                result["search_oldest_and_paint_ms"]=round((time.perf_counter()-t)*1000,2)
                assert len(canvas.records)==1 and canvas.records[0].id=="synthetic-memory-0"
                search.clear();app.processEvents()
                if screenshot:
                    kinds=d.findChild(QComboBox,"galaxyKind")
                    kinds.setCurrentIndex(kinds.findData("plan"));app.processEvents();d.grab().save(str(screenshot))
            except BaseException as exc:errors.append(exc)
            finally:
                if d:d.reject()
        QTimer.singleShot(0,inspect);gui.expand_graph();gui.close();app.processEvents()
        if errors:raise errors[0]
        return result

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--screenshot");p.add_argument("--output");args=p.parse_args()
    app=QApplication.instance() or QApplication([])
    results=[measure(app,n,Path(args.screenshot) if args.screenshot and n==100 else None) for n in (100,1000,10000)]
    report={"fixture":"synthetic","single_run":True,"platform":sys.platform,"results":results}
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if args.output:Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
