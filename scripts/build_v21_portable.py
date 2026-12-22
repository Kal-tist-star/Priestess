"""Build the isolated Qt 2.1 Windows x64 portable candidate (no legacy assets)."""
import argparse,importlib.metadata as md,os,platform,subprocess,sys,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
LOCK=ROOT/"requirements-v21-win64.lock.txt"
EXCLUDES=("torch","torchvision","torchaudio","sentence_transformers","transformers",
          "numpy","scipy","sklearn","pandas","matplotlib","cv2","PyQt6.QtWebEngineWidgets",
          "PyQt6.QtWebEngineCore","PyQt6.QtWebEngineQuick")
def main():
    p=argparse.ArgumentParser();p.add_argument("--output-root",required=True,type=Path);a=p.parse_args()
    if sys.platform!="win32" or platform.machine().upper() not in ("AMD64","X86_64") or sys.version_info[:3]!=(3,12,0):
        raise SystemExit("This lock targets Windows x64 Python 3.12.0.")
    for line in LOCK.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):continue
        name,version=line.split("==",1)
        if md.version(name)!=version:raise SystemExit(f"Dependency mismatch: {name}; use an isolated venv with the lock.")
    dst=a.output_root.resolve()
    if dst==ROOT or ROOT in dst.parents or dst.exists():raise SystemExit("Choose a NEW output directory outside the source tree.")
    dst.mkdir(parents=True)
    env={k:v for k,v in os.environ.items() if not any(s in k.upper() for s in ("API_KEY","API_TOKEN","ACCESS_TOKEN"))}
    for folder in ("tmp","cache"):(dst/folder).mkdir()
    env.update(TEMP=str(dst/"tmp"),TMP=str(dst/"tmp"),PYINSTALLER_CONFIG_DIR=str(dst/"cache"),PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1")
    subprocess.run([sys.executable,str(ROOT/"scripts/prepare_v21_fonts.py")],cwd=ROOT,env=env,check=True)
    cmd=[sys.executable,"-m","PyInstaller","--noconfirm","--onedir","--windowed","--noupx",
         "--name","PriestessV21","--distpath",str(dst/"dist"),"--workpath",str(dst/"work"),"--specpath",str(dst/"spec"),
         "--paths",str(ROOT),"--add-data",str(ROOT/"assets/v2")+":assets/v2"]
    for module in EXCLUDES:cmd+=["--exclude-module",module]
    cmd+=[str(ROOT/"run_v2.py")]
    subprocess.run(cmd,cwd=ROOT,env=env,check=True)
    bundle=dst/"dist"/"PriestessV21"
    shutil.copy2(ROOT/"LICENSE",bundle/"PROJECT-LICENSE.txt")
    shutil.copy2(ROOT/"docs/V21-PORTABLE-README.txt",bundle/"使用说明.txt")
    notices=bundle/"third-party-notices";notices.mkdir()
    for name in ("PyQt6","PyQt6-Qt6","PyQt6-sip","cryptography","PyInstaller","cffi","pycparser","pywin32","pyreadline3","WMI"):
        try:dist=md.distribution(name)
        except md.PackageNotFoundError:continue
        target=notices/name;target.mkdir()
        metadata=dist.read_text("METADATA") or ""
        # Include package metadata and available notices; public redistribution
        # still requires separate license/asset review.
        (target/"METADATA.txt").write_text(metadata,encoding="utf-8")
        count=0
        for file in dist.files or ():
            parts=[part.lower() for part in file.parts]
            if not any(part.startswith(("license","licence","copying","notice")) for part in parts):continue
            source=Path(dist.locate_file(file))
            if source.is_file() and source.stat().st_size<2*1024*1024:
                count+=1
                shutil.copy2(source,target/(str(count)+"-"+source.name))
    pylicense=Path(sys.base_prefix)/"LICENSE.txt"
    if pylicense.is_file():shutil.copy2(pylicense,notices/"PYTHON-LICENSE.txt")
    print("Built:",bundle/"PriestessV21.exe")
if __name__=="__main__":main()
