"""Fetch a single pinned, unmodified OFL Chinese font for the portable build."""
import hashlib,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
REV="523d033d6cb47f4a80c58a35753646f5c3608a78" # official Noto Sans 2.004
BASE="https://raw.githubusercontent.com/notofonts/noto-cjk/"+REV+"/"
FILES=(("Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf","NotoSansCJKsc-Regular.otf","dc15562470b4f842321894787a0d066879ccff8b",16437364),
       ("LICENSE","Noto-OFL.txt","d952d62c065f3f35fb83a173496e90b21525aef3",20000))
def blob_hash(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode("ascii")+b"\0"+data).hexdigest()
def prepare():
    folder=ROOT/"assets/v2/fonts";folder.mkdir(parents=True,exist_ok=True)
    for rel,name,expected,size in FILES:
        path=folder/name
        if path.is_file():
            data=path.read_bytes()
            if blob_hash(data)!=expected:raise RuntimeError("Unexpected font or licence already exists; verify before replacing")
        else:
            request=urllib.request.Request(BASE+rel,headers={"User-Agent":"Priestess-portable-font-fetch/2.1"})
            with urllib.request.urlopen(request,timeout=90) as response:
                data=response.read(size+1)
            if len(data)>size or blob_hash(data)!=expected:raise RuntimeError("Official font/NOTICE does not match pinned Git blob")
            path.write_bytes(data)
        print(name,len(data),hashlib.sha256(data).hexdigest())
    return folder
if __name__=="__main__":prepare()
