"""Password-protected portable backup. No plaintext file is kept after export."""
from pathlib import Path
import os,sqlite3,tempfile
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
MAGIC=b"PRIESTESS-V2-BACKUP\x01"
MAX_SIZE=128*1024*1024
def _key(password,salt):
    if len(password)<8:raise ValueError("备份密码至少 8 位")
    return Scrypt(salt=salt,length=32,n=2**15,r=8,p=1).derive(password.encode("utf-8"))
def _write_new(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("xb") as f:f.write(data)
def export(workspace,path,password):
    with tempfile.TemporaryDirectory(prefix="puresis-v2-backup-") as d:
        snap=workspace.backup(Path(d)/"snapshot.sqlite3")
        if snap.stat().st_size>MAX_SIZE:raise ValueError("备份超过当前版本 128 MB 上限")
        raw=snap.read_bytes()
    salt,nonce=os.urandom(16),os.urandom(12)
    prefix=MAGIC+salt+nonce
    encrypted=AESGCM(_key(password,salt)).encrypt(nonce,raw,prefix)
    _write_new(path,prefix+encrypted)
def restore(path,destination,password):
    p=Path(path)
    if p.stat().st_size>MAX_SIZE+256:raise ValueError("备份过大")
    raw=p.read_bytes()
    if not raw.startswith(MAGIC) or len(raw)<len(MAGIC)+16+12+16:raise ValueError("无效备份")
    start=len(MAGIC);salt=raw[start:start+16];nonce=raw[start+16:start+28];prefix=raw[:start+28]
    try:plain=AESGCM(_key(password,salt)).decrypt(nonce,raw[start+28:],prefix)
    except Exception:raise ValueError("密码错误或文件损坏") from None
    if not plain.startswith(b"SQLite format 3\0"):raise ValueError("备份内容不是数据库")
    dst=Path(destination)
    # Must be a new output; never replace running application database.
    if dst.exists():raise FileExistsError("恢复必须使用全新文件")
    with tempfile.TemporaryDirectory(prefix="puresis-v2-restore-") as d:
        candidate=Path(d)/"check.sqlite3";candidate.write_bytes(plain)
        conn=sqlite3.connect(candidate.resolve().as_uri()+"?mode=ro",uri=True)
        try:
            if conn.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise ValueError("数据库完整性检查失败")
            tables={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"characters","memories","v2_conversations","v2_messages"}.issubset(tables):raise ValueError("备份版本不兼容")
        finally:conn.close()
    _write_new(dst,plain)
    return dst
