"""线程与独立进程争用同一认知文件，检查完整读改写事务。"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from src.services.core_memory import CoreMemoryBlocks
from src.utils.state_lock import state_lock


def test_concurrent_core_edits_preserve_both_updates(tmp_path, monkeypatch):
    import src.services.core_memory as module
    path = tmp_path / "core.json"
    first, second = CoreMemoryBlocks("测试", path), CoreMemoryBlocks("测试", path)
    entered, release, attempted = threading.Event(), threading.Event(), threading.Event()
    apply = module.apply_ops
    def paused(blocks, ops):
        if ops[0]["text"] == "甲事实":
            entered.set()
            assert release.wait(3)
        return apply(blocks, ops)
    monkeypatch.setattr(module, "apply_ops", paused)
    def edit(obj, text):
        if text == "乙事实":
            attempted.set()
        return obj.apply_and_save([{"op": "append", "block": "human", "text": text}])
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(edit, first, "甲事实")
        assert entered.wait(3)
        b = pool.submit(edit, second, "乙事实")
        assert attempted.wait(3)
        try:
            # 无锁时乙会先完成，而甲仍持旧快照；随后甲落盘会覆盖乙。
            with pytest.raises(TimeoutError):
                b.result(timeout=0.1)
        finally:
            release.set()
        assert a.result(timeout=3)[0] and b.result(timeout=3)[0]
    assert CoreMemoryBlocks("测试", path).blocks["human"] == ["甲事实", "乙事实"]


def test_independent_processes_preserve_core_edits(tmp_path):
    worker = """
import sys, time
from pathlib import Path
from src.services.core_memory import CoreMemoryBlocks
p, gate, who = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
obj = CoreMemoryBlocks('test', p)
while not gate.exists(): time.sleep(.01)
for i in range(3):
    ops, _ = obj.apply_and_save([{'op':'append','block':'human','text': who + str(i)}])
    assert len(ops) == 1
"""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    path, gate = tmp_path / "core.json", tmp_path / "go"
    procs = [subprocess.Popen([sys.executable, "-c", worker, str(path), str(gate), who],
                             cwd=Path(__file__).resolve().parents[1], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
             for who in ("alpha", "beta", "gamma")]
    try:
        gate.touch()
        for proc in procs:
            out, err = proc.communicate(timeout=15)
            assert proc.returncode == 0, (out + err).decode("utf-8", errors="replace")
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    assert set(json.loads(path.read_text(encoding="utf-8"))["blocks"]["human"]) == {
        who + str(i) for who in ("alpha", "beta", "gamma") for i in range(3)}


def test_state_lock_reentrant_and_released_after_exception(tmp_path):
    path = tmp_path / "state.json"
    with pytest.raises(ValueError):
        with state_lock(path):
            with state_lock(path):
                raise ValueError("stop")
    with state_lock(path, timeout=0.1):
        pass


def test_lock_blocks_an_independent_process(tmp_path):
    import time
    path, ready, acquired = (tmp_path / name for name in ("state.json", "ready", "acquired"))
    worker = """
import sys
from pathlib import Path
from src.utils.state_lock import state_lock
Path(sys.argv[2]).touch()
with state_lock(Path(sys.argv[1])):
    Path(sys.argv[3]).touch()
"""
    proc = None
    try:
        with state_lock(path):
            proc = subprocess.Popen([sys.executable, "-c", worker, str(path), str(ready), str(acquired)],
                                    cwd=Path(__file__).resolve().parents[1])
            deadline = time.monotonic() + 5
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert ready.exists()
            time.sleep(0.1)
            assert not acquired.exists()
        assert proc.wait(timeout=5) == 0
        assert acquired.exists()
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()


def test_core_save_failure_does_not_report_applied(tmp_path, monkeypatch):
    obj = CoreMemoryBlocks("测试", tmp_path / "core.json")
    monkeypatch.setattr(obj, "save", lambda data: False)
    with pytest.raises(OSError, match="保存失败"):
        obj.apply_and_save([{"op": "append", "block": "human", "text": "事实"}])


@pytest.mark.parametrize("permanent", [False, True])
def test_windows_replace_retry_preserves_success_and_failure(tmp_path, monkeypatch, permanent):
    import src.utils.atomic_json as atomic
    path = tmp_path / "core.json"
    obj = CoreMemoryBlocks("测试", path)
    obj.apply_and_save([{"op": "append", "block": "human", "text": "原有事实"}])
    replace = atomic.os.replace
    calls = []
    def occupied(source, destination):
        calls.append(True)
        if permanent or len(calls) < 2:
            error = PermissionError("文件短暂占用")
            error.winerror = 5
            raise error
        return replace(source, destination)
    monkeypatch.setattr(atomic.os, "replace", occupied)
    monkeypatch.setattr(atomic.time, "sleep", lambda _: None)
    ops = [{"op": "append", "block": "human", "text": "新增事实"}]
    if permanent:
        with pytest.raises(OSError, match="保存失败"):
            obj.apply_and_save(ops)
        assert len(calls) == 5
        assert json.loads(path.read_text(encoding="utf-8"))["blocks"]["human"] == ["原有事实"]
    else:
        assert obj.apply_and_save(ops)[0]
        assert len(calls) == 2
        assert json.loads(path.read_text(encoding="utf-8"))["blocks"]["human"] == ["原有事实", "新增事实"]
    assert not path.with_suffix(".json.tmp").exists()


@pytest.mark.parametrize("kind", ["core", "life"])
def test_constructor_read_and_write_use_same_lock(tmp_path, monkeypatch, kind):
    from src.services.life_simulator import LifeSimulator
    import src.utils.atomic_json as atomic
    path = tmp_path / "state.json"
    construct = CoreMemoryBlocks if kind == "core" else LifeSimulator
    writer = construct("测试", path)
    attempted, saving = threading.Event(), threading.Event()
    def append(text):
        attempted.set()
        if kind == "core":
            return writer.apply_and_save([{"op": "append", "block": "human", "text": text}])
        return writer.append_event({"text": text})
    append("原有事实")
    attempted.clear()
    entered, release = threading.Event(), threading.Event()
    real_load = json.load
    def paused(fp, *args, **kwargs):
        if threading.current_thread().name.startswith("reader"):
            entered.set()
            assert release.wait(3)
        return real_load(fp, *args, **kwargs)
    monkeypatch.setattr(json, "load", paused)
    real_save = atomic.save_json_atomic
    def note_save(*args, **kwargs):
        saving.set()
        return real_save(*args, **kwargs)
    monkeypatch.setattr(atomic, "save_json_atomic", note_save)
    with ThreadPoolExecutor(1, thread_name_prefix="reader") as readers, ThreadPoolExecutor(1) as writers:
        read = readers.submit(construct, "测试", path)
        assert entered.wait(3)
        write = writers.submit(append, "新增事实")
        assert attempted.wait(3)
        try:
            # 判断是否进入写入阶段，而非依赖替换失败/重试造成的延迟。
            assert not saving.wait(.1)
        finally:
            release.set()
        read.result(timeout=3)
        assert write.result(timeout=3)


@pytest.mark.parametrize("operation", ["append", "delete"])
def test_core_writes_reload_even_when_mtime_is_unchanged(tmp_path, operation):
    path = tmp_path / "core.json"
    writer = CoreMemoryBlocks("测试", path)
    def append(obj, text):
        obj.apply_and_save([{"op": "append", "block": "human", "text": text}])
    append(writer, "原有认知")
    stamp = path.stat().st_mtime_ns
    stale = CoreMemoryBlocks("测试", path)
    append(writer, "另一个实例新增的事实")
    os.utime(path, ns=(stamp, stamp))
    if operation == "append":
        append(stale, "本次事实")
        expected = ["原有认知", "另一个实例新增的事实", "本次事实"]
    else:
        stale.delete_line("human", 0)
        expected = ["另一个实例新增的事实"]
    assert CoreMemoryBlocks("测试", path).blocks["human"] == expected


@pytest.mark.parametrize("operation", ["append", "delete", "shared", "interrupted"])
def test_life_writes_reload_even_when_mtime_is_unchanged(tmp_path, operation):
    from src.services.life_simulator import LifeSimulator
    path = tmp_path / "life.json"
    writer = LifeSimulator("测试", path=path)
    assert writer.append_event({"id": "first", "text": "原有生活片段"})
    stamp = path.stat().st_mtime_ns
    stale = LifeSimulator("测试", path=path)
    assert writer.append_event({"id": "foreign", "text": "另一个实例的生活片段"})
    os.utime(path, ns=(stamp, stamp))
    if operation == "append":
        assert stale.append_event({"id": "new", "text": "本次生活片段"})
    elif operation == "delete":
        stale.delete_entry(0)
    elif operation == "shared":
        assert stale.mark_shared("first")
    else:
        assert stale.mark_interrupted("first")
    events = LifeSimulator("测试", path=path).data["events"]
    assert "foreign" in {event["id"] for event in events}
    if operation == "shared":
        assert events[0]["shared"]
    if operation == "interrupted":
        assert events[0]["interrupted"]
