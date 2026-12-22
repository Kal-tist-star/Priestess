"""Pair matching fictional conversation cases across two live reports.
Produce anonymous A/B transcript and a separate answer key.
No model calls, no automatic human-likeness score.
"""
import argparse,json,random
from pathlib import Path

def compare(baseline,candidate,seed=20261223):
    if not baseline.get("fictional_only") or not candidate.get("fictional_only"):raise ValueError("Fictional reports only")
    if baseline.get("model")!=candidate.get("model"):raise ValueError("Same model required")
    older={x["case"]:x["turns"] for x in baseline["cases"]}
    rng=random.Random(seed);lines=["# 霜璃 A/B 多轮盲评","两份结果来自同一模型、同一组虚构输入。逐组独立评价自然度（1–5）、人格一致（1–5）、理解与边界（1–5）、事实准确（1–5）。不必猜版本。"];key={}
    for case in candidate["cases"]:
        name=case["case"];new=case["turns"];old=older.get(name)
        if old is None or [t["user"] for t in old]!=[t["user"] for t in new] or any("reply" not in t for t in old+new):continue
        flip=rng.choice((False,True));a,b=(new,old) if flip else (old,new);key[name]={"A":"candidate" if flip else "baseline","B":"baseline" if flip else "candidate"}
        lines += ["",f"## {name}",""]
        for title,turns in (("A",a),("B",b)):
            lines += [f"### 方案 {title}"]
            for t in turns:lines += [f"- 用户：{t['user']}",f"  - 角色：{t['reply'].replace(chr(10),'  /  ')}"]
        lines += ["- 自然度：A __ / B __；人格：A __ / B __；理解与边界：A __ / B __；事实：A __ / B __。"]
    if not key:raise ValueError("No complete matching cases")
    return "\n".join(lines)+"\n",key

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("baseline");p.add_argument("candidate");p.add_argument("--output",required=True);p.add_argument("--key",required=True);a=p.parse_args()
    report,key=compare(json.loads(Path(a.baseline).read_text(encoding="utf-8")),json.loads(Path(a.candidate).read_text(encoding="utf-8")))
    Path(a.output).write_text(report,encoding="utf-8");Path(a.key).write_text(json.dumps(key,ensure_ascii=False,indent=2),encoding="utf-8")
