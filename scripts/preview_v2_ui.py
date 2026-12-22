"""Capture genuine PyQt6 UI for the sample portfolio, using only fictitious local data.

Run from repo root: python scripts/preview_v2_ui.py --output ./preview
No remote model, real chat DB, key, or network is used.
"""
import argparse
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import sys
import tempfile
import time
from pathlib import Path
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.gui.v2_window import V2Window,SettingsDialog,CardDialog

def capture():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    opts=parser.parse_args();out=opts.output.resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication([])
    with tempfile.TemporaryDirectory(prefix="priestess-portfolio-") as tmp:
        w=Workspace(Path(tmp)/"companion.sqlite3")
        srv=CompanionService(w);default=w.characters()[0]
        history=w.new_conversation(default.character_id,title="记忆小记")
        def say(scope,text):
            tid,m=w.begin(scope,text);return srv.respond(scope,tid,m,demo=True)
        for t in ("我喜欢喝咖啡","我喜欢周末读书","我喜欢看科幻小说","我喜欢听轻音乐","记住：我的演示项目叫星海","记住：周五晚上通常有空","记住：我习惯先画原型再开发","记住：我正在学习鸿蒙开发","我明天准备面试","我今天完成项目答辩","我后天准备去图书馆","我昨天提交课程报告"):
            say(history,t)
        w.create_character("月见",identity="演示自定义角色",tone="安静、理性",warmth=50,teasing=10)
        current=w.new_conversation(default.character_id,title="今天，聊些小事")
        win=V2Window(w,ROOT/"assets/v2");win.show();app.processEvents()
        win.load_convs(default.character_id,current.conversation_id)
        def ui_say(t):
            win.input.setPlainText(t);win.send()
            end=time.monotonic()+6
            while win.worker and time.monotonic()<end:
                app.processEvents();QTest.qWait(15)
            if win.worker:raise RuntimeError("demo turn timed out")
        for t in ("你好","今天有点累","记得我喜欢什么吗"):ui_say(t)
        assert w.graph(current)["revision"]>0
        assert win.memories.count()==12
        def grab(widget,name):
            app.processEvents();QTest.qWait(200);app.processEvents()
            if not widget.grab().save(str(out/name)):raise RuntimeError("capture failed: "+name)
        win.apply_theme("dark");win.input.setFocus();grab(win,"desktop-v2-dark.png")
        win.apply_theme("light");grab(win,"desktop-v2-light.png")
        win.apply_theme("dark")
        win.new_conv();grab(win,"desktop-v2-empty.png")
        win.load_convs(default.character_id,current.conversation_id)
        def graph_grab():
            dia=app.activeModalWidget()
            if dia:
                grab(dia,"desktop-v2-memory.png");dia.reject()
        QTimer.singleShot(200,graph_grab);win.expand_graph()
        dlg=CardDialog(win,default);dlg.show();grab(dlg,"desktop-v2-role.png");dlg.reject()
        dlg=SettingsDialog(win);dlg.show();grab(dlg,"desktop-v2-settings.png");dlg.reject()
        win.force_quit=True;win.close();app.processEvents()
if __name__=="__main__":capture()
