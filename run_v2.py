"""Standalone native 2.1 candidate; never opens the legacy data directory."""
import argparse,os,sys
from pathlib import Path
def default_data_dir():
    """Frozen portable builds keep data next to the executable; source stays compatible."""
    if getattr(sys,"frozen",False):
        return Path(sys.executable).resolve().parent/"PriestessV21-userdata"
    return Path(os.environ.get("LOCALAPPDATA",Path.home()/".local/share"))/"PriestessV21"

def main():
    p=argparse.ArgumentParser(description="普瑞赛斯 2.1 候选版")
    p.add_argument("--data-dir",type=Path,default=None)
    p.add_argument("--screenshot",type=Path,help="offscreen synthetic capture for development")
    p.add_argument("--smoke-seconds",type=int,help="offscreen isolated soak test (1-600 seconds)")
    args=p.parse_args()
    if args.screenshot and os.environ.get("QT_QPA_PLATFORM")!="offscreen":
        raise SystemExit("截图模式需 QT_QPA_PLATFORM=offscreen")
    if args.smoke_seconds is not None and (os.environ.get("QT_QPA_PLATFORM")!="offscreen" or args.data_dir is None or not 1<=args.smoke_seconds<=600):
        raise SystemExit("后台冒烟需 offscreen、独立 --data-dir 和 1–600 秒")
    root=(args.data_dir or default_data_dir()).resolve()
    if root.name.lower() in {"data","ai_chat_companion","priestess","普瑞塞斯","普瑞赛斯","priestessv2"}:
        raise SystemExit("请选择独立的 PriestessV21 数据目录，不能使用旧项目目录。")
    from PyQt6.QtWidgets import QApplication,QMessageBox
    from PyQt6.QtCore import QLockFile,QTimer
    from src.core.v2.workspace import Workspace
    from src.gui.v2_window import V2Window
    from src.gui.v2_fonts import install_portable_font
    app=QApplication(sys.argv[:1]);app.setApplicationName("Priestess V2.1")
    assets=Path(__file__).resolve().parent/"assets/v2"
    install_portable_font(app,assets,required=getattr(sys,"frozen",False))
    root.mkdir(parents=True,exist_ok=True)
    lock=QLockFile(str(root/"app-instance.lock"))
    if not lock.tryLock(0):
        if os.environ.get("QT_QPA_PLATFORM")!="offscreen":
            QMessageBox.information(None,"普瑞赛斯 2.1 候选版","这个数据目录已经有一个 2.1 实例正在运行。")
        return 1
    ws=Workspace(root/"companion.sqlite3")
    w=V2Window(ws,assets)
    w.show()
    if args.screenshot:
        app.processEvents();args.screenshot.parent.mkdir(parents=True,exist_ok=True)
        if not w.grab().save(str(args.screenshot)):
            w.close();return 2
        w.close();return 0
    if args.smoke_seconds is not None:
        QTimer.singleShot(args.smoke_seconds*1000,app.quit)
    return app.exec()
if __name__=="__main__":raise SystemExit(main())
