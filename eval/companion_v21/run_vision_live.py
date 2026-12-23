"""One-request synthetic vision proof; never opens real pictures or chat data."""
import argparse, json, os, struct, sys, tempfile, zlib
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from src.core.v2.workspace import Workspace
from src.core.v2.runtime import CompanionService
from src.core.v2.provider import ModelConfig,OpenAICompatible
from src.core.v2.vision import ImagePayload,image_message_text,respond_image

def fixture():
    w,h=360,180
    def chunk(tag,data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data)&0xffffffff)
    raw=bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            if 30<=x<=140 and 35<=y<=145: color=(220,15,20)
            elif (x-270)**2+(y-90)**2<=55**2:color=(15,65,235)
            else:color=(255,255,255)
            raw.extend(color)
    png=b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",w,h,8,2,0,0,0))+chunk(b"IDAT",zlib.compress(raw))+chunk(b"IEND",b"")
    return ImagePayload(png,"image/png",w,h)

def run(key):
    cfg=ModelConfig("https://api.deepseek.com","deepseek-flash",key,True,max_tokens=120)
    calls=0;real=OpenAICompatible.complete
    def counted(*args,**kwargs):
        nonlocal calls
        if calls:raise AssertionError("One-call cap")
        calls+=1
        return real(*args,**kwargs)
    with tempfile.TemporaryDirectory(prefix="priestess-vision-fixture-") as directory:
        w=Workspace(Path(directory)/"synthetic.sqlite3")
        scope=w.new_conversation(w.characters()[0].character_id,contact_id="fictional")
        svc=CompanionService(w)
        image=fixture()
        tid,current=w.begin(scope,image_message_text("请根据图片，直接告诉我左侧和右侧图形各是什么颜色、什么形状。"))
        with patch.object(OpenAICompatible,"complete",counted):
            result=svc.respond(scope,tid,current,config=cfg,demo=False,attachment=image)
        text=result.text
        evidence=all(c in text for c in ("红","蓝","圆")) and ("方形" in text or "正方" in text or "方块" in text)
        messages=w.messages(scope)
        return {"synthetic":True,"requests":calls,"reply":text,"visual_evidence":evidence,
                "durable_vision_turn":bool(messages and json.loads(messages[-1]["metadata"]).get("dialogue_mode")=="vision")}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--live",action="store_true");a=p.parse_args()
    if not a.live:p.error("--live required")
    key=os.getenv("DEEPSEEK_API_KEY")
    if not key:raise SystemExit("Secret absent; no calls")
    result=run(key);print(json.dumps(result,ensure_ascii=False),flush=True)
    sys.exit(0 if result["requests"]==1 and result["visual_evidence"] and result["durable_vision_turn"] else 2)
