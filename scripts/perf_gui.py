"""Offline GUI measurements. Run only in a fresh, disposable git archive."""
import os
import sys
from pathlib import Path
from time import perf_counter as now


def isolate():
    root = Path(__file__).resolve().parents[1]
    data = Path(os.environ["PURESIS_DATA_ROOT"]).resolve()
    logs = Path(os.environ["PURESIS_LOG_DIR"]).resolve()
    if (Path.cwd().resolve() != root or any((p / ".git").exists() for p in [root, *root.parents])
            or not (root / ".perf-copy").is_file()
            or data.parent != root.parent or logs.parent != root.parent
            or not data.name.startswith(root.name + "-") or not logs.name.startswith(root.name + "-")
            or any(data.iterdir()) or any(logs.iterdir()) or (root / ".env").exists()):
        raise SystemExit("Require marked disposable archive and empty sibling data/log directories")
    sys.path.insert(0, str(root))
    os.environ.update(QT_API="pyqt6", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      PURESIS_EMBED_MODEL=str(root / "models/bge-m3"), PURESIS_SEMANTIC="1")

    def offline(event, args):
        if event == "socket.connect" and sys._getframe(1).f_code.co_name == "socketpair":
            return
        if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
            raise OSError("offline benchmark")
    sys.addaudithook(offline)


def measure(mode):
    isolate()
    start = now()
    import main
    import asyncio
    import qasync
    from PyQt6.QtCore import QEvent, QObject, Qt, QTimer, QT_VERSION_STR
    from PyQt6.QtWidgets import QApplication
    from src.gui.main_window import MainWindow
    from src.gui.fonts import register_bundled_fonts

    main._T0 = start
    main._perf_mark("t_import_window")
    app = QApplication(["perf"])
    app.setApplicationName("普瑞赛斯")
    app.setOrganizationName("普瑞赛斯")
    register_bundled_fonts()
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)
    for name in ("_auto_start_qq_bridge", "_check_api_health", "_start_life_clock",
                 "_update_realtime_info", "_check_proactive", "_apply_initial_pet_visibility"):
        setattr(MainWindow, name, lambda self: None)
    from src.gui.chat_view import ChatView
    ChatView._on_game_mode_toggled = lambda self, enabled: None
    before = now()
    win = MainWindow()
    construct = now() - before
    main._perf_mark("t_construct")
    win.chat_manager.is_game_mode = False
    win.chat_view.game_mode_button.setChecked(False)
    win.resize(1100, 760)
    win.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    class Paint(QObject):
        stamp = None
        motion = None

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint:
                if self.stamp is None:
                    self.stamp = now()
                if self.motion:
                    self.motion()
            return False

    probe = Paint()
    win.installEventFilter(probe)
    win.show()
    main._perf_mark("t_show")
    QTimer.singleShot(0, main._perf_write_startup)
    from src.services.semantic_memory import warmup_model
    warmup_model()

    async def run():
        await painted(probe)
        import json
        def record(kind, **fields):
            with (Path(os.environ["PURESIS_LOG_DIR"]) / "samples.jsonl").open("a", encoding="utf8") as out:
                print(json.dumps(dict(kind=kind, **fields)), file=out)
        record("startup", paint_ms=(probe.stamp - start)*1000, construct_ms=construct*1000,
               marks=main._PERF_MARKS, qt=QT_VERSION_STR, python=sys.version.split()[0],
               platform=app.platformName(), size=[win.width(), win.height()], dpr=win.devicePixelRatioF())
        if mode == "turns":
            await turns(win, record, Paint)
        elif mode == "history":
            await history(win, record, Paint)
    loop.run_until_complete(run())
    win.hide()
    if getattr(win, "tray_icon", None):
        win.tray_icon.hide()


async def painted(probe):
    import asyncio
    async with asyncio.timeout(10):
        while probe.stamp is None:
            await asyncio.sleep(.005)


async def turns(win, record, Paint):
    import asyncio
    import psutil
    from src.core import tool_reply
    from src.services.semantic_memory import is_model_loaded
    cm, view = win.chat_manager, win.chat_view
    win.config_manager.config.tts_enabled = False
    cm._spawn = lambda coro: coro.close()
    cm._route_reply_outbound = lambda *args, **kwargs: None
    cm._get_proactive(cm.current_session.persona_id).should_reply = lambda *args: True
    proc = psutil.Process()
    origin = now()

    async def sample():
        for i in range(11):
            while now() < origin + 60*i:
                await asyncio.sleep(min(1, origin + 60*i - now()))
            record("rss", seconds=now()-origin, mib=proc.memory_info().rss/1048576,
                   warm=is_model_loaded(), completed=completed)

    completed = 0
    monitor = asyncio.create_task(sample())
    await asyncio.sleep(2)
    original = view.display_ai_response
    for i in range(20):
        generation = []
        probe = Paint()

        async def fake(*args, **kwargs):
            generation.append(now())
            return f"第{i+1}次散步，路边的花开了。"

        def display(*args, **kwargs):
            original(*args, **kwargs)
            row = view._history_rows()[-1]
            row.installEventFilter(probe)
            view._schedule_scroll_to_bottom()

        tool_reply.reply_with_tools = fake
        view.display_ai_response = display
        text = f"这是第{i+1}次散步，和我聊聊路上的风景吧。"
        view._add_message("user", text)
        view._schedule_scroll_to_bottom()
        await asyncio.sleep(.1)
        start = now()
        win._handle_user_message(text)
        await win._reply_request.task
        if len(generation) != 1 or win._reply_request.state == "failed":
            raise RuntimeError(f"Generation failed on turn {i+1}")
        await painted(probe)
        completed += 1
        record("turn", n=completed, generation_ms=(generation[0]-start)*1000,
               bubble_ms=(probe.stamp-start)*1000, warm=is_model_loaded())
        await asyncio.sleep(1)
    await monitor

async def history(win, record, Paint):
    import asyncio
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QListWidgetItem
    from src.models.chat_message import ChatMessage, ChatSession
    cm, view = win.chat_manager, win.chat_view
    items = {}
    for count in (30, 100):
        session = ChatSession(f"perf-{count}", "合成历史", cm.current_session.persona_id)
        for i in range(count):
            session.add_message(ChatMessage(role="assistant" if i % 2 else "user",
                                            content=f"第{i+1}条 " + "下班一起去河边散步。" * (1+i%5)))
        cm.storage.save_session(session)
        items[count] = QListWidgetItem()
        items[count].setData(Qt.ItemDataRole.UserRole, session.id)

    await asyncio.sleep(12)  # allow offline model warmup
    for count in (30, 100)*10:
        probe = Paint()
        view.scroll.viewport().installEventFilter(probe)
        start = now()
        win._on_history_item_clicked(items[count])
        await painted(probe)
        view.scroll.viewport().removeEventFilter(probe)
        if len(view._history_rows()) != 30 or cm.current_session.id != f"perf-{count}":
            raise RuntimeError("Unexpected session or visible row count")
        record("switch", messages=count, paint_ms=(probe.stamp-start)*1000)
        await asyncio.sleep(.8)

    for _ in range(3):
        button = next(view.msg_layout.itemAt(i).widget() for i in range(view.msg_layout.count())
                      if getattr(view.msg_layout.itemAt(i).widget(), "objectName", lambda: "")() == "loadMoreHost")
        view._load_more_messages(button)
        await asyncio.sleep(.4)
    if len(view._history_rows()) != 100:
        raise RuntimeError("Scroll requires 100 rendered rows")
    bar = view.scroll.verticalScrollBar()
    for _ in range(3):
        await asyncio.sleep(1)
        frames = []
        prev, direction = bar.value(), -1

        def scroll():
            nonlocal direction
            if bar.value() == bar.maximum():
                direction = -1
            elif bar.value() == bar.minimum():
                direction = 1
            bar.setValue(bar.value() + direction * 42)

        def frame():
            nonlocal prev
            elapsed = now() - start
            if elapsed <= 5 and bar.value() != prev:
                frames.append([round(elapsed*1000, 3), bar.value()])
                prev = bar.value()

        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(scroll)
        probe = Paint()
        probe.motion = frame
        view.scroll.viewport().installEventFilter(probe)
        start = now()
        timer.start(16)
        while now() - start < 5:
            await asyncio.sleep(.05)
        timer.stop()
        view.scroll.viewport().removeEventFilter(probe)
        if len(frames) < 2:
            raise RuntimeError("No moving viewport paints")
        record("scroll", frames=frames, fps=len(frames)/5)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("startup", "history", "turns"))
    measure(parser.parse_args().mode)
