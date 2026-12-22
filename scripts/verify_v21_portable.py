"""Windows packaged-app smoke / idle measurements on synthetic data only."""
import argparse,hashlib,json,os,statistics,struct,subprocess,sys,time
from pathlib import Path
import psutil,sqlite3

def clean_env():
    env={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ("API_KEY","API_TOKEN","ACCESS_TOKEN","PURESIS_V2_EMBED_MODEL"))}
    env.update(QT_QPA_PLATFORM="offscreen",PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1")
    return env

def png_size(path):
    data=path.read_bytes()
    if data[:8]!=b"\x89PNG\r\n\x1a\n" or len(data)<24:raise RuntimeError("Invalid screenshot")
    return struct.unpack(">II",data[16:24])

def start(exe,args):
    return subprocess.Popen([str(exe),*args],cwd=exe.parent,env=clean_env(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=="win32" else 0)

def capture(exe,root,data=None,name="boot"):
    shot=root/(name+".png");args=["--screenshot",str(shot)]
    if data:args+=["--data-dir",str(data)]
    t=time.perf_counter();proc=start(exe,args);elapsed=None
    try:
        while proc.poll() is None:
            if shot.exists() and elapsed is None:elapsed=time.perf_counter()-t
            if time.perf_counter()-t>30:raise TimeoutError("startup screenshot exceeded 30 seconds")
            time.sleep(.025)
        if proc.returncode!=0 or not shot.exists():raise RuntimeError(f"packaged startup failed: {proc.returncode}")
        return {"capture_seconds":round(elapsed or time.perf_counter()-t,3),"exit_code":proc.returncode,"png_pixels":png_size(shot)}
    finally:
        if proc.poll() is None:proc.terminate();proc.wait(timeout=5)

def database_check(path):
    con=sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    try:
        return {"integrity":con.execute("PRAGMA integrity_check").fetchone()[0],
                "characters":con.execute("SELECT COUNT(*) FROM characters").fetchone()[0],
                "messages":con.execute("SELECT COUNT(*) FROM v2_messages").fetchone()[0]}
    finally:con.close()

def soak(exe,root,seconds):
    data=root/"soak-data";args=["--data-dir",str(data),"--smoke-seconds",str(seconds)]
    started=time.perf_counter();proc=start(exe,args);samples=[];connections=[];locked=None
    try:
        ps=psutil.Process(proc.pid);ps.cpu_percent(None)
        while proc.poll() is None:
            elapsed=time.perf_counter()-started
            if elapsed>seconds+30:raise TimeoutError("soak process failed to exit")
            if elapsed>=seconds:time.sleep(.1);continue
            time.sleep(2)
            if proc.poll() is not None:break
            rss=ps.memory_info().rss;cpu=ps.cpu_percent(None)
            for child in ps.children(recursive=True):
                try:rss+=child.memory_info().rss
                except psutil.Error:pass
            if elapsed>5:samples.append({"seconds":round(elapsed,1),"working_set_mib":round(rss/1048576,2),"cpu_percent_one_core":round(cpu,2)})
            try:connections.append(len(ps.net_connections(kind="inet")))
            except psutil.Error:pass
            if locked is None and (data/"app-instance.lock").exists():
                second=start(exe,["--data-dir",str(data),"--screenshot",str(root/"should-not-exist.png")])
                try:locked=(second.wait(timeout=15)==1 and not (root/"should-not-exist.png").exists())
                finally:
                    if second.poll() is None:second.terminate();second.wait(timeout=5)
        if proc.returncode!=0 or not samples or not locked:raise RuntimeError("soak or duplicate-lock test failed")
        check=database_check(data/"companion.sqlite3")
        reopen=capture(exe,root,data,"reopen")
        ram=[x["working_set_mib"] for x in samples];cpu=[x["cpu_percent_one_core"] for x in samples]
        return {"wall_seconds":round(time.perf_counter()-started,2),"sample_count":len(samples),
            "working_set_mib_median":round(statistics.median(ram),2),"working_set_mib_peak":max(ram),
            "cpu_percent_one_core_median":round(statistics.median(cpu),2),"cpu_percent_one_core_peak":max(cpu),
            "observed_process_inet_connections_max":max(connections) if connections else None,
            "duplicate_instance_rejected":locked,"clean_exit":proc.returncode==0,"database":check,"reopen":reopen,"samples":samples}
    finally:
        if proc.poll() is None:proc.terminate();proc.wait(timeout=5)

def main():
    p=argparse.ArgumentParser();p.add_argument("--exe",required=True,type=Path);p.add_argument("--scratch",required=True,type=Path);p.add_argument("--seconds",type=int,default=300);a=p.parse_args()
    exe=a.exe.resolve();root=a.scratch.resolve()
    if not exe.is_file() or root.exists() or not 30<=a.seconds<=600:raise SystemExit("New scratch directory and valid EXE required.")
    root.mkdir(parents=True)
    portable=exe.parent/"PriestessV21-userdata"
    if portable.exists():raise SystemExit("Default data directory must not exist before this test.")
    boot=[capture(exe,root,root/f"cold-{i}",f"cold-{i}") for i in range(3)]
    default=capture(exe,root,name="portable-first-launch")
    default["database"]=database_check(portable/"companion.sqlite3")
    result={"boot":boot,"portable_default_verified":default,
            "fixture":"synthetic/offscreen/no API","host":{"logical_cpu":psutil.cpu_count(),"ram_mib":round(psutil.virtual_memory().total/1048576)},
            "soak":soak(exe,root,a.seconds)}
    (root/"portable-report.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({**result,"soak":{k:v for k,v in result["soak"].items() if k!="samples"}},ensure_ascii=False,indent=2))
if __name__=="__main__":main()
