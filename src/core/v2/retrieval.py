"""Scoped hybrid ranking. Default deterministic lexical; optional local embedding, never auto-download."""
import math,os,re,threading
from pathlib import Path
from .store import _terms
_STOP={"我喜","我不","以前","之前","什么","记得","告诉","怎么","那个","这个","一下","什么","你还","还记"}
_PREF=re.compile(r"(?:我|我的).*(?:喜欢|偏好|爱好|兴趣|讨厌).*(?:什么|哪些|啥|吗|？|\?)")
_RECENT=re.compile(r"(?:以前|之前|上次).*(?:说过|提过|聊过)")
def _cos(a,b):
    n=math.sqrt(sum(x*x for x in a)*sum(y*y for y in b))
    return sum(x*y for x,y in zip(a,b))/n if n else 0.0
class LocalEmbedding:
    def __init__(self,path):
        self.path=Path(path);self.model=None;self.cache={};self.lock=threading.Lock()
        if not self.path.is_dir():raise ValueError("本地嵌入模型目录不存在")
    def clear(self):
        with self.lock:self.cache.clear()
    def discard(self,scope,id):
        with self.lock:
            for k in tuple(self.cache):
                if k[:3]==(scope.character_id,scope.contact_id,id):self.cache.pop(k,None)
    def rank(self,query,rows):
        with self.lock:
            if self.model is None:
                from sentence_transformers import SentenceTransformer
                self.model=SentenceTransformer(str(self.path),device="cpu",local_files_only=True,trust_remote_code=False)
            # Bounded recent candidate set and ephemeral cache.
            rows=rows[:120]
            ids=[(r["character_id"],r["contact_id"],r["id"],r["text"]) for r in rows]
            missing=[k for k in ids if k not in self.cache]
            if len(self.cache)>500:self.cache.clear();missing=ids
            if missing:
                vectors=self.model.encode([k[3] for k in missing],normalize_embeddings=True)
                self.cache.update((k,list(v)) for k,v in zip(missing,vectors))
            q=list(self.model.encode([query],normalize_embeddings=True)[0])
            return {k[2]:_cos(q,self.cache[k]) for k in ids}
def rank(query,rows,limit=5,embedder=None):
    terms=_terms(query)-_STOP
    pref=bool(_PREF.search(query));recent=bool(_RECENT.search(query))
    lex={}
    for i,r in enumerate(rows):
        specific=_terms(r["text"])-_STOP
        hits=terms&specific
        val=len(hits)+ (2 if pref and r["kind"]=="preference" else 0)
        if val:lex[r["id"]]=val
        elif recent and i<2:lex[r["id"]]=.15
    semantic={}
    if embedder is not None:
        try:semantic=embedder.rank(query,rows)
        except Exception:semantic={} # optional model missing/failing -> lexical
    rankings={}
    for scores in (lex,{k:v for k,v in semantic.items() if v>=.52}):
        for i,(id,score) in enumerate(sorted(scores.items(),key=lambda x:(-x[1],x[0]))):
            rankings[id]=rankings.get(id,0)+1/(60+i+1)
    return sorted((r for r in rows if r["id"] in rankings),key=lambda r:(-rankings[r["id"]],r["id"]))[:max(0,min(5,limit))]
