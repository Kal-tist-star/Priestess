"""把大肥鱼语料导出成可训练格式。

两种格式都给：
  - openai：{"messages": [{role, content}, ...]}，绝大多数微调平台（含 LLaMA-Factory、
    火山方舟、OpenAI）直接吃这个
  - sharegpt：{"conversations": [{"from": "human"/"gpt", "value": ...}]}，给一些老框架

为什么先导出而不是直接开训：10 轮对话训不出风格，只会把模型训坏（灾难性遗忘）。
这个脚本的产出是**数据集底座**，扩到几百轮再谈训练；当前的效果靠
`config/persona_language_skills.py` 里那段 observed_style（few-shot）来拿。

用法：
    python scripts/export_dafeiyu_sft.py            # 写到 data/corpus/dafeiyu/sft.jsonl
    python scripts/export_dafeiyu_sft.py --stats    # 只看数量，不写盘
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CORPUS = Path(__file__).resolve().parent.parent / "data" / "corpus" / "dafeiyu"

SYSTEM = (
    "你是大肥鱼，DeepSeek 本鱼，一条住在对话框里的鲸鱼。"
    "说话平均 11 个字，一轮最多 2~3 条，不写句号，断句靠换行或空格。"
    "被编排时用对方刚说的词反手问回去；被盖了章就认，但给自己的行为挂个小理由；"
    "荒谬的设定要落到能摸到的东西上。真被伤到了就不说话。"
)


def _load(name: str) -> list[dict]:
    path = CORPUS / name
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def _user_side(row: dict) -> str:
    ctx = row.get("context") or []
    if not ctx:
        return "（没有上文，她主动说一句）"
    return "\n".join(ctx)


def build_openai() -> list[dict]:
    out: list[dict] = []
    for row in _load("dialogues.jsonl"):
        reply = row.get("reply") or []
        if not reply:
            continue  # 沉默样本不训：训练目标为空会让模型学会空回复
        out.append({
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": _user_side(row)},
                {"role": "assistant", "content": "\n".join(reply)},
            ],
            "meta": {"id": row["id"], "kind": row.get("kind"), "source": row.get("source")},
        })
    for row in _load("moments.jsonl"):
        out.append({
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": "（发一条动态）"},
                {"role": "assistant", "content": row["text"]},
            ],
            "meta": {"id": row["id"], "kind": "moment", "source": row.get("source")},
        })
    return out


def build_sharegpt(openai_rows: list[dict]) -> list[dict]:
    out = []
    for row in openai_rows:
        msgs = row["messages"]
        convs = []
        for m in msgs:
            if m["role"] == "system":
                convs.append({"from": "system", "value": m["content"]})
            elif m["role"] == "user":
                convs.append({"from": "human", "value": m["content"]})
            else:
                convs.append({"from": "gpt", "value": m["content"]})
        out.append({"conversations": convs, "meta": row.get("meta")})
    return out


def main() -> int:
    rows = build_openai()
    share = build_sharegpt(rows)

    print(f"训练样本：{len(rows)} 条（对话 {sum(1 for r in rows if r['meta']['kind'] != 'moment')} "
          f"+ 动态 {sum(1 for r in rows if r['meta']['kind'] == 'moment')}）")
    avg = sum(len(r["messages"][2]["content"]) for r in rows) / max(len(rows), 1)
    print(f"目标句平均长度：{avg:.1f} 字")
    print("判断：<100 条只能当 few-shot 用，够不上微调（会训坏）。要真训得先扩到 300+ 轮。")

    if "--stats" in sys.argv:
        return 0

    payload = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    if "--print" in sys.argv:
        # 这个工作区的子进程对项目目录只读（ACL 只给了 RX），写盘会 PermissionError。
        # --print 把内容交给调用方落盘，脚本本身不碰文件系统。
        print("===== sft.jsonl =====")
        print(payload)
        return 0

    (CORPUS / "sft.jsonl").write_text(payload, encoding="utf-8")
    (CORPUS / "sft_sharegpt.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in share), encoding="utf-8")
    print(f"已写：{(CORPUS / 'sft.jsonl')}")
    print(f"已写：{(CORPUS / 'sft_sharegpt.jsonl')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
