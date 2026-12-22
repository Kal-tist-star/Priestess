"""Run the real native star field against 732 fictitious archived messages + 28 memories.
The fixture is isolated in temporary SQLite; never operates on user data or an API.
"""
import argparse,os,sys,tempfile,time
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest
from src.core.v2.workspace import Workspace
from src.core.v2.domain import Appraisal
from src.core.v2.orchestrator import TurnResult
from src.gui.v2_window import V2Window
from src.gui.v2_galaxy import GalaxyCanvas

MEMS=[
 ("我喜欢周末读书","preference"),("我喜欢听轻音乐","preference"),("我喜欢喝咖啡","preference"),
 ("我喜欢看科幻小说","preference"),("我喜欢安静的雨天","preference"),
 ("希望聊天自然，不必每句追问","preference"),("周五晚上通常有空","fact"),
 ("演示项目叫星海","fact"),("正在学习移动端开发","fact"),
 ("平时会先做原型，再写代码","fact"),("想把作品认真打磨","fact"),
 ("计划周末去图书馆","episode"),("明天准备面试","episode"),("昨天提交课程报告","episode"),
 ("今天完成演示答辩","episode"),("晚上整理了项目笔记","episode"),("最近在学习 Python","fact"),
 ("低落时，先听我说完","preference"),("尊重用户的独立选择","fact"),("不把猜测当作事实","fact"),
 ("尊重明确拒绝和停止请求","fact"),("不同角色保持独立记忆","fact"),
 ("重要事件需要核实来源","fact"),("不主动发送敏感内容","fact"),
 ("不要假装有真实经历","fact"),("认真谈话时收起挖苦","preference"),
 ("允许用户随时纠正记忆","fact"),("保持轻量、节制调用模型","fact")
]
def main():
    arg=argparse.ArgumentParser();arg.add_argument("--output",type=Path,required=True);out=arg.parse_args().output.resolve();out.mkdir(parents=True,exist_ok=True)
    app=QApplication([])
    with tempfile.TemporaryDirectory(prefix="priestess-field-fixture-") as tmp:
        w=Workspace(Path(tmp)/"companion.sqlite3");c=w.characters()[0];s=w.new_conversation(c.character_id,title="演示历史记录")
        a=Appraisal("unknown","low","chat","natural")
        # Synthetic completed exchanges are real SQLite rows, not decorative star counts.
        for i in range(363):
            text="演示记录："+(MEMS[i][0] if i<len(MEMS) else f"第 {i+1} 次日常聊天，记录一件普通小事。")
            tid,m=w.begin(s,text);w.finish(s,tid,TurnResult("离线合成示例回应。",a,(),0));w.complete_post(s,tid)
            if i<len(MEMS):
                value,kind=MEMS[i];mid=w.propose(s,value,(m.source_id,),kind=kind);w.confirm(s,mid)
                if i>=17:w.set_memory_tier(s,mid,"core")
        chat=w.new_conversation(c.character_id,title="今天，聊些小事")
        win=V2Window(w,ROOT/"assets/v2");win.show();app.processEvents();win.load_convs(c.character_id,chat.conversation_id)
        for text in ("你好","今天有点累","你还记得我喜欢什么吗"):
            win.input.setPlainText(text);win.send()
            until=time.monotonic()+6
            while win.worker and time.monotonic()<until:app.processEvents();QTest.qWait(12)
            if win.worker:raise RuntimeError("demo response timed out")
        arcs=w.observatory_archive(chat);tiers=w.memory_tiers(chat)
        assert len(arcs)==732,(len(arcs),len(tiers))
        assert sum(x=="important" for x in tiers.values())==17;assert sum(x=="core" for x in tiers.values())==11
        def save(widget,name):
            app.processEvents();QTest.qWait(160);app.processEvents();assert widget.grab().save(str(out/name))
        win.input.setFocus();save(win,"desktop-v2-dark.png")
        win.apply_theme("light");save(win,"desktop-v2-light.png")
        win.apply_theme("dark");win.toggle_room();save(win,"desktop-v2-room.png")
        win.toggle_room()
        def capture():
            d=app.activeModalWidget()
            try:
                if d is None:raise RuntimeError("dialog not found")
                d.resize(1500,900);app.processEvents()
                graph=d.findChild(GalaxyCanvas)
                assert len(graph.archive)==732 and len(graph.records)==28
                save(d,"desktop-v2-memory.png")
                t=time.perf_counter()
                for i in range(12):graph.yaw+=.03;graph.grab()
                print(f"732 archive + 28 curated stars; mean grab {(time.perf_counter()-t)/12*1000:.2f} ms, cloud offscreen only")
            finally:
                if d:d.reject()
        QTimer.singleShot(240,capture);win.expand_graph();win.force_quit=True;win.close();app.processEvents()
if __name__=="__main__":main()
