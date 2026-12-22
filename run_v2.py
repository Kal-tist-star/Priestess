"""Standalone native 2.1 candidate; never opens the legacy data directory."""
import argparse,os,sys
from pathlib import Path
def main():
    p=argparse.ArgumentParser(description="普瑞赛斯 2.1 候选版")
    p.add_argument("--data-dir",type=Path,default=Path(os.environ.get("LOCALAPPDATA",Path.home()/".local/share"))/"PriestessV21")
    p.add_argument("--screenshot",type=Path,help="offscreen synthetic capture for development")
    args=p.parse_args()
    root=args.data_dir.resolve()
    if root.name.lower() in {"data","ai_chat_companion","priestess","普瑞塞斯","普瑞赛斯","priestessv2"}:
        raise SystemExit("请选择独立的 PriestessV21 数据目录，不能使用旧项目目录。")
    from PyQt6.QtWidgets import QApplication,QMessageBox
    from PyQt6.QtCore import QLockFile
    from src.core.v2.workspace import Workspace
    from src.gui.v2_window import V2Window
    app=QApplication(sys.argv[:1]);app.setApplicationName("Priestess V2.1")
    root.mkdir(parents=True,exist_ok=True)
    lock=QLockFile(str(root/"app-instance.lock"))
    if not lock.tryLock(0):
        QMessageBox.information(None,"普瑞赛斯 2.1 候选版","这个数据目录已经有一个 2.1 实例正在运行。")
        return 1
    ws=Workspace(root/"companion.sqlite3")
    w=V2Window(ws,Path(__file__).resolve().parent/"assets/v2")
    w.show()
    if args.screenshot:
        if os.environ.get("QT_QPA_PLATFORM")!="offscreen":raise SystemExit("截图模式需 QT_QPA_PLATFORM=offscreen")
        app.processEvents();args.screenshot.parent.mkdir(parents=True,exist_ok=True);w.grab().save(str(args.screenshot));w.close();return 0
    return app.exec()
if __name__=="__main__":raise SystemExit(main())
